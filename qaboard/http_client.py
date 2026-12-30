"""
How qa talks to the QA-Board server: one request, tried again when it may work later, and errors that say why.

    from .http_client import request, request_json, download, ResultsError
    answer = request_json(server, f"output/{run_id}/metrics", method='PATCH', json=payload, retries=RETRY_DELAYS)
    download(server, "/s/path/of/run/manifest.outputs.json", file, sha256=expected, retries=RETRY_DELAYS)

- Paths without a leading "/" are API paths, under /api/v1/. Paths with one are the server's own URLs, like the
  `/s/...` of runs' files the API gives (`output_dir_url`).
- The token is the one given, else the one qa is signed in with for that server (`results._token_for`). TLS
  verification follows QABOARD_API_VERIFY (qaboard/site_config.py), proxies the usual environment variables.
- `retries`: how long to wait before each new try, e.g. (1, 4) for 3 tries. Only for what may work later
  (`ResultsError.is_transient`): network errors and timeouts, 408, 429, 500, 502, 503, 504, and the 520-524 of
  cloud load balancers. FINAL_RETRY_DELAYS (about 2 minutes) is for requests whose failure loses results. The server's
  Retry-After is waited for, up to MAX_RETRY_AFTER: a 429 that asks for longer (the server's limits of a day or a
  month, Reason.RATE_LIMITED) isn't transient, its message is for the sender now. None by default: requests that
  aren't idempotent (appending to a log at an offset, creating a run) decide themselves what to do when an answer is lost.
- `outlast_maintenance`: for the requests whose failure loses results (a run's end, its last files). When the server
  says it's in maintenance, read-only or can't reach its database (conventions.MAINTENANCE_REASONS) and asks to wait
  at most MAX_RETRY_AFTER, they keep trying for up to $QA_MAINTENANCE_WAIT minutes (10 by default, MAINTENANCE_WAIT),
  together: the time is the process's, from the first such answer to the next request that works. One line says it.
  The same when they can't connect to a server that answered this process before: it restarts, or the network is cut.
  One that never answered is tried for a few seconds, or for all the `retries` in CI, unless the results are kept in a
  shared storage (worth_trying_to_connect).
- Errors are `ResultsError`: `status` (None when the server didn't answer), `reason` (the server's reason code, for
  programs: qaboard/conventions.py `Reason`), `body` (its JSON answer), and a message for people.
"""
import hashlib
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any
from collections.abc import Callable, Sequence
from urllib.parse import quote

from .conventions import Reason, MAINTENANCE_REASONS
from .site_config import site_config, as_requests_verify


# (connect, read) timeouts: commits with thousands of runs take a while to serialize
REQUEST_TIMEOUT = (30.0, 600.0)
# For files: we connect faster, a slow read is a large file
FILE_TIMEOUT = (10.0, 600.0)
# How long we wait before trying a request again: 3 tries
RETRY_DELAYS = (1.0, 4.0)
# For idempotent requests whose failure loses results (a run's end, its last files): longer than a server's restart
FINAL_RETRY_DELAYS = (1.0, 4.0, 15.0, 30.0, 60.0)
# What may work later: a busy, restarting or overloaded server, or a proxy in front of it (520-524: Cloudflare's)
TRANSIENT_STATUSES = (408, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524)
# answered with one of those statuses, but the same request won't work later
FINAL_REASONS = (Reason.PROXY_MISCONFIGURED,)
# We wait for the server's Retry-After up to this, in seconds: longer, we'd rather fail and say so
MAX_RETRY_AFTER = 60.0
# How long the requests that ask for it (`outlast_maintenance`) keep trying while the server is in maintenance, in
# minutes: long enough for a restart or a short upgrade. QA_MAINTENANCE_WAIT changes it, 0 turns it off
MAINTENANCE_WAIT = 10.0
# Refusals of the token: signing in again, or another token, fixes them
# (backend/backend/actor.py; invalid_token: older servers)
TOKEN_REASONS = ('sign_in_required', 'login_required', 'ingest_token_required', 'missing_scope', 'token_invalid', 'token_expired',
                 'token_idle_expired', 'token_revoked', 'invalid_token')
CHUNK = 1024 * 1024

logger = logging.getLogger(__name__)

Timeout = tuple[float, float]
# A request's body: bytes, a file, or what gives one for each try (a file is closed after)
Body = None | bytes | Any | Callable[[], Any]


class ResultsError(Exception):
  """
  The server didn't do what we asked: unknown project or commit, refused request, network error...
  `status` is its HTTP status when it answered, `reason` why it refused the request (e.g. "missing_role",
  "uploads_disabled": qaboard/conventions.py `Reason`), `body` its JSON answer.
  """
  def __init__(self, message: str, status: int | None = None, reason: str | None = None, body: dict[str, Any] | None = None,
               transient: bool | None = None, retry_after: float | None = None):
    super().__init__(message)
    self.status = status
    self.reason = reason
    # the server's answer to requests it didn't accept, e.g. {"reason": "offset_mismatch", "size": 120}
    self.body: dict[str, Any] = body or {}
    self._transient = transient
    # how long the server asked us to wait before trying again, in seconds
    self.retry_after = retry_after
    # we couldn't connect at all
    self.unreachable = False
    # we couldn't connect to a server that answered this process before: it restarts, or the network is cut
    self.went_away = False

  @property
  def is_transient(self) -> bool:
    """A network error, or a busy or restarting server: the same request may work later"""
    if self._transient is not None:
      return self._transient
    if self.status == 429 and self.retry_after is not None and self.retry_after > MAX_RETRY_AFTER:
      # a limit of the day or the month (Reason.RATE_LIMITED): we'd wait for hours, the sender should know now
      return False
    return self.status is None or self.status in TRANSIENT_STATUSES

  @property
  def is_refusal(self) -> bool:
    """The server refused who we are: no token, an expired one, a missing role..."""
    return self.status in (401, 403)


class DigestMismatch(ResultsError):
  """What we downloaded doesn't have the SHA-256 we expected: the file changed meanwhile? Tried again."""
  def __init__(self, message: str):
    super().__init__(message, transient=True)


def url_for(server: str, path: str) -> str:
  """An API path ("output/1/files/a.txt") or a path on the server ("/s/...") as a URL"""
  server = server.rstrip('/')
  return f"{server}{path}" if path.startswith('/') else f"{server}/api/v1/{path}"


def _retry_after(r) -> float | None:
  value = getattr(r, 'headers', {}).get('Retry-After')
  if not isinstance(value, str) or not value.strip():
    return None
  try:
    return max(0.0, float(value))
  except ValueError:
    pass
  try:
    from email.utils import parsedate_to_datetime
    when = parsedate_to_datetime(value)
    return max(0.0, when.timestamp() - time.time())
  except (TypeError, ValueError, IndexError, OverflowError):
    return None


def error_for(r, server: str, path: str, method: str = 'GET', params: dict[str, Any] | None = None) -> ResultsError:
  """The error for an answer >= 400: the server's sentence when it gave one, its reason, its JSON"""
  from .credentials import refusal
  retry_after = _retry_after(r) if r.status_code in TRANSIENT_STATUSES else None
  refused = refusal(r)
  if refused:
    scope = 'ingest' if method != 'GET' else 'read'
    error = refused['error']
    hint = refused.get('hint') or (f"Sign in with `qa auth login --server {server}`, or set QABOARD_TOKEN to a token with the {scope} scope."
                                   if refused.get('reason') in TOKEN_REASONS else "Ask the project's owners for access.")
    if not refused.get('hint') and refused.get('reason') in TOKEN_REASONS and '`qa auth login`' in error:
      # the server said how to sign in already: once, with the server to sign in to
      error, hint = error.replace('`qa auth login`', f'`qa auth login --server {server}`'), ''
    return ResultsError(f"{error} ({refused.get('reason')}).{f' {hint}' if hint else ''}", status=r.status_code, reason=refused.get('reason') or 'refused',
                        body=_json_dict(r), retry_after=retry_after)
  body = _json_dict(r)
  message = body.get('error') if isinstance(body.get('error'), str) and body.get('error') else _text(r)
  reason = body.get('reason') if isinstance(body.get('reason'), str) and body.get('reason') else None
  where = f"{path}{f' ({params})' if params else ''}"
  # a proxy that doesn't check tokens won't start to: not worth trying again
  final = reason in FINAL_REASONS
  return ResultsError(f"{server} answered {r.status_code} to {where}: {message}", status=r.status_code, reason=reason,
                      body=body or None, transient=False if final else None, retry_after=None if final else retry_after)


def _json_dict(r) -> dict[str, Any]:
  try:
    body = r.json()
  except (ValueError, AttributeError, TypeError):
    return {}
  return body if isinstance(body, dict) else {}


def _text(r) -> str:
  text = getattr(r, 'text', '')
  return text if isinstance(text, str) else str(text)


# The servers that answered this process, whatever they said: when we can't connect to one anymore, it's worth waiting
# for it like for one that says it restarts. Process-wide: reset by qaboard/_testing.py reset_process_state()
_answered: set[str] = set()
# How long between two tries to connect to a server that went away
RECONNECT_DELAY = 10.0


def answered(server: str) -> None:
  _answered.add(server.rstrip('/'))


def answered_before(server: str) -> bool:
  return server.rstrip('/') in _answered


def could_not_connect(e: Exception) -> bool:
  """
  Whether nothing answered there: no server, a wrong port, no network. Not a connection that was cut or a slow
  answer: something is there.
  """
  import requests
  from urllib3.exceptions import ProtocolError
  return (isinstance(e, requests.ConnectionError) and not isinstance(e, requests.ReadTimeout)
          and not (e.args and isinstance(e.args[0], ProtocolError)))


def worth_trying_to_connect(tried: int, kept: bool = False) -> bool:
  """
  After `tried` tries to connect to a server that never answered this process: a few seconds, so that a local run
  doesn't hang when the server is down. In CI, all the request's tries: what isn't sent is lost. Unless it's `kept` in a
  shared storage: a batch's runs would each wait for nothing.
  """
  from .auth import is_ci
  return tried < len(RETRY_DELAYS) or (is_ci() and not kept)


_sessions = threading.local()


def _session(keep_cookies: bool | str = True):
  """
  This thread's requests.Session: connections are reused (the uploader sends from several threads). Not across a fork.
  Without `keep_cookies`, the thread's session that keeps no cookies: for requests made for different people whose
  calls share threads (`qa mcp --http`), so that what the server sets for one isn't sent with another's requests.
  'storage': the thread's session for projects' buckets (put_to_storage): apart from QA-Board's, and without cookies.
  """
  import http.cookiejar
  import requests
  if getattr(_sessions, 'pid', None) != os.getpid():
    _sessions.by_cookies, _sessions.pid = {}, os.getpid()
  session = _sessions.by_cookies.get(keep_cookies)
  if session is None:
    from . import __version__
    session = requests.Session()
    session.headers['User-Agent'] = f"qaboard/{__version__}"
    # we read ids as integers or public ids alike: servers that hide integer ids answer us (conventions.ID_HEADER)
    from .conventions import ID_HEADER
    session.headers[ID_HEADER[0]] = ID_HEADER[1]
    if keep_cookies is not True:
      # cookies of no domain are allowed: none is kept, none is sent
      session.cookies.set_policy(http.cookiejar.DefaultCookiePolicy(allowed_domains=()))
    _sessions.by_cookies[keep_cookies] = session
  return session


def log_response(r, *args, **kwargs) -> None:
  """Logs a request and its answer at debug level: method, URL, status, duration. Never the headers (tokens)"""
  if logger.isEnabledFor(logging.DEBUG):
    from .log_setup import scrub
    elapsed = getattr(r, 'elapsed', None)
    logger.debug("%s %s => %s in %.0fms", getattr(r.request, 'method', '?'), scrub(str(r.url)), r.status_code,
                 elapsed.total_seconds() * 1000 if elapsed is not None else -1)


# for requests that don't go through request(): requests.get(..., hooks=LOG_HOOKS)
LOG_HOOKS = {'response': log_response}


def _once(server: str, path: str, *, method: str, params, json, data: Body, headers: dict[str, str] | None, token: str | None,
          timeout: Timeout, stream: bool, keep_cookies: bool):
  import requests
  from .credentials import may_send_to, say_not_configured, NOT_CONFIGURED
  if not may_send_to(server):
    say_not_configured()
    error = ResultsError(NOT_CONFIGURED, transient=False)
    error.unreachable = True
    raise error
  from .results import _token_for
  token = _token_for(server, token)
  headers = {**(headers or {}), **({'Authorization': f"Bearer {token}"} if token else {})}
  verify = as_requests_verify(site_config('QABOARD_API_VERIFY'))
  body = data() if callable(data) else data
  started = time.monotonic()
  try:
    r = _session(keep_cookies).request(method, url_for(server, path), params=params, json=json, data=body, headers=headers, verify=verify, timeout=timeout, stream=stream)
  except (requests.exceptions.InvalidURL, requests.exceptions.MissingSchema, requests.exceptions.InvalidSchema, requests.exceptions.InvalidHeader) as e:
    _log_failure(method, server, path, started, e)
    # the same again won't work: QABOARD_URL, a header...
    raise ResultsError(f"Could not reach {server}: {e}", transient=False) from e
  except requests.RequestException as e:
    _log_failure(method, server, path, started, e)
    # a certificate we don't trust won't be trusted on the next try either (QABOARD_API_VERIFY). Other TLS errors can pass
    untrusted = isinstance(e, requests.exceptions.SSLError) and 'CERTIFICATE_VERIFY_FAILED' in str(e)
    from .ui import request_problem, verbose
    # requests' own message is long: with --verbose
    error = ResultsError(f"Could not reach QA-Board at {server}: {request_problem(e)}" + (f" ({e})" if verbose() else ''), transient=False if untrusted else None)
    error.unreachable = could_not_connect(e)
    error.went_away = error.unreachable and not untrusted and answered_before(server)
    raise error from e
  finally:
    close = getattr(body, 'close', None)
    if callable(data) and callable(close):
      close()
  log_response(r)
  answered(server)
  # the banner admins set, e.g. an announced maintenance: once per command
  from .auth import print_server_banner
  print_server_banner(r)
  if r.status_code >= 400:
    error = error_for(r, server, path, method, params)
    r.close()
    raise error
  return r


def _log_failure(method: str, server: str, path: str, started: float, error: Exception) -> None:
  if logger.isEnabledFor(logging.DEBUG):
    from .log_setup import scrub
    logger.debug("%s %s failed after %.0fms: %s", method, scrub(url_for(server, path)), (time.monotonic() - started) * 1000, scrub(str(error)))


def maintenance_wait() -> float:
  """How long requests keep trying while the server is in maintenance, in seconds ($QA_MAINTENANCE_WAIT, in minutes)"""
  if _maintenance["interrupted"]:
    return 0.0
  value = os.environ.get('QA_MAINTENANCE_WAIT', '').strip()
  try:
    minutes = float(value) if value else MAINTENANCE_WAIT
  except ValueError:
    logger.warning("QA_MAINTENANCE_WAIT must be a number of minutes: %r, we use %g", value, MAINTENANCE_WAIT)
    minutes = MAINTENANCE_WAIT
  return max(0.0, minutes) * 60


def is_maintenance(error: ResultsError) -> bool:
  """The server is in maintenance, read-only or can't reach its database, and asks to wait a little; or it went away"""
  return error.went_away or (error.reason in MAINTENANCE_REASONS and error.status is not None and error.status >= 500
          and (error.retry_after is None or error.retry_after <= MAX_RETRY_AFTER))


# Since when the server answers it's in maintenance (time.monotonic()), until a request works: the requests that
# outlast maintenance share the time. Process-wide: reset by qaboard/_testing.py reset_process_state()
_maintenance: dict[str, Any] = {"since": None, "said": False, "interrupted": False}
_maintenance_lock = threading.Lock()
# what we tell people the server said
MAINTENANCE_SAYS = {
  Reason.MAINTENANCE: "QA-Board is in maintenance",
  Reason.READ_ONLY: "QA-Board is read-only for maintenance",
  Reason.UNAVAILABLE: "QA-Board can't be reached right now",
}


def _pause(seconds: float, give_up: Callable[[], bool] | None = None) -> None:
  """Sleeps, until `give_up()`: at the interpreter's exit, the threads that upload files are waited for"""
  if give_up is None:
    time.sleep(seconds)
    return
  while seconds > 0 and not give_up():
    time.sleep(min(1.0, seconds))
    seconds -= 1.0


def _wait_for_maintenance(error: ResultsError, give_up: Callable[[], bool] | None = None) -> bool:
  """Waits before trying again while the server is in maintenance: False once it lasted too long"""
  budget = maintenance_wait()
  now = time.monotonic()
  with _maintenance_lock:
    if _maintenance["since"] is None:
      _maintenance["since"] = now
    left = _maintenance["since"] + budget - now
    say = left > 0 and not _maintenance["said"]
    if say:
      _maintenance["said"] = True
  if left <= 0:
    return False
  if say:
    from .ui import warning
    message = error.body.get('message') if isinstance(error.body.get('message'), str) else None
    says = Reason.UNAVAILABLE if error.went_away else error.reason or ''
    warning(f"{MAINTENANCE_SAYS.get(says, 'QA-Board is in maintenance')}{f' ({message})' if message else ''}: "
            f"trying again for up to {budget / 60:g} min...")
  wait = min(left, max(1.0, error.retry_after if error.retry_after is not None else RECONNECT_DELAY if error.went_away else 30.0))
  logger.info("in maintenance (%s), trying again in %.0fs", error.reason, wait)
  _pause(wait, give_up)
  return True


def stop_waiting() -> None:
  """The process was asked to stop (Ctrl+C...): from now on, nothing waits for a server that is away"""
  _maintenance["interrupted"] = True


def _maintenance_over() -> None:
  with _maintenance_lock:
    if _maintenance["since"] is not None:
      _maintenance.update(since=None, said=False)


def _gave_up(error: ResultsError) -> ResultsError:
  """The error, saying how long we tried"""
  minutes = maintenance_wait() / 60
  failed = ResultsError(f"{error} (still after trying for {minutes:g} min: QA_MAINTENANCE_WAIT sets how long)" if minutes else str(error),
                        status=error.status, reason=error.reason, body=error.body, transient=False, retry_after=error.retry_after)
  failed.unreachable, failed.went_away = error.unreachable, error.went_away
  return failed


def retried(attempt: Callable[[], Any], retries: Sequence[float] = (), give_up: Callable[[], bool] | None = None,
            outlast_maintenance: bool = False, kept: bool = False) -> Any:
  """
  `attempt()`, tried again after each delay of `retries` when it raised a transient ResultsError (unless `give_up()`).
  `outlast_maintenance`: also while the server is in maintenance, for up to maintenance_wait() (see the module's doc).
  `kept`: what we send is also in a shared storage (worth_trying_to_connect).
  """
  delays = (*retries, None)
  tried = 0
  while True:
    delay = delays[min(tried, len(delays) - 1)]
    try:
      answer = attempt()
      # the server answers: a later maintenance gets its own time
      _maintenance_over()
      return answer
    except ResultsError as e:
      if outlast_maintenance and is_maintenance(e) and not (give_up is not None and give_up()):
        if _wait_for_maintenance(e, give_up):
          continue
        raise _gave_up(e) from e
      if delay is None or not e.is_transient or (give_up is not None and give_up()):
        raise
      if e.unreachable and not worth_trying_to_connect(tried, kept):
        raise
      if e.retry_after is not None and e.retry_after > MAX_RETRY_AFTER:
        raise
      wait = max(delay, e.retry_after or 0.0)
      logger.info("trying again in %.0fs (%d/%d): %s", wait, tried + 1, len(retries), e)
      _pause(wait, give_up)
      tried += 1


def request(server: str, path: str, *, method: str = 'GET', params: dict[str, Any] | None = None, json: Any = None,
            data: Body = None, headers: dict[str, str] | None = None, token: str | None = None,
            timeout: Timeout | None = None, retries: Sequence[float] = (), give_up: Callable[[], bool] | None = None,
            stream: bool = False, keep_cookies: bool = True, outlast_maintenance: bool = False, kept: bool = False):
  """
  The server's answer (a `requests.Response`, status < 400), else raises ResultsError.
  `data`: a body that isn't JSON, e.g. a file's content. With `retries`, give a callable that gives it for each try.
  `give_up()`: checked before trying again, e.g. another thread learned the server refuses everything.
  `stream`: the caller reads the answer as it comes, and closes it.
  `keep_cookies=False`: the cookies the server sets aren't sent with later requests (see _session).
  `outlast_maintenance`: keeps trying while the server is in maintenance, see the module's doc. `kept`: see retried.
  """
  if retries and data is not None and not callable(data) and not isinstance(data, (bytes, bytearray, str)):
    raise ValueError("A file sent with retries must be given as a callable that opens it: each try reads it again")
  return retried(lambda: _once(server, path, method=method, params=params, json=json, data=data, headers=headers, token=token,
                               timeout=timeout or REQUEST_TIMEOUT, stream=stream, keep_cookies=keep_cookies), retries, give_up,
                 outlast_maintenance=outlast_maintenance, kept=kept)


def request_json(server: str, path: str, **kwargs) -> dict[str, Any]:
  """`request()`, for the API's JSON answers"""
  r = request(server, path, **kwargs)
  try:
    answer = r.json()
  except ValueError as e:
    raise ResultsError(f"Can't understand the answer of {url_for(server, path)}: {_text(r)[:200]}", status=r.status_code, transient=False) from e
  return answer


def file_body(file: Path, size: int) -> Callable[[], Any]:
  """A file of `size` bytes as the body of a request. Small ones as bytes: requests sends an empty file object chunked, without its size"""
  return file.read_bytes if size < CHUNK else lambda: open(file, 'rb')


def put_file(server: str, endpoint: str, path: str, data: Body, *, saved: int | None = None, headers: dict[str, str] | None = None, **kwargs) -> None:
  """
  Sends a file (or what was added to it) to `endpoint`/`path`, a run's or a commit's files. Only the server's answer,
  {"path", "size"}, says that it saved the file (every version that takes files gives it): with a proxy that answers
  for it, 204 or a page, the file would be lost silently. `saved`: the size the file must have there now; by default
  what the request sent (the file may have changed since we looked at it).
  """
  with request(server, f"{endpoint}/{quote(path)}", method='PUT', data=data, headers={'Content-Type': 'application/octet-stream', **(headers or {})}, **kwargs) as r:
    try:
      answer = r.json()
    except ValueError:
      answer = None
    expected = saved if saved is not None else int(r.request.headers.get('Content-Length') or 0)
    if not isinstance(answer, dict) or (answer.get('path'), answer.get('size')) != (path, expected):
      said = f"{r.status_code} {_text(r)[:100]!r}" if _text(r) else f"{r.status_code} without content"
      raise ResultsError(f"QA-Board didn't confirm that it saved the file, {expected} bytes (it answered {said}). A proxy in front of QA-Board may "
                         "have answered in its place, e.g. for its limit on the size of requests: ask QA-Board's administrators.", status=r.status_code, transient=False)


def download(server: str, path: str, file: Path, *, sha256: str | None = None, token: str | None = None,
             timeout: Timeout | None = None, retries: Sequence[float] = ()) -> str:
  """
  Saves what the server serves at `path` (e.g. a run's file, "/s/...") in `file`, as it comes. Returns its SHA-256.
  With `sha256`, a download that doesn't have it raises DigestMismatch, tried again like a network error.
  """
  import requests

  def attempt() -> str:
    digest = hashlib.sha256()
    received = 0
    with request(server, path, token=token, timeout=timeout or FILE_TIMEOUT, stream=True) as r:
      try:
        with open(file, 'wb') as f:
          for chunk in r.iter_content(CHUNK):
            f.write(chunk)
            digest.update(chunk)
            received += len(chunk)
      except requests.RequestException as e:  # the connection was lost while reading
        raise ResultsError(f"Could not download {url_for(server, path)}: {e}") from e
      # all of it: the size the server announced (not of compressed answers: theirs is the compressed size)
      announced = r.headers.get('Content-Length')
      if announced and announced.isdigit() and not r.headers.get('Content-Encoding') and received != int(announced):
        raise DigestMismatch(f"The download of {url_for(server, path)} was cut: {received} of {announced} bytes.")
    if sha256 is not None and digest.hexdigest() != sha256:
      raise DigestMismatch(f"{path} doesn't have the SHA-256 the server listed: it was replaced while we fetched it? Try again.")
    return digest.hexdigest()
  return retried(attempt, retries)


def put_to_storage(url: str, data: Callable[[], Any], headers: dict[str, str], *, timeout: Timeout | None = None,
                   retries: Sequence[float] = (), give_up: Callable[[], bool] | None = None) -> str:
  """
  Sends a file (or a part of one) to the URL the server signed for it in the project's bucket (qaboard/upload.py,
  backend/buckets.py): not QA-Board, so without our token, cookies or session, and never following redirects.
  `data()` opens the file for each try. Returns the ETag the storage answered (parts are completed with them).
  Raises ResultsError (reason `bucket_refused`) with what the storage said.
  """
  import requests
  from urllib.parse import urlsplit
  # the query is the signature: never logged or shown
  where = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"

  def attempt() -> str:
    body = data()
    started = time.monotonic()
    try:
      # this thread's connection to the bucket is reused: runs with thousands of small files don't pay a TLS handshake each
      r = _session('storage').put(url, data=body, headers=headers, timeout=timeout or FILE_TIMEOUT, allow_redirects=False)
    except requests.RequestException as e:
      logger.debug("PUT %s failed after %.0fms: %s", where, (time.monotonic() - started) * 1000, type(e).__name__)
      from .ui import request_problem
      error = ResultsError(f"Could not reach the project's bucket at {where}: {request_problem(e)}. Files go straight from this machine to the bucket: "
                           "its network (and proxy) must allow it.", reason=Reason.BUCKET_REFUSED)
      error.unreachable = isinstance(e, requests.ConnectionError) and not isinstance(e, requests.Timeout)
      raise error from e
    finally:
      close = getattr(body, 'close', None)
      if callable(close):
        close()
    logger.debug("PUT %s -> %s in %.0fms", where, r.status_code, (time.monotonic() - started) * 1000)
    if r.status_code >= 300:
      raise ResultsError(f"The project's bucket ({where}) refused the file: HTTP {r.status_code} {storage_error(r.text, r.status_code)}",
                         status=r.status_code, reason=Reason.BUCKET_REFUSED, retry_after=_retry_after(r))
    if not r.headers.get('ETag'):
      # S3 and the storages like it always answer it for what they saved
      raise ResultsError(f"{where} didn't confirm that it saved the file: HTTP {r.status_code} without an ETag. Maybe a proxy between this machine "
                         "and the project's bucket answered in its place.", status=r.status_code, reason=Reason.BUCKET_REFUSED, transient=False)
    return r.headers['ETag']
  return retried(attempt, retries, give_up)


def download_from_storage(url: str, file: Path, *, sha256: str | None = None, timeout: Timeout | None = None,
                          retries: Sequence[float] = ()) -> str:
  """
  Saves a file from a URL the server signed for it in the project's bucket (a commit's artifacts,
  qaboard/commit_artifacts.py) in `file`. Like put_to_storage: without our token, cookies or session, never following
  redirects. Returns its SHA-256; with `sha256`, a download that doesn't have it raises DigestMismatch, tried again.
  Raises ResultsError (reason `bucket_refused`) with what the storage said.
  """
  import requests
  from urllib.parse import urlsplit
  # the query is the signature: never logged or shown
  where = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"

  def attempt() -> str:
    digest = hashlib.sha256()
    try:
      with _session('storage').get(url, timeout=timeout or FILE_TIMEOUT, allow_redirects=False, stream=True) as r:
        logger.debug("GET %s -> %s", where, r.status_code)
        if r.status_code >= 300:
          raise ResultsError(f"The project's bucket ({where}) didn't give the file: HTTP {r.status_code} {storage_error(r.text)}",
                             status=r.status_code, reason=Reason.BUCKET_REFUSED, retry_after=_retry_after(r))
        with open(file, 'wb') as f:
          for chunk in r.iter_content(CHUNK):
            f.write(chunk)
            digest.update(chunk)
    except requests.RequestException as e:
      from .ui import request_problem
      error = ResultsError(f"Could not reach the project's bucket at {where}: {request_problem(e)}. Files come straight from the bucket to "
                           "this machine: its network (and proxy) must allow it.", reason=Reason.BUCKET_REFUSED)
      error.unreachable = isinstance(e, requests.ConnectionError) and not isinstance(e, requests.Timeout)
      raise error from e
    if sha256 is not None and digest.hexdigest() != sha256:
      raise DigestMismatch(f"{file.name} doesn't have the SHA-256 the server listed: it was replaced while we fetched it? Try again.")
    return digest.hexdigest()
  return retried(attempt, retries)


def storage_error(text: str, status: int | None = None) -> str:
  """What S3's XML errors say: "<Code>: <Message>", with what to do for the ones users can fix"""
  import re
  code = re.search(r'<Code>([^<]*)</Code>', text or '')
  message = re.search(r'<Message>([^<]*)</Message>', text or '')
  if not code:
    if status == 413:
      # storages say EntityTooLarge in XML: an HTML page is a proxy's
      return ("a proxy in front of the bucket doesn't take files this big: tell the project's owners. QA-Board sends up to 100 MB in "
              "one request (nginx: `client_max_body_size 0;`)")
    return (text or '').strip()[:200]
  damaged = "the file changed while it was sent, or was damaged on the way"
  hints = {
    'RequestTimeTooSkewed': "this machine's clock is wrong: set it (NTP)",
    'AccessDenied': "the bucket's credentials or policy changed: tell the project's owners (Admin → Storage → Test)",
    'InvalidAccessKeyId': "the bucket's access key was removed: tell the project's owners (Admin → Storage)",
    'BadDigest': damaged,
    'XAmzContentSHA256Mismatch': damaged,
    'XAmzContentChecksumMismatch': damaged,  # MinIO
    'InvalidDigest': damaged,  # Garage
    'NoSuchUpload': "the upload in parts was dropped meanwhile, e.g. the run started again",
  }
  said = f"{code.group(1)}: {message.group(1)}" if message else code.group(1)
  return f"{said} ({hints[code.group(1)]})" if code.group(1) in hints else said


def credentials_stay_on_host(url, headers):
  """
  A requests session that follows redirects, but doesn't send our token to another host.
  requests only removes the Authorization header, not e.g. GitLab's Private-Token.
  """
  import requests
  class Session(requests.Session):
    def rebuild_auth(self, prepared_request, response):
      super().rebuild_auth(prepared_request, response)
      if self.should_strip_auth(url, prepared_request.url):
        for header in {'Authorization', 'Private-Token', 'Cookie', *headers}:
          prepared_request.headers.pop(header, None)
  session = Session()
  session.hooks['response'].append(LOG_HOOKS['response'])
  return session
