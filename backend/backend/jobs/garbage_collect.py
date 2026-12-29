"""
Deletes old results, following each project's retention (its Admin pages, backend/retention.py), like `qaboard_clean`.
Runs are soft-deleted (their files, not their metadata): a hard delete job removes them later.
See website/docs/storage/deleting-old-data.mdx
"""
from . import params as p
from .report import Reporter


PARAMS = ('projects', 'exclude_projects', 'older_than', 'default_older_than', 'can_delete_reference_branch',
          'delete_outputs', 'delete_artifacts', 'dry_run')


def validate(params: dict) -> dict:
  p.known_keys(params, PARAMS)
  valid = {
    "projects": p.globs(params.get('projects'), 'projects', default=['*']),
    "exclude_projects": p.globs(params.get('exclude_projects'), 'exclude_projects'),
    # overrides what the projects choose, for a one-off cleanup
    "older_than": p.duration(params.get('older_than'), 'older_than'),
    # in the schedules saved before the setting retention.default: used when it's longer
    "default_older_than": p.duration(params.get('default_older_than'), 'default_older_than'),
    "can_delete_reference_branch": p.boolean(params.get('can_delete_reference_branch'), 'can_delete_reference_branch'),
    "delete_outputs": p.boolean(params.get('delete_outputs'), 'delete_outputs', default=True),
    "delete_artifacts": p.boolean(params.get('delete_artifacts'), 'delete_artifacts'),
    "dry_run": p.boolean(params.get('dry_run'), 'dry_run'),
  }
  if valid['older_than'] and valid['projects'] == ['*']:
    # like `qaboard_clean --before`: overriding what every project asks for is rarely what you want
    raise p.ParamsError("`older_than` overrides what projects choose: say which projects. For those that don't choose, change the setting `retention.default`.")
  return valid


def describe(params: dict) -> str:
  what = f"Delete the old results of {p.in_words(params['projects'])}"
  if params.get('exclude_projects'):
    what += f" except {p.in_words(params['exclude_projects'])}"
  if params.get('older_than'):
    what += f", older than {params['older_than']}"
  else:
    what += ", as each project's retention says"
    if params.get('default_older_than'):
      what += f" (at least {params['default_older_than']} for those that don't choose)"
  return what


def run(params: dict, report: Reporter):
  from ..clean import collect_garbage
  collect_garbage(
    lambda project_id: p.matches(project_id, params['projects'], params['exclude_projects']),
    report,
    before=params['older_than'],
    default_after=params['default_older_than'],
    can_delete_reference_branch=params['can_delete_reference_branch'],
    can_delete_outputs=params['delete_outputs'],
    can_delete_artifacts=params['delete_artifacts'],
    dryrun=params['dry_run'],
  )
