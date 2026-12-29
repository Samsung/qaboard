"""
QA-Board as an OAuth 2.1 authorization server: MCP clients like Open WebUI get read-only tokens of each user, to call
QA-Board's MCP server (`qa mcp --http`, at /mcp) and the API. Endpoints: backend/api/oauth.py. Admins' docs:
website/docs/backend-admin/mcp-clients.mdx.

- Admins register the apps (OAuthClient): a name, a secret shown once, the exact URIs users are sent back to.
- Apps like Claude, ChatGPT or VS Code identify themselves by the URL of their metadata document instead, from hosts
  admins allow (backend/oauth_client_metadata.py): public clients, without a secret. Dynamic client registration
  (RFC 7591) would add clients without a creator, with the same columns.
- The authorization code flow, with PKCE (S256, required) and the `resource` the app asks for (RFC 8707). Redirect
  URIs are compared exactly, but for the port of those on the user's computer (RFC 8252 §7.3: redirect_uri_allowed).
  Users allow the app on the web app's consent page (/oauth/consent), signed in.
- Access tokens are API tokens (kind "oauth", the "read" scope, an hour, Token.oauth_grant) whose `data` says which
  app, grant and resource they are for. The resource is their audience (audience_of): tokens for the MCP server, or
  for no resource, only call what the MCP server calls with them (actor.MCP_TOKEN_ENDPOINTS); tokens for QA-Board's
  URL read the whole API. Each refresh mints a new one: the previous one works until it expires, so that an app's
  call isn't cut when it refreshes for another. Expired ones are deleted at the next refresh, or by clean_up: a grant
  has one or two.
- Refresh tokens rotate. One that comes twice was stolen, like a code that comes twice: the grant is revoked.
- One grant per user and registered app: allowing the app again replaces the earlier grant (replace_earlier_grants).
  Apps known by their URL are one client for everyone (all of Claude, Claude Code on each laptop): a grant each.
- Revoking the grant (Settings → Connected apps), one of its tokens (Admin → Tokens) or the app's registration (Admin →
  Connected apps) stops all its access tokens and its refresh tokens.
- The flow deletes what it no longer needs as it goes; clean_up, hourly, deletes what idle and revoked grants leave.
"""
import re
import hmac
import base64
import hashlib
import secrets
import datetime
from dataclasses import dataclass
from typing import TYPE_CHECKING, List, Optional
from urllib.parse import urlsplit, urlencode, unquote_plus

from . import tokens as tokens_lib

if TYPE_CHECKING:
  from .models import OAuthClient


CLIENT_ID_PREFIX = 'qab_app_'
CLIENT_SECRET_PREFIX = 'qab_sec_'
REFRESH_TOKEN_PREFIX = 'qab_rft_'
CLIENT_ID_LENGTH = 24
# What apps can ask for, as the consent page says it. Only reading for now.
SCOPES = {'read': "Read your projects and results"}
CODE_LIFETIME = datetime.timedelta(minutes=2)
# Used codes are kept that long after they expire: one that comes back still revokes what it gave (exchange_code)
EXPIRED_CODES_KEPT = datetime.timedelta(days=1)
ACCESS_TOKEN_LIFETIME = datetime.timedelta(hours=1)
# The path of QA-Board's MCP server, under its URL (qaboard/mcp_http.py MCP_PATH): the resource MCP clients ask for
MCP_PATH = '/mcp'
# Revoked grants are deleted that long after, with their access tokens: until then Admin → Tokens shows those
REVOKED_GRANTS_KEPT = datetime.timedelta(days=90)
MAX_NAME_LENGTH = 100
MAX_REDIRECT_URIS = 10
# as urlsplit().hostname spells them
LOOPBACK_HOSTS = ('localhost', '127.0.0.1', '::1')
# RFC 7636 §4.1, and the base64url of a SHA-256 without padding (§4.2)
CODE_VERIFIER_RE = re.compile(r'^[A-Za-z0-9._~-]{43,128}$')
CODE_CHALLENGE_RE = re.compile(r'^[A-Za-z0-9_-]{43}$')
# Each may only be sent once (RFC 6749 §3.1)
SINGLE_PARAMETERS = ('response_type', 'code_challenge', 'code_challenge_method', 'scope', 'state')


class OAuthError(Exception):
  """An OAuth error answer: of the token and revocation endpoints (RFC 6749 §5.2), or sent back to the app (§4.1.2.1)"""
  def __init__(self, error: str, description: str, status: int = 400, basic: bool = False):
    super().__init__(description)
    self.error, self.description, self.status = error, description, status
    # the app authenticated with HTTP Basic: the 401 says how to (WWW-Authenticate)
    self.basic = basic


class ClientError(OAuthError):
  """An unknown app or redirect_uri: nobody to send the error back to, users see it (RFC 6749 §4.1.2.1)"""


class RedirectError(OAuthError):
  """An error the browser brings back to the app, at its redirect_uri"""
  def __init__(self, error: str, description: str, redirect_uri: str, state: Optional[str]):
    super().__init__(error, description)
    self.redirect_uri, self.state = redirect_uri, state

  def url(self, issuer: str) -> str:
    return redirect_url(self.redirect_uri, error=self.error, error_description=self.description, state=self.state, iss=issuer)


def utcnow() -> datetime.datetime:
  return tokens_lib.utcnow()


def metadata(issuer: str) -> dict:
  """The authorization server's metadata (RFC 8414). `issuer`: QA-Board's public URL"""
  from . import oauth_client_metadata
  endpoints = f"{issuer}/api/v1/oauth"
  auth_methods = ["client_secret_basic", "client_secret_post"]
  documents = oauth_client_metadata.enabled()
  if documents:
    # apps known by their URL are public clients
    auth_methods.append("none")
  return {
    "issuer": issuer,
    "authorization_endpoint": f"{endpoints}/authorize",
    "token_endpoint": f"{endpoints}/token",
    "revocation_endpoint": f"{endpoints}/revoke",
    "response_types_supported": ["code"],
    "grant_types_supported": ["authorization_code", "refresh_token"],
    "code_challenge_methods_supported": ["S256"],
    "token_endpoint_auth_methods_supported": auth_methods,
    "revocation_endpoint_auth_methods_supported": auth_methods,
    "scopes_supported": list(SCOPES),
    # RFC 9207: the redirects say who sends them, against mix-up attacks
    "authorization_response_iss_parameter_supported": True,
    **({"client_id_metadata_document_supported": True} if documents else {}),
  }


# ==========================================
# Apps, registered by admins
# ==========================================

def clean_name(name) -> str:
  if not isinstance(name, str) or not name.strip():
    raise ValueError("Name the app, e.g. \"Open WebUI\": users see it when they allow it.")
  if len(name.strip()) > MAX_NAME_LENGTH:
    raise ValueError(f"App names have at most {MAX_NAME_LENGTH} characters.")
  return name.strip()


def redirect_uri_problem(uri: str) -> Optional[str]:
  """Why users can't be sent back to this URI, or None. Compared exactly (OAuth 2.1): no patterns"""
  parts = urlsplit(uri)
  if parts.scheme not in ('https', 'http') or not parts.hostname:
    return f"{uri} isn't an http(s) URL."
  # OAuth 2.1 §2.3.1: the codes would travel in clear, except to an app on the user's own computer
  if parts.scheme == 'http' and parts.hostname not in LOOPBACK_HOSTS:
    return f"{uri} must use https: http:// is only for apps on the user's computer (localhost, 127.0.0.1, [::1])."
  if '#' in uri:
    return f"{uri} has a fragment (#...): redirect URIs can't."
  if parts.username or parts.password:
    return f"{uri} has credentials: redirect URIs can't."
  return None


def clean_redirect_uris(uris) -> List[str]:
  if isinstance(uris, str):
    uris = uris.split()
  if not isinstance(uris, list) or not uris or not all(isinstance(u, str) for u in uris):
    raise ValueError("Give the URIs where the app receives users back, e.g. https://openwebui.example.com/oauth/clients/mcp:qaboard/callback.")
  cleaned = []
  for uri in (u.strip() for u in uris):
    if uri and uri not in cleaned:
      if problem := redirect_uri_problem(uri):
        raise ValueError(problem)
      cleaned.append(uri)
  if not cleaned or len(cleaned) > MAX_REDIRECT_URIS:
    raise ValueError(f"Give between 1 and {MAX_REDIRECT_URIS} redirect URIs.")
  return cleaned


def redirect_uri_allowed(uri: str, registered: List[str]) -> bool:
  """
  Whether an app may send users back to this URI: one of its registered URIs, exactly. Apps on the user's computer
  listen on a port they pick each time: for http://localhost, 127.0.0.1 and [::1], any port (RFC 8252 §7.3)
  """
  if uri in registered:
    return True
  try:
    asked = urlsplit(uri)
    asked.port
  except ValueError:
    return False
  if asked.scheme != 'http' or asked.hostname not in LOOPBACK_HOSTS or asked.username or asked.password or asked.fragment:
    return False
  for candidate in registered:
    parts = urlsplit(candidate)
    if parts.scheme == 'http' and parts.hostname in LOOPBACK_HOSTS and (parts.hostname, parts.path or '/', parts.query) == (asked.hostname, asked.path or '/', asked.query):
      return True
  return False


def register_client(name: str, redirect_uris: List[str], created_by):
  """Registers an app, added to the database session (the caller commits) and audited. Returns (client, secret)."""
  from backend.database import db_session
  from .models import OAuthClient
  from .audit import audit
  secret = tokens_lib.generate(CLIENT_SECRET_PREFIX)
  client = OAuthClient(
    client_id=CLIENT_ID_PREFIX + ''.join(secrets.choice(tokens_lib.BASE62) for _ in range(CLIENT_ID_LENGTH)),
    secret_hash=tokens_lib.hash_token(secret),
    secret_prefix=tokens_lib.display_prefix(secret),
    name=name,
    redirect_uris=redirect_uris,
    created_by_id=created_by.id,
    created_at=utcnow(),
  )
  db_session.add(client)
  db_session.flush()
  audit('oauth_client.create', 'oauth_client', client.id, name, meta={"client_id": client.client_id, "redirect_uris": redirect_uris})
  return client, secret


def update_client(client, changes: dict):
  """Renames the app or changes its redirect URIs. Audited, the caller commits"""
  from .audit import audit
  changes = {key: value for key, value in changes.items() if getattr(client, key) != value}
  if not changes:
    return
  audit('oauth_client.update', 'oauth_client', client.id, client.name, changes={key: {"from": getattr(client, key), "to": value} for key, value in changes.items()})
  for key, value in changes.items():
    setattr(client, key, value)


def revoke_client(client, by=None) -> bool:
  """The app can't get tokens anymore, and those it got stop working. Audited, the caller commits"""
  from .models import OAuthGrant
  from .audit import audit
  if client.revoked_at is not None:
    return False
  client.revoked_at, client.revoked_by_id = utcnow(), by.id if by is not None else None
  audit('oauth_client.revoke', 'oauth_client', client.id, client.name, meta={"client_id": client.client_id})
  for grant in OAuthGrant.query.filter(OAuthGrant.oauth_client_id == client.id, OAuthGrant.revoked_at.is_(None)).all():
    revoke_grant(grant, reason='client_revoked', by=by)
  return True


def find_client(client_id):
  """The known app, unless its registration was revoked"""
  from .models import OAuthClient
  if not isinstance(client_id, str) or not client_id:
    return None
  return OAuthClient.query.filter(OAuthClient.client_id == client_id, OAuthClient.revoked_at.is_(None)).one_or_none()


def is_public(client) -> bool:
  """Apps known by their metadata document have no secret (RFC 6749 §2.1): PKCE alone binds their codes"""
  return client.secret_hash is None


def client_credentials(authorization: Optional[str], form) -> tuple:
  """
  (client_id, secret, whether with HTTP Basic) from client_secret_basic or client_secret_post (RFC 6749 §2.3.1), or
  the client_id alone of a public client ("none")
  """
  if not authorization or not authorization.lower().startswith('basic '):
    return form.get('client_id'), form.get('client_secret'), False
  try:
    client_id, separator, secret = base64.b64decode(authorization[6:].strip(), validate=True).decode().partition(':')
  except ValueError:
    raise OAuthError('invalid_client', "The Authorization header isn't valid HTTP Basic credentials.", 401, basic=True)
  if not separator:
    raise OAuthError('invalid_client', "The Authorization header has no client secret.", 401, basic=True)
  if form.get('client_secret'):
    raise OAuthError('invalid_request', "Send the client's credentials one way: in the Authorization header, or in the form.")
  client_id, secret = unquote_plus(client_id), unquote_plus(secret)
  # some apps also send their id in the form
  if form.get('client_id') not in (None, client_id):
    raise OAuthError('invalid_client', "The client_id of the form isn't the one of the Authorization header.", 401, basic=True)
  return client_id, secret, True


def authenticate_client(authorization: Optional[str], form):
  """
  The app calling the token or revocation endpoint, authenticated by its secret; public clients by their client_id
  alone, while admins allow their host. Raises OAuthError.
  """
  from . import oauth_client_metadata
  client_id, secret, basic = client_credentials(authorization, form)
  client = find_client(client_id)
  if client is not None and is_public(client):
    if secret:
      raise OAuthError('invalid_client', "This app is a public client: it authenticates without a secret.", 401, basic=basic)
    if not oauth_client_metadata.client_allowed(client):
      raise OAuthError('invalid_client', "This QA-Board doesn't accept apps from this host anymore.", 401, basic=basic)
    return client
  if client is None or not secret or not hmac.compare_digest(client.secret_hash, tokens_lib.hash_token(secret)):
    raise OAuthError('invalid_client', "Unknown app, wrong secret, or the app's registration was revoked.", 401, basic=basic)
  return client


# ==========================================
# Authorization requests, and users' answers
# ==========================================

@dataclass
class AuthorizationRequest:
  client: "OAuthClient"
  redirect_uri: str
  scopes: List[str]
  code_challenge: str
  state: Optional[str]
  resource: Optional[str]


def redirect_url(redirect_uri: str, **params) -> str:
  """The redirect URI, with the parameters added to its query (registered URIs have no fragment)"""
  query = urlencode({k: v for k, v in params.items() if v is not None})
  return f"{redirect_uri}{'&' if urlsplit(redirect_uri).query else '?'}{query}"


def parse_scope(value: Optional[str]) -> List[str]:
  """
  The scopes granted for those asked (RFC 6749 §3.3), "read" when none are. Others are ignored (e.g. offline_access:
  apps get refresh tokens anyway), unless that leaves nothing.
  """
  asked = (value or '').split()
  granted = [s for s in SCOPES if s in asked] if asked else ['read']
  if not granted:
    raise OAuthError('invalid_scope', f"Apps can ask for: {', '.join(SCOPES)}.")
  return granted


def clean_resource(values: List[str]) -> Optional[str]:
  """The resource the app asks a token for (RFC 8707): QA-Board's MCP server, or QA-Board's URL for the API (audience_of)"""
  if not values:
    return None
  if len(values) > 1:
    raise OAuthError('invalid_target', "Ask for one resource at a time.")
  parts = urlsplit(values[0])
  if not parts.scheme or not parts.netloc or '#' in values[0]:
    raise OAuthError('invalid_target', "The resource must be an absolute URI without a fragment, e.g. https://qaboard.example.com/mcp.")
  return values[0]


def audience_of(resource: Optional[str]) -> str:
  """
  What tokens for this resource can call: 'mcp', what QA-Board's MCP server calls with them (actor.MCP_TOKEN_ENDPOINTS),
  or 'api', the whole API. MCP clients ask for the MCP server (<QA-Board>/mcp, RFC 8707): it's what connected apps are
  for, also when they don't say (older clients). Apps that call the API ask for QA-Board's URL. Decided by the path:
  the host depends on how the request reached us (QABOARD_URL, proxies), and either way the token works only here.
  """
  if resource is None:
    return 'mcp'
  return 'mcp' if urlsplit(resource).path.rstrip('/').endswith(MCP_PATH) else 'api'


def is_mcp_token(token) -> bool:
  """An app's token for QA-Board's MCP server: it only calls what the MCP server calls (actor.resolve_actor)"""
  return getattr(token, 'kind', None) == 'oauth' and audience_of((token.data or {}).get('resource')) == 'mcp'


def authorization_request(params) -> AuthorizationRequest:
  """
  Checks the parameters of an authorization request (RFC 6749 §4.1.1, PKCE: RFC 7636, resource: RFC 8707), a
  MultiDict. Raises ClientError for an unknown app or redirect_uri, else RedirectError.
  """
  from . import oauth_client_metadata
  client_ids, redirect_uris = params.getlist('client_id'), params.getlist('redirect_uri')
  if len(client_ids) == 1 and oauth_client_metadata.is_metadata_url(client_ids[0]):
    client = oauth_client_metadata.client_for(client_ids[0])
  else:
    client = find_client(client_ids[0]) if len(client_ids) == 1 else None
  if client is None:
    raise ClientError('invalid_client', "This app isn't registered in QA-Board, or its registration was revoked: tell a QA-Board admin.")
  if len(redirect_uris) != 1 or not redirect_uri_allowed(redirect_uris[0], client.redirect_uris or []):
    if is_public(client):
      raise ClientError('invalid_request', f"The redirect_uri isn't one of those the metadata document of {client.name} lists.")
    raise ClientError('invalid_request', f"The redirect_uri isn't one of those registered for {client.name}: a QA-Board admin can add it in Admin → Connected apps.")
  redirect_uri = redirect_uris[0]
  state = params.get('state')

  def check(condition, error, description):
    if not condition:
      raise RedirectError(error, description, redirect_uri, state)

  check(all(len(params.getlist(name)) <= 1 for name in SINGLE_PARAMETERS), 'invalid_request', "Send each parameter once.")
  check(params.get('response_type') == 'code', 'unsupported_response_type', "QA-Board only supports response_type=code.")
  check(params.get('code_challenge'), 'invalid_request', "PKCE is required: send a code_challenge, with code_challenge_method=S256.")
  check(params.get('code_challenge_method') == 'S256', 'invalid_request', "Only the S256 code_challenge_method is supported.")
  check(CODE_CHALLENGE_RE.match(params['code_challenge']), 'invalid_request', "The code_challenge must be the base64url of a SHA-256: 43 characters.")
  try:
    scopes, resource = parse_scope(params.get('scope')), clean_resource(params.getlist('resource'))
  except OAuthError as e:
    raise RedirectError(e.error, e.description, redirect_uri, state)
  return AuthorizationRequest(client, redirect_uri, scopes, params['code_challenge'], state, resource)


def client_summary(client) -> dict:
  """
  The app, as users see it. `kind`: "registered" by admins, or "metadata_document", known by its URL, on `host`: the
  consent page names the host, which vouches for the app (a document can name itself anything)
  """
  from . import oauth_client_metadata
  known_by_url = client.kind == oauth_client_metadata.KIND
  return {
    "id": client.id, "name": client.name, "client_id": client.client_id, "kind": client.kind or 'registered',
    "host": oauth_client_metadata.host_of(client.client_id) if known_by_url else None,
  }


def serialize_request(req: AuthorizationRequest) -> dict:
  """What the consent page shows"""
  return {
    "client": client_summary(req.client),
    "redirect_uri": req.redirect_uri,
    "redirect_host": urlsplit(req.redirect_uri).netloc,
    "scopes": [{"id": s, "description": SCOPES[s]} for s in req.scopes],
    "resource": req.resource,
  }


def answer(req: AuthorizationRequest, user, approve: bool, issuer: str) -> str:
  """Where the browser goes with the user's answer: back to the app with a code, or with access_denied. Audited."""
  from backend.database import db_session
  from .models import OAuthAuthorizationCode
  from .audit import audit
  from . import oauth_client_metadata
  if approve and req.client.kind == oauth_client_metadata.KIND:
    # the first user who allows an app known by its URL makes it known: its codes and grants refer to it
    req.client = oauth_client_metadata.save(req.client)
  meta = {"client_id": req.client.client_id, "scopes": req.scopes, "resource": req.resource, "redirect_uri": req.redirect_uri}
  audit('oauth.approve' if approve else 'oauth.deny', 'oauth_client', req.client.id, req.client.name, meta=meta)
  if not approve:
    return redirect_url(req.redirect_uri, error='access_denied', error_description="The user didn't allow the app.", state=req.state, iss=issuer)
  code = secrets.token_urlsafe(32)
  now = utcnow()
  delete_expired_codes(now)
  db_session.add(OAuthAuthorizationCode(
    code_hash=tokens_lib.hash_token(code), oauth_client_id=req.client.id, user_id=user.id, redirect_uri=req.redirect_uri,
    code_challenge=req.code_challenge, scopes=req.scopes, resource=req.resource, created_at=now, expires_at=now + CODE_LIFETIME,
  ))
  return redirect_url(req.redirect_uri, code=code, state=req.state, iss=issuer)


def delete_expired_codes(now: datetime.datetime) -> int:
  """Codes can't give tokens once expired: deleted at each new code, and by clean_up"""
  from .models import OAuthAuthorizationCode
  return OAuthAuthorizationCode.query.filter(OAuthAuthorizationCode.expires_at < now - EXPIRED_CODES_KEPT).delete(synchronize_session=False)


# ==========================================
# Tokens
# ==========================================

def pkce_matches(verifier, challenge: str) -> bool:
  """RFC 7636 §4.6: base64url(sha256(code_verifier)) is the code_challenge"""
  if not isinstance(verifier, str) or not CODE_VERIFIER_RE.match(verifier):
    return False
  computed = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
  return hmac.compare_digest(computed, challenge)


def check_resource(form, resource: Optional[str]):
  """The token request may repeat the grant's resource, not ask for another"""
  asked = form.getlist('resource')
  if asked and asked != [resource]:
    raise OAuthError('invalid_target', f"This grant is for {resource or 'no resource'}: ask the user again for another.")


def check_user(user):
  if user is None or user.status != 'active':
    raise OAuthError('invalid_grant', "The user's account can't use QA-Board anymore.")


def token(client, form) -> dict:
  """The token endpoint, for an authenticated app (RFC 6749 §3.2). The caller rolls back on OAuthError."""
  grant_type = form.get('grant_type')
  if grant_type == 'authorization_code':
    return exchange_code(client, form)
  if grant_type == 'refresh_token':
    return refresh(client, form)
  raise OAuthError('unsupported_grant_type', "QA-Board supports the grant types authorization_code and refresh_token.")


def exchange_code(client, form) -> dict:
  from backend.database import db_session
  from .models import OAuthAuthorizationCode, OAuthGrant
  secret = form.get('code')
  if not secret:
    raise OAuthError('invalid_request', "Missing the code.")
  code = OAuthAuthorizationCode.query.filter(OAuthAuthorizationCode.code_hash == tokens_lib.hash_token(secret)).with_for_update().one_or_none()
  if code is None or code.oauth_client_id != client.id:
    raise OAuthError('invalid_grant', "This code is unknown.")
  if code.used_at is not None:
    # RFC 6749 §4.1.2: someone else has the code, what it gave is revoked
    if code.grant is not None:
      revoke_grant(code.grant, reason='code_reused')
      db_session.commit()
    raise OAuthError('invalid_grant', "This code was already used.")
  now = utcnow()
  if now >= code.expires_at:
    raise OAuthError('invalid_grant', "This code expired: ask the user again.")
  if form.get('redirect_uri') != code.redirect_uri:
    raise OAuthError('invalid_grant', "The redirect_uri isn't the one of the authorization request.")
  if not pkce_matches(form.get('code_verifier'), code.code_challenge):
    raise OAuthError('invalid_grant', "The code_verifier doesn't match the code_challenge.")
  check_resource(form, code.resource)
  check_user(code.user)
  grant = OAuthGrant(client=client, user=code.user, scopes=code.scopes, resource=code.resource, created_at=now, refreshed_at=now)
  db_session.add(grant)
  db_session.flush()
  code.used_at, code.grant_id = now, grant.id
  if not is_public(client):
    replace_earlier_grants(grant)
  response = issue_tokens(grant, 'authorization_code')
  db_session.commit()
  return response


def refresh(client, form) -> dict:
  from backend.database import db_session
  from .models import OAuthRefreshToken
  secret = form.get('refresh_token')
  if not secret:
    raise OAuthError('invalid_request', "Missing the refresh_token.")
  row = OAuthRefreshToken.query.filter(OAuthRefreshToken.token_hash == tokens_lib.hash_token(secret)).with_for_update().one_or_none()
  if row is None or row.grant.oauth_client_id != client.id:
    raise OAuthError('invalid_grant', "This refresh token is unknown.")
  grant = row.grant
  if row.used_at is not None:
    # RFC 9700 §4.14.2: refresh tokens are used once. Someone else has it: the grant is revoked
    revoke_grant(grant, reason='refresh_token_reused')
    db_session.commit()
    raise OAuthError('invalid_grant', "This refresh token was already used: the user must allow the app again.")
  status = grant_status(grant)
  if status != 'active':
    raise OAuthError('invalid_grant', "The user revoked the app's access." if status == 'revoked' else "The app wasn't used for too long: the user must allow it again.")
  check_user(grant.user)
  if not set(parse_scope(form.get('scope') or ' '.join(grant.scopes))) <= set(grant.scopes):
    raise OAuthError('invalid_scope', f"This grant only has the scopes: {' '.join(grant.scopes)}.")
  check_resource(form, grant.resource)
  now = utcnow()
  row.used_at = now
  # used refresh tokens are kept to recognize them, as long as the grant would have stayed valid without them
  idle_since = now - idle_expiry()
  OAuthRefreshToken.query.filter(OAuthRefreshToken.grant_id == grant.id, OAuthRefreshToken.used_at < idle_since).delete(synchronize_session=False)
  response = issue_tokens(grant, 'refresh_token')
  db_session.commit()
  return response


def issue_tokens(grant, grant_type: str) -> dict:
  """
  A new access token and a new refresh token for the grant: the token answer (RFC 6749 §5.1). The grant's earlier
  access tokens work until they expire, then are deleted here. Added to the database session, the caller commits.
  Audited as the user's, who allowed the app, for the grant's first tokens only: apps refresh every hour, routinely.
  """
  from backend.database import db_session
  from .models import OAuthRefreshToken
  from .actor import Actor
  client, user = grant.client, grant.user
  now = utcnow()
  for expired in [t for t in grant.tokens if tokens_lib.status(t, now) == 'expired']:
    db_session.delete(expired)
  # who uses it: an app, for the user (Admin → Tokens shows them)
  data = {"client": client.name, "client_id": client.client_id, "grant": grant.id, "resource": grant.resource}
  first = grant_type == 'authorization_code'
  token, access_token = tokens_lib.mint(
    user, name=client.name, scopes=grant.scopes, kind='oauth', expires_at=now + ACCESS_TOKEN_LIFETIME, created_by=user,
    data=data, actor=Actor(user), audit_action='oauth.token' if first else None,
    audit_meta={"client_id": client.client_id, "grant": grant.id},
  )
  token.oauth_grant = grant
  refresh_token = tokens_lib.generate(REFRESH_TOKEN_PREFIX)
  db_session.add(OAuthRefreshToken(token_hash=tokens_lib.hash_token(refresh_token), grant_id=grant.id, created_at=now))
  grant.refreshed_at = now
  return {
    "access_token": access_token,
    "token_type": "Bearer",
    "expires_in": int(ACCESS_TOKEN_LIFETIME.total_seconds()),
    "refresh_token": refresh_token,
    "scope": ' '.join(grant.scopes),
  }


def revoke_token(client, secret: Optional[str]):
  """
  The revocation endpoint (RFC 7009): the app's refresh token or access token revokes its grant. Tokens that aren't
  the app's are ignored, the app learns nothing about them. The caller commits.
  """
  from .models import OAuthRefreshToken, Token
  from .actor import Actor
  if not secret:
    raise OAuthError('invalid_request', "Missing the token.")
  hashed = tokens_lib.hash_token(secret)
  row = OAuthRefreshToken.query.filter(OAuthRefreshToken.token_hash == hashed).one_or_none()
  access_token = Token.query.filter(Token.token_hash == hashed, Token.kind == 'oauth').one_or_none() if row is None else None
  grant = row.grant if row is not None else access_token.oauth_grant if access_token is not None else None
  if grant is not None and grant.oauth_client_id == client.id:
    revoke_grant(grant, reason='app', actor=Actor(grant.user))


# ==========================================
# Grants: what users allowed
# ==========================================

def idle_expiry() -> datetime.timedelta:
  from .settings import setting
  return datetime.timedelta(days=setting('oauth.refresh_idle_expiry_days'))


def grant_status(grant, now: Optional[datetime.datetime] = None) -> str:
  """active, revoked (also when its app's registration is), or idle_expired (no token for too long)"""
  now = now or utcnow()
  if grant.revoked_at or grant.client.revoked_at:
    return 'revoked'
  if now >= grant.refreshed_at + idle_expiry():
    return 'idle_expired'
  return 'active'


def revoke_grant(grant, reason: str, by=None, actor=None) -> bool:
  """Revokes what the user allowed the app: its access tokens, and deletes its refresh tokens. Audited, the caller commits"""
  from .models import OAuthRefreshToken
  from .audit import audit
  if grant.revoked_at is not None:
    return False
  # first: revoking its tokens revokes their grant (tokens.revoke), which is then done
  grant.revoked_at, grant.revoked_reason = utcnow(), reason
  audit('oauth_grant.revoke', 'oauth_grant', grant.id, grant.client.name, meta={
    "user": grant.user.user_name, "client_id": grant.client.client_id, "reason": reason,
  }, actor=actor)
  for token in grant.tokens:
    if tokens_lib.status(token) == 'active':
      tokens_lib.revoke(token, by=by, reason=f"oauth: {reason}", actor=actor)
  # nothing to recognize anymore: one that comes again is unknown, refused all the same
  OAuthRefreshToken.query.filter(OAuthRefreshToken.grant_id == grant.id).delete(synchronize_session=False)
  return True


def revoke_grant_of(token, by=None, actor=None):
  """Revoking an app's access token (e.g. in Admin → Tokens) revokes what the user allowed it (tokens.revoke)"""
  if token.oauth_grant is not None:
    revoke_grant(token.oauth_grant, reason='token_revoked', by=by, actor=actor)


def replace_earlier_grants(grant):
  """
  Allowing an app again replaces what the user allowed it before (also when that expired): a leaked refresh token of
  the earlier grant stops working, and Settings → Connected apps shows the app once. One grant per user and app fits
  the apps admins register, apps on a server: Open WebUI keeps one token per user for each connection, and each
  connection gets its own registration (its redirect URI). Not apps known by their URL: one client_id serves Claude
  Code on each of the user's computers, or the user's several Claude accounts. Audited, the caller commits.
  """
  from .models import OAuthGrant
  from .actor import Actor
  earlier = OAuthGrant.query.filter(
    OAuthGrant.user_id == grant.user_id, OAuthGrant.oauth_client_id == grant.oauth_client_id,
    OAuthGrant.revoked_at.is_(None), OAuthGrant.id != grant.id,
  ).all()
  for previous in earlier:
    revoke_grant(previous, reason='replaced', actor=Actor(grant.user))


def active_grants(**filters) -> list:
  """The grants that work, e.g. active_grants(user_id=3) or active_grants(oauth_client_id=1), newest first"""
  from .models import OAuthGrant
  grants = OAuthGrant.query.filter_by(revoked_at=None, **filters).order_by(OAuthGrant.created_at.desc()).all()
  now = utcnow()
  return [grant for grant in grants if grant_status(grant, now) == 'active']


def serialize_grant(grant) -> dict:
  # the app's last API call, or its last refresh: it refreshes when it needs to call
  last_used = max(filter(None, [grant.refreshed_at, *(token.last_used_at for token in grant.tokens)]))
  return {
    "id": grant.id, "public_id": grant.public_id,
    "client": client_summary(grant.client),
    "scopes": [{"id": s, "description": SCOPES.get(s, s)} for s in grant.scopes or []],
    "resource": grant.resource,
    "created_at": tokens_lib.iso(grant.created_at),
    "last_used_at": tokens_lib.iso(last_used),
    "status": grant_status(grant),
  }


def serialize_client(client, nb_users: int = 0) -> dict:
  creator = client.created_by
  return {
    **client_summary(client),
    "metadata_fetched_at": tokens_lib.iso(client.metadata_fetched_at),
    "redirect_uris": client.redirect_uris or [],
    "secret_prefix": client.secret_prefix,
    "created_at": tokens_lib.iso(client.created_at),
    "created_by": {"id": creator.id, "public_id": creator.public_id, "user_name": creator.user_name} if creator is not None else None,
    "revoked_at": tokens_lib.iso(client.revoked_at),
    "status": 'revoked' if client.revoked_at else 'active',
    # who allowed it, and can use it now
    "users": nb_users,
  }


def clean_up(now: Optional[datetime.datetime] = None) -> dict:
  """
  Deletes what the flow leaves behind (the jobs worker calls it hourly): expired codes and access tokens, the refresh
  tokens of grants that are revoked or idle, and grants revoked over REVOKED_GRANTS_KEPT ago, with their tokens.
  Nothing here works anymore, and the audit log keeps its own events: not audited, like the deletes of the flow.
  Returns how many of each, the caller commits.
  """
  from sqlalchemy import or_
  from .models import OAuthGrant, OAuthRefreshToken, Token
  now = now or utcnow()
  # the database deletes their tokens and refresh tokens (ondelete CASCADE)
  grants = OAuthGrant.query.filter(OAuthGrant.revoked_at < now - REVOKED_GRANTS_KEPT).delete(synchronize_session=False)
  inactive = OAuthGrant.query.with_entities(OAuthGrant.id).filter(or_(OAuthGrant.revoked_at.isnot(None), OAuthGrant.refreshed_at < now - idle_expiry()))
  return {
    "grants": grants,
    "codes": delete_expired_codes(now),
    "access_tokens": Token.query.filter(Token.oauth_grant_id.isnot(None), Token.expires_at < now).delete(synchronize_session=False),
    "refresh_tokens": OAuthRefreshToken.query.filter(OAuthRefreshToken.grant_id.in_(inactive.scalar_subquery())).delete(synchronize_session=False),
  }
