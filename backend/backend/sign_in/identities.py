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
  from backend import db_session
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


# The sign-in methods a user unlinked: signing in with them is refused, even when they would still find the account
# (a local password, an LDAP bind, SAML's user name, OIDC's match_users). Linking it again (OIDC) or an admin allows it.
UNLINKED = 'unlinked_sign_in'


def unlinked(user) -> list:
  # LDAP accounts' data is the directory's answer, a list [[dn, attributes]]: they have nothing unlinked there
  data = user.data
  return list(data.get(UNLINKED) or []) if isinstance(data, dict) else []


def is_unlinked(user, provider_id: str) -> bool:
  return provider_id in unlinked(user)


def set_unlinked(user, provider_id: str, value: bool) -> bool:
  """Whether it changed. Doesn't commit."""
  providers = unlinked(user)
  if (provider_id in providers) == value:
    return False
  providers = [*providers, provider_id] if value else [p for p in providers if p != provider_id]
  data = {k: v for k, v in (user.data or {}).items() if k != UNLINKED}
  # a new dict: the column is JSONB, without mutation tracking
  user.data = {**data, UNLINKED: providers} if providers else data
  return True


def verified_emails(user, identities=None) -> set:
  """
  The user's emails we can trust (lowercase), e.g. for email_domain group rules, the `domains` access policy and
  $QABOARD_ADMINS: the directory's (LDAP, SAML accounts, and accounts with LDAP's attributes), and those an OIDC
  provider says are verified (`email_verified`). Not local accounts': sign-up doesn't verify them.
  `identities`: the user's, if already loaded.
  """
  from ..access.groups import directory_attributes
  emails = set()
  if user.email and ((getattr(user, 'login_type', None) or '').upper() in ('LDAP', 'SAML') or directory_attributes(user)):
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
    "id": identity.id,
    "provider_id": identity.provider_id,
    "provider_name": provider.name if provider else identity.provider_id,
    "provider_type": provider.type if provider else None,
    "subject": identity.subject,
    "email": identity.email,
    "created_at": iso(identity.created_at),
    "last_login_at": iso(identity.last_login_at),
  }
