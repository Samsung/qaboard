"""
Describes a project
"""
import datetime
import logging
import os
import posixpath
import re
import json
import yaml
from pathlib import Path
from functools import lru_cache
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import String, DateTime, Integer, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import or_, and_, literal, func
from sqlalchemy.orm.exc import NoResultFound
from sqlalchemy.orm.attributes import flag_modified

import qaboard
from qaboard.config import storage_roots
from qaboard.conventions import is_upload_storage, storage_setting

# "from X import Y" can cause circular import errors..
from backend.models import Base, CiCommit  
# import backend.models as models
from backend import repos
from .. import uploads
from ..git_utils import git_pull, named_after
from ..storage import shared_folders

from ..reference_branch import reference_branch_of
from ..git_hosts.base import branch_from_ref
from ..config import default_outputs_root, default_artifacts_root

logger = logging.getLogger(__name__)


# Within `protected_ref_commits_cache()`, the clone's git references are read once
_protected_ref_commits_cache: ContextVar = ContextVar('protected_ref_commits_cache', default=None)

@contextmanager
def protected_ref_commits_cache():
  """
  Project.protected_ref_commits runs git commands (~40 ms with 3000 tags). Within this block, each clone's results
  are computed once, e.g. for projects that share a repository. Use it only for short operations: git references
  that change during the block are not seen.
  """
  if _protected_ref_commits_cache.get() is not None:  # nested: the outer block's cache
    yield
    return
  token = _protected_ref_commits_cache.set({})
  try:
    yield
  finally:
    _protected_ref_commits_cache.reset(token)


class Project(Base):
  __tablename__ = 'projects'
  id: Mapped[str] = mapped_column(String(), primary_key=True)
  data: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  latest_output_datetime: Mapped[datetime.datetime | None] = mapped_column(DateTime())
  # Its lifecycle (backend/projects.py). Projects from before have none of these but namespace_id.
  # the namespace of the id's first segment
  namespace_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('namespaces.id', ondelete='SET NULL'), nullable=True, index=True)
  created_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(), nullable=True)
  created_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  # api (POST /api/v1/projects, listed before its first commit), ingest (the first results), webhook (a push)
  created_via: Mapped[str | None] = mapped_column(String(), nullable=True)
  # archived projects are hidden from lists and refuse new results, until owners unarchive them
  archived_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(), nullable=True)
  archived_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  # the highest number its milestones got (backend/milestone_numbers.py): only grows, so that numbers are never given
  # twice. Null until the project's first milestone, or for projects created by an older server.
  last_milestone_number: Mapped[int | None] = mapped_column(Integer, nullable=True)

  ci_commits = relationship("CiCommit", order_by=CiCommit.authored_datetime, back_populates="project")


  def storage_roots(self, default_qaboard_config=None, user_name=None):
    """
    The locations where we save outputs and artifacts for this project.
    `user_name` replaces {user} in the storage settings, by default the server's user.
    Without a storage shared with runs (storage.shared_folders), it's the folder the server chose for the project's
    uploaded runs (backend/uploads.py), whatever qaboard.yaml says: clients write it.
    """
    if not shared_folders():
      base = uploads.new_runs_base(self.id) or uploads.upload_root() or default_outputs_root
      directory = base / self.id.strip('/')
      return {"outputs": directory, "artifacts": directory, "subproject": Path()}
    qaboard_config = self.data.get('qatools_config', {})
    if not qaboard_config.get('storage'):
      qaboard_config = default_qaboard_config
    # We need it for every commit and batch we serialize, and only those keys matter
    storage_config = {k: qaboard_config[k] for k in ('storage', 'ci_root') if k in qaboard_config} if qaboard_config is not None else None
    args = (self.id, self.id_git, self.id_relative, json.dumps(storage_config, sort_keys=True), os.environ.get('QA_STORAGE'), user_name)
    # Scripts that set QABOARD_NO_CACHE_USER change the {user} of storage paths as they go (e.g. scripts/migrate.py)
    if 'QABOARD_NO_CACHE_USER' in os.environ:
      return dict(_storage_roots.__wrapped__(*args))
    return dict(_storage_roots(*args))

  @property
  def id_git(self) -> str:
    """
    QA-Board can handle sub-projects. They share a git repo, but are based at different paths.
    The `id_git` is the name of the repository, and of the folder with its projects' files: always this project's id, or
    one of its parents'. Clients say it, others are ignored (git_utils.named_after).
    """
    repository = (self.data.get('git') or {}).get('path_with_namespace')
    if repository and named_after(self.id, repository):
      return repository
    # we assume 2 hierarchical layer max.... FIXME: it should saved as a fixed property of the project!
    match = re.search('([^/]+/[^/]+).*', self.id)
    return match.group(1) if match else self.id


  @property
  def id_relative(self) -> str:
    """
    QA-Board can handle sub-projects. They share a git repo, but are based at different paths.
    The `id_relative` is the project's directory, relative to the repository root.
    """
    # FIXME: this could really by computed when the project is updated, or cached...
    prefix = f"{self.id_git.rstrip('/')}/"
    return self.id[len(prefix):] if self.id.startswith(prefix) else ''


  @property
  def repo(self):
    try:
      project_url = (self.data.get('qatools_config') or {}).get('project', {}).get('url')
      return repos.get(self.id_git, git=self.data.get('git'), project_url=project_url)
    except Exception as e:
      logger.warning("Could not get the git repository of %s: %s", self.id_git, e)
    return None



  @property
  def config_milestones(self):
    """
    qaboard.yaml's `project.milestones`: git references (branches, tags, commits), as strings.
    It may be anything: a single reference, nothing (`milestones:`), numbers (commit ids YAML read as numbers)...
    """
    config = (self.data or {}).get("qatools_config")
    project_config = config.get("project") if isinstance(config, dict) else None
    milestones = project_config.get("milestones") if isinstance(project_config, dict) else None
    if milestones is None:
      return []
    if not isinstance(milestones, (list, tuple)):
      milestones = [milestones]
    # a commit id with only digits is a number in YAML. Other values (e.g. mappings) can't be references
    refs = [str(m).strip() for m in milestones if isinstance(m, (str, int)) and not isinstance(m, bool)]
    return [r for r in refs if r]

  @property
  def protected_refs(self):
    """Git references that qaboard.yaml protects from deletion: the reference branch, and `project.milestones`"""
    return [reference_branch_of(self.data), *self.config_milestones]

  @property
  def protected_ref_commits(self):
    """
    Commits qaboard.yaml protects: the latest on the reference branch, and its `project.milestones`
    (branches, tags or commits). The cleanup keeps all their results.
    Computed once per clone and refs within `protected_ref_commits_cache()`.
    """
    protected_refs = self.protected_refs
    cache = _protected_ref_commits_cache.get()
    key = (self.id_git, json.dumps(protected_refs, default=str))  # milestones may be anything in qaboard.yaml
    if cache is not None and key in cache:
      return list(cache[key])
    commits = self._protected_ref_commits(protected_refs)
    if cache is not None:
      cache[key] = commits
    return list(commits)

  def _protected_ref_commits(self, protected_refs):
    # each access opens the clone again (and starts git processes): we open it once
    repo = self.repo
    if not repo:
      return []
    # The latest commit on the protected branches, and the commits of tags (git resolves both).
    # Commits store as "branch" the first branch they were seen with: they are never listed with tags.
    # FIXME: it requires git access for now, but we should query CiCommits.filter(CiCommits.branch==r)
    commits = []
    for ref in protected_refs:
      try:
        commits.append(repo.commit(ref).hexsha)
      except Exception:
        pass
    # and tags named like remote branches. Only their names: reading every tag object is slow with thousands of tags
    tag_names = {tag.name for tag in repo.tags}
    for ref in protected_refs:
      if f'origin/{ref}' in tag_names:
        try:
          commits.append(repo.tags[f'origin/{ref}'].commit.hexsha)
        except Exception:
          pass
    return list(dict.fromkeys(commits))

  def milestones_on(self, hexsha=None):
    """The milestones of results from this project (they can be listed in another project), maybe only on a commit"""
    from .Milestone import Milestone
    query = Milestone.query.filter(or_(
      Milestone.commit_project_id == self.id,
      and_(Milestone.commit_project_id == None, Milestone.project_id == self.id),
    ))
    if hexsha:
      # milestones may use a short commit id
      # (not LIKE: "_" and "%" in a milestone's commit would be wildcards)
      query = query.filter(or_(
        Milestone.commit_hexsha == hexsha,
        and_(func.length(Milestone.commit_hexsha) >= 7, func.substr(literal(hexsha), 1, func.length(Milestone.commit_hexsha)) == Milestone.commit_hexsha),
      ))
    return query.all()

  @property
  def milestone_batches(self):
    """The batches that are milestones (a MilestoneBatches). Only their results are kept."""
    from ..milestones import MilestoneBatches
    return MilestoneBatches(self.milestones_on())

  @property
  def milestone_commits(self):
    """Commits with milestones or protected by qaboard.yaml. For cleanups that only know commits, not batches."""
    return [*self.protected_ref_commits, *self.milestone_batches.commits()]


  @staticmethod
  def get_or_create(session, **kwargs):
    try:
      project = session.query(Project).filter_by(**kwargs).one()
    except NoResultFound:
      # the id is a path in the storage, and in the grants: a/../b would be b's
      from ..access.policy import is_valid_project_id
      project_id = kwargs.get('id')
      if not is_valid_project_id(project_id, new=True):
        raise ValueError(f"Invalid project id: {project_id!r}, expected e.g. group/repo")
      project = Project(**kwargs)
    if not project.data:
      project.data = {}
    return project

  def __repr__(self):
    return f"<Project id='{self.id}' repo='{self.id_git}' subproject='{self.id_relative}'>"





def is_inside(path) -> bool:
  """Whether a path that clients name stays inside the folder we add it to: relative, without .."""
  path = Path(path)
  return not path.is_absolute() and '..' not in path.parts


@lru_cache(maxsize=1024)
def _storage_roots(project_id, id_git, id_relative, storage_config_json, qa_storage, user_name=None):
  # qa_storage: $QA_STORAGE overrides the storage config, it's part of the cache key
  storage_config = json.loads(storage_config_json)
  try:
    # projects without storage settings, when the caller has no defaults: the server's
    # (`qa` sends such projects' files to us, like those with `storage: upload`: each run says where we saved it)
    setting = storage_setting(storage_config, qa_storage)
    if storage_config is None or not setting:
      outputs_root, artifacts_root, subproject_for_artifacts = default_outputs_root, default_artifacts_root, Path()
    elif is_upload_storage(setting):
      # `storage: upload`: the project's runs send us their files, and each run says where we saved it (backend/uploads.py).
      # There is no storage of the project's own to read: its folder would be under the uploads'
      outputs_root = artifacts_root = uploads.upload_root() or default_outputs_root
      subproject_for_artifacts = Path()
    else:
      outputs_root, artifacts_root, subproject_for_artifacts = storage_roots(storage_config, Path(project_id), Path(id_relative), user_name=user_name)
      # the folders' URLs need absolute paths
      if not outputs_root.is_absolute() or not artifacts_root.is_absolute():
        raise ValueError(f"the storage isn't an absolute path: {outputs_root}, {artifacts_root}")
      # it's a folder under the commit's: an absolute path would replace it, for every commit
      if not is_inside(subproject_for_artifacts):
        raise ValueError(f"storage.artifacts.subproject isn't a relative path: {subproject_for_artifacts}")
  except Exception as e:
    logger.warning("Invalid storage settings for %s, we use the server's: %s: %s", project_id, type(e).__name__, e)
    outputs_root = default_outputs_root
    artifacts_root = default_artifacts_root
    subproject_for_artifacts = Path()
  # clients say the repository's name: it must stay a folder of the storage
  if not is_inside(id_git):
    logger.warning("Invalid repository name for %s, we use the project's: %s", project_id, id_git)
    id_git = project_id
  # immutable, since we cache it
  return (
    ("outputs", outputs_root / id_git),
    ("artifacts", artifacts_root / id_git),
    ("subproject", subproject_for_artifacts),
  )


def is_relative_to(path : Path, path_maybe_parent : Path) -> bool:
  try:
    path.relative_to(path_maybe_parent)
    return True
  except:
    return False


def update_project_data(project, data, db_session):
  project.data.update({'git': data['project']})
  db_session.add(project)
  # https://stackoverflow.com/questions/30088089/sqlalchemy-json-typedecorator-not-saving-correctly-issues-with-session-commit
  flag_modified(project, "data")
  db_session.commit()




def update_project(data, db_session):
  """
  Called on push webhooks.
  data: {ref, checkout_sha, project}, see `GitHost.parse_push` in git_hosts/base.py
        data['project'] is the repository's data (see git_hosts/__init__.py), stored as Project.data['git']
  """
  # TODO: refactor, call the logic in Commit.get_or_create
  branch = branch_from_ref(data['ref']) # data['ref'] => 'refs/heads/feature/Imu_preintegration'
  commit_id = data['checkout_sha']
  if not commit_id:
    return

  from .. import projects as projects_lib
  from ..settings import setting
  # The repository's projects are the one named after it, and its sub-projects (git_utils.named_after)
  repository = root_project_id = data['project']['path_with_namespace'] # eg => dvs/psp_swip
  # Without a policy that lets anyone create projects, pushes only update the projects that exist: there is no one to check
  create_new = setting('projects.create') == 'anywhere'

  def project_of(project_id):
    """The project, created if the policy allows it. None if not."""
    project = db_session.get(Project, project_id)
    if project is not None:
      return project
    if not create_new or not projects_lib.check_create(None, project_id).allowed:
      logger.info("Push to %s: not creating the project %s, projects.create doesn't let pushes create projects", repository, project_id)
      return None
    subdir = project_id[len(root_project_id):].strip('/')
    return projects_lib.create(None, project_id, via='webhook',
                               repository={"git_host": data['project'].get('host') or '', "repo_path": repository, "subdir": subdir})

  # Update the root project - all subprojects depend on it
  root_project = project_of(root_project_id)
  if root_project is None:
    return
  update_project_data(root_project, data, db_session)

  try:
    repo = repos.get(repository, git=data['project'])
    git_pull(repo)
  except Exception as e:
    logger.warning("Could not fetch the git repository of %s: %s", repository, type(e).__name__)
    return

  @lru_cache(maxsize=128)
  def parsed_content(commit_id, path):
    """Read and parse a file in the git repository"""
    try:
      content = repo.git.show(f'{commit_id}:{path}')
      if not content:
        return None
      if str(path).endswith('yaml'):
          return yaml.load(content, Loader=yaml.SafeLoader)        
      elif str(path).endswith('json'):
        return json.loads(content)
      return yaml.load(content, Loader=yaml.SafeLoader)
    except Exception as e:
      logger.warning("Could not read %s at %s in %s: %s: %s", path, commit_id, root_project_id, type(e).__name__, e)
      return None


  # List all the files named "qaboard.yaml" (or the legacy "qatools.yaml") in this commit
  repo_files = repo.git.ls_tree('--name-only', '-r', commit_id).splitlines()
  projects_config_paths = [Path(f) for f in repo_files if re.search(r'(/|^)qa(board|tools)\.yaml$', f)]
  for subproject_config_path in projects_config_paths:
    project_id = (Path(root_project_id) / subproject_config_path.parent).as_posix()
    # Make sure the it exists in the database, with up-to-date metadata
    project = project_of(project_id)
    if project is None:
      continue
    update_project_data(project, data, db_session)
    # we don't want to create commits ahead of time anymore
    # it started to cause issues with a huge monorepo with 100s of projects
    # and doesn't bring much value to users

    # To update the (sub)project configuration stored in the database,
    # we first need to read relevant qaboard.yaml files from this commit.
    config_paths = [p for p in projects_config_paths if is_relative_to(subproject_config_path.parent, p.parent)]
    config_paths.sort(key=lambda p: len(str(p)))

    qatools_config = {}
    # what paths in the configuration are relative to: the folder of the top qaboard.yaml (find_configs, qaboard/config.py)
    config_root = config_paths[0].parent
    for config_path in config_paths:
      config = parsed_content(commit_id, config_path)
      if isinstance(config, dict) and config.get('root'):
        # `root: true`: the qaboard.yaml above it don't count
        qatools_config, config_root = {}, config_path.parent
      if config is not None and not isinstance(config, dict):
        logger.warning("Ignoring %s in %s@%s: not a YAML mapping", config_path, root_project_id, commit_id)
        continue
      qatools_config = qaboard.merge(config, qatools_config)
    if "project" not in  qatools_config:
      qatools_config["project"] = {}
    qatools_config['project']['name'] = project_id

    # # We store the QA-Board configuration twice: at the project level and at the commit level
    # # - Commit-level info is important to let users easily tweak the outputs and metrics
    # #   they want to see when working on their branches 
    # ci_commit.data.update({'qatools_config': qatools_config})
    # - Project-level information is used as a default or when showing in the UI list of commits
    #   It is only updated when there are changes on the "reference branch" (eg master, develop...)
    #   This said, we also update project-level data when it's the first time we get a QA-Board config for a project
    is_initialization = 'qatools_config' not in project.data
    reference_branch = reference_branch_of(project.data, qatools_config)
    is_reference = branch == reference_branch
    if is_initialization or is_reference:
      project.data.update({'qatools_config': qatools_config,})
      flag_modified(project, "data")

    metrics_path = qatools_config.get('outputs', {}).get('metrics')
    if metrics_path:
      metrics = parsed_content(commit_id, posixpath.normpath(config_root / metrics_path))
      if metrics:
        # ci_commit.data.update({'qatools_metrics': metrics})
        # flag_modified(ci_commit, "data")
        if is_initialization or is_reference:
          project.data.update({'qatools_metrics': metrics})
          flag_modified(project, "data")
    elif is_initialization or is_reference:
      # qaboard.yaml doesn't name a metrics file anymore
      project.data.update({'qatools_metrics': {}})
      flag_modified(project, "data")

    # print('project.data :', project.data)
    # db_session.add(ci_commit)
    db_session.add(project)
    db_session.commit()
