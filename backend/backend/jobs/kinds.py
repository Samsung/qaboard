"""
What jobs can do. Each kind validates its parameters, describes them, and runs, reporting to a Reporter.
To add a kind: a module with validate(params) -> params, describe(params) -> str, run(params, report), listed here.
"""
from . import hard_delete, garbage_collect, artifacts, usage, delete_runs, groups, measure_deleted, scan, storage_actions, fail_stuck_runs, public_ids, export, index_inputs, input_dates, clean_history


KINDS = {
  'hard_delete': hard_delete,
  'garbage_collect': garbage_collect,
  'delete_artifacts': artifacts,
  'storage_usage': usage,
  'delete_runs': delete_runs,
  'sync_groups': groups,
  'measure_deleted': measure_deleted,
  'scan_storage': scan,
  'delete_paths': storage_actions.DeletePaths,
  'delete_exports': storage_actions.DeleteExports,
  'import_runs': storage_actions.ImportRuns,
  'fail_stuck_runs': fail_stuck_runs,
  'public_ids': public_ids,
  'export': export,
  'index_inputs': index_inputs,
  'input_dates': input_dates,
  'clean_history': clean_history,
}

LABELS = {
  'hard_delete': 'Hard-delete runs',
  'garbage_collect': 'Delete old results',
  'delete_artifacts': 'Delete artifacts',
  'storage_usage': 'Compute storage usage',
  'delete_runs': "Delete users' runs",
  'sync_groups': "Update users' groups",
  'measure_deleted': "Measure what deleted runs left",
  'scan_storage': 'Scan the storage',
  'delete_paths': 'Delete untracked files',
  'delete_exports': 'Delete exports',
  'import_runs': 'Add untracked runs',
  'fail_stuck_runs': 'Fail stuck runs',
  'public_ids': 'Give old runs, batches, users... public ids',
  'export': 'Export files',
  'index_inputs': 'Index inputs for smart search',
  'input_dates': 'Read the dates of inputs',
  'clean_history': 'Delete old scans and jobs',
}

# Kinds run in a lane of their own (jobs/worker.py LANES), not the maintenance lane: `LANE` in their module.
# "interactive" (INTERACTIVE = True): people wait for them, e.g. deleting their runs from "Storage usage". "exports":
# exports made later, which can take hours: several run at once, without holding back the interactive lane
EXPORTS = [kind for kind, module in KINDS.items() if getattr(module, 'LANE', None) == 'exports']
INTERACTIVE = [kind for kind, module in KINDS.items() if getattr(module, 'INTERACTIVE', False) and kind not in EXPORTS]


def lane_kinds(lane: str):
  """(kinds of the lane, or kinds NOT of the lane for "maintenance": every kind the others don't run)"""
  if lane == 'interactive':
    return INTERACTIVE, True
  if lane == 'exports':
    return EXPORTS, True
  return INTERACTIVE + EXPORTS, False


def get(kind: str):
  from .params import ParamsError
  if kind not in KINDS:
    raise ParamsError(f"Unknown job kind: {kind!r}. Use one of: {', '.join(KINDS)}")
  return KINDS[kind]


def validate(kind: str, params) -> dict:
  return get(kind).validate(params if params is not None else {})
