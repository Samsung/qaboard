"""
The Runs page (docs/rfcs/python-sdk-runs-follow-ups.md, part A): a project's runs across commits, by experiment.

An experiment is a batch's label without the `@user| ` prefix of the batches people run outside the CI: `qa --share`
and `qaboard.start_run()` put Alice's runs of "backbone/lr-sweep" in "@alice| backbone/lr-sweep". Experiments are a
hierarchy by the slashes of their names: "backbone" is everything under "backbone/".

The queries never read the runs of a project's whole history: they start from the project's batches that got runs in a
time window (batches.latest_output_datetime), or have a run that runs now, whenever it started: a training of six weeks
doesn't leave the page of the last month. Then they read those batches' runs (outputs.batch_id, indexed).
They are plain SQL, so that tests run them on a real PostgreSQL (tests/test_runs_list.py).

A big project has a million runs in the window. So the queries first read what batch_run_counts says of each batch
(backend/run_counts.py): how many runs have each status, and between which dates they started. Often it's enough, or it tells
which few batches to read. When it isn't (a batch with runs in the window and before it, iterations of `qa optimize`...), they
read the batch's runs (`COUNTED`, `RunsFilter.counted`). Only sorting by a metric or by duration reads every run of the selection.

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
from .search import escape_like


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


# What batch_run_counts says of a batch (b). `n.known`: it says everything of its runs, that all started between `first` and `last`
COUNTED = """CROSS JOIN LATERAL (
        SELECT sum(runs) AS runs, sum(pending) - sum(running) AS pending, sum(running) AS running, sum(failed) AS failed, sum(valid) AS finished,
          sum(missed) AS missed, sum(plain) = sum(runs) AND count(first_started) > 0 AS known, min(first_started) AS first, max(last_started) AS last
        FROM batch_run_counts WHERE batch_id = b.id
      ) n"""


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

  def window(self) -> Dict[str, Any]:
    """The parameters of in_window()"""
    return {'since': self.since, **({'until': self.until} if self.until else {})}

  def counted(self) -> Dict[str, str]:
    """
    On a batch and its counts (n, see COUNTED):
    - `runs`, `running`, `pending`, `failed`, `missed`: how many of its runs have the statuses we want, if it's `known` and `inside`
    - `inside`: all its runs are in the window
    - `skipped`: none is, or none has the statuses
    """
    wanted = set(self.statuses) or {'running', 'pending', 'failed', 'finished'}
    counts = {status: f"n.{status}" if status in wanted else "0" for status in ('running', 'pending', 'failed', 'finished')}
    missed = "n.missed" if wanted & {'finished', 'missed'} else "0"
    # those that finished have those that missed
    parts = [n for n in (*counts.values(), missed if 'finished' not in wanted else "0") if n != "0"]
    runs = ' + '.join(parts)
    inside, outside = ["n.first >= :since"], [f"n.last < :since{'' if self.exact else ' AND n.running = 0'}"]
    if self.until:
      inside.append("n.last < :until")
      outside.append("n.first >= :until")
    return {
      **counts, 'missed': missed, 'runs': runs,
      'inside': f"(n.known AND {' AND '.join(inside)})",
      'skipped': f"(n.known AND ({' OR '.join(f'({condition})' for condition in outside)} OR {runs} = 0))",
    }

  def batches_where(self) -> Tuple[List[str], Dict[str, Any]]:
    """The conditions on the batches (b) and their commits (c), with their parameters"""
    # the index ix_outputs_active has the runs that didn't end
    where = ["c.project_id = :project", """(b.latest_output_datetime >= :since OR EXISTS (
      SELECT 1 FROM outputs active WHERE active.batch_id = b.id AND active.is_pending AND active.is_running))"""]
    # `until` isn't on the batches: runs logged offline started before theirs exists here (`qa sync`)
    params: Dict[str, Any] = {'project': self.project, **self.window()}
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

  def runs_where(self) -> str:
    """...and on their runs (o). The parameters are those of window()"""
    return ' AND '.join(["o.output_type IS DISTINCT FROM 'optim_iteration'", self.in_window(), *self.statuses_where()])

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
  counted = selection.counted()
  statuses = ('running', 'pending', 'failed', 'missed')
  sql = f"""
    WITH recent AS MATERIALIZED (
      SELECT b.id, b.label, b.latest_output_datetime AS latest, b.user_name, (b.data ? 'sdk') AS from_code,
        {counted['inside']} AS inside, {counted['runs']} AS runs, {', '.join(f'{counted[status]} AS {status}' for status in statuses)}
      FROM batches b JOIN ci_commits c ON c.id = b.ci_commit_id
      {COUNTED}
      WHERE {' AND '.join(where)}
        AND n.runs > 0 AND NOT {counted['skipped']}
    ), counted AS (
      SELECT label, latest, user_name, from_code, runs, {', '.join(statuses)} FROM recent WHERE inside
      UNION ALL
      SELECT r.label, r.latest, r.user_name, r.from_code, o.*
      FROM recent r CROSS JOIN LATERAL (
        SELECT
          count(*) AS runs,
          count(*) FILTER (WHERE o.is_pending AND o.is_running) AS running,
          count(*) FILTER (WHERE o.is_pending AND o.is_running IS NOT TRUE) AS pending,
          count(*) FILTER (WHERE o.is_failed AND o.is_pending IS NOT TRUE) AS failed,
          count(*) FILTER (WHERE {MISSED}) AS missed
        FROM outputs o
        WHERE o.batch_id = r.id AND {selection.runs_where()}
      ) o
      WHERE r.inside IS NOT TRUE
    ), labels AS (
      -- most batches share a few labels: the experiment of each is read once
      SELECT b.label, {EXPERIMENT_SQL} AS experiment FROM (SELECT DISTINCT label FROM counted) b
    )
    SELECT
      l.experiment,
      count(*) AS batches,
      max(b.latest) AS latest,
      {', '.join(f'sum(b.{name})::bigint AS {name}' for name in ('runs', *statuses))},
      bool_or(b.from_code) AS from_code,
      array_agg(DISTINCT b.user_name) FILTER (WHERE b.user_name IS NOT NULL) AS users
    FROM counted b LEFT JOIN labels l ON l.label = b.label
    -- an experiment whose runs were all deleted isn't one anymore
    WHERE b.runs > 0
    GROUP BY l.experiment
    ORDER BY latest DESC NULLS LAST, l.experiment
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
# A metric as a number, null for the runs that don't have it
METRIC_SQL = """CASE WHEN jsonb_typeof(o.metrics -> CAST(:sort_metric AS text)) = 'number' THEN (o.metrics ->> CAST(:sort_metric AS text))::numeric END"""
# Runs whose last value was NaN or infinite (data.not_finite, sent by the SDK) count as without the metric: the last finite value
# of a training that diverged isn't its result
DIVERGED_SQL = "(o.data -> 'not_finite' ->> CAST(:sort_metric AS text)) IS NOT NULL"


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
    expression = f"CASE WHEN NOT ({DIVERGED_SQL}) THEN {METRIC_SQL} END"
    params['sort_metric'] = metric_of(sort)
  return f"{expression} {'DESC' if largest_first else 'ASC'} NULLS LAST, {latest}", params


def metric_of(sort: Optional[Tuple[str, bool]]) -> Optional[str]:
  """The metric we sort by, None for other sorts"""
  return sort[0][len('metrics.'):] if sort and sort[0] not in SORTS else None


def _selected_sql(selection: RunsFilter) -> Tuple[str, Dict[str, Any]]:
  """The batches that may have runs of the selection, with their counts"""
  where, params = selection.batches_where()
  counted = selection.counted()
  return f"""
      SELECT b.id, n.known, n.first, n.last, n.running, {counted['inside']} AS inside, {counted['runs']} AS runs, n.runs AS total
      FROM batches b JOIN ci_commits c ON c.id = b.ci_commit_id
      {COUNTED}
      WHERE {' AND '.join(where)} AND n.runs > 0 AND NOT {counted['skipped']}""", params


def run_ids_by_date_sql(selection: RunsFilter, limit: int, offset: int, sort: Optional[Tuple[str, bool]] = None) -> Tuple[str, Dict[str, Any]]:
  """
  The page has the first `limit + offset` runs at most. We take the batches with runs of the selection only, those whose
  runs started the latest first, until they have that many: no run that started before all of theirs (`reached`) is in the page, so
  batches with only such runs aren't read. With the oldest first, it's the opposite.
  """
  selected, params = _selected_sql(selection)
  order, _ = order_sql(sort)
  if sort is None or sort[1]:
    earliest, needed = "first DESC", "b.last >= (SELECT coalesce(min(first), '-infinity') FROM reached)"
    if sort is None:
      # they are first, whenever they started
      needed = f"{needed} OR b.running > 0"
  else:
    earliest, needed = "last ASC", "b.first <= (SELECT coalesce(max(last), 'infinity') FROM reached)"
  sql = f"""
    WITH selected AS MATERIALIZED ({selected}
    ), reached AS (
      SELECT first, last FROM (
        SELECT first, last, sum(runs) OVER (ORDER BY {earliest} ROWS UNBOUNDED PRECEDING) AS total FROM selected WHERE inside
      ) enough
      WHERE total >= :wanted ORDER BY {earliest} LIMIT 1
    )
    SELECT o.id
    FROM selected b JOIN outputs o ON o.batch_id = b.id
    WHERE (NOT b.known OR {needed})
      AND {selection.runs_where()}
    ORDER BY {order}
    LIMIT :limit OFFSET :offset
  """
  return sql, {**params, 'limit': limit, 'offset': offset, 'wanted': limit + offset}


def runs_of_batches_sql(selection: RunsFilter, sort: Tuple[str, bool]) -> Tuple[str, Dict[str, Any]]:
  """The runs of the selection in the batches `:batch_ids`, sorted. The database plans it much better when it knows how many there are."""
  order, params = order_sql(sort)
  sql = f"""
    SELECT o.id FROM outputs o
    WHERE o.batch_id = ANY(:batch_ids) AND {selection.runs_where()}
    ORDER BY {order}
    LIMIT :limit OFFSET :offset
  """
  return sql, {**params, **selection.window()}


def runs_by_metric_sql(selection: RunsFilter, sort: Tuple[str, bool]) -> Tuple[str, Dict[str, Any]]:
  """
  The same for a metric, with what tells which runs have it: (id, whether it has a value, whether it diverged, when it started).
  Reading `data` of each run takes as long as the rest: we only do for the first ones.
  """
  sql = f"""
    SELECT o.id, best.value IS NOT NULL, {DIVERGED_SQL}, {STARTED}
    FROM (
      SELECT o.id, {METRIC_SQL} AS value, {STARTED} AS started
      FROM outputs o
      WHERE o.batch_id = ANY(:batch_ids) AND {selection.runs_where()}
      ORDER BY value {'DESC' if sort[1] else 'ASC'} NULLS LAST, started DESC, o.id DESC
      LIMIT :limit
    ) best JOIN outputs o ON o.id = best.id
    ORDER BY best.value {'DESC' if sort[1] else 'ASC'} NULLS LAST, best.started DESC, o.id DESC
  """
  return sql, {**selection.window(), 'sort_metric': metric_of(sort)}


# How many runs that diverged can be among those of a page: with more, we sort again without them
SPARE = 100
# With fewer runs to sort, one simple query is the fastest
MANY_RUNS = 20_000


def run_ids(session, selection: RunsFilter, limit: int, offset: int, sort: Optional[Tuple[str, bool]] = None) -> List[int]:
  """The ids of a page of runs, running first, then the latest, or sorted"""
  if sort is None or sort[0] == 'started':
    sql, params = run_ids_by_date_sql(selection, limit, offset, sort)
    return [row[0] for row in _execute(session, sql, params)]
  # Every run of the selection is read
  selected, params = _selected_sql(selection)
  batches = [(id, total) for id, total in _execute(session, f"SELECT b.id, b.total FROM ({selected}) b", params)]
  if not batches:
    return []
  many = sum(total for _, total in batches) > MANY_RUNS
  if many:
    # The runs of many batches are all over the table, and an index scan goes back to the same pages for each batch: a bitmap
    # scan reads each once, in order. The database thinks that they're next to each other.
    _execute(session, "SET LOCAL enable_indexscan = off", {})
  batch_ids = [id for id, _ in batches]
  ids = sorted_by_metric(session, selection, batch_ids, limit + offset, sort) if many and metric_of(sort) is not None else None
  if ids is not None:
    ids = ids[offset:]
  else:
    sql, params = runs_of_batches_sql(selection, sort)
    ids = [row[0] for row in _execute(session, sql, {**params, 'batch_ids': batch_ids, 'limit': limit, 'offset': offset})]
  if many:
    # (after an error, the transaction's end does it)
    _execute(session, "SET LOCAL enable_indexscan TO DEFAULT", {})
  return ids


def sorted_by_metric(session, selection: RunsFilter, batch_ids: List[int], wanted: int, sort: Tuple[str, bool]) -> Optional[List[int]]:
  """The first runs of these batches by a metric, or None if too many of them diverged to tell"""
  sql, params = runs_by_metric_sql(selection, sort)
  rows = [tuple(row) for row in _execute(session, sql, {**params, 'batch_ids': batch_ids, 'limit': wanted + SPARE})]
  ids = [id for id, has_value, diverged, _ in rows if has_value and not diverged]
  if len(ids) >= wanted:
    return ids[:wanted]
  # Then those without it, the latest first, with those that diverged: there are none after the last row we have
  everything = len(rows) < wanted + SPARE
  if not everything and rows[-1][1]:
    return None
  latest_first = lambda row: (row[3] is None, row[3] or datetime.datetime.min, row[0])  # noqa: E731
  others = sorted((row for row in rows if not row[1] or row[2]), key=latest_first, reverse=True)
  if not everything:
    others = [row for row in others if latest_first(row) >= latest_first(rows[-1])]
    if len(ids) + len(others) < wanted:
      return None
  return [*ids, *(row[0] for row in others)][:wanted]


# We say "1000+" after that
MAX_OLDER = 1000


def count_older(session, selection: RunsFilter) -> int:
  """How many runs of the selection the time window leaves out: at most MAX_OLDER + 1"""
  # the same selection, whenever the runs started
  everything = replace(selection, since=datetime.datetime(1970, 1, 1), until=None)
  where, params = everything.batches_where()
  counted = everything.counted()
  # the runs that run now are in the window, but with exact dates
  runs = counted['runs'] if selection.exact else f"{counted['runs']} - {counted['running']}"
  # those of the batches that say it, and the batches to read
  total, batch_ids = _execute(session, f"""
    SELECT coalesce(sum(runs) FILTER (WHERE older), 0)::bigint, array_agg(id) FILTER (WHERE NOT older AND NOT skipped)
    FROM (
      SELECT b.id, {runs} AS runs, n.known AND n.last < :older_than AS older, n.known AND (n.first >= :older_than OR {runs} = 0) AS skipped
      FROM batches b JOIN ci_commits c ON c.id = b.ci_commit_id
      {COUNTED}
      WHERE {' AND '.join(where)} AND n.runs > 0
    ) b""", {**params, 'older_than': selection.since}).fetchone()
  if total <= MAX_OLDER and batch_ids:
    total += _execute(session, f"""
      SELECT count(*) FROM (
        SELECT 1 FROM outputs o
        WHERE o.batch_id = ANY(:batch_ids) AND o.output_type IS DISTINCT FROM 'optim_iteration' AND {STARTED} < :older_than
          AND {' AND '.join([*selection.statuses_where(), 'true' if selection.exact else f'NOT {RUNNING}'])}
        LIMIT {MAX_OLDER + 1}
      ) older""", {'batch_ids': batch_ids, 'older_than': selection.since}).fetchone()[0]
  return min(total, MAX_OLDER + 1)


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
