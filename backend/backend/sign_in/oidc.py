"""
OpenID Connect, Authorization Code + PKCE, confidential client, handled by the backend (like EMMA): the browser never
sees the IdP's tokens. The handshake (state, nonce, PKCE verifier) waits in the session cookie for 10 minutes.

The ID token is checked with joserfc: signature (the IdP's JWKS, never `alg: none`), issuer, audience, expiry, nonce.

GitHub has no ID tokens: its providers (`preset: github`) take the same steps, but read the user from GitHub's API
(backend/sign_in/github.py). Presets for Google, Microsoft and GitLab: backend/sign_in/presets.py.

Providers with `refresh_groups` also ask for `offline_access`: the daily group sync uses the refresh token to read
users' claims again (refresh_claims), and stops their QA-Board sessions when the IdP refuses it.
"""
import logging
import time
import base64
import hashlib
import secrets
import threading
from typing import Any, Optional
from urllib.parse import urlencode

import requests
from flask import session

from .providers import Provider, ENV_OIDC_ID

logger = logging.getLogger(__name__)


TIMEOUT = 10 # seconds, for requests to the IdP
CACHE_SECONDS = 3600
HANDSHAKE_SECONDS = 600
# no symmetric algorithms (they'd use the client secret) and never "none"
ALGORITHMS = ['RS256', 'RS384', 'RS512', 'PS256', 'PS384', 'PS512', 'ES256', 'ES384', 'ES512', 'EdDSA']
LEEWAY = 60 # seconds of clock skew with the IdP

_cache = {}
_lock = threading.Lock()


class SignInError(Exception):
  """
  Why a sign-in failed: `code` for the sign-in page (sso_unavailable, sso_expired, sso_failed, sso_misconfigured...),
  `detail` for admins (the audit log, the server's log), never shown to users.
  """
  def __init__(self, code: str, detail: str):
    super().__init__(detail)
    self.code = code
    self.detail = detail


class RefreshRefused(Exception):
  """The IdP refused a refresh token (invalid_grant): revoked, expired, or the user was disabled"""


def _get_json(url: str, what: str) -> dict:
  try:
    response = requests.get(url, timeout=TIMEOUT)
    response.raise_for_status()
    return response.json()
  except Exception as e:
    raise SignInError('sso_unavailable', f"Could not get the {what} at {url}: {type(e).__name__}: {e}")


def _cached(key, fetch, refresh=False):
  with _lock:
    hit = _cache.get(key)
  if hit and not refresh and time.monotonic() - hit[0] < CACHE_SECONDS:
    return hit[1]
  value = fetch()
  with _lock:
    _cache[key] = (time.monotonic(), value)
  return value


def clear_cache():
  with _lock:
    _cache.clear()


def is_github(provider: Provider) -> bool:
  return provider.config.get('preset') == 'github'


def metadata(provider: Provider) -> dict:
  if is_github(provider):
    from . import github
    return github.metadata(provider)
  issuer = provider.config['issuer'].rstrip('/')
  url = f"{issuer}/.well-known/openid-configuration"
  def fetch():
    document = _get_json(url, "discovery document")
    for key in ('issuer', 'authorization_endpoint', 'token_endpoint', 'jwks_uri'):
      if not document.get(key):
        raise SignInError('sso_misconfigured', f"The discovery document at {url} has no {key}")
    return document
  return _cached(('metadata', url), fetch)


def jwks(provider: Provider, refresh=False) -> dict:
  url = metadata(provider)['jwks_uri']
  return _cached(('jwks', url), lambda: _get_json(url, "signing keys (JWKS)"), refresh=refresh)


def pkce_challenge(verifier: str) -> str:
  return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()


def redirect_uri(provider: Provider, public_url: str) -> str:
  if provider.config.get('redirect_uri'):
    return provider.config['redirect_uri']
  # the environment's provider has the short one, the URI admins register with their IdP (website/docs/backend-admin/sign-in.mdx)
  if provider.id == ENV_OIDC_ID:
    return f"{public_url}/api/v1/auth/oidc/callback"
  return f"{public_url}/api/v1/auth/oidc/{provider.id}/callback"


def authorization_url(provider: Provider, callback_url: str, next_url: Optional[str], link: bool = False) -> str:
  """Where to send the browser. Saves the handshake in the session cookie."""
  if not provider.config.get('client_id'):
    raise SignInError('sso_misconfigured', f"The provider {provider.id} has no client id")
  document = metadata(provider)
  state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
  session['oidc'] = {"provider": provider.id, "state": state, "nonce": nonce, "verifier": verifier, "next": next_url,
                     "link": link, "redirect_uri": callback_url, "created": int(time.time())}
  params = {
    "response_type": "code",
    "client_id": provider.config['client_id'],
    "redirect_uri": callback_url,
    "scope": ' '.join(scopes(provider)),
    "state": state,
    "nonce": nonce,
    "code_challenge": pkce_challenge(verifier),
    "code_challenge_method": "S256",
  }
  # Google: show the accounts of this Google Workspace domain (the callback checks the hd claim)
  if provider.config.get('hosted_domain'):
    params['hd'] = provider.config['hosted_domain']
  return f"{document['authorization_endpoint']}?{urlencode(params)}"


def scopes(provider: Provider) -> list:
  found = list(provider.config.get('scopes') or ['openid', 'profile', 'email'])
  if provider.config.get('refresh_groups') and 'offline_access' not in found:
    found.append('offline_access')
  return found


def handshake(provider_id: Optional[str], state: Optional[str]) -> dict:
  """The handshake the callback continues, checked: the same browser, the same provider, recent"""
  saved = session.pop('oidc', None)
  if not saved or not state or not secrets.compare_digest(str(saved.get('state')), str(state)):
    raise SignInError('sso_expired', "The sign-in's state doesn't match this browser's: an old tab, another browser, or a forged request")
  if provider_id and saved.get('provider') != provider_id:
    raise SignInError('sso_expired', f"The sign-in started with {saved.get('provider')}, not {provider_id}")
  if time.time() - saved.get('created', 0) > HANDSHAKE_SECONDS:
    raise SignInError('sso_expired', "The sign-in took more than 10 minutes")
  return saved


def token_request(provider: Provider, document: dict, data: dict):
  """POSTs to the token endpoint, with the client's credentials"""
  secret = provider.client_secret()
  data = dict(data)
  auth = None
  methods = document.get('token_endpoint_auth_methods_supported') or ['client_secret_basic']
  if secret and 'client_secret_basic' in methods:
    auth = (provider.config['client_id'], secret)
  else:
    data.update(client_id=provider.config['client_id'], **({"client_secret": secret} if secret else {}))
  try:
    return requests.post(document['token_endpoint'], data=data, auth=auth, timeout=TIMEOUT, headers={"Accept": "application/json"})
  except Exception as e:
    raise SignInError('sso_unavailable', f"Could not reach the token endpoint: {type(e).__name__}: {e}")


def error_of(response):
  """(error code, detail) of a refused token request"""
  try:
    error = response.json()
    return error.get('error'), f"{error.get('error')}: {error.get('error_description', '')}"
  except Exception:
    return None, response.text[:300]


def exchange_code(provider: Provider, code: str, saved: dict):
  """
  The code for tokens, server-to-server. Returns the ID token's claims (and userinfo's, for missing claims), the
  refresh token if the IdP sent one, and the access token (only used right away, for the user's picture).
  """
  if is_github(provider):
    from . import github
    claims, refresh_token, access_token = github.exchange_code(provider, code, saved, token_request)
    check_allowed(provider, claims)
    return claims, refresh_token, access_token
  document = metadata(provider)
  response = token_request(provider, document, {"grant_type": "authorization_code", "code": code, "redirect_uri": saved['redirect_uri'], "code_verifier": saved['verifier']})
  if response.status_code != 200:
    raise SignInError('sso_failed', f"The IdP refused the code ({response.status_code}): {error_of(response)[1]}")
  tokens = response.json()
  if not tokens.get('id_token'):
    raise SignInError('sso_misconfigured', "The IdP sent no ID token: is `openid` in the scopes?")
  claims = verify_id_token(provider, tokens['id_token'], saved['nonce'])
  missing = [provider.claim(name) for name in ('username', 'email', 'name', 'picture') if provider.claim(name) not in claims]
  if missing and tokens.get('access_token') and document.get('userinfo_endpoint'):
    claims = {**userinfo(document['userinfo_endpoint'], tokens['access_token'], claims['sub']), **claims}
  check_allowed(provider, claims)
  return claims, tokens.get('refresh_token'), tokens.get('access_token')


def check_allowed(provider: Provider, claims: dict):
  """
  Restrictions of public providers: Google's `hosted_domain` (its hd claim: the hd parameter can be removed by users)
  and GitHub's `allowed_organizations` (their organizations, scope read:org)
  """
  domain = provider.config.get('hosted_domain')
  if domain and str(claims.get('hd') or '').lower() != domain.lower():
    raise SignInError('not_allowed', f"{claims.get('email')} isn't an account of the Google Workspace domain {domain}")
  allowed = {o.lower() for o in provider.config.get('allowed_organizations') or []}
  if allowed and not allowed & {str(g).lower() for g in claims.get('groups') or [] if '/' not in str(g)}:
    raise SignInError('not_allowed', f"{claims.get('preferred_username')} isn't in the organizations {', '.join(sorted(allowed))} (or hasn't granted them to the OAuth App)")


def refresh_claims(provider: Provider, subject: str, refresh_token: str):
  """
  The user's claims now, with a refresh token: the new ID token's, else userinfo's. Returns them and the refresh token
  to keep (IdPs may rotate it). Raises RefreshRefused when the IdP refuses it, SignInError when it can't answer.
  """
  if is_github(provider):
    raise SignInError('sso_misconfigured', "GitHub sends no refresh tokens: GitHub providers can't refresh groups")
  document = metadata(provider)
  response = token_request(provider, document, {"grant_type": "refresh_token", "refresh_token": refresh_token})
  if response.status_code != 200:
    code, detail = error_of(response)
    if code in ('invalid_grant', 'unauthorized_client'):
      raise RefreshRefused(detail)
    raise SignInError('sso_unavailable', f"The IdP didn't refresh the token ({response.status_code}): {detail}")
  tokens = response.json()
  claims = verify_id_token(provider, tokens['id_token'], nonce=None) if tokens.get('id_token') else {}
  if tokens.get('access_token') and document.get('userinfo_endpoint'):
    claims = {**userinfo(document['userinfo_endpoint'], tokens['access_token'], subject), **claims}
  if not claims:
    raise SignInError('sso_misconfigured', "The IdP refreshed the token without an ID token, and userinfo said nothing")
  if claims.get('sub') != subject:
    raise RefreshRefused(f"The refreshed claims are for {claims.get('sub')!r}, not {subject!r}")
  return claims, tokens.get('refresh_token') or refresh_token


def verify_id_token(provider: Provider, id_token: str, nonce: Optional[str]) -> dict:
  """`nonce`: the sign-in's. None for refreshed ID tokens, that don't need one (OIDC Core 12.2)."""
  from joserfc import jwt
  from joserfc.jwk import KeySet
  from joserfc.errors import JoseError
  document = metadata(provider)
  def decode(refresh=False):
    keys: Any = jwks(provider, refresh=refresh)
    return jwt.decode(id_token, KeySet.import_key_set(keys), algorithms=ALGORITHMS)
  try:
    try:
      token = decode()
    except JoseError:
      # the IdP may have rotated its keys
      token = decode(refresh=True)
  except JoseError as e:
    raise SignInError('sso_misconfigured', f"The ID token's signature is invalid: {type(e).__name__}: {e}")
  except ValueError as e:
    raise SignInError('sso_misconfigured', f"The ID token can't be read: {e}")
  claims = token.claims
  expected_issuer = document['issuer']
  # Microsoft's multi-tenant endpoints (common, organizations): the issuer is the user's tenant's
  if '{tenantid}' in expected_issuer:
    if not isinstance(claims.get('tid'), str) or not claims['tid']:
      raise SignInError('sso_misconfigured', "The ID token has no tid claim, and the issuer depends on it")
    expected_issuer = expected_issuer.replace('{tenantid}', claims['tid'])
  expected: dict[str, Any] = {
    "iss": {"essential": True, "value": expected_issuer},
    "sub": {"essential": True},
    "exp": {"essential": True},
    **({"nonce": {"essential": True, "value": nonce}} if nonce is not None else {}),
  }
  registry = jwt.JWTClaimsRegistry(leeway=LEEWAY, **expected)
  try:
    registry.validate(claims)
  except JoseError as e:
    raise SignInError('sso_expired' if 'nonce' in str(e) or 'exp' in str(e) else 'sso_misconfigured', f"The ID token is invalid: {e}")
  audiences = claims.get('aud') if isinstance(claims.get('aud'), list) else [claims.get('aud')]
  client_id = provider.config['client_id']
  if client_id not in audiences:
    raise SignInError('sso_misconfigured', f"The ID token is for {audiences}, not for {client_id}")
  if len(audiences) > 1 and claims.get('azp') not in (None, client_id):
    raise SignInError('sso_misconfigured', f"The ID token was issued to {claims.get('azp')}")
  return dict(claims)


def userinfo(url: str, access_token: str, subject: str) -> dict:
  try:
    response = requests.get(url, headers={"Authorization": f"Bearer {access_token}"}, timeout=TIMEOUT)
    response.raise_for_status()
    info = response.json()
  except Exception as e:
    logger.warning("Could not read the OpenID Connect userinfo: %s", type(e).__name__)
    return {}
  # OIDC Core 5.3.2: the sub must be the ID token's
  return info if info.get('sub') == subject else {}
