"""
Makes an export people asked to get later, that the server writes (backend/export_jobs.py run): a zip it prepares, a
folder in the project's bucket. Each export is a job, queued when people ask (POST /api/v1/exports/<destination>),
in the worker's lane for exports (`LANE`, jobs/worker.py): several run at once, and none waits behind the other
lanes' jobs, nor holds back people's deletions. Interrupted (the worker stops), it starts again from the beginning.
"""
from . import params as p
from .report import Reporter


PARAMS = ('export_id', 'description')
LANE = 'exports'
CONCURRENT = True


def validate(params: dict) -> dict:
  p.known_keys(params, PARAMS)
  if not isinstance(params.get('export_id'), int):
    raise p.ParamsError("`export_id` is required")
  description = params.get('description')
  return {"export_id": params['export_id'], "description": str(description)[:300] if description else None}


def describe(params: dict) -> str:
  return params.get('description') or f"Export #{params['export_id']}"


def run(params: dict, report: Reporter):
  from .. import export_jobs
  state = export_jobs.run(params['export_id'], report)
  report.log(f"The export is {state}" if state else "The export doesn't exist anymore")
  if state == 'failed':
    from ..models import Export
    from ..database import db_session
    export = db_session.get(Export, params['export_id'])
    if export is not None and export.message:
      report.error('other', export.message, project_id=export.project_id)
