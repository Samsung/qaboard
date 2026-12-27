"""
The Runs page (docs/rfcs/python-sdk-runs-follow-ups.md, part A): a project's runs across commits, by experiment.

An experiment is a batch's label without the `@user| ` prefix of the batches people run outside the CI: `qa --share`
and `qaboard.start_run()` put Alice's runs of "backbone/lr-sweep" in "@alice| backbone/lr-sweep". Experiments are a
hierarchy by the slashes of their names: "backbone" is everything under "backbone/".

The queries never read the runs of a project's whole history: they start from the project's batches that got runs in a
time window (batches.latest_output_datetime), or have a run that runs now, whenever it started: a training of six weeks
doesn't leave the page of the last month. Then they read those batches' runs (outputs.batch_id, indexed).
They are plain SQL, so that tests run them on a real PostgreSQL (tests/test_runs_list.py).

- experiments(): the tree, one row per experiment with its counts of runs.
- run_ids(): a page of runs, the running first, then the latest (when they started, were queued, or were created), or
  sorted (`parse_sort`): by a metric, the best of all the runs is on the first page, not only among those loaded.
- count_older(): how many runs the time window leaves out, for the page to say so.
"""
import re
import datetime
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .mine import Identity


# Batches people run outside the CI: "@alice| name" (see qaboard/active_run.py, `qa --share`)
USER_PREFIX = r'^@[^|]+\| '
# "a//b" and "/a/b/" are the experiment "a/b": the tree has no level without a name
EXPERIMENT_SQL = f"btrim(regexp_replace(regexp_replace(b.label, '{USER_PREFIX}', ''), '/+', '/', 'g'), '/')"
# qa optimize's iterations: the web app doesn't list them with the batch's runs
HIDDEN_TYPES = ('optim_iteration',)
# finished: without failing. missed: among them, those that miss their targets (backend/missed.py)
STATUSES = ('running', 'pending', 'failed', 'finished', 'missed')
MISSED = "o.is_pending IS NOT TRUE AND o.is_failed IS NOT TRUE AND o.missed IS NOT NULL"
# A page of the tree. Projects with more experiments in the window see the most recent.
MAX_EXPERIMENTS = 2000


RUNNING = "(o.is_pending AND o.is_running) IS TRUE"
STARTED = "coalesce(o.started_at, o.queued_at, o.created_date)"


def normalized(experiment: Optional[str]) -> str:
  """ "a//b/" is "a/b", like EXPERIMENT_SQL and `qaboard.start_run()` say"""
  return re.sub('/+', '/', experiment or '').strip('/')


def experiment_of(label: Optional[str]) -> str:
  return normalized(re.sub(USER_PREFIX, '', label or 'default'))


def escape_like(text: str) -> str:
  return text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


@dataclass
class RunsFilter:
  """What the Runs page selects. `since`: naive UTC, like the database's dates."""
  project: str
  since: datetime.datetime
  experiment: Optional[str] = None       # a node of the tree: itself and what is under it
  identity: Optional[Identity] = None    # with scope: whose
  scope: str = 'all'                     # all, mine, others
  user: Optional[str] = None             # who ran them, by their user name
  origins: Optional[Sequence[str]] = None
  statuses: Sequence[str] = field(default_factory=tuple)
  # only the batches of runs started from code (qaboard.start_run()), see Batch.data['sdk']
  from_code: bool = False
  # only runs that started before, naive UTC
  until: Optional[datetime.datetime] = None
  # with exact dates, a run that runs now but started before them is left out. "The last 30 days" has it.
  exact: bool = False

  def in_window(self) -> str:
    """When the runs (o) started. A batch with a recent run can have old runs: we keep the window"""
    since = f"{STARTED} >= :since" if self.exact else f"({STARTED} >= :since OR {RUNNING})"
    return f"{since} AND {STARTED} < :until" if self.until else since

  def batches_where(self) -> Tuple[List[str], Dict[str, Any]]:
    """The conditions on the batches (b) and their commits (c), with their parameters"""
    # the index ix_outputs_active has the runs that didn't end
    where = ["c.project_id = :project", """(b.latest_output_datetime >= :since OR EXISTS (
      SELECT 1 FROM outputs active WHERE active.batch_id = b.id AND active.is_pending AND active.is_running))"""]
    params: Dict[str, Any] = {'project': self.project, 'since': self.since}
    if self.until:
      # not on the batches: runs logged offline started before theirs exists here (`qa sync`)
      params['until'] = self.until
    if self.experiment:
      experiment = normalized(self.experiment)
      where.append(f"({EXPERIMENT_SQL} = :experiment OR {EXPERIMENT_SQL} LIKE :experiment_prefix ESCAPE '\\')")
      params['experiment'] = experiment
      params['experiment_prefix'] = f"{escape_like(experiment)}/%"
    if self.scope in ('mine', 'others') and self.identity is not None:
      mine = []
      if self.identity.user_id is not None:
        mine.append("b.user_id = :user_id")
        params['user_id'] = self.identity.user_id
      if self.identity.user_name:
        mine.append("(b.user_id IS NULL AND b.user_name = :user_name)")
        params['user_name'] = self.identity.user_name
      condition = f"({' OR '.join(mine)})" if mine else "false"
      where.append(condition if self.scope == 'mine' else f"NOT coalesce({condition}, false)")
    if self.user:
      where.append("b.user_name = :run_user")
      params['run_user'] = self.user
    if self.origins:
      where.append("coalesce(b.origin, 'ci') IN :origins")
      params['origins'] = tuple(self.origins)
    if self.from_code:
      where.append("b.data ? 'sdk'")
    return where, params

  def runs_where(self) -> Tuple[List[str], Dict[str, Any]]:
    """...and on their runs (o)"""
    where, params = self.batches_where()
    where.append("o.output_type IS DISTINCT FROM 'optim_iteration'")
    where.append(self.in_window())
    where.extend(self.statuses_where())
    return where, params

  def statuses_where(self) -> List[str]:
    statuses = []
    for status in self.statuses:
      if status == 'running':
        statuses.append("(o.is_pending AND o.is_running)")
      elif status == 'pending':
        statuses.append("(o.is_pending AND o.is_running IS NOT TRUE)")
      elif status == 'failed':
        statuses.append("(o.is_failed AND o.is_pending IS NOT TRUE)")
      elif status == 'finished':
        statuses.append("(o.is_pending IS NOT TRUE AND o.is_failed IS NOT TRUE)")
      elif status == 'missed':
        statuses.append(f"({MISSED})")
    return [f"({' OR '.join(statuses)})"] if statuses else []


def _execute(session, sql: str, params: Dict[str, Any]):
  from sqlalchemy import text, bindparam
  statement = text(sql)
  if 'origins' in params:
    statement = statement.bindparams(bindparam('origins', expanding=True))
    params = {**params, 'origins': list(params['origins'])}
  return session.execute(statement, params)


def experiments_sql(selection: RunsFilter) -> Tuple[str, Dict[str, Any]]:
  where, params = selection.batches_where()
  sql = f"""
    WITH recent AS (
      SELECT b.id, {EXPERIMENT_SQL} AS experiment, b.latest_output_datetime, b.user_name, (b.data ? 'sdk') AS from_code
      FROM batches b JOIN ci_commits c ON c.id = b.ci_commit_id
      WHERE {' AND '.join(where)}
    )
    SELECT
      r.experiment,
      count(DISTINCT r.id) AS batches,
      max(r.latest_output_datetime) AS latest,
      count(o.id) AS runs,
      count(o.id) FILTER (WHERE o.is_pending AND o.is_running) AS running,
      count(o.id) FILTER (WHERE o.is_pending AND o.is_running IS NOT TRUE) AS pending,
      count(o.id) FILTER (WHERE o.is_failed AND o.is_pending IS NOT TRUE) AS failed,
      count(o.id) FILTER (WHERE {MISSED}) AS missed,
      bool_or(r.from_code) AS from_code,
      array_agg(DISTINCT r.user_name) FILTER (WHERE r.user_name IS NOT NULL) AS users
    FROM recent r
    -- not a LEFT JOIN: an experiment whose runs were all deleted isn't one anymore
    JOIN outputs o ON o.batch_id = r.id
      AND o.output_type IS DISTINCT FROM 'optim_iteration'
      AND {' AND '.join([selection.in_window(), *selection.statuses_where()])}
    GROUP BY r.experiment
    ORDER BY latest DESC NULLS LAST, r.experiment
    LIMIT {MAX_EXPERIMENTS + 1}
  """
  return sql, params


def experiments(session, selection: RunsFilter) -> Tuple[List[Dict[str, Any]], bool]:
  """[{experiment, batches, runs, running, pending, failed, missed, latest, from_code, users}], and if there were more"""
  sql, params = experiments_sql(selection)
  return experiment_rows(_execute(session, sql, params))


def experiment_rows(result) -> Tuple[List[Dict[str, Any]], bool]:
  rows = [
    {
      'experiment': row[0],
      'batches': row[1],
      'latest': f"{row[2].isoformat()}Z" if row[2] else None,
      'runs': row[3],
      'running': row[4],
      'pending': row[5],
      'failed': row[6],
      'missed': row[7],
      'from_code': bool(row[8]),
      'users': sorted(row[9] or []),
    }
    for row in result
  ]
  return rows[:MAX_EXPERIMENTS], len(rows) > MAX_EXPERIMENTS


# What `?sort=` can be, besides metrics.<name>
SORTS = {
  'started': STARTED,
  'duration': "coalesce(o.finished_at, CASE WHEN o.is_running THEN now() AT TIME ZONE 'utc' END) - o.started_at",
}
# A metric as a number, null for the runs that don't have it. Not for those whose last value was NaN or infinite
# (data.not_finite, sent by the SDK): the last finite value of a training that diverged isn't its result.
METRIC_SQL = """CASE WHEN jsonb_typeof(o.metrics -> CAST(:sort_metric AS text)) = 'number'
        AND (o.data -> 'not_finite' ->> CAST(:sort_metric AS text)) IS NULL
      THEN (o.metrics ->> CAST(:sort_metric AS text))::numeric END"""


def parse_sort(sort: Optional[str]) -> Optional[Tuple[str, bool]]:
  """("metrics.val/loss", True) for "-metrics.val/loss": the minus for the largest first. Raises ValueError"""
  if not sort:
    return None
  key = sort[1:] if sort.startswith('-') else sort
  if key not in SORTS and not (key.startswith('metrics.') and len(key) > len('metrics.')):
    raise ValueError(f"Can't sort by {key!r}: use metrics.<name>, {', '.join(SORTS)}, with a - before for the largest first")
  return key, sort.startswith('-')


def order_sql(sort: Optional[Tuple[str, bool]]) -> Tuple[str, Dict[str, Any]]:
  latest = f"{STARTED} DESC, o.id DESC"
  if sort is None:
    return f"{RUNNING} DESC, {latest}", {}
  key, largest_first = sort
  params = {}
  expression = SORTS.get(key)
  if expression is None:
    # the name is a parameter: people name their metrics
    expression = METRIC_SQL
    params['sort_metric'] = key[len('metrics.'):]
  return f"{expression} {'DESC' if largest_first else 'ASC'} NULLS LAST, {latest}", params


def run_ids_sql(selection: RunsFilter, limit: int, offset: int, sort: Optional[Tuple[str, bool]] = None) -> Tuple[str, Dict[str, Any]]:
  where, params = selection.runs_where()
  order, order_params = order_sql(sort)
  sql = f"""
    SELECT o.id
    FROM outputs o
    JOIN batches b ON b.id = o.batch_id
    JOIN ci_commits c ON c.id = b.ci_commit_id
    WHERE {' AND '.join(where)}
    ORDER BY {order}
    LIMIT :limit OFFSET :offset
  """
  return sql, {**params, **order_params, 'limit': limit, 'offset': offset}


def run_ids(session, selection: RunsFilter, limit: int, offset: int, sort: Optional[Tuple[str, bool]] = None) -> List[int]:
  """The ids of a page of runs, running first, then the latest, or sorted"""
  sql, params = run_ids_sql(selection, limit, offset, sort)
  return [row[0] for row in _execute(session, sql, params)]


# We say "1000+" after that
MAX_OLDER = 1000


def count_older_sql(selection: RunsFilter) -> Tuple[str, Dict[str, Any]]:
  # the same selection, whenever the runs started
  where, params = replace(selection, since=datetime.datetime(1970, 1, 1), until=None).batches_where()
  sql = f"""
    SELECT count(*) FROM (
      SELECT 1
      FROM ci_commits c
      JOIN batches b ON b.ci_commit_id = c.id
      JOIN outputs o ON o.batch_id = b.id
      WHERE {' AND '.join([*where, *selection.statuses_where()])}
        AND o.output_type IS DISTINCT FROM 'optim_iteration'
        AND {STARTED} < :older_than{'' if selection.exact else f' AND NOT {RUNNING}'}
      LIMIT {MAX_OLDER + 1}
    ) older
  """
  return sql, {**params, 'older_than': selection.since}


def count_older(session, selection: RunsFilter) -> int:
  """How many runs of the selection the time window leaves out: at most MAX_OLDER + 1"""
  sql, params = count_older_sql(selection)
  return _execute(session, sql, params).scalar() or 0


def mark_runs_from_code(session, batch_id: int, project: str) -> None:
  """
  A batch got a run started from code: it says so (Batch.data['sdk'], ?from_code=1), and its project gets the Runs page
  (Project.data['has_runs_from_code']). In SQL, without rewriting the rows' data: other requests change them too, and
  once marked, nothing is written again.
  """
  from sqlalchemy import text
  from .database import end_transaction
  marked_batch = session.execute(text("""
    UPDATE batches SET data = coalesce(data, '{}'::jsonb) || '{"sdk": true}'::jsonb
    WHERE id = :batch AND NOT (coalesce(data, '{}'::jsonb) ? 'sdk')
  """), {'batch': batch_id})
  marked_project = session.execute(text("""
    UPDATE projects SET data = coalesce(data, '{}'::jsonb) || '{"has_runs_from_code": true}'::jsonb
    WHERE id = :project AND NOT (coalesce(data, '{}'::jsonb) ? 'has_runs_from_code')
  """), {'project': project})
  if marked_batch.rowcount or marked_project.rowcount:
    session.commit()
  else:
    # nearly always: what the session loaded is still right, no need to read it again
    end_transaction(session)
