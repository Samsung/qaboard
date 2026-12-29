#!/usr/bin/env python
"""
Remove old outputs and artifacts from storage.
We look at the commits without new runs for a while that still have runs (or artifacts, if they are deleted too).
By default, we keep the results of:
- all the commits of the reference branch (only its latest commit with `can_delete_reference_branch`),
- the branches, tags and commits listed in qaboard.yaml's `project.milestones`,
- the batches saved as milestones in the web app: only those batches, not the commit's other batches.
Commits whose branch we don't know are cleaned like the others. The server reads git only to resolve
`project.milestones`: projects that list some and that it can't clone are skipped.

Runs and artifacts are deleted independently: `CiCommit.artifacts_deleted` says nothing about the runs.
Old commits with nothing left, no batches and no artifacts, are deleted (the hard_delete job removes empty batches).

How long results and artifacts are kept is set per project, in its Admin → Retention page (backend/retention.py): by default,
the server's `retention.default` for the results, and forever for the artifacts. `keep_artifacts` lists artifact groups or
paths that are never deleted.

Notes:
- If you change those settings, the artifacts already deleted don't come back, and those kept don't get deleted.
- When runs use a commit whose artifacts were deleted, or you upload manifests for it, its artifacts are marked as there again.
"""
import logging
import re
import glob
import datetime
from contextlib import contextmanager
from backend import clock
from pathlib import Path
from typing import NamedTuple, Optional

import click
from click import secho
from sqlalchemy import Numeric, and_, case, cast, false, func, not_, or_
from sqlalchemy.dialects.postgresql import JSONB

from . import retention
from .commit_ids import id_filter
from .database import condition, db_session
from .models import Project, CiCommit, Batch, Output
from .models.Project import protected_ref_commits_cache
from .durations import parse_time
from .run_folders import SharedFolderError, describe as describe_runs, other_runs_in
from .audit import system_audit

logger = logging.getLogger(__name__)


now = clock.utcnow()


def mark_artifacts_deleted(hexsha, project_prefix, deleted_dir, by):
    """Marks as deleted the artifacts of a commit in the projects of a repository whose artifacts were in a folder we deleted."""
    db_session.expunge_all() # don't save the helper CiCommit objects
    commits = (db_session.query(CiCommit)
               .filter(id_filter(CiCommit.hexsha, hexsha))
               .filter(or_(CiCommit.project_id == project_prefix, CiCommit.project_id.startswith(f"{project_prefix}/"))))
    for commit in commits:
        try:
            if not Path(commit.artifacts_dir).resolve().is_relative_to(Path(deleted_dir).resolve()):
                continue # stored in another artifacts root
        except Exception as e:
            logger.warning("%s: %s", commit, e)
            continue
        commit.artifacts_deleted = True
        commit.data = {**(commit.data or {}), 'artifacts_deleted': {"at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "by": by}}
        db_session.add(commit)
    db_session.commit()


def is_milestone_commit(hexsha, milestone_commits) -> bool:
    """
    Whether a commit id is one of the milestones' commits. Either may be shortened: folders are named with part of the id,
    commits we can't find in git keep that part, and milestones can be saved with a short id (at least 7 characters).
    """
    return any(c == hexsha or c.startswith(hexsha) or (len(c) >= 7 and hexsha.startswith(c)) for c in milestone_commits)


# TODO: remove __all__ the output folders for deleted results +3months
# TODO: remove all files in artifacts by fixing permission issues

def _untracked_cleanup_options(roots_help):
  def decorate(f):
    for option in reversed([
      click.option('--project', 'project_id', required=True, help="The project whose repository the folders' commits are in, e.g. group/repo"),
      click.option('--exclude', 'excluded', multiple=True, help="Projects under --project whose milestones are not protected (prefixes, e.g. group/repo/legacy)"),
      click.option('--root', 'roots', multiple=True, required=True, help=roots_help),
      click.option('--older-than', default='3weeks', show_default=True, help="Only delete the folders of commits older than this"),
    ]):
      f = option(f)
    return f
  return decorate


def _milestone_commits(project_id, excluded):
    """The commits protected by the milestones of a project and its subprojects (they share a clone)"""
    milestone_commits = set()
    projects = db_session.query(Project).filter(Project.id.startswith(project_id))
    for prefix in excluded:
        projects = projects.filter(not_(Project.id.startswith(prefix)))
    with protected_ref_commits_cache():  # the projects share a clone
        for project in projects:
            logger.info("Milestones of %s", project.id)
            milestone_commits.update(set(project.milestone_commits))
    return milestone_commits


def _clean_untracked(kind, project_id, excluded, roots, older_than, by):
    """
    Deletes the old commit folders (<root>/<2 first characters of the commit>/<the rest>) the database may not know,
    unless a milestone protects their commit. kind: "artifacts" or "outputs".
    """
    from .git_utils import git_pull
    from .storage import shared_folders
    if not shared_folders():
        # commits' folders are the ones the server chose (CiCommit.repo_artifacts_dir), not those found here
        raise click.ClickException("This server has no storage shared with runs (storage.shared_folders): find what it doesn't track with a scan, in Admin > Storage.")
    milestone_commits = _milestone_commits(project_id, excluded)
    secho(f"Protecting {len(milestone_commits)} commits", fg='blue')
    project = db_session.query(Project).filter(Project.id == project_id).one()
    git_pull(project.repo)

    roots = [match for root in roots for match in (glob.glob(root) or [root])]
    for root in roots:
        root = Path(root)
        def iter_hashsha_dir():
            for hash2 in root.iterdir():
                if len(hash2.name) != 2:
                    continue
                for hash16 in hash2.iterdir():
                    hexsha = hash2.name + hash16.name
                    yield hexsha, hash16

        for hexsha, commit_dir in iter_hashsha_dir():
            try:
                commit = project.repo.commit(hexsha)
                hexsha = commit.hexsha
            except Exception: # force pushes, rebases... some commits won't be fetched
                commit = None
                logger.info("The commit %s isn't in the git repository", hexsha)
            try:
                if commit is None:
                    raise LookupError(hexsha)
                created_datetime = commit.authored_datetime
            except Exception:
                ctime = commit_dir.stat().st_ctime
                created_datetime = datetime.datetime.fromtimestamp(ctime).astimezone()
            is_old = created_datetime < now.astimezone() - parse_time(older_than)
            if not is_old or is_milestone_commit(hexsha, milestone_commits):
                continue
            logger.info("Deleting %s (%s)", commit_dir, created_datetime)
            if kind == 'artifacts' and (runs := other_runs_in(commit_dir)):
                # a single `storage` for the artifacts and the runs
                logger.warning("Keeping %s: it has the files of %s", commit_dir, describe_runs(runs))
                continue
            ci_commit = CiCommit(hexsha=hexsha, project=project)
            try:
                nb_manifests_dir = 0
                for qatools_path in commit_dir.rglob('manifests'):
                    nb_manifests_dir += 1
                    ci_commit.commit_dir_override = qatools_path.parent
                    logger.debug("Deleting the %s in %s", kind, ci_commit.commit_dir_override)
                    ci_commit.delete()
                if not nb_manifests_dir:
                    ci_commit.commit_dir_override = commit_dir
                    logger.debug("Deleting the %s in %s", kind, ci_commit.commit_dir_override)
                    ci_commit.delete()
            except Exception as e: # empty parent folders will be deleted, including the folder we iterate in...
                # __pycache__ can be owned by a different user that the one that created the folder...
                logger.warning("Could not delete %s: %s", commit_dir, e)
            if kind == 'artifacts':
                # ci_commit is only a helper, not the commits QA-Board knows: tell them their artifacts are gone
                mark_artifacts_deleted(hexsha, project_id, commit_dir, by=by)


@click.command()
@_untracked_cleanup_options("Where to look for artifacts: folders of commits, e.g. /mnt/artifacts/group/repo")
def clean_untracked_artifacts(project_id, excluded, roots, older_than):
    """
    Deletes old commits' artifacts in folders the database may not know about, except the milestones'.
    WARNING: don't run this unless you know what you are doing
    """
    _clean_untracked('artifacts', project_id, excluded, roots, older_than, by="clean_untracked_artifacts")


@click.command()
@_untracked_cleanup_options("Where to look for outputs: folders of commits, e.g. /mnt/outputs/alice/group/repo (globs allowed)")
def clean_untracked_outputs(project_id, excluded, roots, older_than):
    """
    Deletes old commits' outputs in folders the database may not know about, except the milestones'.
    WARNING: don't run this unless you know what you are doing
    """
    _clean_untracked('outputs', project_id, excluded, roots, older_than, by="clean_untracked_outputs")



class GarbageEvent:
  """
  One audit event per project per pass (storage.garbage_collect, storage.delete_artifacts, storage.hard_delete,
  storage.delete_paths), recorded with its first deletion, then counting as it goes: each commit's deletion is committed
  with the counts so far. Dry runs record nothing: they change nothing, and roll back.
  """
  COUNTS = ("runs", "commits", "commits_deleted", "artifacts", "artifacts_files", "bytes")

  def __init__(self, project_id, settings, action='storage.garbage_collect', label='garbage collection', counts=COUNTS):
    self.project_id, self.settings, self.event = project_id, settings, None
    self.action, self.label = action, label
    self.counts = dict.fromkeys(counts, 0)

  def add(self, **counts):
    for k, v in counts.items():
      self.counts[k] += v
    if not any(self.counts.values()):
      return
    meta = {**self.counts, **self.settings}
    if self.event is None:
      self.event = system_audit(self.action, label=self.label, target_type='project', target_id=self.project_id,
                                target_label=self.project_id, project_id=self.project_id, meta=meta)
    else:
      db_session.add(self.event)  # jobs forget what they loaded between pages of commits (expunge_all)
      self.event.meta = meta
      # QABOARD_AUDIT_STDOUT prints the counts once, when the project is done (finish)
      self.event.audit_quiet = True

  @contextmanager
  def undone_on_error(self):
    """Around `add` and the commit, for jobs that go on after a deletion the database refused: it isn't counted"""
    event, counts = self.event, dict(self.counts)
    try:
      yield
    except Exception:
      self.event, self.counts = event, counts
      raise

  def finish(self):
    if self.event is not None:
      db_session.add(self.event)
      self.event.audit_quiet = False
      # written again (expired since the last commit): printed with the final counts
      self.event.meta = {**self.counts, **self.settings}


def recorded_size(data, key: str):
  """A size the server recorded in a run's data (`storage`: what it stored, `storage_left`: what deleting it left), else None"""
  value = data.get(key) if isinstance(data, dict) else None
  return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


@contextmanager
def finishing(events: list):
  """
  Around a job's deletions: finishes the GarbageEvents of `events`, also when it stops or fails in the middle. What it
  deleted until then is recorded, and its error stays the one people see.
  """
  def finish():
    for event in events:
      event.finish()
    db_session.commit()
  try:
    yield
  except BaseException:
    try:
      db_session.rollback()  # after an error of the database, nothing else works
      finish()
    except Exception:
      db_session.rollback()
      logger.exception("Could not record in the audit log what a job deleted before it failed")
    raise
  finish()


class Limits(NamedTuple):
  """What a cleanup deletes in a project: the commits without new runs since these dates (None: whatever their age, nothing)"""
  results: Optional[datetime.datetime]
  artifacts: Optional[datetime.datetime]
  # for people: "1month", "forever"
  results_after: str
  artifacts_after: str

  @classmethod
  def of(cls, keeps, now, before=None, can_delete_artifacts=False):
    """`before`, `can_delete_artifacts`: what the job overrides, but never what admins override for the project"""
    results, artifacts = keeps.results, keeps.artifacts
    imposed = keeps.override or {}
    if before:
      results = retention.clean_duration(before, 'older_than')
      if imposed.get('results'):
        results = retention.longest(results, keeps.results)
      # those the project deletes with its results. If it keeps them longer, they keep their own duration
      if not imposed.get('artifacts') and artifacts != retention.FOREVER and retention.shortest(artifacts, keeps.results) == artifacts:
        artifacts = results
    if can_delete_artifacts and not imposed.get('artifacts'):
      artifacts = retention.shortest(artifacts, results)
    def since(value):
      age = retention.delta(value)
      return None if age is None else now - age
    return cls(since(results), since(artifacts), results, artifacts)


def old_commits(project_id, protection, limits, can_delete_outputs=True, can_delete_reference_branch=False):
  """
  The commits with something to delete: a query of (commit, are its results old, are its artifacts), None if there's
  nothing to delete. Milestones saved in the web app protect batches: the caller keeps them.
  """
  # Whether the commit's artifacts were deleted says nothing about its runs, and the reverse:
  # the runs and the artifacts are on different storages, deleted by different jobs.
  live_runs = (db_session.query(Output.id)
               .join(Batch, Output.batch_id == Batch.id)
               .filter(Batch.ci_commit_id == CiCommit.id, Output.deleted.isnot(True))  # index ix_outputs_live_batch_id
               .exists())
  from .jobs.artifacts import artifacts_left as artifacts_left_sql
  # commits without outputs are judged by their date
  date = func.coalesce(CiCommit.latest_output_datetime, CiCommit.authored_datetime)
  old_results = date < limits.results if can_delete_outputs and limits.results else false()
  old_artifacts = date < limits.artifacts if limits.artifacts else false()
  if not (can_delete_outputs and limits.results) and not limits.artifacts:
    return None
  # Commits with nothing left: no batches (the hard_delete job removes the batches it emptied, people delete
  # theirs) and no artifacts. The lists show them while they're recent (api.py commit_is_listed): deleted here.
  # Those whose artifacts are still there are kept: the artifacts would be lost to the delete_artifacts job.
  nothing_left = and_(~CiCommit.batches.any(), ~artifacts_left_sql())
  commits = (
      db_session.query(CiCommit, old_results.label('old_results'), old_artifacts.label('old_artifacts'))
      .filter(CiCommit.project_id == project_id)
      .filter(or_(and_(old_results, or_(live_runs, nothing_left)), and_(old_artifacts, artifacts_left_sql())))
      .order_by(CiCommit.authored_datetime.desc())
  )
  if protection.commits:
      commits = commits.filter(CiCommit.hexsha.notin_(sorted(protection.commits)))
  if not can_delete_reference_branch:
      commits = commits.filter(protection.outside_protected_branches())
  return commits


def preview(project_id, keeps, now) -> dict:
  """
  What the next cleanup would delete in a project with this retention, without reading its files: the artifacts' sizes
  aren't known. Raises when the project's milestones can't be read (jobs/common.py Protection).
  """
  from .jobs.common import Protection
  limits = Limits.of(keeps, now)
  result = {"commits": 0, "runs": 0, "bytes": 0, "runs_unmeasured": 0, "artifacts": 0, "milestone_batches_kept": 0, "newest": None}
  if limits.results is None and limits.artifacts is None:
    return result
  protection = Protection(db_session.get_one(Project, project_id))
  commits = old_commits(project_id, protection, limits, can_delete_reference_branch=keeps.reference_branch)
  found = commits.order_by(None).with_entities(
    CiCommit.id, CiCommit.hexsha, func.coalesce(CiCommit.latest_output_datetime, CiCommit.authored_datetime),
    *[column['expr'].label(f"old_{i}") for i, column in enumerate(commits.column_descriptions[1:])],
    artifacts_left_expression().label('artifacts')).all()
  kept = {commit_id: protection.milestone_batches.of_commit(project_id, hexsha) for commit_id, hexsha, *_ in found}
  result["milestone_batches_kept"] = sum(len(labels) for labels in kept.values())
  recorded = cast(Output.data, JSONB)['storage']
  size = case((func.jsonb_typeof(recorded) == 'number', cast(recorded.astext, Numeric)))
  ids = [commit_id for commit_id, *_ in found]
  old = {commit_id for commit_id, _, _, old_results, *_ in found if old_results}
  touched, busy = set(), set()
  for start in range(0, len(ids), 1000):
    rows = (db_session.query(Batch.ci_commit_id, Batch.label, Output.is_pending, func.count(Output.id), func.count(size), func.sum(size))
            .join(Batch, Output.batch_id == Batch.id)
            .filter(Batch.ci_commit_id.in_(ids[start:start + 1000]), Output.deleted.isnot(True))
            .group_by(Batch.ci_commit_id, Batch.label, Output.is_pending))
    for commit_id, label, pending, runs, measured, bytes_ in rows:
      if pending:
        busy.add(commit_id)
      elif commit_id in old and label not in kept[commit_id]:
        touched.add(commit_id)
        result["runs"] += runs
        result["runs_unmeasured"] += runs - measured
        result["bytes"] += int(bytes_ or 0)
  for commit_id, _, _, _, old_artifacts, has_artifacts in found:
    if old_artifacts and has_artifacts and not kept[commit_id] and commit_id not in busy:
      result["artifacts"] += 1
      touched.add(commit_id)
  result["commits"] = len(touched)
  newest = max((date for commit_id, _, date, *_ in found if commit_id in touched), default=None)
  result["newest"] = f"{newest.isoformat()}Z" if newest else None
  return result


def artifacts_left_expression():
  from .jobs.artifacts import artifacts_left as artifacts_left_sql
  return artifacts_left_sql()


def _collect_project_garbage(project, report, now, before, default_after, can_delete_reference_branch,
                             can_delete_outputs, can_delete_artifacts, dryrun, verbose) -> bool:
  """Cleans a project. Returns False if the job was asked to stop."""
  from .jobs.common import Protection
  try:
    # its milestones: the batches saved in the web app, and what qaboard.yaml protects (git is needed only for project.milestones)
    protection = Protection(project)
  except Exception as e:
    report.error('git', f'{project.id} was skipped: {e}', project_id=project.id)
    report.add(projects_skipped=1)
    return True

  try:
    if not dryrun:
      retention.adopt(db_session, project.id)
    keeps = retention.of_project(db_session, project.id, default=default_after)
    if keeps.error:
      raise retention.RetentionError(keeps.error)
    limits = Limits.of(keeps, now, before=before, can_delete_artifacts=can_delete_artifacts)
  except retention.RetentionError as e:
    # never the default instead: it could delete what the project asked to keep
    report.error('config', f"{project.id} was skipped: {e}", project_id=project.id)
    report.add(projects_skipped=1)
    db_session.rollback()
    return True
  # each project has its own settings: don't reuse the previous project's
  project_can_delete_reference_branch = can_delete_reference_branch or keeps.reference_branch
  report.log(f"keeping results for {limits.results_after}, artifacts for {limits.artifacts_after}", level='debug')

  protected_commits = sorted(protection.commits)
  milestone_batches = protection.milestone_batches
  report.log(f"keeping {len(protected_commits)} commits protected in qaboard.yaml, and {len(milestone_batches)} milestone batches", level='debug')
  garbage_event = GarbageEvent(project.id, {
    # the retention applied, and where it comes from
    "older_than": limits.results_after,
    "older_than_source": "override" if keeps.override and (not before or limits.results_after != retention.clean_duration(before, 'older_than')) else "job" if before else "default" if keeps.default_results else "project",
    "threshold": limits.results.isoformat() + 'Z' if limits.results else None,
    "artifacts_older_than": limits.artifacts_after,
    "delete_outputs": bool(can_delete_outputs),
    "delete_artifacts": limits.artifacts is not None,
    "can_delete_reference_branch": bool(project_can_delete_reference_branch),
    "dry_run": False,
    **({"job_id": report.job_id} if getattr(report, 'job_id', None) else {}),
  })

  commits = old_commits(project.id, protection, limits, can_delete_outputs, project_can_delete_reference_branch)
  if commits is None:
    return True  # nothing to do

  for commit, old_results, old_artifacts in commits.all():
      if report.should_stop():
        if dryrun:
          db_session.rollback()
        return False
      report.log(f"@{commit.project_id}  {commit.branch}  {commit.hexsha} {commit.authored_datetime}", level='debug' if not verbose else 'info')
      outputs = (db_session.query(Output).join(Batch).filter(Batch.ci_commit_id == commit.id))
      # We keep the batches that are milestones, and what they need to be redone or compared: the artifacts
      kept_batches = milestone_batches.of_commit(project.id, commit.hexsha)
      if kept_batches:
          report.log(f"  keeping the milestone batches: {', '.join(sorted(kept_batches))}", level='warning')
          outputs = outputs.filter(Batch.label.notin_(kept_batches))

      nb_outputs = 0
      nb_outputs_deleted = 0
      deleted_runs = []
      nb_bytes_deleted = 0
      nb_pending = 0
      if can_delete_outputs and old_results:
          runs = outputs.all()
          also = [o.id for o in runs if not o.is_pending]
          for o in runs:
              nb_outputs += 1
              if o.deleted:
                  continue
              # still running, e.g. a long training on an old commit: its files are being written
              if o.is_pending:
                  nb_pending += 1
                  report.log(f"  keeping {o}: it's still pending", level='debug' if not verbose else 'info')
                  continue
              if verbose:
                  report.log(f"  {o}")
              size = recorded_size(o.data, 'storage')
              try:
                  o.delete(dryrun=dryrun, also=also)
                  nb_outputs_deleted += 1
                  deleted_runs.append(o.id)
                  # what it stored, as recorded when it ended, less what soft deletes keep (manifests...)
                  if size is None:
                      report.add(outputs_unmeasured=1)
                  else:
                      bytes_freed = max(0, size - (0 if dryrun else recorded_size(o.data, 'storage_left') or 0))
                      nb_bytes_deleted += bytes_freed
                      report.add(bytes_deleted=bytes_freed)
              except SharedFolderError as e:
                  # its files are other runs' too, e.g. a milestone's
                  report.log(f"  keeping {o}: {e}", level='warning')
                  report.add(folders_kept=1)
              except Exception as e:
                  report.exception(e, path=getattr(o, 'output_dir_override', None), project_id=project.id, batch_id=o.batch_id, output_id=o.id)
                  if not dryrun:
                      try:
                          o.update_manifest()
                      except:
                          pass
      report.add(outputs=nb_outputs_deleted)

      deleted_artifacts = not artifacts_left(commit)
      summary: dict = {"nb_deleted": 0, "errors": []}
      # pending runs may use the commit's build: its artifacts go with them, next time
      nb_pending = nb_pending or (0 if old_results and can_delete_outputs else outputs.filter(condition(Output.is_pending)).count())
      if old_artifacts and not kept_batches and not nb_pending and artifacts_left(commit):
          report.log("  Deleting artifacts", level='debug')
          # Files that the other subprojects still use are kept
          try:
              summary = commit.delete(keep=keeps.keep_artifacts, dryrun=dryrun, session=db_session, by="garbage collection",
                                      deleted_runs=deleted_runs)
          except Exception as e:
              # e.g. an unreadable folder: don't stop the cleanup of the other commits
              summary = {"nb_deleted": 0, "errors": [f"could not delete the artifacts of {commit.hexsha[:8]}: {e}"]}
          for error in summary["errors"]:
              kind = 'permission' if 'Permission denied' in error or 'Errno 13' in error else 'other'
              report.error(kind, error, project_id=project.id)
          # we keep the commit if something went wrong, so that we try again next time
          deleted_artifacts = not summary["errors"] and not summary.get("kept_for_runs")
          if summary.get("kept_for_runs"):
              report.log(f"  {summary['kept_for_runs']}", level='warning')
          report.add(artifacts=0 if summary.get("kept_for_runs") else 1, artifacts_files=summary["nb_deleted"], bytes_deleted=summary.get("bytes", 0))
          nb_bytes_deleted += summary.get("bytes", 0)
      if nb_outputs_deleted or summary["nb_deleted"]:
          report.add(commits=1)
      if not dryrun:
          db_session.add(commit)
          commit_deleted = old_results and not nb_outputs and deleted_artifacts and can_delete_outputs and not kept_batches
          if commit_deleted:
              report.log(f"DELETE {commit}", level='debug')
              report.add(commits_deleted=1)
              db_session.delete(commit)
          garbage_event.add(
            runs=nb_outputs_deleted, commits=1 if nb_outputs_deleted or summary["nb_deleted"] else 0, commits_deleted=1 if commit_deleted else 0,
            artifacts=1 if deleted_artifacts and summary["nb_deleted"] else 0, artifacts_files=summary["nb_deleted"],
            bytes=nb_bytes_deleted,
          )
          # the artifacts' state must be saved as soon as possible: if we crash later, we must not lose that they were deleted
          commit_id = commit.id
          db_session.commit()
          if nb_outputs_deleted:
              from .storage_usage import refresh_soon
              refresh_soon(commit_ids=[commit_id])

  if dryrun:
      db_session.rollback()
  else:
      garbage_event.finish()
      db_session.commit()
  return True


def artifacts_left(commit) -> bool:
  """Whether a commit's artifacts are there, or their deletion had errors (like jobs/artifacts.py artifacts_to_delete)"""
  if not commit.artifacts_deleted:
    return True
  errors = ((commit.data or {}).get('artifacts_deleted') or {}).get('errors')
  return isinstance(errors, list) and len(errors) > 0


def collect_garbage(select_project, report, before=None, default_after=None, can_delete_reference_branch=False,
                    can_delete_outputs=True, can_delete_artifacts=False, dryrun=False, verbose=False):
  """
  Deletes the old outputs and artifacts of the projects for which `select_project(project_id)` is true.
  Each project's settings say how long to keep them (backend/retention.py): `before` overrides them, `default_after` is for
  projects that don't choose, if it's longer than the server's `retention.default`.
  What happens, and the errors, go to `report` (backend/jobs/report.py): the console, or a job in the database.
  An error in a project is reported, and the job goes on with the next projects.
  """
  now = clock.utcnow()  # not the module's: workers run for days
  if dryrun:
    report.log('DRYRUN: nothing will be deleted', level='warning')

  # the job may resume after an interruption
  finished = set(report.progress.get('projects_finished') or [])
  projects = [p for p in db_session.query(Project).order_by(Project.id).all() if select_project(p.id) and not (p.data or {}).get("legacy")]
  report.set(projects_total=len(projects))
  for project in projects:
    if project.id in finished:
      continue
    if report.should_stop():
      return
    report.set(current_project=project.id)
    report.log(project.id, level='title')
    project_id = project.id
    try:
      done = _collect_project_garbage(project, report, now, before, default_after, can_delete_reference_branch,
                                      can_delete_outputs, can_delete_artifacts, dryrun, verbose)
    except Exception as e:
      # e.g. the database refused a query: the other projects are still cleaned
      db_session.rollback()
      report.exception(e, project_id=project_id)
      report.add(projects_failed=1)
      done = True
    if not done:
      return  # asked to stop
    finished.add(project_id)
    report.set(projects_finished=sorted(finished), projects_done=len(finished))
  report.set(current_project=None)

  totals = report.progress
  report.log(
    f"{'[DRYRUN] would have deleted' if dryrun else 'Deleted'}: {totals.get('outputs', 0)} outputs and the artifacts of {totals.get('artifacts', 0)} commits ({totals.get('artifacts_files', 0)} files), in {totals.get('commits', 0)} commits; {totals.get('commits_deleted', 0)} commits with nothing left deleted. {report.nb_errors} errors.",
    level='success' if not report.nb_errors else 'warning',
  )


@click.command()
@click.option('--project', 'project_ids', help="Regular expressions to match projects", multiple=True)
@click.option('--before', help="Overrides how long the projects ask to keep their results. 1month, 3days..")
@click.option('--can-delete-reference-branch', is_flag=True, help="Allows deleting results on the reference branch (e.g. master/develop). The latest commit will be kept.")
@click.option('--can-delete-outputs/--cannot-delete-outputs', is_flag=True, default=True, help="Allows deleting outputs.")
@click.option('--can-delete-artifacts', is_flag=True, help="Allows deleting artifacts, even if the project keeps them longer than its results.")
@click.option('--dryrun', is_flag=True, help="Only print what would be deleted: nothing is deleted or changed in the database.")
@click.option('--verbose', is_flag=True)
def clean(project_ids, before, can_delete_reference_branch, can_delete_outputs, can_delete_artifacts, dryrun, verbose):
    """
    Deletes old outputs and artifacts. Admins can also schedule it from the web app (Admin > Storage),
    with logs and errors there.
    """
    if before and not project_ids:
        secho('[ERROR] when using --before you need to use --project', fg='red')
        exit(1)
    from .jobs.report import ConsoleReporter
    collect_garbage(
        lambda project_id: not project_ids or any(re.match(p, project_id) for p in project_ids),
        ConsoleReporter(),
        before=before,
        can_delete_reference_branch=can_delete_reference_branch,
        can_delete_outputs=can_delete_outputs,
        can_delete_artifacts=can_delete_artifacts,
        dryrun=dryrun,
        verbose=verbose,
    )



if __name__ == '__main__':
    clean()
