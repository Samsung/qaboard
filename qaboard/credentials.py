"""
Where qa finds QA-Board servers and the tokens it sends them, without the CLI (see qaboard/auth.py for `qa auth`).

Sign-ins are saved per server, not per project, in hosts.yaml in the user's config directory
(~/.config/qaboard, $XDG_CONFIG_HOME/qaboard, %APPDATA%\\qaboard on Windows), with mode 0600:
    https://qa.example:
      user: alice
      token: qab_pat_...
      token_id: 12
      minted_by: device       # `qa auth login` created the token (else: with-token, a token the user gave)
      created_at: '2026-10-20T08:00:00+00:00'

Requests to a server use the first token found (see `resolve_token`):
    $QABOARD_TOKEN > $QA_TOKEN (alias) > the CI job's OIDC ID token, exchanged > hosts.yaml's sign-in for the server
    > QA_TOKEN in ~/.qaboard/secrets.yaml (legacy, only for the default server)

qa never sends anything to a server you didn't configure or sign in to: when no setting gives the server and DEFAULT_SERVER
isn't on this machine, every request to it waits for explicit auth (`fallback_credential`), see `check_destination`.

CI without stored secrets: GitHub Actions (with `permissions: id-token: write`) and GitLab CI (with `id_tokens:
QABOARD_ID_TOKEN`) give jobs an ID token. qa exchanges it once for a short-lived token of the service account that
trusts the job ($QABOARD_SERVICE_ACCOUNT picks one when several do), and puts it in $QABOARD_TOKEN for the qa
processes it starts (backend/ci_trust.py on the server).
"""
import os
import re
import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .http_client import LOG_HOOKS
from .site_config import site_config, secrets, user_secrets, user_secrets_path, user_config_dir, _load_secrets, _site_defaults

ENV_TOKENS = ('QABOARD_TOKEN', 'QA_TOKEN')
# GitLab CI: `id_tokens: {QABOARD_ID_TOKEN: {aud: <server URL>}}`
ID_TOKEN_ENV = 'QABOARD_ID_TOKEN'
# Set once an exchange failed, so that the qa processes it starts don't try again (and repeat the warning)
EXCHANGE_FAILED_ENV = 'QA_CI_TOKEN_EXCHANGE_FAILED'
CI_TOKEN_SOURCE = 'ci-id-token'
# Set once qa printed a warning about signing in, so that the runs `qa batch` starts don't repeat it
WARNING_SHOWN_ENV = 'QA_AUTH_WARNING_SHOWN'
# The server when nothing says which (default_server). Requests to it need explicit auth unless it's local (may_send_to)
DEFAULT_SERVER = 'http://localhost:5151'
# what gives the server when no setting does, but you signed in to one server only (default_server)
SIGNED_IN_SOURCE = 'your only sign-in (qa auth login)'
# Legacy Windows consoles and log files may not have "→"
ACCESS_TOKENS_PAGE = "Settings > Access tokens" if os.name == 'nt' else "Settings → Access tokens"


def normalize_url(url: str, default_scheme: str = 'http') -> str:
  """A server's URL as a key in hosts.yaml: scheme://host[:port], lowercase, without default ports, paths or trailing slashes."""
  url = url.strip()
  if '://' not in url:
    url = f"{default_scheme}://{url}"
  parts = urlsplit(url)
  scheme, host = parts.scheme.lower(), (parts.hostname or '').lower()
  if not host:
    raise ValueError(f"Not a server URL: {url}")
  if ':' in host: # IPv6
    host = f"[{host}]"
  port = parts.port # raises ValueError if it's not a number
  default_port = {'http': 80, 'https': 443}.get(scheme)
  return f"{scheme}://{host}{f':{port}' if port and port != default_port else ''}"


def same_server(a: str | None, b: str | None) -> bool:
  try:
    return bool(a and b) and normalize_url(str(a)) == normalize_url(str(b))
  except ValueError:
    return False


def setting_source(key: str) -> str:
  """Where a setting read with site_config comes from, for people."""
  if os.environ.get(key) is not None:
    return f"${key}"
  if key in secrets:
    return f"{key} in your secrets"
  if key in _site_defaults:
    return f"{key} from the site package"
  return key


def configured_server() -> tuple[str, str] | None:
  """The server a setting gives (QABOARD_HOSTNAME and QABOARD_PORT, QABOARD_HOST, QABOARD_URL), and which setting, else None."""
  protocol = site_config('QABOARD_PROTOCOL', 'http')
  hostname, port, host = site_config('QABOARD_HOSTNAME'), site_config('QABOARD_PORT'), site_config('QABOARD_HOST')
  if hostname and port:
    return f"{protocol}://{hostname}:{port}", f"{setting_source('QABOARD_HOSTNAME')} and {setting_source('QABOARD_PORT')}"
  if host:
    return f"{protocol}://{host}", setting_source('QABOARD_HOST')
  url = site_config('QABOARD_URL')
  if url:
    return url, setting_source('QABOARD_URL')
  return None


def _saved_logins() -> list[tuple[str, dict[str, Any]]]:
  try:
    return saved_logins()
  except Exception:
    return []


def default_server() -> tuple[str, str | None]:
  """
  The URL of the server qa sends results to, and which setting gives it, e.g. "$QABOARD_URL",
  "QABOARD_HOST from the site package"... None when nothing does and qa uses DEFAULT_SERVER.
  """
  configured = configured_server()
  if configured:
    return configured
  # `qa auth login --server X` says which server people use: without a setting, the only one they signed in to
  logins = _saved_logins()
  if len(logins) == 1:
    return logins[0][0], SIGNED_IN_SOURCE
  return DEFAULT_SERVER, None


def is_local(url: str | None) -> bool:
  """Whether a server's URL is on this machine: localhost, 127.0.0.1 or ::1."""
  try:
    return bool(url) and urlsplit(normalize_url(str(url))).hostname in ('localhost', '127.0.0.1', '::1')
  except ValueError:
    return False


def ci_exchange_requested() -> bool:
  """
  Whether the CI job asked for a QA-Board token for its ID token: GitLab's `id_tokens: {QABOARD_ID_TOKEN: ...}`, or on
  GitHub Actions $QABOARD_SERVICE_ACCOUNT or $QABOARD_ID_TOKEN_AUDIENCE. GitHub gives an ID token to every job with
  `id-token: write` (e.g. to deploy): that alone doesn't say the job wants a QA-Board token.
  """
  if os.environ.get(ID_TOKEN_ENV, '').strip():
    return True
  github = os.environ.get('ACTIONS_ID_TOKEN_REQUEST_URL') and os.environ.get('ACTIONS_ID_TOKEN_REQUEST_TOKEN')
  hint = os.environ.get('QABOARD_SERVICE_ACCOUNT', '').strip() or os.environ.get('QABOARD_ID_TOKEN_AUDIENCE', '').strip()
  return bool(github and hint)


def fallback_credential() -> str | None:
  """
  The explicit auth that lets qa send to DEFAULT_SERVER when no setting names it: a sign-in saved for it (`qa auth
  login`), $QABOARD_TOKEN or $QA_TOKEN, or a CI ID token qa was asked to exchange (ci_exchange_requested). Where it
  comes from (as resolve_token says it), else None. Reads no network.
  An environment token doesn't count when you signed in to other servers only: it's for them.
  """
  logins = _saved_logins()
  if any(same_server(url, DEFAULT_SERVER) for url, _ in logins):
    return 'hosts.yaml'
  if _exchanged.get(normalize_url(DEFAULT_SERVER)):
    return CI_TOKEN_SOURCE
  if logins:
    return None
  for name in ENV_TOKENS:
    if os.environ.get(name, '').strip():
      return name
  if ci_exchange_requested() and not os.environ.get(EXCHANGE_FAILED_ENV):
    return CI_TOKEN_SOURCE
  return None


def guards_fallback(url: str | None) -> bool:
  """Whether `url` is the built-in fallback, not on this machine, and no setting names it: then it needs explicit auth."""
  if not url or not same_server(url, DEFAULT_SERVER) or is_local(DEFAULT_SERVER):
    return False
  configured = configured_server()
  return not (configured and same_server(configured[0], url))


def may_send_to(url: str | None) -> bool:
  """
  Whether qa may send a request to a server: always, except to a server you didn't configure or sign in to, i.e. the
  built-in DEFAULT_SERVER when it isn't on this machine, no setting names it, and there is no explicit auth for it
  (fallback_credential). Requests without a token count too: their URLs name projects and commits.
  """
  return not guards_fallback(url) or fallback_credential() is not None


NOT_CONFIGURED = "No QA-Board server is configured: qa sent nothing, results stay on this machine."
NOT_CONFIGURED_HINTS = [
  "Sign in to your QA-Board server with `qa auth login --server <url>`.",
  "Or set QABOARD_URL to it (e.g. https://qaboard.example.com), or install your organization's site package.",
]
# Set once qa said it, so that the qa processes it starts don't say it again
NOT_CONFIGURED_SHOWN_ENV = 'QA_NOT_CONFIGURED_SHOWN'


def say_not_configured() -> None:
  """Says NOT_CONFIGURED and how to fix it, on stderr, once per process and the qa processes it starts."""
  if os.environ.get(NOT_CONFIGURED_SHOWN_ENV):
    return
  os.environ[NOT_CONFIGURED_SHOWN_ENV] = '1'
  from .ui import warning
  warning(NOT_CONFIGURED, hint=NOT_CONFIGURED_HINTS)


def which_server(ci: bool) -> tuple[str, list[str]]:
  """
  What a command that needs a server says when default_server() doesn't know which: the error, and how to fix it.
  On people's machines, signing in is enough: it also says which server. A CI job can't: it needs both variables.
  """
  if ci:
    return "Which QA-Board server? This CI job doesn't say.", [
      "Set QABOARD_URL to your server's address, and QABOARD_TOKEN to a token with the read and ingest scopes.",
      "How: https://samsung.github.io/qaboard/docs/ci-integration#tokens",
    ]
  logins = [url for url, _ in _saved_logins()]
  if len(logins) > 1:
    return f"Which QA-Board server? You are signed in to several: {', '.join(logins)}.", [f"Choose one: export QABOARD_URL={logins[0]}"]
  return "Which QA-Board server? You aren't signed in to one yet.", [
    "Sign in once, with the address where you open QA-Board: qa auth login --server https://qaboard.example.com",
    "No server yet? https://samsung.github.io/qaboard/docs/faq#no-server",
  ]


def warn_default_server() -> None:
  """
  When nothing says where the server is (QABOARD_URL=http://localhost:5151 is fine), and results still go to the
  default one, on this machine: only in CI (config.default_share). `qa auth status` and `qa doctor` say it too.
  """
  url, source = default_server()
  if source:
    return
  from .ui import warning
  warning(f"No QA-Board server is set: qa uses {url}.",
          hint=["Set QABOARD_URL (e.g. https://qaboard.example.com), or QABOARD_HOST (e.g. qaboard-srv:443) with QABOARD_PROTOCOL.",
                "If your organization has a site package (qaboard-site-...), install it: it says where the server is."])


# The class of not_configured_error's exceptions, made with the first one: it subclasses requests' ConnectionError,
# so that callers handle it like a server they couldn't reach, and importing this module doesn't import requests
ServerNotConfigured: Any = None


def not_configured_error() -> Exception:
  import requests
  global ServerNotConfigured
  if ServerNotConfigured is None:
    class ServerNotConfigured_(requests.exceptions.ConnectionError):
      """qa didn't send a request to a server you didn't configure or sign in to (check_destination)."""
      not_configured = True
    ServerNotConfigured_.__name__ = ServerNotConfigured_.__qualname__ = 'ServerNotConfigured'
    ServerNotConfigured = ServerNotConfigured_
  return ServerNotConfigured(NOT_CONFIGURED)


def check_destination(url: str | None) -> None:
  """
  The guard before every request to a QA-Board server (http_client.request, api.py, and the callers that use
  `requests` themselves): when qa may not send to `url` (may_send_to), says why once and raises ServerNotConfigured,
  a requests.ConnectionError that callers already handle as "not sent".
  """
  if may_send_to(url):
    return
  say_not_configured()
  raise not_configured_error()


def hosts_path() -> Path:
  return user_config_dir() / 'hosts.yaml'


def read_hosts() -> dict[str, Any]:
  hosts = _load_secrets(hosts_path(), check_permissions=True)
  return hosts if isinstance(hosts, dict) else {}


def find_login(hosts: dict[str, Any], server_url: str) -> tuple[str | None, dict[str, Any] | None]:
  """The key and the saved sign-in for a server. Keys edited by hand may not be normalized."""
  for key, login in hosts.items():
    if same_server(key, server_url) and isinstance(login, dict):
      return key, login
  return None, None


def saved_logins() -> list[tuple[str, dict[str, Any]]]:
  """The servers with a sign-in in hosts.yaml, and their sign-in."""
  logins = []
  for key, login in read_hosts().items():
    try:
      if isinstance(login, dict) and login.get('token'):
        logins.append((normalize_url(str(key)), login))
    except ValueError:
      continue
  return logins


def write_hosts(hosts: dict[str, Any]):
  """Replaces hosts.yaml atomically, readable only by the user."""
  import yaml
  path = hosts_path()
  path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
  tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
  fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
  try:
    with os.fdopen(fd, 'w') as f:
      if hasattr(os, 'fchmod'): # in case a previous temporary file was left behind with other permissions
        os.fchmod(f.fileno(), 0o600)
      yaml.safe_dump(hosts, f, default_flow_style=False)
      f.flush()
      os.fsync(f.fileno())
    os.replace(tmp, path)
  except BaseException:
    try:
      os.unlink(tmp)
    except OSError:
      pass
    raise


def save_login(server_url: str, user: str, token: str, token_id: Any = None, minted_by: str = 'with-token', token_public_id: Any = None):
  """`minted_by`: "device" when `qa auth login` created the token (`qa auth logout` revokes those), else "with-token"."""
  hosts = read_hosts()
  key, previous = find_login(hosts, server_url)
  if key is not None:
    del hosts[key]
  # the "admin" sign-in of `qa auth login --scope admin` (save_admin_login) stays: it is still valid, and qa revokes it on logout
  admin = (previous or {}).get('admin')
  hosts[server_url] = {
    **({'admin': admin} if isinstance(admin, dict) else {}),
    'user': user,
    'token': token,
    'token_id': token_id,
    # what `qa auth logout` names the token by on servers with public ids (docs/design/public-ids.md)
    **({'token_public_id': token_public_id} if token_public_id else {}),
    'minted_by': minted_by,
    'created_at': datetime.datetime.now(datetime.UTC).isoformat(timespec='seconds'),
  }
  write_hosts(hosts)


ADMIN_TOKEN_SOURCE = 'hosts.yaml (admin)'


def save_admin_login(server_url: str, user: str, token: str, token_id: Any = None, expires_at: str | None = None,
                     minted_by: str = 'device', token_public_id: Any = None):
  """
  The token of `qa auth login --scope admin`, kept next to the server's sign-in, not instead of it: it is short-lived,
  and only `qa api` uses it (admin_login). Other commands keep using the sign-in.
  """
  hosts = read_hosts()
  key, login = find_login(hosts, server_url)
  login = dict(login or {'user': user})
  if key is not None:
    del hosts[key]
  login['admin'] = {
    'user': user,
    'token': token,
    'token_id': token_id,
    **({'token_public_id': token_public_id} if token_public_id else {}),
    'expires_at': expires_at,
    'minted_by': minted_by,
    'created_at': datetime.datetime.now(datetime.UTC).isoformat(timespec='seconds'),
  }
  hosts[server_url] = login
  write_hosts(hosts)


def admin_login(server_url: str, hosts: dict[str, Any] | None = None) -> dict[str, Any] | None:
  """The saved admin sign-in for a server, unless it expired."""
  _, login = find_login(read_hosts() if hosts is None else hosts, server_url)
  admin = (login or {}).get('admin')
  if not isinstance(admin, dict) or not admin.get('token'):
    return None
  expires_at = admin.get('expires_at')
  if isinstance(expires_at, str) and expires_at:
    try:
      when = datetime.datetime.fromisoformat(expires_at.replace('Z', '+00:00'))
      if (when if when.tzinfo else when.replace(tzinfo=datetime.UTC)) <= datetime.datetime.now(datetime.UTC):
        return None
    except ValueError:
      pass
  return admin


def forget_admin_login(server_url: str):
  hosts = read_hosts()
  key, login = find_login(hosts, server_url)
  if key is None or login is None or 'admin' not in login:
    return
  del login['admin']
  if login.get('token'):
    hosts[key] = login
  else:
    # only the admin sign-in was saved
    del hosts[key]
  write_hosts(hosts)


def forget_login(server_url: str):
  hosts = read_hosts()
  key, _ = find_login(hosts, server_url)
  if key is not None:
    del hosts[key]
    write_hosts(hosts)


# the tokens we got for CI jobs' ID tokens, by server
# process-wide: reset for tests by qaboard/_testing.py reset_process_state()
_exchanged: dict[str, str | None] = {}


def ci_id_token(audience: str) -> tuple[str | None, str | None]:
  """(the CI job's OIDC ID token, None), (None, None) without one, or (None, why) when the CI didn't give it."""
  token = os.environ.get(ID_TOKEN_ENV, '').strip()
  if token:
    return token, None
  url, request_token = os.environ.get('ACTIONS_ID_TOKEN_REQUEST_URL'), os.environ.get('ACTIONS_ID_TOKEN_REQUEST_TOKEN')
  if not url or not request_token:
    return None, None
  import requests
  try:
    r = requests.request('GET', url, params={'audience': audience}, headers={'Authorization': f"bearer {request_token}"}, timeout=30, hooks=LOG_HOOKS)
    value = json_body(r).get('value') if r.status_code == 200 else None
  except requests.RequestException as e:
    return None, f"GitHub didn't give the job an ID token: {type(e).__name__}"
  if not isinstance(value, str) or not value:
    return None, f"GitHub didn't give the job an ID token ({r.status_code})"
  return value, None


def exchange_ci_token(server_url: str) -> str | None:
  """
  In CI jobs with an OIDC ID token, a short-lived token of the service account that trusts the job, once per process.
  Prints why when it fails, and returns None: the server then says what it needs.
  """
  key = normalize_url(server_url)
  if key in _exchanged:
    return _exchanged[key]
  if os.environ.get(EXCHANGE_FAILED_ENV):
    return None
  # the job's ID token doesn't go to a server nobody configured, unless the job asked for the exchange
  if guards_fallback(server_url) and not ci_exchange_requested():
    return None
  audience = os.environ.get('QABOARD_ID_TOKEN_AUDIENCE', '').strip() or key
  id_token, problem = ci_id_token(audience)
  if not id_token and not problem:
    return None
  _exchanged[key] = None
  def failed(message):
    os.environ[EXCHANGE_FAILED_ENV] = '1'
    from .ui import warning
    warning(message)
  if problem:
    failed(f"{problem}: qa sends results without a token.")
    return None
  import requests
  from .site_config import as_requests_verify
  prefix = site_config('QABOARD_API_PREFIX') if same_server(server_url, default_server()[0]) else None
  url = f"{(prefix or f'{key}/api/v1').rstrip('/')}/auth/token-exchange"
  body = {
    'grant_type': 'urn:ietf:params:oauth:grant-type:token-exchange',
    'subject_token': id_token,
    'subject_token_type': 'urn:ietf:params:oauth:token-type:id_token',
  }
  hint = os.environ.get('QABOARD_SERVICE_ACCOUNT', '').strip()
  if hint:
    body['service_account'] = hint
  # the server chooses the project's service account: others' may trust the job too
  try:
    from .config import project
  except Exception: # a qaboard.yaml that can't be read: the commands that need it say so
    project = None
  if project:
    body['project'] = Path(project).as_posix()
  try:
    r = requests.request('POST', url, json=body, headers={'Accept': 'application/json'}, timeout=30, hooks=LOG_HOOKS,
                         verify=as_requests_verify(site_config('QABOARD_API_VERIFY')))
  except requests.RequestException as e:
    failed(f"Could not exchange the CI job's ID token for a QA-Board token ({describe_network_error(e)}): qa sends results without a token.")
    return None
  token = json_body(r).get('access_token') if r.status_code == 200 else None
  if not isinstance(token, str) or not token:
    failed(f"QA-Board refused the CI job's ID token: {describe_body(r) or r.status_code} qa sends results without a token.")
    return None
  _exchanged[key] = token
  # the qa processes we start (qa batch => qa run) reuse it
  os.environ['QABOARD_TOKEN'] = token
  return token


def resolve_token(server_url: str | None) -> tuple[str | None, str | None]:
  """
  The token to send to a server, and where it comes from: QABOARD_TOKEN or QA_TOKEN (environment variables, for every server),
  the CI job's exchanged ID token, hosts.yaml, or secrets.yaml (the legacy ~/.qaboard/secrets.yaml, only for the default
  server). (None, None) without a token.
  """
  if server_url and _exchanged.get(normalize_url(server_url)):
    return _exchanged[normalize_url(server_url)], CI_TOKEN_SOURCE
  for name in ENV_TOKENS:
    token = os.environ.get(name, '').strip()
    if token:
      return token, name
  if server_url:
    exchanged = exchange_ci_token(server_url)
    if exchanged:
      return exchanged, CI_TOKEN_SOURCE
    _, login = find_login(read_hosts(), server_url)
    if login and login.get('token'):
      return str(login['token']).strip(), 'hosts.yaml'
  token = str(user_secrets.get('QA_TOKEN') or '').strip()
  # (not explicit auth for a built-in default that isn't local: may_send_to)
  if token and (not server_url or same_server(server_url, default_server()[0])) and not guards_fallback(server_url or default_server()[0]):
    return token, 'secrets.yaml'
  return None, None


def describe_source(source: str | None) -> str:
  if source in ENV_TOKENS:
    return f"the {source} environment variable"
  if source == CI_TOKEN_SOURCE:
    return "the CI job's ID token, exchanged for a service account's token"
  if source == 'hosts.yaml':
    return str(hosts_path())
  if source == ADMIN_TOKEN_SOURCE:
    return f"the \"admin\" sign-in in {hosts_path()} (qa auth login --scope admin)"
  if source == 'secrets.yaml':
    return f"{user_secrets_path} (legacy)"
  return "nowhere"


def json_body(r) -> dict[str, Any]:
  try:
    body = r.json()
  except Exception:
    return {}
  return body if isinstance(body, dict) else {}


def refusal(r) -> dict[str, Any] | None:
  """
  For a 401 or 403 that says why (JSON with a `reason`): {status, reason, error (the server's sentence), required?,
  project?, owners? (whom to ask for a role), hint? (what to do, when the server says it)}.
  None otherwise: callers keep their usual error handling, e.g. for older servers or proxies.
  """
  status = getattr(r, 'status_code', None)
  if status not in (401, 403):
    return None
  body = json_body(r)
  reason, error = body.get('reason'), body.get('error')
  if not isinstance(reason, str) or not reason:
    return None
  if not isinstance(error, str) or not error.strip():
    error = f"QA-Board refused the request ({status} {reason})."
  required = body.get('required')
  owners = [o.get('name') for o in body.get('owners') or [] if isinstance(o, dict) and isinstance(o.get('name'), str)]
  hint = body.get('hint')
  return {
    'status': status, 'reason': reason, 'error': error.strip(), 'required': required if isinstance(required, str) else None,
    'project': body.get('project') if isinstance(body.get('project'), str) else None, 'owners': owners,
    # what to do, when the server knows better than us (e.g. whom to ask to create a project)
    'hint': hint.strip() if isinstance(hint, str) and hint.strip() else None,
  }


def fix_for(refused: dict[str, Any], token_source: str | None = None, ci: bool = False, project: str | None = None, server: str | None = None) -> str | None:
  """
  One line that says what to do about a refusal, after the server's sentence (it only says what's wrong).
  In CI, never `qa auth login`: there is no one to sign in.
  """
  reason, required = refused['reason'], refused.get('required')
  env_name = token_source if token_source in ENV_TOKENS else 'QABOARD_TOKEN'
  if reason == 'token_in_url':
    return None
  from .conventions import SERVER_HINTED_REFUSALS
  if reason in SERVER_HINTED_REFUSALS:
    return refused.get('hint')
  if reason == 'token_project':
    return f"Create a token for {project or 'this project'} in {ACCESS_TOKENS_PAGE}."
  if reason == 'missing_scope':
    scope = f'the "{required}" scope' if required else "the scopes it needs"
    if ci or token_source in ENV_TOKENS:
      return f"Create a token with {scope} in {ACCESS_TOKENS_PAGE}, and set ${env_name} to it."
    return f"Create a token with {scope} in {ACCESS_TOKENS_PAGE}, then sign in with it: `qa auth login --with-token`."
  if reason.startswith('token_'):
    if token_source == CI_TOKEN_SOURCE:
      return "qa got this token for the CI job's ID token, and such tokens only last a few hours: run the job again."
    if token_source in ENV_TOKENS:
      return f"Replace ${token_source} with a valid token ({ACCESS_TOKENS_PAGE})."
    if ci:
      return f"Set QABOARD_TOKEN to a valid token ({ACCESS_TOKENS_PAGE})."
    if token_source == 'secrets.yaml':
      return f"Run `qa auth login`, then remove QA_TOKEN from {user_secrets_path}."
    return "Run `qa auth login` to sign in again."
  if reason == 'missing_role':
    target = refused.get('project') or project or 'the project'
    owners = refused.get('owners') or []
    who = f" ({', '.join(owners[:3])})" if owners else ''
    where = f": {server.rstrip('/')}/{target}/access" if server else " on its Access page in QA-Board"
    return f"Ask an owner{who} of {target} for the {refused.get('required') or 'needed'} role, or request it{where}."
  if reason in ('sign_in_required', 'ingest_token_required'):
    if ci:
      scope = " with the ingest scope" if reason == 'ingest_token_required' else ''
      return f"Set QABOARD_TOKEN to a token{scope} ({ACCESS_TOKENS_PAGE})."
    return "Run `qa auth login`."
  return None


def auth_error_hint(r, token_source: str | None = None, ci: bool = False, project: str | None = None) -> str | None:
  """For a 401 or 403 that says why, the server's sentence and, on a second line, what to do. None otherwise."""
  refused = refusal(r)
  if not refused:
    return None
  fix = fix_for(refused, token_source, ci, project)
  return f"{refused['error']}\n{fix}" if fix else refused['error']


def describe_body(r) -> str:
  """A short description of what a server answered, e.g. for a wrong URL: its JSON error, a web page's <title>, or the start of the text."""
  error = json_body(r).get('error_description') or json_body(r).get('error')
  if isinstance(error, str) and error.strip():
    return error.strip()
  text = getattr(r, 'text', '') or ''
  title = re.search(r'<title[^>]*>(.*?)</title>', text, re.IGNORECASE | re.DOTALL)
  if title and title.group(1).strip():
    return f"a web page: {' '.join(title.group(1).split())[:100]}"
  text = ' '.join(text.split())
  return text[:100] + ('...' if len(text) > 100 else '')


def is_json(r) -> bool:
  try:
    return 'json' in (r.headers.get('Content-Type') or '') and isinstance(r.json(), dict)
  except Exception:
    return False


def describe_network_error(e: Exception) -> str:
  """Why a request did not reach a server, in a few words."""
  from .ui import request_problem
  return request_problem(e)
