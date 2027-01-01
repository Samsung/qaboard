"""
Backend API for the integrations features.
"""
import logging
import os
import re
import html
import time
import json
import datetime
from urllib.parse import urlparse, urljoin, unquote

from flask import request, jsonify, make_response, g
import requests
from requests import Request
from requests.utils import quote
from requests.auth import HTTPBasicAuth

from backend.flask_app import app
from backend.database import db_session
from ..config import qaboard_data_dir
from ..git_hosts import git_hosts
from ..git_utils import check_project_path
from ..models import Project, CiCommit
from ..settings import setting
from ..audit import audit, capped, update_meta
from .. import server_actions, outbound, limits, project_secrets
from .auth import login_required, require_project_access
from ..access import can
from ..logs import url_for_logs

logger = logging.getLogger(__name__)

# We love our proxies
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)



# TODO: Currently all users/projects share gitlab/jenkins credentials.
#       Longer-term, we should use a centralized per user/project secret store




def gitlab_session_cookie(hostname, user, password, user_type="user"):
    """
    There is not way to get a session cookie via the gitlab API, but we need them....
    Beware this function is likely fragile and may break with future gitlab updates.
    user_type: can be "user" for gitlab default users, or ldap_user with LDAP. There are likely other valid options...
    """
    # https://stackoverflow.com/questions/47948887/login-to-gitlab-with-username-and-password-using-curl
    with requests.Session() as s:
        # curl for the login page to get a session cookie and the sources with the auth tokens
        login_url = f'{hostname}/users/sign_in'
        r = s.get(login_url, timeout=10)
        auth_matches = re.findall(r'<form.* data-testid="new_(ldap_user)" action="([^"]+)" .* name="authenticity_token" value="([^"]+)"', r.text)
        if not auth_matches: # before gitlab 16
          auth_matches = re.findall(r'<form.* id="new_([a-z_]+)" .* action="([^"]+)" .* name="authenticity_token" value="([^"]+)"', r.text)
        if not auth_matches:
          raise ValueError(f"Cannot find Gitlab login form at {login_url}")
        matches = [m for m in auth_matches if m[0] == user_type]
        if not matches and user_type == "ldap_user": # recent gitlab versions?
          matches = [m for m in auth_matches if m[0] == "/users/auth/ldapmain/callback"]
        try:
            user_type, action, authenticity_token = matches[0]
        except:
            logger.warning("No %s form in GitLab's sign-in page %s, only: %s", user_type, login_url, [m[0] for m in auth_matches])
            return None
        login_url = f"{hostname}{action}"
        r = s.post(
            login_url,
            data={
                "username": user,
                "password": password,
                "authenticity_token": authenticity_token,
            },
            timeout=10,
        )
        logger.info("Signed in to %s's web pages: HTTP %s", hostname, r.status_code)
        return s.cookies.get('_gitlab_session')


def gitlab_credentials() -> dict:
  """{hostname: {user, password, type, http}}: accounts we sign in to GitLab's web pages with (git.gitlab_web_logins, or $GITLAB_AUTH)"""
  return {r['hostname']: r for r in setting('git.gitlab_web_logins') or [] if r.get('hostname')}
# Session cookies for the gitlab hosts we have auth for, to proxy e.g. image requests.
# We sign in when we first need them (not at startup: a slow GitLab would delay every worker),
# and cache them for all the workers in:
gitlab_cookies_path = qaboard_data_dir / "gitlab_cookies.json"
try: # file not found, corrupt format...
  with gitlab_cookies_path.open() as f:
    gitlab_cookies = json.load(f)
except:
  gitlab_cookies = {}
# hostname => when signing in failed: we try again after a while, not on every image
gitlab_cookie_failures = {}
GITLAB_COOKIE_RETRY_SECONDS = 600

def gitlab_cookie(hostname):
  """The session cookie for a GitLab host we have an account for (git.gitlab_web_logins), None for other hosts or if we can't sign in"""
  credentials = gitlab_credentials()
  if gitlab_cookies.get(hostname) or hostname not in credentials:
    return gitlab_cookies.get(hostname)
  if time.time() - gitlab_cookie_failures.get(hostname, 0) < GITLAB_COOKIE_RETRY_SECONDS:
    return None
  auth = credentials[hostname]
  logger.info("Signing in to %s's web pages, for its images", hostname)
  url = f"https://{hostname}" if not auth.get('http') else f"http://{hostname}"
  try:
    cookie = gitlab_session_cookie(url, auth['user'], auth['password'], auth.get('type', 'user'))
  except Exception as e:
    logger.warning("Could not sign in to %s's web pages: %s: %s", hostname, type(e).__name__, e)
    cookie = None
  if not cookie:
    gitlab_cookie_failures[hostname] = time.time()
    return None
  gitlab_cookies[hostname] = cookie
  try:
    with gitlab_cookies_path.open('w') as f:
      json.dump(gitlab_cookies, f)
  except OSError as e:
    logger.warning("Could not save the GitLab session cookies in %s: %s", gitlab_cookies_path, e)
  return cookie


class IntegrationError(Exception):
  def __init__(self, message, status=500):
    super().__init__(message)
    self.status = status

def integration_error(e):
  return jsonify({"error": str(e)}), getattr(e, 'status', 500)



def jenkins_credentials() -> dict:
  """{hostname: {user, token, crumb}}: the Jenkins servers we have credentials for (jenkins.servers, or $JENKINS_AUTH)"""
  return {r['hostname'].lower(): r for r in setting('jenkins.servers') or [] if r.get('hostname')}

def jenkins_build_token():
  """The token of "Trigger builds remotely" sent to jobs whose integration doesn't give one"""
  return setting('jenkins.build_token')

def jenkins_hostname_credentials(build_url):
  hostname = (urlparse(build_url).hostname or '').lower()
  credentials = jenkins_credentials().get(hostname)
  if not credentials:
    return None
  return {
    "auth": HTTPBasicAuth(
      credentials['user'],
      credentials['token'],
    ),
    # only for servers that need it with API tokens
    "headers": {"Jenkins-Crumb": credentials['crumb']} if credentials.get('crumb') else {},
  }

def jenkins_same_host(url, build_url):
  """
  Jenkins gives the URLs of builds with its configured root URL, whose hostname can be another name than
  the one in build_url (e.g. a FQDN vs a short name). We'd have no credentials for it to check the build status,
  so we use build_url's scheme and host.
  """
  if (urlparse(url).hostname or '').lower() in jenkins_credentials():
    return url
  base = urlparse(build_url)
  return urlparse(url)._replace(scheme=base.scheme, netloc=base.netloc).geturl()

def jenkins_job_is_parameterized(build_url, credentials):
  """True unless Jenkins says the job has no parameters"""
  try:
    r = requests.get(f"{build_url}/api/json", params={"tree": "property[parameterDefinitions[name]]"}, timeout=30, **credentials)
    r.raise_for_status()
    return any(p.get('parameterDefinitions') for p in r.json().get('property', []))
  except Exception as e:
    logger.warning("Could not check if %s has parameters: %s", build_url, type(e).__name__)
    return True

def jenkins_error(r, url):
  """Explains a Jenkins error response, whose body is usually a whole HTML page"""
  hints = {
    401: "check the server's user and API token in Admin → Settings → Jenkins",
    403: "check the server's user and API token in Admin → Settings → Jenkins, and that the user can build the job",
    404: "check build_url, jobs in folders look like http://jenkins/job/folder/job/name",
    409: "is the job disabled?",
  }
  text = re.sub(r"<(script|style)\b.*?</\1>", " ", r.text or '', flags=re.S | re.I)
  text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()
  message = f"HTTP {r.status_code} from POST {url}"
  if r.status_code in hints:
    message += f" ({hints[r.status_code]})"
  if 300 <= r.status_code < 400:
    message += f", redirected to {r.headers.get('location')}"
  if text:
    message += f": {text[:1000]}"
  return message

def git_hosts_proxied_hostnames():
  """The configured git hosts, their API and where their users' avatars are"""
  for host in [*git_hosts, git_hosts.default]:
    if not host:
      continue
    yield from host.hostnames
    for url in [host.api_url, (host.user_avatar_url or '').replace('{url}', host.url)]:
      hostname = urlparse(url).hostname if url else None
      if hostname and '{' not in hostname:
        yield hostname

# The web app loads git hosts' avatars and badges through this proxy, that adds our gitlab session cookie.
# So that users can't make the server fetch other URLs (e.g. internal services), it only fetches from:
def proxy_hosts() -> set:
  return {urlparse(f"//{h.strip()}").hostname for h in [
    *git_hosts_proxied_hostnames(),
    *gitlab_credentials().keys(),
    # avatars of committers without an avatar on their git host (see git_hosts/base.py)
    "gravatar.com", "www.gravatar.com", "secure.gravatar.com", "avatars.githubusercontent.com",
    *(setting('web.proxy_hosts') or []),
  ] if h and h.strip()}
# Headers we pass back: e.g. not Set-Cookie, or Content-Encoding since r.content is decoded
proxy_response_headers = ['Content-Type', 'Cache-Control', 'Expires', 'ETag', 'Last-Modified']

def verify_tls():
  """
  requests' `verify` for the hosts the proxies call (web.proxy_verify_tls, off by default: internal hosts often have
  certificates the server doesn't trust). On, with the CA bundle from the environment, that Session.send doesn't read.
  """
  if not setting('web.proxy_verify_tls'):
    return False
  return os.environ.get('REQUESTS_CA_BUNDLE') or os.environ.get('CURL_CA_BUNDLE') or True


def is_proxy_allowed(url):
  parsed = urlparse(url)
  return parsed.scheme in ('http', 'https') and parsed.hostname in proxy_hosts()


def is_image_response(r) -> bool:
  """Whether a host answered with an image (or a 304 for one the browser has)"""
  if r.status_code == 304:
    return True
  content_type = (r.headers.get('Content-Type') or '').split(';')[0].strip().lower()
  return content_type.startswith('image/')


# TODO: get password for gitlab-adm to avoid any auth and password changes
# TODO: if expired, renew the token...
@app.route("/api/v1/git/proxy")
@app.route("/api/v1/gitlab/proxy") # backward compatibility
@login_required
def proxy_gitlab():
  """
  Proxies images (avatars, CI badges...), with a session on GitLab hosts we have an account for (git.gitlab_web_logins).
  """
  url = request.args['url']
  for _ in range(5):
    if not is_proxy_allowed(url):
      logger.info("Refused to proxy %s: not an allowed host", url_for_logs(url))
      return jsonify({"error": "This host is not allowed. Admins can add it to QABOARD_PROXY_HOSTS."}), 403
    cookie = gitlab_cookie(urlparse(url).hostname)
    cookies = {'_gitlab_session': cookie} if cookie else {}
    # We follow redirects ourselves to check where they go
    try:
      r = requests.get(url, cookies=cookies, verify=verify_tls(), allow_redirects=False, timeout=10)
    except requests.RequestException as e:
      # e.g. a proxy that blocks gravatar.com: the web app shows initials instead
      logger.warning("Could not proxy %s: %s", url_for_logs(url), type(e).__name__)
      return jsonify({"error": f"QA-Board's server could not reach {urlparse(url).hostname}"}), 502
    if not r.is_redirect:
      break
    url = urljoin(url, r.headers['Location'])
  else:
    return jsonify({"error": "Too many redirects"}), 502
  if not is_image_response(r):
    # It's for images. Other answers, read with our account's session (GitLab's pages, its API...), stay with us
    logger.info("Refused to proxy %s: HTTP %s, not an image (%s)", url_for_logs(url), r.status_code, r.headers.get('Content-Type'))
    return jsonify({"error": "QA-Board's server only proxies images from git hosts: this URL didn't answer with one."}), 415
  resp = make_response(r.content, r.status_code)
  for k in proxy_response_headers:
    if k in r.headers:
      resp.headers.set(k, r.headers[k])
  # The content is served from our domain: don't let e.g. an SVG or HTML page run scripts
  resp.headers.set('Content-Security-Policy', "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox")
  resp.headers.set('X-Content-Type-Options', 'nosniff')
  return resp

# ==========================================
# Webhooks and links of qaboard.yaml's integrations
# ==========================================
# The web app sends the webhooks users click, and checks that links answer (HEAD), through the server: no CORS issues,
# and it reaches hosts users can't. So that users can't make the server call anything (e.g. internal services),
# it only calls the hosts that qaboard.yaml's integrations list (the project's, the commit's and its batches'),
# the git hosts, the Jenkins hosts and QABOARD_PROXY_HOSTS, also after redirects.

# requests.request's arguments the web app can give, from qaboard.yaml's `webhook`
WEBHOOK_FIELDS = {'method', 'url', 'params', 'data', 'json', 'headers', 'auth'}
WEBHOOK_METHODS = {'GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'}
# Who may ask: the hosts come from qaboard.yaml, which a project's developers write. Checking a link (GET or HEAD
# without a body) is reading: whoever sees the project, the web app does it for each link of its integrations.
# Anything else sends a request on the project's behalf: its developers (runs.act), like starting its CI jobs.
LINK_CHECK_METHODS = {'GET', 'HEAD'}
# Per person and minute (backend/limits.py), whatever the project: the web app checks each link every 10 s while a
# page shows it, people send webhooks with a click
LINK_CHECKS_PER_MINUTE = 300
WEBHOOKS_SENT_PER_MINUTE = 30
HOP_BY_HOP_HEADERS = {'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'proxy-connection', 'te', 'trailer', 'transfer-encoding', 'upgrade'}
# Users' cookies stay ours, and the target is not our server
webhook_request_dropped_headers = {*HOP_BY_HOP_HEADERS, 'host', 'cookie', 'content-length'}
# Headers of the answer we don't pass back: cookies for our domain, what applies to the connection with the target,
# and CORS or security policies for our pages. (r.content is decoded: not Content-Encoding)
webhook_response_dropped_headers = {
  *HOP_BY_HOP_HEADERS, 'set-cookie', 'set-cookie2', 'content-length', 'content-encoding',
  'content-security-policy', 'content-security-policy-report-only', 'strict-transport-security', 'public-key-pins',
  'x-frame-options', 'refresh', 'clear-site-data', 'alt-svc',
}

def integration_urls(integrations):
  """The URLs that integrations call or link to"""
  for integration in iter_integrations(integrations):
    for value in (integration.get('href'), integration.get('url'), (integration.get('webhook') or {}).get('url') if isinstance(integration.get('webhook'), dict) else None):
      if isinstance(value, str) and value:
        yield value


def url_host_template(url: str):
  """
  The hostname of a URL from qaboard.yaml, lowercase, maybe with ${...} templates (e.g. "ci-${project_name}.example.com").
  None if the host can be anything (e.g. "${git.web_url}/-/commits") or the URL is relative.
  """
  match = re.match(r'^https?://([^/?#]*)', url, re.I)
  if not match:
    return None
  netloc = match.group(1).rpartition('@')[2]
  if netloc.startswith('['): # IPv6
    return netloc.partition(']')[0][1:].lower() or None
  if '${' in netloc:
    # a template, followed by its port, if any
    host = re.sub(r':([0-9]*|\$\{[^}]*\})$', '', netloc)
    # only with a literal domain after the last template, e.g. ".example.com": "${x}" or "${x}.local" could be any host
    suffix = host.rpartition('}')[2]
    if '.' not in suffix.strip('.') or '${' in suffix:
      return None
    return host.lower()
  return netloc.partition(':')[0].lower() or None


def configs_of(project_id, commit_id=None, with_batches=True):
  """
  The qaboard.yaml configurations whose integrations the web app shows for a project (and one of its commits, and
  `with_batches` its batches': results send them, e.g. with batch tokens)
  """
  project = Project.query.filter(Project.id == project_id).one_or_none()
  if not project:
    return
  yield project.data or {}, (project.data or {}).get('qatools_config')
  if commit_id:
    ci_commit = CiCommit.query.filter(CiCommit.project_id == project_id, CiCommit.hexsha == commit_id).one_or_none()
    if ci_commit:
      yield None, (ci_commit.data or {}).get('qatools_config')
      for batch in (ci_commit.batches if with_batches else []):
        yield None, (batch.data or {}).get('qatools_config')


def admin_webhook_hosts() -> set:
  """The hosts admins configured that webhooks can call, whatever their address (backend/outbound.py)"""
  hosts = {h.lower() for h in proxy_hosts() if h} | set(jenkins_credentials())
  # our own pages, at the URL admins configured (the Host header is the client's choice)
  for url in [os.environ.get('QABOARD_URL'), *(setting('auth.allowed_origins') or [])]:
    hostname = urlparse(url).hostname if isinstance(url, str) and '//' in url else None
    if hostname:
      hosts.add(hostname.lower())
  return hosts


def hosts_of_configs(configs, urls_of):
  """(hostnames, hostname templates): the admins', the projects' git hosts and those of the URLs of (project data, qaboard.yaml)"""
  hosts = admin_webhook_hosts()
  templates = set()
  for project_data, config in configs:
    git = (project_data or {}).get('git') or {}
    if isinstance(git, dict) and isinstance(git.get('web_url'), str):
      hostname = urlparse(git['web_url']).hostname
      if hostname:
        hosts.add(hostname.lower())
    if not isinstance(config, dict):
      continue
    for url in urls_of(config):
      host = url_host_template(url)
      if host:
        (templates if '${' in host else hosts).add(host)
  return hosts, templates


def webhook_allowed_hosts(project_id=None, commit_id=None):
  """(hostnames, hostname templates) the webhook proxy can call"""
  configs = configs_of(project_id, commit_id) if project_id else []
  return hosts_of_configs(configs, lambda config: integration_urls(config.get('integrations')))


def recreation_allowed_hosts(project):
  """
  (hostnames, hostname templates) `recreate_artifacts.webhook` can call: those of the project's qaboard.yaml, from its
  reference branch. Never a commit's own: whoever pushes a branch would choose where the server sends requests.
  """
  def urls_of(config):
    yield from integration_urls(config.get('integrations'))
    recreate = config.get('recreate_artifacts')
    webhook = recreate.get('webhook') if isinstance(recreate, dict) else None
    if isinstance(webhook, dict) and isinstance(webhook.get('url'), str):
      yield webhook['url']
  data = project.data or {}
  return hosts_of_configs([(data, data.get('qatools_config'))], urls_of)


def is_webhook_allowed(url, allowed):
  hosts, templates = allowed
  try:
    parsed = urlparse(url)
    hostname = (parsed.hostname or '').lower()
  except ValueError: # e.g. an invalid IPv6 address
    return False
  if parsed.scheme not in ('http', 'https') or not hostname:
    return False
  return hostname in hosts or any(matches_template(template, hostname) for template in templates)


def trusted_integrations(project_id):
  """
  The integrations whose requests may use the project's secrets: those of the project's qaboard.yaml, from its
  reference branch (models/CiCommit.py keeps it, from trusted pushers: sender_trust.py), never a branch's or a batch's
  """
  project = Project.query.filter(Project.id == project_id).one_or_none()
  config = (project.data or {}).get('qatools_config') if project is not None else None
  return list(iter_integrations(config.get('integrations') if isinstance(config, dict) else None))


def secrets_refusal(project_id):
  """None if the caller may send the project's secrets with its integrations: its developers, signed in, else the response"""
  from .. import tokens
  actor = g.get('actor')
  if actor is None or actor.user is None:
    return jsonify({"error": "Sign in to use the integrations that send the project's secrets.", "reason": "sign_in_required"}), 401
  if actor.token is not None and (not actor.has_scope('act') or tokens.is_batch_token(actor.token)):
    return jsonify({"error": "Only people, signed in or with a token with the \"act\" scope, use the integrations that send the project's secrets.", "reason": "missing_scope", "required": "act"}), 403
  if not isinstance(project_id, str) or not project_id:
    return jsonify({"error": "Which project's secrets? Send `project`.", "reason": "project_required"}), 400
  return require_project_access(None, project_id, 'runs.act')


def auth_pair(data):
  """(username, password) of a webhook's `auth`, if it has one: echoed as an Authorization header, it's base64"""
  auth = data.get('auth') if isinstance(data, dict) else None
  return (str(auth.get('username', '')), str(auth.get('password', ''))) if isinstance(auth, dict) else None


@app.route("/api/v1/webhook/proxy", methods=['POST'])
@app.route("/api/v1/webhook/proxy/", methods=['POST'])
@login_required
def proxy_webook():
  """
  Sends qaboard.yaml's webhooks, and checks its links, for the web app. Query string: ?project=&commit=
  Body: the arguments of requests.request: method, url, params, data, json, headers, auth: {username, password}
  Checking a link (GET or HEAD, no body) needs to see the project (login_required), sending anything else runs.act.
  """
  if refused := server_actions.refusal('webhooks'):
    return refused
  project_id = request.args.get('project')
  if not project_id:
    # the project's integrations decide what the server calls
    return jsonify({"error": "Which project's integrations? Add ?project= (and &commit=).", "reason": "project_required"}), 400
  data = request.get_json(silent=True)
  if not isinstance(data, dict) or not isinstance(data.get('url'), str) or not data['url']:
    return jsonify({"error": "Expected a JSON object with a url"}), 400
  unknown = set(data) - WEBHOOK_FIELDS
  if unknown:
    return jsonify({"error": f"Unsupported webhook options: {', '.join(sorted(unknown))}. Use {', '.join(sorted(WEBHOOK_FIELDS))}."}), 400
  # ${secrets.X}: the project's integration the web app made it from, rebuilt with the secrets (project_secrets.py)
  secrets, log_url = None, data['url']
  if project_secrets.sends_secrets(data):
    if refused := secrets_refusal(project_id):
      return refused
    try:
      secrets = project_secrets.resolve(project_id, data, trusted_integrations(project_id), 'webhook')
      secrets.check_host(urlparse(secrets.value['url']).hostname)
    except project_secrets.SecretError as e:
      return jsonify({"error": e.message, "reason": e.reason}), e.status
    data = secrets.value
  method = str(data.get('method') or 'GET').upper()
  if method not in WEBHOOK_METHODS:
    return jsonify({"error": f"Unsupported method: {method}"}), 400
  headers = data.get('headers') or {}
  if not isinstance(headers, dict):
    return jsonify({"error": "headers must be an object"}), 400
  headers = {str(k): str(v) for k, v in headers.items() if str(k).lower() not in webhook_request_dropped_headers}
  auth = data.get('auth')
  if auth is not None:
    # we could easily support other types of authentification
    # https://2.python-requests.org/en/master/user/authentication/
    if not isinstance(auth, dict):
      return jsonify({"error": "auth must be {username, password}"}), 400
    auth = HTTPBasicAuth(str(auth.get('username', '')), str(auth.get('password', '')))

  link_check = method in LINK_CHECK_METHODS and data.get('data') is None and data.get('json') is None and secrets is None
  if not link_check and (forbidden := require_project_access(None, project_id, 'runs.act')):
    return forbidden
  actor = g.get('actor')
  user_id = getattr(getattr(actor, 'user', None), 'id', None) or (g.get('user') or {}).get('user_id')
  subject = f"user:{user_id}" if user_id is not None else f"address:{request.remote_addr or 'unknown'}"
  counter, cap, what = ('webhook_checks', LINK_CHECKS_PER_MINUTE, "link checks") if link_check else ('webhooks_sent', WEBHOOKS_SENT_PER_MINUTE, "webhooks")
  if refused := limits.per_minute_refusal(counter, subject, cap, what):
    return refused

  allowed = webhook_allowed_hosts(project_id, request.args.get('commit'))
  # the integrations' hosts must also resolve to addresses projects' requests reach, where they connect too
  checks = outbound.policy(admin_webhook_hosts())
  url = data['url']
  # with secrets, what the integration says: the URL may hold one
  logger.info("Webhook: %s %s", method, url_for_logs(log_url), extra={"project": project_id})
  values = secrets.values if secrets is not None else []
  scrubbed = lambda text: project_secrets.scrub_text(str(text), values) if values else str(text)
  session = outbound.session(checks)
  for _ in range(5):
    if not is_webhook_allowed(url, allowed):
      logger.info("Refused to call %s: not an allowed host", url_for_logs(log_url if secrets is not None else url))
      return jsonify({"error": scrubbed(f"QA-Board's server doesn't call {urlparse(url).hostname or url}: it only calls the hosts of the project's integrations, git hosts and QABOARD_PROXY_HOSTS.")}), 403
    if refusal := outbound.check_url(url, checks):
      logger.info("Refused to call %s: %s", url_for_logs(log_url if secrets is not None else url), scrubbed(refusal))
      return jsonify({"error": scrubbed(refusal)}), 403
    if secrets is not None:
      # recorded before it leaves, whatever the answer
      audit('project_secret.use', 'project_secret', ','.join(sorted(secrets.rows)), str(secrets.integration.get('text') or secrets.integration.get('name') or 'webhook')[:200],
            project_id=project_id, meta={"integration": "webhook", "secrets": sorted(secrets.rows), "host": urlparse(url).hostname, "method": method})
      secrets.mark_used(getattr(g.get('actor'), 'user', None))
      db_session.commit()
    prepared = Request(method, url, params=data.get('params'), data=data.get('data'), json=data.get('json'), headers=headers, auth=auth).prepare()
    try:
      r = session.send(prepared, verify=verify_tls(), allow_redirects=False, timeout=(10, 60))
    except requests.RequestException as e:
      if refusal := outbound.refusal_of(e):
        logger.info("Refused to call %s: %s", url_for_logs(log_url if secrets is not None else url), scrubbed(refusal))
        return jsonify({"error": scrubbed(refusal)}), 403
      return jsonify({"error": f"Could not reach {urlparse(url).hostname}: {type(e).__name__}"}), 502
    if not r.is_redirect:
      break
    if secrets is not None:
      # the secrets went where their owners said: not wherever the answer points
      return jsonify({"status_code": r.status_code, "redirected_to": scrubbed(urljoin(url, r.headers.get('Location') or '')),
                      "message": "The redirect was not followed: requests with secrets don't follow redirects."})
    # We follow redirects ourselves to check where they go. Like browsers, 301-303 become GETs (but not HEADs).
    next_url = urljoin(url, r.headers['Location'])
    if r.status_code in (301, 302, 303) and method not in ('GET', 'HEAD'):
      method, data = 'GET', {**data, 'data': None, 'json': None}
    if not is_webhook_allowed(next_url, allowed):
      # It answered, e.g. with its sign-in page on another host: links that do still work
      return jsonify({"status_code": r.status_code, "redirected_to": next_url, "message": "The redirect was not followed: its host is not in the project's integrations."})
    url = next_url
  else:
    return jsonify({"error": "Too many redirects"}), 502
  resp = make_response(project_secrets.scrub(r.content, values, auth_pair(data)) if values else r.content, r.status_code)
  for k, v in r.headers.items():
    if k.lower() in webhook_response_dropped_headers or k.lower().startswith('access-control-'):
      continue
    resp.headers.set(k, scrubbed(v) if values else v)
  # The answer is served from our domain: don't let e.g. an HTML page run scripts
  resp.headers.set('Content-Security-Policy', "default-src 'none'; sandbox")
  resp.headers.set('X-Content-Type-Options', 'nosniff')
  return resp


# ==========================================
# GitLab CI: manual jobs
# ==========================================
# qaboard.yaml: integrations: [{text: "My job", gitlabCI: {job_name: "my-job"}}]
# The web app sends {project, gitlab_host, project_id, commit_id, job_name, job_id?}
# We use the server's token: users can only see and play the jobs of the projects they can access, on their repository,
# and only play those a qaboard.yaml lists (the project's, the commit's or its batches': gitlab_job_declared).

def gitlab_project(data, permission):
  """(the GitLab host, the URL-quoted path of the repository) of the QA-Board project `data['project']`"""
  if not isinstance(data, dict):
    raise IntegrationError("Expected a JSON object", 400)
  project_id = data.get('project')
  if not isinstance(project_id, str) or not project_id:
    raise IntegrationError("Missing `project`", 400)
  if not can(permission, project_id):
    raise IntegrationError("Forbidden: you need the developer role to play jobs" if permission == 'runs.act' else "Forbidden: You don't have permission to access this project", 403)
  project = Project.query.filter(Project.id == project_id).one_or_none()
  if not project:
    raise IntegrationError(f"Unknown project: {project_id}", 404)
  project_data = project.data or {}
  git = project_data.get('git') or {}
  config = project_data.get('qatools_config') or {}
  repo = project.id_git
  # the web app sends the repository's path. GitLab's numeric ids work too.
  if data.get('project_id') is None or str(data['project_id']) not in {repo, *([str(git['id'])] if git.get('id') is not None else [])}:
    raise IntegrationError(f"The repository of {project_id} is {repo}", 403)
  check_project_path(repo) # e.g. group/repo
  try:
    host = git_hosts.for_repo(git, (config.get('project') or {}).get('url'))
  except ValueError as e:
    raise IntegrationError(str(e), 403)
  if host.type != 'gitlab':
    raise IntegrationError(f"The repository of {project_id} is on {host.url}, not on GitLab", 403)
  if not host.token:
    raise IntegrationError(f"Missing a token for {host.url}: set it in QABOARD_GIT_HOSTS (or GITLAB_ACCESS_TOKEN)", 500)
  return host, quote(repo, safe='')


def gitlab_pipeline_jobs(host, project_id, commit_id):
  """The jobs in the latest pipeline of a commit."""
  r = host.api('GET', f"/projects/{project_id}/repository/commits/{quote(str(commit_id), safe='')}")
  r.raise_for_status()
  pipeline = r.json().get('last_pipeline')
  if not pipeline:
    raise IntegrationError(f"No pipeline for {commit_id}", 404)
  # https://docs.gitlab.com/ee/api/jobs.html#list-pipeline-jobs
  jobs, page = [], 1
  while True:
    r = host.api('GET', f"/projects/{project_id}/pipelines/{pipeline['id']}/jobs", params={"page": page, "per_page": 50})
    r.raise_for_status()
    jobs.extend(r.json())
    if page >= int(r.headers.get('X-Total-Pages') or 0):
      return jobs
    page += 1

def gitlab_job_declared(project_id, commit_id, job_name) -> bool:
  """
  Whether a qaboard.yaml lists the job: the project's, or the one of the commit it is played for (and its batches'),
  like the web app shows them. Integrations defined on a branch only work on its commits.
  """
  if not isinstance(job_name, str) or not job_name:
    return False
  for _, config in configs_of(project_id, commit_id if isinstance(commit_id, str) else None):
    for integration in iter_integrations(config.get('integrations') if isinstance(config, dict) else None):
      gitlab = integration.get('gitlabCI')
      if isinstance(gitlab, dict) and matches_template(gitlab.get('job_name'), job_name):
        return True
  return False


def gitlab_job_named(host, project_id, commit_id, job_name):
  jobs = gitlab_pipeline_jobs(host, project_id, commit_id)
  matching_jobs = [j for j in jobs if j['name'] == job_name]
  if not matching_jobs:
    raise IntegrationError(f"Only these jobs are available: {[j['name'] for j in jobs]}", 404)
  # the latest, if the job was retried
  return max(matching_jobs, key=lambda j: j['id'])


@app.route("/api/v1/gitlab/job", methods=['POST'])
@app.route("/api/v1/gitlab/job/", methods=['POST'])
def gitlab_job():
  """
  Get information about a GitlabCI manual job.
  """
  data = request.get_json(silent=True) or {}
  try:
    host, project_id = gitlab_project(data, 'project.read')
    if data.get('job_id'):
      job_id = data['job_id']
    else:
      job_id = gitlab_job_named(host, project_id, data['commit_id'], data['job_name'])['id']
    r = host.api('GET', f"/projects/{project_id}/jobs/{quote(str(job_id), safe='')}")
    return r.content, r.status_code
  except IntegrationError as e:
    return integration_error(e)
  except Exception as e:
    return jsonify({"error": f'Error: {e}'}), 500


@app.route("/api/v1/gitlab/job/play", methods=['POST'])
@app.route("/api/v1/gitlab/job/play/", methods=['POST'])
@login_required
def gitlab_play_manual_job():
  """
  Trigger a GitlabCI manual job.
  """
  if refused := server_actions.refusal('ci_jobs'):
    return refused
  data = request.get_json(silent=True) or {}
  try:
    host, project_id = gitlab_project(data, 'runs.act')
    if not gitlab_job_declared(data['project'], data.get('commit_id'), data.get('job_name')):
      raise IntegrationError(f"The qaboard.yaml of {data['project']} has no gitlabCI integration with job_name {data.get('job_name')!r}", 403)
    job = gitlab_job_named(host, project_id, data['commit_id'], data['job_name'])
    # It starts code in CI: recorded whether GitLab accepts or not
    meta = {"repo": str(data.get('project_id'))[:200], "commit": str(data['commit_id'])[:100], "job_id": job['id'], "host": host.url}
    try:
      # https://docs.gitlab.com/ee/api/jobs.html#run-a-job
      r = host.api('POST', f"/projects/{project_id}/jobs/{job['id']}/play")
    except Exception as e:
      audit('ci.gitlab_job_play', 'gitlab_job', job['id'], str(job['name'])[:200], project_id=data['project'], meta={**meta, "status": "error", "error": str(e)[:300]})
      db_session.commit()
      raise
    audit('ci.gitlab_job_play', 'gitlab_job', job['id'], str(job['name'])[:200], project_id=data['project'], meta={
      **meta, "status": "started" if r.ok else "refused", "status_code": r.status_code,
    })
    db_session.commit()
    return r.content, r.status_code
  except IntegrationError as e:
    return integration_error(e)
  except Exception as e:
    logger.exception("Could not play a GitLab job")
    return jsonify({"error": f"ERROR: when playing the job: {e}"}), 500



# ==========================================
# GitHub Actions: workflow runs
# ==========================================
# qaboard.yaml: integrations: [{text: "Benchmark", githubActions: {workflow: "benchmark.yml", inputs: {...}}}]
# The web app sends {project, host, repo, commit_id, workflow, run_id?, ref?, dispatched_at?} to get the status,
# and {project, host, repo, workflow, ref, inputs} to start it.
# We use the server's token: users can only see and start the workflows of the projects they can access,
# on the project's repository, that the project's qaboard.yaml lists.

def github_workflow(data, dispatch=False):
  project_id = data.get('project')
  if not isinstance(project_id, str) or not project_id:
    raise IntegrationError("Missing `project`", 400)
  if not can('runs.act' if dispatch else 'project.read', project_id):
    raise IntegrationError("Forbidden: you need the developer role to start workflows" if dispatch else "Forbidden: You don't have permission to access this project", 403)
  project = Project.query.filter(Project.id == project_id).one_or_none()
  if not project:
    raise IntegrationError(f"Unknown project: {project_id}", 404)
  project_data = project.data or {}
  git = project_data.get('git') or {}
  config = project_data.get('qatools_config') or {}
  repo = project.id_git
  if data.get('repo') != repo:
    raise IntegrationError(f"The repository of {project_id} is {repo}", 403)
  check_project_path(repo) # e.g. org/repo
  try:
    host = git_hosts.for_repo(git, (config.get('project') or {}).get('url'))
  except ValueError as e:
    raise IntegrationError(str(e), 403)
  if host.type != 'github' or (data.get('host') and not host.matches(data['host'])):
    raise IntegrationError(f"The repository of {project_id} is on {host.url}", 403)
  if not host.token:
    raise IntegrationError(f"Missing a token for {host.url}: set it in QABOARD_GIT_HOSTS (or GITHUB_ACCESS_TOKEN)", 500)
  workflow = data.get('workflow')
  if isinstance(workflow, int) and not isinstance(workflow, bool):
    workflow = str(workflow) # workflow ids
  declared =[i for i in iter_integrations(config.get('integrations')) if isinstance(i.get('githubActions'), dict)]
  matching = [i['githubActions'] for i in declared if isinstance(workflow, str) and '/' not in workflow and matches_template(i['githubActions'].get('workflow'), workflow)]
  if not matching:
    raise IntegrationError(f"The qaboard.yaml of {project_id} has no githubActions integration with workflow {workflow!r}", 403)
  if dispatch:
    inputs = data.get('inputs') or {}
    allowed = lambda i: inputs_match(i.get('inputs') or {}, inputs) and ('ref' not in i or matches_template(i['ref'], data.get('ref')))
    if not isinstance(inputs, dict) or not any(allowed(i) for i in matching):
      raise IntegrationError(f"The inputs or ref don't match the githubActions integrations of {project_id}", 403)
  return host, repo, quote(workflow, safe='')


def iter_integrations(integrations):
  """All the integrations in qaboard.yaml, also in sub-menus"""
  for integration in integrations if isinstance(integrations, list) else []:
    if isinstance(integration, dict):
      yield integration
      yield from iter_integrations(integration.get('sub'))


def matches_template(template, value):
  """
  Is `value` what the web app could make from `template`, e.g. "bench-${project.name}.yml"?
  ${...} parts match anything. (No regular expressions: templates come from qaboard.yaml)
  """
  number = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
  if number(template) and isinstance(value, str) or isinstance(template, str) and number(value):
    return str(template) == str(value) # e.g. workflow ids
  if not isinstance(template, str) or not isinstance(value, str):
    return template == value
  literals, rest = [], template
  while '${' in rest:
    before, _, after = rest.partition('${')
    literals.append(before)
    _, closing, rest = after.partition('}')
    if not closing:
      return False
  if not literals:
    return template == value
  literals.append(rest)
  first, *middle, last = literals
  if len(value) < len(first) + len(last) or not value.startswith(first) or not value.endswith(last):
    return False
  position, end = len(first), len(value) - len(last)
  for literal in middle:
    position = value.find(literal, position, end)
    if position < 0:
      return False
    position += len(literal)
  return True


def inputs_match(declared, inputs):
  if not isinstance(declared, dict):
    return False
  return set(inputs) == set(declared) and all(matches_template(declared[k], v) for k, v in inputs.items())

def workflow_run_status(run):
  """A GitHub Actions run, with a status like GitLab's (that the web app knows)"""
  if not run:
    return {"status": "manual"} # no run yet
  if run['status'] == 'completed':
    status = {
      'success': 'success',
      'cancelled': 'canceled',
      'skipped': 'skipped',
      'neutral': 'skipped',
      'action_required': 'manual',
    }.get(run.get('conclusion'), 'failed') # failure, timed_out, startup_failure, stale...
  else:
    status = 'running' if run['status'] == 'in_progress' else 'pending' # queued, waiting, requested...
  return {
    "id": run['id'],
    "status": status,
    "web_url": run.get('html_url'),
    "name": run.get('display_title') or run.get('name'),
    "conclusion": run.get('conclusion'),
    "created_at": run.get('created_at'),
    "updated_at": run.get('updated_at'),
  }


def dispatched_run(host, repo, workflow, ref, dispatched_at):
  """
  The latest run started by a dispatch on this ref since `dispatched_at`, e.g. 2026-10-06T12:00:00Z.
  If someone else started the workflow on the same ref at the same time, it can be theirs.
  """
  if not isinstance(dispatched_at, str) or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', dispatched_at):
    raise IntegrationError(f"Invalid dispatched_at: {dispatched_at!r}", 400)
  r = host.api('GET', f"/repos/{repo}/actions/workflows/{workflow}/runs", params={
    "event": "workflow_dispatch",
    "branch": ref,
    "created": f">={dispatched_at}",
    "per_page": 1,
  })
  runs = r.json().get('workflow_runs') if r.ok else None
  return runs[0] if runs else None


@app.route("/api/v1/github/workflow", methods=['POST'])
@app.route("/api/v1/github/workflow/", methods=['POST'])
def github_workflow_run():
  """
  The status of the latest run of a GitHub Actions workflow for a commit.
  """
  data = request.get_json()
  try:
    host, repo, workflow = github_workflow(data)
    if data.get('run_id'):
      r = host.api('GET', f"/repos/{repo}/actions/runs/{quote(str(data['run_id']), safe='')}")
      r.raise_for_status()
      run = r.json()
    elif data.get('dispatched_at') and data.get('ref'):
      # We started it, but didn't find it yet: on the branch's latest commit, maybe not this one
      run = dispatched_run(host, repo, workflow, data['ref'], data['dispatched_at'])
      if not run:
        return jsonify({"status": "pending", "dispatched_at": data['dispatched_at']})
    else:
      # https://docs.github.com/en/rest/actions/workflow-runs#list-workflow-runs-for-a-workflow
      r = host.api('GET', f"/repos/{repo}/actions/workflows/{workflow}/runs", params={"head_sha": data['commit_id'], "per_page": 1})
      r.raise_for_status()
      runs = r.json()['workflow_runs']
      run = runs[0] if runs else None
    return jsonify(workflow_run_status(run))
  except IntegrationError as e:
    return integration_error(e)
  except Exception as e:
    return jsonify({"error": f'Error: {e}'}), 500


@app.route("/api/v1/github/workflow/dispatch", methods=['POST'])
@app.route("/api/v1/github/workflow/dispatch/", methods=['POST'])
@login_required
def github_workflow_dispatch():
  """
  Starts a GitHub Actions workflow (it needs a `workflow_dispatch` trigger) on a branch or tag.
  """
  if refused := server_actions.refusal('ci_jobs'):
    return refused
  data = request.get_json()
  try:
    host, repo, workflow = github_workflow(data, dispatch=True)
    if not isinstance(data.get('ref'), str) or not data['ref']:
      raise IntegrationError("Missing `ref`: the branch or tag to run the workflow on", 400)
    dispatched_at = f"{datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=10):%Y-%m-%dT%H:%M:%SZ}"
    # It starts code in CI: recorded whether GitHub accepts or not
    meta = {"repo": repo, "ref": data['ref'][:200], "inputs": capped(data.get('inputs') or {}, items=20), "host": host.url}
    target = ('github_workflow', data['workflow'], f"{repo}: {data['workflow']}"[:200])
    try:
      # https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event
      r = host.api('POST', f"/repos/{repo}/actions/workflows/{workflow}/dispatches", json={
        "ref": data['ref'],
        "inputs": data.get('inputs') or {},
      })
    except Exception as e:
      audit('ci.github_workflow_dispatch', *target, project_id=data['project'], meta={**meta, "status": "error", "error": str(e)[:300]})
      db_session.commit()
      raise
    event = audit('ci.github_workflow_dispatch', *target, project_id=data['project'], meta={
      **meta, "status": "started" if r.ok else "refused", "status_code": r.status_code,
    })
    db_session.commit()
    if not r.ok:
      return r.content, r.status_code
    # GitHub doesn't tell us which run it started: we look for it for a few seconds
    for _ in range(8):
      time.sleep(1.5)
      run = dispatched_run(host, repo, workflow, data['ref'], dispatched_at)
      if run:
        # which run it started, likely (see dispatched_run)
        update_meta(event, run_id=run['id'], run_url=run.get('html_url'))
        db_session.commit()
        return jsonify(workflow_run_status(run))
    # The web app sends it back when it asks for the status, and we look again
    return jsonify({"status": "pending", "dispatched_at": dispatched_at})
  except IntegrationError as e:
    return integration_error(e)
  except Exception as e:
    logger.exception("Could not start a GitHub Actions workflow")
    return jsonify({"error": f"ERROR: when starting the workflow: {e}"}), 500


@app.route("/api/v1/jenkins/build", methods=['POST'])
@app.route("/api/v1/jenkins/build/", methods=['POST'])
def jenkins_build():
  """
  Get the status of a Jenkins build, with the server's Jenkins credentials: who can start builds can check them
  (jenkins_trigger_access), on the Jenkins hosts (jenkins_status_url_allowed). Only the status is sent back.
  """
  data = request.get_json(silent=True)
  if not isinstance(data, dict):
    return jsonify({"error": "Expected a JSON object"}), 400
  if forbidden := jenkins_trigger_access(data, checking=True):
    return forbidden
  url = jenkins_build_status_url(data)
  if not isinstance(url, str) or not jenkins_status_url_allowed(url):
    return jsonify({"error": f"ERROR: {url} is not on a Jenkins server QA-Board has credentials for (with the scheme and port of the Jenkins jobs projects use)"}), 403
  credentials = jenkins_hostname_credentials(url)
  if not credentials:
    return jsonify({"error": f"ERROR: QA-Board has no credentials for the Jenkins server {urlparse(url).hostname}, to check {url}. Admins add it in Admin → Settings → Jenkins."}), 403
  try:
    r = jenkins_get(url, credentials)
  except Exception as e:
    logger.warning("Could not check the Jenkins build %s: %s", url_for_logs(url), type(e).__name__)
    return jsonify({"error": f"ERROR: checking the build status: could not reach {urlparse(url).hostname} ({type(e).__name__})"}), 500
  try:
    build_data = r.json()
    if not isinstance(build_data, dict) or not ('building' in build_data or is_queue_item(build_data)):
      raise ValueError("not a build")
  except Exception as e:
    # never the body: it's whatever the URL answers, read with the server's credentials
    logger.warning("%s: HTTP %s, not a Jenkins build: %s", url_for_logs(url), r.status_code, e)
    return jsonify({"error": f"ERROR: malformed Jenkins response, when checking the build status: HTTP {r.status_code} ({r.headers.get('Content-Type')}) from {url}, not a Jenkins build's JSON"}), 500
  if is_queue_item(build_data):
    # Still in Jenkins' queue when the trigger stopped waiting: once Jenkins started it, its build
    executable = build_data.get('executable')
    build_url = executable.get('url') if isinstance(executable, dict) else None
    if build_data.get('cancelled'):
      return jsonify({"status": "canceled", "allow_failure": False, "url": url})
    if not isinstance(build_url, str) or not build_url:
      # `url` again: the web app keeps checking it
      return jsonify({"status": "BLOCKED" if build_data.get('blocked') else "STUCK" if build_data.get('stuck') else "pending",
                      "allow_failure": False, "url": url, "why": str(build_data.get('why') or '')[:300] or None})
    build_url = jenkins_same_host(urljoin(url, build_url), url)
    build_json_url = jenkins_build_status_url({"web_url": build_url})
    if not jenkins_status_url_allowed(build_json_url):
      return jsonify({"error": f"ERROR: Jenkins started the build at {build_url}, where QA-Board doesn't send its credentials"}), 403
    try:
      r = jenkins_get(build_json_url, credentials)
      build_data = r.json()
      if not isinstance(build_data, dict) or 'building' not in build_data:
        raise ValueError("not a build")
    except Exception as e:
      logger.warning("Could not check the Jenkins build %s: %s", url_for_logs(build_json_url), type(e).__name__)
      return jsonify({"error": f"ERROR: checking the build status: {build_url} didn't answer with a Jenkins build ({type(e).__name__})"}), 500
    url = build_json_url
  status, allow_failure = jenkins_status(build_data)
  if status is None:
    return jsonify({"error": f"ERROR: unknown Jenkins result: {str(build_data.get('result'))[:50]}"}), 500
  return jsonify({
    "status": status,
    "allow_failure": allow_failure,
    # the build's page, not its JSON
    "web_url": re.sub(r"api/json/?$", "", url),
  })


def is_queue_item(data: dict) -> bool:
  """A Jenkins queue item (/queue/item/N/api/json): builds have `building`, queue items `why`, `executable`..."""
  return 'building' not in data and any(k in data for k in ('executable', 'why', 'cancelled', 'buildable', 'inQueueSince'))


def jenkins_get(url, credentials, tries=4):
  """GET a Jenkins JSON URL, again after a second when Jenkins doesn't answer (it can be unstable)"""
  for attempt in range(tries):
    try:
      # not redirects: they could go anywhere, with the credentials
      return requests.get(url, timeout=(60, 3.5*60), allow_redirects=False, **credentials)
    except Exception:  # requests' errors, and whatever an unstable Jenkins makes it raise
      if attempt == tries - 1:
        raise
      time.sleep(1)


# https://javadoc.jenkins-ci.org/hudson/model/Result.html => the statuses of the web app's tags (GitLab's, and these)
JENKINS_RESULTS = {'SUCCESS': 'success', 'UNSTABLE': 'UNSTABLE', 'FAILURE': 'failed', 'NOT_BUILT': 'NOT_BUILT', 'ABORTED': 'ABORTED'}

def jenkins_status(build_data: dict):
  """(status, allow_failure) of a Jenkins build's JSON; (None, False) for a result we don't know"""
  if build_data.get('building'):
    return "running", False
  result = build_data.get('result')
  if not result:
    return "canceled", False
  if result not in JENKINS_RESULTS:
    return None, False
  return JENKINS_RESULTS[result], result == 'UNSTABLE'



@app.route("/api/v1/jenkins/build/trigger", methods=['POST'])
@app.route("/api/v1/jenkins/build/trigger/", methods=['POST'])
def jenkins_build_trigger():
  """
  Trigger a Jenkins build, with the server's Jenkins credentials.
  The web app and `qa`'s Jenkins runner say which project: then only its developers can (signed in, or with a token).
  `qa` can also call it without a user, like it sends results (unless ingest.auth is "token"): then only for the
  Jenkins jobs that the project's qaboard.yaml lists.
  """
  if refused := server_actions.refusal('ci_jobs'):
    return refused
  data = request.get_json(silent=True)
  if not isinstance(data, dict):
    return jsonify({"error": "Expected a JSON object"}), 400
  if forbidden := jenkins_trigger_access(data):
    return forbidden
  project_id = data.get('project') if isinstance(data.get('project'), str) else None
  # ${secrets.X}, e.g. the job's `token`: the project's integration it was made from, rebuilt with the secrets
  secrets, label = None, str(data.get('build_url'))[:200]
  if project_secrets.sends_secrets(data):
    if refused := secrets_refusal(project_id):
      return refused
    try:
      secrets = project_secrets.resolve(project_id or '', data, trusted_integrations(project_id), 'jenkins', ignore=('project', 'wait'))
      build_url = secrets.value.get('build_url')
      secrets.check_host(urlparse(build_url).hostname if isinstance(build_url, str) else None)
    except project_secrets.SecretError as e:
      return jsonify({"error": e.message, "reason": e.reason}), e.status
    label = str(secrets.integration['jenkins'].get('build_url'))[:200]
    audit('project_secret.use', 'project_secret', ','.join(sorted(secrets.rows)), str(secrets.integration.get('text') or label)[:200],
          project_id=project_id, meta={"integration": "jenkins", "secrets": sorted(secrets.rows), "host": urlparse(build_url).hostname})
    secrets.mark_used(g.actor.user)
    db_session.commit()
    data = secrets.value
  response = trigger_jenkins_build(data)
  if not isinstance(response, tuple): # started
    audit('jenkins.build', 'jenkins_job', None, label, project_id=project_id, meta={"cause": str(data.get('cause'))[:200]})
    db_session.commit()
  if secrets is not None:
    # the queue item lists the build's parameters, errors quote the job
    body = response[0] if isinstance(response, tuple) else response
    body.set_data(project_secrets.scrub(body.get_data(), secrets.values))
  return response


JENKINS_TOKEN_HELP = (
  "With `qa`: run `qa auth login`, or set QABOARD_TOKEN in CI. "
  "Scripts that call /api/v1/jenkins/build/trigger directly: send a token with the \"act\" scope "
  "(web app: Settings > Access tokens) in an `Authorization: Bearer <token>` header, "
  "or add the job to the project's qaboard.yaml."
)

def is_anonymous_jenkins_job(build_url) -> bool:
  """The admins allow this job without a token, for now (jenkins.anonymous_jobs): its path contains one of the texts"""
  path = urlparse(build_url.strip()).path
  return any(pattern == '*' or pattern in path for pattern in setting('jenkins.anonymous_jobs') if pattern)

def jenkins_jobs_owner(project_id):
  return f"the qaboard.yaml of {project_id}" if project_id else "the projects' qaboard.yaml"


def batch_token_jenkins_limits(data, project_id, checking):
  """
  A batch token (tokens.mint_for_batch) starts the Jenkins builds of the windows runner for its batch: of its project
  and commit, and only the jobs their qaboard.yaml lists, never any job on the Jenkins hosts we have credentials for.
  It checks the status of those jobs' builds only (batch_token_jenkins_status_limits).
  None if it can (or it's not a batch token), else the response to return.
  """
  from .. import tokens
  from ..actor import batch_token_refused
  token = g.actor.token
  if not tokens.is_batch_token(token):
    return None
  if checking:
    return batch_token_jenkins_status_limits(data, project_id)
  commit_id = data.get('commit') if isinstance(data.get('commit'), str) else None
  build_url = data.get('build_url')
  if not project_id or not tokens.batch_allows(token, project_id, commit_id, any_batch=True):
    return batch_token_refused("start Jenkins builds outside of its project and commit")
  # not the batches' qaboard.yaml: the token sends its batch's
  if not isinstance(build_url, str) or not is_declared_jenkins_job(build_url, project_id, commit_id, with_batches=False):
    return batch_token_refused(f"start Jenkins jobs that {jenkins_jobs_owner(project_id)} doesn't list (runners.jenkins.build_url, or jenkins integrations)")
  return None


def jenkins_build_status_url(data):
  """
  The JSON URL of the build whose status jenkins_build reads, from what the trigger answered (or the windows runner
  sends): the build's `web_url` once Jenkins started it, else its queue item's `url`
  """
  url = data.get('build_url', data.get('web_url')) if ("build_url" in data or "web_url" in data) else data.get('url')
  if isinstance(url, str) and url and "/api/json" not in url:
    url = f"{url.rstrip('/')}/api/json"
  return url


def batch_token_jenkins_status_limits(data, project_id):
  """
  A batch token checks the status of the builds of the Jenkins jobs it may start (batch_token_jenkins_limits): of its
  project's (or the sub-project's it says), at its commit. Older `qa` don't say the project: the token's.
  """
  from .. import tokens
  from ..actor import batch_token_refused
  token = g.actor.token
  commit_id = (token.data or {}).get('commit')
  if not project_id or not tokens.batch_allows(token, project_id, commit_id, any_batch=True):
    project_id = (token.data or {}).get('project')
  url = jenkins_build_status_url(data)
  # a build: <job>/<number>/api/json
  match = re.fullmatch(r'(?P<job>.+)/\d+/api/json', url.strip()) if isinstance(url, str) else None
  if match is None or not is_declared_jenkins_job(match.group('job'), project_id, commit_id, with_batches=False):
    return batch_token_refused(f"check Jenkins builds of jobs that {jenkins_jobs_owner(project_id)} doesn't list (runners.jenkins.build_url, or jenkins integrations)")
  return None


def jenkins_trigger_access(data, checking=False):
  """None if the caller can start this Jenkins build (`checking`: check builds' status), else the response to return"""
  verb = "check" if checking else "start"
  project_id = data.get('project') if isinstance(data.get('project'), str) and data.get('project') else None
  actor = g.get('actor')
  if actor is not None and actor.user is not None:
    if actor.token is not None and not (actor.has_scope('act') or actor.has_scope('ingest')):
      return jsonify({"error": f"This token can't {verb} Jenkins builds: it needs the \"act\" or \"ingest\" scope.", "reason": "missing_scope", "required": "act"}), 403
    if refused := batch_token_jenkins_limits(data, project_id, checking):
      return refused
    if project_id:
      if not actor.allows_project(project_id):
        return jsonify({"error": f"This token can't access {project_id}.", "reason": "token_project"}), 403
      # qa's CI tokens may only have the ingest scope
      return require_project_access(None, project_id, 'runs.act' if actor.has_scope('act') else 'runs.ingest')
    return None
  mode = setting('ingest.auth')
  if mode == 'token':
    return jsonify({
      "error": f"This server only {verb}s Jenkins builds for signed-in users: run `qa auth login`, or set QABOARD_TOKEN in CI.",
      "reason": "ingest_token_required",
    }), 403
  build_url = data.get('build_url')
  if not checking and isinstance(build_url, str) and not is_declared_jenkins_job(build_url, project_id, data.get('commit')):
    if is_anonymous_jenkins_job(build_url):
      g.qaboard_warning = (
        f"This Jenkins job isn't in {jenkins_jobs_owner(project_id)}: it was started without a token because the server "
        "allows it for now (jenkins.anonymous_jobs). It will soon require a token. " + JENKINS_TOKEN_HELP
      )
      return None
    return jsonify({
      "error": f"Without signing in, QA-Board only starts the Jenkins jobs of {jenkins_jobs_owner(project_id)} (runners.jenkins.build_url, or jenkins integrations). " + JENKINS_TOKEN_HELP,
      "reason": "sign_in_required",
    }), 403
  if mode == 'warn':
    g.qaboard_warning = f"This Jenkins build was {'checked' if checking else 'started'} without a token. This server will soon require one: run `qa auth login`, or set QABOARD_TOKEN in CI."
  return None


def jenkins_jobs(config):
  """The Jenkins jobs a qaboard.yaml lists: its runner's, and its integrations'"""
  if not isinstance(config, dict):
    return
  runners = config.get('runners')
  jenkins_runner = runners.get('jenkins') if isinstance(runners, dict) else None
  if isinstance(jenkins_runner, dict):
    yield jenkins_runner.get('build_url')
  for integration in iter_integrations(config.get('integrations')):
    if isinstance(integration.get('jenkins'), dict):
      yield integration['jenkins'].get('build_url')


# Without a project, we look at all the projects: qa batch can start hundreds of builds
_declared_jenkins_jobs: dict = {"at": None, "build_urls": set()}

def jenkins_configs():
  """What jenkins_jobs reads of each project's configuration: with all of it, each server process would keep the memory it took"""
  config = Project.data['qatools_config']
  for runners, integrations in db_session.query(config['runners'], config['integrations']):
    yield {"runners": runners, "integrations": integrations}

def declared_jenkins_jobs() -> set:
  """The Jenkins jobs of all the projects' qaboard.yaml, read again every few minutes"""
  if _declared_jenkins_jobs["at"] is None or time.time() - _declared_jenkins_jobs["at"] > 300:
    _declared_jenkins_jobs["build_urls"] = {
      url.strip().rstrip('/')
      for config in jenkins_configs()
      for url in jenkins_jobs(config) if isinstance(url, str)
    }
    _declared_jenkins_jobs["at"] = time.time()
  return _declared_jenkins_jobs["build_urls"]

def is_declared_jenkins_job(build_url, project_id=None, commit_id=None, with_batches=True):
  normalize = lambda url: url.strip().rstrip('/')
  if project_id:
    configs = [config for _, config in configs_of(project_id, commit_id if isinstance(commit_id, str) else None, with_batches=with_batches)]
    build_urls = {normalize(url) for config in configs for url in jenkins_jobs(config) if isinstance(url, str)}
  else:
    build_urls = declared_jenkins_jobs()
  return any(matches_template(declared, normalize(build_url)) for declared in build_urls)


DEFAULT_PORTS = {'http': 80, 'https': 443}

def url_origin(url):
  """(scheme, hostname, port), None for URLs that aren't http(s), or have credentials"""
  parsed = urlparse(url)
  try:
    port = parsed.port or DEFAULT_PORTS.get(parsed.scheme)
  except ValueError: # e.g. a port that isn't a number, or a ${template}
    return None
  if parsed.scheme not in DEFAULT_PORTS or not parsed.hostname or parsed.username or parsed.password:
    return None
  return parsed.scheme, parsed.hostname, port

def jenkins_status_url_allowed(url) -> bool:
  """
  We send the Jenkins servers' credentials (jenkins.servers) to their hosts, on the default port of http(s), or with the
  scheme and port of a Jenkins job of the projects' qaboard.yaml (on one of those hosts): not to other services on the same machines.
  """
  origin = url_origin(url)
  servers = jenkins_credentials()
  if origin is None or origin[1] not in servers:
    return False
  scheme, _, port = origin
  if port == DEFAULT_PORTS[scheme]:
    return True
  declared = [url_origin(job) for job in declared_jenkins_jobs()]
  return any(d is not None and d[1] in servers and (d[0], d[2]) == (scheme, port) for d in declared)


def jenkins_build_url_allowed(build_url, project_id=None, commit_id=None) -> bool:
  """
  Where we send the Jenkins credentials to start a build: the Jenkins hosts, on the default port of http(s) or the
  scheme and port of the projects' Jenkins jobs (jenkins_status_url_allowed), or a job of the project's qaboard.yaml,
  e.g. with a templated port.
  """
  if not isinstance(build_url, str) or url_origin(build_url) is None:
    return False
  if jenkins_status_url_allowed(build_url):
    return True
  return isinstance(project_id, str) and bool(project_id) and is_declared_jenkins_job(build_url, project_id, commit_id)


# A job's URL: .../job/<name>, maybe in folders (/job/a/job/b) or views (/view/v/job/a), after Jenkins' root URL (its
# context path, e.g. /jenkins in https://ci/jenkins/job/x)
JENKINS_JOB_PATH = re.compile(r'(?P<root>(?:/[^/]+)*?)(?:/view/[^/]+)*(?:/job/[^/]+)+/?')


def jenkins_job_root(path: str):
  """The context path before a Jenkins job's path ('' at the server's root), None if `path` isn't a job's"""
  match = JENKINS_JOB_PATH.fullmatch(path or '')
  return match.group('root') if match else None


def jenkins_roots(project_id=None, commit_id=None) -> set:
  """The context paths of the Jenkins jobs projects list ('' for jobs at the server's root)"""
  urls = set(declared_jenkins_jobs())
  if isinstance(project_id, str) and project_id:
    urls |= {url for _, config in configs_of(project_id, commit_id if isinstance(commit_id, str) else None) for url in jenkins_jobs(config) if isinstance(url, str)}
  roots = {''}
  for url in urls:
    root = jenkins_job_root(urlparse(url.strip()).path)
    if root and '${' not in root:
      roots.add(root)
  return roots


def jenkins_job_url_problem(build_url, project_id=None, commit_id=None):
  """
  None if `build_url` is a Jenkins job's URL, else why not. We add /buildWithParameters (or /build) and POST there with
  the server's Jenkins credentials: anything else (a query string, `..`, a path that isn't a job's) would reach other
  Jenkins endpoints with them, e.g. the script console. Jobs under a context path (/jenkins/job/x) need a project's
  qaboard.yaml to list a job under it.
  """
  parsed = urlparse(build_url.strip())
  if parsed.query or parsed.fragment or parsed.params or '?' in build_url or '#' in build_url or '\\' in build_url:
    return "it has a query string or a fragment: Jenkins jobs' parameters go in `params`"
  segments = [unquote(segment) for segment in parsed.path.split('/')]
  if any(segment in ('.', '..') or '/' in segment or '\\' in segment for segment in segments):
    return "its path has . or .. segments"
  root = jenkins_job_root(parsed.path)
  if root is None:
    return "it's not a Jenkins job's URL (…/job/<name>)"
  if root not in jenkins_roots(project_id, commit_id):
    return f"QA-Board knows no Jenkins jobs under {root}/: list one in a project's qaboard.yaml (runners.jenkins.build_url, or a jenkins integration)"
  return None


def trigger_jenkins_build(data, declared=False):
  """
  Triggers a Jenkins build, waits a little for Jenkins to start it, and returns the response and its status code.
  data: {build_url, params|parameters?, token?, cause?, project?, commit?, wait?}
  wait: false answers with the queue item as soon as Jenkins queued the build, for clients that follow it with
  jenkins_build (the web app). Not the default: the windows runner takes "pending" for the end of the build.
  declared: the job comes from the project's qaboard.yaml (recreate_artifacts), not from the client.
  """
  server_actions.require('ci_jobs')
  if 'build_url' not in data:
      return jsonify({"error": f"ERROR: the integration is missing `build_url` (in your qaboard.yaml)"}), 400
  if not isinstance(data['build_url'], str):
      return jsonify({"error": "ERROR: `build_url` must be a URL"}), 400
  credentials = jenkins_hostname_credentials(data['build_url'])
  if not credentials:
    return jsonify({"error": f"ERROR: QA-Board has no credentials for the Jenkins server {urlparse(data['build_url']).hostname}, to trigger {data['build_url']}. Admins add it in Admin → Settings → Jenkins."}), 403
  # the credentials only go to the Jenkins servers, not to other services on the same hosts
  if not (url_origin(data['build_url']) is not None if declared else jenkins_build_url_allowed(data['build_url'], data.get('project'), data.get('commit'))):
    return jsonify({"error": f"ERROR: {data['build_url']} is not a Jenkins job QA-Board can start: use http(s) on the default port, or the scheme and port of the Jenkins jobs in the projects' qaboard.yaml."}), 403
  if not declared and (problem := jenkins_job_url_problem(data['build_url'], data.get('project'), data.get('commit'))):
    return jsonify({"error": f"ERROR: {data['build_url']} is not a Jenkins job QA-Board can start: {problem}."}), 403
  build_url = re.sub("/$", "", data['build_url'])
  params = {
    "cause": data.get('cause', "Triggered via QA-Board"),
    # the docs used to say `parameters`
    **(data.get('params') or data.get('parameters') or {}),
  }
  # The job's token ("Trigger builds remotely"): the integration's, else the server's JENKINS_BUILD_TOKEN.
  # `token: null` or "" sends none (the Windows runner sends null when it has no token).
  token = data["token"] if "token" in data else jenkins_build_token()
  if token:
    params["token"] = token

  def post(build_trigger_url):
    # Jenkins answers "201 Created" with the queue item in `location`. We don't follow redirects:
    # they lead to HTML pages (login, job page...) and would hide what went wrong.
    return requests.post(build_trigger_url, params=params, allow_redirects=False, timeout=60, **credentials)
  build_trigger_url = f"{build_url}/buildWithParameters"
  try:
    r_build = post(build_trigger_url)
    # Jenkins refuses buildWithParameters for jobs without parameters, but only tells admins why:
    # others get "A problem occurred while processing the request"
    if not r_build.ok and not jenkins_job_is_parameterized(build_url, credentials):
      build_trigger_url = f"{build_url}/build"
      r_build = post(build_trigger_url)
  except Exception as e:
      # not the exception: requests puts the URL in its text, with the job's token
      logger.warning("Could not trigger the Jenkins build %s: %s", url_for_logs(build_trigger_url), type(e).__name__)
      return jsonify({"error": f"ERROR: When triggering job: could not reach {urlparse(build_trigger_url).hostname} ({type(e).__name__})"}), 500

  if not 200 <= r_build.status_code < 300 or 'location' not in r_build.headers:
      return jsonify({"error": f"ERROR: Jenkins did not queue the build: {jenkins_error(r_build, build_trigger_url)}"}), 500
  build_queue_location = f"{r_build.headers['location']}/api/json".replace("//api/json", "/api/json")

  def ensure_absolute(url):
    # in some cases jenkins will return a relative location
    if '://' not in url:
      url_info = urlparse(build_url)
      if not url.startswith('/'):
        url = f"/{url}" 
      url = f"{url_info.scheme}://{url_info.netloc}{url}"
    return jenkins_same_host(url, build_url)

  build_queue_location = ensure_absolute(build_queue_location)
  if data.get('wait') is False:
    return jsonify({"status": "pending", "url": build_queue_location})
  time.sleep(5) # jenkins' "quiet period"
  sleep_total = 5
  error = None
  web_url = None
  while not web_url and sleep_total < 30:
    try:
      r_get = requests.get(
        build_queue_location,
        timeout=60,
        **credentials,
      )
      r_get.raise_for_status()
      error = None
    except Exception as e:
      error = str(e)
    try:
      web_url = r_get.json()['executable']['url']
    except Exception as e:
      try:
        why = r_get.json().get('why')
      except Exception:
        why = None
      logger.debug("Jenkins hasn't started the build in %s yet (%s): %s", url_for_logs(build_queue_location), type(e).__name__, why)
    time.sleep(0.5)
    sleep_total = sleep_total + 0.5
  if error:
    return jsonify({"error": error}), 500
  response = {
    "status": 'pending',
    **r_get.json(),
  }
  if 'url' not in response:
    response['url'] = build_queue_location
  response['url'] = ensure_absolute(response['url'])
  try:
    if r_get.json().get('executable', {}).get('url'):
      response['web_url'] = ensure_absolute(r_get.json()['executable']['url'])
  except Exception:
    pass
  return jsonify(response)
