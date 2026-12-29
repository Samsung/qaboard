"""
Deletes the artifacts of old commits (what `qa save-artifacts` saved: builds, configurations...), keeping:
- the artifacts of milestones: the commits with batches saved as milestones (to redo or compare them), and the commits
  qaboard.yaml protects (the latest commit of `project.reference_branch`, and `project.milestones`),
- the other commits on the reference branch, unless `can_delete_reference_branch`,
- the commits with runs in progress,
- what `keep` lists (artifact groups, paths, globs), and what each project's retention settings always keep,
- the files that other subprojects of the same commit still use,
- the folders without manifests that have runs' files (a single `storage` for both).

Commits whose artifacts folder is already gone are only marked as such (fast). The runs and the commits stay: their
page says when and by whom the artifacts were deleted, and QA-Board can recreate them (recreate_artifacts).
Commits whose deletion had errors are tried again by the next job.
"""
import datetime

from sqlalchemy import func, or_, and_, text
from sqlalchemy.orm.attributes import flag_modified

from .. import retention
from ..database import condition, db_session, end_transaction
from ..models import Project, CiCommit, Batch, Output
from ..durations import parse_time
from . import params as p
from .common import matching_projects, quiet, Folders, Protection
from .report import Reporter, utcnow


PARAMS = ('projects', 'exclude_projects', 'older_than', 'keep', 'can_delete_reference_branch', 'dry_run')
COMMITS_PER_PAGE = 200


def validate(params: dict) -> dict:
  p.known_keys(params, PARAMS)
  older_than = p.duration(params.get('older_than'), 'older_than')
  if not older_than:
    raise p.ParamsError("`older_than` is required: how long since the commit's latest run, e.g. 1month")
  return {
    "projects": p.globs(params.get('projects'), 'projects', default=['*']),
    "exclude_projects": p.globs(params.get('exclude_projects'), 'exclude_projects'),
    "older_than": older_than,
    "keep": p.globs(params.get('keep'), 'keep'),
    "can_delete_reference_branch": p.boolean(params.get('can_delete_reference_branch'), 'can_delete_reference_branch'),
    "dry_run": p.boolean(params.get('dry_run'), 'dry_run'),
  }


def describe(params: dict) -> str:
  what = f"Delete the artifacts of {p.in_words(params['projects'])}"
  if params.get('exclude_projects'):
    what += f" except {p.in_words(params['exclude_projects'])}"
  what += f", for commits without runs for {params['older_than']}"
  if params.get('keep'):
    what += f", keeping {', '.join(params['keep'])}"
  return what


def artifacts_left():
  """A filter of CiCommit: the commits whose artifacts are there, or whose deletion had errors"""
  had_errors = and_(
    CiCommit.artifacts_deleted.is_(True),
    # ::jsonb: data is jsonb since the "moving to jsonb" migration (a no-op cast there), but older databases still have json
    text("coalesce(jsonb_array_length(CASE WHEN jsonb_typeof(ci_commits.data::jsonb->'artifacts_deleted'->'errors') = 'array' THEN ci_commits.data::jsonb->'artifacts_deleted'->'errors' END), 0) > 0"),
  )
  return or_(CiCommit.artifacts_deleted.isnot(True), had_errors)


def artifacts_to_delete(query):
  """Commits whose artifacts are there, or whose deletion had errors"""
  return query.filter(artifacts_left())


def project_keep(project_id: str) -> tuple:
  """The artifacts the project's retention settings always keep, and for how long admins ask to keep the others (None: they don't)"""
  keeps = retention.of_project(db_session, project_id)
  if keeps.error:
    raise retention.RetentionError(keeps.error)
  return keeps.keep_artifacts, keeps.artifacts if (keeps.override or {}).get('artifacts') else None


def job_ref(job_id):
  """How messages name the job: its public id (backend/public_ids.py)"""
  from ..models import Job
  from ..public_ids import ref_of
  job = db_session.get(Job, job_id)
  return ref_of(job) if job is not None else job_id


class DeleteArtifacts:
  def __init__(self, params: dict, report: Reporter):
    self.params = params
    self.report = report
    self.dry_run = params['dry_run']
    self.threshold = utcnow() - parse_time(params['older_than'])
    job_id = getattr(report, 'job_id', None)
    self.by = f"admin job #{job_ref(job_id)}" if job_id else "qaboard-admin"

  def run(self):
    report = self.report
    if self.dry_run:
      report.log("Dry run: nothing will be deleted", level='warning')
    report.log(f"Commits without runs since {self.threshold:%Y-%m-%d %H:%M} UTC")
    project_ids = matching_projects(self.params)
    report.set(projects_total=len(project_ids))
    report.log(f"{len(project_ids)} projects match")
    done = set(report.progress.get('projects_finished') or [])
    for project_id in project_ids:
      if project_id in done:
        continue
      if report.should_stop():
        return
      report.set(current_project=project_id)
      if not self.project(project_id):
        return
      done.add(project_id)
      report.set(projects_finished=sorted(done), projects_done=len(done))
    report.set(current_project=None)
    report.flush(force=True)

  def project(self, project_id: str) -> bool:
    report = self.report
    project = db_session.query(Project).filter(Project.id == project_id).one_or_none()
    if project is None:
      return True
    try:
      protection = Protection(project)
    except Exception as e:
      report.error('git', f"{project_id} was skipped: {e}", project_id=project_id)
      report.add(projects_skipped=1)
      return True
    try:
      project_keeps, imposed = project_keep(project_id)
    except retention.RetentionError as e:
      report.error('config', f"{project_id} was skipped: {e}", project_id=project_id)
      report.add(projects_skipped=1)
      return True
    keep = [*self.params['keep'], *project_keeps]
    older_than, threshold = self.params['older_than'], self.threshold
    if imposed and retention.longest(imposed, older_than) == imposed:
      older_than, age = imposed, retention.delta(imposed)
      if age is None:
        report.log(f"{project_id}: an administrator keeps its artifacts forever")
        return True
      threshold = utcnow() - age
    folders = Folders()
    from ..clean import GarbageEvent
    self.event = GarbageEvent(project_id, {
      "older_than": older_than, "threshold": threshold.isoformat() + 'Z',
      "can_delete_reference_branch": self.params['can_delete_reference_branch'], "keep": keep, "dry_run": False,
      **({"job_id": job_id} if (job_id := getattr(self.report, 'job_id', None)) else {}),
    }, action='storage.delete_artifacts', label='artifacts cleanup')
    try:
      return self._project(project_id, protection, keep, folders, threshold)
    finally:
      # also when asked to stop
      if self.event.event is not None:
        self.event.finish()
        db_session.commit()

  def _project(self, project_id: str, protection: Protection, keep: list, folders: Folders, threshold) -> bool:
    report = self.report
    nb_before = report.progress.get('commits_deleted', 0)
    resume = report.progress.get('resume') or {}
    last_id = resume.get('commit_id', 0) if resume.get('project') == project_id else 0
    while True:
      if report.should_stop():
        return False
      query = (db_session.query(CiCommit)
               .filter(CiCommit.project_id == project_id, CiCommit.id > last_id)
               # commits without runs are judged by their date
               .filter(func.coalesce(CiCommit.latest_output_datetime, CiCommit.authored_datetime) < threshold))
      if not self.params['can_delete_reference_branch']:
        query = query.filter(protection.outside_protected_branches())
      commits = artifacts_to_delete(query).order_by(CiCommit.id).limit(COMMITS_PER_PAGE).all()
      if not commits:
        break
      last_id = commits[-1].id
      busy = {commit_id for (commit_id,) in db_session.query(Batch.ci_commit_id).join(Output, Output.batch_id == Batch.id)
              .filter(Batch.ci_commit_id.in_([c.id for c in commits]), condition(Output.is_pending)).distinct()}
      for commit in commits:
        end_transaction(db_session)  # deleting the files of each can take minutes
        if report.should_stop():
          return False
        if protection.protects_commit(commit.hexsha):
          report.add(commits_protected=1)
        elif commit.id in busy:
          report.add(commits_busy=1)
        else:
          self.commit(commit, keep, folders, project_id)
      report.add(commits_checked=len(commits))
      report.set(resume={"project": project_id, "commit_id": last_id})
      db_session.expunge_all()
    nb = report.progress.get('commits_deleted', 0) - nb_before
    if nb:
      report.log(f"{project_id}: the artifacts of {nb} commits {'would be ' if self.dry_run else ''}deleted")
    report.add(folder_checks=folders.checks)
    return True

  def commit(self, commit: CiCommit, keep: list, folders: Folders, project_id: str):
    report = self.report
    context = {"project_id": project_id}
    try:
      artifacts_dir = commit.artifacts_dir
      # outside the storage, QA-Board can't delete anyway: it reports it
      missing = not folders.exists(artifacts_dir, outside_storage=True)
    except Exception as e:
      report.error('storage', f"{commit.hexsha[:8]}: {e}", path=getattr(e, 'path', None), **context)
      report.add(commits_failed=1)
      return
    if missing:
      report.add(commits_deleted=1, commits_without_files=1)
      if not self.dry_run:
        commit.artifacts_deleted = True
        commit.data = {**(commit.data or {}), 'artifacts_deleted': {
          "at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "by": self.by, "nb_deleted": 0, "errors": [], "already_gone": True,
        }}
        flag_modified(commit, "data")
        db_session.commit()
      return
    try:
      with quiet():
        summary = commit.delete(keep=keep, dryrun=self.dry_run, session=db_session, by=self.by)
    except Exception as e:
      db_session.rollback()
      report.exception(e, path=artifacts_dir, **context)
      report.add(commits_failed=1)
      return
    if summary.get("kept_for_runs"):
      db_session.rollback()
      report.log(f"{commit.hexsha[:8]}: {summary['kept_for_runs']}", level='debug')
      report.add(commits_with_runs=1)
      return
    for error in summary["errors"]:
      report.error_message(error, **context)
    report.add(
      commits_deleted=0 if summary["errors"] else 1,
      commits_failed=1 if summary["errors"] else 0,
      artifacts_files=summary["nb_deleted"],
      bytes_deleted=summary.get("bytes", 0),
      artifacts_files_kept=summary.get("kept", 0),
    )
    if self.dry_run:
      db_session.rollback()
    else:
      self.event.add(commits=1, artifacts=0 if summary["errors"] else 1, artifacts_files=summary["nb_deleted"], bytes=summary.get("bytes", 0))
      # even with errors: the next job tries again (artifacts_to_delete)
      db_session.commit()


def run(params: dict, report: Reporter):
  DeleteArtifacts(params, report).run()
