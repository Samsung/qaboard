"""
Social and developer sign-in: Google, Microsoft, GitHub and GitLab, set up from a client id and secret.

Google, Microsoft and GitLab speak OpenID Connect: a preset fills an OIDC provider's issuer, scopes and claims, and the
rest is backend/sign_in/oidc.py as for any IdP. GitHub doesn't (OAuth 2.0 without ID tokens): its sign-ins read the
user from its API (backend/sign_in/github.py).

They're set up in the environment (QABOARD_GITHUB_CLIENT_ID...: env_providers) or in Admin → Sign-in (`preset`).

On public services (github.com, gitlab.com, Google, Microsoft's multi-tenant endpoints) users choose their user names:
accounts are never matched by user name there (`public_service`), only by identity, or by verified email.
"""
import os
from typing import TYPE_CHECKING, Any, Optional, List

from ..settings import env_list

if TYPE_CHECKING:
  from .providers import Provider


GITHUB = 'github'
# what an admin picks in the admin panel, and the environment's provider ids
NAMES = {"google": "Google", "microsoft": "Microsoft", "github": "GitHub", "gitlab": "GitLab"}
MICROSOFT_PUBLIC_TENANTS = ('common', 'organizations', 'consumers')

DEFAULTS: dict[str, dict[str, Any]] = {
  "google": {
    "scopes": ['openid', 'email', 'profile'],
    # Google has no preferred_username: its users choose their user name at their first sign-in, emails never name
    # accounts (sign_in/pending_signup.py)
  },
  "microsoft": {
    "scopes": ['openid', 'profile', 'email', 'User.Read'],
    # Microsoft Graph: the user's photo, read with their access token (User.Read)
    "picture_url": 'https://graph.microsoft.com/v1.0/me/photo/$value',
  },
  "gitlab": {
    "scopes": ['openid', 'profile', 'email'],
    # the ID token has the groups the user is a direct member of (userinfo's `groups` has them all)
    "claims": {"groups": "groups_direct"},
  },
  "github": {
    # read:org adds their organizations and teams as groups (`org`, `org/team`)
    "scopes": ['read:user', 'user:email'],
  },
}


# How public services' first sign-ins find existing accounts, unless QABOARD_<NAME>_MATCH_USERS says otherwise: by
# email, when the provider says it's verified and the account's is too (identities.verified_emails: a directory's,
# another provider's verified email, or a local account that confirmed it). The account's owner gets an email
# (identities.notify_linked). Else, a second account would be created, without the email (emails are unique).
DEFAULT_MATCH_USERS = 'email'


def issuer(preset: str, config: dict) -> Optional[str]:
  """The OIDC issuer of a preset, from its settings. None for GitHub."""
  if preset == 'google':
    return 'https://accounts.google.com'
  if preset == 'microsoft':
    return f"https://login.microsoftonline.com/{config.get('tenant') or 'organizations'}/v2.0"
  if preset == 'gitlab':
    return (config.get('base_url') or 'https://gitlab.com').rstrip('/')
  return None


PUBLIC_HOSTS = ('github.com', 'gitlab.com')


def host_of(url: str) -> str:
  from urllib.parse import urlparse
  return (urlparse(url).hostname or '').lower()


def public_service(config: dict) -> bool:
  """
  Whether anyone can make an account at the provider, with the user name and groups they like. Also any OIDC
  provider on Microsoft's multi-tenant endpoints (their issuer is {tenantid}: see `public_issuer`).
  """
  preset = config.get('preset')
  if preset == 'google':
    return True
  if preset == 'microsoft':
    return (config.get('tenant') or 'organizations').lower() in MICROSOFT_PUBLIC_TENANTS
  if preset in ('github', 'gitlab'):
    return not config.get('base_url') or host_of(config['base_url']) in PUBLIC_HOSTS
  return public_issuer(config.get('issuer'))


def public_issuer(issuer: Optional[str]) -> bool:
  """Issuers anyone can get accounts from, e.g. a generic OIDC provider set to Microsoft's /common"""
  if not issuer:
    return False
  host = host_of(issuer)
  if host == 'accounts.google.com' or host in PUBLIC_HOSTS:
    return True
  if host == 'login.microsoftonline.com':
    parts = issuer.split('/')
    return len(parts) > 3 and parts[3].lower() in MICROSOFT_PUBLIC_TENANTS + ('{tenantid}',)
  return '{tenantid}' in issuer


def public_provider_ids() -> set:
  """The sign-in methods whose users and claims anyone controls"""
  from .providers import all_providers
  return {p.id for p in all_providers() if p.type == 'oidc' and public_service(p.config)}


def public_account(user, identities=None) -> bool:
  """
  An account created by a public provider (its user name was chosen by whoever signed in first), not since linked
  to a sign-in method of the company. Sign-ins that find accounts by user name (SAML, LDAP, match_users: username)
  never take it: the person who has that name in the directory may not be the one who chose it there.
  """
  if (getattr(user, 'login_type', None) or '').upper() != 'OIDC':
    return False
  if identities is None:
    from ..models import UserIdentity
    identities = UserIdentity.query.filter(UserIdentity.user_id == user.id).all()
  public = public_provider_ids()
  return bool(identities) and all(identity.provider_id in public for identity in identities)


def apply(preset: str, config: dict) -> dict:
  """The config with the preset's defaults for what isn't set, and its issuer"""
  defaults = DEFAULTS[preset]
  config = {**config, "preset": preset}
  # Microsoft's tenants and hosts aren't case-sensitive: public_service compares them in lowercase too
  if config.get('tenant'):
    config['tenant'] = config['tenant'].lower()
  if config.get('base_url'):
    config['base_url'] = config['base_url'].rstrip('/')
  config['scopes'] = list(config.get('scopes') or defaults['scopes'])
  # GitHub: allowed_organizations reads the user's organizations
  if config.get('allowed_organizations') and 'read:org' not in config['scopes']:
    config['scopes'].append('read:org')
  if defaults.get('claims'):
    config['claims'] = {**defaults['claims'], **(config.get('claims') or {})}
  if defaults.get('picture_url') and 'picture_url' not in config:
    config['picture_url'] = defaults['picture_url']
  found = issuer(preset, config)
  if found:
    config['issuer'] = found
  else:
    config.pop('issuer', None)
  return config


def env_providers() -> List["Provider"]:
  """
  QABOARD_<NAME>_CLIENT_ID and QABOARD_<NAME>_CLIENT_SECRET, for google, microsoft, github and gitlab. Optional:
  QABOARD_<NAME>_BUTTON_LABEL, _SCOPES, _MATCH_USERS (none or email), QABOARD_MICROSOFT_TENANT,
  QABOARD_GOOGLE_HOSTED_DOMAIN, QABOARD_GITHUB_ALLOWED_ORGANIZATIONS, QABOARD_GITHUB_URL and QABOARD_GITLAB_URL
  (self-hosted).
  """
  from .providers import Provider
  found = []
  for position, (preset, name) in enumerate(NAMES.items()):
    prefix = f'QABOARD_{preset.upper()}_'
    client_id = os.environ.get(f'{prefix}CLIENT_ID', '').strip()
    if not client_id:
      continue
    config = {
      "client_id": client_id,
      "client_secret_env": f'{prefix}CLIENT_SECRET',
      "match_users": (os.environ.get(f'{prefix}MATCH_USERS') or '').strip().lower() or None,
    }
    scopes = env_list(os.environ.get(f'{prefix}SCOPES', '').replace(' ', ','))
    if scopes:
      config['scopes'] = scopes
    if preset == GITHUB:
      config['allowed_organizations'] = env_list(os.environ.get('QABOARD_GITHUB_ALLOWED_ORGANIZATIONS', '')) or None
    for key, variable in (('tenant', 'MICROSOFT_TENANT'), ('hosted_domain', 'GOOGLE_HOSTED_DOMAIN'), ('base_url', f'{preset.upper()}_URL')):
      value = os.environ.get(f'QABOARD_{variable}', '').strip()
      if value and variable.startswith(preset.upper()):
        config[key] = value
    # public services: their verified emails find the accounts that confirmed the same email (DEFAULT_MATCH_USERS)
    if not config.get('match_users'):
      config['match_users'] = DEFAULT_MATCH_USERS if public_service(apply(preset, config)) else 'none'
    found.append(Provider(
      id=preset, type='oidc', name=os.environ.get(f'{prefix}BUTTON_LABEL') or name, position=10 + position,
      config={k: v for k, v in apply(preset, config).items() if v is not None},
    ))
  return found
