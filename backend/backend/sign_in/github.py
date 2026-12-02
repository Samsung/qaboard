"""
Signing in with GitHub (github.com or GitHub Enterprise Server), an OAuth App's Authorization Code flow. GitHub has no
ID tokens: once the backend has the code's access token, it reads the user from GitHub's API and makes the claims an
OIDC provider would send, so the rest of the sign-in (accounts, identities, groups, profiles) is the same:
- sub: the user's numeric id (logins can change, ids can't)
- preferred_username: their login, name, picture: their avatar, organization: their company
- email, email_verified: their primary email if verified, else another verified one (scope user:email)
- groups: with scope read:org, their organizations and teams: `org` and `org/team`

The access token is used during the sign-in only, and never stored: GitHub's OAuth tokens don't expire and have no
refresh token, so GitHub providers can't refresh groups daily.
"""
import logging
from typing import Optional

import requests

from .oidc import SignInError, TIMEOUT

logger = logging.getLogger(__name__)


API_VERSION = '2022-11-28'
# a user's organizations and teams: the first page of each
PAGE_SIZE = 100


def base_url(provider) -> str:
  return (provider.config.get('base_url') or 'https://github.com').rstrip('/')


def api_url(provider) -> str:
  base = base_url(provider)
  # GitHub Enterprise Server's API is under its own host
  return 'https://api.github.com' if base == 'https://github.com' else f'{base}/api/v3'


def metadata(provider) -> dict:
  """What oidc.metadata would read in a discovery document"""
  base = base_url(provider)
  return {
    "issuer": base,
    "authorization_endpoint": f'{base}/login/oauth/authorize',
    "token_endpoint": f'{base}/login/oauth/access_token',
    "userinfo_endpoint": f'{api_url(provider)}/user',
    "token_endpoint_auth_methods_supported": ['client_secret_post'],
  }


def get(provider, path: str, access_token: str, required: bool = True):
  url = f'{api_url(provider)}{path}'
  try:
    response = requests.get(url, timeout=TIMEOUT, headers={
      "Authorization": f"Bearer {access_token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION,
    })
  except Exception as e:
    raise SignInError('sso_unavailable', f"Could not reach GitHub's API at {url}: {type(e).__name__}: {e}")
  if response.status_code != 200:
    if not required:
      logger.warning("GitHub answered %s to %s", response.status_code, path)
      return None
    raise SignInError('sso_failed', f"GitHub answered {response.status_code} to {path}: {response.text[:300]}")
  return response.json()


def email_of(emails) -> Optional[dict]:
  """The primary email if verified, else the first verified one"""
  verified = [e for e in (emails or []) if isinstance(e, dict) and e.get('verified') and e.get('email')]
  return next((e for e in verified if e.get('primary')), verified[0] if verified else None)


def claims(provider, access_token: str) -> dict:
  user = get(provider, '/user', access_token)
  if not isinstance(user, dict) or user.get('id') is None or not user.get('login'):
    raise SignInError('sso_failed', "GitHub's /user has no id or login")
  found = {
    "sub": str(user['id']),
    "preferred_username": user['login'],
    "name": user.get('name') or None,
    "picture": user.get('avatar_url') or None,
    "organization": user.get('company') or None,
    "profile": user.get('html_url') or None,
  }
  # the public email isn't said to be verified: /user/emails says which are (scope user:email)
  email = email_of(get(provider, f'/user/emails?per_page={PAGE_SIZE}', access_token, required=False))
  if email:
    found.update(email=email['email'], email_verified=True)
  elif user.get('email'):
    found.update(email=user['email'], email_verified=False)
  if 'read:org' in (provider.config.get('scopes') or []):
    orgs = get(provider, f'/user/orgs?per_page={PAGE_SIZE}', access_token, required=False) or []
    teams = get(provider, f'/user/teams?per_page={PAGE_SIZE}', access_token, required=False) or []
    groups = [o['login'] for o in orgs if isinstance(o, dict) and o.get('login')]
    groups += [f"{t['organization']['login']}/{t['slug']}" for t in teams
               if isinstance(t, dict) and t.get('slug') and isinstance(t.get('organization'), dict) and t['organization'].get('login')]
    found['groups'] = sorted(set(groups))
  return {k: v for k, v in found.items() if v is not None}


def exchange_code(provider, code: str, saved: dict, token_request):
  """Like oidc.exchange_code: (claims, refresh token, access token). GitHub sends no refresh token."""
  document = metadata(provider)
  response = token_request(provider, document, {"grant_type": "authorization_code", "code": code, "redirect_uri": saved['redirect_uri'], "code_verifier": saved['verifier']})
  try:
    tokens = response.json()
  except Exception:
    tokens = {}
  # GitHub refuses codes with a 200 and an error
  if response.status_code != 200 or tokens.get('error') or not tokens.get('access_token'):
    detail = f"{tokens.get('error')}: {tokens.get('error_description', '')}" if tokens.get('error') else response.text[:300]
    code = 'sso_misconfigured' if tokens.get('error') in ('incorrect_client_credentials', 'redirect_uri_mismatch') else 'sso_failed'
    raise SignInError(code, f"GitHub refused the code ({response.status_code}): {detail}")
  return claims(provider, tokens['access_token']), None, tokens['access_token']
