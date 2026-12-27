"""
"Mine": the commits users wrote and the batches they started, so that pages can show them first (scope=mine),
and the filters on where batches come from (origin=webapp,local,ci, see backend/origins.py).

- Commits are mine when their author's email is one of mine: my account's (from the sign-in provider) and the git
  emails I added in my preferences (`git_emails`). Commits from before we saved emails match my full name.
- Batches are mine when I started them: the verified user, else the user `qa` said it runs as (QA_USER, $USER).
- Commits with a batch of mine are mine too, also once it was deleted (models/DeletedBatch.py).
- Someone else's (?user=, their page at /~<user name>) is stricter: strict_identity_of. Design: docs/design/user-pages.md.
"""
from dataclasses import dataclass, field
from typing import FrozenSet, Optional

from .origins import ORIGINS


@dataclass(frozen=True)
class Identity:
  user_id: Optional[int] = None
  user_name: Optional[str] = None
  emails: FrozenSet[str] = field(default_factory=frozenset)
  names: FrozenSet[str] = field(default_factory=frozenset)


def identity_of(user) -> Optional[Identity]:
  if user is None:
    return None
  emails = {str(e).strip().lower() for e in [user.email, *((user.preferences or {}).get('git_emails') or [])] if e and '@' in str(e)}
  names = {user.full_name.strip().lower()} if (user.full_name or '').strip() else set()
  return Identity(user_id=user.id, user_name=user.user_name, emails=frozenset(emails), names=frozenset(names))


def contested_emails(user, emails) -> set:
  """Those of `emails` that another account also has, as its email or one of its git emails"""
  from sqlalchemy import text, bindparam
  from .database import db_session
  emails = sorted(emails)
  if not emails:
    return set()
  # git emails are kept as people typed them: compared lowercase. Few users: a scan is fine.
  sql = text("""
    SELECT lower(email) FROM users WHERE id != :user_id AND lower(email) IN :emails
    UNION
    SELECT lower(trim(git_email)) FROM users,
      jsonb_array_elements_text(CASE WHEN jsonb_typeof(preferences->'git_emails') = 'array'
                                     THEN preferences->'git_emails' ELSE '[]'::jsonb END) AS git_email
    WHERE users.id != :user_id AND lower(trim(git_email)) IN :emails
  """).bindparams(bindparam('emails', expanding=True))
  return {email for (email,) in db_session.execute(sql, {"user_id": user.id, "emails": emails})}


def strict_identity_of(user) -> Optional[Identity]:
  """
  Someone else's identity, on pages about them (their user page, ?user=): commits match them only when we can tell
  they're theirs. Their account's email (unique among accounts, often from the directory or the IdP), and the git
  emails they typed in their preferences when no other account has them: anyone can type a colleague's email. Not
  their full name (homonyms). Their own lists of "mine" use identity_of: there a wrong match only shows them more.
  """
  identity = identity_of(user)
  if user is None or identity is None:
    return None
  own = {user.email.strip().lower()} & identity.emails if user.email else set()
  typed = identity.emails - own
  emails = own | (typed - contested_emails(user, typed))
  return Identity(user_id=user.id, user_name=user.user_name, emails=frozenset(emails), names=frozenset())


def user_named(name: str):
  """An account by user name, else by email (case doesn't matter), else None"""
  from sqlalchemy import func
  from .models import User
  name = name.strip()
  user = User.query.filter(func.lower(User.user_name) == name.lower()).one_or_none()
  if user is None and '@' in name:
    user = User.query.filter(func.lower(User.email) == name.lower()).one_or_none()
  return user


def identity_named(name: str) -> Identity:
  """
  Someone else's identity, for ?user=: what lists of "mine" show of them (strict_identity_of). Their account by user
  name, else by email. Without an account, the unverified batches `qa` sent as that user name (QA_USER, $USER).
  It reveals nothing the lists don't already show: they're filtered to the projects the caller can read.
  """
  identity = strict_identity_of(user_named(name))
  return identity if identity is not None else Identity(user_name=name.strip())


def batch_is_mine(identity: Identity, batches=None):
  """`batches`: Batch, or DeletedBatch (models/DeletedBatch.py), which has the same columns"""
  from sqlalchemy import or_, and_, false
  from .models import Batch
  Batch = batches if batches is not None else Batch  # noqa: N806
  conditions = []
  if identity.user_id is not None:
    conditions.append(Batch.user_id == identity.user_id)
  if identity.user_name:
    # unverified runs: who `qa` said it runs as
    conditions.append(and_(Batch.user_id.is_(None), Batch.user_name == identity.user_name))
  return or_(*conditions) if conditions else false()


def batch_is_not_mine(identity: Identity, batches=None):
  """Everyone else's batches: NULL users aren't mine either"""
  from sqlalchemy import func, false, not_
  return not_(func.coalesce(batch_is_mine(identity, batches), false()))


def commit_is_mine(identity: Identity):
  """
  The ids of my commits, as a union of queries that each use an index (an OR of EXISTS and IN would scan the project's
  whole history): commits with batches I started, that I wrote (by email), or by my name before we saved emails.
  """
  from sqlalchemy import select, union, and_, func
  from sqlalchemy.orm import aliased
  from .models import CiCommit, Batch, DeletedBatch
  # not correlated with the commits we filter
  commits = aliased(CiCommit)
  parts = []
  # the batches I started, and those I started that were deleted (models/DeletedBatch.py)
  for batches in (Batch, DeletedBatch):
    if identity.user_id is not None:
      parts.append(select(batches.ci_commit_id).where(batches.user_id == identity.user_id))
    if identity.user_name:
      parts.append(select(batches.ci_commit_id).where(batches.user_id.is_(None), batches.user_name == identity.user_name))
  if identity.emails:
    parts.append(select(commits.id).where(commits.author_email.in_(sorted(identity.emails))))
  if identity.names:
    parts.append(select(commits.id).where(and_(commits.author_email.is_(None), func.lower(commits.committer_name).in_(sorted(identity.names)))))
  if not parts:
    from sqlalchemy import false
    return false()
  return CiCommit.id.in_(union(*parts).scalar_subquery() if len(parts) > 1 else parts[0].scalar_subquery())


def commit_has_origins(origins):
  """Commits with batches from those origins, or that had some that were deleted (models/DeletedBatch.py)"""
  from sqlalchemy import or_, exists, and_
  from .models import CiCommit, DeletedBatch
  return or_(
    CiCommit.batches.any(batch_origin_in(origins)),
    exists().where(and_(DeletedBatch.ci_commit_id == CiCommit.id, batch_origin_in(origins, DeletedBatch))),
  )


def batch_origin_in(origins, batches=None):
  """Batches from those origins. Those we don't know yet (just created, before the migration) count as the CI's."""
  from sqlalchemy import func
  from .models import Batch
  return func.coalesce((batches if batches is not None else Batch).origin, 'ci').in_(list(origins))


def parse_origins(value) -> Optional[list]:
  """'webapp,local' => ['webapp', 'local'], '' => None (all). Raises ValueError for unknown origins."""
  origins = [o.strip() for o in (value or '').split(',') if o.strip()]
  unknown = [o for o in origins if o not in ORIGINS]
  if unknown:
    raise ValueError(f"Unknown origin {', '.join(unknown)}: use {', '.join(ORIGINS)}")
  return origins or None


SCOPES = ('all', 'mine')
# lists of batches also show everyone else's
BATCH_SCOPES = (*SCOPES, 'others')
