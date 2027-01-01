"""
Who is calling: resolved once per request, before the endpoints run, as `flask.g.actor`.

- A bearer token (`Authorization: Bearer qab_pat_…`) wins. A token that can't be used is refused with a 401 that
  says why, in every mode: silently ignoring a broken credential would hide the problem.
  `?token=` is only accepted for GET requests (URLs end up in access logs).
- Else the session cookie (flask-login, or the SAML session).
- Else nobody.

Token requests never open a session. With `auth.require_sign_in`, anonymous API requests get a 401, except
the endpoints in PUBLIC_ENDPOINTS. Writes authenticated by cookies must come from our own origin (CSRF).
The endpoints then check what the actor may do (api/auth.py: login_required, admin_required...).
"""
import logging
import os
import datetime
from backend import clock
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING, Optional
from urllib.parse import urlparse

from flask import request, g, jsonify, session, current_app
from flask.sessions import SecureCookieSessionInterface

from .settings import setting
from . import tokens as tokens_lib
from .oauth import is_mcp_token

if TYPE_CHECKING:
  from .models import Token, User

logger = logging.getLogger(__name__)


# How often we save when a token was last used
LAST_USED_EVERY = datetime.timedelta(minutes=5)

# Endpoints anonymous users can call when the server requires signing in
PUBLIC_ENDPOINTS = {
  'get_site_config', 'health',
  # the API's description and its docs page: they describe the API, not the data
  'openapi_json', 'api_docs', 'api_docs_redirect',
  # signing in
  'get_current_user', 'auth_post', 'signup', 'logout', 'saml_auth', 'device_code', 'device_token', 'token_exchange',
  'sign_in_providers', 'oidc_start', 'oidc_callback', 'my_access_request',
  # first sign-ins with public providers choosing their user name (backend/sign_in/pending_signup.py)
  'pending_signup_info', 'check_pending_signup_name', 'create_pending_signup',
  # local sign-ups confirming their email (backend/sign_in/email_verification.py)
  'verify_email', 'resend_verification_email', 'continue_signup',
  # "Forgot your password?" (backend/sign_in/password_reset.py)
  'request_password_reset', 'check_password_reset', 'reset_password',
  # apps getting tokens for users (backend/oauth.py): the consent page needs a user, the apps authenticate themselves
  'oauth_authorize', 'oauth_token', 'oauth_revoke',
  # a new server's first admin (backend/first_admin.py)
  'setup_status', 'setup_first_admin',
  # nginx asks it whether users may read files, it answers 401 itself; where to open them (QABOARD_FILES_URL), and
  # the files hosts' sign-in, which only answers there (backend/files_host.py)
  'authorize_files', 'open_file', 'files_host_sign_in',
  # the image server, with its own secret (backend/image_server.py)
  'image_server_object',
}
# The `qa` CLI sends results there: open unless ingest.auth is "token"
INGEST_ENDPOINTS = {
  ('new_output_webhook', 'POST'), ('update_batch', 'POST'), ('api_ci_commit', 'POST'),
  # usage events from the web app and the CLI (backend/usage.py), with the CLI's unverified user name
  ('usage_events', 'POST'),
}
SAFE_METHODS = {'GET', 'HEAD', 'OPTIONS'}
# The one endpoint tokens for images are for: where nginx asks who can read an image (api/files.py)
IMAGES_TOKEN_ENDPOINT = 'authorize_files'
# What an agent's token calls (api/agents.py)
SCOPE_AGENT = 'agent'
AGENT_ENDPOINTS = {'agent_claim', 'agent_report', 'agent_params_report', 'agent_export_report'}
# What the token an agent gets with an export it claims calls (api/export_agents.py): the export's plan, its files,
# its report files. Each checks the export is the token's, and still the agent's to write
EXPORT_TOKEN_ENDPOINTS = {'agent_export_plan', 'agent_export_file', 'agent_export_report_files'}
# What a connected app's token for QA-Board's MCP server calls (oauth.is_mcp_token): what the MCP server (`qa mcp
# --http`) calls with it for its tools (qaboard/evidence*.py: tests/test_oauth.py checks they're all here), and the
# check nginx makes for the runs' files and images it reads
MCP_TOKEN_ENDPOINTS = {
  'get_current_user', 'get_site_config', 'get_projects', 'get_project', 'list_milestones',
  'get_commits', 'api_ci_commit', 'compare_commit', 'get_batches', 'list_batches',
  'get_output', 'get_output_manifest', 'get_rois', 'image_access',
  'get_runs', 'get_experiments', 'get_branches', 'list_inputs',
  'authorize_files', 'object_location',
}

# What the tokens of the batches QA-Board starts (tokens.mint_for_batch) can change: their batch's results, checked
# by each endpoint (batch_token_limits). Not commits: only `qa save-artifacts` sends them, never a batch.
BATCH_TOKEN_ENDPOINTS = {
  'new_output_webhook', 'report_output_progress', 'add_output_metrics', 'upload_output_file', 'authorize_upload',
  # where the run's files go when its project has a bucket, and its files sent in parts
  'plan_upload', 'plan_upload_parts', 'complete_upload_parts', 'abort_upload_parts',
  # run.log_artifact() lists the run's files again
  'refresh_output_manifest',
  'update_batch', 'append_submission_log',
  # the windows runner starts runs with Jenkins builds
  'jenkins_build_trigger', 'jenkins_build',
  'usage_events', 'revoke_token', 'logout',
  # it changes nothing: qaboard.annotations.find(), a POST because the list of inputs can be long
  'find_annotations',
}
# ... and what they read: what `qa` and the SDK read from a batch's runs, in the token's project (and its
# sub-projects: a monorepo's batch runs theirs). Not their user's own data (tokens, sessions, apps...), nor the
# project's settings, members or audit log: the code of the commit a batch runs holds the token.
BATCH_TOKEN_READS = {
  'get_site_config', 'health', 'get_current_user',
  # commits and runs: `qa batch` (the runs already there), `qa optimize`, `qa check-bit-accuracy`, `qa gate`, qaboard.runs()
  'api_ci_commit', 'compare_commit', 'get_output', 'get_output_manifest',
  # qaboard.runs(project=, experiment=): runs across commits (qaboard/results.py)
  'get_runs', 'get_experiments',
  # files under /s/, as nginx asks (runs' files and manifests, a commit's artifacts), and the list of a commit's artifacts
  'authorize_files', 'object_location', 'get_commit_artifacts',
  # qaboard.artifacts()
  'get_project_artifacts',
  # qaboard.inputs(), input collections
  'list_inputs', 'get_input', 'list_collections', 'read_collection', 'collection_inputs', 'resolve_collection',
  # the annotations of these inputs, that runs compare their results with
  'list_annotation_sets', 'input_annotations',
  # inputs in the buckets the project connected for them: what is there, and URLs to download a run's input (qaboard/bucket_inputs.py)
  'list_input_buckets', 'list_input_bucket_files', 'sign_input_bucket_files',
  # qa doctor
  'project_access', 'project_storage_destination',
}


@dataclass
class Actor:
  user: Optional["User"] = None
  token: Optional["Token"] = None
  # who acts without a user, in the audit log, e.g. "qaboard-admin"
  label: Optional[str] = None

  @property
  def via(self) -> str:
    if self.token is not None:
      return 'token'
    return 'session' if self.user is not None else 'anonymous'

  @property
  def is_authenticated(self) -> bool:
    return self.user is not None

  @property
  def is_admin(self) -> bool:
    from .admins import is_admin
    return self.user is not None and is_admin(self.user)

  @property
  def acts_as_admin(self) -> bool:
    """
    Whether to use admin powers beyond a project owner's (other users' things, the instance's settings): an admin's
    session, or an admin's token with the "admin" scope. Their other tokens are their own, like anyone's.
    """
    return self.is_admin and self.has_scope('admin')

  def has_scope(self, scope: str) -> bool:
    """Sessions can do everything their user can, tokens only what their scopes say"""
    if self.user is None:
      return False
    if self.token is None:
      return True
    return scope in tokens_lib.scopes_of(self.token)

  @property
  def limited_to_projects(self) -> bool:
    """Whether the request's token is restricted to some projects: it's not for what outlives it, or goes beyond them"""
    return self.token is not None and bool(self.token.projects)

  def allows_project(self, project_id: Optional[str]) -> bool:
    """Tokens can be restricted to some projects. A project's service accounts never reach outside of it."""
    if self.token is None:
      return True
    from .service_accounts import allows_project
    return tokens_lib.matches_project(self.token.projects or [], project_id) and allows_project(self.user, project_id)

  def submitted_by(self) -> Optional[dict]:
    """Who really sent results, saved with runs, batches and commits"""
    if self.user is None:
      return None
    info = {"user_id": self.user.id, "user_name": self.user.user_name, "via": self.via}
    if self.token is not None:
      info.update(token_id=self.token.id, token_name=self.token.name)
    return info


def error(status: int, reason: Optional[str], message: Optional[str], **extra):
  return jsonify({"error": message, "reason": reason, **extra}), status


def batch_token_refused(what: str):
  """The 403 of a batch token (tokens.mint_for_batch) used outside of its batch. `what` it tried, e.g. "send these results"."""
  token = g.actor.token
  return error(403, tokens_lib.BATCH_TOKEN_REFUSAL,
               f"This is the token of a batch QA-Board started: it can't {what}. It only sends the results of {tokens_lib.batch_description(token)}.")


def batch_token_limits(project_id: Optional[str], hexsha: Optional[str], batch_label: Optional[str] = None, any_batch: bool = False, what: str = "send these results"):
  """
  None, unless the request comes with a batch token (tokens.mint_for_batch) and this isn't its batch (tokens.batch_allows):
  then the 403 to return. For the endpoints where `qa` sends results, after ingest_access.
  """
  actor = g.get('actor')
  token = actor.token if actor is not None else None
  if not tokens_lib.is_batch_token(token) or tokens_lib.batch_allows(token, project_id, hexsha, batch_label, any_batch=any_batch):
    return None
  return batch_token_refused(what)


def is_batch_request() -> bool:
  """
  Whether the request comes with a batch token (tokens.mint_for_batch). They send their batch's results to their commit,
  which exists: they never create commits or projects, nor change what's commit- or project-wide (config, artifacts...).
  """
  actor = g.get('actor')
  return tokens_lib.is_batch_token(actor.token if actor is not None else None)


def output_batch_token_limits(output, what: str = "send results to this run"):
  """batch_token_limits for an existing run: its commit and batch, and for a redo's token one of the runs it does again"""
  actor = g.get('actor')
  if not tokens_lib.is_batch_token(actor.token if actor is not None else None):
    return None
  batch = output.batch
  if refused := batch_token_limits(batch.ci_commit.project_id, batch.ci_commit.hexsha, batch.label, what=what):
    return refused
  return None if tokens_lib.run_allowed(actor.token, output) else batch_token_refused(what)


# Sentences say what's wrong: the CLI and the web app add what to do, where they know the context (CI, a browser...)
SIGN_IN_REQUIRED = ('sign_in_required', "Sign in to do this.")
USER_ERRORS = {
  'disabled': ('user_disabled', "This account is disabled. Ask a QA-Board admin if you need it back."),
  'pending': ('user_pending', "This account is waiting for an admin's approval."),
}


def token_error(token, token_status: str):
  if token_status == 'revoked':
    return 'token_revoked', "This token was revoked."
  if token_status == 'expired':
    return 'token_expired', f"This token expired on {token.expires_at:%Y-%m-%d}."
  return 'token_idle_expired', f"This token expired after {token.idle_expiry_days} days without use."


def unauthenticated():
  """The 401 of requests without a usable user: why, if we know (e.g. a disabled account)"""
  reason, message = g.get('auth_error') or SIGN_IN_REQUIRED
  return error(401, reason, message)


def bearer_token() -> Optional[str]:
  header = request.headers.get('Authorization', '')
  if header.lower().startswith('bearer '):
    return header[7:].strip()
  return None


@cache
def _token_query():
  """Every request with a token makes it: building it takes longer than PostgreSQL's answer, so we do it once"""
  from sqlalchemy import bindparam, select
  from sqlalchemy.orm import joinedload
  from .models import Token
  return select(Token).options(joinedload(Token.user)).where(Token.token_hash == bindparam('token_hash'))


def resolve_token(token_str: str):
  """(token, None) or (None, error response)"""
  from backend.database import db_session
  if not tokens_lib.is_well_formed(token_str):
    return None, error(401, 'token_invalid', "This token is not valid.")
  token = db_session.execute(_token_query(), {'token_hash': tokens_lib.hash_token(token_str)}).scalar_one_or_none()
  if token is None:
    return None, error(401, 'token_invalid', "This token is unknown: it was deleted, or it's mistyped.")
  token_status = tokens_lib.status(token)
  if token_status != 'active':
    return None, error(401, *token_error(token, token_status))
  user = token.user
  if user is None or user.status in USER_ERRORS:
    return None, error(401, *USER_ERRORS[user.status if user else 'disabled'])
  return token, None


def touch(token):
  """Saves when and from where tokens were used, at most every few minutes per token"""
  from backend.database import db_session
  from .audit import audit, client_ip
  from .maintenance import read_only
  if read_only():
    # nothing is written while the server is read-only, not even this
    return
  now = clock.utcnow()
  ip = client_ip()
  # /user/me says when the token was used before this request
  g.token_previous_use = token.last_used_at
  # not on every IP change either: tokens shared by many CI runners change IPs all the time
  if token.last_used_at and now - token.last_used_at < LAST_USED_EVERY:
    return
  if token.last_used_ip and ip and token.last_used_ip != ip:
    audit('token.new_ip', 'token', token.id, token.name, meta={"previous_ip": token.last_used_ip}, actor=Actor(token.user, token))
  token.last_used_at, token.last_used_ip = now, ip
  try:
    db_session.commit()
  except Exception as e:
    # e.g. a concurrent update: the next request will try again
    logger.warning("Could not update when %s was last used: %s", token, type(e).__name__)
    db_session.rollback()


def session_user():
  """The user of the request's session (backend/sign_in/sessions.py)"""
  from .sign_in import sessions
  row = sessions.current()
  if row is not None:
    return row.user
  if 'sid' in session or g.get('auth_error'):
    return None
  # Sessions opened before sessions were stored (flask-login's cookies, SAML's): they become stored sessions, nobody
  # is signed out by the upgrade. Unless they could be copies (sessions.upgrades_old_cookie)
  user = None
  if session.get('_user_id') or request.cookies.get('remember_token'):
    from flask_login import current_user
    candidate = current_user._get_current_object() if current_user else None
    if candidate is not None and not getattr(candidate, 'is_anonymous', True):
      user = candidate
  elif 'samlUserdata' in session:
    from .api.auth import saml_session_user
    user = saml_session_user()
  if user is None:
    return None
  from flask_login import logout_user
  from backend.database import db_session
  # the browser forgets the old cookies either way
  logout_user()
  if not sessions.upgrades_old_cookie(user):
    session.pop('samlUserdata', None)
    g.auth_error = ('session_expired', "Your session expired: sign in again.")
    return None
  sessions.start(user, (user.login_type or 'local').lower())
  db_session.commit()
  return user


def own_origins() -> set:
  hosts = {request.host.split(':')[0]}
  for forwarded in request.headers.get('X-Forwarded-Host', '').split(','):
    if forwarded.strip():
      hosts.add(forwarded.strip().split(':')[0])
  qaboard_url = os.environ.get('QABOARD_URL')
  if qaboard_url:
    hosts.add(urlparse(qaboard_url).hostname or '')
  for origin in setting('auth.allowed_origins') or []:
    hosts.add(urlparse(origin).hostname or origin)
  return {h.lower() for h in hosts if h}


def is_cross_site() -> bool:
  origin = request.headers.get('Origin') or request.headers.get('Referer')
  if not origin or origin == 'null':
    # not from a browser, or a browser that hides it: SameSite=Lax cookies already protect these
    return origin == 'null'
  return (urlparse(origin).hostname or '').lower() not in own_origins()


def is_same_origin() -> bool:
  """
  Whether the browser says the request comes from our pages, for the GETs that change things (cookies come with
  other websites' links). Unlike is_cross_site, nothing said means no.
  """
  # an opaque origin: sandboxed frames, or the worker that runs the tuning form's code (webapp's code_runner.js),
  # which Safari says are same-origin
  if request.headers.get('Origin') == 'null':
    return False
  if request.headers.get('Sec-Fetch-Site'):
    return request.headers['Sec-Fetch-Site'] == 'same-origin'
  # older browsers
  origin = request.headers.get('Origin') or request.headers.get('Referer')
  return bool(origin) and origin != 'null' and (urlparse(origin).hostname or '').lower() in own_origins()


def is_public_endpoint() -> bool:
  if request.endpoint in PUBLIC_ENDPOINTS:
    return True
  if (request.endpoint, request.method) in INGEST_ENDPOINTS:
    return setting('ingest.auth') != 'token'
  return False


def resolve_actor():
  # Users' files on hosts of their own (QABOARD_FILES_URL): there only the host's cookie says who reads (backend/files_host.py)
  if request.environ.get('QABOARD_FILES_HOST'):
    from . import files_host
    return files_host.resolve_actor()
  g.actor = Actor()
  # only the API: /s/ and /webhook/ check access themselves
  is_api = request.path.startswith('/api/')
  token_str = bearer_token()
  if token_str is None and request.method in SAFE_METHODS:
    token_str = request.args.get('token') or None
  elif token_str is None and request.args.get('token') and is_api:
    return error(401, 'token_in_url', "Tokens in URLs are only accepted to read: send it in the Authorization header.")
  if token_str is not None:
    token, response = resolve_token(token_str)
    from .monitoring import token_authentication
    token_authentication(response is None)
    if response is not None:
      return response
    g.actor = Actor(token.user, token)
    touch(token)
  else:
    user = session_user()
    if user is not None:
      if user.status == 'disabled':
        from .sign_in import sessions
        from backend.database import db_session
        sessions.end()
        db_session.commit()
        g.auth_error = USER_ERRORS[user.status]
      elif user.status == 'pending':
        # they keep their session: they see that they wait for an admin, and can say why they need access
        g.pending_user = user
        g.auth_error = USER_ERRORS[user.status]
      else:
        g.actor = Actor(user)

  # A token for images (tokens.mint_for_images) only answers nginx when it asks whether the image server may send one
  # of its images. Before anything else: it reads nothing, not even what's public, not the files under /s/ either
  if tokens_lib.is_images_token(g.actor.token) and request.endpoint != IMAGES_TOKEN_ENDPOINT:
    return error(403, 'images_token', "This token only reads the images it was made for, from the image server.")
  # The token of an export an agent claimed (backend/export_agents.py) only reads that export's plan and files
  if tokens_lib.is_export_token(g.actor.token) and request.endpoint not in EXPORT_TOKEN_ENDPOINTS:
    return error(403, 'export_token', "This token only reads the files of the export an agent is writing.")
  # An agent's token (backend/agents.py) only asks for the batches to run and reports on them
  if SCOPE_AGENT in (getattr(g.actor.token, 'scopes', None) or []) and request.endpoint not in AGENT_ENDPOINTS:
    return error(403, 'agent_token', "This is an agent's token: it only asks for the batches to run (qa agent run).")
  # A connected app's token for QA-Board's MCP server (the resource it asked for, RFC 8707) reads what the MCP server
  # reads with it: backend/oauth.py audience_of
  if is_mcp_token(g.actor.token) and request.endpoint not in MCP_TOKEN_ENDPOINTS:
    return error(403, 'mcp_token', "This app's token is for QA-Board's MCP server (/mcp) only. To call the API, the "
                 "app asks for the resource QA-Board's URL (RFC 8707), and the user allows it again.")
  if not is_api or request.method == 'OPTIONS':
    # git hosts' push webhooks change things too: refused while the server is read-only
    if request.path.startswith('/webhook/') and request.method not in SAFE_METHODS:
      from . import maintenance
      return maintenance.read_only_refusal(request.method, request.endpoint)
    return None
  if g.actor.via == 'session' and request.method not in SAFE_METHODS and is_cross_site():
    return error(403, 'cross_site_write', "This change was sent from another website: QA-Board refused it. If it's expected, ask an admin to add it to auth.allowed_origins.")
  if g.actor.user is None and setting('auth.require_sign_in') and not is_public_endpoint():
    return unauthenticated()
  if g.actor.token is not None and request.method in SAFE_METHODS and not g.actor.has_scope('read') and request.endpoint != 'get_current_user':
    return error(403, 'missing_scope', "This token can't read: it needs the \"read\" scope.", required='read')
  if tokens_lib.is_batch_token(g.actor.token) and request.endpoint not in (BATCH_TOKEN_READS if request.method in SAFE_METHODS else BATCH_TOKEN_ENDPOINTS):
    return error(403, tokens_lib.BATCH_TOKEN_REFUSAL, "This is the token of a batch QA-Board started: it only sends the results of its batch, and reads what its runs need.")
  # read-only mode (backend/maintenance.py): changes are refused, but signing in and out, and admins' settings
  from . import maintenance
  if refused := maintenance.read_only_refusal(request.method, request.endpoint, current_app.view_functions.get(request.endpoint or '')):
    return refused
  # the most requests a person sends per minute, when admins set it (backend/limits.py)
  from . import limits
  from .audit import client_ip
  return limits.request_refusal(g.actor, request.path, client_ip())


class SessionInterface(SecureCookieSessionInterface):
  """Token requests never open sessions"""
  def should_set_cookie(self, app, session):
    actor = g.get('actor')
    if actor is not None and actor.token is not None:
      return False
    return super().should_set_cookie(app, session)


def after_request(response):
  # browsers use the Content-Type we send: e.g. they don't run a JSON answer that looks like HTML
  response.headers.setdefault('X-Content-Type-Options', 'nosniff')
  # the banner admins set (backend/maintenance.py), that `qa` prints once per command
  if request.path.startswith('/api/'):
    from .maintenance import banner_header
    if text := banner_header():
      response.headers['X-QABoard-Banner'] = text
  warning = g.get('qaboard_warning')
  if warning:
    # HTTP headers are latin-1: uWSGI drops the whole response's body if they aren't
    response.headers['X-QABoard-Warning'] = warning.encode('latin-1', 'replace').decode('latin-1')
  return response


def register(app):
  app.session_interface = SessionInterface()
  app.before_request(resolve_actor)
  app.after_request(after_request)
