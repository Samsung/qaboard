"""
Usage analytics: what people do in the web app and with the `qa` CLI (docs/design/usage-analytics.md).

The clients send events to POST /api/v1/events (api/usage.py): this module cleans them (names, properties, times,
sizes: a bad event is dropped, never an error), stores them in one insert, and answers the questions of Admin > Usage
with SQL on `usage_events`, bounded by `created_at` and the indexes on (user, created_at), (project, created_at),
(event, created_at) and the unverified names' created_at. Nothing here depends on the web framework.

Who did it is the request's actor, never the event's body. The CLI without a token says the user name it runs as:
those events are `verified = false`, and `user_id` is the account with that name, if any. A person is their user id,
or their unverified name: PERSON below.
"""
import re
import json
import math
import time
import logging
import datetime
from backend import clock
from backend.clock import iso
from typing import Dict, Iterable, List, Optional


from .search import escape_like

# What a request may carry
MAX_EVENTS = 100
MAX_BODY_BYTES = 64 * 1024
# ...and an event
MAX_KEYS = 40
MAX_STRING = 200
MAX_LIST = 20
MAX_PROJECT_ID = 500
MAX_CLIENT_ID = 64
# How far from now an event may say it happened
MAX_PAST = datetime.timedelta(days=1)
MAX_FUTURE = datetime.timedelta(minutes=5)
# Periods of the dashboard: not before, not longer
EARLIEST = datetime.datetime(2000, 1, 1)
MAX_PERIOD = datetime.timedelta(days=5 * 366)

SOURCES = ('webapp', 'cli')
EVENT_NAME = re.compile(r'^[a-z][a-z0-9_]{0,63}$')
PROPERTY_KEY = re.compile(r'^[a-z_][a-z0-9_]{0,63}$')

BATCH_KINDS = ('tuning', 'automated_tuning', 'run_tests', 'redo')

logger = logging.getLogger(__name__)
# The dashboard's queries that take longer are logged, with how long: which one is slow on a server
SLOW_SECONDS = 2.0


def log_slow(what: str, started: float, filters=None):
  seconds = time.monotonic() - started
  if seconds >= SLOW_SECONDS:
    days = (filters.period.until - filters.period.since).days if filters is not None else None
    logger.info(f"Admin > Usage: {what} took {seconds:.1f}s", extra={"usage_query": what, "seconds": round(seconds, 2), "days": days, "project": getattr(filters, 'project', None)})


# The SQL of what we count, on the `usage_events` columns (`alias.` when the table has one)

def person(alias: str = '') -> str:
  """Who an event is about: the account, or the unverified name the CLI gave"""
  return f"coalesce({alias}user_id::text, 'name:' || {alias}user_name)"


def web_batch(alias: str = '') -> str:
  """A batch started from the web app"""
  return f"{alias}event = 'batch_start'"


def cli_batch(alias: str = '') -> str:
  """`qa batch` in a terminal, not a dry run. `runner` is only there once the command really runs batches (not --help)"""
  return f"{alias}event = 'cli_command' AND {alias}properties->>'command' = 'batch' AND {alias}properties ? 'runner' AND {alias}properties->>'dryrun' IS DISTINCT FROM 'true'"


# A commit someone looked at: `page_view` events say which (properties.commit_id), of a project
VIEWED_COMMIT = "event = 'page_view' AND properties->>'commit_id' IS NOT NULL"

PERSON, WEB_BATCH, CLI_BATCH = person(), web_batch(), cli_batch()

DEFAULT_DAYS = 30


def utcnow():
  return clock.utcnow()


# Cleaning what the clients send

_dropped = object()


def clean_string(value: str, max_length: int) -> str:
  """Cut, without the characters PostgreSQL refuses: NUL (text and JSONB) and lone surrogates (not UTF-8)"""
  value = value.replace('\x00', '')[:max_length]
  try:
    value.encode('utf-8')
  except UnicodeEncodeError:
    value = ''.join('\ufffd' if 0xD800 <= ord(c) <= 0xDFFF else c for c in value)
  return value


def clean_value(value):
  """A scalar (strings cut at MAX_STRING, finite numbers, booleans, None) or a short list of those, else `_dropped`"""
  if value is None or isinstance(value, bool):
    return value
  if isinstance(value, str):
    return clean_string(value, MAX_STRING)
  if isinstance(value, int):
    return value
  if isinstance(value, float):
    return value if math.isfinite(value) else _dropped
  if isinstance(value, list):
    cleaned = []
    for item in value[:MAX_LIST]:
      if isinstance(item, list):
        continue
      item = clean_value(item)
      if item is not _dropped:
        cleaned.append(item)
    return cleaned
  return _dropped


def clean_properties(raw) -> dict:
  if not isinstance(raw, dict):
    return {}
  properties = {}
  for key, value in raw.items():
    if len(properties) >= MAX_KEYS:
      break
    if not isinstance(key, str) or not PROPERTY_KEY.match(key):
      continue
    value = clean_value(value)
    if value is not _dropped:
      properties[key] = value
  return properties


def parse_timestamp(value, now: datetime.datetime) -> datetime.datetime:
  """When the event happened, naive UTC, clamped to [now - MAX_PAST, now + MAX_FUTURE]. Missing or invalid: now."""
  when = None
  if isinstance(value, str) and value.strip():
    try:
      when = datetime.datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
    except ValueError:
      when = None
  if when is None:
    return now
  if when.tzinfo is not None:
    when = when.astimezone(datetime.timezone.utc).replace(tzinfo=None)
  return max(now - MAX_PAST, min(when, now + MAX_FUTURE))


def clean_text(value, max_length: int) -> Optional[str]:
  if not isinstance(value, str):
    return None
  value = clean_string(value.strip(), max_length).strip()
  return value or None


def clean_event(raw, now: Optional[datetime.datetime] = None) -> Optional[dict]:
  """An event as we store it ({event, created_at, project_id, client_id, properties}), or None if it's not one"""
  if not isinstance(raw, dict):
    return None
  name = raw.get('event')
  if not isinstance(name, str) or not EVENT_NAME.match(name):
    return None
  now = now or utcnow()
  return {
    "event": name,
    "created_at": parse_timestamp(raw.get('timestamp'), now),
    "project_id": clean_text(raw.get('project_id'), MAX_PROJECT_ID),
    "client_id": clean_text(raw.get('client_id'), MAX_CLIENT_ID),
    "properties": clean_properties(raw.get('properties')),
  }


def clean_source(value) -> str:
  return value if value in SOURCES else 'webapp'


def find_user_id(user_name: Optional[str]) -> Optional[int]:
  """The person's account, for the CLI's unverified events: never a service account, nor a disabled one"""
  if not user_name:
    return None
  from .models import User
  from .database import db_session
  row = db_session.query(User.id).filter(User.user_name == user_name, User.kind == 'human', User.status == 'active').first()
  return row[0] if row else None


def claim_events(user) -> int:
  """
  A new account takes the events its name sent from the CLI before it existed, so that a person stays one person
  in the dashboard. Called when accounts are created: it never raises, nobody should fail to sign in over this.
  """
  try:
    if user is None or not user.user_name or getattr(user, 'kind', 'human') != 'human':
      return 0
    from .database import db_session
    # a savepoint: a failure here (e.g. before the migration ran) doesn't abort the caller's transaction
    with db_session.begin_nested():
      result = execute("UPDATE usage_events SET user_id = :user_id WHERE user_id IS NULL AND user_name = :user_name",
                       {"user_id": user.id, "user_name": user.user_name})
    count = getattr(result, 'rowcount', None)
    return count if isinstance(count, int) and count >= 0 else 0
  except Exception:
    return 0


def store(events: List[dict], actor=None, source: str = 'webapp', user_name_hint: Optional[str] = None,
          now: Optional[datetime.datetime] = None) -> int:
  """
  Adds cleaned events (clean_event) to the session, in one insert: the caller commits. Returns how many.
  `actor`: the request's (backend/actor.py). Without a user, CLI events are stored unverified, as `user_name_hint`.
  """
  if not events:
    return 0
  from sqlalchemy import insert
  from .models import UsageEvent
  from .database import db_session
  now = now or utcnow()
  source = clean_source(source)
  user = actor.user if actor is not None else None
  if user is not None:
    user_id, user_name, verified = user.id, user.user_name, True
  elif source == 'cli' and clean_text(user_name_hint, MAX_STRING):
    user_name = clean_text(user_name_hint, MAX_STRING)
    user_id, verified = find_user_id(user_name), False
  else:
    user_id, user_name, verified = None, None, True
  rows = [{
    "created_at": event['created_at'],
    "received_at": now,
    "source": source,
    "event": event['event'],
    "user_id": user_id,
    "user_name": user_name,
    "verified": verified,
    "client_id": event['client_id'],
    "project_id": event['project_id'],
    "properties": event['properties'],
  } for event in events]
  db_session.execute(insert(UsageEvent), rows)
  return len(rows)


# Periods and filters of the dashboard's queries

class Period:
  """[since, until), and the period of the same length before it, for trends"""
  def __init__(self, since: Optional[datetime.datetime] = None, until: Optional[datetime.datetime] = None,
               now: Optional[datetime.datetime] = None):
    now = now or utcnow()
    # the period can't extend into the future: trends compare it with a period before of the same, real, length
    self.until = min(until, now) if until else now
    self.since = since or self.until - datetime.timedelta(days=DEFAULT_DAYS)
    if self.since >= self.until:
      raise ValueError("`since` must be before `until`")
    if self.since < EARLIEST:
      raise ValueError(f"`since` can't be before {EARLIEST:%Y-%m-%d}")
    if self.until - self.since > MAX_PERIOD:
      raise ValueError("The period can't be longer than 5 years")
    self.previous_since = self.since - (self.until - self.since)

  def previous(self) -> 'Period':
    return Period(self.previous_since, self.since)

  def describe(self) -> dict:
    return {"since": iso(self.since), "until": iso(self.until)}


def parse_date(value: Optional[str], end_of_day=False) -> Optional[datetime.datetime]:
  """An ISO date or datetime. A date alone is its midnight, or the next day's for an inclusive `until`."""
  if not value or not str(value).strip():
    return None
  value = str(value).strip()
  try:
    if len(value) == 10:
      day = datetime.date.fromisoformat(value)
      when = datetime.datetime.combine(day, datetime.time())
      return when + datetime.timedelta(days=1) if end_of_day else when
    when = datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))
  except ValueError:
    raise ValueError(f"Not a date: {value!r}. Use YYYY-MM-DD, or an ISO 8601 date and time.")
  if when.tzinfo is not None:
    when = when.astimezone(datetime.timezone.utc).replace(tzinfo=None)
  return when


def clean_project(value: Optional[str]) -> Optional[str]:
  value = (value or '').strip().strip('/')
  return value or None


class Filters:
  """The SQL and parameters that select a period's events, maybe of one project or product (`project`)"""
  def __init__(self, period: Period, project: Optional[str] = None, table: str = 'usage_events'):
    self.period = period
    self.project = clean_project(project)
    self.table = table

  def where(self, since='since', until='until', alias='') -> str:
    prefix = f"{alias}." if alias else ''
    sql = f"{prefix}created_at >= :{since} AND {prefix}created_at < :{until}"
    if self.project:
      sql += f" AND ({prefix}project_id = :project OR {prefix}project_id LIKE :project_like ESCAPE '\\')"
    return sql

  def params(self, previous=False) -> dict:
    period = self.period.previous() if previous else self.period
    params = {"since": period.since, "until": period.until}
    if self.project:
      params.update(project=self.project, project_like=escape_like(self.project) + '/%')
    return params

  def runs_where(self, alias_c='c', alias_o='o') -> str:
    """The runs of the period: outputs created then, of the project's commits"""
    return f"{self.runs_period(alias_o)} AND {self.commits_where(alias_c)}"

  def runs_period(self, alias_o='o') -> str:
    return f"{alias_o}.created_date >= :since AND {alias_o}.created_date < :until"

  def commits_where(self, alias_c='c') -> str:
    """The project's commits, if any"""
    if not self.project:
      return "TRUE"
    return f"({alias_c}.project_id = :project OR {alias_c}.project_id LIKE :project_like ESCAPE '\\')"


def execute(sql: str, params: dict):
  from sqlalchemy import text
  from .database import db_session
  return db_session.execute(text(sql), params)


def no_jit():
  """
  The dashboard's queries read weeks to years of events: estimated costly, above jit_above_cost. PostgreSQL then
  compiles them, every time, which costs more than it saves (0.3 to 1 s of a 1 to 4 s query on a year of events).
  For the rest of the request's transaction (like input_catalog.no_jit).
  """
  execute("SELECT set_config('jit', 'off', true)", {})


def rows_of(sql: str, params: dict) -> List[dict]:
  rows = execute(sql, params).fetchall()
  if rows and hasattr(rows[0], '_mapping'):
    # the names once: row._mapping looks each value up, the exports read tens of thousands of rows
    names = list(rows[0]._mapping)
    return [dict(zip(names, row)) for row in rows]
  return [dict(row) for row in rows]


def one_of(sql: str, params: dict) -> dict:
  rows = rows_of(sql, params)
  return rows[0] if rows else {}


# The counts of Admin > Usage

# How the queries below count distinct things (people, commits, days...): count(DISTINCT x) over the whole period
# sorts all the period's events, once per distinct count, which takes tens of seconds on a year of events. They GROUP
# BY instead, by the columns themselves: PostgreSQL knows from their statistics how many groups to expect (a few
# thousand people: the statistics on (user_id, user_name) say how few pairs there are), and hashes them. Grouped by an
# expression like PERSON, it can expect millions of groups, and sorts, or spills its hashes to disk.
# So a person's events are read in two parts, `by_person`: the accounts' grouped by user_id, the unverified names' by
# user_name. Each person is in one part only, and PERSON is a plain column there. Per person, count(DISTINCT ...)
# is fine: it sorts each person's events (the days: in the (user_id, created_at) index's order).

def by_person(sql: str) -> str:
  """
  `sql` for accounts, UNION ALL for unverified names. In `sql`: PERSON_KEY (PERSON, as text), PERSON_COLUMN (user_id,
  or user_name: what to GROUP BY), PERSON_ONLY (the condition on the events of this part)
  """
  parts = (
    ("user_id::text", "user_id", "user_id IS NOT NULL"),
    ("'name:' || user_name", "user_name", "user_id IS NULL AND user_name IS NOT NULL"),
  )
  return "\n  UNION ALL\n".join(
    f"({sql.replace('PERSON_KEY', key).replace('PERSON_COLUMN', column).replace('PERSON_ONLY', only)})"
    for key, column, only in parts
  )

# The totals of a period (or of each bucket of the timeseries)
TOTALS = f"""
  count(*) FILTER (WHERE event = 'commit_compare') AS comparisons,
  count(*) FILTER (WHERE event = 'output_open') AS outputs_opened,
  count(*) FILTER (WHERE event = 'image_viewer_use') AS image_viewer_uses,
  count(*) FILTER (WHERE {WEB_BATCH}) AS web_batches,
  count(*) FILTER (WHERE {CLI_BATCH}) AS cli_batches,
""" + "".join(f"  count(*) FILTER (WHERE event = 'batch_start' AND properties->>'kind' = '{kind}') AS batches_{kind},\n" for kind in BATCH_KINDS) + """
  count(*) FILTER (WHERE event = 'cli_command') AS cli_commands,
  count(*) FILTER (WHERE event = 'export_start') AS exports,
  count(*) FILTER (WHERE event = 'milestone_save') AS milestones,
  count(*) AS events
"""

# The people of a period (or of each bucket of the timeseries: `by_bucket`), and whether they used the web app, the
# CLI, unverified: grouped by person (by_person)
def people_sql(by_bucket=False) -> str:
  start, key = ("date_trunc(:bucket, created_at) AS start, ", "start, ") if by_bucket else ('', '')
  people = by_person(f"""
    SELECT {start}bool_or(source = 'webapp' AND user_id IS NOT NULL) AS web,
      bool_or(source = 'cli') AS cli,
      bool_or(source = 'cli' AND NOT verified AND user_id IS NULL) AS unverified
    FROM usage_events WHERE {{where}} AND PERSON_ONLY
    GROUP BY {key}PERSON_COLUMN
  """)
  return f"""
    SELECT {key}count(*) AS users, count(*) FILTER (WHERE web) AS web_users, count(*) FILTER (WHERE cli) AS cli_users,
      count(*) FILTER (WHERE unverified) AS unverified_cli_users
    FROM ({people}) p
    {"GROUP BY start" if by_bucket else ''}
  """


# The commits looked at (VIEWED_COMMIT), grouped by project and commit
def commits_sql(by_bucket=False) -> str:
  start, key = ("date_trunc(:bucket, created_at) AS start, ", "start, ") if by_bucket else ('', '')
  return f"""
    SELECT {key}count(*) AS commits_viewed FROM (
      SELECT {start}project_id, properties->>'commit_id' AS commit_id
      FROM usage_events WHERE {{where}} AND {VIEWED_COMMIT}
      GROUP BY {key}project_id, properties->>'commit_id'
    ) c
    {"GROUP BY start" if by_bucket else ''}
  """


COUNTS = f"""
  SELECT * FROM ({people_sql()}) p, ({commits_sql()}) c, (SELECT {TOTALS} FROM usage_events WHERE {{where}}) t
"""

# People (PERSON) whose first event ever is in the period. Accounts and unverified names are counted apart, so that
# each check is one lookup in the (user_id, created_at) or (user_name, created_at) index: with an OR between them,
# PostgreSQL reads every event before the period for each person.
NEW_USERS = """
  SELECT
    (SELECT count(*) FROM (SELECT DISTINCT user_id FROM usage_events WHERE {where} AND user_id IS NOT NULL) p
     WHERE NOT EXISTS (SELECT 1 FROM usage_events e WHERE e.user_id = p.user_id AND e.created_at < :since))
    +
    (SELECT count(*) FROM (SELECT DISTINCT user_name FROM usage_events WHERE {where} AND user_id IS NULL AND user_name IS NOT NULL) p
     WHERE NOT EXISTS (SELECT 1 FROM usage_events e WHERE e.user_name = p.user_name AND e.user_id IS NULL AND e.created_at < :since))
  AS new_users
"""

# Where runs come from (backend/origins.py): the run's own origin (data.origin), else its batch's (a redo from the web
# app of a run of the CI's batch is people's). Older runs and batches may not say: "unknown".
ORIGINS = ('ci', 'webapp', 'local')
PEOPLE_ORIGINS = ('webapp', 'local')


# What the runs say, read from partial indexes (ix_outputs_created_date_batch_<part>): people's origins, and nothing
# (older runs: their batch's origin). The others say "ci" (backend/origins.py run_origin says one of ORIGINS).
SAID = {
  'webapp': "(o.data->>'origin') = 'webapp'",
  'local': "(o.data->>'origin') = 'local'",
  'unsaid': "(o.data->>'origin') IS NULL",
}


def runs_sql(key: str = '') -> str:
  """
  The runs of a period, how many from each origin, and the batches they're in, by the batches' origin. `key`: an
  expression of `o.created_date` or `c.project_id` to count by, as `key` (the timeseries' buckets, projects): batches
  are counted once per key. Format with period=Filters.runs_period(), commits=Filters.commits_where().

  Reading the runs' origin from outputs.data would read every run of the period, the widest rows of the database: the
  runs are counted per batch from the index on (created_date, batch_id), those of people and those that don't say
  from partial indexes (SAID), all without reading the runs. Run with runs_of.
  """
  run_key = key if 'created_date' in key else ''  # a project is the batch's
  select, group = (f"{run_key} AS key, ", "1, ") if run_key else ('', '')
  said = "\n          UNION ALL\n          ".join(
    f"SELECT {select}o.batch_id, {', '.join('count(*)' if p == part else '0' for p in SAID)} "
    f"FROM outputs o WHERE {{period}} AND {condition} GROUP BY {group}o.batch_id" for part, condition in SAID.items())
  said_key = ("key, ", " AND said.key = r.key") if run_key else ('', '')
  n = lambda part: f"coalesce(said.{part}, 0)"
  unsaid = lambda origin: f"coalesce(sum(said.unsaid) FILTER (WHERE b.origin = '{origin}'), 0)"
  if run_key:
    out_key, out_group = "r.key, ", "GROUP BY r.key"
  elif key:
    out_key, out_group = f"{key} AS key, ", f"GROUP BY {key}"
  else:
    out_key, out_group = '', ''
  return f"""
    SELECT {out_key}sum(r.runs) AS runs, count(*) AS batches,
      sum(r.runs - {n('webapp')} - {n('local')} - {n('unsaid')}) + {unsaid('ci')} AS runs_ci,
      coalesce(sum(said.webapp), 0) + {unsaid('webapp')} AS runs_webapp,
      coalesce(sum(said.local), 0) + {unsaid('local')} AS runs_local,
      {", ".join(f"count(*) FILTER (WHERE b.origin = '{origin}') AS batches_{origin}" for origin in ORIGINS)}
    FROM (SELECT {select}o.batch_id, count(*) AS runs FROM outputs o WHERE {{period}} GROUP BY {group}o.batch_id) r
    JOIN batches b ON b.id = r.batch_id
    JOIN ci_commits c ON c.id = b.ci_commit_id
    LEFT JOIN (
      SELECT {said_key[0]}batch_id, {', '.join(f'sum({part}) AS {part}' for part in SAID)} FROM (
          {said}
      ) parts({said_key[0]}batch_id, {', '.join(SAID)}) GROUP BY {said_key[0]}batch_id
    ) said ON said.batch_id = r.batch_id{said_key[1]}
    WHERE {{commits}}
    {out_group}
  """


def runs_of(filters: Filters, params: dict, key: str = '') -> List[dict]:
  """
  The rows of runs_sql. Without parallel workers: PostgreSQL misestimates the joins of its aggregates and has each
  worker compute them all again, slower (1 s instead of 0.8 s on a year of 1.6M runs) and with 2 cores instead of 1.
  """
  previous = one_of("SELECT current_setting('max_parallel_workers_per_gather') AS workers", {})['workers']
  execute("SELECT set_config('max_parallel_workers_per_gather', '0', true)", {})
  try:
    return rows_of(runs_sql(key).format(period=filters.runs_period(), commits=filters.commits_where()), params)
  finally:
    execute("SELECT set_config('max_parallel_workers_per_gather', :workers, true)", {"workers": previous})


def runs_counts(row: dict) -> dict:
  """{runs, ci_runs, people_runs, runs_by_origin, batches, batches_by_origin} from a row of runs_sql"""
  runs, batches = int(row.get('runs') or 0), int(row.get('batches') or 0)
  runs_by_origin = {origin: int(row.get(f'runs_{origin}') or 0) for origin in ORIGINS}
  runs_by_origin['unknown'] = runs - sum(runs_by_origin.values())
  batches_by_origin = {origin: int(row.get(f'batches_{origin}') or 0) for origin in ORIGINS}
  batches_by_origin['unknown'] = batches - sum(batches_by_origin.values())
  return {
    "runs": runs,
    "ci_runs": runs_by_origin['ci'],
    "people_runs": sum(runs_by_origin[origin] for origin in PEOPLE_ORIGINS),
    "runs_by_origin": runs_by_origin,
    "batches": batches,
    "batches_by_origin": batches_by_origin,
  }


# The summary's parts: each is a few queries, computed apart so that the web app asks for them at once, the period's
# and the period before's, and shows each when it comes (Admin > Usage was a blank page until the slowest came)
SUMMARY_PARTS = ('events', 'runs')


def events_counts(filters: Filters, previous=False) -> dict:
  """What people did: from the usage events"""
  no_jit()
  params = filters.params(previous)
  row: dict = {k: int(v or 0) for k, v in one_of(COUNTS.format(where=filters.where()), params).items()}
  by_kind = {kind: row.pop(f'batches_{kind}', 0) for kind in BATCH_KINDS}
  by_kind['cli'] = row.pop('cli_batches', 0)
  row['batches_started'] = row.pop('web_batches', 0) + by_kind['cli']
  row['batches_started_by_kind'] = by_kind
  row['new_users'] = int(one_of(NEW_USERS.format(where=filters.where()), params).get('new_users') or 0)
  return row


def runs_part(filters: Filters, previous=False) -> dict:
  """The runs and batches: from the runs themselves, the CI's too"""
  no_jit()
  return runs_counts(runs_of(filters, filters.params(previous))[0])


def counts(filters: Filters, previous=False, parts=SUMMARY_PARTS) -> dict:
  row = {}
  for part in parts:
    started = time.monotonic()
    row.update(events_counts(filters, previous) if part == 'events' else runs_part(filters, previous))
    log_slow(f"summary.{part}", started, filters)
  return row


def summary(filters: Filters, part: Optional[str] = None, previous: bool = False) -> dict:
  """
  The period's counts and the period before's. With `part` (SUMMARY_PARTS), only that part's counts, of the period or
  of the one before (`previous`): `counts` only, and the dates of that period.
  """
  if part is None:
    return {**filters.period.describe(), "project": filters.project,
            "counts": counts(filters), "previous_counts": counts(filters, previous=True)}
  if part not in SUMMARY_PARTS:
    raise ValueError(f"`part` must be one of {', '.join(SUMMARY_PARTS)}")
  period = filters.period.previous() if previous else filters.period
  return {**period.describe(), "project": filters.project, "part": part, "previous": previous,
          "counts": counts(filters, previous, parts=(part,))}


# Trends

BUCKETS = ('day', 'week')

TIMESERIES_TOTALS = f"""
  SELECT date_trunc(:bucket, created_at) AS start,
    count(*) FILTER (WHERE event = 'output_open') AS outputs_opened,
    count(*) FILTER (WHERE ({WEB_BATCH}) OR ({CLI_BATCH})) AS batches_started,
    count(*) FILTER (WHERE event = 'cli_command') AS cli_commands
  FROM usage_events WHERE {{where}}
  GROUP BY 1
"""
TIMESERIES_FIELDS = ('web_users', 'cli_users', 'commits_viewed', 'outputs_opened', 'batches_started', 'cli_commands', 'ci_runs', 'people_runs')


def bucket_start(when: datetime.datetime, bucket: str) -> datetime.datetime:
  day = datetime.datetime.combine(when.date(), datetime.time())
  if bucket == 'week':
    day -= datetime.timedelta(days=day.weekday())  # Monday, like date_trunc
  return day


def timeseries(filters: Filters, bucket: str = 'day') -> List[dict]:
  """One row per bucket of the period, also the empty ones"""
  if bucket not in BUCKETS:
    raise ValueError(f"`bucket` must be one of {', '.join(BUCKETS)}")
  params = {**filters.params(), "bucket": bucket}
  no_jit()
  found: Dict[datetime.datetime, dict] = {}
  for sql in (people_sql(by_bucket=True), commits_sql(by_bucket=True), TIMESERIES_TOTALS):
    for row in rows_of(sql.format(where=filters.where()), params):
      found.setdefault(row['start'], {}).update(row)
  for row in runs_of(filters, params, "date_trunc(:bucket, o.created_date)"):
    found.setdefault(row['key'], {}).update({k: v for k, v in runs_counts(row).items() if k in TIMESERIES_FIELDS})
  buckets = []
  start = bucket_start(filters.period.since, bucket)
  step = datetime.timedelta(days=7 if bucket == 'week' else 1)
  while start < filters.period.until:
    row = found.get(start, {})
    buckets.append({"start": iso(start), **{field: int(row.get(field) or 0) for field in TIMESERIES_FIELDS}})
    start += step
  return buckets


# Leaderboards

# Each person's totals, their days and the commits they looked at, counted apart (the totals are hashed by person, the
# days sorted by person, in the index's order) then put together by person. Grouped by person and day first, a year of
# events is 700k groups spilled to disk; joined, PostgreSQL misjudges how many people there are and loops.
USER_TOTALS = by_person(f"""
  SELECT PERSON_KEY AS person, max(user_id) AS user_id, max(user_name) AS user_name, bool_and(verified) AS verified,
    NULL::bigint AS active_days, count(*) FILTER (WHERE source = 'webapp') AS web_events,
    count(*) FILTER (WHERE event = 'cli_command') AS cli_commands, NULL::bigint AS commits_viewed,
    count(*) FILTER (WHERE ({WEB_BATCH}) OR ({CLI_BATCH})) AS batches_started,
    count(*) AS events, max(created_at) AS last_seen_at
  FROM usage_events WHERE {{where}} AND PERSON_ONLY
  GROUP BY PERSON_COLUMN
""")
USER_DAYS = by_person("""
  SELECT PERSON_KEY, NULL::integer, NULL::text, NULL::boolean, count(DISTINCT created_at::date),
    NULL::bigint, NULL::bigint, NULL::bigint, NULL::bigint, NULL::bigint, NULL::timestamp
  FROM usage_events WHERE {where} AND PERSON_ONLY
  GROUP BY PERSON_COLUMN
""")
USER_COMMITS = by_person(f"""
  SELECT PERSON_KEY, NULL::integer, NULL::text, NULL::boolean, NULL::bigint,
    NULL::bigint, NULL::bigint, count(*), NULL::bigint, NULL::bigint, NULL::timestamp
  FROM (
    SELECT PERSON_COLUMN, project_id, properties->>'commit_id' AS commit_id
    FROM usage_events WHERE {{where}} AND PERSON_ONLY AND {VIEWED_COMMIT}
    GROUP BY 1, 2, 3
  ) c
  GROUP BY PERSON_COLUMN
""")
USERS = f"""
  SELECT person, max(user_id) AS user_id, max(user_name) AS user_name, bool_and(verified) AS verified,
    sum(active_days) AS active_days, sum(web_events) AS web_events, sum(cli_commands) AS cli_commands,
    coalesce(sum(commits_viewed), 0) AS commits_viewed, sum(batches_started) AS batches_started,
    sum(events) AS events, max(last_seen_at) AS last_seen_at
  FROM ({USER_TOTALS} UNION ALL {USER_DAYS} UNION ALL {USER_COMMITS}) p
  GROUP BY person ORDER BY active_days DESC, events DESC, last_seen_at DESC
  LIMIT :limit
"""

# Each person's projects with the most events: only the first :top of each person, not the 600k (person, project) of
# a year, which take seconds to read in Python. Ties are broken as Python sorts them: by code point ("C").
def top_projects(sql: str) -> str:
  return f"""
    SELECT person, project_id, events FROM (
      SELECT person, project_id, events,
        row_number() OVER (PARTITION BY person ORDER BY events DESC, project_id COLLATE "C" DESC) AS rank
      FROM ({sql}) p
    ) r
    WHERE rank <= :top
  """


USER_PROJECTS = top_projects(f"""
  SELECT {PERSON} AS person, project_id, count(*) AS events
  FROM usage_events WHERE {{where}} AND project_id IS NOT NULL AND (user_id IS NOT NULL OR user_name IS NOT NULL)
  GROUP BY 1, 2
""")

TOP_PROJECTS = 3


def accounts(user_ids: Iterable[int]) -> Dict[int, dict]:
  user_ids = [u for u in set(user_ids) if u is not None]
  if not user_ids:
    return {}
  rows = rows_of("SELECT id, user_name, full_name, email FROM users WHERE id IN :ids", {"ids": tuple(user_ids)})
  return {row['id']: row for row in rows}


def users(filters: Filters, limit: Optional[int] = 500) -> List[dict]:
  """The people of the period, most active first. `limit`: None for all of them (LIMIT NULL is no limit)"""
  no_jit()
  rows = rows_of(USERS.format(where=filters.where()), {**filters.params(), "limit": limit})
  projects: Dict[str, list] = {}
  for row in rows_of(USER_PROJECTS.format(where=filters.where()), {**filters.params(), "top": TOP_PROJECTS}):
    projects.setdefault(row['person'], []).append((int(row['events']), row['project_id']))
  known = accounts(row['user_id'] for row in rows)
  result = []
  for row in rows:
    account = known.get(row['user_id'], {})
    top = sorted(projects.get(row['person'], []), reverse=True)[:TOP_PROJECTS]
    result.append({
      "user_id": row['user_id'],
      "user_name": account.get('user_name') or row['user_name'],
      "full_name": account.get('full_name'),
      # admins ask people about their experience
      "email": account.get('email'),
      "verified": bool(row['verified']),
      "active_days": int(row['active_days']),
      "web_events": int(row['web_events']),
      "cli_commands": int(row['cli_commands']),
      "commits_viewed": int(row['commits_viewed']),
      "batches_started": int(row['batches_started']),
      "events": int(row['events']),
      "last_seen_at": iso(row['last_seen_at']),
      "projects": [project for _, project in top],
    })
  return result


# Who did what: the people of an activity, e.g. those who ran an automated tuning, for admins to ask them how it went.
# An activity is a condition on the events: one of ACTIVITIES, or `event:<name>` for any event (catalog in
# docs/design/usage-analytics.md). Only events with a person (PERSON) count.
class Activity:
  def __init__(self, id: str, label: str, description: str, condition: str, group: str):
    self.id, self.label, self.description, self.condition, self.group = id, label, description, condition, group

  def describe(self) -> dict:
    return {"id": self.id, "label": self.label, "description": self.description, "group": self.group}


def batch_kind(kind: str) -> str:
  return f"event = 'batch_start' AND properties->>'kind' = '{kind}'"


# In the order admins see them. `group`: doing, looking, cli
ACTIVITIES = (
  Activity('tuning', 'Tuning', 'Started a tuning from the web app', batch_kind('tuning'), 'doing'),
  Activity('automated_tuning', 'Automated tuning', 'Started an automated tuning (qa optimize) from the web app', batch_kind('automated_tuning'), 'doing'),
  Activity('run_tests', 'Run tests', 'Started tests on a commit from the web app', batch_kind('run_tests'), 'doing'),
  Activity('redo', 'Redo', 'Ran runs again from the web app', batch_kind('redo'), 'doing'),
  Activity('milestones', 'Milestones', 'Saved a milestone', "event = 'milestone_save'", 'doing'),
  Activity('exports', 'Exports', 'Exported runs or files', "event = 'export_start'", 'doing'),
  Activity('comparisons', 'Comparisons', 'Compared commits', "event = 'commit_compare'", 'looking'),
  Activity('outputs', 'Outputs opened', "Opened a run's outputs", "event = 'output_open'", 'looking'),
  Activity('image_viewer', 'Image viewer', "Used the image viewer's features", "event = 'image_viewer_use'", 'looking'),
  Activity('qa_batch', 'qa batch', 'Ran batches with qa batch from a terminal (not dry runs)', CLI_BATCH, 'cli'),
  Activity('cli', 'Any qa command', 'Ran qa commands from a terminal', "event = 'cli_command'", 'cli'),
)
ACTIVITIES_BY_ID = {activity.id: activity for activity in ACTIVITIES}
# The events the activities above describe all of: the others are listed by their name
DESCRIBED_EVENTS = ('batch_start', 'milestone_save', 'export_start', 'commit_compare', 'output_open', 'image_viewer_use', 'cli_command')


def activity_of(value: Optional[str]) -> Optional[Activity]:
  """An activity id, or `event:<name>`: None when it's neither"""
  value = (value or '').strip()
  if value in ACTIVITIES_BY_ID:
    return ACTIVITIES_BY_ID[value]
  if value.startswith('event:') and EVENT_NAME.match(value[len('event:'):]):
    name = value[len('event:'):]
    # a valid name is safe in SQL: [a-z0-9_]
    return Activity(value, name, f"Sent the {name} event", f"event = '{name}'", 'events')
  return None


# Per account and name, then per person: how often each activity happened, and if at all. Then, for the other events,
# the same by event name.
def activities_sql() -> str:
  by_account = ",\n".join(f"count(*) FILTER (WHERE {a.condition}) AS a_{a.id}" for a in ACTIVITIES)
  by_person = ", ".join(f"sum(a_{a.id}) AS a_{a.id}" for a in ACTIVITIES)
  totals = ", ".join(f"coalesce(sum(a_{a.id}), 0) AS events_{a.id}, count(*) FILTER (WHERE a_{a.id} > 0) AS people_{a.id}" for a in ACTIVITIES)
  return f"""
    SELECT {totals} FROM (
      SELECT {PERSON} AS person, {by_person} FROM (
        SELECT user_id, user_name, {by_account}
        FROM usage_events WHERE {{where}} AND (user_id IS NOT NULL OR user_name IS NOT NULL) AND event IN :described
        GROUP BY user_id, user_name
      ) a
      GROUP BY 1
    ) p
  """


OTHER_EVENTS = f"""
  SELECT event, sum(events) AS events, count(*) AS people FROM (
    SELECT event, {PERSON} AS person, sum(events) AS events FROM (
      SELECT event, user_id, user_name, count(*) AS events
      FROM usage_events WHERE {{where}} AND (user_id IS NOT NULL OR user_name IS NOT NULL) AND event NOT IN :described
      GROUP BY event, user_id, user_name
    ) a
    GROUP BY 1, 2
  ) p
  GROUP BY 1 ORDER BY people DESC, events DESC, event
"""


def activities(filters: Filters) -> List[dict]:
  """Each activity of ACTIVITIES (even those nobody did), then the other events, with how many people did them, how often"""
  no_jit()
  params = {**filters.params(), "described": DESCRIBED_EVENTS}
  row = one_of(activities_sql().format(where=filters.where()), params)
  result = [{**a.describe(), "events": int(row.get(f'events_{a.id}') or 0), "people": int(row.get(f'people_{a.id}') or 0)} for a in ACTIVITIES]
  for other in rows_of(OTHER_EVENTS.format(where=filters.where()), params):
    activity = activity_of(f"event:{other['event']}")
    if activity:  # names stored before the checks were stricter are skipped
      result.append({**activity.describe(), "events": int(other['events']), "people": int(other['people'])})
  return result


ACTIVITY_PEOPLE = f"""
  SELECT {PERSON} AS person, max(user_id) AS user_id, max(user_name) AS user_name, bool_and(verified) AS verified,
    sum(times) AS times, min(first_at) AS first_at, max(last_at) AS last_at
  FROM (
    SELECT user_id, user_name, bool_and(verified) AS verified, count(*) AS times, min(created_at) AS first_at, max(created_at) AS last_at
    FROM usage_events WHERE {{where}} AND ({{condition}}) AND (user_id IS NOT NULL OR user_name IS NOT NULL)
    GROUP BY user_id, user_name
  ) a
  GROUP BY 1 ORDER BY last_at DESC, times DESC
  LIMIT :limit
"""

ACTIVITY_PROJECTS = top_projects(f"""
  SELECT {PERSON} AS person, project_id, count(*) AS events
  FROM usage_events WHERE {{where}} AND ({{condition}}) AND project_id IS NOT NULL AND (user_id IS NOT NULL OR user_name IS NOT NULL)
  GROUP BY 1, 2
""")


def activity_people(filters: Filters, activity: Activity, limit: Optional[int] = 500) -> List[dict]:
  """The people who did it in the period, the latest first: how many times, when first and last, in which projects"""
  no_jit()
  sql = dict(where=filters.where(), condition=activity.condition)
  rows = rows_of(ACTIVITY_PEOPLE.format(**sql), {**filters.params(), "limit": limit})
  projects: Dict[str, list] = {}
  for row in rows_of(ACTIVITY_PROJECTS.format(**sql), {**filters.params(), "top": TOP_PROJECTS}):
    projects.setdefault(row['person'], []).append((int(row['events']), row['project_id']))
  known = accounts(row['user_id'] for row in rows)
  result = []
  for row in rows:
    account = known.get(row['user_id'], {})
    result.append({
      "user_id": row['user_id'],
      "user_name": account.get('user_name') or row['user_name'],
      "full_name": account.get('full_name'),
      "email": account.get('email'),
      "verified": bool(row['verified']),
      "times": int(row['times']),
      "first_at": iso(row['first_at']),
      "last_at": iso(row['last_at']),
      "projects": [project for _, project in sorted(projects.get(row['person'], []), reverse=True)[:TOP_PROJECTS]],
    })
  return result


# Each account's totals, days and the commits it looked at, then those of each group's members. The totals and days
# are counted per account first (a few thousand rows), then summed per group: joined to the groups by day, a year of
# events is millions of rows to sort. The commits are counted distinct over the group: members look at the same commits.
GROUPS = f"""
  WITH accounts AS (
    SELECT user_id,
      count(*) FILTER (WHERE ({WEB_BATCH}) OR ({CLI_BATCH})) AS batches_started,
      count(*) FILTER (WHERE event = 'cli_command') AS cli_commands,
      count(*) AS events
    FROM usage_events e WHERE {{where}} AND user_id IS NOT NULL
    GROUP BY 1
  ), days AS (
    SELECT user_id, count(DISTINCT created_at::date) AS active_days
    FROM usage_events e WHERE {{where}} AND user_id IS NOT NULL
    GROUP BY 1
  ), commits AS (
    SELECT user_id, project_id, properties->>'commit_id' AS commit_id
    FROM usage_events e WHERE {{where}} AND user_id IS NOT NULL AND {VIEWED_COMMIT}
    GROUP BY 1, 2, 3
  ), activity AS (
    -- a member is in a group once (uq_group_members_group_user)
    SELECT gm.group_id, count(*) AS active_members, sum(d.active_days) AS active_days,
      sum(a.batches_started) AS batches_started, sum(a.cli_commands) AS cli_commands, sum(a.events) AS events
    FROM accounts a JOIN days d ON d.user_id = a.user_id JOIN group_members gm ON gm.user_id = a.user_id
    GROUP BY 1
  ), group_commits AS (
    SELECT group_id, count(*) AS commits_viewed FROM (
      SELECT gm.group_id, c.project_id, c.commit_id FROM commits c JOIN group_members gm ON gm.user_id = c.user_id
      GROUP BY 1, 2, 3
    ) gc
    GROUP BY 1
  ), members AS (
    SELECT group_id, count(*) AS members FROM group_members GROUP BY 1
  )
  SELECT g.id AS group_id, g.name, coalesce(m.members, 0) AS members,
    coalesce(a.active_members, 0) AS active_members, coalesce(a.active_days, 0) AS active_days,
    coalesce(c.commits_viewed, 0) AS commits_viewed, coalesce(a.batches_started, 0) AS batches_started,
    coalesce(a.cli_commands, 0) AS cli_commands, coalesce(a.events, 0) AS events
  FROM groups g
  LEFT JOIN members m ON m.group_id = g.id
  LEFT JOIN activity a ON a.group_id = g.id
  LEFT JOIN group_commits c ON c.group_id = g.id
  ORDER BY active_members DESC, events DESC, g.name
"""


def groups(filters: Filters) -> List[dict]:
  no_jit()
  rows = rows_of(GROUPS.format(where=filters.where(alias='e')), filters.params())
  return [{
    "group_id": row['group_id'],
    "name": row['name'],
    "members": int(row['members']),
    "active_members": int(row['active_members']),
    "active_days": int(row['active_days']),
    "commits_viewed": int(row['commits_viewed']),
    "batches_started": int(row['batches_started']),
    "cli_commands": int(row['cli_commands']),
    "events": int(row['events']),
  } for row in rows]


# Each project's totals, commits looked at, and viewers: who looked at its pages, the person, or the anonymous browser
# (servers that don't require signing in), grouped by account, name and browser first
PROJECTS = f"""
  WITH totals AS (
    SELECT project_id,
      count(*) FILTER (WHERE event = 'output_open') AS outputs_opened,
      count(*) FILTER (WHERE ({WEB_BATCH}) OR ({CLI_BATCH})) AS batches_started,
      count(*) FILTER (WHERE event = 'cli_command') AS cli_commands,
      count(*) AS events
    FROM usage_events WHERE {{where}} AND project_id IS NOT NULL
    GROUP BY 1
  ), viewers AS (
    -- the viewer is the account, else the unverified name, else the browser: grouped by those columns, not by a string
    -- made of them for each event
    SELECT project_id, count(*) AS people FROM (
      SELECT project_id, user_id, CASE WHEN user_id IS NULL THEN user_name END,
        CASE WHEN user_id IS NULL AND user_name IS NULL THEN client_id END
      FROM usage_events WHERE {{where}} AND project_id IS NOT NULL AND event = 'page_view'
        AND (user_id IS NOT NULL OR user_name IS NOT NULL OR client_id IS NOT NULL)
      GROUP BY 1, 2, 3, 4
    ) v
    GROUP BY 1
  ), commits AS (
    SELECT project_id, count(*) AS commits_viewed FROM (
      SELECT project_id, properties->>'commit_id' FROM usage_events
      WHERE {{where}} AND project_id IS NOT NULL AND {VIEWED_COMMIT}
      GROUP BY 1, 2
    ) c
    GROUP BY 1
  )
  SELECT t.project_id, coalesce(v.people, 0) AS people, coalesce(c.commits_viewed, 0) AS commits_viewed,
    t.outputs_opened, t.batches_started, t.cli_commands, t.events
  FROM totals t
  LEFT JOIN viewers v ON v.project_id = t.project_id
  LEFT JOIN commits c ON c.project_id = t.project_id
"""
# The projects with events in a period (the one before, to find the quiet projects)
PROJECT_IDS = "SELECT DISTINCT project_id FROM usage_events WHERE {where} AND project_id IS NOT NULL"

# The projects with runs (from the CI or people) in a period: from the index on (created_date, batch_id)
PROJECTS_RUN_IDS = """
  SELECT DISTINCT c.project_id FROM outputs o
  JOIN batches b ON b.id = o.batch_id
  JOIN ci_commits c ON c.id = b.ci_commit_id
  WHERE {where}
"""

# Which of these projects had events before the period, the others are new: an index lookup per project
PROJECTS_SEEN_BEFORE = """
  SELECT p.project_id FROM unnest(CAST(:projects AS text[])) AS p(project_id)
  WHERE EXISTS (SELECT 1 FROM usage_events e WHERE e.project_id = p.project_id AND e.created_at < :since)
"""
# The projects with CI runs since then, without reading the runs (there are millions, and reading them from disk can
# take a minute): their commits got runs since then (latest_output_datetime, set when runs are sent, a day earlier
# for servers whose timezone isn't UTC), and have a batch from the CI. Close enough for a hint: a commit of the CI
# that only got other runs lately counts too.
CI_PROJECTS_SINCE = """
  SELECT DISTINCT c.project_id FROM ci_commits c
  WHERE c.latest_output_datetime >= :since_commits
  AND EXISTS (SELECT 1 FROM batches b WHERE b.ci_commit_id = c.id AND b.origin = 'ci')
"""
# The projects people (or anonymous browsers) looked at since then
VIEWED_PROJECTS_SINCE = """
  SELECT DISTINCT project_id FROM usage_events WHERE created_at >= :since AND event = 'page_view' AND project_id IS NOT NULL
"""

PROJECT_STATUSES = ('active', 'ci_only', 'quiet', 'new')


def product_of(project_id: str) -> str:
  return project_id.split('/')[0]


def projects(filters: Filters) -> List[dict]:
  """
  The projects with activity in the period or the one before, and how they're used:
  `new` (their first event ever is in the period), `active` (people, or anonymous browsers, looked at them),
  `ci_only` (CI runs, nobody looked nor ran runs), `quiet` (no events and no runs now, some in the period before).
  """
  no_jit()
  current = {row['project_id']: row for row in rows_of(PROJECTS.format(where=filters.where()), filters.params())}
  runs = {row['key']: runs_counts(row) for row in runs_of(filters, filters.params(), 'c.project_id')}
  # the period before: only which projects had activity
  previous = {row['project_id'] for row in rows_of(PROJECT_IDS.format(where=filters.where()), filters.params(previous=True))}
  previous |= {row['project_id'] for row in rows_of(PROJECTS_RUN_IDS.format(where=filters.runs_where()), filters.params(previous=True))}
  ids = sorted(set(current) | set(runs) | previous)
  seen_before = set()
  if current:
    seen_before = {row['project_id'] for row in rows_of(PROJECTS_SEEN_BEFORE, {"since": filters.period.since, "projects": sorted(current)})}
  result: list[dict] = []
  for project_id in ids:
    row = current.get(project_id, {})
    people = int(row.get('people') or 0)
    project_runs = runs.get(project_id) or runs_counts({})
    ci_runs, people_runs = project_runs['ci_runs'], project_runs['people_runs']
    if row and project_id not in seen_before:
      status = 'new'
    elif people > 0:
      status = 'active'
    elif ci_runs > 0 and not people_runs:
      status = 'ci_only'
    elif row or project_runs['runs']:
      status = 'active'  # e.g. only CLI commands, or runs people started: someone works on it
    else:
      status = 'quiet'
    result.append({
      "project_id": project_id,
      "product": product_of(project_id),
      "people": people,
      "commits_viewed": int(row.get('commits_viewed') or 0),
      "outputs_opened": int(row.get('outputs_opened') or 0),
      "batches_started": int(row.get('batches_started') or 0),
      "cli_commands": int(row.get('cli_commands') or 0),
      "events": int(row.get('events') or 0),
      "ci_runs": ci_runs,
      "people_runs": people_runs,
      "status": status,
    })
  result.sort(key=lambda p: (-p['people'], -p['events'], -p['ci_runs'], p['project_id']))
  return result


# One person

USER_USAGE = """
  SELECT count(*) AS total, count(*) FILTER (WHERE NOT verified) AS unverified, count(DISTINCT created_at::date) AS active_days,
    min(created_at) AS first_in_period, max(created_at) AS last_seen_at
  FROM usage_events WHERE {where} AND {who}
"""
USER_FIRST_SEEN = "SELECT min(created_at) AS first_seen_at FROM usage_events WHERE {who}"
USER_BY_EVENT = "SELECT event, count(*) AS count FROM usage_events WHERE {where} AND {who} GROUP BY 1 ORDER BY 2 DESC, 1"
USER_BY_PROJECT = "SELECT project_id, count(*) AS count FROM usage_events WHERE {where} AND {who} AND project_id IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 50"


def user_usage(user_id: int, period: Period) -> dict:
  filters = Filters(period)
  who = "user_id = :user_id"
  params = {**filters.params(), "user_id": user_id}
  totals = one_of(USER_USAGE.format(where=filters.where(), who=who), params)
  first = one_of(USER_FIRST_SEEN.format(who=who), params)
  return {
    **period.describe(),
    "total": int(totals.get('total') or 0),
    # sent by the CLI without a token, as this user's name: anyone who can reach the server could have sent them
    "unverified": int(totals.get('unverified') or 0),
    "active_days": int(totals.get('active_days') or 0),
    "first_seen_at": iso(first.get('first_seen_at')),
    "last_seen_at": iso(totals.get('last_seen_at')),
    "by_event": [{"event": row['event'], "count": int(row['count'])} for row in rows_of(USER_BY_EVENT.format(where=filters.where(), who=who), params)],
    "by_project": [{"project_id": row['project_id'], "count": int(row['count'])} for row in rows_of(USER_BY_PROJECT.format(where=filters.where(), who=who), params)],
  }


# The raw events, for spreadsheets and scripts

EVENT_COLUMNS = ('id', 'created_at', 'received_at', 'source', 'event', 'user_id', 'user_name', 'verified', 'client_id', 'project_id', 'properties')
EVENTS = f"SELECT {', '.join(EVENT_COLUMNS)} FROM usage_events WHERE {{where}} AND id > :after_id ORDER BY id LIMIT :chunk"


def events_rows(filters: Filters, chunk: int = 5000, limit: Optional[int] = None):
  """The period's events, oldest first, read in chunks"""
  after_id, done = 0, 0
  while True:
    if limit is not None:
      chunk = min(chunk, limit - done)
    rows = rows_of(EVENTS.format(where=filters.where()), {**filters.params(), "after_id": after_id, "chunk": chunk})
    for row in rows:
      yield row
      done += 1
      if limit is not None and done >= limit:
        return
    if len(rows) < chunk:
      return
    after_id = rows[-1]['id']


# json.dumps(value, sort_keys=True), without making an encoder per event
sorted_json = json.JSONEncoder(sort_keys=True).encode


def event_as_json(row: dict) -> dict:
  """A row for JSON: dates in ISO, properties as they are"""
  return {**row, "created_at": iso(row['created_at']), "received_at": iso(row['received_at'])}


def event_as_text(row: dict) -> dict:
  """A row for CSV: dates in ISO, properties as a JSON string"""
  return {**event_as_json(row), "properties": sorted_json(row['properties'])}


# For the admin overview

def active_user_ids(since: datetime.datetime) -> set:
  """The people (human accounts that still exist) with an event since then"""
  # an index lookup per account, not every event of the period
  rows = rows_of("""
    SELECT u.id AS user_id FROM users u
    WHERE u.kind = 'human' AND EXISTS (SELECT 1 FROM usage_events e WHERE e.user_id = u.id AND e.created_at >= :since)
  """, {"since": since})
  return {row['user_id'] for row in rows}


def ci_only_projects(since: datetime.datetime) -> List[str]:
  """Projects with CI runs since then that nobody looked at in the web app (people, or anonymous browsers)"""
  ci = {row['project_id'] for row in rows_of(CI_PROJECTS_SINCE, {"since": since, "since_commits": since - datetime.timedelta(days=1)})}
  # looking at a subproject is looking at the project: every viewed project id and its parents
  viewed = set()
  for row in rows_of(VIEWED_PROJECTS_SINCE, {"since": since}):
    parts = row['project_id'].split('/')
    viewed.update('/'.join(parts[:i]) for i in range(1, len(parts) + 1))
  return sorted(project_id for project_id in ci if project_id not in viewed)


def web_only_users(since: datetime.datetime) -> List[int]:
  """The accounts active in the web app since then that didn't use the CLI since then. One pass over the period:
  "ever" read all the past events of each of them"""
  rows = rows_of("""
    SELECT user_id FROM usage_events WHERE created_at >= :since AND user_id IS NOT NULL
    GROUP BY user_id HAVING bool_or(source = 'webapp') AND NOT bool_or(source = 'cli')
    ORDER BY 1
  """, {"since": since})
  return [row['user_id'] for row in rows]


def tuning_products(since: datetime.datetime) -> dict:
  """{product: whether anyone started a tuning} for the products people looked at since then"""
  rows = rows_of("""
    SELECT split_part(project_id, '/', 1) AS product,
      bool_or((event = 'batch_start' AND properties->>'kind' IN ('tuning', 'automated_tuning'))
              OR (event = 'cli_command' AND (properties->>'tuning' = 'true' OR properties->>'command' = 'optimize'))) AS tuning
    FROM usage_events WHERE created_at >= :since AND project_id IS NOT NULL
    GROUP BY 1
  """, {"since": since})
  return {row['product']: bool(row['tuning']) for row in rows}
