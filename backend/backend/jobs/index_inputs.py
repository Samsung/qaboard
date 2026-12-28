"""
Embeddings of the inputs, for the Inputs tab's smart search (backend/embeddings.py, docs/design/smart-search.md).

The inputs without an embedding of the service's model, newest first: their thumbnail (made and kept when missing,
backend/thumbnails.py), else the preview a project's runs sent (backend/input_previews.py), is sent to the embeddings
service, `batch` at a time, at most `per_minute` a minute, for at most `minutes`: the worker schedules it every 15
minutes when QABOARD_EMBEDDINGS_URL is set (jobs/worker.py), so a big catalog is indexed over hours without taking the
server's disks and CPU from people. Inputs without an image get a row with `error` (REASONS): those whose file isn't
an image, or that no decoder could read, are never tried again (FINAL), unless a project's runs send a preview of them
(api/inputs.py) or admins ask (Admin → Settings → Smart search, `retry_skipped`); those the server couldn't reach are
tried again after `retry_after_days`. What's indexed, skipped and left: `stats()`, shown to admins.
"""
import datetime
import os
import stat as stat_lib
import time
from typing import Dict, List, Optional

from sqlalchemy import text

from ..database import db_session, rows_changed
from .. import embeddings
from . import params as p
from .report import Reporter, utcnow


PARAMS = ('minutes', 'per_minute', 'batch', 'retry_after_days')
DEFAULTS = {"minutes": 10, "per_minute": 120, "batch": 16, "retry_after_days": 7}
# the grid's thumbnails: made once for both (thumbnails.CACHED_MAX_SIZE)
SIZE = 256
# a thumbnail that waits longer for a decode slot than this: the server is busy with people's, we stop until next time
BUSY_WAIT_S = 30.0

# Why an input has no embedding (input_embeddings.error): the code, then what admins read
REASONS = {
  'no_thumbnail': "Not an image",  # no decoder reads the file (text, tables, archives...)
  'folder': "A folder without images",  # a folder input without an image in it
  'thumbnail_failed': "Unreadable",  # a decoder reads the format, but failed on the file (stored as thumbnail_failed: <why>)
  'not_on_server': "Not on the server",  # the server can't read the file, and no run sent a preview
  'missing_file': "Missing file",
}
# not tried again by the job: the file won't change into an image. A preview, or admins, start them again.
FINAL = ('no_thumbnail', 'folder', 'thumbnail_failed')
# a row's reason, in SQL: thumbnail_failed rows say why after a colon
REASON_SQL = "CASE WHEN e.error LIKE 'thumbnail_failed%' THEN 'thumbnail_failed' ELSE coalesce(e.error, 'other') END"
# how often a run says how far it got
LOG_EVERY_S = 60.0

SCHEDULE = {"name": "Smart search of inputs", "kind": "index_inputs", "cron": "*/15 * * * *", "timezone": "UTC", "params": {}}


def number(params: dict, key: str, low: int, high: int) -> int:
  value = params.get(key, DEFAULTS[key])
  if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
    raise p.ParamsError(f"{key} is a whole number from {low} to {high}")
  return value


def validate(params: dict) -> dict:
  p.known_keys(params, PARAMS)
  return {
    "minutes": number(params, 'minutes', 1, 24 * 60),
    "per_minute": number(params, 'per_minute', 1, 10_000),
    "batch": number(params, 'batch', 1, 256),
    "retry_after_days": number(params, 'retry_after_days', 1, 365),
  }


def describe(params: dict) -> str:
  return f"Index inputs for smart search, {params.get('per_minute', DEFAULTS['per_minute'])} a minute for {params.get('minutes', DEFAULTS['minutes'])} minutes"


# {projects}: the inputs of smart_search.projects (embeddings.projects_filter)
TODO_SQL = """
  FROM test_inputs ti LEFT JOIN input_embeddings e ON e.test_input_id = ti.id AND e.model = :model
  WHERE ti.file_missing_since IS NULL
    AND (e.test_input_id IS NULL OR (e.embedding IS NULL AND e.computed_at < :retry_before AND NOT ({reason} = ANY(:final))))
    {projects}
"""


def todo_sql():
  projects, params = embeddings.projects_filter('ti.id')
  return TODO_SQL.format(projects=projects, reason=REASON_SQL), {**params, "final": list(FINAL)}


def to_do(model: str, retry_before: datetime.datetime, limit: int) -> List[dict]:
  sql, params = todo_sql()
  rows = db_session.execute(text(f"SELECT ti.id, ti.database, ti.path {sql} ORDER BY ti.id DESC LIMIT :limit"),
                            {"model": model, "retry_before": retry_before, "limit": limit, **params})
  return [dict(row._mapping) for row in rows]


def left(model: str, retry_before: datetime.datetime) -> int:
  sql, params = todo_sql()
  return db_session.execute(text(f"SELECT count(*) {sql}"), {"model": model, "retry_before": retry_before, **params}).scalar() or 0


def preview_of(input_id: int) -> Optional[bytes]:
  """A preview the runs of a project sent of the input, the latest project first"""
  from .. import input_previews
  projects = db_session.execute(text("SELECT project_id FROM input_projects WHERE test_input_id = :id ORDER BY last_run_at DESC LIMIT 20"),
                                {"id": input_id}).scalars().all()
  for project_id in projects:
    data = input_previews.get(project_id, input_id)
    if data:
      return data
  return None


def image_of(row: dict):
  """
  (JPEG, source, file's mtime, None) or (None, None, None, why not). Raises thumbnails.Busy. The mtime (UTC) is kept
  with the embedding: files changed since aren't embedded again for now, but they can be found.
  """
  from ..input_collections import input_file
  from ..files import is_readable
  from ..thumbnails import thumbnail_of, DecodeFailed
  absolute = input_file(row['database'], row['path'])
  stat = None
  from .. import bucket_inputs
  if absolute is not None and bucket_inputs.is_virtual(absolute):
    # in a bucket connected for inputs: a copy of the image (bucket_files.local_copy), then like a file
    try:
      copy, info = bucket_inputs.image_copy(absolute)
    except Exception:
      # the bucket refused, or the file is too big to copy: tried again later, unless runs sent a preview
      preview = preview_of(row['id'])
      return (preview, 'preview', None, None) if preview else (None, None, None, 'not_on_server')
    if copy is not None:
      try:
        data = thumbnail_of(copy, 0, SIZE)
      except DecodeFailed as e:
        return None, None, None, f"thumbnail_failed: {e.decoder}: {e.error}"[:300]
      except OSError:
        data = None
      if data:
        return data, 'file', None, None
    preview = preview_of(row['id'])
    if preview:
      return preview, 'preview', None, None
    return None, None, None, 'missing_file' if info is None else ('folder' if info.get('is_folder') else 'no_thumbnail')
  if absolute is not None and is_readable(absolute):
    try:
      stat = os.stat(absolute)
    except OSError:
      stat = None
    if stat is not None and stat_lib.S_ISDIR(stat.st_mode):
      # a folder input (a sequence, a slice of a test set): one picture that shows it (several side by side, like the
      # Inputs page has for cameras, look like nothing the model knows)
      from ..input_folders import Disk, cover_of
      try:
        cover = cover_of(Disk(absolute))
      except DecodeFailed as e:
        return None, None, None, f"thumbnail_failed: {e.decoder}: {e.error}"[:300]
      try:
        stat = os.stat(cover) if cover and is_readable(cover) else None
      except OSError:
        stat = None
      if stat is None:
        preview = preview_of(row['id'])
        return (preview, 'preview', None, None) if preview else (None, None, None, 'folder')
      absolute = cover
    if stat is not None and absolute is not None:
      try:
        data = thumbnail_of(absolute, stat.st_mtime_ns, SIZE)
      except DecodeFailed as e:
        return None, None, None, f"thumbnail_failed: {e.decoder}: {e.error}"[:300]
      if data:
        mtime = datetime.datetime.fromtimestamp(stat.st_mtime, datetime.timezone.utc).replace(tzinfo=None)
        return data, 'file', mtime, None
  preview = preview_of(row['id'])
  if preview:
    return preview, 'preview', None, None
  if absolute is None or not is_readable(absolute):
    return None, None, None, 'not_on_server'
  return None, None, None, 'no_thumbnail' if stat is not None else 'missing_file'


def save(model: str, rows: List[dict]):
  """rows: {test_input_id, embedding, source, file_mtime, error}"""
  now = utcnow()
  db_session.execute(text("""
    INSERT INTO input_embeddings (test_input_id, model, embedding, source, file_mtime, error, computed_at)
    VALUES (:test_input_id, :model, :embedding, :source, :file_mtime, :error, :computed_at)
    ON CONFLICT (test_input_id, model) DO UPDATE
    SET embedding = excluded.embedding, source = excluded.source, file_mtime = excluded.file_mtime,
        error = excluded.error, computed_at = excluded.computed_at
  """), [{**row, "model": model, "computed_at": now} for row in rows])
  db_session.commit()


def reason_of(error: Optional[str]) -> str:
  """The REASONS code of an input_embeddings.error"""
  if error and error.startswith('thumbnail_failed'):
    return 'thumbnail_failed'
  return error if error in REASONS else 'other'


def counts(model: str, retry_before: datetime.datetime) -> Dict[str, int]:
  """{indexed, skipped, new, retry}: inputs of smart search with an embedding of `model`, without one (all reasons),
  never tried, and to try again now"""
  projects, params = embeddings.projects_filter('ti.id')
  row = db_session.execute(text(f"""
    SELECT count(*) FILTER (WHERE e.embedding IS NOT NULL) AS indexed,
           count(*) FILTER (WHERE e.test_input_id IS NOT NULL AND e.embedding IS NULL) AS skipped,
           count(*) FILTER (WHERE e.test_input_id IS NULL AND ti.file_missing_since IS NULL) AS new,
           count(*) FILTER (WHERE e.embedding IS NULL AND e.computed_at < :retry_before AND ti.file_missing_since IS NULL
                            AND NOT ({REASON_SQL} = ANY(:final))) AS retry
    FROM test_inputs ti LEFT JOIN input_embeddings e ON e.test_input_id = ti.id AND e.model = :model
    WHERE true {projects}
  """), {"model": model, "retry_before": retry_before, "final": list(FINAL), **params}).one()
  return {key: int(value or 0) for key, value in row._mapping.items()}


def n(value: int, word: str, many: Optional[str] = None) -> str:
  return f"{value:,} {word if value == 1 else (many or word + 's')}"


def summary(progress: dict) -> str:
  """What a run did, in a sentence: from its counters"""
  indexed = progress.get('inputs_indexed', 0)
  parts = [f"Indexed {n(indexed, 'input')}"]
  sources = [f"{progress[key]:,} {label}" for key, label in (('indexed_from_files', 'from their files'), ('indexed_from_previews', 'from previews runs sent')) if progress.get(key)]
  if indexed and sources:
    parts[0] += f" ({', '.join(sources)})"
  skipped = progress.get('inputs_without_image', 0)
  if skipped:
    reasons = [f"{progress[f'skipped_{code}']:,} {label.lower()}" for code, label in REASONS.items() if progress.get(f'skipped_{code}')]
    parts.append(f"{n(skipped, 'input')} without an image ({', '.join(reasons)})" if reasons else f"{n(skipped, 'input')} without an image")
  return ', '.join(parts)


def run(params: dict, report: Reporter):
  if not embeddings.configured():
    report.log("No embeddings service (QABOARD_EMBEDDINGS_URL): nothing to do.")
    return
  if not embeddings.enabled():
    report.log("Smart search is off (Admin → Settings → Smart search): nothing to do.")
    return
  try:
    model = embeddings.info()['model']
  except embeddings.Unavailable as e:
    report.error_message(str(e))
    return
  report.set(model=model)
  retry_before = utcnow() - datetime.timedelta(days=params['retry_after_days'])
  before = counts(model, retry_before)
  if not before['new'] and not before['retry']:
    report.set(inputs_left=0, inputs_indexed_total=before['indexed'], inputs_skipped_total=before['skipped'])
    report.log(f"Nothing to do: {n(before['indexed'], 'input')} indexed with {model}, {n(before['skipped'], 'input')} without an image.", level='success')
    return
  report.log(f"{n(before['new'] + before['retry'], 'input')} to index with {model}: {before['new']:,} new, {before['retry']:,} to try again"
             f" ({before['indexed']:,} indexed so far).")
  # this run's counters, for its summary: the reporter may hold those of a previous attempt too
  progress: Dict[str, int] = {}
  stopped, level = index(model, params, retry_before, report, progress)
  after = counts(model, retry_before)
  left = after['new'] + after['retry']
  report.set(inputs_left=left, inputs_indexed_total=after['indexed'], inputs_skipped_total=after['skipped'])
  db_session.commit()
  if stopped:
    report.log(stopped, level=level)
  report.log(f"{summary(progress)}. {n(left, 'input')} left{'' if left else ': every input was tried'};"
             f" {after['indexed']:,} indexed with {model} in all, {after['skipped']:,} without an image.",
             level='success' if not left else 'info')


def index(model: str, params: dict, retry_before: datetime.datetime, report: Reporter, progress: Dict[str, int]):
  """Indexes inputs until none is left, or `minutes` passed. (why it stopped before, its log level) or (None, None)."""
  from ..thumbnails import Busy
  deadline = time.monotonic() + params['minutes'] * 60
  interval = 60.0 / params['per_minute']
  next_at = logged_at = time.monotonic()

  def count(**counters):
    for key, value in counters.items():
      progress[key] = progress.get(key, 0) + value
    report.add(**counters)

  while not report.should_stop():
    if time.monotonic() >= deadline:
      return f"Stopped after {n(params['minutes'], 'minute')}, as set: the next run goes on.", 'info'
    todo = to_do(model, retry_before, params['batch'])
    if not todo:
      return None, None
    images, done = [], []
    for row in todo:
      # at most per_minute images: the thumbnails' decodes and the service's work
      time.sleep(max(0.0, next_at - time.monotonic()))
      next_at = max(next_at, time.monotonic()) + interval
      started = time.monotonic()
      while True:
        try:
          data, source, mtime, error = image_of(row)
          break
        except Busy:
          if time.monotonic() - started > BUSY_WAIT_S:
            return "The server is busy making thumbnails for people: the next run goes on.", 'warning'
          time.sleep(1.0)
      if data is None:
        done.append({"test_input_id": row['id'], "embedding": None, "source": None, "file_mtime": None, "error": error})
      else:
        images.append((row['id'], data, source, mtime))
    if images:
      try:
        answered_model, vectors = embeddings.embed_images([data for _, data, _, _ in images])
      except embeddings.Unavailable as e:
        db_session.rollback()
        report.error_message(str(e))
        return None, None
      if answered_model != model:
        return f"The embeddings service now runs {answered_model}, not {model}: the next run goes on with it.", 'warning'
      done += [{"test_input_id": input_id, "embedding": embeddings.to_bytes(vector), "source": source,
                "file_mtime": mtime, "error": None}
               for (input_id, _, source, mtime), vector in zip(images, vectors)]
    save(model, done)
    skipped = [reason_of(row['error']) for row in done if row['embedding'] is None]
    count(inputs_indexed=len(images), inputs_without_image=len(skipped),
          indexed_from_files=sum(1 for image in images if image[2] == 'file'),
          indexed_from_previews=sum(1 for image in images if image[2] == 'preview'),
          **{f"skipped_{reason}": skipped.count(reason) for reason in sorted(set(skipped))})
    if time.monotonic() - logged_at >= LOG_EVERY_S:
      logged_at = time.monotonic()
      report.log(f"So far: {summary(progress)}.")
  return "Cancelled.", 'warning'


def stats(model: Optional[str]) -> dict:
  """
  For admins (Admin → Settings → Smart search): the inputs smart search covers, how many are indexed with `model`
  (by source), waiting, or skipped (by reason, file extension, with examples); per project; other models' rows.
  """
  projects, params = embeddings.projects_filter('ti.id')
  retry_before = utcnow() - datetime.timedelta(days=schedule_params()['retry_after_days'])
  values = {"model": model or '', "retry_before": retry_before, "final": list(FINAL), **params}
  state = f"""CASE WHEN e.embedding IS NOT NULL THEN 'indexed'
                   WHEN e.test_input_id IS NOT NULL THEN 'skipped'
                   WHEN ti.file_missing_since IS NOT NULL THEN 'missing'
                   ELSE 'waiting' END"""
  rows = db_session.execute(text(f"""
    SELECT {state} AS state, coalesce(e.source, '') AS source, CASE WHEN e.test_input_id IS NULL OR e.embedding IS NOT NULL THEN '' ELSE {REASON_SQL} END AS reason,
           count(*) FILTER (WHERE e.embedding IS NULL AND e.computed_at < :retry_before AND ti.file_missing_since IS NULL
                            AND NOT ({REASON_SQL} = ANY(:final))) AS due,
           count(*) AS count
    FROM test_inputs ti LEFT JOIN input_embeddings e ON e.test_input_id = ti.id AND e.model = :model
    WHERE true {projects}
    GROUP BY 1, 2, 3
  """), values).fetchall()
  total = sum(row.count for row in rows)
  indexed = {"total": 0, "from_files": 0, "from_previews": 0}
  skipped: Dict[str, dict] = {}
  waiting = missing = due = 0
  for row in rows:
    if row.state == 'indexed':
      indexed["total"] += row.count
      indexed["from_previews" if row.source == 'preview' else "from_files"] += row.count
    elif row.state == 'skipped':
      reason = skipped.setdefault(row.reason, {"reason": row.reason, "label": REASONS.get(row.reason, row.reason), "count": 0,
                                               "final": row.reason in FINAL, "extensions": [], "examples": []})
      reason["count"] += row.count
      due += row.due
    elif row.state == 'missing':
      missing += row.count
    else:
      waiting += row.count

  if skipped:
    extension = r"coalesce(lower(substring(ti.path from '\.([A-Za-z0-9]{1,12})$')), '')"
    for row in db_session.execute(text(f"""
      SELECT {REASON_SQL} AS reason, {extension} AS extension, count(*) AS count
      FROM test_inputs ti JOIN input_embeddings e ON e.test_input_id = ti.id AND e.model = :model
      WHERE e.embedding IS NULL {projects}
      GROUP BY 1, 2 ORDER BY 3 DESC
    """), values):
      if row.reason in skipped and len(skipped[row.reason]["extensions"]) < 8:
        skipped[row.reason]["extensions"].append({"extension": row.extension, "count": row.count})
    for row in db_session.execute(text(f"""
      SELECT reason, test_input_id, database, path, error, computed_at FROM (
        SELECT {REASON_SQL} AS reason, e.test_input_id, ti.database, ti.path, e.error, e.computed_at,
               row_number() OVER (PARTITION BY {REASON_SQL} ORDER BY e.computed_at DESC, e.test_input_id DESC) AS rank
        FROM test_inputs ti JOIN input_embeddings e ON e.test_input_id = ti.id AND e.model = :model
        WHERE e.embedding IS NULL {projects}
      ) ranked WHERE rank <= 5
    """), values):
      if row.reason in skipped:
        skipped[row.reason]["examples"].append({"input_id": row.test_input_id, "database": row.database, "path": row.path,
                                                "error": row.error, "computed_at": iso(row.computed_at)})

  patterns = embeddings.project_patterns()
  by_project = []
  for row in db_session.execute(text("""
    SELECT ip.project_id, count(*) AS inputs, count(e.embedding) AS indexed,
           count(*) FILTER (WHERE e.test_input_id IS NOT NULL AND e.embedding IS NULL) AS skipped,
           count(*) FILTER (WHERE e.test_input_id IS NULL AND ti.file_missing_since IS NULL) AS waiting
    FROM input_projects ip JOIN test_inputs ti ON ti.id = ip.test_input_id
    LEFT JOIN input_embeddings e ON e.test_input_id = ti.id AND e.model = :model
    GROUP BY 1 ORDER BY 2 DESC, 1
  """), {"model": model or ''}):
    if embeddings.in_projects(row.project_id, patterns):
      by_project.append({"project_id": row.project_id, "inputs": row.inputs, "indexed": row.indexed,
                         "skipped": row.skipped, "waiting": row.waiting})

  models = [{"model": row.model, "indexed": row.indexed, "skipped": row.skipped, "last_at": iso(row.last_at)}
            for row in db_session.execute(text("""
              SELECT model, count(embedding) AS indexed, count(*) - count(embedding) AS skipped, max(computed_at) AS last_at
              FROM input_embeddings GROUP BY model ORDER BY max(computed_at) DESC
            """))]
  return {
    "model": model,
    "inputs": {"all": db_session.execute(text("SELECT count(*) FROM test_inputs")).scalar() or 0, "covered": total},
    "indexed": indexed,
    "waiting": waiting,
    "to_retry": due,
    "missing_files": missing,
    "skipped": {"total": sum(reason["count"] for reason in skipped.values()),
                "reasons": sorted(skipped.values(), key=lambda reason: -reason["count"])},
    "projects": by_project[:200],
    "projects_total": len(by_project),
    "models": models,
  }


def schedule_params() -> dict:
  """The parameters of the job's schedule (its retry_after_days...), else the defaults"""
  from ..models import JobSchedule
  schedule = JobSchedule.query.filter(JobSchedule.kind == 'index_inputs').order_by(JobSchedule.id).first()
  try:
    return validate(schedule.params or {}) if schedule else validate({})
  except p.ParamsError:
    return validate({})


def retry_skipped(model: str, reasons: Optional[List[str]] = None) -> int:
  """Forgets why inputs were skipped (those of `reasons`, else all): the next run tries them again. The caller commits."""
  where = ""
  values: dict = {"model": model}
  if reasons:
    where, values["reasons"] = f"AND {REASON_SQL} = ANY(:reasons)", list(reasons)
  result = db_session.execute(text(f"""
    DELETE FROM input_embeddings e WHERE e.model = :model AND e.embedding IS NULL {where}
  """), values)
  return rows_changed(result) or 0


def iso(value) -> Optional[str]:
  return value.isoformat() + 'Z' if value is not None else None
