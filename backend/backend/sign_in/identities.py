"""
Identities: the ways each user signs in, e.g. LDAP and OIDC. A new identity is never attached to an existing account
by its user name alone, unless the provider says so (`match_users`, for IdPs federated to the same directory).
"""
import logging
from typing import Optional

from ..tokens import utcnow, iso

logger = logging.getLogger(__name__)


# Claims we never store: they're credentials, or too big
DROPPED_CLAIMS = {'at_hash', 'c_hash', 'nonce', 'sid', 'session_state', 'jti'}


def kept_claims(claims: Optional[dict]) -> dict:
  """The claims we store: no credentials, no pictures as data: URIs (they're in user_pictures)"""
  return {k: v for k, v in (claims or {}).items()
          if k not in DROPPED_CLAIMS and not (isinstance(v, str) and v.startswith('data:') and len(v) > 1000)}


def find(provider_id: str, subject: str):
  from ..models import UserIdentity
  return UserIdentity.query.filter(UserIdentity.provider_id == provider_id, UserIdentity.subject == subject).one_or_none()


def record(user, provider_id: str, subject: str, email: Optional[str] = None, claims: Optional[dict] = None, refresh_token: Optional[str] = None):
  """
  Creates or refreshes the identity a user signed in with. Added to the database session: the caller commits.
  `refresh_token`: for providers that refresh groups daily, stored encrypted.
  """
  from backend.database import db_session
  from ..models import UserIdentity
  identity = find(provider_id, subject)
  if identity is None:
    # identities backfilled from users.login_type use the user name: upgrade them to the provider's subject
    identity = (UserIdentity.query
                .filter(UserIdentity.user_id == user.id, UserIdentity.provider_id == provider_id, UserIdentity.subject == user.user_name)
                .one_or_none())
    if identity is None:
      identity = UserIdentity(user_id=user.id, provider_id=provider_id, created_at=utcnow())
      db_session.add(identity)
    identity.subject = subject
  identity.email = email or identity.email
  identity.claims = kept_claims(claims)
  identity.last_login_at = utcnow()
  identity.claims_refreshed_at = identity.last_login_at
  if refresh_token:
    store_refresh_token(identity, refresh_token)
  return identity


# The sign-in methods a user unlinked (users.unlinked_sign_in): signing in with them is refused, even when they would
# still find the account (a local password, an LDAP bind, SAML's user name, OIDC's match_users). Linking it again
# (OIDC) or an admin allows it.
def unlinked(user) -> list:
  return list(user.unlinked_sign_in or [])


def is_unlinked(user, provider_id: str) -> bool:
  return provider_id in unlinked(user)


def set_unlinked(user, provider_id: str, value: bool) -> bool:
  """Whether it changed. Doesn't commit."""
  providers = unlinked(user)
  if (provider_id in providers) == value:
    return False
  # a new list: the column is JSONB, without mutation tracking
  user.unlinked_sign_in = [*providers, provider_id] if value else [p for p in providers if p != provider_id]
  return True


def users_with_verified_email(email: str) -> list:
  """The accounts that `email` was verified for (verified_emails), whatever the email they show"""
  from sqlalchemy import func, or_
  from ..models import User, UserIdentity
  email = email.strip().lower()
  if '@' not in email:
    return []
  by_identity = User.id.in_(UserIdentity.query.with_entities(UserIdentity.user_id).filter(func.lower(UserIdentity.email) == email))
  return [user for user in User.query.filter(or_(func.lower(User.email) == email, by_identity)).order_by(User.id).limit(50) if email in verified_emails(user)]


def verified_emails(user, identities=None) -> set:
  """
  The user's emails we can trust (lowercase), e.g. for email_domain group rules, the `domains` access policy and
  $QABOARD_ADMINS: the directory's (LDAP, SAML accounts, and accounts with LDAP's attributes), and those an OIDC
  provider says are verified (`email_verified`), and local accounts' that their owner confirmed (sign_in/email_verification.py,
  while it's still their email). Not other local accounts': admins and sign-ups without confirmation don't verify them.
  `identities`: the user's, if already loaded.
  """
  from ..access.groups import directory_attributes
  from .email_verification import is_verified
  emails = set()
  if user.email and ((getattr(user, 'login_type', None) or '').upper() in ('LDAP', 'SAML') or directory_attributes(user) or is_verified(user)):
    emails.add(user.email.lower())
  if identities is None:
    from ..models import UserIdentity
    identities = UserIdentity.query.filter(UserIdentity.user_id == user.id).all()
  for identity in identities:
    claims = identity.claims or {}
    email = getattr(identity, 'email', None)
    if email and claims.get('email_verified') in (True, 'true') and str(claims.get('email') or '').lower() == email.lower():
      emails.add(email.lower())
  return emails


def store_refresh_token(identity, refresh_token: Optional[str]):
  from .crypto import can_encrypt, encrypt
  if refresh_token is None:
    identity.refresh_token_encrypted = None
  elif can_encrypt():
    identity.refresh_token_encrypted = encrypt(refresh_token)
  else:
    logger.warning("%s refreshes groups, but refresh tokens can't be stored without $QABOARD_ENCRYPTION_KEY", identity.provider_id)


def serialize(identity, providers_by_id=None) -> dict:
  provider = (providers_by_id or {}).get(identity.provider_id)
  return {
    "id": identity.id, "public_id": identity.public_id,
    "provider_id": identity.provider_id,
    "provider_name": provider.name if provider else identity.provider_id,
    "provider_type": provider.type if provider else None,
    "subject": identity.subject,
    "email": identity.email,
    "created_at": iso(identity.created_at),
    "last_login_at": iso(identity.last_login_at),
  }


def notify_linked(user, provider, how: str):
  """
  Emails the account that a sign-in method was linked to it: `how` is 'email' (matched by its verified email, at a
  sign-in with it) or 'settings' (from Settings → Sign-in methods). If it wasn't them, they unlink it there.
  In the background; does nothing without an email or a way to send it.
  """
  from html import escape
  from ..notifications.mail import email_enabled
  from ..settings import app_name
  from .email_verification import public_url
  if not getattr(user, 'email', None) or not email_enabled():
    return
  name = app_name()
  page = f"{public_url() or ''}/settings/sign-in"
  why = (f"Someone signed in with a {provider.name} account whose verified email is {user.email}, so it now signs in to this account."
         if how == 'email' else f"It was added from Settings → Sign-in methods.")
  text = (f"Hi {user.full_name or user.user_name},\n\n"
          f"{provider.name} was linked to your {name} account ({user.user_name}): it can now sign in to it. {why}\n\n"
          f"If it was you, there's nothing to do. To unlink it, open {page}\n\n"
          f"If it wasn't you, unlink it there, change your password if you have one, and tell your {name} admins.")
  html = (f"<p>Hi {escape(user.full_name or user.user_name)},</p>"
          f"<p><strong>{escape(provider.name)}</strong> was linked to your {escape(name)} account (<strong>{escape(user.user_name)}</strong>): "
          f"it can now sign in to it. {escape(why)}</p>"
          f"<p>If it was you, there's nothing to do. To unlink it, open <a href=\"{escape(page)}\">Settings → Sign-in methods</a>.</p>"
          f"<p>If it wasn't you, unlink it there, change your password if you have one, and tell your {escape(name)} admins.</p>")
  deliver(user.email, f"{provider.name} was linked to your {name} account", html, text)


def deliver(to, subject, html, text):
  """In the background: SMTP servers can take seconds. Tests replace it."""
  import threading
  threading.Thread(target=_send, args=(to, subject, html, text), name='identity-linked', daemon=True).start()


def _send(to, subject, html, text):
  from ..notifications.mail import send_email
  try:
    send_email(to, subject, html, text, headers={'X-QABoard-Notification': 'identity-linked'})
  except Exception as e:
    logger.warning("Could not tell %s that a sign-in method was linked: %s: %s", to, type(e).__name__, e)
