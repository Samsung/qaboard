"""
Reads when inputs were recorded, and when their file was created and last modified (backend/inputs/dates.py), for the date filters of
the Inputs page, and who owns it, to sort by. The worker schedules it every 15 minutes (jobs/worker.py), on every server.

First the inputs it never looked at, or whose metadata changed since (dates_checked_at is null), the newest first; then
those checked more than `recheck_after_days` ago: files change; then those without an owner yet (file_owner is null:
checked before it read owners, or the server didn't know the account's name), at most once a day each: files of deleted
accounts never get one. For at most `minutes`: the maintenance lane has other jobs, and the next run
goes on. A file costs a stat, and reading its headers for its EXIF, not again while it doesn't change: a few ms each on
a network share, THREADS at a time.
What it can't read keeps the dates and owner it had: a folder that isn't mounted today isn't a file without dates.
"""
import datetime
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

from sqlalchemy import text

from ..database import db_session
from ..inputs import dates
from . import params as p
from .report import Reporter, utcnow


PARAMS = ('minutes', 'batch', 'recheck_after_days')
DEFAULTS = {"minutes": 5, "batch": 500, "recheck_after_days": 14}
THREADS = 8
SCHEDULE = {"name": "Dates of inputs", "kind": "input_dates", "cron": "*/15 * * * *", "timezone": "UTC", "params": {}}


def validate(params: dict) -> dict:
  p.known_keys(params, PARAMS)
  cleaned = {}
  for key, low, high in (('minutes', 1, 24 * 60), ('batch', 1, 5000), ('recheck_after_days', 1, 3650)):
    value = params.get(key, DEFAULTS[key])
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
      raise p.ParamsError(f"{key} is a whole number from {low} to {high}")
    cleaned[key] = value
  return cleaned


def describe(params: dict) -> str:
  return f"Read the dates of inputs, for at most {params.get('minutes', DEFAULTS['minutes'])} minutes"


DATES = ('recorded_at', 'file_created_at', 'file_modified_at')
NEW = "dates_checked_at IS NULL"
# also in OLD after recheck_after_days
WITHOUT_OWNER = "file_owner IS NULL AND dates_checked_at < :retry_before"
RETRY_OWNER_AFTER = datetime.timedelta(days=1)
OLD = "dates_checked_at < :recheck_before"


def to_do(which: str, recheck_before: datetime.datetime, below: Optional[int], limit: int) -> List[dict]:
  """The next inputs, by id under `below`: each page continues on the primary key, without reading those done again"""
  rows = db_session.execute(text(f"""
    SELECT id, database, path, meta, recorded_at, file_created_at, file_modified_at, file_owner, dates_checked_at FROM test_inputs
    WHERE file_missing_since IS NULL AND {which} {"AND id < :below" if below is not None else ""}
    ORDER BY id DESC LIMIT :limit
  """), {"limit": limit, **({"below": below} if below is not None else {}), **({"recheck_before": recheck_before} if which == OLD else {}),
         **({"retry_before": utcnow() - RETRY_OWNER_AFTER} if which == WITHOUT_OWNER else {})})
  return [dict(row._mapping) for row in rows]


def left(recheck_before: datetime.datetime) -> int:
  return int(db_session.execute(text(f"SELECT count(*) FROM test_inputs WHERE file_missing_since IS NULL AND ({NEW} OR {OLD} OR ({WITHOUT_OWNER}))"),
                                {"recheck_before": recheck_before, "retry_before": utcnow() - RETRY_OWNER_AFTER}).scalar() or 0)


def in_bucket(path: str) -> Optional[dates.Located]:
  """An object's upload date (a folder's: its first image's). Its EXIF isn't read: that would download it"""
  from .. import bucket_inputs
  from ..inputs import folders as input_folders
  try:
    info = bucket_inputs.stat(path)
    if info is not None and info['is_folder']:
      first = input_folders.first_file(input_folders.source_of(path))
      info = bucket_inputs.stat(first) if first else None
  except Exception:  # the bucket doesn't answer, or refuses
    return None
  if not info or not info.get('modified'):
    return None
  uploaded = dates.date_of_mtime(info['modified'].timestamp())
  return dates.Located(path, uploaded, created=uploaded, is_folder=True)


def exif_of(path: str) -> tuple:
  """(date, whether the file could be read)"""
  try:
    return dates.date_of_exif(path), True
  except OSError:
    return None, False


def read(rows: List[dict], pool: ThreadPoolExecutor) -> List[dict]:
  """[{id, recorded_at, file_created_at, file_modified_at, file_owner, read}] of the inputs. The rules on files read the database: in this thread, only the disk in the others"""
  from .. import bucket_inputs
  from ..accounts import user_name
  from ..files import is_readable
  from ..inputs.collections import input_file
  paths: Dict[int, str] = {}
  located: Dict[int, Optional[dates.Located]] = {}
  for row in rows:
    path = input_file(row['database'], row['path'])
    if path is None:
      continue
    if bucket_inputs.is_virtual(path):
      located[row['id']] = in_bucket(path)
    elif is_readable(path):
      paths[row['id']] = path
  located.update(zip(paths, pool.map(dates.locate, paths.values())))

  answers, exifs = [], {}
  for row in rows:
    file = located.get(row['id'])
    if file is not None and file.is_cover and not is_readable(file.path):  # a link out of the folders the server reads
      file = None
    answer = {"id": row['id'], "recorded_at": dates.date_of_metadata(row['meta']),
              "file_created_at": row['file_created_at'], "file_modified_at": row['file_modified_at'],
              "file_owner": row['file_owner'] or '', "read": file is not None}
    if file is not None:
      # the same file as last time: its EXIF too. Never checked, or its metadata changed: read again
      same = row['dates_checked_at'] is not None and file.modified == row['file_modified_at']
      answer['file_modified_at'] = file.modified
      if file.uid is not None:  # objects in buckets have no owner
        answer['file_owner'] = user_name(file.uid)  # None: the account isn't known, tried again later
      # the earliest we saw: a file copied back, or saved again as a new one, isn't newer
      answer['file_created_at'] = min((date for date in (file.created, row['file_created_at']) if date), default=None)
      if answer['recorded_at'] is None and not file.is_folder and not same:
        exifs[row['id']] = file.path
      elif answer['recorded_at'] is None and same:
        answer['recorded_at'] = row['recorded_at']
    elif answer['recorded_at'] is None:
      answer['recorded_at'] = row['recorded_at']
    answers.append(answer)
  found = dict(zip(exifs, pool.map(exif_of, exifs.values())))
  before = {row['id']: row['recorded_at'] for row in rows}
  for answer in answers:
    if answer['id'] in found:
      date, was_read = found[answer['id']]
      answer['recorded_at'] = date if was_read else before[answer['id']]
  return answers


def save(answers: List[dict], now: datetime.datetime):
  db_session.execute(text("""
    UPDATE test_inputs t SET recorded_at = v.recorded_at, file_created_at = v.file_created_at, file_modified_at = v.file_modified_at,
      file_owner = v.file_owner, dates_checked_at = :now
    FROM unnest(CAST(:ids AS integer[]), CAST(:recorded AS timestamp[]), CAST(:created AS timestamp[]), CAST(:modified AS timestamp[]), CAST(:owners AS text[]))
      AS v(id, recorded_at, file_created_at, file_modified_at, file_owner)
    WHERE t.id = v.id
  """), {"now": now, "ids": [a['id'] for a in answers], "recorded": [a['recorded_at'] for a in answers],
         "created": [a['file_created_at'] for a in answers], "modified": [a['file_modified_at'] for a in answers],
         "owners": [a['file_owner'] for a in answers]})
  db_session.commit()


def run(params: dict, report: Reporter):
  from ..inputs.catalog import dates_changed
  deadline = time.monotonic() + params['minutes'] * 60
  recheck_before = utcnow() - datetime.timedelta(days=params['recheck_after_days'])
  checked = changed = 0
  stopped = None
  with ThreadPoolExecutor(max_workers=THREADS) as pool:
    for which in (NEW, OLD, WITHOUT_OWNER):
      below = None
      while stopped is None:
        if report.should_stop():
          stopped = "Cancelled."
        elif time.monotonic() >= deadline:
          stopped = f"Stopped after {params['minutes']} min, as set: the next run goes on."
        else:
          rows = to_do(which, recheck_before, below, params['batch'])
          if not rows:
            break
          answers = read(rows, pool)
          save(answers, utcnow())
          below = rows[-1]['id']
          changes = sum(1 for row, a in zip(rows, answers) if any(row[date] != a[date] for date in DATES))
          if changes:
            # the page's cached counts (after the commit)
            dates_changed()
          checked, changed = checked + len(rows), changed + changes
          report.add(inputs_checked=len(rows), inputs_changed=changes, inputs_not_read=sum(1 for a in answers if not a['read']))
  remaining = left(recheck_before) if stopped else 0
  report.set(inputs_left=remaining)
  if stopped:
    report.log(stopped)
  report.log(f"Checked {checked:,} input{'' if checked == 1 else 's'}: {changed:,} had new dates. {f'{remaining:,}' if remaining else 'None'} left.",
             level='info' if remaining else 'success')
