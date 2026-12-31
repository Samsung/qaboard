"""
Storage quotas: limits in bytes on what projects and people store, and the one place every byte a run stores is
admitted, before it is received. Design: docs/design/storage-quotas.md.

A quota limits a *subject* in a *place*:
- subjects: a project, a group of projects (`team/`, or `*`: the sum of its projects), a user (all their projects),
  or a member (a user in one project)
- places: `server` (what the server provides: its disk, and the buckets admins connected for a group or all
  projects) or `bucket` (the bucket a project connected itself: its owners' bill)
Admins set anything; a project's owners set its members' limits, and the limit of their own bucket. Without a row of
its own, a subject gets the most specific default: a row whose scope is a group or `*`, whose user is `*`.
A file is admitted when every subject above it has room: the member, the user, the project, each group.

Usage is storage_usage (ended runs, what deleted runs left) plus what running runs were allowed to send
(storage_admissions): exact sizes, known before the first byte. Once a run ended, what it was allowed to send moves to
storage_received (settle), and storage_usage counts the run for at least that much, whatever size it says: its
data.storage is the client's to write. A run done again stops counting for what its previous attempt stored as soon as
its files are deleted (starts_again): `measure` counts its batch from its runs until storage_usage did. Reading a batch's
runs is slower, so files that fit without it are admitted without it: storage_usage only ever counts too much for them.
- PUT /api/v1/output/<id>/files/<path>: the server's own storage (Content-Length, checked by save_file)
- POST /api/v1/output/<id>/upload-plan: the project's bucket (the size is signed in the URL: the storage refuses another)
- a commit's artifacts, the same two ways (api/commit_artifacts.py): refused over quota, but not counted (no size is
  kept for artifacts: docs/todo/storage.md)
Clients show refusals as they are and stop sending the run's files (qaboard.conventions.Reason.QUOTA_EXCEEDED). Before
that, once a run's files are sent, they show what `left()` says when a limit is nearly full (qaboard/storage_quota.py).
Shared-storage runs write without asking the server: quotas only show them over (the storage's own quotas stop them).
"""
import contextlib
import functools
import logging
import threading
import time
from typing import Dict, Iterable, List, NamedTuple, Optional, Tuple

from sqlalchemy import text

logger = logging.getLogger(__name__)


SUBJECTS = ('project', 'group', 'user', 'member')
PLACES = ('server', 'bucket')
ANYONE = '*'
EVERYTHING = '*'
# how long a process trusts what it read: rows change rarely, usage every few minutes (the jobs worker)
ROWS_TTL = 30
USAGE_TTL = 60
# what a process admitted is written at most this often (seconds): other processes see it then
FLUSH_EVERY = 2
# a process that admitted this share of the room it saw reads usage again before USAGE_TTL: the others fill it too.
# With 4 processes and 16 runs sending at once, 345 MiB went through a limit of 100 MiB without it (tests/realworld/s3)
SHARE_OF_ROOM = 1 / 16
MAX_LIMIT = 10 ** 18


class QuotaError(Exception):
  def __init__(self, message: str, status: int = 400, reason: Optional[str] = None):
    super().__init__(message)
    self.status, self.reason = status, reason


class Refusal(NamedTuple):
  message: str
  # what was exceeded, for programs: {"scope": "member" | "user" | "project" | "group", "id", "place", "limit", "used", "needed"}
  details: dict


class Quota(NamedTuple):
  id: Optional[int]
  subject: str
  scope: str
  user_name: str
  place: str
  limit: Optional[int]
  note: str = ''
  updated_by: Optional[str] = None
  updated_at: Optional[str] = None
  public_id: Optional[str] = None

  @property
  def is_default(self) -> bool:
    return self.user_name == ANYONE or (self.subject in ('project', 'member') and is_group(self.scope))


class Limits(tuple[Quota, ...]):
  """Every limit, found by what it limits: pages show hundreds of meters, and there may be a limit per person and project"""
  @functools.cached_property
  def by_subject(self) -> Dict[tuple, Quota]:
    found: Dict[tuple, Quota] = {}
    for row in self:
      # a user's limit has no scope, a project's has no user
      names = {'user': (row.user_name,), 'project': (row.scope,), 'member': (row.scope, row.user_name)}.get(row.subject)
      if names is not None:
        found.setdefault((row.subject, row.place, *names), row)
    return found

  @functools.cached_property
  def groups(self) -> List[Quota]:
    return [row for row in self if row.subject == 'group' and row.place == 'server']


class Usage(NamedTuple):
  server: int = 0
  bucket: int = 0

  def of(self, place: str) -> int:
    return self.bucket if place == 'bucket' else self.server


def is_group(scope: str) -> bool:
  return scope == EVERYTHING or scope.endswith('/')


def is_own_bucket(bucket) -> bool:
  """A bucket connected for one project (and its sub-projects), not by admins for a group or every project"""
  return bucket is not None and not is_group(bucket.scope)


def human(size) -> str:
  """Decimal units, like the Storage usage page and IT's reports"""
  size = float(size or 0)
  for unit in ('B', 'KB', 'MB', 'GB', 'TB', 'PB'):
    if size < 1000 or unit == 'PB':
      return f"{size:.0f} {unit}" if unit == 'B' else f"{size:.1f}".rstrip('0').rstrip('.') + f" {unit}"
    size /= 1000
  return ''


# ==========================================
# The rows
_lock = threading.Lock()
_rows: dict = {"expires": 0.0, "rows": Limits()}
# (when to read it again, usage as we see it, usage as we read it)
_usage: Dict[tuple, Tuple[float, Usage, Usage]] = {}
# output id => [project, user, server bytes, bucket bytes] admitted here and not written yet
_pending: Dict[int, list] = {}
_flushed_at = 0.0


def invalidate():
  with _lock:
    _rows["expires"] = 0.0
    _usage.clear()


def _engine():
  from .database import engine
  return engine


def of_row(row) -> Quota:
  return Quota(row.id, row.subject, row.scope, row.user_name, row.place, row.limit_bytes, row.note or '', row.updated_by,
               row.updated_at.isoformat() + 'Z' if getattr(row, 'updated_at', None) else None, getattr(row, 'public_id', None))


def quotas() -> Limits:
  """Every limit. Read on its own connection: admission never flushes or ends the request's transaction."""
  now = time.monotonic()
  if now >= _rows["expires"]:
    try:
      with _engine().connect() as connection:
        loaded = Limits(of_row(row) for row in connection.execute(text(
          "SELECT id, subject, scope, user_name, place, limit_bytes, note, updated_by, updated_at, public_id FROM storage_quotas")))
    except Exception as e:  # e.g. before the migration: the server works without
      logger.warning("Could not read the storage quotas: %s", e)
      loaded = Limits()
    _rows.update(expires=now + ROWS_TTL, rows=loaded)
  return _rows["rows"]


def covers(scope: str, project_id: str) -> int:
  """How specifically a scope names a project: 0 when it doesn't"""
  if scope == EVERYTHING:
    return 1
  if scope.endswith('/'):
    return 1 + len(scope) if f"{project_id}/".startswith(scope) else 0
  return 10_000 if scope == project_id else 0


def limits_of(rows) -> Limits:
  return quotas() if rows is None else rows if isinstance(rows, Limits) else Limits(rows)


def scopes_above(project_id: str) -> List[str]:
  """The scopes that cover a project besides its own id, the most specific first: team/sub/, team/, *"""
  path = f"{project_id}/"
  return [*(path[:i + 1] for i in range(len(path) - 1, -1, -1) if path[i] == '/'), EVERYTHING]


def effective(subject: str, project_id: str = '', user_name: str = '', place: str = 'server', rows=None) -> Optional[Quota]:
  """The row that limits a project, a user, or a member: its own, else the most specific default. None: no limit."""
  found = limits_of(rows).by_subject
  if subject == 'user':
    names = [(user_name,), (ANYONE,)]
  elif subject == 'project':
    names = [(scope,) for scope in (project_id, *scopes_above(project_id))]
  elif subject == 'member':
    # a member's own limit names the project: defaults for a group's projects are for everyone there
    own = [] if is_group(project_id) else [(project_id, user_name)]
    names = [*own, *((scope, ANYONE) for scope in (project_id, *scopes_above(project_id)))]
  else:
    return None
  return next((row for name in names if (row := found.get((subject, place, *name))) is not None), None)


def groups_of(project_id: str, rows=None) -> List[Quota]:
  """The group limits above a project, the closest first"""
  found = [row for row in limits_of(rows).groups if covers(row.scope, project_id)]
  return sorted(found, key=lambda row: -covers(row.scope, project_id))


# ==========================================
# Usage
# `runs`: whether there is something to count, even if it takes 0 bytes. Its sum is 0 for projects and users who have nothing left
COUNTED = """
  SELECT project_id, user_name, greatest(bytes - bucket_bytes, 0) + deleted_bytes AS server, bucket_bytes + deleted_bucket_bytes AS bucket, {runs} AS runs
  FROM {table} WHERE ({where})"""
# the same, already added up per project and user, in one or a few rows (storage_totals.SUMS)
TOTALS = "SELECT project_id, user_name, server, bucket, runs + deleted_runs AS runs FROM storage_totals WHERE ({where})"
IN_FLIGHT = "SELECT project_id, user_name, server_bytes, bucket_bytes, 1 FROM storage_admissions WHERE ({where})"
# The batches storage_usage may count too much for: a run of theirs was done again. It's in both tables from its start
# (starts_again) until storage_usage counts it (settle). Runs' `data` would tell too, but reading it for every running
# run is slow.
DONE_AGAIN = """
  SELECT DISTINCT batch_id FROM storage_usage WHERE ({where}) AND batch_id IN (
    SELECT o.batch_id FROM storage_admissions a JOIN storage_received r ON r.output_id = a.output_id JOIN outputs o ON o.id = a.output_id)"""
# What storage_usage will have for these batches once the jobs worker counted them again, like `settle` then its own
# query: the CTE stands for the table of the same name, plus what ended runs were let store and that isn't there yet
COUNTED_AGAIN = """
  WITH storage_received AS (
    SELECT output_id, sum(server_bytes) AS server_bytes, sum(bucket_bytes) AS bucket_bytes FROM (
      SELECT r.output_id, r.server_bytes, r.bucket_bytes FROM storage_received r JOIN outputs o ON o.id = r.output_id WHERE o.batch_id = ANY(:batches)
      UNION ALL
      SELECT a.output_id, a.server_bytes, a.bucket_bytes FROM storage_admissions a JOIN outputs o ON o.id = a.output_id
      WHERE o.batch_id = ANY(:batches) AND o.is_pending IS NOT TRUE
    ) every GROUP BY output_id),
  counted AS (
    SELECT c.project_id, runs.user_name, runs.bytes, runs.bucket_bytes, runs.deleted_bytes, runs.deleted_bucket_bytes
    FROM ({aggregate}) runs JOIN batches b ON b.id = runs.batch_id JOIN ci_commits c ON c.id = b.ci_commit_id)
"""


def _usage_rows(connection, where: str, params: dict, batch_id: Optional[int] = None, quick: bool = False) -> Tuple[str, str, dict]:
  """
  What is stored, as rows (project_id, user_name, server, bucket, runs) to sum: the only place that knows how to count.
  `where` is on project_id and user_name. Returns (the CTEs to put first, the rows' SQL, their parameters).
  Batches with runs done again, and `batch_id`, are counted from their runs: what storage_usage says of them is taken off
  the totals. It's one statement, so what it sees of a batch, there and in the totals, is from before or after the jobs
  worker counts it.
  `quick`: without reading runs. What was deleted of runs done again may still count: enough to say that there is room.
  """
  batches = set() if batch_id is None else {batch_id}
  if not quick:
    batches.update(id for (id,) in connection.execute(text(DONE_AGAIN.format(where=where)), params))
  if not batches:
    return '', f"{TOTALS} UNION ALL {IN_FLIGHT}".format(where=where), params
  from . import buckets
  from .storage_usage import AGGREGATE
  rows = f"""{TOTALS.format(where=where)}
    UNION ALL SELECT project_id, user_name, -server, -bucket, -runs FROM ({COUNTED.format(table='storage_usage', runs='nb_runs + deleted_runs', where=where)} AND batch_id = ANY(:batches)) again
    UNION ALL {IN_FLIGHT.format(where=where)} AND NOT EXISTS (
      SELECT 1 FROM outputs o WHERE o.id = output_id AND o.batch_id = ANY(:batches) AND o.is_pending IS NOT TRUE)
    UNION ALL {COUNTED.format(table='counted', runs='1', where=where)}"""
  return (COUNTED_AGAIN.format(aggregate=AGGREGATE.format(where="o.batch_id = ANY(:batches)")), rows,
          {**params, "batches": sorted(batches), "own_buckets": [b.url for b in buckets.buckets() if is_own_bucket(b)]})


def _where(subject: str, scope: str, user_name: str) -> Tuple[str, dict]:
  from .search import escape_like
  if subject == 'user':
    return "user_name = :user", {"user": user_name}
  if subject == 'member':
    return "project_id = :project AND user_name = :user", {"project": scope, "user": user_name}
  if subject == 'project':
    return "project_id = :project", {"project": scope}
  if scope == EVERYTHING:
    return "TRUE", {}
  return "project_id LIKE :prefix ESCAPE '\\'", {"prefix": escape_like(scope) + '%'}


def measure(connection, subject: str, scope: str = '', user_name: str = '', batch_id: Optional[int] = None, quick: bool = False) -> Usage:
  first, rows, params = _usage_rows(connection, *_where(subject, scope, user_name), batch_id, quick)
  server, bucket = connection.execute(text(f"{first} SELECT coalesce(sum(server), 0), coalesce(sum(bucket), 0) FROM ({rows}) stored"), params).one()
  return Usage(int(server), int(bucket))


def used(subject: str, scope: str = '', user_name: str = '', fresh: bool = False, batch_id: Optional[int] = None, quick: bool = False) -> Usage:
  """
  What a subject stores, with what this process admitted since it last looked. `batch_id`: a batch whose runs just
  ended, whose sizes storage_usage doesn't have yet (with `fresh`). `quick`: may be too much, to look again before
  saying that a limit is full.
  """
  key = (subject, scope, user_name)
  if not fresh and (seen := _looked_at().get(key)) is not None:
    return seen
  now = time.monotonic()
  cached = _usage.get(key)
  if cached and cached[0] > now and not fresh:
    return cached[1]
  flush(force=True)
  with _engine().connect() as connection:
    usage = measure(connection, subject, scope, user_name, batch_id, quick)
  with _lock:
    if len(_usage) > 20_000:
      _usage.clear()
    _usage[key] = (now + USAGE_TTL, usage, usage)
  return usage


def _looked_at() -> Dict[tuple, Usage]:
  """What look_at() read for this request. Apart from _usage: a slow page mustn't hide from admit() what was admitted meanwhile"""
  from flask import g, has_request_context
  return g.setdefault('storage_looked_at', {}) if has_request_context() else {}


def look_at(subjects: Iterable[Tuple[str, str, str]], known: Optional[Dict[tuple, Usage]] = None):
  """
  Reads what many subjects (used()'s first arguments) store, for the used() that follow in the request: a page shows hundreds of
  meters, in a few queries rather than some for each. `known`: what the caller read already, just now.
  """
  found: Dict[tuple, Usage] = dict(known or {})
  names: Dict[str, List[tuple]] = {subject: [] for subject in SUBJECTS}
  for key in dict.fromkeys(subjects):
    if key not in found:
      names[key[0]].append(key)
  flush(force=True)
  with _engine().connect() if any(names.values()) else contextlib.nullcontext() as connection:
    if names['project'] or names['group']:
      where, params = ["project_id = ANY(:projects)"], {"projects": [scope for _, scope, _ in names['project']]}
      for i, (_, scope, _) in enumerate(names['group']):
        of_group, prefix = _where('group', scope, '')
        where.append(of_group.replace(':prefix', f':prefix_{i}'))
        params.update({f"{name}_{i}": value for name, value in prefix.items()})
      projects = {project_id: usage for (project_id,), usage in _measure_by(connection, ('project_id',), ' OR '.join(where), params)}
      found.update({key: projects.get(key[1], Usage()) for key in names['project']})
      found.update({key: group_total(key[1], projects) for key in names['group']})
    if names['user']:
      users = dict(_measure_by(connection, ('user_name',), "user_name = ANY(:users)", {"users": [user for _, _, user in names['user']]}))
      found.update({key: users.get((key[2],), Usage()) for key in names['user']})
    if names['member']:
      # a superset, that indexes serve: the pairs asked for are few
      members = dict(_measure_by(connection, ('project_id', 'user_name'), "project_id = ANY(:projects) AND user_name = ANY(:users)", {
        "projects": sorted({scope for _, scope, _ in names['member']}), "users": sorted({user for _, _, user in names['member']})}))
      found.update({key: members.get(key[1:], Usage()) for key in names['member']})
  _looked_at().update(found)


def total(usages: Iterable[Usage]) -> Usage:
  server = bucket = 0
  for usage in usages:
    server, bucket = server + usage.server, bucket + usage.bucket
  return Usage(server, bucket)


def group_total(scope: str, projects: Dict[str, Usage]) -> Usage:
  """What a group stores, from what each project does: the projects _where counts for it"""
  return total(usage for project_id, usage in projects.items() if scope == EVERYTHING or project_id.startswith(scope))


def _filled_its_share(scope: str, project_id: str, user_name: Optional[str], row: Quota, place: str, size: int) -> bool:
  """Whether this process would admit, since it read a subject's usage, more than its share of the room there was"""
  if scope == 'group' or row.limit is None:
    return False  # what a group stores is read only every USAGE_TTL (docs/todo/storage.md)
  key = {'member': ('member', project_id, user_name or ''), 'user': ('user', '', user_name or ''), 'project': ('project', project_id, '')}[scope]
  cached = _usage.get(key)
  if cached is None:
    return False
  seen, read = cached[1].of(place), cached[2].of(place)
  return seen > read and seen + size - read > max(0, row.limit - read) * SHARE_OF_ROOM


def _count(project_id: str, user_name: str, size: int, place: str, output_id: Optional[int]):
  """This process' view of usage grows with what it admits; other processes see it at the next flush"""
  # only the subjects this file counts for: never a walk of everything cached
  keys = [('project', project_id, ''), ('member', project_id, user_name), ('user', '', user_name),
          *(('group', row.scope, '') for row in groups_of(project_id))]
  with _lock:
    for key in keys:
      cached = _usage.get(key)
      if cached is not None:
        _usage[key] = (cached[0], cached[1]._replace(**{place: cached[1].of(place) + size}), cached[2])
    if output_id is not None:
      entry = _pending.setdefault(output_id, [project_id, user_name, 0, 0])
      entry[2 if place == 'server' else 3] += size


def flush(force: bool = False):
  """Writes what this process admitted, for the other processes. It never fails a request."""
  global _flushed_at
  now = time.monotonic()
  with _lock:
    if not _pending or (not force and now - _flushed_at < FLUSH_EVERY):
      return
    batch = [{"output_id": output_id, "project_id": p, "user_name": u, "server": s, "bucket": b} for output_id, (p, u, s, b) in _pending.items()]
    _pending.clear()
    _flushed_at = now
  try:
    with _engine().begin() as connection:
      # Our own connection: a request that locked its run's row would make us wait for itself. Give up instead.
      connection.execute(text("SET LOCAL lock_timeout = '2s'"))
      # runs deleted meanwhile have nothing to count
      connection.execute(text("""
        INSERT INTO storage_admissions (output_id, project_id, user_name, server_bytes, bucket_bytes, updated_at)
        SELECT :output_id, :project_id, :user_name, greatest(:server, 0), greatest(:bucket, 0), now() WHERE EXISTS (SELECT 1 FROM outputs WHERE id = :output_id)
        ON CONFLICT (output_id) DO UPDATE SET
          server_bytes = greatest(storage_admissions.server_bytes + :server, 0),
          bucket_bytes = greatest(storage_admissions.bucket_bytes + :bucket, 0), updated_at = now()"""), batch)
  except Exception as e:
    logger.warning("Could not save what runs were allowed to send: %s", e)
    # this process still counts them; the others will at a later flush
    with _lock:
      for entry in batch:
        pending = _pending.setdefault(entry["output_id"], [entry["project_id"], entry["user_name"], 0, 0])
        pending[2] += entry["server"]
        pending[3] += entry["bucket"]


def settle(where: str, params: dict):
  """
  Before storage_usage counts the runs `where` selects (on outputs `o`), in its transaction: what the runs that ended
  were allowed to send moves to storage_received, where storage_usage counts it with the run, as the least it stores
  (also for runs that never say their size: killed). Deleted runs count what the server measured they left
  (data.storage_left): what they were allowed to send doesn't count anymore.
  """
  from .database import db_session
  db_session.execute(text(f"""
    DELETE FROM storage_admissions a USING outputs o
    WHERE a.output_id = o.id AND ({where}) AND o.deleted IS TRUE"""), params)
  # In one statement: what a process adds meanwhile to a row is moved with it (the DELETE returns the row it deleted)
  db_session.execute(text(f"""
    WITH ended AS (
      DELETE FROM storage_admissions a USING outputs o
      WHERE a.output_id = o.id AND ({where}) AND o.is_pending IS NOT TRUE
      RETURNING a.output_id, a.server_bytes, a.bucket_bytes)
    INSERT INTO storage_received (output_id, server_bytes, bucket_bytes, updated_at)
    SELECT output_id, server_bytes, bucket_bytes, now() FROM ended
    ON CONFLICT (output_id) DO UPDATE SET
      server_bytes = storage_received.server_bytes + EXCLUDED.server_bytes,
      bucket_bytes = storage_received.bucket_bytes + EXCLUDED.bucket_bytes, updated_at = now()"""), params)


def measured(session, output_id: Optional[int], size: Optional[int]):
  """
  The server measured what a run stores now: after it deleted some or all of the run's files (Output.measure_left),
  or emptied its folder for a new attempt (starts_again). That replaces what the run was allowed to send before. In the
  caller's transaction.
  """
  if output_id is None:
    return
  with _lock:
    _pending.pop(output_id, None)
  session.execute(text("DELETE FROM storage_admissions WHERE output_id = :id"), {"id": output_id})
  if size and size > 0:
    session.execute(text("""
      INSERT INTO storage_received (output_id, server_bytes, bucket_bytes, updated_at) VALUES (:id, :size, 0, now())
      ON CONFLICT (output_id) DO UPDATE SET server_bytes = EXCLUDED.server_bytes, bucket_bytes = 0, updated_at = now()"""),
      {"id": output_id, "size": int(size)})
  else:
    session.execute(text("DELETE FROM storage_received WHERE output_id = :id"), {"id": output_id})


def starts_again(session, output_id: Optional[int], project_id: str, user_name: Optional[str], left: int):
  """
  A run is done again, and the server deleted what its previous attempt stored, but `left`. storage_usage still counts
  that attempt: the run gets its rows now, before it sends anything, for `measure` to know (DONE_AGAIN). In the caller's
  transaction.
  """
  if output_id is None:
    return
  measured(session, output_id, left)
  session.execute(text("""
    INSERT INTO storage_received (output_id, server_bytes, bucket_bytes, updated_at) VALUES (:id, 0, 0, now())
    ON CONFLICT (output_id) DO NOTHING"""), {"id": output_id})
  session.execute(text("""
    INSERT INTO storage_admissions (output_id, project_id, user_name, server_bytes, bucket_bytes, updated_at)
    VALUES (:id, :project, :user, 0, 0, now()) ON CONFLICT (output_id) DO NOTHING"""),
    {"id": output_id, "project": project_id, "user": user_name or ''})


# ==========================================
# Admission
def mode() -> str:
  """report (the default: show who is over, refuse nothing) or enforce (refuse files over quota)"""
  try:
    from .settings import setting
    return setting('storage.quota_mode') or 'report'
  except Exception:
    return 'report'


def warn_at() -> float:
  try:
    from .settings import setting
    return max(1, min(100, int(setting('storage.quota_warn_at') or 80))) / 100
  except Exception:
    return 0.8


def checks(project_id: str, user_name: Optional[str], place: str, rows=None) -> List[Tuple[str, str, Quota]]:
  """The limits a file of this project's run sent by this user must fit in: (scope for clients, its id, the row), the closest first"""
  found = []
  if user_name:
    if (row := effective('member', project_id, user_name, place, rows)) is not None:
      found.append(('member', f"{user_name} in {project_id}", row))
    if place == 'server' and (row := effective('user', '', user_name, place, rows)) is not None:
      found.append(('user', user_name, row))
  if (row := effective('project', project_id, '', place, rows)) is not None:
    found.append(('project', project_id, row))
  if place == 'server':
    found += [('group', row.scope, row) for row in groups_of(project_id, rows)]
  return [found_row for found_row in found if found_row[2].limit is not None]


def usage_of(scope: str, project_id: str, user_name: Optional[str], row: Quota, **how) -> Usage:
  """`how`: like used()"""
  if scope == 'member':
    return used('member', project_id, user_name or '', **how)
  if scope == 'user':
    return used('user', '', user_name or '', **how)
  if scope == 'project':
    return used('project', project_id, '', **how)
  return used('group', row.scope, '', **how)


def public_url() -> str:
  import os
  return (os.environ.get('QABOARD_URL') or '').rstrip('/')


def _in_words(scope: str, project_id: str, user_name: Optional[str], row: Quota, place: str, usage: int) -> Tuple[str, str, str]:
  """For people: (whose limit, and what is used of it; how to free space; whom to ask for more)"""
  where = "its own bucket" if place == 'bucket' else "QA-Board's storage"
  limit = human(row.limit)
  page = f"{public_url()}/storage"
  if scope == 'member':
    what = f"{user_name} can store {limit} in {project_id} ({where}) and uses {human(usage)}"
    ask = f"ask the project's owners for more ({page}/quotas?project={project_id})"
    free = f"delete runs you don't need ({page}/batches?project={project_id})"
  elif scope == 'user':
    what = f"{user_name} can store {limit} in {where}, all projects together, and uses {human(usage)}"
    ask = f"ask QA-Board's administrators for more ({page}/quotas)"
    free = f"delete runs you don't need ({page})"
  elif scope == 'project':
    what = f"The project {project_id} can store {limit} in {where} and uses {human(usage)}"
    ask = ("its owners can raise the limit (Admin → Storage)" if place == 'bucket' else
           f"its owners can ask QA-Board's administrators for more ({page}/quotas?project={project_id})")
    free = f"delete runs nobody needs ({page}/batches?scope=all&project={project_id})"
  else:
    group = "All projects together" if row.scope == EVERYTHING else f"The projects of {row.scope}"
    what = f"{group} can store {limit} in {where} and use {human(usage)}"
    ask = "ask QA-Board's administrators"
    free = f"delete runs nobody needs ({page})"
  return what, free, ask


def refusal_message(scope: str, project_id: str, user_name: Optional[str], row: Quota, place: str, usage: int, size: int) -> str:
  what, free, ask = _in_words(scope, project_id, user_name, row, place, usage)
  return f"{what}: no room for {human(size)} more. To continue, {free}, or {ask}."


def place_of(where: str, bucket=None) -> str:
  """Where bytes count: only a bucket the project connected itself is its own place"""
  return 'bucket' if where == 'bucket' and (bucket is None or is_own_bucket(bucket)) else 'server'


def admit(project_id: str, user_name: Optional[str], size: int, where: str, bucket=None, output_id: Optional[int] = None) -> Optional[Refusal]:
  """
  None if `size` more bytes can be stored for a run of the project sent by `user_name`, else why not.
  `where` is "server", or "bucket" with the `bucket` the bytes go to: only a bucket the project connected itself is
  its own place, the buckets admins provide count as the server's storage.
  Called for every file: it reads the database every USAGE_TTL per subject, more often as its limit fills (SHARE_OF_ROOM),
  and writes at most every FLUSH_EVERY, or when it reads.
  """
  rows = quotas()
  if not rows:
    return None
  place = place_of(where, bucket)
  size = max(0, int(size or 0))
  try:
    for scope, subject_id, row in checks(project_id, user_name, place, rows):
      if row.limit is None:  # checks() has none
        continue
      usage = usage_of(scope, project_id, user_name, row, quick=True, fresh=_filled_its_share(scope, project_id, user_name, row, place, size)).of(place)
      if usage + size > row.limit:
        # before refusing, look again: runs may have been deleted since, or done again
        usage = usage_of(scope, project_id, user_name, row, fresh=True).of(place)
      if usage + size > row.limit:
        details = {"scope": scope, "id": subject_id, "place": place, "limit": row.limit, "used": usage, "needed": size}
        if mode() != 'enforce':
          logger.info("Over quota, not refused (storage.quota_mode: report)", extra={"quota": details, "project": project_id})
          break
        return Refusal(refusal_message(scope, project_id, user_name, row, place, usage, size), details)
    _count(project_id, user_name or '', size, place, output_id)
    flush()
  except Exception as e:
    # quotas never break ingestion: a database hiccup admits
    logger.warning("Could not check the storage quotas of %s: %s: %s", project_id, type(e).__name__, e)
  return None


def release(project_id: str, user_name: Optional[str], size: int, where: str, bucket=None, output_id: Optional[int] = None):
  """A file admit() let in wasn't stored after all (its upload failed): it doesn't count. Never raises."""
  if not quotas():
    return
  try:
    _count(project_id, user_name or '', -max(0, int(size or 0)), place_of(where, bucket), output_id)
    flush()
  except Exception as e:
    logger.warning("Could not release what a run of %s was allowed to send: %s: %s", project_id, type(e).__name__, e)


# ==========================================
# What is left, once a run's files were sent
def left(project_id: str, user_name: Optional[str], where: str, bucket=None, batch_id: Optional[int] = None, size: Optional[int] = None) -> Optional[dict]:
  """
  For who just sent the files of a run of this batch: the limit with the least room left among those that apply to them
  and are at least `warn_at()` full, with a message that says what to do. None when there is none. `where` and
  `bucket`: like admit(). `size`: the run's, None when all the batch's runs ended. It says what a refusal would,
  before it happens. Never raises.
  With the project's own bucket, both places count: the server keeps the runs' logs and small files.
  Usage is read again: the caches are up to USAGE_TTL old, and other processes received some of the files. But for
  groups that are far from their limit in this process' view: they are read less often (docs/todo/storage.md).
  """
  rows = quotas()
  if not rows:
    return None
  try:
    place = place_of(where, bucket)
    threshold, nearly_full = warn_at(), []
    for limited, scope, subject_id, row in [(p, *check) for p in dict.fromkeys((place, 'server')) for check in checks(project_id, user_name, p, rows)]:
      if row.limit is None:  # checks() has none
        continue
      nearly = threshold * row.limit
      if size is not None and usage_of(scope, project_id, user_name, row, fresh=scope != 'group', quick=True).of(limited) + size < nearly:
        # most runs: the batch isn't read
        continue
      usage = usage_of(scope, project_id, user_name, row, fresh=True, batch_id=batch_id).of(limited)
      state = meter(scope, subject_id, limited, usage, row)["state"]
      if state in ('warning', 'over'):
        nearly_full.append((row.limit - usage, limited, scope, subject_id, row, usage, state))
    if not nearly_full:
      return None
    # the closest limit first when they have as much room
    room, place, scope, subject_id, row, usage, state = min(nearly_full, key=lambda found: found[0])
    enforced = mode() == 'enforce'
    return {"scope": scope, "id": subject_id, "place": place, "limit": row.limit, "used": usage, "left": max(0, room), "state": state,
            "mode": 'enforce' if enforced else 'report', "message": left_message(scope, project_id, user_name, row, place, usage, enforced)}
  except Exception as e:
    logger.warning("Could not tell what is left of the storage quotas of %s: %s: %s", project_id, type(e).__name__, e)
    return None


def left_message(scope: str, project_id: str, user_name: Optional[str], row: Quota, place: str, usage: int, enforced: bool) -> str:
  what, free, ask = _in_words(scope, project_id, user_name, row, place, usage)
  limit = row.limit or 0  # never None here: checks()
  room = limit - usage
  if room > 0:
    # rounded down: nearly full isn't full
    said = f"{what} ({min(99, int(100 * usage / limit))}%), {human(room)} left"
  elif enforced:
    said = f"{what}: it's full, new files will be refused"
  else:
    said = f"{what}: it's {f'{human(-room)} over' if room < 0 else 'full'}. This server only reports it, and still takes files"
  return f"{said}. To make room, {free}, or {ask}."


# ==========================================
# What people see
def meter(scope: str, subject_id: str, place: str, usage: int, row: Optional[Quota], own: bool = True) -> dict:
  """A usage and its limit, as the web app shows them. `own`: the limit is this subject's, not a default."""
  limit = row.limit if row is not None else None
  ratio = (usage / limit if limit else (1.0 if usage > 0 else 0.0)) if limit is not None else None
  state = 'unlimited' if limit is None or ratio is None else 'over' if usage >= limit else 'warning' if ratio >= warn_at() else 'ok'
  return {
    "subject": scope, "id": subject_id, "place": place, "used": int(usage), "limit": limit, "ratio": ratio, "state": state,
    "source": None if row is None else {"id": row.id, "public_id": row.public_id, "subject": row.subject, "scope": row.scope, "user_name": row.user_name, "default": not own,
                                         "note": row.note, "updated_by": row.updated_by, "updated_at": row.updated_at},
  }


def is_own(row: Optional[Quota], subject: str, scope: str = '', user_name: str = '') -> bool:
  return row is not None and row.subject == subject and row.scope == scope and row.user_name == user_name


def project_meter(project_id: str, place: str = 'server', rows=None) -> dict:
  row = effective('project', project_id, '', place, rows)
  return meter('project', project_id, place, used('project', project_id).of(place), row, is_own(row, 'project', project_id))


def member_meter(project_id: str, user_name: str, place: str = 'server', rows=None, usage: Optional[int] = None) -> dict:
  row = effective('member', project_id, user_name, place, rows)
  usage = used('member', project_id, user_name).of(place) if usage is None else usage
  return {**meter('member', user_name, place, usage, row, is_own(row, 'member', project_id, user_name)), "project": project_id}


def user_meter(user_name: str, rows=None, usage: Optional[int] = None) -> dict:
  row = effective('user', '', user_name, 'server', rows)
  usage = used('user', '', user_name).server if usage is None else usage
  return meter('user', user_name, 'server', usage, row, is_own(row, 'user', '', user_name))


def group_meters(project_id: str, rows=None) -> list:
  return [meter('group', row.scope, 'server', used('group', row.scope).server, row) for row in groups_of(project_id, rows)]


def _measure_by(connection, columns: Tuple[str, ...], where: str, params: dict, order: str = '') -> List[Tuple[tuple, Usage]]:
  """What is stored, like measure(), for each value of `columns`"""
  first, rows, params = _usage_rows(connection, where, params)
  keys = ', '.join(columns)
  return [(tuple(key), Usage(int(server), int(bucket))) for *key, server, bucket in connection.execute(text(f"""{first}
    SELECT {keys}, sum(server)::bigint, sum(bucket)::bigint FROM ({rows}) stored GROUP BY {keys} HAVING sum(runs) > 0 {order}"""), params)]


def usage_by(column: str, where: str, params: dict, limit: Optional[int] = 500) -> List[Tuple[str, Usage]]:
  """Usage per project or per user (`column`), the biggest first, with what running runs sent. `limit` None: all of them"""
  assert column in ('project_id', 'user_name')
  from .database import db_session
  found = _measure_by(db_session, (column,), where, {**params, "limit": limit}, "ORDER BY sum(server) + sum(bucket) DESC LIMIT :limit")
  return [(key, usage) for (key,), usage in found]


# ==========================================
# Changes. Callers check who asks, audit and commit.
def parse_limit(value) -> Optional[int]:
  """Bytes, or None for "no limit" """
  if value is None:
    return None
  if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or value > MAX_LIMIT:
    raise QuotaError("`limit` is a size in bytes, or null for no limit.")
  return int(value)


def clean_subject(subject, scope, user_name, place) -> Tuple[str, str, str, str]:
  """A valid (subject, scope, user, place), or a QuotaError saying what is wrong"""
  from .access.policy import is_valid_project_id
  if subject not in SUBJECTS:
    raise QuotaError(f"`subject` is one of {', '.join(SUBJECTS)}.")
  place = place or 'server'
  if place not in PLACES:
    raise QuotaError(f"`place` is one of {', '.join(PLACES)}.")
  scope = (scope or '').strip() if isinstance(scope, str) else ''
  user_name = (user_name or '').strip() if isinstance(user_name, str) else ''
  if subject == 'user':
    scope = ''
    if not user_name:
      raise QuotaError("Whose limit? `user_name` is a user's name, or * for everyone's default.")
  else:
    if not scope:
      raise QuotaError("`scope` is a project, a group of projects (team/), or * for all projects.")
    if scope != EVERYTHING:
      trailing = scope.endswith('/')
      scope = scope.strip('/')
      if not is_valid_project_id(scope):
        raise QuotaError(f"{scope} isn't a project's or a group's name.")
      scope += '/' if trailing else ''
    if subject == 'group' and not is_group(scope):
      raise QuotaError("A group's limit is for the sum of its projects: name it with a final slash (team/), or * for all projects. For one project, set the project's limit.")
    if subject in ('project', 'group'):
      user_name = ''
    elif not user_name:
      raise QuotaError("Whose limit? `user_name` is a user's name, or * for the default of everyone in the project.")
    elif user_name != ANYONE and is_group(scope):
      raise QuotaError("For several projects, only the default of everyone can be set (`user_name`: *): a person's limit is set per project, or for all their projects (subject: user).")
  if place == 'bucket' and (subject in ('group', 'user') or is_group(scope)):
    raise QuotaError("Limits on a project's own bucket are set per project: for the project, or its members.")
  if len(user_name) > 200 or len(scope) > 500:
    raise QuotaError("That name is too long.")
  return subject, scope, user_name, place


def describe(subject: str, scope: str, user_name: str, place: str = 'server') -> str:
  """A limit's subject, for people: emails, the audit log"""
  where = " (own bucket)" if place == 'bucket' else ''
  group = "all projects" if scope == EVERYTHING else f"the projects of {scope}"
  if subject == 'user':
    return ("each user, all projects together" if user_name == ANYONE else f"{user_name}, all projects together") + where
  if subject == 'group':
    return f"{group}, together" + where
  if subject == 'project':
    return (f"each project of {'the server' if scope == EVERYTHING else scope}" if is_group(scope) else scope) + where
  if user_name == ANYONE:
    return (f"each user in each of {group}" if is_group(scope) else f"each user in {scope}") + where
  return f"{user_name} in {scope}" + where


def set_quota(session, subject: str, scope: str, user_name: str, place: str, limit: Optional[int], by: Optional[str] = None, note: Optional[str] = None, remove: bool = False):
  """Sets, or removes, one limit. Returns (before, after) as {"limit", "note"} or None."""
  from .models import StorageQuota
  from . import clock
  row = StorageQuota.query.filter_by(subject=subject, scope=scope, user_name=user_name, place=place).one_or_none()
  before = {"limit": row.limit_bytes, "note": row.note} if row is not None else None
  if remove:
    if row is not None:
      session.delete(row)
    return before, None
  if row is None:
    row = StorageQuota(subject=subject, scope=scope, user_name=user_name, place=place)
    session.add(row)
  row.limit_bytes = limit
  if note is not None:
    row.note = str(note).strip()[:500]
  row.updated_by, row.updated_at = by, clock.utcnow()
  return before, {"limit": row.limit_bytes, "note": row.note or ''}


# ==========================================
# Costs: an estimate, from the price admins and owners give. We can't know a bucket's bill: storage classes,
# discounts, requests and egress aren't ours to see.
def price_of(bucket=None) -> Optional[float]:
  """Per TB (1000⁴ bytes) and month: the bucket's own price, else the server's"""
  try:
    if bucket is not None and (bucket.options or {}).get('price_per_tb_month') is not None:
      return float(bucket.options['price_per_tb_month'])
    from .settings import setting
    value = setting('storage.price_per_tb_month')
    return float(value) if value not in (None, '') else None
  except Exception:
    return None


def currency() -> str:
  try:
    from .settings import setting
    return setting('storage.currency') or 'USD'
  except Exception:
    return 'USD'


def monthly_cost(size: int, price: Optional[float]) -> Optional[float]:
  return None if price is None else round(size / 1000 ** 4 * price, 2)
