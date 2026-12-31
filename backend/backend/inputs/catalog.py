"""
The SQL of inputs and collections (docs/design/inputs-and-collections.md). The rules are in backend/inputs/collections.py,
the API in api/inputs.py and api/collections.py, the tables in models/Collection.py.

Inputs are global (test_inputs). Which projects have which input is in `input_projects`, upserted when runs are
created (record_run) and when inputs are added before any run (add_inputs): a project's Inputs tab reads it, never
outputs, except for the "has runs that weren't deleted" filter, an EXISTS from the projects' batches on the partial
index outputs (test_input_id, batch_id) of runs not deleted. Inputs added without runs (`runs` = 0) pass that filter:
it hides inputs whose runs were all deleted, not inputs that are waiting for their first run.
Functions take the list of projects in scope (a project and the subprojects the user can read): the callers check
who can read what. Nothing here commits: the API does.
"""
import copy
import datetime
import logging
import math
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Union

from ..hybrid_cache import hybrid_cache, redis_client, redis_available, redis_failed
from ..server_timing import timed, recorded
from . import dates as input_dates
from .collections import MAX_RUNS
from ..public_ids import new_public_id
# numeric_sql: a value as a number, text that reads as one too; METADATA_TYPES: input_metadata.type
from .metadata_sync import numeric_sql, METADATA_TYPES, MAX_VALUE_LENGTH
from ..search import escape_like


logger = logging.getLogger(__name__)


def execute(sql: str, params: dict):
  from sqlalchemy import text
  from backend.database import db_session
  return db_session.execute(text(sql), params)


def rows_of(sql: str, params: dict) -> List[dict]:
  result = execute(sql, params)
  rows = result.fetchall()
  if not rows or isinstance(rows[0], dict):
    return rows
  # dict(row._mapping) looks each value up by its name: a third of the time of answers with 10,000 rows
  keys = list(result.keys())
  return [dict(zip(keys, row)) for row in rows]


def one_of(sql: str, params: dict) -> Optional[dict]:
  rows = rows_of(sql, params)
  return rows[0] if rows else None


def inserted(sql: str, params: dict) -> dict:
  """The row an INSERT ... RETURNING made"""
  return rows_of(sql, params)[0]


def utcnow() -> datetime.datetime:
  from ..clock import utcnow as now
  return now()


# Runs

# Inputs added before any run have runs = 0, and first_run_at/last_run_at are when they were added: the first run
# sets both to its own time (the Inputs tab sorts by last_run_at, "added" then "last run")
RECORD_RUN = """
  INSERT INTO input_projects (test_input_id, project_id, first_run_at, last_run_at, runs)
  VALUES (:test_input_id, :project_id, :now, :now, :runs)
  ON CONFLICT (test_input_id, project_id) DO UPDATE
  SET first_run_at = CASE WHEN input_projects.runs = 0 AND EXCLUDED.runs > 0 THEN EXCLUDED.first_run_at ELSE input_projects.first_run_at END,
      last_run_at = GREATEST(input_projects.last_run_at, EXCLUDED.last_run_at), runs = input_projects.runs + EXCLUDED.runs
"""


def record_run(test_input_id: int, project_id: str, new_output: bool, now: Optional[datetime.datetime] = None):
  """A project ran on the input: one more run if it's a new output (runs aren't counted twice when they're updated)"""
  execute(RECORD_RUN, {"test_input_id": test_input_id, "project_id": project_id, "now": now or utcnow(), "runs": 1 if new_output else 0})


RECORD_RUN_LOCK_TIMEOUT = '2s'


def record_run_in_savepoint(session, test_input_id: int, project_id: str, new_output: bool = True,
                            now: Optional[datetime.datetime] = None) -> bool:
  """
  record_run in a savepoint of the session's transaction, for callers that save a run: if it fails (e.g. before the
  migration that adds input_projects), only it is undone and the run is still saved by the caller's commit. Never
  raises for it: whether it was recorded. Pending changes are flushed first, outside the savepoint: their errors are
  the caller's, as they would be at its commit.
  It waits at most RECORD_RUN_LOCK_TIMEOUT for the row: the migration's backfill, or a long transaction, holds it
  until it commits, and the run must not wait for it (it would time out). Not recorded then: the next run is.
  """
  session.flush()
  from sqlalchemy import text
  try:
    with session.begin_nested():
      # SET LOCAL lasts until the transaction ends, so we put back what it was. If the savepoint is rolled back, so is it
      before = session.execute(text("SELECT current_setting('lock_timeout')")).scalar()
      session.execute(text("SELECT set_config('lock_timeout', :timeout, true)"), {"timeout": RECORD_RUN_LOCK_TIMEOUT})
      record_run(test_input_id, project_id, new_output=new_output, now=now)
      session.execute(text("SELECT set_config('lock_timeout', :timeout, true)"), {"timeout": before})
    return True
  except Exception as e:
    print(f"WARNING: could not record that {project_id} used the input {test_input_id}: {e}")
    return False


# Projects

def scope_projects(project_id: str) -> List[str]:
  """The project and its subprojects, by path segments (a: a/b, not ab)"""
  rows = rows_of(
    "SELECT id FROM projects WHERE id = :project OR id LIKE :project_like ESCAPE '\\' ORDER BY id",
    {"project": project_id, "project_like": escape_like(project_id) + '/%'},
  )
  ids = [row['id'] for row in rows]
  return ids if project_id in ids else [project_id, *ids]


def project_exists(project_id: str) -> bool:
  return one_of("SELECT id FROM projects WHERE id = :project", {"project": project_id}) is not None


# Inputs

def scope_sql(projects: Sequence[str]) -> str:
  """The inputs of the projects, with their runs. One project: no aggregation, so ORDER BY last_run_at uses the index"""
  # hidden: by the live filter, in every project of the scope (HIDDEN)
  if len(projects) == 1:
    return f"SELECT test_input_id, first_run_at, last_run_at, runs, runs AS fewest_runs, {HIDDEN} AS hidden FROM input_projects WHERE project_id = :project_0"
  # fewest_runs: 0 when a project of the scope added it before any run (the live filter keeps it)
  return f"""
    SELECT test_input_id, min(first_run_at) AS first_run_at, max(last_run_at) AS last_run_at, sum(runs)::int AS runs,
           min(runs) AS fewest_runs, bool_and({HIDDEN}) AS hidden
    FROM input_projects WHERE project_id = ANY(:projects) GROUP BY test_input_id
  """


def scope_ids_sql(projects: Sequence[str]) -> str:
  """The inputs of the projects, once each, as `test_input_id` only (projects_params): one project's are read from an index alone"""
  if len(projects) == 1:
    return "SELECT test_input_id FROM input_projects WHERE project_id = :project_0"
  return "SELECT DISTINCT test_input_id FROM input_projects WHERE project_id = ANY(:projects)"


# An input_projects row the live filter hides: every run of the project on the input was deleted when refresh_hidden
# looked, and it has had no new run since (a new run shows it at once). Inputs added before any run (runs = 0) never are.
HIDDEN = "coalesce(hidden_runs = runs AND runs > 0, false)"


# The inputs of the scope `s`, as `ti`: one lookup by id per input of the scope (OFFSET 0 keeps PostgreSQL from turning
# it into a join). Joined, PostgreSQL read every input of every project (test_inputs is global) and filtered them
# before keeping the scope's: the cost grew with the whole server's inputs, not the project's (~100 ms for 220k).
SCOPE_INPUTS = """s CROSS JOIN LATERAL (
  SELECT t.id, t.public_id, t.database, t.path, t.data, t.meta, t.full_path, t.file_missing_since, t.image_width, t.image_height,
         t.recorded_at, t.file_created_at, t.file_modified_at, t.file_owner, coalesce(t.file_created_at, s.first_run_at) AS seen_at
  FROM test_inputs t WHERE t.id = s.test_input_id OFFSET 0
) ti"""


def projects_params(projects: Sequence[str]) -> dict:
  return {"projects": list(projects), "project_0": projects[0]}


# The live filter ("has runs that weren't deleted"): the scope's inputs whose runs in scope were all deleted are hidden.
# Which ones is kept in the database, per project: input_projects.hidden_runs (HIDDEN), refreshed by refresh_hidden
# when runs were deleted or restored since (live_generation), or every LIVE_TTL. Hidden in a scope: hidden in each of
# its projects that has the input. The queries then read a column of the scope's rows: nothing to send.
# Before, the list was cached in Redis and sent as two arrays with every query: ~1.3 MB of SQL per 100k hidden inputs,
# and past what fits in work_mem PostgreSQL stopped hashing it and compared every row with the whole list (500k hidden
# inputs: minutes).
LIVE = "NOT s.hidden"

# A lookup per input of the scope `s` in the partial index ix_outputs_live_test_input_id_batch_id (test_input_id,
# batch_id) WHERE deleted IS NOT TRUE, index only, until one of its runs is in a batch of the scope: the scope's batches
# are hashed once (`IS TRUE` keeps the IN a hashed subplan, else PostgreSQL joins batches and commits for every run it
# reads). An input with millions of runs in other projects and only deleted ones in scope reads them all, a hash probe
# each. In a scalar subquery with LIMIT, so PostgreSQL never hashes every run of the server instead: PostgreSQL 14+
# chose that for the EXISTS this replaced, whose cost grew with the server's runs (1.5M runs not deleted: 0.3 s).
# Measured on 20k inputs, 6000 batches and 2.5M runs in scope, 4.8M in all: 0.1 s on PostgreSQL 12 and 16.
HIDDEN_SQL = """
  WITH s AS ({scope})
  SELECT s.test_input_id, s.runs FROM s
  WHERE s.fewest_runs > 0 AND (
    SELECT 1 FROM outputs o
    WHERE o.test_input_id = s.test_input_id AND o.deleted IS NOT TRUE
      AND (o.batch_id IN (SELECT b.id FROM ci_commits c JOIN batches b ON b.ci_commit_id = c.id WHERE c.project_id = ANY(:projects))) IS TRUE
    LIMIT 1
  ) IS NULL
  ORDER BY s.test_input_id
"""


def hidden_inputs(projects: Sequence[str]) -> tuple:
  """(ids, runs): the inputs of the scope that the live filter hides, and how many runs they have (in scope), computed now"""
  no_jit()
  rows = rows_of(HIDDEN_SQL.format(scope=scope_sql(projects)), projects_params(projects))
  return [row['test_input_id'] for row in rows], [int(row['runs']) for row in rows]


# Writes only the rows that change: none, usually. The runs counted when the lookup ran: a run recorded meanwhile has
# one more, and shows its input. {rows}: which of the project's rows are looked at again.
REFRESH_HIDDEN = """
  WITH h AS ({hidden}),
  wanted AS (
    SELECT ip.test_input_id, h.runs AS hidden_runs FROM input_projects ip LEFT JOIN h ON h.test_input_id = ip.test_input_id
    WHERE ip.project_id = :project_0 {rows}
  )
  UPDATE input_projects ip SET hidden_runs = wanted.hidden_runs FROM wanted
  WHERE ip.project_id = :project_0 AND ip.test_input_id = wanted.test_input_id AND ip.hidden_runs IS DISTINCT FROM wanted.hidden_runs
"""
# Those not hidden now: runs deleted can only hide them. Those hidden come back with a new run (one more run: not
# hidden anymore, looked at again here), or with runs restored, which needs every row looked at (`full`).
NOT_HIDDEN_ROWS = "AND ip.hidden_runs IS DISTINCT FROM ip.runs"


def refresh_hidden(project_id: str, full: bool = True) -> int:
  """
  Computes again which inputs the live filter hides in the project (input_projects.hidden_runs): how many rows changed.
  Not `full`: only the rows not hidden now (~0.1 s for 20k inputs, however many are hidden: a full one with 500k
  hidden inputs takes ~1.5 s).
  """
  no_jit()
  rows = "" if full else NOT_HIDDEN_ROWS
  scope = f"SELECT ip.test_input_id, ip.runs, ip.runs AS fewest_runs FROM input_projects ip WHERE ip.project_id = :project_0 {rows}"
  return int(execute(REFRESH_HIDDEN.format(hidden=HIDDEN_SQL.format(scope=scope), rows=rows),
                     projects_params([project_id])).rowcount or 0)


# Refreshed when runs were deleted (live_generation's first part), and at least every LIVE_TTL seconds (runs deleted in
# a process that doesn't reach Redis, or with SQL that bypasses the ORM); every row when runs were restored (its second
# part), and at least every FULL_TTL. Per process: project => (generation, when, when in full).
# Only when requests ask, and they never wait for it (ensure_hidden): the refresh read every input of the project and
# their runs before the page's first query, in each process (seconds on a project with millions of runs).
LIVE_TTL = 60
FULL_TTL = 3600
LIVE_GENERATION = "qaboard:inputs:live-generation"
RESTORED_GENERATION = "qaboard:inputs:restored-generation"
# what a process refreshed, for the others: {project} and "live" or "full" => the generation it was refreshed at
HIDDEN_REFRESHED = "qaboard:inputs:hidden-refreshed:{}:{}"
_refreshed: Dict[str, tuple] = {}


def ensure_hidden(projects: Sequence[str]):
  """
  input_projects.hidden_runs of the projects is refreshed, where it may not be up to date, in the background: the
  queries that follow read what the last refresh wrote, the next requests what this one writes. An input whose runs
  were all deleted is hidden a request late; a new run shows its input at once (HIDDEN counts the runs).
  """
  import time
  from .. import background
  generation, now = live_generation(), time.monotonic()
  todo = {}
  for project_id in projects:
    before = _refreshed.get(project_id)
    if before is None or before[0][1] != generation[1] or now - before[2] > FULL_TTL:
      todo[project_id] = True
    elif before[0] != generation or now - before[1] > LIVE_TTL:
      todo[project_id] = False
  if not todo:
    return
  # marked first: the requests that come meanwhile don't ask again
  before = {project_id: _refreshed.get(project_id) for project_id in todo}
  for project_id, full in todo.items():
    last = before[project_id]
    _refreshed[project_id] = (generation, now, now if full or last is None else last[2])
  def refresh():
    try:
      refresh_hidden_of(todo, generation)
    except Exception:
      # asked again by the next request
      for project_id in todo:
        _refreshed.pop(project_id, None)
      raise
  background.submit(('inputs-hidden', tuple(sorted(todo.items()))), refresh)


def refresh_hidden_of(todo: Dict[str, bool], generation: tuple):
  """Refreshes the projects (project => in full), those no other process did for this generation, and commits"""
  from backend.database import db_session
  claimed = []
  try:
    for project_id, full in todo.items():
      if claim_refresh(project_id, full, generation):
        claimed.append((project_id, full))
        refresh_hidden(project_id, full=full)
    db_session.commit()
  except Exception:
    # not refreshed: the other processes don't wait LIVE_TTL (in full: FULL_TTL) for a refresh that didn't happen
    db_session.rollback()
    for project_id, full in claimed:
      release_refresh(project_id, full)
    raise


def release_refresh(project_id: str, full: bool):
  if not redis_available():
    return
  try:
    redis_client.delete(*[HIDDEN_REFRESHED.format(project_id, kind) for kind in (('live', 'full') if full else ('live',))])
  except Exception:
    redis_failed()


def claim_refresh(project_id: str, full: bool, generation: tuple) -> bool:
  """
  Whether this process refreshes the project: not when another did for this generation, less than LIVE_TTL ago
  (in full: FULL_TTL). Each of the server's processes asks, when a request reaches it: one refreshes.
  """
  if not redis_available():
    return True
  try:
    stamp = repr(generation).encode()
    if redis_client.get(HIDDEN_REFRESHED.format(project_id, 'full' if full else 'live')) == stamp:
      return False
    # a full refresh is also a live one
    redis_client.set(HIDDEN_REFRESHED.format(project_id, 'live'), stamp, ex=LIVE_TTL)
    if full:
      redis_client.set(HIDDEN_REFRESHED.format(project_id, 'full'), stamp, ex=FULL_TTL)
  except Exception:
    redis_failed()
  return True


def live_generation() -> tuple:
  """
  (changed, restored): change when runs are deleted or restored, and when runs are restored (live_changed), in Redis,
  else in this process
  """
  shared = None
  # every request asks: when Redis is down, not again for a while (it retries for seconds)
  if redis_available():
    try:
      shared = redis_client.mget([LIVE_GENERATION, RESTORED_GENERATION])
    except Exception:
      redis_failed()
  # this process's counts only without Redis: its own changes, the others' within LIVE_TTL (restored: FULL_TTL)
  if shared is None:
    return (('local', local_live_generation[0]), ('local', local_live_generation[1]))
  return (shared[0], shared[1])


# runs deleted or restored, runs restored
local_live_generation = [0, 0]


def live_changed(restored: bool = True):
  """
  Runs were deleted (`restored` False) or maybe restored: the live filter is refreshed by the next requests, every
  row when they were restored. After their commit.
  """
  local_live_generation[0] += 1
  if restored:
    local_live_generation[1] += 1
  if redis_available():
    try:
      redis_client.incr(LIVE_GENERATION)
      if restored:
        redis_client.incr(RESTORED_GENERATION)
    except Exception:
      redis_failed()


def query_params(projects: Sequence[str], filters: 'InputFilters') -> dict:
  """The parameters of a query of the projects' inputs with the filters' clauses (the live filter's refresh is asked for)"""
  if filters.live:
    ensure_hidden(projects)
  return {**projects_params(projects), **filters.params()}


# Runs deleted, restored (outputs.deleted) or removed in a session's transaction: live_changed() once it's committed.
# The ORM's flushes, and its bulk UPDATE and DELETE of outputs (jobs/hard_delete.py), from every session (requests, jobs).
LIVE_CHANGED = 'inputs_live_changed'


def is_run(obj) -> bool:
  return getattr(type(obj), '__tablename__', None) == 'outputs'


# session.info[LIVE_CHANGED]: 'deleted' when runs were only deleted (they can only hide inputs), 'restored' when they may
# have been restored too (every row of the live filter is looked at again)
def changed_runs(session, how: str):
  if session.info.get(LIVE_CHANGED) != 'restored':
    session.info[LIVE_CHANGED] = how


def runs_flushed(session, context):
  from sqlalchemy import inspect
  try:
    if any(is_run(o) for o in session.deleted):
      changed_runs(session, 'deleted')
    for o in session.dirty:
      if is_run(o):
        history = inspect(o).attrs.deleted.history
        if history.has_changes():
          changed_runs(session, 'deleted' if all(v is True for v in history.added) else 'restored')
  except Exception:
    changed_runs(session, 'restored')


def runs_bulk_changed(state):
  if (state.is_update or state.is_delete) and any(getattr(getattr(m, 'local_table', None), 'name', None) == 'outputs' for m in state.all_mappers):
    # a DELETE can only hide inputs; an UPDATE may restore runs
    changed_runs(state.session, 'deleted' if state.is_delete else 'restored')


def runs_committed(session):
  how = session.info.pop(LIVE_CHANGED, None)
  if how:
    live_changed(restored=how == 'restored')


def runs_rolled_back(session):
  session.info.pop(LIVE_CHANGED, None)


def watch_live_runs():
  """Called by database.py, for every session"""
  from sqlalchemy import event
  from sqlalchemy.orm import Session
  if not event.contains(Session, 'after_flush', runs_flushed):
    event.listen(Session, 'after_flush', runs_flushed)
    event.listen(Session, 'do_orm_execute', runs_bulk_changed)
    event.listen(Session, 'after_commit', runs_committed)
    event.listen(Session, 'after_rollback', runs_rolled_back)


# The full path of an input of `ti`, what users see: its database and its path joined (input_collections.full_path).
# A stored column (models/TestInput.py): computed again for every row and pass, it cost ~4 times more.
def full_path_sql(alias: str = 'ti') -> str:
  return f"{alias}.full_path"


def metadata_sql(alias: str = 'ti') -> str:
  """
  data.metadata of `ti`, as jsonb, NULL unless it's an object: a stored column (models/TestInput.py). `data` is json:
  `data::jsonb` parsed every input's data again in every pass, ~6 times slower.
  """
  return f"{alias}.meta"


# InputFilters' `missing`: what to do with the inputs whose file is missing; `reach`: those the server doesn't see
MISSING_FILTERS = ('hide', 'show', 'only')
REACH_FILTERS = MISSING_FILTERS


class InputFilters:
  """
  The WHERE clauses of the Inputs tab's filters, on test_inputs `ti`, or on `m` (columns id, database, path, full_path, meta).
  `folder`: absolute ('/data/night'), a prefix of the full paths; relative ('night', older links), of the paths.
  `metadata`: {key: [values as text]}: inputs whose data.metadata[key] is one of the values, {key: {not: [values]}}:
  inputs whose data.metadata[key] is none of them (those without the key too), {key: {text: words}}: inputs whose
  data.metadata[key] has the words (input_collections.text_terms), or {key: {min, max}} (either can be None): inputs
  whose data.metadata[key] is a number between them (inclusive), for each key.
  `missing`: the inputs whose file the server found missing (test_inputs.file_missing_since, backend/inputs/files.py):
  'hide' them (the default), 'show' them with the others, or 'only' them.
  `only`, `exclude`: batch files' filters (input_collections.match_sql): the inputs that match all of `only`, minus
  those that match all of `exclude`. Raises CollectionError when they can't be filters.
  `reach`: what to do with the inputs *out of the server's reach* (`offline_sql`): 'hide', 'show' (the default: the
  API's, for scripts) or 'only'. Out of reach: an absolute full path under none of the `readable` folders (the
  storage and the data folders, None: not checked), or under one of the `unreachable` folders (not mounted in the
  server's container, input_files.unreachable_folders), and under none of the `own` folders (the viewer's home:
  they see their own inputs, even without thumbnails). Inputs of the repository (relative paths) are never out of reach.
  Annotations of inputs (docs/rfcs/input-annotations.md): `annotation_sets` are the sets whose annotations count (those the user sees from
  the project, not archived: the API lists them), `annotation_set` one to filter by (even archived), `label` a label its
  annotations have, `has_annotations` only inputs with annotations (in the set, else in
  any of `annotation_sets`).
  `dates`: {recorded or modified: [first day, last day]} (input_dates.clean_days), those whose date is unknown are left
  out. `tz`: the time zone of the days of the files' and runs' dates, also in the facets.
  """
  def __init__(self, tokens: Iterable[str] = (), folder: str = '', database: Optional[str] = None, live: bool = True,
               metadata: Optional[Dict[str, Union[List[str], Dict[str, Optional[float]]]]] = None, prefix: str = 'meta',
               only: Optional[dict] = None, exclude: Optional[dict] = None, missing: str = 'hide', reach: str = 'show',
               readable: Optional[List[str]] = None, unreachable: Optional[List[str]] = None, own: Optional[List[str]] = None,
               dates: Optional[Dict[str, List[Optional[str]]]] = None, tz: str = 'UTC', origin: Optional[str] = None,
               annotation_sets: Sequence[int] = (), annotation_set: Optional[int] = None, label: Optional[str] = None, has_annotations: bool = False):
    from .collections import match_sql
    from .lineage import ORIGINS
    if origin is not None and origin not in ORIGINS:
      raise ValueError(f"origin: one of {', '.join(ORIGINS)}")
    # 'runs': only the inputs made from runs (input_edges, backend/inputs/lineage.py)
    self.origin = origin
    self.dates, self.tz = dict(dates or {}), tz
    self.only, self.exclude = only or None, exclude or None
    self.matches: List[str] = []
    self.match_params: dict = {}
    for name, wanted, clause in (('only', self.only, "{}"), ('exclude', self.exclude, "NOT {}")):
      if wanted:
        sql, params = match_sql(wanted, f"{prefix}_{name}", name)
        self.matches.append(clause.format(sql))
        self.match_params.update(params)
    self.tokens = list(tokens)
    # of the metadata filters' parameters: two InputFilters in one query need their own
    self.prefix = prefix
    self.folder = folder or ''
    self.database = database or None
    self.live = live
    if missing not in MISSING_FILTERS:
      raise ValueError(f"missing: one of {', '.join(MISSING_FILTERS)}")
    self.missing = missing
    if reach not in REACH_FILTERS:
      raise ValueError(f"reach: one of {', '.join(REACH_FILTERS)}")
    self.reach = reach
    self.readable = sorted(set(readable)) if readable is not None else None
    self.unreachable = sorted(set(unreachable or []))
    self.own = sorted(set(own or []))
    self.metadata = dict(metadata or {})
    self.meta_keys = list(self.metadata)
    # whether `m` has a column `passes` (matches_sql): its bit i set when the input passes the i-th key's filter
    self.m_passes = False
    self.annotation_sets = sorted(set(annotation_sets or []))
    self.annotation_set = annotation_set
    self.label = label or None
    self.has_annotations = bool(has_annotations)

  def key(self, annotations: bool = True) -> str:
    """
    The filters as JSON, e.g. to cache what they match (from_key gives them back). Without `annotations`, the annotations' filters
    only when one is active: the sets the user sees (personal ones are per user) don't change what the others match,
    so the cached metadata facets stay shared (list_inputs).
    """
    import json
    with_annotations = annotations or self.has_annotation_filters()
    return json.dumps({"tokens": self.tokens, "folder": self.folder, "database": self.database, "live": self.live,
                       "metadata": self.metadata, "prefix": self.prefix, "only": self.only, "exclude": self.exclude,
                       "missing": self.missing, "reach": self.reach, "readable": self.readable,
                       "unreachable": self.unreachable, "own": self.own, "origin": self.origin, "dates": self.dates, "tz": self.tz,
                       **({"annotation_sets": self.annotation_sets, "annotation_set": self.annotation_set, "label": self.label,
                           "has_annotations": self.has_annotations} if with_annotations else {})},
                      sort_keys=True)

  @classmethod
  def from_key(cls, key: str) -> 'InputFilters':
    import json
    return cls(**json.loads(key))

  def params(self) -> dict:
    params: dict = {f"token_{i}": f"%{escape_like(token)}%" for i, token in enumerate(self.tokens)}
    if self.folder:
      params['folder_like'] = escape_like(self.folder) + '/%'
    if self.database:
      params['database'] = self.database
    for i, key in enumerate(self.meta_keys):
      p = self.prefix
      params[f'{p}_key_{i}'] = key
      wanted: Any = self.metadata[key]
      if isinstance(wanted, dict) and 'not' in wanted:
        params[f'{p}_values_{i}'] = list(wanted['not'])
      elif isinstance(wanted, dict) and 'text' in wanted:
        params.update(self.in_text(i)[1])
      elif isinstance(wanted, dict):
        for bound in ('min', 'max'):
          if wanted.get(bound) is not None:
            params[f'{p}_{bound}_{i}'] = wanted[bound]
      else:
        params[f'{p}_values_{i}'] = list(wanted)
    for kind, days in self.dates.items():
      for bound, date in zip(('from', 'before'), input_dates.bounds(kind, days, self.tz)):
        if date is not None:
          params[f'{self.prefix}_{kind}_{bound}'] = date
      if kind == 'recorded':
        params[f'{self.prefix}_tz'] = self.tz
    for name in ('readable', 'unreachable', 'own'):
      params[f'{self.prefix}_reach_{name}'] = [escape_like(folder.rstrip('/')) + '/%' for folder in getattr(self, name) or []]
    params[f'{self.prefix}_annotation_sets'] = self.annotation_sets
    params[f'{self.prefix}_annotation_set_ids'] = self.counted_sets()
    if self.label:
      params[f'{self.prefix}_annotation_label'] = self.label
    return {**params, **self.match_params}

  def counted_sets(self) -> List[int]:
    """The sets whose annotations the filters and counts look at: the set filtered by, else all those shown"""
    return [self.annotation_set] if self.annotation_set is not None else self.annotation_sets

  def has_annotation_filters(self) -> bool:
    return self.has_annotations or self.annotation_set is not None or self.label is not None

  def in_annotations(self, alias: str = 'ti', by_set: bool = True, by_label: bool = True) -> List[str]:
    """
    The annotations' filters: an EXISTS per input, a probe in the partial index ix_annotations_live_input_id.
    Facets ignore their own: the sets' counts the set filter (`by_set` False), the labels' the label filter.
    """
    from .annotation_catalog import has_label_sql
    by_set = by_set and self.annotation_set is not None
    by_label = by_label and self.label is not None
    if not (self.has_annotations or by_set or by_label):
      return []
    p = self.prefix
    sets = f"{p}_annotation_set_ids" if by_set else f"{p}_annotation_sets"
    with_label = f" AND {has_label_sql(f'{p}_annotation_label')}" if by_label else ""
    return [f"""EXISTS (
      SELECT 1 FROM annotations a
      WHERE a.input_id = {alias}.id AND a.deleted_at IS NULL AND a.set_id = ANY(CAST(:{sets} AS integer[])){with_label}
    )"""]

  def search(self, live: bool = True) -> List[str]:
    """
    The search and the live filter. Without `live`: the search only. The live filter needs ensure_hidden() (query_params).
    """
    # the full path: users search what they see, the database's folders too
    clauses = [f"{full_path_sql()} ILIKE :token_{i} ESCAPE '\\'" for i in range(len(self.tokens))]
    if self.live and live:
      # on the scope `s` (inputs added before any run have none to delete: never in the list)
      clauses.append(LIVE)
    return clauses

  def in_folder(self, alias: str = 'ti') -> List[str]:
    if not self.folder:
      return []
    full = f"{alias}.full_path" if alias == 'm' else full_path_sql(alias)
    if self.folder.startswith('/'):
      return [f"{full} LIKE :folder_like ESCAPE '\\'"]
    # relative: of a relative database's full paths, or (older links) of the paths in their database
    return [f"({full} LIKE :folder_like ESCAPE '\\' OR {alias}.path LIKE :folder_like ESCAPE '\\')"]

  def in_database(self, alias: str = 'ti') -> List[str]:
    return [f"{alias}.database = :database"] if self.database else []

  def in_metadata(self, alias: str = 'ti') -> List[str]:
    """
    The metadata filters: every key, any of its values, or a number in its range; `only`, `exclude`; the dates; and the
    annotations' (every facet but theirs counts with them)
    """
    return self.in_keys(alias) + self.in_matches(alias) + self.in_dates(alias) + self.in_annotations(alias)

  def in_keys(self, alias: str = 'ti') -> List[str]:
    """A clause per metadata filter, in the order of `meta_keys`; on `m` with `m_passes`, one for them all"""
    if alias == 'm' and self.m_passes:
      return [f"m.passes = {(1 << len(self.meta_keys)) - 1}"] if self.meta_keys else []
    meta = f"{alias}.meta" if alias == 'm' else metadata_sql(alias)
    clauses, p = [], self.prefix
    for i, key in enumerate(self.meta_keys):
      wanted = self.metadata[key]
      if not isinstance(wanted, dict):
        clauses.append(f"({meta} ->> :{p}_key_{i}) = ANY(CAST(:{p}_values_{i} AS text[]))")
        continue
      if 'not' in wanted:
        # none of the values: the inputs without the key stay (and those without metadata)
        clauses.append(f"coalesce(({meta} ->> :{p}_key_{i}) <> ALL(CAST(:{p}_values_{i} AS text[])), TRUE)")
        continue
      if 'text' in wanted:
        clauses.append(f"({self.in_text(i, meta)[0]})")
        continue
      # only numbers, and text that reads as one ("800"), are cast: CASE evaluates the cast after the test, other
      # values ('n/a', true) are NULL
      number = numeric_sql(f"({meta} -> :{p}_key_{i})", f"({meta} ->> :{p}_key_{i})")
      bounds = [f"{number} {op} CAST(:{p}_{bound}_{i} AS numeric)"
                for bound, op in (('min', '>='), ('max', '<=')) if wanted.get(bound) is not None]
      clauses.append(" AND ".join(bounds) if bounds else f"{number} IS NOT NULL")
    return clauses

  def in_text(self, i: int, meta: str = '') -> tuple:
    """(clause, parameters) of the i-th key's {text: words}"""
    from .collections import text_sql, text_terms
    wanted: Any = self.metadata[self.meta_keys[i]]
    return text_sql(f"({meta} ->> :{self.prefix}_key_{i})", text_terms(wanted['text']), f"{self.prefix}_text_{i}")

  def in_matches(self, alias: str = 'ti') -> List[str]:
    """`only` and `exclude`"""
    meta = f"{alias}.meta" if alias == 'm' else metadata_sql(alias)
    from .collections import META, FULL_PATH, PATH
    full = f"{alias}.full_path" if alias == 'm' else full_path_sql(alias)
    return [sql.replace(META, meta).replace(FULL_PATH, full).replace(PATH, f"{alias}.path") for sql in self.matches]

  def in_dates(self, alias: str = 'ti', but: Optional[str] = None) -> List[str]:
    """The days it was recorded, or its file modified; `but`: not this one's filter (its own facet)"""
    clauses = []
    for kind, days in self.dates.items():
      if kind == but:
        continue
      for bound, op, day in (('from', '>=', days[0]), ('before', '<', days[1])):
        if day:
          date = recorded_sql(alias, f':{self.prefix}_tz') if kind == 'recorded' else f"{alias}.file_modified_at"
          clauses.append(f"{date} {op} CAST(:{self.prefix}_{kind}_{bound} AS timestamp)")
    return clauses

  def in_files(self, alias: str = 'ti', missing: bool = True, reach: bool = True, origin: bool = True) -> List[str]:
    """
    Whether the server found their file missing (`missing`), whether it sees their folder (`reach`), and where they
    come from (`origin`: every list of clauses has it, as they all have in_files)
    """
    clauses = []
    if origin and self.origin == 'runs':
      from .lineage import from_runs_sql
      clauses.append(from_runs_sql(alias))
    if missing and self.missing == 'hide':
      clauses.append(f"{alias}.file_missing_since IS NULL")
    elif missing and self.missing == 'only':
      clauses.append(f"{alias}.file_missing_since IS NOT NULL")
    offline = self.offline_sql(alias)
    if reach and offline and self.reach == 'hide':
      clauses.append(f"NOT {offline}")
    elif reach and self.reach == 'only':
      clauses.append(offline or "FALSE")
    return clauses

  def offline_sql(self, alias: str = 'ti') -> Optional[str]:
    """Whether the input is out of the server's reach (see the class), None when no input can be"""
    full = f"{alias}.full_path"
    p = f":{self.prefix}_reach"
    out = []
    if self.readable:
      out.append(f"NOT ({full} LIKE ANY(CAST({p}_readable AS text[])))")
    if self.unreachable:
      out.append(f"{full} LIKE ANY(CAST({p}_unreachable AS text[]))")
    if not out:
      return None
    own = f" AND NOT ({full} LIKE ANY(CAST({p}_own AS text[])))" if self.own else ""
    return f"({full} LIKE '/%' AND ({' OR '.join(out)}){own})"

  def narrow(self, alias: str = 'ti', files: bool = True) -> List[str]:
    """All the filters but the search: folder, database, metadata, dates, missing and unreachable files (unless not `files`)"""
    return self.in_folder(alias) + self.in_database(alias) + self.in_metadata(alias) + (self.in_files(alias) if files else [])

  def passes_sql(self) -> str:
    """On `ti`: which metadata filters the input passes, bit i for the i-th key's (m.passes)"""
    return " + ".join(f"(CASE WHEN {clause} THEN {1 << i} ELSE 0 END)" for i, clause in enumerate(self.in_keys('ti'))) or "0"

  def but(self, **changes) -> 'InputFilters':
    """The same filters, with some changed (e.g. `missing='show'`)"""
    import json
    return InputFilters(**{**json.loads(self.key()), **changes})


def where(clauses: List[str]) -> str:
  return ("WHERE " + " AND ".join(clauses)) if clauses else ""


def common_folder(first: Optional[str], last: Optional[str]) -> str:
  """
  The deepest folder of every path between `first` and `last` (the smallest and largest paths, bytewise): the folder
  of their common prefix. '/data/a/x.png', '/data/b/y.png' => '/data'. '' when it's the root.
  """
  if first is None or last is None:
    return ''
  if first == last:
    folder = first.rpartition('/')[0]
  else:
    n = 0
    for a, b in zip(first, last):
      if a != b:
        break
      n += 1
    folder = first[:n].rpartition('/')[0]
  # never inside a URL's scheme: 's3://a/x.png', 's3://b/y.png' => ''
  return '' if re.match(r'^[a-z][a-z0-9+.-]*:/*$', folder) else folder


INPUT_COLUMNS = "ti.id, ti.public_id, ti.database, ti.path, ti.data, ti.file_missing_since, ti.image_width, ti.image_height, ti.recorded_at, ti.file_created_at, ti.file_modified_at, ti.file_owner, s.first_run_at, s.last_run_at, s.runs"
# Ties are broken by s.test_input_id, the same as ti.id: by ti.id, the latest batch's inputs (who share their last run's
# time) were all looked up in test_inputs and sorted before the page; by input_projects' own column, its index
# (project_id, last_run_at DESC, test_input_id DESC) gives the page's order, and the query stops after the page.
ORDERS = {
  'last_run': "s.last_run_at DESC, s.test_input_id DESC",
  'first_run': "s.first_run_at DESC, s.test_input_id DESC",
  'runs': "s.runs DESC, s.last_run_at DESC, s.test_input_id DESC",
  'path': f"{full_path_sql()}, ti.id",
  'path_desc': f"{full_path_sql()} DESC, ti.id DESC",
  # the file's name, whatever its folder
  'name': f"regexp_replace(ti.path, '^.*/', ''), {full_path_sql()}, ti.id",
  # the latest first, then those without a date
  'recorded': "coalesce(ti.recorded_at, ti.seen_at) DESC NULLS LAST, s.last_run_at DESC, s.test_input_id DESC",
  'modified': "ti.file_modified_at DESC NULLS LAST, s.last_run_at DESC, s.test_input_id DESC",
  # by name, each owner's latest used first, then those without a known owner ('' or not read yet)
  'owner': "nullif(ti.file_owner, '') NULLS LAST, s.last_run_at DESC, s.test_input_id DESC",
}
# `meta:<key>` and `meta_desc:<key>`: by a key of the metadata
META_SORTS = {'meta': 'ASC', 'meta_desc': 'DESC'}


def order_sql(sort: str) -> tuple:
  """
  (ORDER BY's SQL, its parameters) for a sort input_collections.clean_sort accepted. By a metadata key
  (`meta:iso`, `meta_desc:iso`): numbers, and text that reads as one, in their order, then the other values as text;
  the inputs without the key last, whatever the direction.
  """
  kind, _, key = sort.partition(':')
  if kind in META_SORTS and key:
    direction = META_SORTS[kind]
    value = f"({metadata_sql()} -> :sort_key)"
    text = f"({metadata_sql()} ->> :sort_key)"
    return (f"{numeric_sql(value, text)} {direction} NULLS LAST, {text} {direction} NULLS LAST, {full_path_sql()}, ti.id",
            {"sort_key": key})
  return ORDERS[sort], {}
# facets: at most that many values
MAX_DATABASES = 200
MAX_FOLDERS = 1000
# metadata facets: keys, values listed per key
MAX_METADATA_KEYS = 50
MAX_METADATA_FACET_VALUES = 20
MAX_METADATA_VALUE_LENGTH = MAX_VALUE_LENGTH
# numeric keys: their histogram's bins (integers spanning fewer: one bin per integer)
METADATA_HISTOGRAM_BINS = 20
# positive numbers spanning at least this ratio (max / min) also get a histogram of log-spaced bins: iso, exposures, lux
METADATA_LOG_RATIO = 10
# metadata filters above which the facets are counted in SQL (each is a bit of a bigint, metadata_store)
MAX_STORE_FILTERS = 62


def list_inputs(projects: Sequence[str], filters: InputFilters, sort: str = 'last_run', limit: int = 100, offset: int = 0,
                with_facets: Optional[bool] = None, with_metadata: bool = True, with_folders: bool = True,
                with_page: bool = True, cached: bool = False) -> dict:
  """
  {inputs, total, root, location, here, folders: [{folder, name, count}], databases: [{database, count}], metadata}:
  a page of the inputs of the projects, and what to narrow them with.
  - Folders are of the inputs' full paths (database/path). `root`: the deepest folder of every match ignoring the
    folder filter, where the breadcrumb starts. `location`: the deepest folder of the matches in the folder (at least
    the folder: chains of single folders are skipped), `folders` the next level under it, `here` the inputs right in it.
  - `dates`: {recorded, modified: {count, unknown, days: [[day, count]], estimated?}} (dates_facet), with the metadata.
  - `databases`: those of the matches in the folder. `metadata`: [{key, count, distinct, values: [{value, count}]}],
    the inputs' data.metadata, most common values first; a key's facet ignores its own filter, so users can add values.
  The facets cost more than a page (they read every input in scope): by default they are counted for the first page
  only (`with_facets` None: offset == 0), and are None on the next ones. Without `with_metadata`, `databases` and
  `metadata` are None: the folders only, for a tree of folders that asks for each folder it opens. Without
  `with_folders`, `folders` and `here` are None: the web app asks for the count and the folders (fast) apart from
  the metadata (slow). Without `with_page`, `inputs` is empty: the facets only (a page sorts every match: with
  subprojects, as long as the facets). `cached`: the API's facets (served_facets), cached, with `stale`.
  """
  order, order_params = order_sql(sort)
  params = {**query_params(projects, filters), "limit": limit, "offset": offset}
  scope = scope_sql(projects)
  if not with_page:
    page = []
  else:
    # The live filter is a hashed lookup on the scope's rows (LIVE): filtered, then sorted. Until it was computed apart,
    # the page sorted every input first and checked it on the sorted ones until the page was full (a lookup in outputs each).
    with timed('page'):
      page = rows_of(f"""
        WITH s AS ({scope})
        SELECT {INPUT_COLUMNS}
        FROM {SCOPE_INPUTS}
        {where(filters.search() + filters.narrow())}
        ORDER BY {order}
        LIMIT :limit OFFSET :offset
      """, {**params, **order_params})
  if with_facets is None:
    with_facets = offset == 0
  if not with_facets:
    return {"inputs": page, "total": None, "databases": None, "folders": None, "root": None, "location": None,
            "here": None, "metadata": None, "dates": None, "annotation_sets": None, "labels": None}
  with_annotations = with_metadata and bool(filters.annotation_sets)
  if cached:
    with timed('version'):
      version = facets_version(projects)
    # the annotations' facets apart: they change with every box drawn, the metadata facets don't
    facets = {**served_facets(projects, filters, with_metadata, with_folders, version),
              **(cached_annotation_facets(tuple(projects), filters.key(), version + annotations_generation())
                 if with_annotations else no_annotation_facets(with_metadata))}
  else:
    facets = {**facets_of(scope, params, filters, with_metadata, with_folders),
              **(annotation_facets_of(scope, params, filters) if with_annotations else no_annotation_facets(with_metadata))}
  return {"inputs": page, **facets}


def no_annotation_facets(with_metadata: bool) -> dict:
  return {"annotation_sets": [] if with_metadata else None, "labels": [] if with_metadata else None}


def served_facets(projects: Sequence[str], filters: InputFilters, with_metadata: bool, with_folders: bool,
                  version: Optional[tuple] = None) -> dict:
  """
  The facets the API answers, without waiting for a metadata store to be built: cached (cached_facets), else counted
  now. When the scope's inputs or metadata changed since its store was built (seconds for millions of rows), the
  metadata is counted with that last store, the answer says `stale`, and the next store is built in the background:
  the web app asks again until it isn't. The matches, the total and the folders are always the current ones.
  The first time ever (no store to count with), the request builds it.
  `version`: facets_version, when it's known. The annotations (the sets the user sees, their generation) are in the cache's key only when a
  annotations filter is active.
  """
  from .. import background
  from . import metadata_store
  if version is None:
    version = facets_version(projects)
  if filters.has_annotation_filters():
    version = version + annotations_generation()
  with timed('facets') as span:
    uses_store = with_metadata and len(filters.meta_keys) <= MAX_STORE_FILTERS
    if uses_store and not metadata_store.ready(projects, version[:4]):
      found, store = metadata_store.last(projects)
      # a scope too big for a store last time (None) is looked at again by the request, like the first time
      if found and store is not None:
        background.submit(('metadata-store', tuple(projects)), lambda: metadata_store.store_of(projects, version[:4]))
        span['desc'] = 'stale: counted with the previous store'
        facets = facets_of(scope_sql(projects), query_params(projects, filters), filters, with_metadata, with_folders, version, store=store)
        return {**facets, "stale": True}
    facets = cached_facets(tuple(projects), filters.key(annotations=False), with_metadata, with_folders, version)
    span['desc'] = 'computed' if recorded('matches') else 'cached'
    return {**facets, "stale": False}


# Facets are cached for the same filters on the same inputs, as long as what they count is the same: users come back to
# the page, to filters they had, and everyone starts from the same unfiltered page, whose metadata facets are the
# slowest to count (every key and value of every input). `facets_version` says when they change:
# - inputs added to the scope (counted by id, not by run: a project's CI runs every few minutes on the same inputs);
# - metadata or missing files changed (metadata_changed: one counter for the server, in Redis, and in this process),
#   whichever project changed them: projects share inputs;
# - the inputs' dates changed (dates_changed);
# - which inputs the live filter hides (their count and ids, read after ensure_hidden): runs deleted or restored, and a
#   new run that shows an input it hid.
# FACETS_TTL bounds what the version can't see (SQL run by hand): with a 5-minute TTL, the first visit after 5 quiet
# minutes rebuilt the metadata store (~2 s for 2M rows), then counted. Without Redis, other processes' metadata changes
# aren't seen: the version then changes every FACETS_TTL_ALONE.
FACETS_TTL = 24 * 3600
FACETS_TTL_ALONE = 300
METADATA_GENERATION = "qaboard:inputs:metadata-generation"
# annotations added, deleted, restored or relabeled (annotations_changed): one counter, as sets are seen from every project. Only the
# annotations' facets read it (annotation_facets_of), and the other facets when an annotations filter is active
ANNOTATIONS_GENERATION = "qaboard:inputs:annotations-generation"
# apart: the metadata stores don't depend on the inputs' dates
DATES_GENERATION = "qaboard:inputs:dates-generation"

FACETS_VERSION_SQL = f"""
  SELECT count(*) AS n, max(test_input_id) AS last, count(*) FILTER (WHERE {HIDDEN}) AS hidden,
         coalesce(sum(test_input_id) FILTER (WHERE {HIDDEN}), 0) AS hidden_ids
  FROM input_projects WHERE project_id = ANY(:projects)
"""


def facets_version(projects: Sequence[str]) -> tuple:
  """
  What the facets of the projects' inputs depend on, besides the filters: cheap (the scope's rows of input_projects).
  Its first 4 items are what the metadata store depends on (metadata_store.store_of): not the live filter.
  """
  import time
  row = one_of(FACETS_VERSION_SQL, {"projects": list(projects)}) or {}
  generation: object = ('alone', int(time.time() // FACETS_TTL_ALONE))
  dates_generation: object = None
  # Not asked again for a while after it failed: redis-py tries to connect for seconds, and every facets request asks
  if redis_available():
    try:
      generation = redis_client.get(METADATA_GENERATION)
      dates_generation = redis_client.get(DATES_GENERATION)
    except Exception:
      redis_failed()
  return (int(row.get('n') or 0), row.get('last'), generation, local_generation[0],
          (int(row.get('hidden') or 0), int(row.get('hidden_ids') or 0)), dates_generation, local_dates_generation[0])


# metadata_changed in this process: without Redis, its own changes still reach its cached facets
local_generation = [0]
# annotations_changed in this process
local_annotations_generation = [0]


def annotations_generation() -> tuple:
  """What the annotations' facets depend on, besides the sets, the inputs and the filters"""
  import time
  generation: object = ('alone', int(time.time() // FACETS_TTL_ALONE))
  if redis_available():
    try:
      generation = redis_client.get(ANNOTATIONS_GENERATION)
    except Exception:
      redis_failed()
  return (generation, local_annotations_generation[0])


def annotations_changed():
  """
  Annotations were added, deleted, restored or relabeled (or who sees a set changed, or it was archived): the cached annotations'
  facets of every project are stale, they may see them. After the commit. Best effort, like metadata_changed.
  """
  local_annotations_generation[0] += 1
  if redis_available():
    try:
      redis_client.incr(ANNOTATIONS_GENERATION)
    except Exception:
      redis_failed()


def metadata_changed(project_id: str):
  """
  The metadata of inputs of the project changed: cached facets are stale, those of every project (they share inputs).
  After the change is committed, else a request in between would cache what was there before. Best effort: without
  Redis, other processes see it within FACETS_TTL_ALONE.
  """
  local_generation[0] += 1
  if redis_available():
    try:
      redis_client.incr(METADATA_GENERATION)
    except Exception:
      redis_failed()


local_dates_generation = [0]


def dates_changed():
  """The dates of inputs changed (jobs/input_dates.py): cached facets are stale. Like metadata_changed, after the commit"""
  local_dates_generation[0] += 1
  if redis_available():
    try:
      redis_client.incr(DATES_GENERATION)
    except Exception:
      redis_failed()


@hybrid_cache(ttl=FACETS_TTL, maxsize=64)
def cached_facets(projects: tuple, filters_key: str, with_metadata: bool, with_folders: bool, version: tuple) -> dict:
  """facets_of, cached: the arguments are the key (`version`: facets_version)"""
  filters = InputFilters.from_key(filters_key)
  return facets_of(scope_sql(projects), query_params(projects, filters), filters, with_metadata, with_folders, version)


def recorded_sql(alias: str, tz: str) -> str:
  """
  When it was recorded, as a clock's time, for the filter and its counts: what the metadata or the EXIF say, else when
  its file was created, else its first run here (`seen_at`): those in the time zone `tz` (a parameter)
  """
  return f"coalesce({alias}.recorded_at, {alias}.seen_at AT TIME ZONE 'UTC' AT TIME ZONE {tz})"


@hybrid_cache(ttl=FACETS_TTL, maxsize=64)
def cached_annotation_facets(projects: tuple, filters_key: str, version: tuple) -> dict:
  """annotation_facets_of, cached: the arguments are the key (`version`: facets_version, then annotations_generation)"""
  filters = InputFilters.from_key(filters_key)
  return annotation_facets_of(scope_sql(projects), query_params(projects, filters), filters)


def matches_sql(scope: str, filters: InputFilters, with_meta: bool = True) -> str:
  """
  WITH s (the scope), m: the inputs the search and live filters keep, once.
  `with_meta` False: without their metadata (NULL), for queries that neither count nor filter by it: reading the
  inputs' JSON is the costly part (60k inputs: ~150 ms of ~250).
  With `filters.m_passes`, the metadata filters are evaluated here, once per input (m.passes), not in every count.
  """
  meta = metadata_sql() if with_meta else "CAST(NULL AS jsonb)"
  passes = f", {filters.passes_sql()} AS passes" if filters.m_passes else ""
  return f"""
    WITH s AS ({scope}),
    m AS MATERIALIZED (
      SELECT ti.id, ti.public_id, ti.database, ti.path, {full_path_sql()} AS full_path,
             {meta} AS meta, ti.file_missing_since, ti.recorded_at, ti.file_created_at, ti.file_modified_at, ti.seen_at{passes}
      FROM {SCOPE_INPUTS}
      {where(filters.search())}
    )
  """


# The deepest folder of the matches in the folder filter, in SQL (common_folder of the smallest and largest full
# paths, bytewise), never above an absolute folder filter (:facet_folder, '' for none): the folders are counted under
# it in the same query, which reads the matches once. Then `rest`: a match's full path under that location.
LOCATION_CTES = """
  ends AS (SELECT min(m.full_path COLLATE "C") AS a, max(m.full_path COLLATE "C") AS b FROM m {narrow}),
  prefix AS (
    SELECT CASE WHEN a = b THEN a ELSE left(a, (
      SELECT coalesce(max(n), 0) FROM generate_series(1, least(length(a), length(b))) n WHERE left(a, n) = left(b, n)
    )) END AS p FROM ends
  ),
  -- never inside a URL's scheme: the common folder of s3://a/x and s3://b/y is the root, not 's3:/'
  common AS (SELECT CASE WHEN p IS NULL OR strpos(p, '/') = 0 OR regexp_replace(p, '/[^/]*$', '') ~ '^[a-z][a-z0-9+.-]*:/*$' THEN ''
                         ELSE regexp_replace(p, '/[^/]*$', '') END AS location FROM prefix),
  loc AS (
    SELECT CASE WHEN length(location) < length(CAST(:facet_folder AS text)) THEN CAST(:facet_folder AS text) ELSE location END AS location
    FROM common
  ),
  under AS (
    SELECT m.full_path, CASE WHEN loc.location = '' THEN ltrim(m.full_path, '/') ELSE substr(m.full_path, length(loc.location) + 2) END AS rest
    FROM m CROSS JOIN loc
    {under}
  )
"""


def location_ctes(narrow: List[str]) -> str:
  """LOCATION_CTES for the matches the filters `narrow` keep"""
  under = narrow + ["(loc.location = '' OR left(m.full_path, length(loc.location) + 1) = loc.location || '/')"]
  return LOCATION_CTES.format(narrow=where(narrow), under=where(under))


def no_jit():
  """
  These queries are estimated costly (they read every input in scope), above jit_above_cost: PostgreSQL then compiles
  them, every time, which costs more than it saves (~60-90 ms of ~800). For the rest of the request's transaction.
  """
  execute("SELECT set_config('jit', 'off', true)", {})


# facets_of's `store`: the scope's store of `version` (metadata_store.store_of)
CURRENT_STORE = object()


def facets_of(scope: str, params: dict, filters: InputFilters, with_metadata: bool = True, with_folders: bool = True,
              version: Optional[tuple] = None, memory: bool = True, store: Any = CURRENT_STORE) -> dict:
  """
  The facets in one query: the matches of the search and live filters are read once (the live filter costs one lookup
  per input in scope), then counted for the total, the folders, the metadata and each filtered key. The metadata
  facets are counted in memory (backend/inputs/metadata_store.py) when the scope's store can be (`version`: facets_version,
  if known), else in SQL (metadata_values_sql).
  """
  original_filters, given_store, store = filters, store, None
  if memory and with_metadata and len(filters.meta_keys) <= MAX_STORE_FILTERS:
    from . import metadata_store
    store = given_store if given_store is not CURRENT_STORE else \
      metadata_store.store_of(params['projects'], (version or facets_version(params['projects']))[:4])
  if filters.meta_keys and len(filters.meta_keys) <= MAX_STORE_FILTERS and (store is not None or not with_metadata):
    # the metadata filters, evaluated once per input in `m` (the SQL facets' key facets need the metadata itself)
    filters = copy.copy(filters)
    filters.m_passes = True
  reads_meta = bool(filters.matches) or (bool(filters.meta_keys) and not filters.m_passes)
  narrow = filters.narrow('m')
  from .lineage import from_runs_sql
  offline = filters.offline_sql('m')
  # bytewise: the common prefix of the smallest and largest paths is that of every path (not with a language's collation)
  columns = [
    f"(SELECT count(*) FROM m {where(narrow)}) AS total",
    f"""(SELECT json_build_array(min(m.full_path COLLATE "C"), max(m.full_path COLLATE "C")) FROM m
         {where(filters.in_database('m') + filters.in_metadata('m') + filters.in_files('m'))}) AS root""",
    # the inputs the filters would show but for their missing file, or their folder out of the server's reach: the
    # page says how many it hides
    f"(SELECT count(*) FROM m {where(filters.narrow('m', files=False) + filters.in_files('m', missing=False) + ['m.file_missing_since IS NOT NULL'])}) AS missing",
    (f"(SELECT count(*) FROM m {where(filters.narrow('m', files=False) + filters.in_files('m', reach=False) + [offline])}) AS offline"
     if offline else "0 AS offline"),
    "(SELECT location FROM loc) AS location",
    # the inputs made from runs among those the other filters keep: the Origin filter says how many
    f"(SELECT count(*) FROM m {where(filters.narrow('m', files=False) + filters.in_files('m', origin=False) + [from_runs_sql('m')])}) AS from_runs",
  ]
  if with_folders:
    # at the root (''): '/data/a.png' is in '/data', a relative database's 'inputs/a.png' in 'inputs', an input in a
    # bucket 's3://frames/night/1.png' in 's3://frames'
    columns += [
      f"""(SELECT coalesce(json_agg(f), '[]') FROM (
            SELECT coalesce(substring(u.rest from '^[a-z][a-z0-9+.-]*://[^/]*'), split_part(u.rest, '/', 1)) AS name,
                   bool_or(u.full_path LIKE '/%') AS absolute, count(*) AS count FROM under u
            WHERE strpos(u.rest, '/') > 0
            GROUP BY 1, u.full_path LIKE '/%' ORDER BY 1 LIMIT {MAX_FOLDERS}
          ) f) AS folders""",
      "(SELECT count(*) FROM under u WHERE strpos(u.rest, '/') = 0) AS here",
    ]
  extra: dict = {"facet_folder": filters.folder if filters.folder.startswith('/') else ''}
  if with_metadata:
    columns.append(
      f"""(SELECT coalesce(json_agg(d), '[]') FROM (
            SELECT m.database, count(*) AS count FROM m {where(filters.in_folder('m') + filters.in_metadata('m') + filters.in_files('m'))}
            GROUP BY m.database ORDER BY count(*) DESC, m.database LIMIT {MAX_DATABASES}
          ) d) AS databases""")
    columns += [f"{dates_facet_sql(filters, kind)} AS {kind}_days" for kind in input_dates.KINDS]
    extra['facet_tz'] = filters.tz
  if store is not None:
    # counted in memory (backend/inputs/metadata_store.py): the matches, and which metadata filters each passes
    base = filters.in_folder('m') + filters.in_database('m') + filters.in_matches('m') + filters.in_dates('m') + filters.in_annotations('m') + filters.in_files('m')
    passes = "m.passes" if filters.meta_keys else "0"
    columns.append(f"(SELECT string_agg(m.id || ' ' || {passes}, ' ') FROM m {where(base)}) AS metadata_matches")
  elif with_metadata:
    columns.append(f"(SELECT coalesce(json_agg(r), '[]') FROM (WITH {metadata_values_sql(filters)}) r) AS metadata")
    # each filtered key's facet, counted without its own filter, on the same matches
    for i, key in enumerate(filters.meta_keys):
      sql, key_params = key_facet_sql(filters, key, f"k{i}")
      columns.append(f"(SELECT coalesce(json_agg(r), '[]') FROM (WITH {sql}) r) AS key_facet_{i}")
      extra.update(key_params)
  no_jit()
  with timed('matches'):
    facets = one_of(f"{matches_sql(scope, filters, with_meta=reads_meta)}, {location_ctes(narrow)} SELECT {', '.join(columns)}",
                    {**params, **extra}) or {}
  root = common_folder(*(facets.get('root') or [None, None]))
  location = facets.get('location') or ''
  def folder_of(f):
    return f"{location}/{f['name']}" if location else f"/{f['name']}" if f['absolute'] else f['name']
  if store is not None:
    from .metadata_store import counted
    try:
      with timed('count'):
        metadata_rows, key_facets = counted(store, facets.get('metadata_matches'), len(filters.meta_keys), filters.meta_keys)
    except Exception:
      # a bug in memory: the SQL facets still answer (once more the matches, ~0.1-0.3 s)
      logger.exception("could not count the metadata facets in memory: counted in SQL")
      return facets_of(scope, params, original_filters, with_metadata, with_folders, version, memory=False)
  else:
    metadata_rows = facets.get('metadata') or []
    key_facets = {key: (facets.get(f'key_facet_{i}') or [None])[0] for i, key in enumerate(filters.meta_keys)} if with_metadata else {}
  return {
    "total": int(facets.get('total') or 0),
    # how many inputs match but for their missing file (shown or not, see `missing` in InputFilters)
    "missing": int(facets.get('missing') or 0),
    # how many match but are out of the server's reach (shown or not, see `reach` in InputFilters)
    "offline": int(facets.get('offline') or 0),
    # how many were made from runs (input_edges), whether `origin` keeps only them or not
    "from_runs": int(facets.get('from_runs') or 0),
    "root": root,
    "location": location,
    "here": int(facets.get('here') or 0) if with_folders else None,
    "folders": [{"folder": folder_of(f), "name": f['name'], "count": int(f['count'])} for f in facets.get('folders') or []] if with_folders else None,
    "databases": [{"database": d['database'], "count": int(d['count'])} for d in facets.get('databases') or []] if with_metadata else None,
    "metadata": metadata_facets(filters, metadata_rows, key_facets) if with_metadata else None,
    "dates": {kind: dates_facet(facets.get(f'{kind}_days') or [], kind) for kind in input_dates.KINDS} if with_metadata else None,
  }


def dates_facet_sql(filters: InputFilters, kind: str) -> str:
  """[[day, source, count]], a day null for the inputs without the date: those that match the filters but this date's own"""
  # a modification time is an instant: its day is the time zone's (:facet_tz)
  date, source = "m.file_modified_at AT TIME ZONE 'UTC' AT TIME ZONE :facet_tz", "'file'"
  if kind == 'recorded':
    date = recorded_sql('m', ':facet_tz')
    source = "CASE WHEN m.recorded_at IS NOT NULL THEN 'recorded' WHEN m.file_created_at IS NOT NULL THEN 'file' ELSE 'run' END"
  clauses = (filters.in_folder('m') + filters.in_database('m') + filters.in_keys('m') + filters.in_matches('m')
             + filters.in_dates('m', but=kind) + filters.in_annotations('m') + filters.in_files('m'))
  return f"""(SELECT coalesce(json_agg(json_build_array(d.day, d.source, d.count) ORDER BY d.day), '[]') FROM (
            SELECT ({date})::date AS day, {source} AS source, count(*) AS count FROM m {where(clauses)} GROUP BY 1, 2
          ) d)"""


def dates_facet(rows: List[list], kind: str) -> dict:
  """
  {count, unknown, days: [[day, count]]}: how many inputs have the date, how many don't, and how many each day that has
  some. When recorded, `estimated`: {file, run}, how many of `count` only have their file's date, or their first run's.
  """
  days: Dict[str, int] = {}
  estimated = {"file": 0, "run": 0}
  unknown = 0
  for day, source, count in rows:
    if day is None:
      unknown += int(count)
      continue
    days[day] = days.get(day, 0) + int(count)
    if source in estimated:
      estimated[source] += int(count)
  return {"count": sum(days.values()), "unknown": unknown, "days": [[day, count] for day, count in days.items()],
          **({"estimated": estimated} if kind == 'recorded' else {})}


# the labels facet: at most that many, the most frequent first
MAX_LABELS = 200


def annotation_facets_of(scope: str, params: dict, filters: InputFilters) -> dict:
  """
  The annotations' facets of the matches, in one query: {annotation_sets: [{id, count}] (the API adds their names), labels:
  [{label, count}]}. How many inputs have annotations in each set (with the label filtered by, if any: not the set filter),
  and with each label (in the set filtered by, else in the sets shown: not the label filter). The other filters apply.
  """
  p = filters.prefix
  others = filters.in_folder('m') + filters.in_database('m') + filters.in_keys('m') + filters.in_matches('m') + filters.in_dates('m') + filters.in_files('m')
  from .annotation_catalog import has_label_sql, LABELS_OF
  label = f" AND {has_label_sql(f'{p}_annotation_label')}" if filters.label else ""
  reads_meta = bool(filters.matches) or bool(filters.meta_keys)
  # "has annotations" restricts the labels and sets listed to inputs with annotations anyway: nothing to add for it
  no_jit()
  facets = one_of(f"""{matches_sql(scope, filters, with_meta=reads_meta)}
    SELECT
      (SELECT coalesce(json_agg(fs), '[]') FROM (
        SELECT a.set_id AS id, count(DISTINCT m.id) AS count
        FROM m JOIN annotations a ON a.input_id = m.id AND a.deleted_at IS NULL
          AND a.set_id = ANY(CAST(:{p}_annotation_sets AS integer[])){label}
        {where(others)}
        GROUP BY a.set_id
      ) fs) AS annotation_sets,
      (SELECT coalesce(json_agg(fl), '[]') FROM (
        SELECT l.label, count(DISTINCT m.id) AS count
        FROM m JOIN annotations a ON a.input_id = m.id AND a.deleted_at IS NULL
          AND a.set_id = ANY(CAST(:{p}_annotation_set_ids AS integer[]))
        {LABELS_OF}
        {where(others)}
        GROUP BY l.label ORDER BY count(DISTINCT m.id) DESC, l.label LIMIT {MAX_LABELS}
      ) fl) AS labels
  """, params) or {}
  return {
    "annotation_sets": [{"id": s['id'], "count": int(s['count'])} for s in facets.get('annotation_sets') or []],
    "labels": [{"label": label['label'], "count": int(label['count'])} for label in facets.get('labels') or []],
  }


def metadata_values_sql(filters: InputFilters, key: bool = False, search: str = '', key_param: str = 'facet_key') -> str:
  """
  The CTEs (to follow a WITH) and the SELECT of one row per key of the data.metadata of `m`, the most common keys:
  (key, count, distinct, type, min, max, low, high, bins, values: [{value, count}] the most common, histogram: [{bin, count}]).
  `type`: number, boolean or string when all its values are of that JSON type, else mixed; text that reads as a number
  (NUMERIC_TEXT) counts as a number, and `numbers_as_text` says some are. Numbers have their min and max, and a
  histogram of `bins` bins from `low` to `high` (the empty ones missing): from the distinct values, in the same pass.
  Positive numbers spanning decades (METADATA_LOG_RATIO) also have `log_histogram`, bins evenly spaced in log(value). With `key`, only the key :facet_key (`filters` are then the other keys' filters); with `search`, a
  condition on `d.value`, only its values that pass it. `key_param`: the name of the key's parameter, for several keys in one query.
  """
  clauses = filters.in_folder('m') + filters.in_database('m') + filters.in_metadata('m') + filters.in_files('m')
  bins = METADATA_HISTOGRAM_BINS
  # integers that span fewer than `bins`: a bin each, [n, n+1)
  few = f"k.integers AND k.max - k.min < {bins}"
  t = METADATA_TYPES
  # Counted on input_metadata (a row per input and key, its value's id and JSON type), grouped by the value's id: no
  # JSON read, no text compared. The values' text and number are read once per distinct value (metadata_values).
  # Casts: none, metadata_values.number is the value as a numeric when it reads as one.
  # Bins: multiply before dividing, exact on numerics; not width_bucket, whose division rounds before PostgreSQL 14
  # (1 in [0, 3) with 3 bins: 1/3*3 = 0.99..., the first bin).
  # The keys are their ids until the last SELECT.
  one_key = f" AND im.key_id = (SELECT id FROM metadata_keys WHERE key = :{key_param})" if key else ""
  search_sql = f"WHERE {search}" if search else ""
  return f"""
    c AS (
      SELECT im.value_id, count(*)::int AS count,
             bool_or(im.type = {t['string']}) AS text, bool_and(im.type = {t['boolean']}) AS boolean, bool_and(im.type = {t['string']}) AS string
      FROM m JOIN input_metadata im ON im.test_input_id = m.id{one_key}
      {where(clauses)} GROUP BY 1
    ),
    v AS (
      SELECT d.key_id, d.value, c.count, d.number IS NOT NULL AS number, d.number AS num, c.text, c.boolean, c.string
      FROM c JOIN metadata_values d ON d.id = c.value_id {search_sql}
    ),
    k AS (
      SELECT x.*, mk.key FROM (
        SELECT key_id, sum(count)::int AS count, count(*)::int AS distinct,
               CASE WHEN bool_and(number) THEN 'number' WHEN bool_and(boolean) THEN 'boolean'
                    WHEN bool_and(string) THEN 'string' ELSE 'mixed' END AS type,
               min(num) AS min, max(num) AS max,
               bool_and(CASE WHEN number THEN num = trunc(num) END) AS integers,
               bool_or(number AND text) AS numbers_as_text
        FROM v GROUP BY key_id
      ) x JOIN metadata_keys mk ON mk.id = x.key_id
      ORDER BY x.count DESC, mk.key LIMIT {MAX_METADATA_KEYS}
    ),
    b AS (
      SELECT k.key_id, k.min AS low,
             CASE WHEN {few} THEN k.max + 1 ELSE k.max END AS high,
             CASE WHEN {few} THEN (k.max - k.min + 1)::int WHEN k.max > k.min THEN {bins} ELSE 1 END AS bins
      FROM k WHERE k.type = 'number'
    ),
    h AS (
      SELECT b.key_id, CASE WHEN NOT v.number THEN NULL
                            WHEN b.high > b.low THEN least(div((v.num - b.low) * b.bins, b.high - b.low)::int + 1, b.bins)
                            ELSE 1 END AS bin,
             sum(v.count)::int AS count
      FROM b JOIN v ON v.key_id = b.key_id GROUP BY 1, 2
    ),
    hist AS (
      SELECT key_id, json_agg(json_build_object('bin', bin, 'count', count) ORDER BY bin) AS histogram FROM h
      WHERE bin IS NOT NULL GROUP BY key_id
    ),
    lb AS (
      SELECT k.key_id, ln(k.min::float8) AS low, ln(k.max::float8) AS high FROM k
      WHERE k.type = 'number' AND k.min > 0 AND k.max >= k.min * {METADATA_LOG_RATIO} AND NOT ({few})
    ),
    lh AS (
      SELECT lb.key_id, least(floor((ln(v.num::float8) - lb.low) * {bins} / (lb.high - lb.low))::int + 1, {bins}) AS bin,
             sum(v.count)::int AS count
      FROM lb JOIN v ON v.key_id = lb.key_id AND v.number GROUP BY 1, 2
    ),
    loghist AS (
      SELECT key_id, json_agg(json_build_object('bin', bin, 'count', count) ORDER BY bin) AS histogram FROM lh GROUP BY key_id
    )
    SELECT k.key, k.count, k.distinct, k.type, k.min, k.max, k.integers, k.numbers_as_text, b.low, b.high, b.bins,
           (SELECT json_agg(json_build_object('value', top.value, 'count', top.count)) FROM (
              SELECT v.value, v.count FROM v WHERE v.key_id = k.key_id ORDER BY v.count DESC, v.value LIMIT {MAX_METADATA_FACET_VALUES}
            ) top) AS values,
           hist.histogram, lb.low AS log_low, lb.high AS log_high, loghist.histogram AS log_histogram
    FROM k LEFT JOIN b ON b.key_id = k.key_id LEFT JOIN hist ON hist.key_id = k.key_id
    LEFT JOIN lb ON lb.key_id = k.key_id LEFT JOIN loghist ON loghist.key_id = k.key_id
  """


def as_number(value, rounded: bool = False) -> Union[int, float, None]:
  """A numeric (Decimal, or a JSON number) as an int when it's one, else a float. `rounded`: to 12 digits (bins' bounds: 2.7, not 2.6999999999999997)"""
  if value is None:
    return None
  if not rounded and float(value).is_integer():
    return int(value)
  number = float(f"{float(value):.12g}") if rounded else float(value)
  return int(number) if number.is_integer() and abs(number) < 2 ** 53 else number


def facet_of(row: dict) -> dict:
  """
  {key, count, distinct, type, values: [{value, count}]}, and for numbers {min, max, integers (all are), histogram:
  [{start, end, count}]} (bins from start, inclusive, to end, exclusive but the last; integers spanning fewer than 20:
  a bin per integer, [n, n + 1)), `numbers_as_text` when some are text ("800"), and for positive numbers spanning
  decades, `log_histogram`: the same, with bins evenly spaced in log(value)
  """
  facet = {"key": row['key'], "count": int(row['count']), "distinct": int(row['distinct']), "type": row.get('type') or 'mixed',
           "values": sorted(({"value": v['value'], "count": int(v['count'])} for v in row.get('values') or []),
                            key=lambda v: (-v['count'], v['value']))}
  if facet['type'] == 'number' and row.get('bins'):
    low, high, bins = float(row['low']), float(row['high']), int(row['bins'])
    width = (high - low) / bins
    counts = {int(b['bin']): int(b['count']) for b in row.get('histogram') or []}
    facet.update({
      "min": as_number(row['min']), "max": as_number(row['max']), "integers": bool(row.get('integers')),
      "histogram": [{"start": as_number(low + i * width, True), "end": as_number(low + (i + 1) * width, True), "count": counts.get(i + 1, 0)}
                    for i in range(bins)],
    })
    if row.get('numbers_as_text'):
      facet['numbers_as_text'] = True
    if row.get('log_low') is not None and row.get('log_high') is not None:
      log_low, log_high, log_bins = float(row['log_low']), float(row['log_high']), METADATA_HISTOGRAM_BINS
      log_width = (log_high - log_low) / log_bins
      log_counts = {int(b['bin']): int(b['count']) for b in row.get('log_histogram') or []}
      # the ends are the min and max themselves, not exp(ln(x)) that rounds
      def edge(i):
        return facet['min'] if i == 0 else facet['max'] if i == log_bins else as_number(math.exp(log_low + i * log_width), True)
      facet['log_histogram'] = [{"start": edge(i), "end": edge(i + 1), "count": log_counts.get(i + 1, 0)} for i in range(log_bins)]
  return facet


def key_facet_sql(filters: InputFilters, key: str, name: str, search: Optional[str] = None) -> tuple:
  """
  (CTEs and SELECT to follow a WITH, their parameters) of the facet of `key`, counted on the matches `m` that the other
  keys' filters keep (users add values, or move their range); with `search`, of its values that have its words
  (input_collections.text_terms: those that the filter {text: search} keeps).
  `name` makes its parameters unique in a query.
  """
  # the same filters (the missing files and the reach too), but the key's own
  others = filters.but(prefix=f'other_{name}', metadata={k: v for k, v in filters.metadata.items() if k != key})
  params: dict = {**others.params(), f"facet_key_{name}": key}
  search_sql = ''
  if search:
    from .collections import text_sql, text_terms
    search_sql, search_params = text_sql("d.value", text_terms(search), "facet_text")
    params.update(search_params)
  return metadata_values_sql(others, key=True, search=search_sql, key_param=f"facet_key_{name}"), params


def key_facet(matches: str, params: dict, filters: InputFilters, key: str, search: Optional[str] = None) -> Optional[dict]:
  """The facet of `key` (key_facet_sql) in a query of its own. None when no input has it."""
  sql, key_params = key_facet_sql(filters, key, 'search', search)
  no_jit()
  rows = rows_of(f"{matches}, {sql}", {**params, **key_params})
  return facet_of(rows[0]) if rows else None


def metadata_facets(filters: InputFilters, rows: List[dict], key_facets: Dict[str, Optional[dict]]) -> List[dict]:
  """
  [{key, count, distinct, type, values: [{value, count}], (numbers) min, max, histogram}]: the keys of the matches'
  data.metadata, the most common first, with their most common values, from `rows` (metadata_values_sql, counted with
  every filter). A key with a filter is counted without it: `key_facets` (key_facet_sql's rows, None when no input has it).
  """
  facets: Dict[str, dict] = {row['key']: facet_of(row) for row in rows}
  for key in filters.meta_keys:
    # the filtered keys too, when nothing has them anymore: users can remove their filter
    row = key_facets.get(key)
    facets[key] = facet_of(row) if row else {"key": key, "count": 0, "distinct": 0, "type": "mixed", "values": []}
  return sorted(facets.values(), key=lambda f: (-f['count'], f['key']))


def metadata_values(projects: Sequence[str], filters: InputFilters, key: str, search: str = '') -> dict:
  """
  {key, count, distinct, type, values, ...}: the values of a key that have the words of `search`, like the filter
  {key: {text: search}} (input_collections.text_terms), the most common first, counted on the inputs the filters keep but the key's own: a facet's search, when it has more values
  than it lists. `distinct`: how many values match.
  """
  params = query_params(projects, filters)
  facet = key_facet(matches_sql(scope_sql(projects), filters), params, filters, key, search=search or None)
  return facet or {"key": key, "count": 0, "distinct": 0, "type": "mixed", "values": []}


def list_input_ids(projects: Sequence[str], filters: InputFilters, sort: str = 'last_run', cap: int = 50_000) -> dict:
  """
  {ids, total, too_many}: the ids of every input that matches the filters, in the order of the list, for "Select all
  matching". At most `cap` ids: when more match, `too_many` is true, `ids` empty and `total` None (not counted).
  """
  order, order_params = order_sql(sort)
  params = {**query_params(projects, filters), **order_params, "limit": cap + 1}
  rows = rows_of(f"""
    WITH s AS ({scope_sql(projects)})
    SELECT ti.id, ti.public_id
    FROM {SCOPE_INPUTS}
    {where(filters.search() + filters.narrow())}
    ORDER BY {order}
    LIMIT :limit
  """, params)
  if len(rows) > cap:
    return {"ids": [], "total": None, "too_many": True}
  # named like the inputs of the list: by their public id with api.hide_integer_ids (backend/integer_ids.py)
  from ..integer_ids import hidden
  public = hidden()
  return {"ids": [row['public_id'] if public and row['public_id'] else int(row['id']) for row in rows], "total": len(rows), "too_many": False}


def list_regions(projects: Sequence[str], filters: InputFilters, sort: str = 'last_run', cap: int = 50_000) -> dict:
  """
  {regions: [{input, region}], too_many}: the regions (boxes) of the inputs that match the filters, in the order of the list: those in the sets
  and with the label filtered by. As a collection's members (collections.clean_members): `region` has its `annotation`, {id}: the box's public id.
  At most `cap`: when there are more, `too_many` is true and `regions` empty.
  """
  from .annotation_catalog import has_label_sql
  order, order_params = order_sql(sort)
  params = {**query_params(projects, filters), **order_params, "limit": cap + 1}
  p = filters.prefix
  with_label = f" AND {has_label_sql(f'{p}_annotation_label')}" if filters.label is not None else ""
  rows = rows_of(f"""
    WITH s AS ({scope_sql(projects)})
    SELECT ti.id, ti.public_id, a.region, a.public_id AS annotation
    FROM {SCOPE_INPUTS}
    JOIN annotations a ON a.input_id = ti.id AND a.deleted_at IS NULL AND a.region IS NOT NULL AND a.set_id = ANY(CAST(:{p}_annotation_set_ids AS integer[])){with_label}
    {where(filters.search() + filters.narrow())}
    ORDER BY {order}, a.id
    LIMIT :limit
  """, params)
  if len(rows) > cap:
    return {"regions": [], "too_many": True}
  from ..integer_ids import hidden
  public = hidden()
  return {"too_many": False, "regions": [
    {"input": row['public_id'] if public and row['public_id'] else int(row['id']), "region": {**row['region'], "annotation": {"id": row['annotation']}}} for row in rows]}


def matching_input_ids(projects: Sequence[str], filters: InputFilters, cap: int) -> List[int]:
  """The ids of the inputs that match the filters (at most `cap`, the latest run first): what smart search ranks"""
  rows = execute(f"""
    WITH s AS ({scope_sql(projects)})
    SELECT ti.id
    FROM {SCOPE_INPUTS}
    {where(filters.search() + filters.narrow())}
    ORDER BY {ORDERS['last_run']}
    LIMIT :limit
  """, {**query_params(projects, filters), "limit": cap})
  return [int(row[0]) for row in rows]


def inputs_by_ids(projects: Sequence[str], ids: Sequence[int]) -> List[dict]:
  """The rows of these inputs of the projects, like list_inputs' page, in the order of `ids`"""
  if not ids:
    return []
  rows = rows_of(f"""
    WITH s AS (SELECT * FROM ({scope_sql(projects)}) scope WHERE test_input_id = ANY(:ids))
    SELECT {INPUT_COLUMNS}
    FROM {SCOPE_INPUTS}
  """, {**projects_params(projects), "ids": [int(i) for i in ids]})
  by_id = {int(row['id']): row for row in rows}
  return [by_id[int(i)] for i in ids if int(i) in by_id]


def input_refs_after(projects: Sequence[str], filters: InputFilters, after: int = 0, limit: int = 500) -> List[dict]:
  """
  [{id, database, path}]: the next `limit` inputs that match the filters, by id after `after`, for "Check files"
  (api/inputs.py check_files), a chunk per request
  """
  params = {**query_params(projects, filters), "after": after, "limit": limit}
  return rows_of(f"""
    -- in their order before they're read: else every chunk read all the inputs of the projects, then sorted them
    WITH s AS (SELECT * FROM ({scope_sql(projects)}) every WHERE test_input_id > :after ORDER BY test_input_id OFFSET 0)
    SELECT ti.id, ti.database, ti.path
    FROM {SCOPE_INPUTS}
    {where(filters.search() + filters.narrow())}
    ORDER BY s.test_input_id
    LIMIT :limit
  """, params)


# Adding inputs before any run (api/inputs.py add_inputs): `qa inputs add`, qaboard.inputs.add()

ADD_TEST_INPUTS = """
  INSERT INTO test_inputs (scope, database, path, data, public_id)
  SELECT t.scope, t.database, t.path, '{}', t.public_id
  FROM unnest(CAST(:scopes AS text[]), CAST(:databases AS text[]), CAST(:paths AS text[]), CAST(:public_ids AS text[])) AS t(scope, database, path, public_id)
  ON CONFLICT (scope, database, path) DO NOTHING
"""
# metadata given when adding is merged into data.metadata, where runs write theirs (qaboard.yaml inputs.metadata; a
# run that sends its own replaces it, api/outputs.py). Inputs are shared by the projects of their scope
# (inputs/scopes.py): every project of the server by default, see docs/todo/inputs.md.
MERGE_METADATA = """
  UPDATE test_inputs ti SET data = (
    coalesce(ti.data::jsonb, '{}'::jsonb)
    || jsonb_build_object('metadata', coalesce(ti.data::jsonb -> 'metadata', '{}'::jsonb) || t.metadata::jsonb)
  )::json, dates_checked_at = NULL
  FROM unnest(CAST(:scopes AS text[]), CAST(:databases AS text[]), CAST(:paths AS text[]), CAST(:metadatas AS text[])) AS t(scope, database, path, metadata)
  WHERE ti.scope = t.scope AND ti.database = t.database AND ti.path = t.path AND t.metadata IS NOT NULL
    -- added again with what they have: rewriting them, in each index of the table, took most of the time
    AND (ti.dates_checked_at IS NOT NULL
         OR coalesce(ti.data::jsonb -> 'metadata', '{}'::jsonb) || t.metadata::jsonb IS DISTINCT FROM ti.data::jsonb -> 'metadata')
"""
ADD_INPUT_PROJECTS = """
  INSERT INTO input_projects (test_input_id, project_id, first_run_at, last_run_at, runs)
  SELECT ti.id, :project, :now, :now, 0
  FROM unnest(CAST(:scopes AS text[]), CAST(:databases AS text[]), CAST(:paths AS text[])) AS t(scope, database, path)
  JOIN test_inputs ti ON ti.scope = t.scope AND ti.database = t.database AND ti.path = t.path
  ON CONFLICT (test_input_id, project_id) DO NOTHING
  RETURNING test_input_id
"""


def add_inputs(project_id: str, inputs: Sequence[dict], now: Optional[datetime.datetime] = None) -> List[dict]:
  """
  Adds inputs to the project's, before any run: `inputs` [{database, path, metadata (a dict or None)}], cleaned and
  without duplicates. Inputs the project already has are left as they are (except their metadata, merged).
  [{id, database, path, new}] in their order: `new` if the project didn't have it.
  """
  if not inputs:
    return []
  import json
  from . import scopes as input_scopes
  # one lookup per kind of database (in the repository or not), not per input
  scopes: Dict[bool, str] = {}
  def scope_for(database):
    relative = input_scopes.is_relative(database)
    if relative not in scopes:
      scopes[relative] = input_scopes.scope_of(project_id, database)
    return scopes[relative]
  params = {
    "project": project_id, "now": now or utcnow(),
    "databases": [i['database'] for i in inputs], "paths": [i['path'] for i in inputs],
    "scopes": [scope_for(i['database']) for i in inputs],
    "metadatas": [json.dumps(i['metadata']) if i.get('metadata') else None for i in inputs],
  }
  if any(params['scopes']):
    from ..database import db_session
    input_scopes.ensure_scoped_uniqueness(db_session)
  # raw SQL: the model's default doesn't give them their public id (backend/public_ids.py)
  execute(ADD_TEST_INPUTS, {**params, "public_ids": [new_public_id() for _ in params['paths']]})
  if any(m is not None for m in params['metadatas']):
    execute(MERGE_METADATA, params)
  new = {row['test_input_id'] for row in rows_of(ADD_INPUT_PROJECTS, params)}
  rows = rows_of("""
    SELECT ti.id, ti.public_id, ti.database, ti.path FROM unnest(CAST(:scopes AS text[]), CAST(:databases AS text[]), CAST(:paths AS text[])) WITH ORDINALITY AS t(scope, database, path, position)
    JOIN test_inputs ti ON ti.scope = t.scope AND ti.database = t.database AND ti.path = t.path ORDER BY t.position
  """, params)
  return [{**row, "new": row['id'] in new} for row in rows]


def input_by_id(input_id: int) -> Optional[dict]:
  return one_of("SELECT id, public_id, database, path, data, file_missing_since, recorded_at, file_created_at, file_modified_at, file_owner, image_width, image_height FROM test_inputs WHERE id = :id", {"id": input_id})


def image_size_of(input_id: int) -> tuple:
  """(width, height) of the input's image, as the server recorded it (record_image_size), (None, None) if unknown"""
  row = one_of("SELECT image_width, image_height FROM test_inputs WHERE id = :id", {"id": input_id}) or {}
  return row.get('image_width'), row.get('image_height')


def image_sizes_of(input_ids: Sequence[int]) -> List[dict]:
  """[{id, image_width, image_height}] of the inputs whose size the server recorded"""
  if not input_ids:
    return []
  return rows_of("""
    SELECT id, image_width, image_height FROM test_inputs
    WHERE id = ANY(CAST(:ids AS integer[])) AND image_width IS NOT NULL AND image_height IS NOT NULL
  """, {"ids": list(set(input_ids))})


def record_image_size(input_id: int, width: int, height: int) -> bool:
  """Records the size of the input's image (as shown, EXIF applied): whether it changed. The caller commits."""
  return execute("""
    UPDATE test_inputs SET image_width = :width, image_height = :height
    WHERE id = :id AND (image_width IS DISTINCT FROM :width OR image_height IS DISTINCT FROM :height)
  """, {"id": input_id, "width": int(width), "height": int(height)}).rowcount > 0


def input_in_scope(input_id: int, projects: Sequence[str]) -> Optional[dict]:
  """The input with its runs in the projects, None if they never ran on it"""
  return one_of(f"""
    WITH s AS ({scope_sql(projects)})
    SELECT {INPUT_COLUMNS} FROM s JOIN test_inputs ti ON ti.id = s.test_input_id WHERE ti.id = :id
  """, {**projects_params(projects), "id": input_id})


def input_stats(input_id: int, projects: Sequence[str]) -> dict:
  return one_of("""
    SELECT min(first_run_at) AS first_run_at, max(last_run_at) AS last_run_at, coalesce(sum(runs), 0)::int AS runs
    FROM input_projects WHERE test_input_id = :id AND project_id = ANY(:projects)
  """, {"id": input_id, "projects": list(projects)}) or {}


def in_collections_of(input_id: int, collection_projects: Sequence[str], user_id: Optional[int] = None) -> bool:
  """
  Whether a version of a collection of the projects that the user sees has the input (e.g. collections of an ancestor
  seen from a subproject): shared ones, and the user's own
  """
  return one_of(f"""
    SELECT 1 AS found FROM collection_members m
    JOIN collection_versions v ON v.id = m.version_id JOIN collections c ON c.id = v.collection_id
    WHERE m.test_input_id = :id AND c.project_id = ANY(:projects) AND {VISIBLE} LIMIT 1
  """, {"id": input_id, "projects": list(collection_projects), "user_id": user_id}) is not None


# inputs that share a path, listed for people to choose
MAX_SAME_PATH = 50


def inputs_at(path: str, database: Optional[str], projects: Sequence[str], collection_projects: Sequence[str], user_id: Optional[int] = None,
              limit: int = MAX_SAME_PATH) -> List[dict]:
  """
  The inputs with this path (in the database, if said) that are seen from a project: used by runs of `projects`, or in a
  collection of `collection_projects` that the user sees (as input_in_scope and in_collections_of say for one). The latest used
  first. From the index on the path (or the unique one on the database and the path): 0.2 ms among 300,000 inputs. How many
  inputs of the server have the path counts, a lookup each: 40 ms for 10,000 databases with a video.mp4.
  """
  no_jit()
  return rows_of(f"""
    SELECT {INPUT_COLUMNS} FROM test_inputs ti
    CROSS JOIN LATERAL (
      SELECT min(first_run_at) AS first_run_at, max(last_run_at) AS last_run_at, coalesce(sum(runs), 0)::int AS runs, count(*) AS found
      FROM input_projects WHERE test_input_id = ti.id AND project_id = ANY(:projects)
    ) s
    WHERE ti.path = :path {'AND ti.database = :database' if database is not None else ''} AND (s.found > 0 OR EXISTS (
      SELECT 1 FROM collection_members m
      JOIN collection_versions v ON v.id = m.version_id JOIN collections c ON c.id = v.collection_id
      WHERE m.test_input_id = ti.id AND c.project_id = ANY(:collection_projects) AND {VISIBLE}
    ))
    ORDER BY s.last_run_at DESC NULLS LAST, ti.id DESC LIMIT :limit
  """, {"path": path, **({"database": database} if database is not None else {}), "projects": list(projects),
        "collection_projects": list(collection_projects), "user_id": user_id, "limit": limit})


# batches listed with an input
MAX_INPUT_BATCHES = 30


def runs_and_batches(input_id: int, projects: Sequence[str], limit: int = MAX_RUNS, batches_limit: int = MAX_INPUT_BATCHES) -> tuple:
  """
  (runs, batches) of the projects on the input, the latest first: its latest runs, deleted or not, and the batches that ran on it,
  [{batch, project, runs, last_run_at, commit (of its latest run), branch}]. Batches are named in batch files: it says which of
  them use the input, for the commits that ran. Runs that were deleted count.
  """
  # the next input that has runs, from the index: many inputs have none, and PostgreSQL looks for them in every batch of the projects
  if (one_of("SELECT min(test_input_id) AS id FROM outputs WHERE test_input_id >= :id", {"id": input_id}) or {}).get('id') != input_id:
    return [], []
  # Every run of the projects on the input is read, once for both.
  # `latest`: [when in microseconds, id] of a batch's latest run, whose commit is read once per batch listed. Sorting the runs
  # to find it (array_agg(hexsha ORDER BY created_date)) took most of the time: 1.7 s for 600k runs, 0.6 s this way.
  found = rows_of("""
    WITH r AS MATERIALIZED (
      SELECT o.id, o.created_date, b.label, c.project_id
      FROM outputs o JOIN batches b ON b.id = o.batch_id JOIN ci_commits c ON c.id = b.ci_commit_id
      WHERE o.test_input_id = :id AND c.project_id = ANY(:projects)
    )
    SELECT * FROM (
      (SELECT NULL AS batch, NULL AS project, NULL::int AS runs, NULL::timestamp AS last_run_at, r.id AS run_id
       FROM r ORDER BY r.created_date DESC NULLS LAST, r.id DESC LIMIT :limit)
      UNION ALL
      (SELECT r.label, r.project_id, count(*)::int, max(r.created_date),
              (max(ARRAY[coalesce(extract(epoch FROM r.created_date) * 1000000, -1)::bigint, r.id]))[2]
       FROM r GROUP BY r.label, r.project_id ORDER BY max(r.created_date) DESC NULLS LAST, r.label LIMIT :batches_limit)
    ) found ORDER BY last_run_at DESC NULLS LAST, batch
  """, {"id": input_id, "projects": list(projects), "limit": limit, "batches_limit": batches_limit})
  # the runs' data is json: each value read from it parses it, so only for the runs we keep
  runs = {row['id']: row for row in rows_of("""
    SELECT o.id, o.public_id, b.label AS batch, c.hexsha AS commit, c.branch, c.project_id AS project,
           o.data->>'user' AS "user", coalesce(o.data->>'origin', b.origin) AS origin, o.created_date,
           coalesce(o.deleted, false) AS deleted, coalesce(o.is_failed, false) AS is_failed, coalesce(o.is_pending, false) AS is_pending,
           coalesce(o.is_running, false) AS is_running, o.missed, o.platform, o.configurations, o.output_dir_override,
           o.data->>'input_git' AS input_git
    FROM outputs o JOIN batches b ON b.id = o.batch_id JOIN ci_commits c ON c.id = b.ci_commit_id
    WHERE o.id = ANY(:ids) ORDER BY o.created_date DESC NULLS LAST, o.id DESC
  """, {"ids": list({row['run_id'] for row in found})})}
  latest = {row['run_id'] for row in found if row['project'] is None}
  # `in runs`: not deleted for good meanwhile
  batches = [{**{key: row[key] for key in ('batch', 'project', 'runs', 'last_run_at')}, "commit": runs[row['run_id']]['commit'], "branch": runs[row['run_id']]['branch']}
             for row in found if row['project'] is not None and row['run_id'] in runs]
  return [run for run_id, run in runs.items() if run_id in latest], batches


def input_collections(input_id: int, collection_projects: Sequence[str], user_id: Optional[int] = None) -> List[dict]:
  """
  The collections of the projects that the user sees and that have the input, [{id, name, project, latest_version,
  versions: how many have it, in_latest}]: those whose latest version has it first. Not the archived ones.
  """
  return rows_of(f"""
    SELECT c.id, c.public_id, c.name, c.project_id AS project, c.latest_version, count(*)::int AS versions,
           bool_or(v.version = c.latest_version) AS in_latest
    FROM collection_members m
    JOIN collection_versions v ON v.id = m.version_id JOIN collections c ON c.id = v.collection_id
    WHERE m.test_input_id = :id AND c.project_id = ANY(:projects) AND c.archived_at IS NULL AND {VISIBLE}
    GROUP BY c.id
    ORDER BY bool_or(v.version = c.latest_version) DESC, c.name
    LIMIT 100
  """, {"id": input_id, "projects": list(collection_projects), "user_id": user_id})


def inputs_outside(input_ids: Sequence[int], projects: Sequence[str]) -> List[int]:
  """The inputs that no run of the projects used (or that don't exist), in their order"""
  if not input_ids:
    return []
  rows = rows_of("""
    SELECT DISTINCT test_input_id FROM input_projects
    WHERE test_input_id = ANY(:ids) AND project_id = ANY(:projects)
  """, {"ids": list(input_ids), "projects": list(projects)})
  found = {row['test_input_id'] for row in rows}
  return [i for i in input_ids if i not in found]


# Collections

# Personal collections (shared false) are seen by their owner only: who created them. Shared ones by the project.
VISIBLE = "(c.shared OR c.created_by = :user_id)"

COLLECTION_COLUMNS = """
  c.id, c.public_id, c.project_id, c.name, c.description, c.created_at, c.updated_at, c.archived_at, c.latest_version, c.shared,
  v.size, u.id AS created_by_id, u.public_id AS created_by_public_id, u.user_name AS created_by_user_name, u.full_name AS created_by_full_name,
  uv.id AS updated_by_id, uv.public_id AS updated_by_public_id, uv.user_name AS updated_by_user_name, uv.full_name AS updated_by_full_name
"""
COLLECTION_FROM = """
  FROM collections c
  LEFT JOIN collection_versions v ON v.collection_id = c.id AND v.version = c.latest_version
  LEFT JOIN users u ON u.id = c.created_by
  LEFT JOIN users uv ON uv.id = v.created_by
"""


def collections_of(projects: Sequence[str], archived: bool = False, user_id: Optional[int] = None) -> List[dict]:
  """The collections of the projects (a project and its ancestors) the user sees, by name"""
  return rows_of(f"""
    SELECT {COLLECTION_COLUMNS} {COLLECTION_FROM}
    WHERE c.project_id = ANY(:projects) AND {VISIBLE} {'' if archived else 'AND c.archived_at IS NULL'}
    ORDER BY c.name, c.project_id
  """, {"projects": list(projects), "user_id": user_id})


def region_counts(collection_ids: Sequence[int]) -> Dict[int, dict]:
  """
  {collection: {regions, region_inputs}}: how many members of its latest version are regions, of how many inputs. From the smallest
  collections, as long as it's quick (MAX_COMPARED_MEMBERS): the others aren't in the answer
  """
  return {row['id']: {"regions": int(row['regions']), "region_inputs": int(row['region_inputs'])} for row in rows_of("""
    WITH latest AS (
      SELECT c.id, v.id AS version_id, sum(v.size) OVER (ORDER BY v.size, c.id) AS members
      FROM collections c JOIN collection_versions v ON v.collection_id = c.id AND v.version = c.latest_version
      WHERE c.id = ANY(:ids)
    )
    SELECT latest.id, count(m.region) AS regions, count(DISTINCT m.test_input_id) FILTER (WHERE m.region IS NOT NULL) AS region_inputs
    FROM latest LEFT JOIN collection_members m ON m.version_id = latest.version_id AND m.region IS NOT NULL
    WHERE latest.members <= :max GROUP BY latest.id
  """, {"ids": list(collection_ids), "max": MAX_COMPARED_MEMBERS})}


def archived_count(projects: Sequence[str], user_id: Optional[int] = None) -> int:
  """How many archived collections of the projects the user sees: the web app offers to show them when there are some"""
  row = one_of(f"SELECT count(*) AS n FROM collections c WHERE c.project_id = ANY(:projects) AND {VISIBLE} AND c.archived_at IS NOT NULL",
               {"projects": list(projects), "user_id": user_id})
  return int((row or {}).get('n') or 0)


def collection_by_id(collection_id: int, for_update: bool = False) -> Optional[dict]:
  if for_update:
    # locks the collection: one new version at a time
    execute("SELECT id FROM collections WHERE id = :id FOR UPDATE", {"id": collection_id})
  return one_of(f"SELECT {COLLECTION_COLUMNS} {COLLECTION_FROM} WHERE c.id = :id", {"id": collection_id})


def find_collection(projects: Sequence[str], name: str, user_id: Optional[int] = None) -> Optional[dict]:
  """
  The collection named so in the first of the projects that has one the user sees (a project, then its ancestors),
  archived or not
  """
  rows = rows_of(f"SELECT {COLLECTION_COLUMNS} {COLLECTION_FROM} WHERE c.project_id = ANY(:projects) AND c.name = :name AND {VISIBLE}",
                 {"projects": list(projects), "name": name, "user_id": user_id})
  by_project = {row['project_id']: row for row in rows}
  return next((by_project[p] for p in projects if p in by_project), None)


def name_taken(project_id: str, name: str, except_id: Optional[int] = None) -> Optional[int]:
  row = one_of("SELECT id FROM collections WHERE project_id = :project AND name = :name AND id IS DISTINCT FROM :except_id",
               {"project": project_id, "name": name, "except_id": except_id})
  return row['id'] if row else None


INSERT_MEMBERS = """
  INSERT INTO collection_members (version_id, position, test_input_id, region)
  SELECT :version_id, t.position - 1, t.id, CAST(t.region AS jsonb)
  FROM unnest(CAST(:ids AS integer[]), CAST(:regions AS text[])) WITH ORDINALITY AS t(id, region, position)
"""


def as_members(members) -> List[tuple]:
  """[(input id, region or None)] from input ids, or (id, region) pairs (input_collections.clean_members)"""
  return [m if isinstance(m, tuple) else (m, None) for m in members]


def insert_version(collection_id: int, version: int, members: Sequence, notes: str, user_id: Optional[int], now: datetime.datetime) -> int:
  """`members`: input ids, or (input id, region or None) for members about a region of their input (a crop)"""
  import json
  members = as_members(members)
  row = inserted("""
    INSERT INTO collection_versions (collection_id, version, created_by, created_at, notes, size)
    VALUES (:collection_id, :version, :user_id, :now, :notes, :size) RETURNING id
  """, {"collection_id": collection_id, "version": version, "user_id": user_id, "now": now, "notes": notes, "size": len(members)})
  if members:
    execute(INSERT_MEMBERS, {"version_id": row['id'], "ids": [m[0] for m in members],
                             "regions": [json.dumps(m[1], sort_keys=True) if m[1] is not None else None for m in members]})
  return row['id']


def create_collection(project_id: str, name: str, description: str, input_ids: Sequence, notes: str,
                      user_id: Optional[int], now: Optional[datetime.datetime] = None, shared: bool = True) -> int:
  """A new collection, with its version 1, shared with the project or personal (its creator's). Its id."""
  now = now or utcnow()
  row = inserted("""
    INSERT INTO collections (project_id, name, description, created_by, created_at, updated_at, latest_version, shared, public_id)
    VALUES (:project, :name, :description, :user_id, :now, :now, 1, :shared, :public_id) RETURNING id
  """, {"public_id": new_public_id(), "project": project_id, "name": name, "description": description, "user_id": user_id, "now": now, "shared": bool(shared)})
  insert_version(row['id'], 1, input_ids, notes, user_id, now)
  return row['id']


class StaleVersion(Exception):
  def __init__(self, latest_version: int):
    super().__init__(f"The latest version is {latest_version}")
    self.latest_version = latest_version


def add_version(collection_id: int, base_version: int, input_ids: Sequence, notes: str, user_id: Optional[int],
                now: Optional[datetime.datetime] = None) -> int:
  """Saves version N+1 if `base_version` is still the latest (N), else raises StaleVersion. The new version's number."""
  now = now or utcnow()
  row = one_of("SELECT latest_version FROM collections WHERE id = :id FOR UPDATE", {"id": collection_id})
  if row is None:
    raise LookupError(collection_id)
  if row['latest_version'] != base_version:
    raise StaleVersion(row['latest_version'])
  version = row['latest_version'] + 1
  insert_version(collection_id, version, input_ids, notes, user_id, now)
  execute("UPDATE collections SET latest_version = :version, updated_at = :now WHERE id = :id", {"id": collection_id, "version": version, "now": now})
  return version


def update_collection(collection_id: int, fields: dict, now: Optional[datetime.datetime] = None):
  """`fields`: name, description, shared, archived (True/False)"""
  sets, params = [], {"id": collection_id, "now": now or utcnow()}
  for column in ('name', 'description', 'shared'):
    if column in fields:
      sets.append(f"{column} = :{column}")
      params[column] = fields[column]
  if 'archived' in fields:
    sets.append("archived_at = CASE WHEN :archived THEN coalesce(archived_at, :now) ELSE NULL END")
    params['archived'] = bool(fields['archived'])
  if not sets:
    return
  execute(f"UPDATE collections SET {', '.join(sets)}, updated_at = :now WHERE id = :id", params)


VERSION_COLUMNS = """
  v.id, v.version, v.created_at, v.notes, v.size,
  u.id AS created_by_id, u.public_id AS created_by_public_id, u.user_name AS created_by_user_name, u.full_name AS created_by_full_name
"""


def versions_of(collection_id: int) -> List[dict]:
  return rows_of(f"""
    SELECT {VERSION_COLUMNS} FROM collection_versions v LEFT JOIN users u ON u.id = v.created_by
    WHERE v.collection_id = :id ORDER BY v.version DESC
  """, {"id": collection_id})


# what versions changed is counted from the latest one, until this many members were read: ~0.2 s (0.5 s for the two latest
# versions of the largest collections)
MAX_COMPARED_MEMBERS = 40_000


def version_changes(collection_id: int) -> Dict[int, dict]:
  """
  {version: {regions, region_inputs, added, removed, changed}}: how many of its members are regions, of how many inputs, and
  what it changed of the version before: `changed` are the same regions with other labels or another description, a moved region is
  one removed and one added. The latest versions only when a collection is big (MAX_COMPARED_MEMBERS); `added`... are None for the oldest counted.
  """
  versions = versions_of(collection_id)
  counted: List[dict] = []
  members = 0
  for row in versions:
    members += int(row['size'] or 0)
    if len(counted) >= 2 and members > MAX_COMPARED_MEMBERS:
      break
    counted.append(row)
  if not counted:
    return {}
  # its inputs as arrays: compared as sets here, much faster than PostgreSQL sorts them by input to compare them
  params = {"id": collection_id, "oldest": counted[-1]['version']}
  of_versions = "FROM collection_versions v JOIN collection_members m ON m.version_id = v.id WHERE v.collection_id = :id AND v.version >= :oldest"
  whole = {row['version']: row['inputs'] for row in rows_of(f"""
    SELECT v.version, array_agg(m.test_input_id) AS inputs {of_versions} AND m.region IS NULL GROUP BY v.version
  """, params)}
  # {version: {(input, box): what's said of the region}}, and how many there are
  regions: Dict[int, Dict[tuple, str]] = {}
  total: Dict[int, int] = {}
  for row in rows_of(f"""
    SELECT v.version, m.test_input_id,
           concat_ws(',', m.region ->> 'x', m.region ->> 'y', m.region ->> 'w', m.region ->> 'h', m.region ->> 'start', m.region ->> 'end') AS box,
           concat(m.region #>> '{{annotation,labels}}', '|', m.region #>> '{{annotation,description}}') AS said
    {of_versions} AND m.region IS NOT NULL
  """, params):
    regions.setdefault(row['version'], {})[(row['test_input_id'], row['box'])] = row['said']
    total[row['version']] = total.get(row['version'], 0) + 1
  answer: Dict[int, dict] = {}
  # from the oldest: each is compared with the one before
  before: Optional[tuple] = None
  for row in reversed(counted):
    inputs, boxes = set(whole.get(row['version'], [])), regions.get(row['version'], {})
    answer[row['version']] = {"regions": total.get(row['version'], 0), "region_inputs": len({input_id for input_id, _ in boxes}), "added": None, "changed": None, "removed": None}
    if before is not None:
      kept, same = len(inputs & before[0]), boxes.keys() & before[1].keys()
      answer[row['version']].update(added=len(inputs) + len(boxes) - kept - len(same), removed=len(before[0]) + len(before[1]) - kept - len(same),
                                    changed=sum(1 for box in same if boxes[box] != before[1][box]))
    before = (inputs, boxes)
  return answer


def version_of(collection_id: int, version: int) -> Optional[dict]:
  return one_of(f"""
    SELECT {VERSION_COLUMNS} FROM collection_versions v LEFT JOIN users u ON u.id = v.created_by
    WHERE v.collection_id = :id AND v.version = :version
  """, {"id": collection_id, "version": version})


def members(version_id: int, projects: Sequence[str], tokens: Iterable[str] = (), limit: int = 100, offset: int = 0) -> dict:
  """
  {inputs, total, missing}: the inputs of a version, in their order, with their runs in the projects. `missing`: how
  many of the version's inputs have a missing file (the first page only, else None)
  """
  tokens = list(tokens)
  params = {"version_id": version_id, "projects": list(projects), "limit": limit, "offset": offset,
            **{f"token_{i}": f"%{escape_like(token)}%" for i, token in enumerate(tokens)}}
  search = "".join(f" AND {full_path_sql()} ILIKE :token_{i} ESCAPE '\\'" for i in range(len(tokens)))
  of_version = f"FROM collection_members m JOIN test_inputs ti ON ti.id = m.test_input_id WHERE m.version_id = :version_id{search}"
  if not tokens:
    # the members themselves: they all have an input (the foreign key), and there are up to MAX_MEMBERS to look up
    of_version = "FROM collection_members m WHERE m.version_id = :version_id"
    page = f"(SELECT m.* {of_version} ORDER BY m.position LIMIT :limit OFFSET :offset) m JOIN test_inputs ti ON ti.id = m.test_input_id"
  else:
    page = f"(SELECT m.*, count(*) OVER () AS total {of_version} ORDER BY m.position LIMIT :limit OFFSET :offset) m JOIN test_inputs ti ON ti.id = m.test_input_id"
  # the page first, then its runs: the total counts members, not their runs
  rows = rows_of(f"""
    SELECT m.position, m.region, ti.id, ti.public_id, ti.database, ti.path, ti.data, ti.file_missing_since, ti.image_width, ti.image_height, ti.recorded_at, ti.file_created_at, ti.file_modified_at, ti.file_owner, s.first_run_at, s.last_run_at, coalesce(s.runs, 0) AS runs{', m.total' if tokens else ''}
    FROM {page}
    LEFT JOIN LATERAL (
      SELECT min(ip.first_run_at) AS first_run_at, max(ip.last_run_at) AS last_run_at, sum(ip.runs)::int AS runs
      FROM input_projects ip WHERE ip.test_input_id = ti.id AND ip.project_id = ANY(:projects)
    ) s ON true
    ORDER BY m.position
  """, params)
  if rows and tokens:
    total = int(rows[0]['total'])
  elif tokens and offset == 0:
    total = 0
  else:
    total = int((one_of(f"SELECT count(*) AS total {of_version}", params) or {}).get('total') or 0)
  for row in rows:
    row.pop('total', None)
  return {"inputs": rows, "total": total, "missing": missing_members(version_id) if offset == 0 else None}


def missing_members(version_id: int) -> int:
  """How many inputs of a version the server found missing (backend/inputs/files.py): batches on it would fail on them"""
  return int((one_of("""
    SELECT count(*) AS n FROM collection_members m JOIN test_inputs ti ON ti.id = m.test_input_id
    WHERE m.version_id = :version_id AND ti.file_missing_since IS NOT NULL
  """, {"version_id": version_id}) or {}).get('n') or 0)


def member_regions(version_id: int) -> List[dict]:
  """[{test_input_id, region}] of a version's members about a region of their input (crops)"""
  return rows_of("SELECT test_input_id, region FROM collection_members WHERE version_id = :version_id AND region IS NOT NULL",
                 {"version_id": version_id})


def member_ids(version_id: int) -> set:
  return {row['test_input_id'] for row in rows_of("SELECT test_input_id FROM collection_members WHERE version_id = :version_id", {"version_id": version_id})}


def member_refs(version_id: int, with_metadata: bool = False, regions: bool = False) -> List[dict]:
  """
  [{id, database, path, region}] of a version, in their order: what the CLI runs (`region`: the member is about a region
  of the input, else None). `with_metadata`: and their `metadata`. `regions`: only those about a region
  """
  rows = rows_of(f"""
    SELECT ti.id, ti.public_id, ti.database, ti.path, m.region{', ti.data' if with_metadata else ''} FROM collection_members m JOIN test_inputs ti ON ti.id = m.test_input_id
    WHERE m.version_id = :version_id {'AND m.region IS NOT NULL' if regions else ''} ORDER BY m.position
  """, {"version_id": version_id})
  if not with_metadata:
    return rows
  return [{"id": r['id'], "public_id": r['public_id'], "database": r['database'], "path": r['path'], "region": r.get('region'),
           "metadata": (r.get('data') or {}).get('metadata') or {} if isinstance(r.get('data'), dict) else {}} for r in rows]


# Favorites and pins

def favorite_ids(user_id: Optional[int], collection_ids: Sequence[int]) -> set:
  if not user_id or not collection_ids:
    return set()
  rows = rows_of("SELECT collection_id FROM collection_favorites WHERE user_id = :user_id AND collection_id = ANY(:ids)",
                 {"user_id": user_id, "ids": list(collection_ids)})
  return {row['collection_id'] for row in rows}


def set_favorite(user_id: int, collection_id: int, favorite: bool, now: Optional[datetime.datetime] = None):
  if favorite:
    execute("""
      INSERT INTO collection_favorites (user_id, collection_id, created_at) VALUES (:user_id, :collection_id, :now)
      ON CONFLICT DO NOTHING
    """, {"user_id": user_id, "collection_id": collection_id, "now": now or utcnow()})
  else:
    execute("DELETE FROM collection_favorites WHERE user_id = :user_id AND collection_id = :collection_id",
            {"user_id": user_id, "collection_id": collection_id})


def pins_of(collection_ids: Sequence[int]) -> Dict[int, List[dict]]:
  """{collection id: [{id, name}]}: the groups it's pinned for, id None for everyone (first)"""
  if not collection_ids:
    return {}
  rows = rows_of("""
    SELECT p.collection_id, p.group_id, g.public_id, g.name FROM collection_pins p LEFT JOIN groups g ON g.id = p.group_id
    WHERE p.collection_id = ANY(:ids) ORDER BY p.collection_id, p.group_id NULLS FIRST
  """, {"ids": list(collection_ids)})
  pins: Dict[int, List[dict]] = {}
  for row in rows:
    pins.setdefault(row['collection_id'], []).append({"id": row['group_id'], "public_id": row['public_id'], "name": row['name']})
  return pins


def set_pin(collection_id: int, group_id: Optional[int], pinned: bool, user_id: Optional[int], now: Optional[datetime.datetime] = None) -> bool:
  """Pins or unpins it: whether it changed anything"""
  if pinned:
    # the unique index for everyone's pins is partial (group_id IS NULL): no ON CONFLICT target covers both
    result = execute("""
      INSERT INTO collection_pins (collection_id, group_id, pinned_by, created_at)
      SELECT :collection_id, CAST(:group_id AS integer), CAST(:user_id AS integer), :now
      WHERE NOT EXISTS (
        SELECT 1 FROM collection_pins WHERE collection_id = :collection_id AND group_id IS NOT DISTINCT FROM CAST(:group_id AS integer)
      )
      ON CONFLICT DO NOTHING
    """, {"collection_id": collection_id, "group_id": group_id, "user_id": user_id, "now": now or utcnow()})
  else:
    result = execute("DELETE FROM collection_pins WHERE collection_id = :collection_id AND group_id IS NOT DISTINCT FROM CAST(:group_id AS integer)",
                     {"collection_id": collection_id, "group_id": group_id})
  return result.rowcount > 0


def clear_pins(collection_id: int) -> int:
  """Removes its pins, e.g. when it becomes personal: how many"""
  return execute("DELETE FROM collection_pins WHERE collection_id = :collection_id", {"collection_id": collection_id}).rowcount


def group_ids_of(user_id: Optional[int]) -> List[int]:
  if not user_id:
    return []
  return [row['group_id'] for row in rows_of("SELECT group_id FROM group_members WHERE user_id = :user_id", {"user_id": user_id})]


def groups_of(user_id: Optional[int]) -> List[dict]:
  """[{id, public_id, name}] of the user's groups, by name"""
  if not user_id:
    return []
  return rows_of("""
    SELECT g.id, g.public_id, g.name FROM group_members m JOIN groups g ON g.id = m.group_id
    WHERE m.user_id = :user_id ORDER BY g.name, g.id
  """, {"user_id": user_id})


def group_exists(group_id: int) -> bool:
  return one_of("SELECT id FROM groups WHERE id = :id", {"id": group_id}) is not None
