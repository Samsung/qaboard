"""
The deletion rules that apply to a project, in words users understand: what the schedules admins set up
(Admin > Storage) delete, when, and what they keep, with the project's retention (backend/retention.py).
"""
import functools
from typing import Optional, List

from . import retention
from .clean import Limits
from .clock import utcnow
from .database import db_session
from .models import JobSchedule, Project
from .jobs.cron import describe as describe_cron
from .jobs.params import in_words, matches


from backend.clock import iso


def applies(schedule: JobSchedule, project_id: Optional[str]) -> bool:
  params = schedule.params or {}
  include = params.get('projects') or ['*']
  if project_id is None:
    return True
  return matches(project_id, include, params.get('exclude_projects') or [])


class Settings:
  """What the rules say follows the server's settings and the project's: read once, not for each schedule"""
  def __init__(self, project: Optional[Project]):
    self.project = project
    self.of_server = functools.cache(lambda: retention.of_server(db_session))
    # `default`: the schedule's, see retention.of_project
    self.of_project = functools.cache(lambda default: retention.of_project(db_session, project.id, default=default) if project else None)


def garbage_rule(params: dict, settings: Settings) -> dict:
  title = "Old results are deleted"
  keeps = settings.of_project(params.get('default_older_than'))
  if keeps is None:
    default = retention.longest(*(v for v in (settings.of_server().default, params.get('default_older_than')) if v))
    after = params.get('older_than')
    detail = (f"The files of runs on commits without new runs for {after} are deleted (set by the admins for these projects)." if after
              else f"The files of old runs are deleted, as each project's retention says: by default, on commits without new runs for {default}.")
    return {"title": title, "detail": detail + " The runs stay listed, as deleted.", "keeps": "Milestones are kept.", "after": after or default}
  if keeps.error:
    return {"title": title, "detail": f"Nothing is deleted in this project: {keeps.error}.", "keeps": "", "after": None}
  limits = Limits.of(keeps, utcnow(), before=params.get('older_than'), can_delete_artifacts=bool(params.get('delete_artifacts')))
  results, artifacts = limits.results_after, limits.artifacts_after
  if params.get('delete_outputs') is False:
    results = retention.FOREVER
  if params.get('older_than') or (keeps.override or {}).get('results'):
    source = 'set by the admins for this project'
  elif keeps.default_results:
    source = "the server's default"
  elif keeps.source == 'parent':
    source = f"set for {keeps.source_project}"
  else:
    source = "the project's retention"
  if results == retention.FOREVER:
    detail = "The files of runs are kept, whatever their age."
  else:
    detail = f"The files of runs on commits without new runs for {results} are deleted ({source}). The runs stay listed, as deleted."
  if artifacts != retention.FOREVER:
    detail += " The commits' artifacts are deleted too." if artifacts == results else f" The commits' artifacts are deleted after {artifacts}."
  reference = params.get('can_delete_reference_branch') or keeps.reference_branch
  return {
    "title": title, "detail": detail, "after": None if results == retention.FOREVER else results,
    "keeps": "Milestones are kept" + (", and the reference branch's latest commit." if reference else ", and the commits of the reference branch."),
  }


def rule(schedule: JobSchedule, settings: Settings) -> Optional[dict]:
  params = schedule.params or {}
  when = describe_cron(schedule.cron, schedule.timezone)
  scope = in_words(params.get('projects') or ['*'])
  base = {
    "kind": schedule.kind,
    "schedule": schedule.name,
    "when": when,
    "next_run_at": iso(schedule.next_run_at),
    "last_run_at": iso(schedule.last_run_at),
    "projects": scope,
    "dry_run": bool(params.get('dry_run')),
  }
  if schedule.kind == 'hard_delete':
    runs = params.get('runs') or 'deleted'
    age = f" created before {params['created_before']}" if params.get('created_before') else ''
    what = {
      'deleted': f"Runs that were deleted{age} are removed for good, with what's left of their files.",
      'missing_files': f"Runs{age} whose folder was deleted are removed from QA-Board.",
      'both': f"Runs that were deleted{age} are removed for good, with what's left of their files, and so are runs whose folder was deleted.",
    }[runs]
    return {**base, "title": "Deleted runs are removed", "detail": what, "keeps": "Milestones are kept."}
  if schedule.kind == 'garbage_collect':
    return {**base, **garbage_rule(params, settings)}
  if schedule.kind == 'delete_artifacts':
    keep = params.get('keep') or []
    detail = f"The artifacts of commits without runs for {params.get('older_than')} are deleted."
    if keep:
      detail += f" Kept: {', '.join(keep)}."
    keeps = "Milestones' artifacts are kept" + (", and the reference branch's latest commit's." if params.get('can_delete_reference_branch') else ", and the reference branch's.")
    return {**base, "title": "Old artifacts are deleted", "detail": detail, "keeps": keeps}
  return None


def rules(project_id: Optional[str] = None) -> List[dict]:
  """The enabled schedules that delete something in the project (all of them without a project), the soonest first"""
  settings = Settings(db_session.get(Project, project_id) if project_id else None)
  answer = []
  schedules = JobSchedule.query.filter(JobSchedule.enabled.is_(True)).order_by(JobSchedule.next_run_at.asc().nullslast()).all()
  for schedule in schedules:
    if schedule.kind not in ('hard_delete', 'garbage_collect', 'delete_artifacts') or not applies(schedule, project_id):
      continue
    item = rule(schedule, settings)
    if item:
      answer.append(item)
  return answer


def project_settings(project_id: str) -> dict:
  """How long the project keeps its results: see backend/retention.py"""
  if db_session.get(Project, project_id) is None:
    return {}
  return {"retention": retention.describe(retention.of_project(db_session, project_id))}


def cleans_results(project_id: str) -> Optional[dict]:
  """The next schedule that deletes the project's old results: without one, nothing does, whatever its retention"""
  for item in rules(project_id):
    if item["kind"] == 'garbage_collect' and not item["dry_run"]:
      return {"when": item["when"], "next_run_at": item["next_run_at"], "schedule": item["schedule"]}
  return None
