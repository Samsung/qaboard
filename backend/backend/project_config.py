"""
The project's configuration (`project.data`: qatools_config, qatools_metrics) follows its reference branch.

CiCommit.get_or_create updates it when the reference branch gets a commit the server didn't know. `follow_reference` does
it when it knew the commit already: tested on another branch before a fast-forward merge, or run by a developer before
the CI. Only the reference branch's latest commit counts, else running an old one again brings its configuration back.

Latest: the one the server saw first the most recently (`ci_commits.id`). Not the commits' dates, which rebases keep, and
the server has no clone to ask git. The project notes the last commit it followed (FROM_COMMIT, its sha: answers have
the project's data, and commits' ids say how many the server has). A commit first seen before an older one of the
reference branch, e.g. whose CI was slow, isn't followed: the next commit is.

It runs for every result `qa` sends: once the commit is followed, nothing is read nor written.
"""
import logging

from sqlalchemy.orm.attributes import flag_modified

logger = logging.getLogger(__name__)

FROM_COMMIT = 'qatools_config_commit'


def is_usable(config) -> bool:
  """
  Whether a qaboard.yaml that a client sent is one we can read: `qa` refuses to load the others (unloadable_config,
  qaboard/config.py). Saved, they would break the project's pages.
  """
  return isinstance(config, dict) and isinstance(config.get('project') or {}, dict)


def newer_commit(session, project, ci_commit, reference_branch: str):
  """The sha of the reference branch's commit that is newer than this one, None if this one is the latest"""
  from . import git_refs
  from .models import CiCommit
  commits = session.query(CiCommit.id, CiCommit.hexsha).filter(CiCommit.project_id == project.id)
  if followed := (project.data or {}).get(FROM_COMMIT):
    row = commits.filter(CiCommit.hexsha == followed).first()
    if row is not None:
      return row.hexsha if row.id > ci_commit.id else None
  # we never noted it, or it was deleted
  row = (commits.filter(CiCommit.id > ci_commit.id, git_refs.on_branch(session, reference_branch, project.id))
                .order_by(CiCommit.id.desc()).first())
  return row.hexsha if row is not None else None


def follow_reference(session, ci_commit, data) -> None:
  """
  `data`: what a client says of the commit with its results (qaboard/payloads.py). Commits when it changes the project.
  Only from CI jobs: on someone's computer, qaboard.yaml may have changes that aren't in the commit.
  """
  from .database import end_transaction
  from .models.CiCommit import from_ci
  from .reference_branch import reference_branch_of
  from .sender_trust import speaks_for_branch, warn_not_updated
  config = (data or {}).get('qaboard_config')
  project = ci_commit.project
  if not config or project is None or not (project.data or {}).get('qatools_config') or project.data.get(FROM_COMMIT) == ci_commit.hexsha:
    return
  # the project's, whatever this qaboard.yaml says: else any branch names itself. Jobs of tags send their tag as their branch
  reference_branch = reference_branch_of(project.data)
  branch = data.get('commit_branch')
  if branch != reference_branch or branch == data.get('commit_tag') or not from_ci(data):
    return
  newer = newer_commit(session, project, ci_commit, reference_branch)
  if newer and newer == project.data.get(FROM_COMMIT):
    return
  if not speaks_for_branch(project.id, reference_branch):
    if not newer and config != project.data['qatools_config']:
      warn_not_updated(project.id, reference_branch)
    return
  # Other results may do the same at the same time: we lock the project, only it and for as little as possible, and look again
  end_transaction(session)
  # (key_share: without waiting for the transactions that insert its commits)
  session.refresh(project, with_for_update={"key_share": True})
  newer = newer_commit(session, project, ci_commit, reference_branch)
  if not newer:
    project.data['qatools_config'] = config
    if 'qaboard_metrics' in data:
      project.data['qatools_metrics'] = data['qaboard_metrics']
  project.data[FROM_COMMIT] = newer or ci_commit.hexsha
  flag_modified(project, 'data')
  end_transaction(session)
