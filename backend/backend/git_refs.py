"""
The branches and tags each commit was seen on.

A commit can be on many: tested on its branch, then on the reference branch after a fast-forward merge, then released as
a tag. `ci_commits.branch` only has one of them, so we also save them all, in two tables (models/GitRef.py): what `qa`
sends with results is enough, the server needs no access to the repository.

- `save()` is called with each result (CiCommit.get_or_create), and saves what's new.
- `fill()` saves the branch of the commits from before these tables. The worker calls it until none is left. It only
  reads our database.
- `on_branch()` is how to look for a branch's commits: don't compare `CiCommit.branch`.

`ci_commits.refs_saved` is null for the commits `fill()` has to do: those from before, and those a server of the previous
version creates while the new one is deployed. As long as a project has some, on_branch() also reads `CiCommit.branch`,
which is right but slower: 50 ms rather than under 1 with 300,000 commits.

Who may say a commit is on a branch: anybody for a new commit, as always. For a commit we know, only CI jobs add branches
(on people's computers, branches are often temporary) and tags, unless their token shows that they ran elsewhere
(sender_trust.py).
"""
import logging
from typing import Iterable, List, Optional, Union

from sqlalchemy import exists, false, or_, select, text

from . import clock
from .git_utils import named_after

logger = logging.getLogger(__name__)


BRANCH, TAG = 'branch', 'tag'
# they're in indexes, whose entries can't be over 2.7kB. git's own limit is about 250 characters
MAX_NAME_BYTES = 1000


def clean_name(name) -> Optional[str]:
  """`main` for main, origin/main or refs/heads/main. None if there's none, or if we can't save it"""
  if not isinstance(name, str):
    return None
  for prefix in ('refs/heads/', 'refs/tags/', 'origin/'):
    name = name.removeprefix(prefix)
  return name if name and '\0' not in name and len(name.encode(errors='replace')) <= MAX_NAME_BYTES else None


def possible_repos(project_id: str) -> List[str]:
  """
  The repositories whose refs a project can have: the ones it's named after (git_utils.named_after), so its id and its
  parents'. Not only its current one: we may have learned what it is after its first commits.
  """
  parts = project_id.strip('/').split('/')
  return ['/'.join(parts[:n]) for n in range(1, len(parts) + 1)]


def repo_of(project) -> str:
  repo = (project.id_git or '').strip('/')
  # clients say what it is
  return repo if named_after(project.id.strip('/'), repo) else project.id.strip('/')


# ==========================================
# Saving
# ==========================================

def _insert(session, rows: Iterable[tuple], seen_at):
  """rows: {(commit's row id, repo, kind, name)}. In the same order in every transaction: they can wait for each other"""
  rows = sorted(rows)
  if not rows:
    return
  refs = sorted({row[1:] for row in rows})
  columns = lambda items, names: dict(zip(names, map(list, zip(*items))))
  session.execute(text("""
    INSERT INTO git_refs (repo, kind, name, created_at)
    SELECT v.repo, v.kind, v.name, :now FROM unnest(CAST(:repos AS varchar[]), CAST(:kinds AS varchar[]), CAST(:names AS varchar[])) AS v(repo, kind, name)
    WHERE NOT EXISTS (SELECT 1 FROM git_refs r WHERE r.repo = v.repo AND r.kind = v.kind AND r.name = v.name)
    ON CONFLICT DO NOTHING
  """), {"now": clock.utcnow(), **columns(refs, ('repos', 'kinds', 'names'))})
  session.execute(text("""
    INSERT INTO commit_refs (ref_id, ci_commit_id, seen_at)
    SELECT r.id, v.ci_commit_id, :seen_at
    FROM unnest(CAST(:commits AS integer[]), CAST(:repos AS varchar[]), CAST(:kinds AS varchar[]), CAST(:names AS varchar[])) AS v(ci_commit_id, repo, kind, name)
    JOIN git_refs r ON r.repo = v.repo AND r.kind = v.kind AND r.name = v.name
    ON CONFLICT DO NOTHING
  """), {"seen_at": seen_at, **columns(rows, ('commits', 'repos', 'kinds', 'names'))})


def save(session, commit, data=None, branch_before=None):
  """
  Saves the refs of a commit that got results. `data`: what the sender says (qaboard/payloads.py). `branch_before`: the
  commit's branch before they said it (CiCommit.update_branch may have changed it).
  """
  from .models.CiCommit import from_ci, known_branch
  from .reference_branch import reference_branch_of
  from .sender_trust import ran_elsewhere
  data = data or {}
  sent_by_ci = from_ci(data)
  if commit.refs_saved and commit.branch == branch_before and not sent_by_ci:
    return  # nearly all the results people send
  tag = clean_name(data.get('commit_tag'))
  branch = clean_name(known_branch(commit.branch, commit.hexsha))
  refs = set()
  if not commit.refs_saved or commit.branch != branch_before:
    for name in {branch, clean_name(known_branch(branch_before, commit.hexsha))} - {None}:
      # jobs of tags send their tag as their branch
      refs.add((TAG if name == tag else BRANCH, name))
  if sent_by_ci:
    sent = clean_name(known_branch(data.get('commit_branch'), commit.hexsha))
    # (on the reference branch, it would be the commit's branch now, unless the job ran elsewhere)
    if sent and sent not in (branch, tag) and sent != clean_name(reference_branch_of(commit.project.data if commit.project else None)):
      refs.add((BRANCH, sent))
    if tag and (TAG, tag) not in refs:
      refs.add((TAG, tag))
  if refs:
    known = {tuple(row) for row in session.execute(
      text("SELECT r.kind, r.name FROM commit_refs c JOIN git_refs r ON r.id = c.ref_id WHERE c.ci_commit_id = :id"), {"id": commit.id})}
    refs -= known
    if (TAG, tag) in refs and tag != branch and ran_elsewhere(tag, tag=True):
      refs.discard((TAG, tag))
    repo = repo_of(commit.project)
    _insert(session, {(commit.id, repo, kind, name) for kind, name in refs}, clock.utcnow())
  if not commit.refs_saved:
    commit.refs_saved = True


def fill(session, limit: int = 2000) -> int:
  """
  Saves the branch of commits from before we saved refs, in a transaction of its own. Returns how many it did, 0 when
  none is left. Tags are saved as branches: we can't tell. Several workers can do it at once.
  """
  from .models import Project
  # (those that a request is changing are for the next time)
  rows = session.execute(text("""
    SELECT id, project_id, hexsha, branch FROM ci_commits WHERE refs_saved IS NULL
    ORDER BY project_id, id LIMIT :limit FOR UPDATE SKIP LOCKED
  """), {"limit": limit}).all()
  if not rows:
    session.rollback()
    return 0
  from .models.CiCommit import known_branch
  repos = {project.id: repo_of(project) for project in session.query(Project).filter(Project.id.in_({row.project_id for row in rows if row.project_id}))}
  refs = {(row.id, repos[row.project_id], BRANCH, name) for row in rows
          if row.project_id in repos and (name := clean_name(known_branch(row.branch, row.hexsha)))}
  _insert(session, refs, None)
  session.execute(text("UPDATE ci_commits SET refs_saved = true WHERE id = ANY(:ids)"), {"ids": [row.id for row in rows]})
  session.commit()
  return len(rows)


# ==========================================
# Reading
# ==========================================

def all_saved(session, project_ids: Optional[Iterable[str]] = None) -> bool:
  """Whether the tables have the branches of all the commits of these projects (None: of all the projects)"""
  from .models import CiCommit
  left = exists().where(CiCommit.refs_saved.is_(None))
  if project_ids is not None:
    left = left.where(CiCommit.project_id.in_(list(project_ids)))
  return not session.query(left).scalar()


def seen_on(session, names: Iterable[str], project_ids: Optional[Iterable[str]] = None):
  """A filter of CiCommit: the commits we saved as seen on one of these branches or tags"""
  from .models import CiCommit, CommitRef, GitRef
  names = [name for name in map(clean_name, names) if name]
  refs = session.query(GitRef.id).filter(GitRef.name.in_(names))
  if project_ids is not None:
    refs = refs.filter(GitRef.repo.in_(sorted({repo for project_id in project_ids for repo in possible_repos(project_id)})))
  # their ids, not a subquery: PostgreSQL knows how many commits each has, and chooses the right index
  ids = [ref_id for (ref_id,) in refs] if names else []
  return CiCommit.id.in_(select(CommitRef.ci_commit_id).where(CommitRef.ref_id.in_(ids))) if ids else false()


def on_branch(session, branch: str, project_id: Union[str, Iterable[str], None] = None):
  """
  A filter of CiCommit: the commits seen on a branch, or a tag, whichever other they were on. The query still has to
  filter on the project: `project_id`, or several, None for all, only says where to look for the branch.
  """
  from .models import CiCommit
  project_ids = [project_id] if isinstance(project_id, str) else list(project_id) if project_id is not None else None
  seen = seen_on(session, [branch], project_ids)
  if all_saved(session, project_ids):
    return seen
  name = clean_name(branch) or branch
  return or_(CiCommit.branch.in_([name, f'origin/{name}']), seen)


def is_on_branch(session, commit, branch: str) -> bool:
  from .models import CiCommit
  return session.query(CiCommit.id).filter(CiCommit.id == commit.id, on_branch(session, branch, commit.project_id)).first() is not None


def branches_query(session, project_id: str):
  """The branches of a project's commits: a query of (name, date of its latest commit), and those two columns"""
  from sqlalchemy import func
  from .models import CiCommit, CommitRef, GitRef
  if all_saved(session, [project_id]):
    # Each ref's latest commit, then their names: joining the names to every commit takes 3 times longer
    refs = (session.query(CommitRef.ref_id, func.max(CiCommit.authored_datetime).label('latest'))
            .join(CiCommit, CiCommit.id == CommitRef.ci_commit_id)
            .filter(CiCommit.project_id == project_id)
            .group_by(CommitRef.ref_id)
            .subquery())
    # (a parent repository can have a branch of the same name)
    name, latest = GitRef.name, func.max(refs.c.latest)
    query = (session.query(name, latest)
             .select_from(refs).join(GitRef, GitRef.id == refs.c.ref_id)
             .filter(GitRef.repo.in_(possible_repos(project_id)), GitRef.kind == BRANCH))
  else:
    name, latest = func.regexp_replace(CiCommit.branch, '^origin/', ''), func.max(CiCommit.authored_datetime)
    query = (session.query(name, latest)
             .filter(CiCommit.project_id == project_id, CiCommit.branch.isnot(None), CiCommit.branch != ''))
  return query.group_by(name), name, latest


def analyze(session):
  """
  After fill() saved many: until PostgreSQL knows how many commits each branch has (autovacuum: minutes later, or never when
  it's off), it can read all of a server's commits to find a branch's
  """
  session.execute(text("ANALYZE git_refs, commit_refs"))
  session.commit()
