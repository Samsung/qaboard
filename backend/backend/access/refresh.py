"""
Reading one user's groups again, now: what LDAP says of them (users.data), the claims of the OIDC providers that
refresh groups (with their refresh tokens), then their rule memberships (access/groups.py). The daily job does it for
everyone (jobs/groups.py), and each sign-in for who signs in.

People added to a directory group don't know they should sign out and in again. So when one is refused access
(access.denied, the files of projects, ingest), and when they ask (POST /api/v1/user/groups/refresh), we read theirs
again, and decide again. It's one LDAP query for one user, never a sync of everyone: at most every REFUSED_EVERY
(ASKED_EVERY when they ask) per user, across processes and replicas, failures included. A page of 200 refused
thumbnails is one query.
"""
import datetime
import logging
from dataclasses import dataclass, field
from typing import List, Optional

from flask import g, has_request_context

from ..tokens import utcnow

logger = logging.getLogger(__name__)


REFUSED_EVERY = datetime.timedelta(minutes=5)
ASKED_EVERY = datetime.timedelta(seconds=30)
# seconds: refused requests wait for the directory's answer
LDAP_TIMEOUT = 5
# the users row may be locked by the request's own transaction: we'd rather not refresh than wait
LOCK_TIMEOUT = '2s'


@dataclass
class Refreshed:
  # read now; else throttled (read recently), or every source failed
  refreshed: bool
  # where we read them: "LDAP", OIDC providers' names
  sources: List[str] = field(default_factory=list)
  # the user's QA-Board groups now, and what changed
  groups: List[str] = field(default_factory=list)
  added: List[str] = field(default_factory=list)
  removed: List[str] = field(default_factory=list)
  # the directory's groups changed (QABOARD_LDAP_GROUP_ATTRIBUTES), even if no rule reads them
  directory_changed: bool = False
  # when they were last read, now or before
  refreshed_at: Optional[datetime.datetime] = None
  throttled: bool = False
  errors: List[str] = field(default_factory=list)

  @property
  def changed(self) -> bool:
    return bool(self.added or self.removed or self.directory_changed)

  def as_json(self) -> dict:
    from ..tokens import iso
    return {
      "refreshed": self.refreshed, "throttled": self.throttled, "changed": self.changed,
      "sources": self.sources, "groups": self.groups, "added": self.added, "removed": self.removed,
      "refreshed_at": iso(self.refreshed_at), "errors": self.errors,
    }


def ldap_source(user) -> bool:
  """Whether LDAP knows the user: LDAP accounts, and SSO accounts matched to theirs"""
  from ..api import auth
  from .groups import directory_attributes
  return auth.login_type == 'LDAP' and getattr(user, 'kind', 'human') == 'human' and (user.login_type == 'LDAP' or bool(directory_attributes(user)))


def oidc_sources(user) -> list:
  from ..sign_in.crypto import can_encrypt
  from ..jobs.groups import oidc_sources as sources
  if not can_encrypt():
    return []
  return sources(user_id=user.id)


def source_names(user, oidc=None) -> List[str]:
  oidc = oidc_sources(user) if oidc is None else oidc
  return (["LDAP"] if ldap_source(user) else []) + list(dict.fromkeys(provider.name for provider, _ in oidc))


def current_groups(user) -> List[str]:
  from ..models import Group, GroupMember
  rows = Group.query.join(GroupMember, GroupMember.group_id == Group.id).filter(GroupMember.user_id == user.id).order_by(Group.name).all()
  return [group.name for group in rows]


def claim(user, every: datetime.timedelta) -> bool:
  """
  Whether we may read the user's groups now: we record the attempt in its own transaction, so that concurrent
  requests, in any process, don't all query the directory.
  """
  from sqlalchemy import text
  # side_engine: the request's session may hold one of the pool's connections (backend/database.py)
  from ..database import side_engine
  now = utcnow()
  try:
    with side_engine.connect() as connection:
      with connection.begin():
        connection.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
        result = connection.execute(
          text("UPDATE users SET groups_refresh_attempted_at = :now WHERE id = :id AND "
               "(groups_refresh_attempted_at IS NULL OR groups_refresh_attempted_at <= :before)"),
          {"now": now, "id": user.id, "before": now - every})
        return result.rowcount == 1
  except Exception as e:
    logger.warning("Could not decide whether to refresh the groups of %s: %s: %s", user.user_name, type(e).__name__, e)
    return False


def _directory_groups(user) -> dict:
  from ..api import auth
  from .groups import directory_attributes
  attributes = directory_attributes(user)
  names = getattr(auth, 'ldap_group_attributes', None) or ['memberOf']
  return {name: sorted(str(v) for v in (attributes.get(name) or [])) for name in names}


def refresh(user, every: datetime.timedelta = REFUSED_EVERY, trigger: str = 'refused') -> Optional[Refreshed]:
  """
  Reads the user's groups again, unless they were tried less than `every` ago. Commits.
  None if there is nothing to read them from: local accounts, SAML (it sends them only at sign-in), OIDC providers
  that don't refresh groups.
  """
  from backend.database import db_session
  from ..api import auth
  from ..sign_in import oidc
  from ..jobs.groups import apply_ldap, refresh_identity
  from .groups import sync
  oidc_identities = oidc_sources(user)
  from_ldap = ldap_source(user)
  if not from_ldap and not oidc_identities:
    return None
  sources = source_names(user, oidc_identities)
  if not claim(user, every):
    return Refreshed(refreshed=False, throttled=True, sources=sources, groups=current_groups(user), refreshed_at=user.groups_refreshed_at)
  before = _directory_groups(user)
  errors, read = [], False
  if from_ldap:
    try:
      info = next(auth.ldap_lookups([user.user_name], timeout=LDAP_TIMEOUT))[1]
    except Exception as e:
      logger.warning("Could not look up %s in LDAP: %s: %s", user.user_name, type(e).__name__, e)
      errors.append("LDAP didn't answer")
    else:
      if info is None:
        # one lookup isn't enough to end their groups: the daily sync decides, knowing how many accounts it finds
        errors.append("LDAP doesn't know your account")
      else:
        apply_ldap(user, info)
        read = True
  for provider, identity in oidc_identities:
    try:
      with db_session.begin_nested():
        refresh_identity(provider, identity)
      read = True
    except oidc.RefreshRefused:
      # its claims are forgotten and its sessions end, like the daily sync does: signing in again gives them back
      errors.append(f"{provider.name} refused to refresh your sign-in: sign in with it again")
    except Exception as e:
      logger.warning("Could not refresh the claims of %s with %s: %s: %s", user.user_name, provider.id, type(e).__name__, e)
      errors.append(f"{provider.name} didn't answer")
  if read:
    user.groups_refreshed_at = utcnow()
  synced = sync(user)
  result = Refreshed(refreshed=read, sources=sources, added=synced.added, removed=synced.removed,
                     directory_changed=read and _directory_groups(user) != before, refreshed_at=user.groups_refreshed_at, errors=errors)
  db_session.flush()
  result.groups = current_groups(user)
  if result.added or result.removed or trigger == 'asked':
    from ..audit import audit
    audit('groups.refresh', 'user', user.id, user.user_name, meta={
      "trigger": trigger, "sources": sources,
      **({"added": result.added} if result.added else {}), **({"removed": result.removed} if result.removed else {}),
      **({"errors": errors} if errors else {}),
    })
  db_session.commit()
  _forget_request_cache()
  logger.info("Refreshed the groups of %s (%s)", user.user_name, trigger, extra={
    "user_name": user.user_name, "trigger": trigger, "added": result.added, "removed": result.removed, "errors": errors})
  return result


def _forget_request_cache():
  """What access/ loaded once per request (the user's groups and grants): decide again with the new ones"""
  if has_request_context() and hasattr(g, '_access'):
    del g._access


def refreshable_user(actor):
  """The user whose groups a refusal may refresh: a signed-in, active person (also through their tokens)"""
  user = getattr(actor, 'user', None)
  if user is None or getattr(user, 'kind', 'human') != 'human' or getattr(user, 'status', 'active') != 'active':
    return None
  return user


def after_refusal(actor) -> Optional[Refreshed]:
  """Refreshes the groups of a refused user (see the module's docstring). Never raises: refusals don't fail for this."""
  user = refreshable_user(actor)
  if user is None:
    return None
  if has_request_context():
    # once per request: some endpoints check several projects
    if 'groups_refresh' in g:
      return g.groups_refresh
  try:
    result = refresh(user, REFUSED_EVERY, 'refused')
  except Exception as e:
    logger.warning("Could not refresh the groups of %s: %s: %s", user.user_name, type(e).__name__, e)
    from backend.database import db_session
    db_session.rollback()
    result = None
  if has_request_context():
    g.groups_refresh = result
  return result
