"""
Apps that identify themselves by a URL: Client ID Metadata Documents (draft-ietf-oauth-client-id-metadata-document),
the way MCP clients prefer to meet an authorization server they don't know. Their client_id is an https URL that serves
their metadata, e.g. Claude's https://claude.ai/oauth/mcp-oauth-client-metadata or ChatGPT's
https://chatgpt.com/oauth/client.json. No admin registers them: users give the app QA-Board's MCP URL, sign in and allow
it. They are public clients (no secret, PKCE as for every app): backend/oauth.py.

- Only from the hosts admins allow (setting oauth.client_metadata_hosts; `*`: any host on the internet). Hosts named
  there are trusted whatever their address; with `*`, documents are only fetched from public addresses
  (backend/outbound.py), so that a client_id can't make the server read its own network.
- The document is fetched over https, without following redirects, MAX_DOCUMENT_BYTES at most (the draft's advice).
  Its client_id must be its URL, and its redirect URIs on its own host, or on the user's computer (loopback, for apps
  like Claude Code and VS Code): a document can't send users' codes to a host other than the one the consent page
  names.
- Known apps are rows of oauth_clients (kind "metadata_document"), saved when a user first allows one (save), so that
  authorization requests nobody answers write nothing. Their documents are fetched again when older than MAX_AGE, at
  the next authorization request; if that fails, the last one serves for STALE_LIMIT.
- Admins revoke such an app like the others (Admin → Connected apps): it can't connect again. To stop new ones, they
  remove the host from the setting: the apps of that host then can't get tokens anymore either (client_allowed).
"""
import json
import logging
import datetime
from typing import Tuple, List
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

KIND = 'metadata_document'
MAX_DOCUMENT_BYTES = 5 * 1024
MAX_AGE = datetime.timedelta(hours=1)
STALE_LIMIT = datetime.timedelta(days=1)
TIMEOUT = (3, 5)
# RFC 7591: methods with a secret need one that a document can't give. private_key_jwt: we treat them as public clients,
# which they also are (ChatGPT's document says "none" too), as our metadata only offers "none"
REFUSED_AUTH_METHODS = ('client_secret_basic', 'client_secret_post', 'client_secret_jwt')
ADVICE = "Its administrators can name the host in oauth.client_metadata_hosts, which trusts it whatever its address."


def allowed_hosts() -> List[str]:
  from .settings import setting
  return [h.strip().lower() for h in setting('oauth.client_metadata_hosts') or [] if h and h.strip()]


def enabled() -> bool:
  return bool(allowed_hosts())


def is_metadata_url(client_id) -> bool:
  """Whether a client_id names a metadata document, rather than an app admins registered (qab_app_...)"""
  return isinstance(client_id, str) and client_id.startswith('https://')


def host_of(client_id: str) -> str:
  return (urlsplit(client_id).hostname or '').lower()


def host_allowed(host: str) -> bool:
  hosts = allowed_hosts()
  return '*' in hosts or host in hosts


def client_allowed(client) -> bool:
  """Whether an app known by its document may still get tokens: its host is still allowed"""
  return client.kind != KIND or host_allowed(host_of(client.client_id))


def check_url(client_id: str) -> str:
  """The draft's rules for a client_id URL (§3), and whether admins allow its host. Returns the host, raises ClientError"""
  from .oauth import ClientError
  try:
    parts = urlsplit(client_id)
    # raises ValueError for an invalid port
    parts.port
  except ValueError:
    raise ClientError('invalid_client', "The app's client_id isn't a valid URL.")
  segments = parts.path.split('/')
  if (parts.scheme != 'https' or not parts.hostname or parts.username or parts.password or parts.fragment
      or parts.query or not parts.path.strip('/') or '.' in segments or '..' in segments):
    raise ClientError('invalid_client', "The app's client_id isn't the https URL of a metadata document, with a path and no query.")
  host = parts.hostname.lower()
  if not host_allowed(host):
    raise ClientError('unauthorized_client', f"This app identifies itself by {host}, and this QA-Board doesn't accept apps "
                                             "from there: an admin can add the host to the setting oauth.client_metadata_hosts.")
  return host


def is_loopback(uri: str) -> bool:
  from .oauth import LOOPBACK_HOSTS
  parts = urlsplit(uri)
  return parts.scheme == 'http' and parts.hostname in LOOPBACK_HOSTS


def parse(client_id: str, host: str, document) -> Tuple[str, List[str]]:
  """The app's name and redirect URIs from its document, checked. Raises ClientError"""
  from .oauth import ClientError, redirect_uri_problem, MAX_NAME_LENGTH, MAX_REDIRECT_URIS

  def refuse(problem):
    raise ClientError('invalid_client', f"The metadata document of {client_id} can't be used: {problem}")

  if not isinstance(document, dict):
    refuse("it isn't a JSON object.")
  if document.get('client_id') != client_id:
    refuse("its client_id isn't its own URL.")
  if document.get('token_endpoint_auth_method') in REFUSED_AUTH_METHODS:
    refuse("it uses a client secret, which a public document can't have.")
  grant_types = document.get('grant_types')
  if grant_types is not None and (not isinstance(grant_types, list) or 'authorization_code' not in grant_types):
    refuse("it doesn't use the authorization code flow.")
  uris = document.get('redirect_uris')
  if not isinstance(uris, list) or not uris or len(uris) > MAX_REDIRECT_URIS or not all(isinstance(u, str) for u in uris):
    refuse(f"it must list between 1 and {MAX_REDIRECT_URIS} redirect_uris.")
  for uri in uris:
    if problem := redirect_uri_problem(uri):
      refuse(problem)
    if not is_loopback(uri) and (urlsplit(uri).hostname or '').lower() != host:
      refuse(f"{uri} isn't on {host}: apps known by their URL only send users back to their own host, or to the user's computer.")
  name = document.get('client_name')
  name = name.strip()[:MAX_NAME_LENGTH] if isinstance(name, str) and name.strip() else host
  return name, list(dict.fromkeys(uris))


def fetch(client_id: str, host: str):
  """The app's metadata document, as JSON. Raises ClientError"""
  import requests
  from . import outbound
  from .oauth import ClientError
  hosts = allowed_hosts()
  trusted = {host} if host in hosts else set()
  checks = outbound.Policy(frozenset(trusted | outbound.environment_proxy_hosts()), False, ADVICE)

  def failed(why):
    logger.warning("Can't use the metadata document of an OAuth client", extra={"client_id": client_id, "error": why})
    raise ClientError('invalid_client', f"QA-Board couldn't read the metadata document of this app ({client_id}): {why}")

  if refusal := outbound.check_url(client_id, checks):
    failed(refusal)
  try:
    with outbound.session(checks) as session:
      response = session.get(client_id, timeout=TIMEOUT, allow_redirects=False, stream=True,
                             headers={"Accept": "application/json", "User-Agent": "QA-Board"})
      with response:
        if response.status_code != 200:
          failed(f"it answered HTTP {response.status_code}.")
        body = response.raw.read(MAX_DOCUMENT_BYTES + 1, decode_content=True)
  except requests.RequestException as e:
    failed(outbound.refusal_of(e) or "it can't be reached.")
  if len(body) > MAX_DOCUMENT_BYTES:
    failed(f"it's larger than {MAX_DOCUMENT_BYTES // 1024} kB.")
  try:
    return json.loads(body)
  except ValueError:
    failed("it isn't JSON.")


def row(client_id: str):
  """The app's row, also when admins revoked it"""
  from .models import OAuthClient
  return OAuthClient.query.filter(OAuthClient.client_id == client_id).one_or_none()


def client_for(client_id: str):
  """
  The app an authorization request names by its URL: its row, its document fetched again if older than MAX_AGE (the
  row is changed, not saved), or a new row, not added to the database session (save). Raises ClientError.
  """
  from .models import OAuthClient
  from .oauth import ClientError, utcnow
  host = check_url(client_id)
  client = row(client_id)
  if client is not None and client.revoked_at is not None:
    raise ClientError('unauthorized_client', "Your QA-Board admins revoked this app: it can't connect anymore.")
  if client is not None and client.kind != KIND:
    raise ClientError('invalid_client', "This client_id belongs to an app that admins registered.")
  now = utcnow()
  if client is not None and client.metadata_fetched_at and now - client.metadata_fetched_at < MAX_AGE:
    return client
  try:
    name, redirect_uris = parse(client_id, host, fetch(client_id, host))
  except ClientError:
    if client is not None and client.metadata_fetched_at and now - client.metadata_fetched_at < STALE_LIMIT:
      return client
    raise
  if client is None:
    return OAuthClient(client_id=client_id, kind=KIND, secret_hash=None, secret_prefix='', name=name,
                       redirect_uris=redirect_uris, created_at=now, metadata_fetched_at=now)
  client.metadata_changes = {key: {"from": getattr(client, key), "to": value}
                             for key, value in (('name', name), ('redirect_uris', redirect_uris)) if getattr(client, key) != value}
  client.name, client.redirect_uris, client.metadata_fetched_at = name, redirect_uris, now
  return client


def save(client):
  """
  Saves an app known by its URL when a user allows it: a new one is added (audited as registered by the user who
  allowed it first), a document that changed is audited. Returns the row: another request may have added it first.
  """
  from sqlalchemy.exc import IntegrityError
  from backend.database import db_session
  from .audit import audit
  if client.id is None:
    try:
      with db_session.begin_nested():
        db_session.add(client)
    except IntegrityError:
      existing = row(client.client_id)
      if existing is None:
        raise
      return existing
    audit('oauth_client.create', 'oauth_client', client.id, client.name,
          meta={"client_id": client.client_id, "redirect_uris": client.redirect_uris, "kind": KIND})
  elif changes := getattr(client, 'metadata_changes', None):
    audit('oauth_client.update', 'oauth_client', client.id, client.name, changes=changes, meta={"kind": KIND})
    client.metadata_changes = None
  return client
