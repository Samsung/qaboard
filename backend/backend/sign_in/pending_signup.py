"""
First sign-ins with public providers (GitHub, Google, gitlab.com, Microsoft's common and organizations tenants:
accounts.is_public): people choose their user name, which also names their projects (<user>/<project>).

Anyone picks their name at those providers, and emails are private: neither becomes a user name by itself. The
callback (api/sign_in.py) keeps who signed in, in the signed session cookie, for PENDING_SECONDS: the provider, the
claims QA-Board keeps, the page to go back to. /signup/choose-name (webapp) suggests a name, checks it as it's typed,
and creates the account with it (`create`): the same checks as local sign-up's names, and the same limits as any new
account from a public provider. Nothing is created before: a pending sign-in that's abandoned leaves nothing.

The cookie is signed (SECRET_KEY): its claims can't be changed. It isn't encrypted, but only holds what the provider
says of its owner, to its owner's browser.
"""
import re
import time
import logging
import unicodedata
from typing import Optional

from flask import session

logger = logging.getLogger(__name__)


SESSION_KEY = 'pending_signup'
PENDING_SECONDS = 15 * 60
# what's kept of the claims, beyond the provider's own claim names (Provider.claim): the rest of the sign-in reads them
KEPT_CLAIMS = ('sub', 'email', 'email_verified', 'name', 'given_name', 'family_name', 'preferred_username', 'nickname',
               'picture', 'organization', 'profile', 'title', 'department', 'hd', 'tid', 'groups')
# the cookie stays small: browsers drop cookies over 4 KB
MAX_GROUPS = 50
MAX_VALUE = 300
MAX_USER_NAME = 39


class PendingError(Exception):
  def __init__(self, reason: str, message: str, status: int = 400):
    super().__init__(message)
    self.reason, self.message, self.status = reason, message, status


def _small(value):
  if isinstance(value, str):
    return value[:MAX_VALUE]
  if isinstance(value, list):
    return [v[:MAX_VALUE] for v in value[:MAX_GROUPS] if isinstance(v, str)]
  return value if isinstance(value, (bool, int, float)) or value is None else None


def remember(provider, claims: dict, next_url: Optional[str]):
  """Keeps the sign-in until its user chooses a name"""
  names = set(KEPT_CLAIMS) | {provider.claim(name) for name in ('username', 'email', 'name', 'groups', 'picture')}
  kept = {k: _small(v) for k, v in claims.items() if k in names and _small(v) is not None}
  session[SESSION_KEY] = {"p": provider.id, "c": kept, "n": next_url, "at": int(time.time())}


def load() -> dict:
  """{provider, claims, next, expires_at}, or raises PendingError"""
  saved = session.get(SESSION_KEY)
  if not isinstance(saved, dict) or not isinstance(saved.get('c'), dict) or not isinstance(saved.get('at'), int) or not saved['c'].get('sub'):
    raise PendingError('no_pending_signup', "There is no sign-in waiting for a user name in this browser: sign in again.", 404)
  if time.time() - saved['at'] > PENDING_SECONDS:
    forget()
    raise PendingError('pending_signup_expired', f"This sign-in took more than {PENDING_SECONDS // 60} minutes: sign in again.", 410)
  from .providers import get
  from .accounts import is_public
  provider = get(saved.get('p'))
  if provider is None or provider.type != 'oidc' or not provider.enabled or not is_public(provider):
    forget()
    raise PendingError('sso_unavailable', "This sign-in method isn't available anymore: sign in another way.", 404)
  return {"provider": provider, "claims": saved['c'], "next": saved.get('n'), "expires_at": saved['at'] + PENDING_SECONDS}


def forget():
  session.pop(SESSION_KEY, None)


def slug(text) -> str:
  """A user name from a login or an email's local part: lower case letters, digits, - and _"""
  if not isinstance(text, str):
    return ''
  text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode().lower()
  text = re.sub(r'[^a-z0-9_-]+', '-', text)
  return re.sub(r'-{2,}', '-', text).strip('-_')[:MAX_USER_NAME].strip('-_')


def base_name(provider, claims: dict) -> str:
  """What the provider calls them, never an email: GitHub's login, else the local part of their email, else their name"""
  login = claims.get(provider.claim('username'))
  if isinstance(login, list):
    login = login[0] if login else None
  email = claims.get(provider.claim('email'))
  for candidate in (login, email, claims.get('nickname'), claims.get(provider.claim('name'))):
    if isinstance(candidate, str) and candidate.strip():
      name = slug(candidate.split('@', 1)[0])
      if name:
        return name
  return 'user'


def suggestion(provider, claims: dict) -> str:
  """base_name, with -2, -3... when it's taken or reserved"""
  base = base_name(provider, claims)
  for n in range(1, 100):
    name = base if n == 1 else f"{base[:MAX_USER_NAME - 1 - len(str(n))]}-{n}"
    if refusal(name) is None:
      return name
  import secrets
  return f"{base[:MAX_USER_NAME - 7]}-{secrets.randbelow(10 ** 6)}"


def refusal(user_name) -> Optional[tuple]:
  """(reason, message) when no new account can have this user name, else None. The rules of local sign-up (api/auth.py)."""
  from ..first_admin import user_name_format_problem
  from ..models import User, Namespace
  from ..search import escape_like
  from ..admins import env_admins
  from ..projects import is_reserved
  from .accounts import directory_has
  from sqlalchemy import func
  if problem := user_name_format_problem(user_name):
    return 'user_name_invalid', problem
  # "ALICE" next to "alice" would be confusing, and look like an admin from $QABOARD_ADMINS
  if User.query.filter(User.user_name.ilike(escape_like(user_name), escape='\\')).first():
    return 'user_name_taken', "This user name is already taken: choose another one."
  if user_name.casefold() in {a.casefold() for a in env_admins()} or is_reserved(user_name):
    return 'user_name_reserved', "This user name is reserved: choose another one."
  # a group's or an organization's namespace: their projects aren't this account's
  if Namespace.query.filter(func.lower(Namespace.path) == user_name.lower()).first():
    return 'user_name_taken', "This user name is already taken: choose another one."
  if directory_has(user_name):
    return 'user_name_taken', "This user name is already taken: choose another one."
  return None


def create(user_name):
  """
  The account of the pending sign-in, named `user_name`, and its session. Raises PendingError, or SignInError when the
  sign-in can't make an account (limits, blocked domains...). => (user, next page). Commits.
  """
  from backend import db_session
  from . import identities, profiles
  from .accounts import create_account, finish
  pending = load()
  provider, claims = pending["provider"], pending["claims"]
  email = claims.get(provider.claim('email'))
  email = email if isinstance(email, str) else None
  # sent twice: the account exists
  identity = identities.find(provider.id, claims['sub'])
  if identity is not None:
    user = identity.user
  else:
    user_name = user_name.strip() if isinstance(user_name, str) else ''
    if found := refusal(user_name):
      raise PendingError(found[0], found[1], 409 if found[0] != 'user_name_invalid' else 400)
    from ..api.auth import is_login_restricted, is_authorized_user
    if is_login_restricted and not is_authorized_user({"user_name": user_name, "email": email, "data": {}}):
      from .oidc import SignInError
      raise SignInError('not_allowed', f"{user_name} isn't allowed by the login rules of QABOARD_LOGIN_RESTRICTED_YAML")
    user = create_account(provider, claims, user_name, email)
    profiles.from_oidc(user, provider, claims)
  if user.status == 'disabled':
    from .oidc import SignInError
    raise SignInError('user_disabled', f"{user.user_name} is disabled")
  groups = claims.get(provider.claim('groups'))
  forget()
  finish(user, provider.id, subject=claims['sub'], email=email, claims=claims, **({"idp_groups": groups} if isinstance(groups, list) else {}))
  db_session.commit()
  return user, pending["next"]
