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

Fixed limits, not settings: requests the server sends for people through the webhook proxy (api/integrations.py
proxy_webook, per_minute_refusal).
Storage has its own limits (backend/quotas.py). Requests per client are nginx's (services/nginx/conf.d/qaboard.conf).
"""
import datetime
import logging
import threading

logger = logging.getLogger(__name__)

REASON = 'rate_limited'
DAY_S = 24 * 3600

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


def seconds_to_tomorrow(now=None) -> int:
  now = now or datetime.datetime.now(datetime.timezone.utc)
  tomorrow = (now + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
  return max(1, int((tomorrow - now).total_seconds()))


# What nginx asks before it serves a file, an image or takes an upload, and what clients poll to know the server:
# a page of images is hundreds of them
UNCOUNTED_PATHS = ('/api/v1/files/authorize', '/api/v1/files/object', '/api/v1/admin/authorize', '/api/v1/admin/pgadmin/authorize',
                   '/api/v1/uploads/authorize', '/api/v1/health', '/api/v1/config')


def request_refusal(actor, path: str, address):
  """Counts an API request of who calls. None, or the 429 response when they are over limits.requests_per_minute."""
  from .settings import setting
  limit = setting('limits.requests_per_minute')
  if not limit or path.rstrip('/') in UNCOUNTED_PATHS:
    return None
  user = getattr(actor, 'user', None)
  if user is not None and getattr(actor, 'is_admin', False):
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


def new_run_refusal(project_id: str):
  """Counts a run the project creates. None, or the 429 response when it is over limits.runs_per_day."""
  from .settings import setting
  limit = setting('limits.runs_per_day')
  if not limit:
    return None
  if count('runs', project_id) <= limit:
    return None
  from flask import jsonify
  retry_after = seconds_to_tomorrow()
  response = jsonify({
    "error": f"{project_id} created {limit} runs today, the most this server allows per project and day: new runs are accepted again tomorrow (UTC). Its administrators can raise the limit.",
    "reason": REASON, "limit": limit, "per": "day", "retry_after": retry_after,
  })
  response.headers['Retry-After'] = str(retry_after)
  return response, 429


def projects_in_namespace(namespace: str) -> int:
  from sqlalchemy import func
  from backend import db_session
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
