"""
A version of the code on which we ran SLAM performance test.
"""
import logging
import os
import re
import fnmatch
import datetime
import subprocess
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import Boolean, Integer, String, DateTime, JSON, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import or_, text, UniqueConstraint, Index, orm
from sqlalchemy.orm import Mapped, mapped_column, relationship, selectinload
from sqlalchemy.orm.exc import NoResultFound, MultipleResultsFound
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.attributes import flag_modified

from qaboard.conventions import get_commit_dirs
from qaboard.api import dir_to_url

from backend.database import Base
from .Batch import Batch, batches_stats, no_stats
from .Output import Output, outputs_of_batches
from ..git_hosts import committer_avatar_url, committers
from ..fs_utils import rm_empty_parents, rmtree, freed_by_deleting
from ..run_folders import MAX_LISTED, RunFolder, describe as describe_runs, other_runs_in
from ..storage import check_storage_path, check_inside, shared_folders, UnsafePathError
from ..commit_ids import id_filter, is_full_id
from ..git_utils import find_branch, named_after
from ..reference_branch import reference_branch_of
from ..artifacts import UPLOADED_ARTIFACTS, MAX_CHECKED_FILES, artifacts_status, protected_by_siblings, is_kept, read_manifest, rmtree_except, ArtifactsUnavailable
from ..artifacts import normalize as normalize_path
from .. import git_refs, project_config, recreate_artifacts, locations, uploads

logger = logging.getLogger(__name__)



def normalize_email(email):
  email = str(email or '').strip().lower()
  return email if '@' in email else None


def known_branch(branch, hexsha) -> Optional[str]:
  """The branch, or None. Older versions of `qa` give the commit's id as its branch when they don't know it"""
  if not isinstance(branch, str) or not branch or (branch == hexsha and is_full_id(hexsha)):
    return None
  return branch


def from_ci(data) -> bool:
  """Sent by a CI job, not from someone's computer, nor by a batch started from QA-Board (they set CI too)"""
  context = data.get('run_context')
  origin = context.get('origin') if isinstance(context, dict) else None
  return (origin or data.get('job_type')) == 'ci'


class CiCommit(Base):
  """Refers to a git commit of the code
  on which we ran some SLAM performance test (likely in the CI).
  We keep some useful data in the database, but for the rest it used gitpython.
  """
  __tablename__ = 'ci_commits'
  id: Mapped[int] = mapped_column(Integer(), primary_key=True)
  hexsha: Mapped[str] = mapped_column(String(), index=True, nullable=False)
  # indexed by ix_ci_commits_project_id_authored_datetime below
  project_id: Mapped[str | None] = mapped_column(String(), ForeignKey('projects.id'))

  project = relationship("Project", back_populates="ci_commits")

  data: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')

  authored_datetime: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), index=True)
  committer_name: Mapped[str | None] = mapped_column(String(), index=True)
  # who wrote it (the author's email, else the committer's, lowercase), to show users their commits (backend/mine.py)
  author_email: Mapped[str | None] = mapped_column(String())
  message: Mapped[str | None] = mapped_column(String())
  # The first branch the commit was seen on, or the project's reference branch once the CI ran there (update_branch).
  # For commits first seen in a tag's CI job, the tag. All of them are in commit_refs: look for a branch's commits with
  # git_refs.on_branch()
  branch: Mapped[str | None] = mapped_column(String(), index=True)
  # Whether commit_refs has its branch. None: not yet, the worker will save it (git_refs.fill)
  refs_saved: Mapped[bool | None] = mapped_column(Boolean(), nullable=True)

  __table_args__ = (
    UniqueConstraint('project_id', 'hexsha', name='_project_hexsha'),
    # Lists of commits, newest first: a project's, a branch's, and the project's branches by latest activity.
    # Created by the migration e7f3b2a91c40 on existing databases.
    Index('ix_ci_commits_project_id_authored_datetime', 'project_id', authored_datetime.desc()),
    Index('ix_ci_commits_project_id_branch_authored_datetime', 'project_id', 'branch', authored_datetime.desc()),
    # The commits with new runs, whose storage usage must be updated (backend/storage_usage.py)
    Index('ix_ci_commits_latest_output_datetime', 'latest_output_datetime'),
    # Those whose branch isn't in commit_refs yet: none, but for a while after an upgrade (git_refs.py)
    Index('ix_ci_commits_refs_not_saved', 'project_id', 'id', postgresql_where=text('refs_saved IS NULL')),
    # Users' commits, created by the migration e9b1c3d5f7a2
    Index('ix_ci_commits_author_email', 'author_email'),
    # commits from before we saved emails are matched by name
    Index('ix_ci_commits_lower_committer_name', text('lower(committer_name)')),
  )
  # In the end there having a commit's parents is not all that useful for QA-Board:
  # not all commits are used for runs: e.g. CI runs only on pushed commits, so
  # that info is not enough to reconstruct the commit graph.
  # Right now we don't display parents in the web application, so we also remove it from the API. 
  # Instead of  JSON, we could use an Array of String instead, so that we can search for descendents. But do we really need it? 
  parents: Mapped[list[str] | None] = mapped_column(JSON())

  commit_dir_override: Mapped[str | None] = mapped_column(String())
  # Where the artifacts `qa save-artifacts` sent are in the project's bucket for artifacts (backend/buckets.py), like
  # outputs.storage_url: "s3://bucket/prefix/<project>/-/<commit>/artifacts/". Set by the server only, the first time
  # a file goes there; None: all on the server (uploaded_artifacts_dir) or in a shared storage. The manifests and the
  # files the server reads stay on the server (api/commit_artifacts.py `server_keeps`)
  storage_url: Mapped[str | None] = mapped_column(String(), nullable=True)
  # Right now we don't really use this field, it's always "git".
  # The client uses "local" in case there is no git info, but
  # even then it doesn't send the information!
  commit_type: Mapped[str | None] = mapped_column(String(), default='git')
  
  batches = relationship("Batch",
                         back_populates="ci_commit",
                         cascade="all, delete-orphan",
                         order_by=Batch.created_date,
                        )

  # When runs were last sent (or batches started from the web app). None: it never got any, e.g. a commit only
  # `qa save-artifacts` sent. The lists show commits that have batches or had runs (api.py commit_is_listed).
  latest_output_datetime: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
  # Whether its artifacts were deleted (what `qa save-artifacts` saved), nothing about its runs: they have their own `deleted`
  artifacts_deleted: Mapped[bool | None] = mapped_column(Boolean(), default=False)


  @orm.reconstructor
  def init_on_load(self):
    # not when it's deferred (load_data): reading it here would be a query per commit
    if 'data' not in orm.attributes.instance_state(self).unloaded and not self.data:
      self.data = {}

  def get_or_create_batch(self, label):
    session = orm.object_session(self)
    is_saved = session is not None and self.id is not None
    # Each result `qa` sends asks for its batch: we don't load the others (tunings can make hundreds, with their data)
    if is_saved and 'batches' in orm.attributes.instance_state(self).unloaded:
      matching_batch = session.query(Batch).filter(Batch.ci_commit_id == self.id, Batch.label == label).one_or_none()
    else:
      matching_batch = next((b for b in self.batches if b.label == label), None)
    if matching_batch is not None:
      return matching_batch
    if not is_saved:
      return Batch(ci_commit=self, label=label)
    # Requests often create the same batch at the same time (CI jobs starting `qa batch` together, the first runs of
    # a batch): checking then inserting would fail one of them on the (ci_commit_id, label) unique constraint.
    # The INSERT waits for another transaction that inserted the batch, then does nothing.
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    session.execute(
      pg_insert(Batch)
      .values(ci_commit_id=self.id, label=label)
      .on_conflict_do_nothing(index_elements=['ci_commit_id', 'label'])
    )
    batch = session.query(Batch).filter(Batch.ci_commit_id == self.id, Batch.label == label).one()
    if 'batches' not in orm.attributes.instance_state(self).unloaded and batch not in self.batches:
      self.batches.append(batch)
    return batch

  @property
  def ci_batch(self):
    return self.get_or_create_batch('default')


  @property
  def authored_date(self):
    return self.authored_datetime.date() if self.authored_datetime else None

  @property
  def artifacts_dir(self) -> Path:
    """Returns the folder in all the artifacts for this commit are stored."""
    return self.artifacts_dir_in(self.repo_artifacts_dir)

  def artifacts_dir_in(self, repo_artifacts_dir: Path) -> Path:
    """`repo_artifacts_dir`: the commit's, when we have it already"""
    return repo_artifacts_dir / self.project.id_relative if self.project.id_relative else repo_artifacts_dir

  @property
  def uploaded_artifacts_dir(self) -> Optional[Path]:
    """
    The folder of the artifacts `qa save-artifacts` sent over HTTP (projects without a storage shared with the
    server, backend/uploads.py), if it did: the repository's files. None otherwise.
    """
    location = (self.data or {}).get(UPLOADED_ARTIFACTS)
    if not location or not isinstance(location, str):
      return None
    directory = locations.local_path(location)
    # what the database says isn't enough: only a folder the server chose for this project
    return directory if uploads.is_commit_artifacts_dir(directory, self.project_id) else None

  @property
  def commit_dir(self) -> Path:
    """The commit's folder, in its project's. Clients say its id, which may not be git's (e.g. "<local:alice>")"""
    if not shared_folders():
      return Path(uploads.RUNS_FOLDER) / uploads.any_commit_folder(self.hexsha)
    directory = get_commit_dirs(self)
    # an id with "/" or ".." must not lead out of the project's folder
    if directory.is_absolute() or '..' in directory.parts:
      return Path('local') / uploads.folder_name(self.hexsha)
    return directory

  @property
  def repo_artifacts_dir(self) -> Path:
    uploaded = self.uploaded_artifacts_dir
    if uploaded is not None:
      return uploaded
    if not shared_folders():
      # Without a storage shared with runs, only the folder the server would have chosen: what qaboard.yaml's
      # `storage` or older clients (commit_dir_override) said could be another project's
      return self.repo_outputs_dir / uploads.ARTIFACTS_FOLDER
    if self.commit_dir_override:
      if self.project.id_relative:
        return Path(str(self.commit_dir_override).removesuffix(self.project.id_relative))
      else:
        return Path(self.commit_dir_override)
    config = self.data.get('qatools_config', {})
    config_storage = self.project.storage_roots(config)
    return config_storage['artifacts'] / self.commit_dir / config_storage["subproject"]

  def check_artifacts_dir(self) -> None:
    """Raises UnsafePathError unless the server may write, delete or run code in the commit's artifacts, as its project"""
    from backend.models import Project
    def project_ids():
      return [project_id for project_id, in session.query(Project.id)] if (session := orm.object_session(self)) else []
    for directory in {self.repo_artifacts_dir, self.artifacts_dir}:
      check_storage_path(directory)
      uploads.check_owner(directory, self.project.id, project_ids)

  @property
  def artifacts_url(self) -> str:
    return dir_to_url(self.artifacts_dir)

  @property
  def repo_artifacts_url(self) -> str:
    return dir_to_url(self.repo_artifacts_dir)


  @property
  def repo_outputs_dir(self):
    config = self.data.get('qatools_config', {})
    return self.project.storage_roots(config)['outputs'] / self.commit_dir

  @property
  def outputs_url(self) -> str:
    return dir_to_url(self.outputs_dir)

  @property
  def outputs_dir(self):
    # output dirs are now always saved, so we only call this to get output locations with usual conventions
    # e.g. when starting new tuning runs
    uploaded = self.uploaded_artifacts_dir
    if uploaded is not None:
      # Projects without a shared storage: the commit's folder in the project's uploaded runs, next to its artifacts
      # (backend/uploads.py). The batches started from QA-Board keep their scripts and logs there, inside the storage
      # roots, even when the server's default storage root isn't one of them.
      return uploaded.parent
    # (without a shared storage, the project's own folder: its id already has its path in the repository)
    if self.project.id_relative and shared_folders():
      return self.repo_outputs_dir / self.project.id_relative
    else:
      return self.repo_outputs_dir


  def __repr__(self):
    branch = re.sub('origin/', '', self.branch) if self.branch else 'None'
    return f"<CiCommit project='{self.project.id}' hexsha='{self.hexsha[:8]}' branch='{branch}' batches={len(self.batches)}>"



  def __init__(self, hexsha, *, project, branch=None, message=None, parents=None, authored_datetime=None, committer_name=None, commit_type='git'):
    self.hexsha = hexsha
    self.project = project
    self.branch = branch
    self.message = message if message else '<NA>'
    self.parents = parents
    self.authored_datetime = authored_datetime
    self.committer_name = committer_name if committer_name else 'unknown'
    self.commit_type = commit_type
    self.latest_output_datetime = None  # until it gets runs
    self.data = {}


  def save_artifacts(self):
    """
    Restores the artifacts that are defined in the source code: `git checkout && qa save-artifacts`.
    It won't restore build outputs (binaries...), for those see recreate_artifacts / restore_artifacts().
    """
    import tempfile
    from ..git_utils import git_pull
    from ..server_actions import require
    require('restore_artifacts')
    # workaround for SIRC, trying to save artifacts will crash because the storage assumes a product name
    if self.project.id_relative.endswith("tests/products"):
      return
    # hexsha comes from unauthenticated API calls, make sure git won't parse it as an option
    if not re.match(r'^[0-9a-fA-F]{4,64}$', self.hexsha):
      raise ValueError(f"Invalid commit id: {self.hexsha!r}")
    self.check_artifacts_dir()
    if not self.project.repo:
      raise ValueError(f"The server can't read the git repository of {self.project.id}, so it can't restore the artifacts from the source code.")

    with tempfile.TemporaryDirectory() as tmp_dir:
      tmp_dir_path = Path(tmp_dir) / 'worktree'
      # if it fails in dev, chmod -R 777 /var/qaboard/git/CDE-Users/HW_ALG/.git
      git_pull(self.project.repo)
      self.project.repo.git.worktree("add", "--detach", tmp_dir_path, self.hexsha)
      try:
        command = ['qa', 'save-artifacts', '--out', str(self.repo_artifacts_dir)]
        logger.info("Saving the artifacts of %s: %s, in %s", self, ' '.join(command), tmp_dir_path / self.project.id_relative)
        subprocess.run(command, cwd=tmp_dir_path / self.project.id_relative, check=True)
      finally:
        try:
          self.project.repo.git.worktree("remove", "--force", tmp_dir_path)
        except Exception as e: # the artifacts were saved, git will prune the worktree later
          logger.warning("Could not remove the git worktree %s: %s", tmp_dir_path, e)


  def artifacts_status(self, max_checked_files=MAX_CHECKED_FILES):
    """Can we run from this commit's artifacts? See artifacts.artifacts_status."""
    elsewhere, bucket_warning = None, None
    if self.storage_url:
      # most files are in the project's bucket for artifacts (api/commit_artifacts.py): one listing, not a request per file
      from ..api.commit_artifacts import commit_bucket, bucket_objects
      try:
        bucket = commit_bucket(self)
        in_bucket = bucket_objects(self, bucket) if bucket is not None else {}
        elsewhere = in_bucket.__contains__
      except Exception as e:
        bucket_warning = f"Could not list the artifacts in the project's bucket ({self.storage_url}): {e}"
        elsewhere = lambda path: True  # noqa: E731 (batches will say what's missing)
    status = artifacts_status(self.artifacts_dir, self.repo_artifacts_dir, is_subproject=bool(self.project.id_relative), max_checked_files=max_checked_files, elsewhere=elsewhere)
    if bucket_warning:
      status["warnings"].append(bucket_warning)
    if self.artifacts_deleted:
      # When only some artifacts were kept (storage.garbage.artifacts.keep), the files that are left look fine
      status["ok"] = False
      status["problems"].insert(0, "The artifacts were deleted.")
    return status

  @property
  def recreate_artifacts_settings(self):
    # The project's settings come from the latest commit on the reference branch: they are likely more up-to-date
    return recreate_artifacts.recreate_settings(
      self.project.data.get('qatools_config'),
      self.data.get('qatools_config'),
    )

  def restore_artifacts(self, user=None, force=False):
    """
    Brings the artifacts back (`user` is who asked, as in g.user): asks the CI to recreate them if `recreate_artifacts` is configured,
    otherwise restores the files from the source code. It runs code (git checkout && qa save-artifacts, a CI job): audited.
    Returns {status: restored|recreating|failed, message, ...}
    """
    from ..audit import audit, capped
    result = self._restore_artifacts(user=user, force=force)
    recreation = result.get("recreation") or {}
    # a recreation already in progress: nothing started now
    if not result.pop("in_progress", False):
      audit('artifacts.restore', 'commit', self.hexsha, self.hexsha[:8], project_id=self.project_id, meta={
        "via": recreation.get('via') or 'source code', "status": result["status"], "message": capped(result.get("message")),
      })
    return result

  def _restore_artifacts(self, user=None, force=False):
    """
    Brings the artifacts back (`user` is who asked, as in g.user): asks the CI to recreate them if `recreate_artifacts` is configured,
    otherwise restores the files from the source code.
    Returns {status: restored|recreating|failed, message, ...}
    """
    settings = self.recreate_artifacts_settings
    if refused := recreate_artifacts.refused(settings):
      return refused
    if settings:
      recreation = self.data.get('artifacts_recreation')
      if not force and recreation and recreate_artifacts.in_progress(recreation):
        return {"status": "recreating", "message": f"The artifacts are being recreated by {recreation.get('via')}, since {recreation['at']}.", "recreation": recreation, "in_progress": True}
      recreation = recreate_artifacts.trigger(settings, self, user=user)
      self.data = {**self.data, 'artifacts_recreation': recreation}
      flag_modified(self, "data")
      if recreation['status'] == 'failed':
        return {"status": "failed", "message": f"Could not recreate the artifacts with {recreation['via']}: {recreation.get('error')}", "recreation": recreation}
      return {"status": "recreating", "message": f"Asked {recreation['via']} to recreate the artifacts. Try again once it is done.", "recreation": recreation}
    try:
      self.save_artifacts()
    except Exception as e:
      return {"status": "failed", "message": f"Could not restore the artifacts from the source code: {e}"}
    self.artifacts_deleted = False
    status = self.artifacts_status()
    if not status["ok"]:
      self.artifacts_deleted = True
      return {"status": "failed", "message": "Restored the artifacts from the source code, but some are still missing: " + " ".join(status["problems"]), "artifacts": status}
    return {
      "status": "restored",
      "message": "Restored the artifacts from the source code. Build outputs (e.g. binaries) can't be restored this way: to rebuild them automatically, configure `recreate_artifacts` in qaboard.yaml.",
    }

  def ensure_artifacts(self, user=None):
    """
    Call before running from the artifacts (redo, tuning).
    If they are missing, we try to bring them back. Raises ArtifactsUnavailable if we can't run now.
    We never run with missing artifacts: e.g. without its qaboard.yaml, a subproject's runs would be saved in the parent project.
    """
    status = self.artifacts_status()
    if status["ok"]:
      # e.g. some files in the manifests are missing: users may not need them, we tell them
      return {"status": "incomplete", "message": " ".join(status["warnings"])} if status.get("warnings") else None
    # QA-Board may not have been told that the artifacts were deleted
    self.artifacts_deleted = True
    restored = self.restore_artifacts(user=user)
    if restored["status"] == "restored":
      warnings = self.artifacts_status().get("warnings", [])
      return {**restored, "message": " ".join([restored["message"], *warnings])}
    raise ArtifactsUnavailable(
      f"This commit's artifacts are not usable: {' '.join(status['problems'])} {restored['message']}",
      {**status, **restored},
    )


  def sibling_commits(self, session):
    """The same commit in the other (sub)projects of the repository, whose artifacts were not deleted"""
    id_git = self.project.id_git
    siblings = (session.query(CiCommit)
                .filter(CiCommit.hexsha == self.hexsha)
                .filter(CiCommit.artifacts_deleted.isnot(True))
                .filter(or_(CiCommit.project_id == id_git, CiCommit.project_id.startswith(f"{id_git}/"))))
    return [c for c in siblings if c is not self and c.project_id != self.project_id]

  def runs_in_artifacts(self, session, but=()):
    """
    The runs, of any project, whose files are in the artifacts' folder: with a single `storage`, commits have one folder
    for both. `but`: the ids of runs being deleted.
    """
    runs = other_runs_in(self.artifacts_dir, but=but)
    if runs:
      return runs
    # runs saved before 2020 don't say where they are: they're in their commit's folder
    unsaved = (session.query(Output).join(Batch, Output.batch_id == Batch.id).join(CiCommit, Batch.ci_commit_id == CiCommit.id)
               .filter(CiCommit.hexsha == self.hexsha, Output.deleted.isnot(True), Output.output_dir_override.is_(None)))
    return [RunFolder(o.id, o.public_id, str(o.output_dir)) for o in unsaved
            if o.id not in but and o.output_dir.is_relative_to(self.artifacts_dir)][:MAX_LISTED]

  def delete(self, ignore=None, keep=None, dryrun=False, session=None, by=None, deleted_runs=()):
    """
    Delete the commit's artifacts, and mark it as deleted.
    Files that other (sub)projects of the same commit still use are kept (it needs `session` to find them).
    Without manifests we can't tell the artifacts from the runs' files: if there are some in the folder, nothing is
    deleted, the commit isn't marked, and `kept_for_runs` says why. `deleted_runs`: the ids of the runs the caller
    is deleting, but hasn't saved as deleted yet.
    NOTE: We don't touch batches/outputs, you have to deal with them yourself.
          See hard_delete() in api/webhooks.py and clean.py
    Returns {nb_deleted, errors, kept, bytes}: `bytes` freed in the server's storage (or that would be, with `dryrun`)
    """
    summary = {"nb_deleted": 0, "errors": [], "kept": 0, "bytes": 0}
    try:
      self.check_artifacts_dir()
    except UnsafePathError as e:
      logger.warning("Not deleting the artifacts of %s: %s", self, e)
      summary["errors"].append(str(e))
      return summary
    siblings = self.sibling_commits(session) if session is not None else []
    is_protected = protected_by_siblings(self.repo_artifacts_dir, [(c.repo_artifacts_dir, c.artifacts_dir) for c in siblings], own_dir=self.artifacts_dir)
    if siblings:
      logger.info("Deleting the artifacts of %s: keeping the files used by %s", self, ', '.join(c.project_id for c in siblings))

    manifest_dir = self.artifacts_dir / 'manifests'
    # manifests/ can hold folders: groups named with a / (`__src/x` saves manifests/__src/x.json), or folders build
    # pipelines left there. Only files are manifests; when there are none, we delete the whole folder below.
    manifests = sorted(p for p in manifest_dir.rglob('*') if p.is_file()) if manifest_dir.is_dir() else []
    # the files the manifests list that we delete: in the project's bucket too, when the artifacts are there
    bucket_files = set()
    for manifest in manifests:
      group = manifest.relative_to(manifest_dir).with_suffix('').as_posix()
      if keep and group in keep:
        continue
      logger.debug("Deleting the artifacts of %s in %s", self, manifest.name)
      has_error = False
      try:
        files = read_manifest(manifest)
      except Exception as e:
        summary["errors"].append(f"{manifest}: {e}")
        continue
      for file in files.keys():
        if keep and is_kept(group, file, keep):
          summary["kept"] += 1
          continue
        if ignore and any(fnmatch.fnmatch(file, i) for i in ignore):
          continue
        if is_protected(file):
          summary["kept"] += 1
          continue
        file_to_delete = self.repo_artifacts_dir / file
        bucket_files.add(normalize_path(file))
        try:
          # manifests are written by users
          check_inside(file_to_delete, self.repo_artifacts_dir)
          if os.path.lexists(file_to_delete):
            logger.debug("Deleting %s", file_to_delete)
            summary["bytes"] += freed_by_deleting(file_to_delete)
            if not dryrun:
              rmtree(file_to_delete)
              rm_empty_parents(file_to_delete)
            summary["nb_deleted"] += 1
        except Exception as e:
          has_error = True
          summary["errors"].append(f"Could not remove {file_to_delete}: {e}")
      if not has_error and not dryrun:
        try: # FIXME: umask 0 when writing the manifest file!
          rmtree(manifest)
          rm_empty_parents(manifest)
        except Exception as e:
          summary["errors"].append(f"Could not remove {manifest}: {e}")
    if not manifests and self.artifacts_dir.exists():
      runs = self.runs_in_artifacts(session, but=deleted_runs) if session is not None else []
      if runs:
        summary["kept_for_runs"] = f"{self.artifacts_dir} has no artifacts' manifests, and has the files of {describe_runs(runs)}: it's kept"
        logger.info("Not deleting the artifacts of %s: %s", self, summary["kept_for_runs"])
        return summary
      logger.info("No artifact manifests for %s (%s): deleting everything in %s", self, self.authored_datetime, self.artifacts_dir)
      try:
        if is_protected:
          summary["nb_deleted"] += rmtree_except(self.artifacts_dir, self.repo_artifacts_dir, is_protected, rmtree, dryrun=dryrun)
        else:
          summary["bytes"] += freed_by_deleting(self.artifacts_dir)
          summary["nb_deleted"] += 1 if dryrun else rmtree(self.artifacts_dir)
          if not dryrun:
            rm_empty_parents(self.artifacts_dir)
      except Exception as e:
        summary["errors"].append(str(e))

    if self.storage_url:
      self._delete_bucket_files(bucket_files, everything=not keep and not ignore and not summary["kept"], dryrun=dryrun, summary=summary)

    if summary["errors"]:
      logger.warning("Deleting the artifacts of %s: %d errors: %s", self, len(summary["errors"]), "; ".join(summary["errors"]))
    if not dryrun:
      # Even after a partial deletion, we can't run from the artifacts anymore
      self.artifacts_deleted = True
      self.data = {**(self.data or {}), 'artifacts_deleted': {
        "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "by": by,
        "nb_deleted": summary["nb_deleted"],
        "errors": summary["errors"][:10],
        "kept_for": [c.project_id for c in siblings],
      }}
      flag_modified(self, "data")
    return summary

  def _delete_bucket_files(self, paths, everything: bool, dryrun: bool, summary: dict) -> None:
    """
    Deletes `paths` (in the repository) of the commit's artifacts in its bucket, or with `everything` all it has there,
    like Output.delete_bucket_files. Never raises: a bucket that is gone, or that QA-Board may not delete from, leaves
    them to its owners (data.artifacts_bucket_left says why).
    """
    from .. import buckets
    left = None
    try:
      bucket = buckets.of_url(self.storage_url, self.project_id)
      if bucket is None or not self.storage_url:
        left = 'no bucket is connected for these artifacts anymore'
      elif not bucket.deletes:
        left = "QA-Board doesn't delete from this bucket"
      elif dryrun:
        prefix = buckets.key_of(self.storage_url)
        summary["nb_deleted"] += sum(1 for item in buckets.list_objects(bucket, prefix) if everything or item['key'][len(prefix):] in paths)
      else:
        deleted = buckets.delete_prefix(bucket, buckets.key_of(self.storage_url), keep=None if everything else (lambda path: path not in paths))
        summary["nb_deleted"] += deleted
        logger.debug("Deleted %s artifacts of %s in %s", deleted, self, self.storage_url)
    except Exception as e:
      logger.warning("Could not delete the artifacts of %s in %s: %s", self, self.storage_url, e)
      left = str(e)[:300]
      summary["errors"].append(f"The project's bucket: {left}")
    if not dryrun:
      self.data = {**(self.data or {}), 'artifacts_bucket_left': left} if left else {k: v for k, v in (self.data or {}).items() if k != 'artifacts_bucket_left'}
      flag_modified(self, "data")

  @staticmethod
  def get_or_create(session, hexsha, project_id, data=None, existing_only=False):
    """
    The commit `hexsha` of the project, created if needed with what clients tell us about it (`data`, see
    qaboard/payloads.py), which may also update the project's configuration.
    `existing_only`: for batch tokens (actor.is_batch_request), the commit must exist, with exactly this id, and
    nothing changes: raises LookupError otherwise.
    """
    if existing_only:
      ci_commit = (session.query(CiCommit)
                   .filter(CiCommit.project_id == project_id, CiCommit.hexsha == hexsha)
                   .one_or_none())
      if ci_commit is None:
        raise LookupError(f"QA-Board doesn't know the commit {hexsha} in {project_id}, and batch tokens don't create commits.")
      if ci_commit.data is None:
        ci_commit.data = {}
      return ci_commit
    if data and data.get('qaboard_config') and not project_config.is_usable(data['qaboard_config']):
      logger.warning("Ignoring the configuration sent with %s of %s: it isn't a qaboard.yaml", hexsha, project_id)
      data = {key: value for key, value in data.items() if key not in ('qaboard_config', 'qaboard_metrics')}
    try:
      ci_commit =(session.query(CiCommit)
                         .filter(
                           CiCommit.project_id==project_id,
                           id_filter(CiCommit.hexsha, hexsha),
                         )
                         .one())
    except MultipleResultsFound:
      # only for the start of an id. `qa` sends full ones
      raise ValueError(f"several commits of {project_id} start with {hexsha}: give its full id")
    except NoResultFound:
      try:
        from backend.models import Project
        project = Project.get_or_create(session=session, id=project_id)
        if data and data.get('qaboard_config'):
          sent_project = data["qaboard_config"].get('project') or {}
          # The project's configuration comes from its reference branch, or from the first commit we see
          is_initialization = not project.data or 'qatools_config' not in project.data
          reference_branch = reference_branch_of(project.data, data["qaboard_config"])
          is_reference = data.get("commit_branch") == reference_branch
          if is_reference and not is_initialization:
            # the branch is what the sender says: admins choose whom to believe
            from backend.sender_trust import speaks_for_branch, warn_not_updated
            is_reference = speaks_for_branch(project_id, reference_branch)
            if not is_reference and from_ci(data) and data['qaboard_config'] != project.data['qatools_config']:
              warn_not_updated(project_id, reference_branch)
          if is_initialization or is_reference:
            # FIXME: We put in Project.data.git the content of
            #       https://docs.gitlab.com/ee/user/project/integrations/webhooks.html#push-events
            # FIXME: We should really have Project.data.gitlab/github/...
            if "git" not in project.data:
              project.data["git"] = {}
            if "path_with_namespace" not in project.data["git"] and "name" in sent_project: # FIXME: it really should be Project.root
              root = data.get('project_root') or sent_project["name"]
              if named_after(project_id, root):
                project.data["git"]["path_with_namespace"] = root
            project.data.update({'qatools_config': data['qaboard_config']})
            if "qaboard_metrics" in data:
              project.data.update({'qatools_metrics': data["qaboard_metrics"]})
            flag_modified(project, "data")
        # Clients like the CLI tell us about the commit, then we don't need its git repository.
        # Only the date is required, they can leave out what they don't know (e.g. the branch).
        if data and data.get("commit_authored_datetime"):
          git_parents = data.get("commit_parents")
          git_message = data.get("commit_message")
          git_committer_name = data.get("commit_committer_name")
          git_author_email = data.get("commit_author_email") or data.get("commit_committer_email")
          git_authored_datetime = data["commit_authored_datetime"]
          git_branch = known_branch(data.get("commit_branch"), hexsha)
        else:
          # If the project is connected to a git repo, we try to use it
          git_commit = project.repo.commit(hexsha)
          git_parents = [c.hexsha for c in git_commit.parents]
          git_message = git_commit.message
          git_committer_name = git_commit.committer.name
          git_author_email = getattr(getattr(git_commit, "author", None), "email", None) or getattr(git_commit.committer, "email", None)
          git_authored_datetime = git_commit.authored_datetime
          # commits belong to many branches, so this is a guess
          git_branch = find_branch(hexsha, project.repo)
        if data and data.get("commit_committer_email"):
          # For avatars. The CLI is not authenticated: it can't overwrite what webhooks told us.
          committers.remember([{"name": git_committer_name, "email": data["commit_committer_email"]}], overwrite=False)
        ci_commit = CiCommit(
          hexsha,
          project=project,
          commit_type='git', # we don't use anything else
          parents=git_parents,
          message=git_message,
          committer_name=git_committer_name,
          authored_datetime=git_authored_datetime,
          branch=git_branch,
        )
        ci_commit.author_email = normalize_email(git_author_email)
        if data and named_after(project_id, data.get('project_root')):
          if not ci_commit.data:
            ci_commit.data = {}
          if not ci_commit.data.get('git'):
            ci_commit.data['git'] = {}
          ci_commit.data['git'].update({"path_with_namespace": data['project_root']})
          flag_modified(ci_commit, "data")

        if data:
          if 'qaboard_config' in data:
            ci_commit.data.update({'qatools_config': data['qaboard_config']})
          if "qaboard_metrics" in data:
            ci_commit.data.update({'qatools_metrics': data['qaboard_metrics']})
          flag_modified(ci_commit, "data")
        try:
          session.add(ci_commit)
          session.commit()
        except IntegrityError:
          # https://stackoverflow.com/questions/2546207/does-sqlalchemy-have-an-equivalent-of-djangos-get-or-create
          session.rollback()
          ci_commit =(
            session.query(CiCommit)
            .filter(
              CiCommit.project_id==project_id,
              CiCommit.hexsha == hexsha,
            )
            .one()
          )
      except ValueError:
        error = f'could not create a commit for {hexsha}'
        logger.error(error)
        raise ValueError(error)
    if not ci_commit.data:
      ci_commit.data = {}
    branch_before = ci_commit.branch
    ci_commit.update_branch(data)
    git_refs.save(session, ci_commit, data, branch_before)
    # The commit may have been created without its configuration (e.g. opened in the web app before `qa` ran on it).
    # Without it, QA-Board can't find its batch files.
    if data and data.get('qaboard_config') and not ci_commit.data.get('qatools_config'):
      ci_commit.data['qatools_config'] = data['qaboard_config']
      flag_modified(ci_commit, "data")
    # Same for its metrics file: else the metrics declared in code that its runs send would hide the project's
    if data and "qaboard_metrics" in data and ci_commit.data.get('qatools_metrics') is None:
      ci_commit.data['qatools_metrics'] = data['qaboard_metrics']
      flag_modified(ci_commit, "data")
    # Runs send their repository's default branch: the reference of projects whose qaboard.yaml doesn't set
    # project.reference_branch (reference_branch.py). We keep the first: git servers' webhooks know better
    default_branch = data.get('project_default_branch') if data else None
    if isinstance(default_branch, str) and 0 < len(default_branch) <= 255 and ci_commit.project is not None:
      project_data = ci_commit.project.data or {}
      git = value if isinstance(value := project_data.get('git'), dict) else {}
      if not git.get('default_branch'):
        ci_commit.project.data = {**project_data, 'git': {**git, 'default_branch': default_branch}}
        flag_modified(ci_commit.project, "data")
    # Commits from before we saved emails get theirs when `qa` sends results again
    sent_email = data and (data.get("commit_author_email") or data.get("commit_committer_email"))
    if sent_email and not getattr(ci_commit, 'author_email', None) and \
       (data.get("commit_committer_name") or '').strip().lower() == (ci_commit.committer_name or '').strip().lower():
      ci_commit.author_email = normalize_email(sent_email)
    # its project's configuration, when we knew the commit already
    project_config.follow_reference(session, ci_commit, data)
    return ci_commit

  def update_branch(self, data):
    """
    The branch we show for the commit, among those it was seen on (git_refs.py): the first one, then the reference branch
    once the CI ran there: after a fast-forward merge, or from a merge queue, it's the same commit.
    """
    branch = known_branch((data or {}).get('commit_branch'), self.hexsha)
    # (jobs of tags send their tag as their branch)
    if not branch or branch == self.branch or branch == data.get('commit_tag'):
      return
    # when we don't know its branch, any is better: like for new commits
    if known_branch(self.branch, self.hexsha):
      reference = reference_branch_of(self.project.data if self.project else None)
      if branch != reference or self.branch == f'origin/{reference}' or not from_ci(data):
        return
      # the branch is what the CI's environment variables say. Its token can show it's not true
      from backend.sender_trust import ran_elsewhere
      if ran_elsewhere(reference):
        return
    logger.info("%s of %s is now on %s (was: %s)", self.hexsha, self.project_id, branch, self.branch)
    self.branch = branch

  def _get_avatar_url(self):
    """The committer's avatar, from what we know about the git host and the committers. No network calls."""
    project_data = self.project.data or {}
    project_url = (project_data.get('qatools_config') or {}).get('project', {}).get('url')
    return committer_avatar_url(self.committer_name, project_data.get('git'), project_url)

  def to_dict(self, db_session, with_aggregation=None, with_batches=None, with_outputs=False, batch_stats=None, cache=None, outputs=None, same_config_as=None):
    """
    `batch_stats`: the batches' counts of outputs and aggregated metrics, from batches_stats(). Queried if not given.
    `cache`: a dict to share when serializing many commits of a project, for what doesn't change between them.
    `outputs`: with `with_outputs`, the batches' serialized outputs, from outputs_of_batches(). Queried if not given.
    `same_config_as`: the id of a commit of the list with the same configuration (load_data): we don't send it again.
    """
    batches = [b for b in self.batches if not with_batches or b.label in with_batches]
    if batch_stats is None:
      batch_stats = batches_stats(db_session, [b.id for b in batches], with_aggregation)
    if with_outputs and outputs is None:
      outputs = outputs_of_batches(db_session, batches)
    if cache is None:
      cache = {}
    # e.g. GitHub avatars need an API call
    avatar_key = ('committer_avatar_url', self.project_id, self.committer_name)
    if avatar_key not in cache:
      cache[avatar_key] = self._get_avatar_url()
    repo_artifacts_dir = self.repo_artifacts_dir
    repo_artifacts_url = dir_to_url(repo_artifacts_dir)
    artifacts_url = dir_to_url(self.artifacts_dir_in(repo_artifacts_dir))
    outputs_dir = self.outputs_dir
    out = {
        'id': self.hexsha,
        # 'type': self.commit_type,
        # Clients may not know the branch. The web app expects a string, it treats '' as no branch
        'branch': re.sub('origin/', '', self.branch) if self.branch else '',
        # Not used anywhere in the web application, and it's not all that useful (see earlier comment)
        # 'parents': [p for p in self.parents] if self.parents else [],
        'message': self.message,
        'committer_name': self.committer_name,
        'committer_avatar_url': cache[avatar_key],
        'authored_datetime': self.authored_datetime.isoformat() if self.authored_datetime else None,
        'authored_date': authored_date.isoformat() if (authored_date := self.authored_date) else None,
        'latest_output_datetime': self.latest_output_datetime.isoformat() if self.latest_output_datetime else None,
        'artifacts_deleted': self.artifacts_deleted,
        # the former name, for older clients
        'deleted': self.artifacts_deleted,
        "data": self.data,
        'outputs_url': dir_to_url(outputs_dir),
        'artifacts_url': artifacts_url,
        'repo_artifacts_url': repo_artifacts_url,
        'commit_dir_url': artifacts_url,           # backward compat for a while if projects using QA-Board rely on the API...
        'repo_commit_dir_url': repo_artifacts_url, # idem
        'batches': {
          b.label: b.to_dict(db_session, with_outputs=with_outputs, with_aggregation=with_aggregation, stats=batch_stats.get(b.id, no_stats),
                             outputs=outputs.get(b.id, {}) if with_outputs and outputs is not None else None, outputs_dir=outputs_dir)
          for b in batches
        },
    }
    if same_config_as:
      out["data"] = {key: value for key, value in self.data.items() if key not in CONFIG_KEYS}
      out["same_config_as"] = same_config_as
    return out




# In CiCommit.data: the commit's qaboard.yaml and metrics. Nearly all its size, and often the same for all the commits of a list
CONFIG_KEYS = ('qatools_config', 'qatools_metrics')

# `|| '{}'` with OFFSET 0: the data is decompressed once, not each time we read a key
CONFIG_HASHES_SQL = text("""
  SELECT c.id, jsonb_hash_extended(d.data->'qatools_config', 0), jsonb_hash_extended(d.data->'qatools_metrics', 0)
  FROM ci_commits c CROSS JOIN LATERAL (SELECT c.data || CAST('{}' AS jsonb) AS data OFFSET 0) d
  WHERE c.id = ANY(:ids)
""")
LOAD_DATA_SQL = text("""
  SELECT id, CASE WHEN id = ANY(:without_config) THEN data - CAST(:keys AS text[]) ELSE data END
  FROM ci_commits WHERE id = ANY(:ids)
""")


def load_data(session, commits) -> dict:
  """
  Loads the `data` of commits queried with defer(CiCommit.data). Returns {commit.id: the first commit of the list with
  the same configuration}, for those that aren't the first with theirs. PostgreSQL compares configurations much faster than
  it sends them and we parse them (15 kB per commit), so we read each once: those commits share the first's objects, don't
  change them in place.
  """
  if not commits:
    return {}
  ids = [c.id for c in commits]
  hashes = {id: key for id, *key in session.execute(CONFIG_HASHES_SQL, {"ids": ids}) if key != [None, None]}
  first_with, same_as = {}, {}
  for commit in commits:
    if commit.id in hashes:
      first = first_with.setdefault(tuple(hashes[commit.id]), commit)
      if first is not commit:
        same_as[commit.id] = first
  # (deleted since we listed them: as if they had no data)
  rows = {id: data or {} for id, data in session.execute(LOAD_DATA_SQL, {"ids": ids, "without_config": list(same_as), "keys": list(CONFIG_KEYS)})}
  for commit in commits:
    data = rows.get(commit.id, {})
    if commit.id in same_as:
      config = rows.get(same_as[commit.id].id, {})
      data = {**data, **{key: config[key] for key in CONFIG_KEYS if key in config}}
    orm.attributes.set_committed_value(commit, 'data', data)
  return same_as


def latest_successful_commit(session, project_id, branch, batch_label=None, within_last=20):
  """
  Returns the latest commit on a given branch where we got valid outputs (in the batch `batch_label` if given),
  with its batches loaded. Only the latest within_last commits are checked...
  """
  latest_commits = (session
                    .query(CiCommit.id)
                    .filter(CiCommit.project_id==project_id)
                   )
  # without a branch we fallback to "any" commit with results
  if branch:
    latest_commits = latest_commits.filter(git_refs.on_branch(session, branch, project_id))
  latest_commits = latest_commits.order_by(CiCommit.authored_datetime.desc()).limit(within_last)
  valid_outputs = (session
                   .query(Output.id)
                   .join(Batch, Output.batch_id==Batch.id)
                   .filter(
                     Batch.ci_commit_id==CiCommit.id,
                     Output.is_failed.isnot(True),
                     Output.is_pending.isnot(True),
                   )
                  )
  if batch_label:
    valid_outputs = valid_outputs.filter(Batch.label==batch_label)
  return (session
          .query(CiCommit)
          .options(selectinload(CiCommit.batches))
          .filter(
            CiCommit.id.in_(latest_commits.subquery().select()),
            valid_outputs.exists(),
          )
          .order_by(CiCommit.authored_datetime.desc())
          .first()
         )

