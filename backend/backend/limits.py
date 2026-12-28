"""
Limits admins set on what people and projects do (Admin → Settings → Projects and access), all off by default (0):
- limits.requests_per_minute: API requests per person (whatever their tokens and sessions), or per address for
  anonymous clients. More are answered 429 rate_limited with Retry-After (the seconds left in the minute): `qa` and
  the web app wait and try again. Admins aren't limited (they fix the settings), nor what nginx asks for each file
  it serves (UNCOUNTED_PATHS), the health check and the server's description.
- limits.runs_per_day: new runs a project creates per day (UTC). More are refused (429 rate_limited) until the next
  day; runs that exist are updated as usual. Counted in Redis, shared by the server's processes; without Redis
  each process counts its own (the limit is then looser: times the number of processes).
- limits.projects_per_namespace: projects of a namespace, sub-projects included. Checked when a project is created
  (projects.check_create), admins aside.
- limits.runs_per_person_month: new runs a person creates per calendar month (UTC), all projects together: else one
  person multiplies limits.runs_per_day by creating projects. Counted by the account that sends them (the token's
  or the session's user, data.submitted_by), never by the `user` that qa says. In the database (run_counters), not
  in Redis: a month's count survives Redis losing keys and is shared by every process. Counted in the transaction
  that creates the run, right before its commit (count_new_run), so a run refused or rolled back isn't counted and
  requests at the same time can't pass the limit together; deleting runs gives none back (it limits how many are
  created). Counted only while a limit applies to the person: from when admins set it.
  Who counts: people; a project's service account counts for the person who created it (else one more project and
  one more service account would give more runs), unless admins set it a limit of its own; the instance's service
  accounts and admins aren't limited (admins create them). Results sent without a token (ingest.auth "off" or
  "warn") aren't anyone's: only the limits per project and per server count them.
- limits.runs_per_day_total: new runs of the whole server per day (UTC), a circuit breaker. Counted from the outputs'
  creation dates (an index), read at most every DAY_TOTAL_TTL seconds by each process, plus what it created since:
  close enough for a breaker, and right from when it is set.
Admins set, for one person, another number or no limit instead of runs_per_person_month and requests_per_minute
(users.limits, Admin → Users → the user, api/limits.py).
Refusals are 429 rate_limited with `limit`, `per` (minute, day, month) and `retry_after`; `qa` and the SDK wait for
those of a minute, and stop at the others with the message (qaboard/http_client.py MAX_RETRY_AFTER).

Fixed limits, not settings: requests the server sends for people through the webhook proxy (api/integrations.py
proxy_webook, per_minute_refusal).
Storage has its own limits (backend/quotas.py). Requests per client are nginx's (services/nginx/conf.d/qaboard.conf).
"""
import datetime
import logging
import threading
import time
from typing import Optional

logger = logging.getLogger(__name__)

REASON = 'rate_limited'
DAY_S = 24 * 3600
# What admins set per person instead of the server's setting `limits.<name>` (users.limits)
PERSON_LIMITS = ('runs_per_person_month', 'requests_per_minute')
# How long a process trusts the server's count of today's runs (limits.runs_per_day_total)
DAY_TOTAL_TTL = 10.0
# The person is told when their runs of the month pass these parts of their limit (X-QABoard-Warning, that qa prints)
WARN_AT = (0.8, 0.9)

_local: dict = {}
_lock = threading.Lock()


def _today(now=None) -> str:
  return (now or datetime.datetime.now(datetime.timezone.utc)).strftime('%Y-%m-%d')


def _minute(now=None) -> str:
  return (now or datetime.datetime.now(datetime.timezone.utc)).strftime('%Y-%m-%dT%H:%M')


def count(name: str, subject: str, add: int = 1, now=None, per: str = 'day') -> int:
  """Adds to the counter of `subject` for this day (or minute) and returns it: in Redis, else in this process"""
  from .hybrid_cache import redis_client, redis_available, redis_failed
  day = _today(now) if per == 'day' else _minute(now)
  key = f"qaboard:limit:{name}:{day}:{subject}"
  if redis_available():
    try:
      pipeline = redis_client.pipeline()
      pipeline.incrby(key, add)
      pipeline.expire(key, 2 * DAY_S if per == 'day' else 120)
      return int(pipeline.execute()[0])
    except Exception as e:
      redis_failed()
      logger.warning("limits are counted per process, Redis doesn't answer: %s", e)
  with _lock:
    # the other days' and minutes' counters of this kind go
    prefix = f"qaboard:limit:{name}:"
    for other in [k for k in _local if k.startswith(prefix) and not k.startswith(f"{prefix}{day}:")]:
      del _local[other]
    _local[key] = _local.get(key, 0) + add
    return _local[key]


def reset():
  """For tests: forgets this process's counters"""
  with _lock:
    _local.clear()
    _day_total.update(day=None, count=0, read_at=0.0)


def seconds_to_tomorrow(now=None) -> int:
  now = now or datetime.datetime.now(datetime.timezone.utc)
  tomorrow = (now + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
  return max(1, int((tomorrow - now).total_seconds()))


# What nginx asks before it serves a file, an image or takes an upload, and what clients poll to know the server:
# a page of images is hundreds of them
UNCOUNTED_PATHS = ('/api/v1/files/authorize', '/api/v1/files/object', '/api/v1/files/open', '/api/v1/admin/authorize', '/api/v1/admin/pgadmin/authorize',
                   '/api/v1/uploads/authorize', '/api/v1/health', '/api/v1/config')


def person_limit(user, name: str) -> Optional[int]:
  """
  The limit `name` (PERSON_LIMITS) of a person: what admins set for them (null: no limit), else the server's setting
  `limits.<name>` (0: no limit). None: no limit.
  """
  overrides = getattr(user, 'limits', None) if user is not None else None
  if isinstance(overrides, dict) and name in overrides:
    value = overrides[name]
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None
  from .settings import setting
  return setting(f'limits.{name}') or None


def request_refusal(actor, path: str, address):
  """Counts an API request of who calls. None, or the 429 response when they are over limits.requests_per_minute."""
  if path.rstrip('/') in UNCOUNTED_PATHS:
    return None
  # an agent fetching the files of an export it claimed, file after file: the export was counted when it was asked
  from .tokens import is_export_token
  if is_export_token(getattr(actor, 'token', None)):
    return None
  user = getattr(actor, 'user', None)
  if user is not None and getattr(actor, 'is_admin', False):
    return None
  # the User is loaded for the request already: their own limit costs nothing
  limit = person_limit(user, 'requests_per_minute')
  if not limit:
    return None
  subject = f"user:{user.id}" if user is not None else f"address:{address or 'unknown'}"
  now = datetime.datetime.now(datetime.timezone.utc)
  if count('requests', subject, now=now, per='minute') <= limit:
    return None
  from flask import jsonify
  retry_after = max(1, 60 - now.second)
  response = jsonify({
    "error": f"Too many requests: this server answers {limit} per minute and per person. Try again in {retry_after} seconds.",
    "reason": REASON, "limit": limit, "per": "minute", "retry_after": retry_after,
  })
  response.headers['Retry-After'] = str(retry_after)
  return response, 429


def per_minute_refusal(name: str, subject: str, limit: int, what: str):
  """Counts one `name` for `subject`. None, or the 429 response when it is over `limit` this minute. `what`: "<n> <what> per minute"."""
  now = datetime.datetime.now(datetime.timezone.utc)
  if count(name, subject, now=now, per='minute') <= limit:
    return None
  from flask import jsonify
  retry_after = max(1, 60 - now.second)
  response = jsonify({
    "error": f"Too many requests: this server sends at most {limit} {what} per minute and per person. Try again in {retry_after} seconds.",
    "reason": REASON, "limit": limit, "per": "minute", "retry_after": retry_after,
  })
  response.headers['Retry-After'] = str(retry_after)
  return response, 429


def _refusal(message: str, limit: int, per: str, retry_after: int, for_batch: bool = False, **extra):
  """The 429. `for_batch`: the answer of the endpoints that start batches, with `errors` (api/tuning.py)"""
  from flask import jsonify
  response = jsonify({
    "error": message, "reason": REASON, "limit": limit, "per": per, "retry_after": retry_after, **extra,
    **({"errors": [message], "warnings": []} if for_batch else {}),
  })
  response.headers['Retry-After'] = str(retry_after)
  return response, 429


def new_run_refusal(project_id: str, user=None):
  """
  Before a run is created: None, or the 429 response when the server took its runs of the day, the person (`user`,
  the verified sender) created theirs of the month, or the project its runs of the day. Counts the project's run;
  the person's is counted when the run is saved (count_new_run).
  """
  if refused := server_day_refusal(user) or person_month_refusal(user):
    return refused
  from .settings import setting
  limit = setting('limits.runs_per_day')
  if not limit:
    return None
  if count('runs', project_id) <= limit:
    return None
  return _refusal(f"{project_id} created {limit} runs today, the most this server allows per project and day: new runs are accepted again tomorrow (UTC). Its administrators can raise the limit.",
                  limit, 'day', seconds_to_tomorrow())


def batch_refusal(user):
  """
  Before the server starts a batch for `user` (api/tuning.py): the 429 when its new runs would be refused, by the
  server's runs of the day or the person's of the month. Counts nothing: its runs are counted when they are created.
  """
  return server_day_refusal(user, for_batch=True) or person_month_refusal(user, for_batch=True)


def count_new_run(user, now=None):
  """
  A new run is saved: counts it for its person (`user`, the verified sender), in the transaction that creates it, right
  before its commit. None, or the 429 when that passes their limit: requests at the same time passed new_run_refusal,
  the caller rolls back (the count with it). Past WARN_AT of their limit, the answer tells them (X-QABoard-Warning).
  """
  _note_run_today(now)
  account, _ = accountable(user)
  limit = person_limit(account, 'runs_per_person_month') if account is not None else None
  if not limit:
    return None
  used = _add_run(account.id, now)
  if used > limit:
    return _month_refusal(user, account, limit, now)
  if any(used == _mark(limit, at) for at in WARN_AT) or used == limit:
    from flask import g
    if not g.get('qaboard_warning'):
      g.qaboard_warning = (f"{_whose(user, account)} created {used} of the {limit} new runs this server allows per person this month: "
                           f"more are refused until {_day_text(next_month(now))} (UTC). To get more, ask QA-Board's administrators{_support()}.")
  return None


# ---- the server's runs of the day (limits.runs_per_day_total)

_day_total: dict = {"day": None, "count": 0, "read_at": 0.0}


def runs_today(now=None) -> int:
  """The server's new runs today (UTC): read from the database at most every DAY_TOTAL_TTL, plus what we created since"""
  now = now or datetime.datetime.now(datetime.timezone.utc)
  day = _today(now)
  with _lock:
    if _day_total['day'] == day and time.monotonic() - _day_total['read_at'] < DAY_TOTAL_TTL:
      return _day_total['count']
  from sqlalchemy import func
  from backend.database import db_session
  from .models import Output
  start = now.astimezone(datetime.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
  # created_date is indexed: today's entries of the index
  total = db_session.query(func.count()).select_from(Output).filter(Output.created_date >= start).scalar() or 0
  with _lock:
    _day_total.update(day=day, count=int(total), read_at=time.monotonic())
  return int(total)


def _note_run_today(now=None):
  with _lock:
    if _day_total['day'] == _today(now):
      _day_total['count'] += 1


def server_day_refusal(user, now=None, for_batch: bool = False):
  """None, or the 429 when the server took limits.runs_per_day_total new runs today. Admins aren't refused."""
  from .settings import setting
  limit = setting('limits.runs_per_day_total')
  if not limit or _is_admin(user) or runs_today(now) < limit:
    return None
  return _refusal(f"QA-Board took {limit} new runs today, the most it takes per day from all projects together: new runs are accepted again tomorrow (UTC). "
                  f"Runs that exist are still updated. If you can't wait, tell its administrators{_support()}.",
                  limit, 'day', seconds_to_tomorrow(now), for_batch=for_batch, scope='server')


# ---- the runs of a person per month (limits.runs_per_person_month)

def _month(now=None) -> str:
  return (now or datetime.datetime.now(datetime.timezone.utc)).strftime('%Y-%m')


def next_month(now=None) -> datetime.datetime:
  """The first of next month, 00:00 UTC"""
  now = (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(datetime.timezone.utc)
  return datetime.datetime(now.year + now.month // 12, now.month % 12 + 1, 1, tzinfo=datetime.timezone.utc)


def _day_text(day: datetime.datetime) -> str:
  """January 1"""
  return f"{day:%B} {day.day}"


def seconds_to_next_month(now=None) -> int:
  now = now or datetime.datetime.now(datetime.timezone.utc)
  return max(1, int((next_month(now) - now).total_seconds()))


def _mark(limit: int, at: float) -> int:
  """The run that passes `at` of the limit"""
  return max(1, -(-int(limit * at * 1000) // 1000))


def _is_admin(user) -> bool:
  from .admins import is_admin
  return user is not None and is_admin(user)


def accountable(user):
  """
  (account, exempt): whose runs of the month the runs `user` sends count for, or why they aren't limited
  ("admin", "service_account"; None when nobody sent them: results sent without a token).
  A project's service account counts for the person who created it, unless admins set it a limit of its own.
  """
  if user is None:
    return None, None
  from .service_accounts import is_service, project_of
  if is_service(user):
    if project_of(user) is None:
      # the instance's: admins created it, and set it a limit if they want one
      return (user, None) if 'runs_per_person_month' in (user.limits or {}) else (None, 'service_account')
    if 'runs_per_person_month' not in (user.limits or {}):
      creator = _creator(user)
      if creator is not None:
        user = creator
  if _is_admin(user):
    return None, 'admin'
  return user, None


def _creator(service_account):
  """The person who created a project's service account (backend/service_accounts.py), if they still exist"""
  from .models import User
  name = (service_account.data or {}).get('created_by') if isinstance(service_account.data, dict) else None
  if not isinstance(name, str) or not name:
    return None
  creator = User.query.filter(User.user_name == name).one_or_none()
  return creator if creator is not None and getattr(creator, 'kind', 'human') != 'service' else None


def _subject(user_id: int) -> str:
  return f"user:{user_id}"


def runs_this_month(user_id: int, now=None) -> int:
  """The new runs counted for a person this month (UTC)"""
  from sqlalchemy import text
  from backend.database import db_session
  row = db_session.execute(text("SELECT count FROM run_counters WHERE subject = :subject AND period = :period"),
                           {"subject": _subject(user_id), "period": _month(now)}).first()
  return int(row[0]) if row else 0


def _add_run(user_id: int, now=None) -> int:
  """Counts a run for the person, in the current transaction: its row stays locked until the commit"""
  from sqlalchemy import text
  from backend.database import db_session
  return int(db_session.execute(text("""
    INSERT INTO run_counters (subject, period, count) VALUES (:subject, :period, 1)
    ON CONFLICT (subject, period) DO UPDATE SET count = run_counters.count + 1
    RETURNING count
  """), {"subject": _subject(user_id), "period": _month(now)}).scalar_one())


def clean_up(now=None) -> int:
  """
  Deletes the counts of the months before the last one (the jobs worker calls it hourly): only the current month's are
  read. Counters, not what people sent: not audited. Returns how many, the caller commits.
  """
  from sqlalchemy import text
  from .database import db_session, rows_changed
  now = (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(datetime.timezone.utc)
  last_month = now.replace(day=1) - datetime.timedelta(days=1)
  return rows_changed(db_session.execute(text("DELETE FROM run_counters WHERE period < :last_month"), {"last_month": _month(last_month)}))


def _support() -> str:
  """Where people ask for help, when admins set it (web.support_url): QA-Board's own isn't about this server"""
  from .settings import setting, default
  url = setting('web.support_url')
  return f" ({url})" if url and url != default('web.support_url') else ''


def _whose(user, account) -> str:
  if account is user or user is None or account.id == user.id:
    return account.user_name
  return f"{account.user_name} (who created {user.user_name}: its runs count for them)"


def _month_refusal(user, account, limit: int, now=None, for_batch: bool = False):
  return _refusal(f"{_whose(user, account)} created {limit} new runs this month, the most this server allows per person: new runs are accepted again on "
                  f"{_day_text(next_month(now))} (UTC). Runs that exist are still updated. To get more, ask QA-Board's administrators{_support()}.",
                  limit, 'month', seconds_to_next_month(now), for_batch=for_batch, scope='person')


def person_month_refusal(user, now=None, for_batch: bool = False):
  """None, or the 429 when the person who sends a new run created their runs of the month already. Counts nothing."""
  account, _ = accountable(user)
  limit = person_limit(account, 'runs_per_person_month') if account is not None else None
  if not limit or runs_this_month(account.id, now) < limit:
    return None
  return _month_refusal(user, account, limit, now, for_batch=for_batch)


def month_usage(user, now=None) -> dict:
  """What a person (and admins) see of their runs of the month: used, the limit (None: none), when it starts again"""
  account, exempt = accountable(user)
  limit = person_limit(account, 'runs_per_person_month') if account is not None else None
  return {
    "period": _month(now),
    "limit": limit,
    "used": runs_this_month(account.id, now) if account is not None else 0,
    "resets_at": next_month(now).isoformat().replace('+00:00', 'Z'),
    "exempt": exempt,
    # a project's service account: its runs count for who created it
    "counted_for": account.user_name if account is not None and user is not None and account.id != user.id else None,
  }


def overrides_of(user) -> dict:
  """The limits of a person, for admins: for each of PERSON_LIMITS, what they set (`override`), the server's, and what applies"""
  from .settings import setting
  own = user.limits if isinstance(user.limits, dict) else {}
  return {name: {
    "override": name in own,
    "value": own.get(name),
    "default": setting(f'limits.{name}') or None,
    "limit": person_limit(user, name),
  } for name in PERSON_LIMITS}


def checked_overrides(value) -> dict:
  """What admins send as a person's limits: {name: a number >= 1, or null for no limit}. Raises ValueError"""
  if not isinstance(value, dict):
    raise ValueError("limits must be an object: {\"runs_per_person_month\": 5000, \"requests_per_minute\": null}")
  for name, limit in value.items():
    if name not in PERSON_LIMITS:
      raise ValueError(f"{name} isn't a limit set per person: {', '.join(PERSON_LIMITS)}")
    if limit is not None and (not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 10 ** 12):
      raise ValueError(f"{name} must be a number of at least 1, or null for no limit")
  return dict(value)


def projects_in_namespace(namespace: str) -> int:
  from sqlalchemy import func
  from backend.database import db_session
  from .models import Project
  from .input_collections import like_escape
  return db_session.query(func.count(Project.id)).filter(
    (Project.id == namespace) | Project.id.like(like_escape(namespace) + '/%', escape='\\')
  ).scalar() or 0


def namespace_is_full(namespace: str):
  """The limit of projects per namespace if it is reached, else None"""
  from .settings import setting
  limit = setting('limits.projects_per_namespace')
  return limit if limit and projects_in_namespace(namespace) >= limit else None
