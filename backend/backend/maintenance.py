"""
Maintenance: what admins announce, read-only mode, and what we answer when the database is down.
Docs: website/docs/backend-admin/maintenance.mdx.

- **Banners** (banner.* settings): a text on every page of the web app (`/api/v1/config`'s `banner`), and in the
  X-QABoard-Banner header of the API's answers, that `qa` prints once per command. Between banner.starts_at and
  banner.ends_at, when they're set.
- **Read-only mode** (maintenance.read_only, QABOARD_READ_ONLY: the environment wins, and is read without the database,
  which may be what's under maintenance): changes (POST, PUT, PATCH, DELETE) are refused with 503 `read_only` and
  Retry-After, in actor.resolve_actor, except ALLOWED_WHILE_READ_ONLY: signing in and out, admins changing settings
  (to turn it off), what nginx asks before it serves files, and the POSTs that only read. Admins don't write otherwise:
  that's the point. The jobs worker pauses (jobs/worker.py), and fails no run for being silent until runs could
  report again for a while.
- **The database is down**: its connection errors are answered 503 `unavailable` with Retry-After (database_unavailable,
  a Flask error handler), not a 500 with a stack trace; the session is dropped, the next request connects again.

The answers follow the contract shared with nginx (services/nginx/, when the backend itself is down or in
maintenance): {"error": <for people>, "reason": read_only | unavailable | maintenance, "retry_after": <seconds>}, plus
Retry-After; `message` is what admins wrote, if anything. Reasons: qaboard/conventions.py `Reason`.
"""
import datetime
import logging
import time
from typing import Optional

from flask import jsonify

from qaboard.conventions import Reason

logger = logging.getLogger(__name__)

# How long clients wait before trying again, in seconds: `qa` keeps trying for a while when it's at most
# qaboard/http_client.py MAX_RETRY_AFTER (60), the web app polls the health check
READ_ONLY_RETRY_AFTER = 60
UNAVAILABLE_RETRY_AFTER = 30

BANNER_LEVELS = ('info', 'warning', 'danger')

# Changes that work while the server is read-only, by endpoint (the view function's name)
ALLOWED_WHILE_READ_ONLY = {
  # signing in and out, `qa auth login`, CI jobs exchanging their identity, apps refreshing their tokens: else people
  # can't read what needs an account either
  'auth_post', 'logout', 'saml_auth', 'oidc_start', 'oidc_callback', 'device_code', 'device_token', 'token_exchange',
  'oauth_token', 'oauth_revoke',
  # admins turn it off, or change other settings meanwhile (the endpoints check they're admins)
  'admin_update_settings', 'admin_import_setting_from_env',
  # what nginx asks before it serves a file or an image. Uploads' check too: the upload itself is refused
  'authorize_files', 'object_location', 'image_server_object', 'authorize_upload',
  # POSTs that only read or compute (api/auth.py @reads_only marks others; audit_actions.py NOT_AUDITED says why)
  'check_tuning', 'groups', 'get_group', 'get_params', 'list_batches', 'get_rois', 'get_video_diff', 'storage_preview',
  'admin_estimate_job', 'admin_test_provider', 'export_runs', 'gitlab_job', 'github_workflow_run', 'jenkins_build',
  'storage_measure_export',
}
SAFE_METHODS = {'GET', 'HEAD', 'OPTIONS'}


def read_only() -> bool:
  from .settings import setting
  try:
    return bool(setting('maintenance.read_only'))
  except Exception:
    # the settings can't be read: we don't refuse what we can't tell
    logger.warning("Could not tell whether the server is read-only", exc_info=True)
    return False


def read_only_message() -> Optional[str]:
  from .settings import setting
  try:
    return setting('maintenance.read_only_message') or None
  except Exception:
    return None


def read_only_status() -> Optional[dict]:
  """What /api/v1/config says of read-only mode: {"message": ...}, or None when the server isn't read-only"""
  return {"message": read_only_message()} if read_only() else None


def answer(status: int, reason: str, error: str, retry_after: int, message: Optional[str] = None):
  """The JSON answer of the contract with nginx, with Retry-After"""
  body = {"error": error, "reason": reason, "retry_after": retry_after}
  if message:
    body["message"] = message
  response = jsonify(body)
  response.status_code = status
  response.headers['Retry-After'] = str(retry_after)
  return response


def read_only_refusal(method: str, endpoint: Optional[str], view=None):
  """None, or the 503 read_only answer to a change while the server is read-only"""
  if method in SAFE_METHODS or endpoint in ALLOWED_WHILE_READ_ONLY or getattr(view, 'reads_only', False) is True:
    return None
  if not read_only():
    return None
  message = read_only_message()
  error = "QA-Board is read-only for maintenance: changes aren't saved, try again later."
  return answer(503, Reason.READ_ONLY, f"{error} {message}" if message else error, READ_ONLY_RETRY_AFTER, message)


def parse_time(value: str) -> datetime.datetime:
  """An ISO 8601 time, in UTC unless it says otherwise. Raises ValueError with a sentence for people."""
  text = value.strip()
  if text.endswith(('Z', 'z')):
    text = text[:-1] + '+00:00'
  try:
    parsed = datetime.datetime.fromisoformat(text)
  except ValueError:
    raise ValueError("must be a date and time like 2026-12-24T08:00Z")
  return parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime.timezone.utc)


def _time_setting(key: str) -> Optional[datetime.datetime]:
  from .settings import setting
  value = setting(key)
  if not value:
    return None
  try:
    return parse_time(value)
  except ValueError:
    logger.warning("%s isn't a time: ignored", key)
    return None


def banner(now: Optional[datetime.datetime] = None) -> Optional[dict]:
  """
  The banner to show now: {"text", "level", "starts_at", "ends_at"} (times in ISO 8601, UTC, or None), else None.
  The web app hides it at ends_at too: it keeps the config it fetched for a few minutes.
  """
  from .settings import setting
  text = setting('banner.text')
  if not text:
    return None
  now = now or datetime.datetime.now(datetime.timezone.utc)
  starts_at, ends_at = _time_setting('banner.starts_at'), _time_setting('banner.ends_at')
  if (starts_at and now < starts_at) or (ends_at and now >= ends_at):
    return None
  level = setting('banner.level')
  iso = lambda t: t.astimezone(datetime.timezone.utc).isoformat().replace('+00:00', 'Z') if t else None
  return {"text": text, "level": level if level in BANNER_LEVELS else 'info', "starts_at": iso(starts_at), "ends_at": iso(ends_at)}


# The banner, for the header of every answer of the API: read at most every few seconds per process
_header: dict = {"value": None, "read_at": 0.0}
HEADER_CACHE_SECONDS = 5


def banner_header() -> Optional[str]:
  """The banner's text for X-QABoard-Banner (latin-1, like every header), or None"""
  now = time.monotonic()
  if now - _header["read_at"] > HEADER_CACHE_SECONDS:
    try:
      shown = banner()
    except Exception:
      shown = None
    _header.update(value=shown["text"].replace('\n', ' ').encode('latin-1', 'replace').decode('latin-1') if shown else None, read_at=now)
  return _header["value"]


# ---- The database is down
# PostgreSQL's error codes that say the database can't be used now, not that the query is wrong (a server error has
# one; errors of the client's connection have none): connection exceptions (08), operator intervention (57P: shutting
# down, starting up), too many connections
_UNREACHABLE_CODES = ('08', '57P', '53300')
# cannot execute ... in a read-only transaction: e.g. a database switched to read-only, or a standby
_READ_ONLY_TRANSACTION = '25006'


def is_unreachable(error: BaseException) -> bool:
  """Whether a database error means it can't be reached or used now (it's down, restarting, full), not a bug"""
  from sqlalchemy import exc
  if isinstance(error, exc.TimeoutError):
    # no connection left in the pool, all held by requests that wait for the database
    return True
  if not isinstance(error, exc.DBAPIError):
    return False
  if error.connection_invalidated:
    return True
  if not isinstance(error, (exc.OperationalError, exc.InterfaceError)):
    return False
  code = getattr(error.orig, 'pgcode', None)
  if code:
    return code.startswith(_UNREACHABLE_CODES)
  # without a code, the driver's own errors (connection refused, closed...) are its base classes; its subclasses are
  # the server's errors (a query cancelled, a deadlock): not the database being down
  return type(error.orig).__name__ in ('OperationalError', 'InterfaceError')


def is_read_only_transaction(error: BaseException) -> bool:
  from sqlalchemy import exc
  return isinstance(error, exc.DBAPIError) and getattr(error.orig, 'pgcode', None) == _READ_ONLY_TRANSACTION


def _drop_session():
  """
  Ends the request's transaction: the next request checks out another connection (pool_pre_ping), the teardown
  closes the session. Its objects are detached first, as they are: the hooks after the request still read what was
  loaded (e.g. who called, for the logs), and a rollback would expire it, to be read again from a database that's down.
  """
  from backend.database import db_session
  try:
    db_session.expunge_all()
    db_session.rollback()
  except Exception:
    pass


def database_unavailable(error):
  """
  Flask's handler of database errors: 503 `unavailable` when the database can't be reached, 503 `read_only` when it
  only takes reads; the others are what they were (a 500, reported).
  """
  if is_read_only_transaction(error):
    _drop_session()
    logger.warning("The database refused a change: it is read-only")
    message = read_only_message()
    return answer(503, Reason.READ_ONLY, "QA-Board's database is read-only for now: changes aren't saved, try again later.",
                  READ_ONLY_RETRY_AFTER, message)
  if not is_unreachable(error):
    raise error
  _drop_session()
  # the error's text says the database's host and user: in the logs only
  logger.error("The database can't be reached: %s: %s", type(error).__name__, str(error).splitlines()[0] if str(error) else '')
  return answer(503, Reason.UNAVAILABLE, "QA-Board can't reach its database right now: try again in a few moments. If it lasts, tell its admins.",
                UNAVAILABLE_RETRY_AFTER)


def register(app):
  from sqlalchemy import exc
  app.register_error_handler(exc.DBAPIError, database_unavailable)
  app.register_error_handler(exc.TimeoutError, database_unavailable)
