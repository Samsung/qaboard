"""
How much storage runs use: per batch and per user who ran them, in the `storage_usage` table, so that users see
their usage across projects, batches, commits, branches and folders without adding up millions of runs.

- The size of a run is what `qa` measured when it ended: Output.data.storage (bytes), but at least what the server let
  it store, for runs that sent their files to the server (storage_received: RUN_SIZE). Deleted runs count what the
  server measured they left (data.storage_left).
- The table is kept up to date by the jobs worker (backend/jobs/worker.py): every few minutes, the batches of commits
  with new runs. Changes made through QA-Board (deletions, moves...) refresh their batches right away. A full rebuild
  (the "storage_usage" job) catches the rest, e.g. nightly.
- A row's `folder` is the folder that contains all its runs: users find the runs there, and quota alerts name folders.

Nothing here depends on the web framework: api/storage.py is a thin layer over these functions.
"""
import json
import logging
import os
import re
import datetime
from backend import clock
from typing import Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import text

from .database import db_session
from .public_ids import parse_ref, id_of, commit_id_of, commit_key
from .search import escape_like

logger = logging.getLogger(__name__)


CHUNK = 2_000


def utcnow():
  return clock.utcnow()


def common_folder(batch_dir: Optional[str], has_default_dirs: bool, min_override: Optional[str], max_override: Optional[str]) -> Optional[str]:
  """
  The folder containing all the runs of a group: those saved in the batch's folder, and those saved elsewhere.
  The common prefix of many paths is the common prefix of the smallest and largest, in alphabetical order.
  """
  paths = []
  if has_default_dirs and batch_dir:
    paths.append(str(batch_dir))
  if min_override and max_override:
    if min_override == max_override:
      paths.append(min_override.rstrip('/') or '/')
    else:
      prefix = os.path.commonprefix([min_override, max_override])
      # "/a/b/run1" and "/a/b/run2" share "/a/b/run": the folder is "/a/b"
      folder = prefix.rstrip('/') if prefix.endswith('/') else os.path.dirname(prefix)
      paths.append(folder or '/')
  paths = [p for p in paths if p.startswith('/')]
  if not paths:
    return None
  try:
    return os.path.commonpath(paths)
  except ValueError:
    return None


SIZE = "CASE WHEN o.data->>'{key}' ~ '^[0-9]+(\\.[0-9]+)?$' THEN (o.data->>'{key}')::numeric END"
# Whose a run is: the account that sent it when the server knows it, else the name it claims. Quotas refuse files by
# the sender's account: usage must count the same person, or claiming a colleague's name would spend their quota.
RUN_USER = "coalesce(o.data->'submitted_by'->>'user_name', o.data->>'user', '')"
# In a bucket the project connected itself: runs not moved there yet count with the size they said
IN_OWN_BUCKET = "EXISTS (SELECT 1 FROM unnest(CAST(:own_buckets AS text[])) own WHERE starts_with(o.storage_url, own))"
# What the server let the run store (storage_received, quotas.settle): the run counts for at least that much, whatever
# size it says. Runs in their project's own bucket keep the size they said: the server measures that bucket
# (data.storage_bucket), and overwritten files, counted again when received, would count in the server's storage.
RECEIVED = "(r.server_bytes + r.bucket_bytes)"
RUN_SIZE = ("CASE WHEN " + IN_OWN_BUCKET + " THEN coalesce(" + SIZE.format(key='storage') + ", " + RECEIVED + ")"
            " ELSE greatest(" + SIZE.format(key='storage') + ", " + RECEIVED + ") END")
AGGREGATE = """
  SELECT o.batch_id,
         """ + RUN_USER + """ AS user_name,
         count(*) FILTER (WHERE o.deleted IS NOT TRUE) AS nb_runs,
         coalesce(sum(""" + RUN_SIZE + """) FILTER (WHERE o.deleted IS NOT TRUE), 0)::bigint AS bytes,
         count(*) FILTER (WHERE o.deleted IS TRUE) AS deleted_runs,
         coalesce(sum(""" + SIZE.format(key='storage_left') + """) FILTER (WHERE o.deleted IS TRUE), 0)::bigint AS deleted_bytes,
         count(*) FILTER (WHERE o.deleted IS TRUE AND (o.data->>'storage_left') IS NULL) AS deleted_unmeasured,
         coalesce(sum(CASE WHEN """ + IN_OWN_BUCKET + """ THEN coalesce(""" + SIZE.format(key='storage_bucket') + """, """ + SIZE.format(key='storage') + """, r.bucket_bytes) END) FILTER (WHERE o.deleted IS NOT TRUE), 0)::bigint AS bucket_bytes,
         coalesce(sum(CASE WHEN """ + IN_OWN_BUCKET + """ THEN """ + SIZE.format(key='storage_bucket') + """ END) FILTER (WHERE o.deleted IS TRUE), 0)::bigint AS deleted_bucket_bytes,
         max(o.created_date) AS last_run_at,
         min(o.output_dir_override) AS min_override,
         max(o.output_dir_override) AS max_override,
         bool_or(o.output_dir_override IS NULL) AS has_default_dirs
  FROM outputs o LEFT JOIN storage_received r ON r.output_id = o.id
  WHERE {where}
  GROUP BY o.batch_id, """ + RUN_USER + """
"""

# {column of storage_usage: its type}, as we save them
COLUMNS = {
  "batch_id": "integer", "user_name": "text", "project_id": "text", "ci_commit_id": "integer", "hexsha": "text", "branch": "text",
  "batch_label": "text", "nb_runs": "integer", "bytes": "bigint", "folder": "text", "last_run_at": "timestamp", "updated_at": "timestamp",
  "deleted_runs": "integer", "deleted_bytes": "bigint", "deleted_unmeasured": "integer", "bucket_bytes": "bigint", "deleted_bucket_bytes": "bigint",
}
UPSERT = text(f"""
  INSERT INTO storage_usage ({', '.join(COLUMNS)})
  SELECT {', '.join(COLUMNS)} FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r ({', '.join(f'{name} {type}' for name, type in COLUMNS.items())})
  ON CONFLICT (batch_id, user_name) DO UPDATE SET {', '.join(f'{name} = EXCLUDED.{name}' for name in COLUMNS if name not in ('batch_id', 'user_name'))}
""")
# rows per statement
UPSERT_ROWS = 5_000


def _refresh(where: str, params: dict, delete_where: str):
  """Recomputes the rows of the batches that `where` selects (on outputs `o`), and deletes those of `delete_where`"""
  from .models import Batch
  from . import buckets, quotas
  own_buckets = [b.url for b in buckets.buckets() if quotas.is_own_bucket(b)]
  # first: what ended runs were allowed to send is then counted with them, in this transaction
  quotas.settle(where, params)
  rows = db_session.execute(text(AGGREGATE.format(where=where)), {**params, "own_buckets": own_buckets}).mappings().all()
  batch_ids = sorted({r['batch_id'] for r in rows})
  meta = {}
  if batch_ids:
    for batch_id, label, batch_dir_override, commit_id, hexsha, branch, project_id in db_session.execute(text("""
        SELECT b.id, b.label, b.batch_dir_override, c.id, c.hexsha, c.branch, c.project_id
        FROM batches b JOIN ci_commits c ON c.id = b.ci_commit_id
        WHERE b.id = ANY(:ids)"""), {"ids": batch_ids}):
      meta[batch_id] = {"label": label or 'default', "batch_dir": batch_dir_override, "ci_commit_id": commit_id,
                        "hexsha": hexsha, "branch": branch, "project_id": project_id}
  # The folders of batches, by QA-Board's conventions, need their project's settings
  need_dirs = [b for b in {r['batch_id'] for r in rows if r['has_default_dirs']} if b in meta and not meta[b]['batch_dir']]
  for start in range(0, len(need_dirs), 500):
    for batch in Batch.query.filter(Batch.id.in_(need_dirs[start:start + 500])):
      try:
        meta[batch.id]['batch_dir'] = str(batch.batch_dir)
      except Exception:
        pass
  now = utcnow()
  values = [{
    "batch_id": r['batch_id'], "user_name": r['user_name'], "project_id": m['project_id'], "ci_commit_id": m['ci_commit_id'],
    "hexsha": m['hexsha'], "branch": m['branch'], "batch_label": m['label'], "nb_runs": r['nb_runs'], "bytes": r['bytes'],
    "folder": common_folder(m['batch_dir'], r['has_default_dirs'], r['min_override'], r['max_override']),
    "last_run_at": r['last_run_at'], "updated_at": now,
    "deleted_runs": r['deleted_runs'], "deleted_bytes": r['deleted_bytes'], "deleted_unmeasured": r['deleted_unmeasured'],
    "bucket_bytes": r['bucket_bytes'], "deleted_bucket_bytes": r['deleted_bucket_bytes'],
  } for r in rows if (m := meta.get(r['batch_id']))]
  # Rows that stay are updated, in statements of many rows: the totals (backend/storage_totals.py) get a row per project
  # and user of each statement, and none when nothing changed
  db_session.execute(text(f"""
    DELETE FROM storage_usage WHERE {delete_where} AND NOT EXISTS (
      SELECT 1 FROM unnest(CAST(:kept_batches AS integer[]), CAST(:kept_users AS text[])) AS kept (batch_id, user_name)
      WHERE kept.batch_id = storage_usage.batch_id AND kept.user_name = storage_usage.user_name)"""),
    {**params, "kept_batches": [v['batch_id'] for v in values], "kept_users": [v['user_name'] for v in values]})
  # always in the same order: two refreshes of the same batches wait for each other, they don't deadlock
  values.sort(key=lambda v: (v['batch_id'], v['user_name']))
  for start in range(0, len(values), UPSERT_ROWS):
    db_session.execute(UPSERT, {"rows": json.dumps(values[start:start + UPSERT_ROWS], default=str)})
  db_session.commit()
  return len(values)


def refresh_batches(batch_ids: Iterable[Optional[int]]) -> int:
  """Recomputes the usage of these batches, e.g. after deleting runs. Commits."""
  ids = sorted({int(i) for i in batch_ids if i is not None})
  count = 0
  for start in range(0, len(ids), CHUNK):
    chunk = ids[start:start + CHUNK]
    count += _refresh("o.batch_id = ANY(:ids)", {"ids": chunk}, "batch_id = ANY(:ids)")
  return count


def refresh_soon(batch_ids: Iterable[Optional[int]] = (), commit_ids: Iterable[int] = ()):
  """After changes in the web app (deletions, moves...): users see them right away. It never fails the change itself."""
  try:
    refresh_batches(batch_ids)
    refresh_commits(commit_ids)
  except Exception as e:
    db_session.rollback()
    logger.warning("Could not update the storage usage: %s", e)


def refresh_commits(commit_ids: Iterable[int]) -> int:
  commit_ids = sorted({int(i) for i in commit_ids if i is not None})
  if not commit_ids:
    return 0
  batch_ids = [i for (i,) in db_session.execute(text("SELECT id FROM batches WHERE ci_commit_id = ANY(:ids)"), {"ids": commit_ids})]
  # batches that were deleted are removed by the foreign key; those left without runs here
  count = refresh_batches(batch_ids)
  db_session.execute(text("DELETE FROM storage_usage WHERE ci_commit_id = ANY(:ids) AND NOT (batch_id = ANY(:batch_ids))"), {"ids": commit_ids, "batch_ids": batch_ids})
  db_session.commit()
  return count


def refresh_range(start_id: int, end_id: int) -> int:
  """Recomputes the batches with ids in [start_id, end_id): what a full rebuild does, chunk by chunk"""
  return _refresh("o.batch_id >= :start AND o.batch_id < :end", {"start": start_id, "end": end_id}, "batch_id >= :start AND batch_id < :end")


def refresh_recent(since: datetime.datetime) -> int:
  """The batches of the commits that got runs since then (CiCommit.latest_output_datetime is indexed)"""
  commit_ids = [i for (i,) in db_session.execute(text("SELECT id FROM ci_commits WHERE latest_output_datetime >= :since"), {"since": since})]
  return refresh_commits(commit_ids)


def max_batch_id() -> int:
  return db_session.execute(text("SELECT coalesce(max(id), 0) FROM batches")).scalar_one()


def updated_at() -> Optional[datetime.datetime]:
  return db_session.execute(text("SELECT max(updated_at) FROM storage_usage")).scalar()


# --- queries ---

def normalize_folder(folder: Optional[str]) -> Optional[str]:
  """"/algo/x/ " => "/algo/x". Only absolute paths."""
  if not folder:
    return None
  folder = folder.strip().replace('\\', '/')
  folder = re.sub(r'/+', '/', folder)
  if not folder.startswith('/'):
    raise ValueError("The folder must be an absolute path, e.g. /algo/project/outputs/alice")
  return folder.rstrip('/') or '/'


# Projects people choose: ids, or patterns with * (anything, slashes too) and ? (one character), like the jobs'
# (jobs/params.py matches, fnmatch): "monorepo/*" is every project of a monorepo
MAX_PROJECT_PATTERNS = 200


def is_pattern(project: str) -> bool:
  return '*' in project or '?' in project


def glob_like(pattern: str) -> str:
  """A project pattern as a LIKE pattern, with ESCAPE '\\'"""
  return escape_like(pattern).replace('*', '%').replace('?', '_')


def projects_condition(column: str, projects: List[str], name: str = 'projects'):
  """SQL on `column` for the projects (ids and patterns), and its parameters"""
  exact = [p for p in projects if not is_pattern(p)]
  patterns = [p for p in projects if is_pattern(p)]
  conditions, params = [], {}
  if exact:
    conditions.append(f"{column} = ANY(:{name})")
    params[name] = exact
  for i, pattern in enumerate(patterns):
    conditions.append(f"{column} LIKE :{name}_{i} ESCAPE '\\'")
    params[f"{name}_{i}"] = glob_like(pattern)
  return f"({' OR '.join(conditions)})", params


class Filters:
  """What users choose: whose runs, which projects (ids or patterns), which folder, which branch, how old"""
  def __init__(self, user: Optional[str] = None, projects: Optional[List[str]] = None, allowed_projects: Optional[List[str]] = None,
               folder: Optional[str] = None, branch: Optional[str] = None, older_than_days: Optional[int] = None, search: Optional[str] = None):
    self.user = user
    self.projects = list(dict.fromkeys(projects or []))
    if len(self.projects) > MAX_PROJECT_PATTERNS:
      raise ValueError(f"At most {MAX_PROJECT_PATTERNS} projects or patterns")
    self.allowed_projects = allowed_projects  # None: all
    self.folder = normalize_folder(folder)
    self.branch = branch or None
    self.older_than_days = older_than_days
    self.search = (search or '').strip() or None

  def where(self, alias='u'):
    """SQL conditions and their parameters"""
    conditions, params = ["TRUE"], {}
    if self.user is not None:
      conditions.append(f"{alias}.user_name = :user")
      params['user'] = self.user
    if self.projects:
      condition, projects_params = projects_condition(f"{alias}.project_id", self.projects)
      conditions.append(condition)
      params.update(projects_params)
    if self.allowed_projects is not None:
      conditions.append(f"{alias}.project_id = ANY(:allowed_projects)")
      params['allowed_projects'] = self.allowed_projects
    if self.folder:
      # in the folder, or in a parent folder: then only some of its runs may be in the folder
      if self.folder == '/':
        conditions.append(f"{alias}.folder LIKE '/%'")
      else:
        conditions.append(f"({alias}.folder = :folder OR {alias}.folder LIKE :folder_like ESCAPE '\\' OR :folder LIKE ({alias}.folder || '/%'))")
        params['folder'] = self.folder
        params['folder_like'] = escape_like(self.folder) + '/%'
    if self.branch:
      conditions.append(f"({alias}.branch = :branch OR {alias}.branch = 'origin/' || :branch)")
      params['branch'] = self.branch
    if self.older_than_days:
      conditions.append(f"{alias}.last_run_at < :older_than")
      params['older_than'] = utcnow() - datetime.timedelta(days=self.older_than_days)
    if self.search:
      conditions.append(f"({alias}.project_id ILIKE :search ESCAPE '\\' OR {alias}.branch ILIKE :search ESCAPE '\\' OR {alias}.batch_label ILIKE :search ESCAPE '\\' OR {alias}.hexsha LIKE :search_sha ESCAPE '\\')")
      params['search'] = f"%{escape_like(self.search)}%"
      params['search_sha'] = f"{escape_like(self.search.lower())}%"
    return " AND ".join(conditions), params

  @property
  def of_totals(self) -> bool:
    """Whether where() is only on whose runs, and which projects: storage_totals has them (backend/storage_totals.py)"""
    return not (self.folder or self.branch or self.older_than_days or self.search)

  def partial_sql(self, alias='u'):
    """Rows whose runs are only partly in the folder: their folder is a parent of it"""
    if not self.folder or self.folder == '/':
      return "FALSE"
    return f"({alias}.folder IS DISTINCT FROM :folder AND :folder LIKE ({alias}.folder || '/%'))"


# A batch is on one commit, and a commit in one project: what's counted per commit or project adds up. Counting the
# DISTINCT batches of each commit is much faster on big servers than sorting everything for those of the whole selection
# (index ix_storage_usage_commit_batches).
LIVE_BY_COMMIT = """
  SELECT ci_commit_id, min(project_id) AS project_id, count(DISTINCT batch_id) AS batches
  FROM storage_usage u WHERE {where} AND u.nb_runs > 0 GROUP BY ci_commit_id"""


def totals(filters: Filters) -> dict:
  where, params = filters.where()
  table, runs = ('storage_totals', 'runs') if filters.of_totals else ('storage_usage', 'nb_runs')
  row = db_session.execute(text(f"""
    SELECT * FROM (
      SELECT coalesce(sum(bytes), 0), coalesce(sum(runs), 0), count(*) FILTER (WHERE runs > 0),
             coalesce(sum(deleted_runs), 0), coalesce(sum(deleted_bytes), 0), coalesce(sum(deleted_unmeasured), 0)
      FROM (
        SELECT sum(bytes) AS bytes, sum({runs}) AS runs, sum(deleted_runs) AS deleted_runs, sum(deleted_bytes) AS deleted_bytes,
               sum(deleted_unmeasured) AS deleted_unmeasured
        FROM {table} u WHERE {where} GROUP BY project_id) p) sums, (
      SELECT coalesce(sum(batches), 0), count(*) FROM ({LIVE_BY_COMMIT.format(where=where)}) c) live"""), params).one()
  size, runs, projects, deleted_runs, deleted_bytes, unmeasured, batches, commits = map(int, row)
  return {"bytes": size, "runs": runs, "batches": batches, "commits": commits, "projects": projects,
          "deleted": {"runs": deleted_runs, "bytes": deleted_bytes, "unmeasured": unmeasured}}


def totals_by_project(filters: Filters, limit=500) -> Tuple[dict, list]:
  """(totals(), the same per project, the biggest first, at most `limit`), read once"""
  where, params = filters.where()
  rows = db_session.execute(text(f"""
    WITH sums AS (
      SELECT project_id, sum(bytes) AS bytes, sum(nb_runs) AS runs, max(last_run_at) AS last_run_at,
             sum(deleted_runs) AS deleted_runs, sum(deleted_bytes) AS deleted_bytes, sum(deleted_unmeasured) AS deleted_unmeasured
      FROM storage_usage u WHERE {where} GROUP BY project_id
    ), live AS (
      SELECT project_id, sum(batches) AS batches, count(*) AS commits FROM ({LIVE_BY_COMMIT.format(where=where)}) c
      GROUP BY project_id
    )
    SELECT project_id, bytes, runs, coalesce(batches, 0) AS batches, coalesce(commits, 0) AS commits, last_run_at, deleted_runs, deleted_bytes, deleted_unmeasured
    FROM sums LEFT JOIN live USING (project_id) ORDER BY bytes DESC, deleted_bytes DESC"""), params).all()
  add = lambda name: int(sum(getattr(r, name) for r in rows))
  return {
    "bytes": add('bytes'), "runs": add('runs'), "batches": add('batches'), "commits": add('commits'), "projects": sum(1 for r in rows if r.runs > 0),
    "deleted": {"runs": add('deleted_runs'), "bytes": add('deleted_bytes'), "unmeasured": add('deleted_unmeasured')},
  }, [{
    "project_id": r.project_id, "bytes": int(r.bytes), "runs": int(r.runs), "batches": int(r.batches), "commits": int(r.commits), "last_run_at": iso(r.last_run_at),
    "deleted": {"runs": int(r.deleted_runs), "bytes": int(r.deleted_bytes)},
  } for r in rows[:limit]]


def by_user(filters: Filters, limit=20) -> Tuple[list, int]:
  """Who uses the most, with their biggest project, to see where it goes: (the first `limit`, how many people there are)"""
  where, params = filters.where()
  # a user has one row per batch
  top = db_session.execute(text(f"""
    SELECT user_name, sum(bytes) AS bytes, sum(nb_runs) AS runs, count(*) AS batches, max(last_run_at) AS last_run_at, count(*) OVER () AS users
    FROM storage_usage u WHERE {where} AND u.nb_runs > 0
    GROUP BY user_name ORDER BY sum(bytes) DESC LIMIT :limit"""), {**params, "limit": limit}).all()
  # their projects: only for those we show
  projects = {name: more for name, *more in db_session.execute(text(f"""
    SELECT name, theirs.* FROM unnest(CAST(:names AS text[])) name, LATERAL (
      SELECT sum(commits), count(*), (array_agg(project_id ORDER BY bytes DESC))[1], max(bytes) FROM (
        SELECT project_id, sum(bytes) AS bytes, count(DISTINCT ci_commit_id) AS commits
        FROM storage_usage u WHERE {where} AND u.nb_runs > 0 AND u.user_name = name
        GROUP BY project_id) p) theirs"""), {**params, "names": [r.user_name for r in top]})} if top else {}
  return [{"user_name": r.user_name, "bytes": int(r.bytes), "runs": int(r.runs), "batches": int(r.batches), "commits": int(commits), "projects": nb_projects,
           "last_run_at": iso(r.last_run_at), "top_project": {"project_id": biggest, "bytes": int(biggest_bytes)}}
          for r in top if r.user_name in projects for commits, nb_projects, biggest, biggest_bytes in [projects[r.user_name]]], top[0].users if top else 0


GROUPS = ('batch', 'commit', 'branch')
SORTS = {
  'size': 'bytes DESC',
  'oldest': 'last_run_at ASC NULLS FIRST',
  'newest': 'last_run_at DESC NULLS LAST',
  'runs': 'runs DESC',
}


def items(filters: Filters, group='batch', sort='size', limit=50, offset=0) -> dict:
  """Batches, commits or branches, the biggest first. Each has a `key` to select it for deletion."""
  where, params = filters.where()
  where += " AND u.nb_runs > 0"
  partial = filters.partial_sql()
  keys = {
    'batch': "u.batch_id",
    'commit': "u.ci_commit_id",
    'branch': "u.project_id, coalesce(u.branch, '')",
  }[group]
  columns = {
    'batch': "u.batch_id, min(u.project_id) AS project_id, min(u.ci_commit_id) AS ci_commit_id, min(u.hexsha) AS hexsha, min(u.branch) AS branch, min(u.batch_label) AS batch_label, min(u.folder) AS folder, 1 AS batches",
    'commit': "u.ci_commit_id, min(u.project_id) AS project_id, min(u.hexsha) AS hexsha, min(u.branch) AS branch, (array_agg(DISTINCT u.batch_label))[1:6] AS labels, count(DISTINCT u.batch_id) AS batches",
    'branch': "u.project_id, coalesce(u.branch, '') AS branch, count(DISTINCT u.ci_commit_id) AS commits, count(DISTINCT u.batch_id) AS batches, (array_agg(u.ci_commit_id ORDER BY u.last_run_at DESC NULLS LAST))[1] AS ci_commit_id, (array_agg(u.hexsha ORDER BY u.last_run_at DESC NULLS LAST))[1] AS hexsha",
  }[group]
  # First which ones are on the page, from what sorts them. Then all about them only: there may be 100 000s of others
  key_names = {'batch': ["batch_id"], 'commit': ["ci_commit_id"], 'branch': ["project_id", "branch"]}[group]
  key_columns = {'batch': "u.batch_id", 'commit': "u.ci_commit_id", 'branch': "u.project_id, coalesce(u.branch, '') AS branch"}[group]
  groups = f"""
    SELECT {key_columns}, sum(u.bytes) AS bytes, sum(u.nb_runs) AS runs, max(u.last_run_at) AS last_run_at
    FROM storage_usage u WHERE {where} GROUP BY {keys}"""
  page = db_session.execute(text(f"SELECT *, count(*) OVER () AS total FROM ({groups}) g ORDER BY {SORTS.get(sort, SORTS['size'])}, {', '.join(key_names)} LIMIT :limit OFFSET :offset"),
                            {**params, "limit": limit, "offset": offset}).mappings().all()
  # past the last page: nothing says how many there are
  total = page[0]['total'] if page else db_session.execute(text(f"SELECT count(*) FROM ({groups}) g"), params).scalar() if offset else 0
  shown = [tuple(row[name] for name in key_names) for row in page]
  if group == 'branch':
    chosen = "(u.project_id, coalesce(u.branch, '')) IN (SELECT * FROM unnest(CAST(:shown_0 AS text[]), CAST(:shown_1 AS text[]))) AND u.project_id = ANY(:shown_0)"
  else:
    chosen = f"{keys} = ANY(:shown_0)"
  details = {tuple(row[name] for name in key_names): row for row in db_session.execute(text(f"""
    SELECT {columns}, sum(u.bytes) AS bytes, sum(u.nb_runs) AS runs, max(u.last_run_at) AS last_run_at,
           bool_or({partial}) AS partial, (array_agg(DISTINCT u.user_name))[1:4] AS users, count(DISTINCT u.user_name) AS nb_users
    FROM storage_usage u WHERE {where} AND {chosen}
    GROUP BY {keys}"""), {**params, **{f"shown_{i}": [key[i] for key in shown] for i in range(len(key_names))}}).mappings()} if shown else {}
  # deleted since: not listed
  rows = [details[key] for key in shown if key in details]
  answer = []
  for r in rows:
    item = {k: (iso(v) if isinstance(v, datetime.datetime) else int(v) if k in ('bytes', 'runs') else v) for k, v in r.items()}
    item['key'] = r['batch_id'] if group == 'batch' else commit_key(r['project_id'], r['hexsha']) if group == 'commit' else [r['project_id'], r['branch']]
    answer.append(item)
  if group == 'batch':
    # what pages and filters name batches with (backend/public_ids.py)
    from .models import Batch
    from .audit import public_ids_of
    public_ids = public_ids_of(Batch, [item['batch_id'] for item in answer])
    for item in answer:
      item['batch_public_id'] = public_ids.get(item['batch_id'])
      item['key'] = item['batch_public_id'] or item['key']
  add_commits(answer)
  return {"items": answer, "total": total}


def first_line(message: Optional[str], max_length=200) -> Optional[str]:
  if not message:
    return None
  line = message.strip().split('\n', 1)[0].strip()
  return line if len(line) <= max_length else f"{line[:max_length - 1]}…"


def add_commits(items: list) -> None:
  """The commits of the items (for branches, the one with the latest runs): their message, author and date"""
  ids = sorted({i['ci_commit_id'] for i in items if i.get('ci_commit_id')})
  if not ids:
    return
  commits = {
    commit_id: {"message": first_line(message), "details": (message or '').strip()[:1000] or None, "author": author, "authored_at": iso(authored)}
    for commit_id, message, author, authored in db_session.execute(text(
      "SELECT id, message, committer_name, authored_datetime FROM ci_commits WHERE id = ANY(:ids)"), {"ids": ids})
  }
  for item in items:
    item['commit'] = commits.get(item.get('ci_commit_id'))


def deepest_folder(lowest: Optional[str], highest: Optional[str]) -> Optional[str]:
  """
  The deepest folder containing all the folders whose "<folder>/" sort between `lowest` and `highest`, e.g. the end of
  a chain of folders with only one subfolder. With the trailing "/", the common prefix of the first and last in
  alphabetical order is the common prefix of all of them.
  """
  if not lowest or not highest:
    return None
  prefix = os.path.commonprefix([lowest, highest])
  return prefix[:prefix.rfind('/')] or '/'


def common_root(filters: Filters) -> str:
  """The deepest folder that contains all the runs: where exploring them starts"""
  inner = Filters(filters.user, filters.projects, filters.allowed_projects, None, filters.branch, filters.older_than_days, filters.search)
  where, params = inner.where()
  lowest, highest = db_session.execute(text(f"""
    SELECT min(u.folder || '/'), max(u.folder || '/') FROM storage_usage u WHERE {where} AND u.folder LIKE '/%' AND u.nb_runs > 0"""), params).one()
  return deepest_folder(lowest, highest) or '/'


def folders(filters: Filters, path: Optional[str], limit=200) -> dict:
  """
  The subfolders of `path` with runs, the biggest first, e.g. to find the runs in the folder a quota alert names.
  `here`: runs right in the folder. `partial`: runs of batches whose folder contains `path`: some may be inside.
  Subfolders that only have one subfolder, and no runs right in them, are skipped: `path` is the deepest folder they
  lead to, and `name` the folders on the way (e.g. "a/b/c"). Without `path`, it starts from the deepest folder
  that contains all the runs (`skipped` says it skipped folders).
  """
  skipped = False
  if not path:
    path = common_root(filters)
    skipped = path != '/'
  path = normalize_folder(path) or '/'
  # the folder filter selects what's in `path`
  inner = Filters(filters.user, filters.projects, filters.allowed_projects, None, filters.branch, filters.older_than_days, filters.search)
  where, params = inner.where()
  start = 2 if path == '/' else len(path) + 2
  inside = "u.folder LIKE '/%'" if path == '/' else "u.folder LIKE :like ESCAPE '\\'"
  params = {**params, "path": path, "like": escape_like(path) + '/%', "start": start, "limit": limit}
  children = db_session.execute(text(f"""
    SELECT split_part(substr(folder, :start), '/', 1) AS name, sum(bytes), sum(runs), count(DISTINCT batch_id), min(folder || '/'), max(folder || '/')
    FROM (
      -- the batch's users often share its folder: fewer rows to sort for the DISTINCT
      SELECT u.batch_id, u.folder, sum(u.bytes) AS bytes, sum(u.nb_runs) AS runs
      FROM storage_usage u WHERE {where} AND {inside} AND u.nb_runs > 0
      GROUP BY u.batch_id, u.folder) f
    GROUP BY 1 ORDER BY 2 DESC LIMIT :limit"""), params).all()
  here = db_session.execute(text(f"""
    SELECT coalesce(sum(u.bytes), 0), coalesce(sum(u.nb_runs), 0), count(DISTINCT u.batch_id) FROM storage_usage u
    WHERE {where} AND u.folder = :path AND u.nb_runs > 0"""), params).one()
  partial = db_session.execute(text(f"""
    SELECT coalesce(sum(u.bytes), 0), coalesce(sum(u.nb_runs), 0), count(DISTINCT u.batch_id) FROM storage_usage u
    WHERE {where} AND u.folder IS DISTINCT FROM :path AND :path LIKE (u.folder || '/%') AND u.nb_runs > 0"""), params).one() if path != '/' else (0, 0, 0)
  join = (lambda name: f"/{name}") if path == '/' else (lambda name: f"{path}/{name}")
  def child(name, size, runs, batches, lowest, highest):
    folder = join(name)
    deepest = deepest_folder(lowest, highest) or folder
    if not deepest.startswith(folder):
      deepest = folder
    return {"name": deepest[len(folder) - len(name):], "path": deepest, "bytes": int(size), "runs": int(runs), "batches": batches}
  return {
    "path": path,
    "skipped": skipped,
    "children": [child(*row) for row in children],
    "here": {"bytes": int(here[0]), "runs": int(here[1]), "batches": here[2]},
    "partial": {"bytes": int(partial[0]), "runs": int(partial[1]), "batches": partial[2]},
  }


def top_folders(filters: Filters, depth=4, limit=8) -> list:
  """The biggest folders `depth` levels deep, e.g. /algo/project/outputs/alice: where quota alerts usually point"""
  where, params = filters.where()
  rows = db_session.execute(text(f"""
    SELECT array_to_string((string_to_array(u.folder, '/'))[1:{int(depth) + 1}], '/') AS folder, sum(u.bytes), sum(u.nb_runs)
    FROM storage_usage u WHERE {where} AND u.folder LIKE '/%' AND u.nb_runs > 0
    GROUP BY 1 ORDER BY 2 DESC LIMIT :limit"""), {**params, "limit": limit}).all()
  return [{"path": f, "bytes": int(b), "runs": int(r)} for f, b, r in rows if f]


def selected_rows(filters: Filters, group: str, keys: Optional[list] = None, max_rows=100_000) -> Sequence:
  """The rows (batch, user) of a selection: some batches, commits or branches, or all that match the filters"""
  where, params = filters.where()
  if keys is not None:
    # batches by their public or integer id, commits by `project@sha` or their integer id: what items() keys them by
    if group == 'batch':
      from .models import Batch
      where += " AND u.batch_id = ANY(:keys)"
      params['keys'] = [found for found in (id_of(Batch, k) if parse_ref(k) is not None else None for k in keys) if found is not None]
    elif group == 'commit':
      where += " AND u.ci_commit_id = ANY(:keys)"
      params['keys'] = [found for found in (commit_id_of(k) for k in keys) if found is not None]
    elif group == 'branch':
      pairs = [(str(k[0]), str(k[1] or '')) for k in keys]
      where += " AND (u.project_id, coalesce(u.branch, '')) IN (SELECT * FROM unnest(CAST(:key_projects AS text[]), CAST(:key_branches AS text[])))"
      params['key_projects'] = [p for p, _ in pairs]
      params['key_branches'] = [b for _, b in pairs]
  return db_session.execute(text(f"""
    SELECT u.batch_id, u.user_name, u.project_id, u.ci_commit_id, u.hexsha, u.batch_label, u.nb_runs, u.bytes, u.folder
    FROM storage_usage u WHERE {where} AND u.nb_runs > 0 ORDER BY u.bytes DESC LIMIT :max_rows"""), {**params, "max_rows": max_rows}).all()


def iso(date):
  if not date:
    return None
  if date.tzinfo is not None:
    date = date.astimezone(datetime.timezone.utc).replace(tzinfo=None)
  return f"{date.isoformat()}Z"
