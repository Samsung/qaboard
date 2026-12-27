"""
Signing in to QA-Board servers: `qa auth login|status|logout|token`.

Sign-ins are saved per server in hosts.yaml, and the token sent to a server is chosen by `resolve_token`:
see qaboard/credentials.py.

`qa auth login` uses the OAuth 2.0 device authorization flow (RFC 8628), that works over SSH:
qa shows a code, the user approves it in a browser, anywhere.
"""
import os
import sys
import time
import socket
import datetime
from typing import Any, NamedTuple, NoReturn
from urllib.parse import quote

import click

from .site_config import user_secrets, user_secrets_path  # noqa: F401 (resolve_token reads user_secrets)
from .credentials import ENV_TOKENS, WARNING_SHOWN_ENV, ACCESS_TOKENS_PAGE  # noqa: F401
from .credentials import normalize_url, hosts_path, read_hosts, find_login, saved_logins, write_hosts, save_login, forget_login  # noqa: F401
from .credentials import resolve_token, describe_source, json_body, refusal, fix_for, auth_error_hint  # noqa: F401
from .credentials import describe_body, is_json, describe_network_error, SIGNED_IN_SOURCE
from .credentials import save_admin_login, admin_login, forget_admin_login, ADMIN_TOKEN_SOURCE, CI_TOKEN_SOURCE

# (connect, read) timeouts for the requests `qa auth` sends
timeout = (30, 60)
LOGIN_HINT = "Run `qa auth login`."


# process-wide: reset for tests by qaboard/_testing.py reset_process_state()
_warnings_shown: set[str] = set()

def first_time(message: str) -> bool:
  """
  Whether to print a warning about signing in: once per process. The runs `qa batch` starts
  inherit $QA_AUTH_WARNING_SHOWN once it printed one, and don't repeat them.
  """
  if message in _warnings_shown:
    return False
  if not _warnings_shown and os.environ.get(WARNING_SHOWN_ENV):
    return False
  _warnings_shown.add(message)
  os.environ[WARNING_SHOWN_ENV] = '1'
  return True


def print_server_warning(r):
  """Prints the X-QABoard-Warning header the server sends (e.g. for runs sent without a token), once. And its banner."""
  print_server_banner(r)
  try:
    warning = r.headers.get('X-QABoard-Warning')
  except Exception:
    return
  if not isinstance(warning, str) or not warning.strip() or not first_time(warning.strip()):
    return
  from .ui import warning as print_warning
  print_warning(warning.strip())


def print_server_banner(r):
  """
  Prints the banner admins set (X-QABoard-Banner, backend/backend/maintenance.py), e.g. an announced maintenance:
  once per command, and not again in the runs `qa batch` starts
  """
  try:
    banner = r.headers.get('X-QABoard-Banner')
  except Exception:
    return
  if not isinstance(banner, str) or not banner.strip() or not first_time(f"banner: {banner.strip()}"):
    return
  import re
  from .ui import echo
  # [label](url) links, as the web app shows them
  text = re.sub(r'\[([^\]\n]+)\]\(([^)\s]+)\)', r'\1 (\2)', banner.strip())
  echo(f"QA-Board: {text}", err=True, fg='cyan')


def is_ci() -> bool:
  from .config import is_ci as ci  # read when called: tests patch it
  return bool(ci)


class Server(NamedTuple):
  url: str  # normalized, the key in hosts.yaml
  api_prefix: str
  where: str | None  # what gives the URL: "--server", "$QABOARD_URL", "QABOARD_HOST from the site package"... None for the default

  def described(self) -> str:
    if self.where == '--server':
      return f"{self.url} (from --server)"
    if not self.where:
      return f"{self.url} (the default: QABOARD_URL is not set)"
    return f"{self.url} (from {self.where})"

  def setting(self) -> str:
    """The setting to fix when the URL is wrong."""
    if self.where == '--server':
      return "--server"
    if self.where == SIGNED_IN_SOURCE:
      return "QABOARD_URL"
    return (self.where or 'QABOARD_URL').lstrip('$').split(' ')[0]

  def check_url(self) -> str:
    return "Check --server." if self.where == '--server' else f"Check {self.setting()} or --server."

  def is_url_right(self) -> str:
    return "Is the --server URL right?" if self.where == '--server' else f"Is {self.setting()} right?"

  def login_command(self) -> str:
    return f"qa auth login --server {self.url}" if self.where == '--server' else "qa auth login"


def server_api(server: str | None) -> Server:
  """The server: --server, else the server qa sends results to. Without a scheme, --server prefers a server you signed in to."""
  from . import api
  if not server:
    return Server(normalize_url(api.qaboard_url, api.qaboard_protocol), api.api_prefix, api.qaboard_url_source)
  server = server.strip().rstrip('/')
  if '://' not in server:
    hosts = read_hosts()
    scheme = next((s for s in ('https', 'http') if find_login(hosts, normalize_url(server, s))[1]), api.qaboard_protocol)
    server = f"{scheme}://{server}"
  return Server(normalize_url(server), f"{server}/api/v1", '--server')


def request(method: str, url: str, token: str | None = None, headers: dict[str, str] | None = None, **kwargs):
  import requests
  from .api import api_verify
  from .http_client import LOG_HOOKS
  headers = {'Accept': 'application/json', **(headers or {})}
  if token:
    headers['Authorization'] = f"Bearer {token}"
  r = requests.request(method, url, headers=headers, verify=api_verify, timeout=timeout, hooks=LOG_HOOKS, **kwargs)
  print_server_warning(r)
  return r


def describe_failure(r) -> str:
  return f"{r.status_code}: {describe_body(r)}"


class AuthError(Exception):
  def __init__(self, message: str, refused: dict[str, Any] | None = None):
    super().__init__(message)
    self.refused = refused


def fetch_me(server: Server, token: str) -> dict[str, Any]:
  """GET /user/me/ with a token. Raises AuthError with a sentence for people if it can't tell who the token is."""
  import requests
  url = f"{server.api_prefix}/user/me/"
  try:
    r = request('GET', url, token)
  except requests.RequestException as e:
    raise AuthError(f"Could not reach QA-Board at {server.url} ({describe_network_error(e)}). {server.check_url()}")
  refused = refusal(r)
  if refused:
    raise AuthError(refused['error'], refused)
  wrong_url = server.is_url_right()
  if r.status_code >= 500:
    raise AuthError(f"Could not check the token: {url} answered {r.status_code} ({describe_body(r) or 'an empty body'}). QA-Board may be down: try again later.")
  if not is_json(r):
    raise AuthError(f"Could not check the token: {url} answered {r.status_code} ({describe_body(r) or 'an empty body'}), not QA-Board's API. {wrong_url}")
  if not r.ok:
    hint = f" {wrong_url}" if r.status_code in (404, 405) else ''
    raise AuthError(f"Could not check the token: {url} answered {describe_failure(r)}.{hint}")
  me = json_body(r)
  if 'is_authenticated' not in me:
    raise AuthError(f"Could not check the token: {url} didn't answer like QA-Board. {wrong_url}")
  # older servers answer 200 even when they ignore the token
  if not me.get('is_authenticated') or not me.get('user_name'):
    raise AuthError("QA-Board did not accept the token.")
  return me


def fail(message: str, code: int = 1, hint=None) -> NoReturn:
  """`error: message`, then `hint: ...`, and exits with `code`."""
  from .ui import error
  error(message, hint=hint)
  raise click.exceptions.Exit(code)


def warn_env_token(message: str):
  for name in ENV_TOKENS:
    if os.environ.get(name, '').strip():
      from .ui import warning
      warning(f"${name} is set: {message}")
      return


def can_open_browser() -> bool:
  """Whether a browser would show up in front of the user: not over SSH, and on Linux only with a display."""
  if any(os.environ.get(v) for v in ('SSH_CONNECTION', 'SSH_CLIENT', 'SSH_TTY')):
    return False
  if sys.platform == 'darwin' or os.name == 'nt':
    return True
  return bool(os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'))


# what `qa auth login` asks for, and what --scope adds
DEFAULT_SCOPES = ('read', 'ingest', 'act')
EXTRA_SCOPES = ('admin',)
# Codes expire after 15 minutes: signing up and confirming an email can take longer. qa waits with new codes, up to an hour.
DEVICE_CODES = 4


def device_flow(server: Server, open_browser: bool, scopes: tuple[str, ...] = ()) -> dict[str, Any]:
  """
  The OAuth 2.0 device authorization flow (RFC 8628): returns the server's
  {access_token, token_id, user_name, scopes, expires_at...} once the user approved the sign-in in a browser.
  `scopes`: more than the default ones, e.g. ("admin",).
  When a code expires, qa shows a new one (DEVICE_CODES in all): the browser's page says to type it.
  """
  for attempt in range(DEVICE_CODES):
    approved = wait_for_approval(server, open_browser=open_browser and attempt == 0, renewed=attempt > 0, scopes=scopes)
    if approved is not None:
      return approved
  fail(f"The code expired before the sign-in was approved. Run `qa auth login{' --scope admin' if 'admin' in scopes else ''}` again.")


def wait_for_approval(server: Server, open_browser: bool, renewed: bool = False, scopes: tuple[str, ...] = ()) -> dict[str, Any] | None:
  """One code: the approved sign-in, or None if the code expired"""
  import requests
  hostname = socket.gethostname()
  url = f"{server.api_prefix}/auth/device/code"
  body: dict[str, Any] = {"client_name": f"qa CLI on {hostname}", "hostname": hostname}
  if scopes:
    body["scopes"] = [*DEFAULT_SCOPES, *scopes]
  try:
    r = request('POST', url, json=body)
  except requests.RequestException as e:
    fail(f"Could not reach QA-Board at {server.url} ({describe_network_error(e)}). {server.check_url()}")
  if r.status_code in (404, 405):
    fail(f"{url} answered {r.status_code}: this QA-Board server doesn't support `qa auth login` yet (it needs to be upgraded), or {server.setting()} is wrong.\n"
         "If you have a token, use: echo \"$TOKEN\" | qa auth login --with-token")
  code = json_body(r)
  if not r.ok or not all(code.get(k) for k in ('device_code', 'user_code', 'verification_uri')):
    fail(f"Could not start the sign-in: {url} answered {describe_failure(r)}")
  interval = float(code.get('interval') or 5)
  deadline = time.monotonic() + float(code.get('expires_in') or 900)
  complete_uri = code.get('verification_uri_complete')

  click.echo(err=True)
  if renewed:
    click.secho("The code expired before the sign-in was approved. Here is a new one: type it in the browser's page.", err=True)
  if 'admin' in scopes:
    click.secho("This sign-in asks for the \"admin\" scope: an admin of the server must approve it.", fg='yellow', err=True)
  click.secho(f"Your one-time code: {code['user_code']}", bold=True, err=True)
  click.echo(f"To sign in, open {code['verification_uri']} and enter the code", err=True)
  if complete_uri:
    click.echo(f"or open: {complete_uri}", err=True)
  click.echo(err=True)
  if open_browser and can_open_browser():
    import webbrowser
    try:
      if webbrowser.open(complete_uri or code['verification_uri']):
        click.echo("Opened your browser.", err=True)
    except Exception:
      pass
  click.secho("Waiting for you to approve the sign-in (Ctrl-C to cancel)...", dim=True, err=True)

  url = f"{server.api_prefix}/auth/device/token"
  while True:
    time.sleep(interval)
    if time.monotonic() > deadline:
      return None
    try:
      r = request('POST', url, json={"device_code": code['device_code']})
    except requests.RequestException as e:
      # e.g. a network blip, or the server restarting: we keep trying until the code expires
      from .ui import warning
      warning(f"Could not reach QA-Board ({describe_network_error(e)}), trying again...")
      continue
    if r.status_code >= 500:
      continue
    body = json_body(r)
    if r.ok and body.get('access_token'):
      return body
    error = body.get('error')
    if error == 'authorization_pending':
      continue
    if error == 'slow_down':
      interval += 5
      continue
    if error == 'access_denied':
      fail("The sign-in was denied in the browser.")
    if error == 'expired_token':
      return None
    fail(f"The sign-in failed: {url} answered {describe_failure(r)}")


def api_token(server_url: str) -> tuple[str | None, str | None]:
  """
  The token of `qa api`: $QABOARD_TOKEN (or the CI job's) when set, else the admin sign-in when there is one, else
  the sign-in. (token, where it comes from)
  """
  token, source = resolve_token(server_url)
  if source in (*ENV_TOKENS, CI_TOKEN_SOURCE):
    return token, source
  admin = admin_login(server_url)
  if admin:
    return str(admin['token']).strip(), ADMIN_TOKEN_SOURCE
  return token, source


def read_token_from_stdin() -> str:
  if sys.stdin.isatty():
    token = click.prompt("Paste your token", hide_input=True, err=True)
  else:
    token = sys.stdin.read()
  token = token.strip()
  if not token:
    fail("No token was given on stdin. Usage: echo \"$TOKEN\" | qa auth login --with-token")
  if any(c.isspace() for c in token):
    fail("The token can't have spaces or several lines: expected something like qab_pat_...")
  return token


def revoke(server: Server, login: dict[str, Any], quiet: bool = False) -> bool:
  """Revokes a saved token on the server (DELETE /user/tokens/<id>, with the token itself). Returns whether it's revoked."""
  import requests
  token, token_id = login.get('token'), login.get('token_id')
  yourself = f"Revoke it in {ACCESS_TOKENS_PAGE}."
  def warn(message):
    if not quiet:
      from .ui import warning
      warning(message, hint=yourself)
  if not token or token_id is None:
    warn("qa doesn't know the token's id, it could not revoke it.")
    return False
  def delete(ref):
    return request('DELETE', f"{server.api_prefix}/user/tokens/{quote(str(ref), safe='')}", str(token))
  try:
    # its public id, when the server gave one; a server rolled back to a version without public ids knows its integer id only
    public_id = login.get('token_public_id')
    r = delete(public_id) if public_id else None
    if r is None or r.status_code == 404:
      r = delete(token_id)
  except requests.RequestException as e:
    warn(f"Could not revoke the token on the server ({describe_network_error(e)}).")
    return False
  if r.ok:
    if not quiet:
      click.echo("Revoked the token on the server.", err=True)
    return True
  refused = refusal(r)
  if refused and refused['reason'].startswith('token_'):
    if not quiet:
      click.echo(f"The token could already not be used: {refused['error']}", err=True)
    return True
  warn(f"Could not revoke the token on the server ({describe_failure(r)}).")
  return False


server_option = click.option('--server', help="The QA-Board server, e.g. https://qa.example. By default, the server qa sends results to.")


@click.group()
def auth():
  """
  Sign in to QA-Board, so that runs you send are signed as yours.

  \b
  Examples:
    qa auth login
    qa auth login --server https://qaboard.example.com
    qa auth login --scope admin    # for `qa api` on the admin API, for a day
    echo "$TOKEN" | qa auth login --with-token
    qa auth status
    curl -H "Authorization: Bearer $(qa auth token)" ...

  In CI, set QABOARD_TOKEN instead.
  """
  pass


@auth.command()
@click.argument('server_url', metavar='[SERVER]', required=False)
@server_option
@click.option('--with-token', is_flag=True, help="Read a token from stdin instead of signing in with a browser, e.g. `echo \"$TOKEN\" | qa auth login --with-token`.")
@click.option('--no-browser', is_flag=True, help="Don't try to open a browser, only print where to sign in.")
@click.option('--scope', 'scopes', multiple=True, type=click.Choice(EXTRA_SCOPES),
              help="Also ask for this scope. `admin`: the admin API, for `qa api` (admins approve it). Saved next to your "
                   "sign-in, not instead of it, and it expires after a day (the server's tokens.cli_admin_lifetime_hours).")
def login(server_url, server, with_token, no_browser, scopes):
  """
  Sign in with a browser (it can be on another computer), and save a token for the server: SERVER (like --server),
  e.g. `qa auth login https://qa.example`, else the server qa sends results to.
  """
  if server_url and server and server_url.strip().rstrip('/') != server.strip().rstrip('/'):
    raise click.UsageError(f"Two servers: {server_url} and --server {server}. Give one.")
  srv = server_api(server_url or server)
  scopes = tuple(dict.fromkeys(scopes))
  if not with_token and is_ci():
    fail("qa auth login needs a browser.", hint=f"In CI, set QABOARD_TOKEN ({ACCESS_TOKENS_PAGE}).")
  if 'admin' in scopes:
    return login_admin(srv, with_token, no_browser)
  _, previous = find_login(read_hosts(), srv.url)
  try:
    token_id, token_public_id = None, None
    if with_token:
      token = read_token_from_stdin()
    else:
      approved = device_flow(srv, open_browser=not no_browser)
      token, token_id, token_public_id = approved['access_token'], approved.get('token_id'), approved.get('token_public_id')
    try:
      me = fetch_me(srv, token)
    except AuthError as e:
      if not e.refused:
        fail(str(e))
      if not with_token:
        fail(f"Could not check the new token: {e}")
      fix = f"Create a new token in {ACCESS_TOKENS_PAGE}." if e.refused['reason'].startswith('token_') else fix_for(e.refused)
      fail(f"The token was not accepted: {e}", hint=fix)
  except KeyboardInterrupt:
    click.echo("\nThe sign-in was cancelled.", err=True)
    raise click.exceptions.Exit(130)
  token_info = me.get('token')
  if not isinstance(token_info, dict):
    token_info = {}
  token_id = token_info.get('id', token_id)
  token_public_id = token_info.get('public_id') or token_public_id
  try:
    save_login(srv.url, user=me['user_name'], token=token, token_id=token_id, token_public_id=token_public_id,
               minted_by='with-token' if with_token else 'device')
  except OSError as e:
    fail(f"Could not save the sign-in in {hosts_path()}: {e}")
  from .ui import success
  success(f"Signed in to {srv.url} as {me['user_name']}.")
  click.secho(f"The token is saved in {hosts_path()}", dim=True, err=True)
  # the token of the previous `qa auth login` is not needed anymore (best effort)
  if previous and previous.get('minted_by') == 'device' and previous.get('token') != token and previous.get('token_id') != token_id:
    if revoke(srv, previous, quiet=True):
      click.secho("Revoked the token of your previous sign-in.", dim=True, err=True)
  warn_env_token("qa uses it instead of this sign-in. Unset it to use this sign-in.")


def login_admin(srv: Server, with_token: bool, no_browser: bool):
  """`qa auth login --scope admin`: a token for `qa api`, kept next to the sign-in (save_admin_login)."""
  previous = admin_login(srv.url)
  try:
    if with_token:
      token, token_id, expires_at, token_public_id = read_token_from_stdin(), None, None, None
    else:
      approved = device_flow(srv, open_browser=not no_browser, scopes=('admin',))
      token, token_id, expires_at = approved['access_token'], approved.get('token_id'), approved.get('expires_at')
      token_public_id = approved.get('token_public_id')
      if 'admin' not in (approved.get('scopes') or []):
        # servers from before scoped sign-ins ignore what we ask
        revoke(srv, {"token": token, "token_id": token_id, "token_public_id": token_public_id}, quiet=True)
        fail("This server doesn't give the \"admin\" scope to `qa auth login` (it needs to be upgraded).",
             hint=f"Create a token with the \"admin\" scope in {ACCESS_TOKENS_PAGE}, then: echo \"$TOKEN\" | qa auth login --with-token --scope admin")
    try:
      me = fetch_me(srv, token)
    except AuthError as e:
      fail(f"The token was not accepted: {e}", hint=fix_for(e.refused) if e.refused else None)
  except KeyboardInterrupt:
    click.echo("\nThe sign-in was cancelled.", err=True)
    raise click.exceptions.Exit(130)
  token_info: dict[str, Any] = me['token'] if isinstance(me.get('token'), dict) else {}
  if with_token and 'admin' not in (token_info.get('scopes') or []):
    fail("This token doesn't have the \"admin\" scope.", hint=f"Create one with it in {ACCESS_TOKENS_PAGE} (admins only).")
  try:
    save_admin_login(srv.url, user=me['user_name'], token=token, token_id=token_info.get('id', token_id),
                     token_public_id=token_info.get('public_id') or token_public_id,
                     expires_at=token_info.get('expires_at', expires_at), minted_by='with-token' if with_token else 'device')
  except OSError as e:
    fail(f"Could not save the sign-in in {hosts_path()}: {e}")
  from .ui import success
  until = f", until {format_time(token_info.get('expires_at') or expires_at)}" if (token_info.get('expires_at') or expires_at) else ''
  success(f"Signed in to {srv.url} as {me['user_name']}, with the \"admin\" scope{until}.")
  click.secho(f"`qa api` uses it; other commands keep using your sign-in. `qa auth logout --admin` revokes it. Saved in {hosts_path()}", dim=True, err=True)
  if previous and previous.get('minted_by') == 'device' and previous.get('token') != token:
    revoke(srv, previous, quiet=True)
  warn_env_token("qa uses it instead, `qa api` too. Unset it to use this sign-in.")


def parse_time(value: Any) -> datetime.datetime | None:
  if not isinstance(value, str) or not value:
    return None
  try:
    parsed = datetime.datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
  except ValueError:
    return None
  return parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime.UTC)


def format_time(value: Any) -> str:
  """An ISO date as YYYY-MM-DD HH:MM in local time."""
  parsed = parse_time(value)
  return parsed.astimezone().strftime('%Y-%m-%d %H:%M') if parsed else str(value)


def time_ago(when: datetime.datetime, now: datetime.datetime | None = None) -> str:
  seconds = ((now or datetime.datetime.now(datetime.UTC)) - when).total_seconds()
  def plural(n, unit):
    return f"{n} {unit}{'s' if n != 1 else ''} ago"
  if seconds < 60:
    return "just now"
  if seconds < 3600:
    return plural(int(seconds // 60), 'minute')
  if seconds < 2 * 86400:
    return plural(int(seconds // 3600), 'hour')
  return plural(int(seconds // 86400), 'day')


def describe_expiry(token_info: dict[str, Any]) -> str:
  """e.g. "2026-12-01 10:00", "after 180 days without use (last used 2 hours ago)", or "never"."""
  parts = []
  if token_info.get('expires_at'):
    parts.append(format_time(token_info['expires_at']))
  idle_days = token_info.get('idle_expiry_days')
  if isinstance(idle_days, int) and not isinstance(idle_days, bool) and idle_days > 0:
    last_used = parse_time(token_info.get('last_used_at'))
    used = f"last used {time_ago(last_used)}" if last_used else "not used yet"
    parts.append(f"after {idle_days} day{'s' if idle_days != 1 else ''} without use ({used})")
  return ', or '.join(parts) or 'never'


# what `qa auth status --json` says of the token, as the server describes it
TOKEN_FIELDS = ('name', 'prefix', 'scopes', 'projects', 'expires_at', 'idle_expiry_days', 'last_used_at')


def admin_status(srv: Server) -> dict[str, Any] | None:
  """The saved sign-in of `qa auth login --scope admin`, if any: {user, expires_at, expired}"""
  _, login_ = find_login(read_hosts(), srv.url)
  saved = (login_ or {}).get('admin')
  if not isinstance(saved, dict) or not saved.get('token'):
    return None
  return {"user": saved.get('user'), "expires_at": saved.get('expires_at'), "expired": admin_login(srv.url) is None}


def status_json(srv: Server, token: str | None, source: str | None) -> dict[str, Any]:
  """`qa auth status --json`, documented in website/docs/using-the-qa-cli.mdx"""
  data: dict[str, Any] = {
    "server": srv.url,
    "server_from": srv.where,
    "signed_in": False,
    "token_from": source if token else None,
    "user": None,
    "token": None,
    "error": None,
    "reason": None,
    "fix": None,
    "other_logins": [{"server": url, "user": login_.get('user')} for url, login_ in saved_logins() if url != srv.url],
    "admin": admin_status(srv),
  }
  if not token:
    data.update(error=f"Not signed in to {srv.url}.", fix=f"Run `{srv.login_command()}`.")
    return data
  try:
    me = fetch_me(srv, token)
  except AuthError as e:
    data['error'] = str(e)
    if e.refused:
      data.update(reason=e.refused.get('reason'), fix=fix_for(e.refused, source, ci=is_ci()))
    return data
  token_info = me.get('token')
  data.update(
    signed_in=True,
    user={"user_name": me['user_name'], "full_name": me.get('full_name')},
    token={k: token_info.get(k) for k in TOKEN_FIELDS} if isinstance(token_info, dict) else None,
  )
  return data


@auth.command()
@server_option
@click.option('--json', 'as_json', is_flag=True, help="Print as JSON: server, server_from, signed_in, token_from, user, token, error, reason, fix, other_logins, admin. Exits with 1 if you are not signed in.")
def status(server, as_json):
  """Show who you are signed in as, and the token qa uses. Exits with 1 if you are not signed in."""
  srv = server_api(server)
  token, source = resolve_token(srv.url)
  if as_json:
    from .json_output import stdout_to_stderr, print_json
    with stdout_to_stderr():
      data = status_json(srv, token, source)
    print_json(data)
    raise click.exceptions.Exit(0 if data['signed_in'] else 1)
  click.echo(f"QA-Board server: {srv.described()}")
  from .credentials import may_send_to
  if not may_send_to(srv.url):
    click.echo("  qa sends nothing to it: you didn't configure it (QABOARD_URL) or sign in to it.")
  if not token:
    hints = [f"Run `{srv.login_command()}`."]
    admin = admin_status(srv)
    if admin and not admin['expired']:
      hints.append(f"You have an \"admin\" sign-in, that only `qa api` uses ({admin.get('user') or '?'}, until {format_time(admin['expires_at'])}).")
    others = [(url, login_) for url, login_ in saved_logins() if url != srv.url]
    if others:
      hints.append('\n'.join([
        "You are signed in to other servers:",
        *(f"  {url} as {login_.get('user') or '?'}" for url, login_ in others),
        "To use one, set QABOARD_URL to it, or add e.g. --server " + others[0][0],
      ]))
    fail(f"Not signed in to {srv.url}.", hint=hints)
  click.echo(f"  Token from: {describe_source(source)}")
  try:
    me = fetch_me(srv, token)
  except AuthError as e:
    if not e.refused:
      fail(str(e))
    fail(f"The token was not accepted: {e}", hint=fix_for(e.refused, source, ci=is_ci()))
  full_name = f" ({me['full_name']})" if me.get('full_name') else ''
  click.echo(f"  Signed in as: {me['user_name']}{full_name}")
  token_info = me.get('token')
  if isinstance(token_info, dict):
    prefix = f" ({token_info['prefix']}...)" if token_info.get('prefix') else ''
    click.echo(f"  Token: {token_info.get('name') or 'unnamed'}{prefix}")
    click.echo(f"  Scopes: {', '.join(token_info.get('scopes') or []) or 'none'}")
    if token_info.get('projects'):
      click.echo(f"  Projects: {', '.join(token_info['projects'])}")
    click.echo(f"  Expires: {describe_expiry(token_info)}")
  else:
    click.echo("  Token details: not available from this server (it may be an older version)")
  admin = admin_status(srv)
  if admin:
    state = "expired" if admin['expired'] else f"until {format_time(admin['expires_at'])}" if admin.get('expires_at') else "no expiry date"
    click.echo(f"  Admin sign-in (`qa api`): {admin.get('user') or '?'}, {state}")
  _, login_ = find_login(read_hosts(), srv.url)
  if login_ and login_.get('token') and source != 'hosts.yaml':
    click.secho(f"  Your sign-in in {hosts_path()} is not used, since a token comes from {describe_source(source)}.", fg='yellow')
  if source == 'secrets.yaml':
    click.secho(f"  Older way: run `qa auth login`, then remove QA_TOKEN from {user_secrets_path}.", fg='yellow')


@auth.command()
@server_option
@click.option('--revoke', 'force_revoke', is_flag=True, help="Also revoke a token you gave with --with-token. By default, qa only revokes the tokens `qa auth login` created.")
@click.option('--admin', 'only_admin', is_flag=True, help="Only forget (and revoke) the token of `qa auth login --scope admin`, keep your sign-in.")
def logout(server, force_revoke, only_admin):
  """Forget the token saved for the server, and revoke it if `qa auth login` created it."""
  srv = server_api(server)
  _, saved = find_login(read_hosts(), srv.url)
  admin = (saved or {}).get('admin')
  if isinstance(admin, dict) and admin.get('token'):
    if admin.get('minted_by') == 'device' or force_revoke:
      revoke(srv, admin, quiet=only_admin is False)
    try:
      forget_admin_login(srv.url)
    except OSError as e:
      fail(f"Could not remove the sign-in from {hosts_path()}: {e}")
    if only_admin:
      from .ui import success
      success(f"Forgot the \"admin\" sign-in for {srv.url}.")
      return
    _, saved = find_login(read_hosts(), srv.url)
  elif only_admin:
    fail(f"No \"admin\" sign-in for {srv.url}.")
  if not saved:
    token, source = resolve_token(srv.url)
    if source in ENV_TOKENS:
      fail(f"The token comes from ${source}: `qa auth logout` can't remove it. Unset it (and revoke the token in {ACCESS_TOKENS_PAGE} if needed).")
    if source == 'secrets.yaml':
      fail(f"The token comes from {user_secrets_path}: remove QA_TOKEN from it (and revoke the token in {ACCESS_TOKENS_PAGE} if needed).")
    fail(f"Not signed in to {srv.url}.")

  # older hosts.yaml don't say who created the token: it may be used elsewhere, we keep it
  created_by_qa = saved.get('minted_by') == 'device'
  if created_by_qa or force_revoke:
    revoke(srv, saved)
  try:
    forget_login(srv.url)
  except OSError as e:
    fail(f"Could not remove the sign-in from {hosts_path()}: {e}")
  if not (created_by_qa or force_revoke):
    click.echo(f"Forgot the token. It still works: revoke it in {ACCESS_TOKENS_PAGE} if you no longer need it.", err=True)
  from .ui import success
  success(f"Signed out of {srv.url}.")
  warn_env_token("qa keeps using it.")


@auth.command()
@server_option
@click.option('--admin', 'use_admin', is_flag=True, help="The token `qa api` uses: of `qa auth login --scope admin`, if any.")
def token(server, use_admin):
  """
  Print the token qa uses for the server, for scripts.

  For instance: curl -H "Authorization: Bearer $(qa auth token)" ...
  """
  srv = server_api(server)
  token, _ = api_token(srv.url) if use_admin else resolve_token(srv.url)
  if not token:
    fail(f"Not signed in to {srv.url}.", hint=f"Run `{srv.login_command()}`.")
  click.echo(token)
