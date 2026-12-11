"""
What every sign-in does, whatever the provider: find or create the account (per the access policy), record the identity,
open the session, audit. Pending users get a session too: they see the page that says they wait for an admin.
"""
import logging
from typing import Optional

from ..tokens import utcnow
from . import identities, sessions
from .access import initial_status, request_access
from .oidc import SignInError

logger = logging.getLogger(__name__)


def finish(user, provider_id: str, subject: Optional[str] = None, email: Optional[str] = None, claims: Optional[dict] = None,
           refresh_token: Optional[str] = None, **meta):
  """Bookkeeping of a successful sign-in, and its session. Commits."""
  from backend import db_session
  from ..audit import audit
  identities.record(user, provider_id, subject or user.user_name, email=email or user.email, claims=claims, refresh_token=refresh_token)
  if user.status == 'pending':
    request_access(user)
  # the notification auth.first_login (backend/notifications/events.py)
  first_login = user.last_login_at is None
  user.last_login_at = utcnow()
  # groups whose rules match this sign-in's claims (backend/access/groups.py)
  from ..access.groups import sync as sync_groups
  try:
    with db_session.begin_nested():
      groups = sync_groups(user, provider_id, claims).groups
      # a sign-in reads them fresh: see backend/access/refresh.py
      user.groups_refreshed_at = utcnow()
  except Exception as e:
    # a sign-in never fails because of groups: the memberships stay as they were
    logger.warning("Could not update the groups of %s: %s: %s", user.user_name, type(e).__name__, e)
    groups = None
  audit('auth.login', 'user', user.id, user.user_name, user=user, meta={
    "provider": provider_id, **({"pending": True} if user.status == 'pending' else {}),
    **({"first_login": True} if first_login else {}),
    **({"groups": groups} if groups else {}), **meta,
  })
  sessions.start(user, provider_id)
  db_session.commit()


def new_user_status(email: Optional[str], verified: bool = True) -> str:
  """`verified`: whether the email is (identities.verified_emails): the `domains` policy doesn't trust the others"""
  return initial_status(email if verified else None)


def refresh_name(user, provider, claims: dict):
  """
  Keeps an account's name and email up to date with the IdP's. Only verified emails, that no other account uses:
  emails decide who is an admin ($QABOARD_ADMINS) and the `domains` access policy. Doesn't commit.
  """
  from ..models import User
  full_name = claims.get(provider.claim('name'))
  if isinstance(full_name, str) and full_name.strip() and full_name.strip() != user.full_name:
    user.full_name = full_name.strip()
  email = claims.get(provider.claim('email'))
  if isinstance(email, str) and email and email != user.email and claims.get('email_verified') in (True, 'true'):
    if User.query.filter(User.email == email, User.id != user.id).count() == 0:
      user.email = email


def reserved_admin_name(provider, user_name: str, subject: str, email: Optional[str], claims: dict, match: str) -> bool:
  """
  Whether a new OIDC account can't have this user name: it's listed in $QABOARD_ADMINS, and many IdPs let users choose
  their preferred_username. It can if the IdP shares the directory's names (match_users: username), or says it's
  the listed admin: by its identity (<provider id>:<subject>) or verified email.
  Accounts that already exist are left alone: they keep matching by name (backend/admins.py).
  """
  from ..admins import env_admins, env_admin_identities
  admins = env_admins()
  if user_name not in admins or match == 'username':
    return False
  if (provider.id, subject) in env_admin_identities(admins):
    return False
  verified = claims.get('email_verified') in (True, 'true')
  return not (verified and email and email.lower() in {a.lower() for a in admins if '@' in a})


def oidc_account(provider, claims: dict, linking_user=None):
  """
  The account of an OIDC sign-in: its identity, else the user it matches (`match_users`), else a new one.
  Raises SignInError when it can't be used.
  """
  from backend import db_session
  from ..models import User
  subject = claims.get('sub')
  user_name = claims.get(provider.claim('username'))
  if isinstance(user_name, list):
    user_name = user_name[0] if user_name else None
  if not subject or not user_name or not isinstance(user_name, str):
    raise SignInError('sso_misconfigured', f"The ID token has no {provider.claim('username')} claim: add the mapper in the IdP, or set the provider's username claim")
  # e.g. user@example.com when the claim is an email: the local part is a better user name
  if '@' in user_name and provider.claim('username') != 'email':
    user_name = user_name.split('@', 1)[0]
  email = claims.get(provider.claim('email'))
  email = email if isinstance(email, str) else None
  full_name = claims.get(provider.claim('name'))
  identity = identities.find(provider.id, subject)

  if linking_user is not None:
    if identity is not None and identity.user_id != linking_user.id:
      raise SignInError('identity_taken', f"This {provider.name} account is already used by another QA-Board account")
    return linking_user, email

  if identity is not None:
    return identity.user, email

  match = (provider.config.get('match_users') or 'none').lower()
  # on github.com, Google... anyone can pick a user name: it says nothing of who they are
  public = is_public(provider)
  if match == 'username' and public:
    logger.warning("%s is a public service: its accounts aren't matched by user name", provider.id)
    match = 'none'
  from .presets import public_account
  user = None
  if match == 'username':
    from .email_verification import discard_unconfirmed
    user = discard_unconfirmed(User.query.filter(User.user_name == user_name).one_or_none())
    # its name was chosen at a public provider by whoever signed in first
    if user is not None and public_account(user):
      raise SignInError('account_exists', f"The account {user_name} was created by a public sign-in method: link {provider.name} from it, or ask an admin")
  elif match == 'email' and email and claims.get('email_verified') is True:
    user = User.query.filter(User.email == email).one_or_none()
    # only accounts whose email is theirs: local sign-up and some IdPs store emails nobody verified
    if user is not None and email.lower() not in identities.verified_emails(user):
      logger.warning("%s's email matches the account %s, whose email isn't verified: not matched", provider.id, user.user_name)
      user = None
  # service accounts only use tokens
  if user is not None and user.kind != 'service':
    return user, email

  # like local sign-up, public providers' names are compared ignoring case: "ACME" next to "acme" would pass for it
  if public:
    from ..search import escape_like
    taken = User.query.filter(User.user_name.ilike(escape_like(user_name), escape='\\')).first() is not None
  else:
    taken = User.query.filter(User.user_name == user_name).one_or_none() is not None
  if taken:
    raise SignInError('account_exists', f"There is already a QA-Board account named {user_name}, and {provider.name} isn't set to match accounts by user name")
  from ..projects import is_reserved
  if public and is_reserved(user_name):
    raise SignInError('not_allowed', f"{user_name} is a reserved name (namespaces.reserved), and {provider.name} lets users choose their user name: ask an admin")
  if public and directory_has(user_name):
    raise SignInError('account_exists', f"{user_name} is a user name of the directory (LDAP): sign in with it, then link {provider.name} from your account")
  if reserved_admin_name(provider, user_name, subject, email, claims, match):
    raise SignInError('not_allowed', (
      f"{user_name} is an admin in $QABOARD_ADMINS, and {provider.name} lets users choose their user name: QA-Board doesn't "
      f"create this account from it. If it's really them, add their verified email or {provider.id}:{subject} to $QABOARD_ADMINS, "
      f"or create the account another way (e.g. qaboard-admin)."
    ))
  from .signup_limits import is_blocked, hold, cap_reached, cap, address_full, count_address
  if is_blocked(email):
    raise SignInError('not_allowed', f"{email}'s domain is in auth.blocked_email_domains: QA-Board doesn't create the account {user_name}")
  # anyone gets an account at public providers: limited like local sign-ups
  from ..audit import client_ip
  address = client_ip()
  if public and cap_reached():
    raise SignInError('rate_limited', f"There were {cap()} new accounts today, twice auth.signups_per_day: no new account until tomorrow")
  if public and address_full(address):
    raise SignInError('rate_limited', "This address created auth.signups_per_address_per_day accounts today")
  if email and User.query.filter(User.email == email).one_or_none() is not None:
    email_for_account = None # emails are unique: the other account keeps it
  else:
    email_for_account = email
  user = User(
    user_name=user_name,
    full_name=full_name if isinstance(full_name, str) else None,
    email=email_for_account,
    login_type='OIDC',
    data={},
    status=new_user_status(email, verified=claims.get('email_verified') in (True, 'true')),
  )
  db_session.add(user)
  db_session.flush()
  # auth.signups_per_day
  hold(user, provider.id)
  if public:
    count_address(address)
  from ..audit import audit
  audit('user.create', 'user', user.id, user.user_name, user=user, meta={"provider": provider.id, "status": user.status})
  # the `qa` commands they ran before signing in, as this name, are theirs (backend/usage.py). Not for names
  # anyone could choose at a public provider.
  if not public:
    from ..usage import claim_events
    claim_events(user)
  return user, email


def is_public(provider) -> bool:
  """Whether anyone can get an account at this provider, by its preset or its issuer (Microsoft's /common...)"""
  from .presets import public_service, public_issuer
  if public_service(provider.config):
    return True
  if provider.config.get('preset') == 'github' or not provider.config.get('issuer'):
    return False
  try:
    from .oidc import metadata
    return public_issuer(metadata(provider).get('issuer'))
  except Exception:
    return False


def directory_has(user_name: str) -> bool:
  """Whether LDAP has this user name: public providers' users can't take it"""
  from ..settings import login_type
  if login_type() != 'LDAP':
    return False
  try:
    from ..api.auth import ldap_lookup
    return bool(ldap_lookup(user_name))
  except Exception as e:
    # unknown: refused, rather than risk it
    logger.warning("Could not look up %s in LDAP: %s", user_name, type(e).__name__)
    return True
