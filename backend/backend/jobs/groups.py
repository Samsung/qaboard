"""
Updates users' groups, daily (the worker schedules it), and after admins change groups' rules:
1. LDAP: what the directory says of each LDAP account now (users.data: memberOf...), with one connection.
   If it doesn't find too many accounts (a wrong base, a partial outage), nothing changes.
   Accounts it doesn't know anymore lose their directory attributes, and the groups they gave.
2. OIDC providers with `refresh_groups`: each identity's claims, read again with its refresh token. When the IdP
   refuses the token (the user was disabled, or revoked QA-Board), the identity's claims are forgotten, and the
   user's sessions from that provider end: signing in again gives the groups back.
3. Every user's rule memberships, from what we know now (backend/access/groups.py).
Users refused access, or who ask, get theirs read the same way, one at a time (backend/access/refresh.py).
"""
from ..database import db_session
from ..models import User, UserIdentity, Group, GroupRule
from ..tokens import utcnow
from ..sign_in import profiles
from . import params as p
from .report import Reporter


PARAMS = ()
# quick: it runs in the worker's interactive lane, it doesn't wait for long maintenance jobs
INTERACTIVE = True
# LDAP doesn't find more than this share of the accounts: something is wrong, we change nothing
MAX_MISSING_SHARE = 0.2
MAX_MISSING_ALWAYS_OK = 3
COMMIT_EVERY = 200
CHANGES_LOGGED = 50


def validate(params: dict) -> dict:
  p.known_keys(params, PARAMS)
  return {}


def describe(params: dict) -> str:
  return "Update users' groups from LDAP and single sign-on"


def apply_ldap(user, info: dict) -> None:
  """What LDAP says of a user now (api/auth.py: ldap_lookups). Doesn't commit."""
  user.data = info['data']
  if info.get('full_name'):
    user.full_name = info['full_name']
  if info.get('email'):
    user.email = info['email']
  profiles.apply(user, info.get('profile'), info.get('picture'), 'ldap')
  user.groups_refreshed_at = utcnow()


def sync_ldap(report: Reporter) -> None:
  from ..api.auth import login_type, ldap_lookups
  if login_type != 'LDAP':
    return
  users = User.query.filter(User.login_type == 'LDAP', User.status != 'disabled').order_by(User.id).all()
  if not users:
    return
  report.log(f"Looking up {len(users)} accounts in LDAP")
  found = {}
  for user_name, info in ldap_lookups([u.user_name for u in users]):
    if report.should_stop():
      return
    found[user_name] = info
  missing = [u for u in users if found.get(u.user_name) is None]
  if len(missing) > max(MAX_MISSING_ALWAYS_OK, MAX_MISSING_SHARE * len(users)):
    names = ', '.join(u.user_name for u in missing[:10])
    report.error_message(f"LDAP didn't find {len(missing)} of {len(users)} accounts (e.g. {names}): is QABOARD_LDAP_USER_BASE right? Their groups are unchanged.")
    return
  for user in users:
    info = found.get(user.user_name)
    if info is None:
      report.log(f"LDAP doesn't know {user.user_name} anymore: their directory groups end", level='warning')
      user.data = []
      continue
    apply_ldap(user, info)
  report.add(ldap_accounts=len(users) - len(missing), ldap_unknown=len(missing))
  db_session.commit()


def oidc_sources(user_id=None) -> list:
  """[(provider, identity)]: the identities whose claims we can read again, with the refresh tokens of providers with `refresh_groups`"""
  from ..sign_in import providers as providers_lib
  providers = [provider for provider in providers_lib.all_providers() if provider.type == 'oidc' and provider.enabled and provider.config.get('refresh_groups')]
  found = []
  for provider in providers:
    query = UserIdentity.query.filter(UserIdentity.provider_id == provider.id, UserIdentity.refresh_token_encrypted.isnot(None))
    if user_id is not None:
      query = query.filter(UserIdentity.user_id == user_id)
    found += [(provider, identity) for identity in query.order_by(UserIdentity.id).all()]
  return found


def refresh_identity(provider, identity) -> bool:
  """
  Reads an identity's claims again with its refresh token. False if the IdP refused the token: the identity's claims
  are forgotten, and the user's sessions from that provider end. Raises when the IdP can't answer. Doesn't commit.
  """
  from ..sign_in import oidc, sessions
  from ..sign_in.identities import store_refresh_token, kept_claims
  from ..sign_in.profiles import from_oidc
  from ..sign_in.accounts import refresh_name
  from ..sign_in.crypto import decrypt
  try:
    claims, refresh_token = oidc.refresh_claims(provider, identity.subject, decrypt(identity.refresh_token_encrypted))
  except oidc.RefreshRefused:
    identity.claims = {}
    store_refresh_token(identity, None)
    sessions.revoke_provider(identity.user_id, provider.id)
    raise
  identity.claims = kept_claims(claims)
  identity.claims_refreshed_at = utcnow()
  # their title, department... (pictures are refreshed at sign-ins: they need the access token)
  from_oidc(identity.user, provider, claims, pictures=False)
  refresh_name(identity.user, provider, claims)
  store_refresh_token(identity, refresh_token)
  return True


def sync_oidc(report: Reporter) -> None:
  from ..sign_in import oidc
  from ..sign_in.crypto import can_encrypt
  from ..sign_in import providers as providers_lib
  if not any(p.type == 'oidc' and p.enabled and p.config.get('refresh_groups') for p in providers_lib.all_providers()):
    return
  if not can_encrypt():
    report.error_message("Single sign-on providers refresh groups, but $QABOARD_ENCRYPTION_KEY isn't set: there are no refresh tokens to use")
    return
  sources = oidc_sources()
  for provider in {provider.id: provider for provider, _ in sources}.values():
    report.log(f"Refreshing the claims of {sum(1 for p, _ in sources if p.id == provider.id)} {provider.name} accounts")
  for provider, identity in sources:
    if report.should_stop():
      return
    try:
      refresh_identity(provider, identity)
    except oidc.RefreshRefused as e:
      report.log(f"{provider.name} refused the refresh token of {identity.user.user_name} ({e}): their groups from it end, and their sessions from it", level='warning')
      report.add(sso_refused=1)
      db_session.commit()
      continue
    except Exception as e:
      # the IdP is down, or misconfigured: nothing changes, we try again next time
      report.error_message(f"Could not refresh the claims of {identity.user.user_name} with {provider.name}: {e}")
      db_session.rollback()
      continue
    report.add(sso_refreshed=1)
    identity.user.groups_refreshed_at = utcnow()
    db_session.commit()


def sync_memberships(report: Reporter) -> list:
  from ..access.groups import sync
  rules = GroupRule.query.all()
  names = {g.id: g.name for g in Group.query.all()}
  changes = []
  users = User.query.filter(User.status != 'disabled').order_by(User.id).all()
  for i, user in enumerate(users):
    if report.should_stop():
      break
    synced = sync(user, rules=rules, names=names)
    if synced.added or synced.removed:
      changes.append({"user": user.user_name, **({"added": synced.added} if synced.added else {}), **({"removed": synced.removed} if synced.removed else {})})
      if len(changes) <= CHANGES_LOGGED:
        said = [f"joins {', '.join(synced.added)}"] if synced.added else []
        said += [f"leaves {', '.join(synced.removed)}"] if synced.removed else []
        report.log(f"{user.user_name} {' and '.join(said)}")
    if i % COMMIT_EVERY == COMMIT_EVERY - 1:
      db_session.commit()
  db_session.commit()
  report.set(users=len(users), users_changed=len(changes))
  return changes


def run(params: dict, report: Reporter):
  from ..audit import audit
  sync_ldap(report)
  sync_oidc(report)
  if report.should_stop():
    return
  changes = sync_memberships(report)
  report.log(f"{len(changes)} users changed groups")
  if changes:
    audit('groups.sync', 'group', None, None, meta={"users_changed": len(changes), "changes": changes[:CHANGES_LOGGED]})
    db_session.commit()
