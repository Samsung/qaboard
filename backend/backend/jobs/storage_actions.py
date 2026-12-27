"""
What admins (and users, for what they own) do with what scans found, and with exports:
- delete_paths: deletes folders or files a scan found, that QA-Board doesn't use (untracked runs and exports, what
  deleted runs and artifacts left, other folders without tracked runs inside).
- delete_exports: deletes tracked exports, as their destination says (export_destinations): their folder or zip, or
  their folder in a bucket; exports on a team's machine are only forgotten. Those still being made stop.
- import_runs: adds to QA-Board the untracked runs a scan found in a batch's folder: from their run.json, manifest
  and metrics, like `qa` would have.
They run in the worker's interactive lane: people wait for them.
"""
import json
from backend import clock
from pathlib import Path

from sqlalchemy import text

from ..audit import capped
from ..database import db_session
from ..models import Export, Output, TestInput, StorageScanEntry, Batch
from ..storage import check_storage_path
from ..fs_utils import rmtree, rm_empty_parents
from qaboard.attempts import split as split_attempt, latest_attempt
from .. import input_scopes, locations, storage_usage, accounts
from ..input_catalog import record_run_in_savepoint
from ..missed import save_missed
from . import params as p
from .common import quiet
from .report import Reporter, utcnow
from .scan import DELETABLE, LEAVES, live_run_in


MAX_ITEMS = 10_000
# in an audit event
MAX_PATHS = 50


def ids_or_paths(params, key, kind):
  values = params.get(key)
  if not isinstance(values, list) or not values or not all(isinstance(v, kind) for v in values):
    raise p.ParamsError(f"`{key}` must be a non-empty list")
  if len(values) > MAX_ITEMS:
    raise p.ParamsError(f"At most {MAX_ITEMS} at once")
  return values


def deletable(entry: StorageScanEntry) -> bool:
  """Only what QA-Board doesn't use: never a folder with tracked runs, batches' files or artifacts inside"""
  if entry.kind not in DELETABLE:
    return False
  kinds = {k for k, size in (entry.kinds or {}).items() if size}
  return kinds <= DELETABLE | {'untracked_files', 'deleted_run', 'deleted_artifacts', 'untracked_run', 'untracked_export', 'export'}


def in_projects(entry: StorageScanEntry) -> dict:
  """What a scan's folder has of projects: {project: [(path, bytes)]}, the biggest first. Files outside of any aren't in it."""
  # (from folder to folder: their index is on the parent)
  found = db_session.execute(text("""
    WITH RECURSIVE inside AS (
      SELECT path, kind, bytes, ref FROM storage_scan_entries WHERE scan_id = :scan_id AND path = :path
      UNION ALL
      SELECT e.path, e.kind, e.bytes, e.ref FROM inside JOIN storage_scan_entries e ON e.scan_id = :scan_id AND e.parent = inside.path
      WHERE e.action IS NULL
    )
    SELECT inside.path, inside.bytes, COALESCE(inside.ref ->> 'project_id', exports.project_id, ci_commits.project_id) AS project_id
    FROM inside
    LEFT JOIN exports ON exports.id = CAST(inside.ref ->> 'export_id' AS integer)
    LEFT JOIN outputs ON outputs.id = CAST(inside.ref ->> 'output_id' AS integer)
    LEFT JOIN batches ON batches.id = COALESCE(outputs.batch_id, CAST(inside.ref ->> 'batch_id' AS integer))
    LEFT JOIN ci_commits ON ci_commits.id = batches.ci_commit_id
    WHERE inside.kind = ANY(:kinds)
    ORDER BY inside.bytes DESC, inside.path
  """), {"scan_id": entry.scan_id, "path": entry.path, "kinds": list(LEAVES)})
  projects: dict = {}
  for path, size, project_id in found:
    if project_id:
      projects.setdefault(project_id, []).append((path, size or 0))
  return projects


class DeletePaths:
  INTERACTIVE = True
  CONCURRENT = True
  PARAMS = ('scan_id', 'paths', 'requested_by', 'description')

  @staticmethod
  def validate(params):
    p.known_keys(params, DeletePaths.PARAMS)
    if not isinstance(params.get('scan_id'), int):
      raise p.ParamsError("`scan_id` is required")
    return {"scan_id": params['scan_id'], "paths": ids_or_paths(params, 'paths', str),
            "requested_by": params.get('requested_by'), "description": params.get('description')}

  @staticmethod
  def describe(params):
    return params.get('description') or f"Delete {len(params['paths'])} folders and files found by scan #{params['scan_id']}"

  @staticmethod
  def run(params, report: Reporter):
    events = {}
    try:
      DeletePaths.delete(params, report, events)
    finally:
      # also when asked to stop
      for event in events.values():
        event.finish()
      db_session.commit()

  @staticmethod
  def record(events: dict, projects: dict, params, report: Reporter):
    """In the audit log of each project it had files of, for people who look for them. An event per project and job."""
    from ..clean import GarbageEvent
    for project_id, paths in projects.items():
      if project_id not in events:
        events[project_id] = GarbageEvent(project_id, {
          "paths": [], "scan_id": params['scan_id'], "requested_by": params.get('requested_by'),
          **({"job_id": report.job_id} if getattr(report, 'job_id', None) else {}),
        }, action='storage.delete_paths', label='storage cleanup', counts=("deleted", "bytes"))
      event = events[project_id]
      event.settings = {**event.settings, "paths": [*event.settings["paths"], *(capped(path) for path, _ in paths)][:MAX_PATHS]}
      event.add(deleted=len(paths), bytes=sum(size for _, size in paths))

  @staticmethod
  def delete(params, report: Reporter, events: dict):
    done = set(report.progress.get('paths_finished') or [])
    report.set(paths_total=len(params['paths']))
    for path in params['paths']:
      if path in done:
        continue
      if report.should_stop():
        return
      entry = db_session.get(StorageScanEntry, (params['scan_id'], path))
      done.add(path)
      if entry is None or entry.action == 'deleted':
        continue
      if not deletable(entry):
        report.error('other', f"{path} has files QA-Board uses ({', '.join(sorted(entry.kinds or {}))}): it's not deleted", path=path)
        continue
      if run_folder := live_run_in(path):
        report.error('other', f"{path} has files of a run, in {run_folder}: it's not deleted. Scan the storage again.", path=path)
        report.add(paths_failed=1)
        continue
      projects = in_projects(entry)
      try:
        check_storage_path(path)
        with quiet():
          rmtree(Path(path))
          rm_empty_parents(Path(path))
      except Exception as e:
        report.exception(e, path=path)
        report.add(paths_failed=1)
        continue
      entry.action = 'deleted'
      DeletePaths.record(events, projects, params, report)
      report.add(paths_deleted=1, bytes_deleted=entry.bytes or 0)
      ref = entry.ref or {}
      if ref.get('export_id'):
        export = db_session.get(Export, ref['export_id'])
        if export:
          export.deleted_at, export.deleted_by = utcnow(), params.get('requested_by')
      if ref.get('output_id') and entry.kind == 'deleted_run':
        output = db_session.get(Output, ref['output_id'])
        if output:
          output.data = {**(output.data or {}), "storage_left": 0}
          db_session.commit()
          storage_usage.refresh_batches([output.batch_id])
      db_session.commit()
      report.set(paths_finished=sorted(done))


class DeleteExports:
  INTERACTIVE = True
  CONCURRENT = True
  # updated_at: {id: ISO date}, the latest export into each when asked. Someone may have exported into it since.
  PARAMS = ('export_ids', 'requested_by', 'description', 'updated_at')

  @staticmethod
  def validate(params):
    p.known_keys(params, DeleteExports.PARAMS)
    if not isinstance(params.get('updated_at') or {}, dict):
      raise p.ParamsError("`updated_at` must map exports' ids to dates")
    return {"export_ids": ids_or_paths(params, 'export_ids', int), "requested_by": params.get('requested_by'), "description": params.get('description'),
            "updated_at": params.get('updated_at') or {}}

  @staticmethod
  def describe(params):
    return params.get('description') or f"Delete {len(params['export_ids'])} exports"

  @staticmethod
  def run(params, report: Reporter):
    report.set(exports_total=len(params['export_ids']))
    for export_id in params['export_ids']:
      if report.should_stop():
        return
      export = db_session.get(Export, export_id)
      if export is None or export.deleted_at:
        continue
      path = export.path
      asked = params['updated_at'].get(str(export_id))
      if asked and export.updated_at.isoformat() != asked:
        report.error('other', f"Someone exported into {path} since you asked to delete it: it's kept. Delete it again if you still want to.", path=path)
        report.add(exports_failed=1)
        continue
      try:
        if left := delete_files(export):
          report.error('other', left, path=export.path, project_id=export.project_id)
      except Exception as e:
        report.exception(e, path=path)
        report.add(exports_failed=1)
        continue
      export.deleted_at, export.deleted_by = utcnow(), params.get('requested_by')
      db_session.commit()
      report.add(exports_deleted=1, bytes_deleted=export.bytes or 0, linked_bytes=export.linked_bytes or 0)


def delete_files(export: Export):
  """
  Deletes an export's files as its destination says (export_destinations: its folder, its zip, its folder in a
  bucket; nothing on a team's machine). Returns why files stay, if some do. An export still being made stops: its
  job or its agent notices it was deleted, and removes what it wrote since
  """
  from ..export_destinations import destination_class
  return destination_class(export.destination).delete(export)


def read_json(path: Path):
  try:
    with path.open() as f:
      return json.load(f)
  except Exception:
    return None


class ImportRuns:
  INTERACTIVE = True
  CONCURRENT = True
  PARAMS = ('scan_id', 'paths', 'requested_by')

  @staticmethod
  def validate(params):
    p.known_keys(params, ImportRuns.PARAMS)
    if not isinstance(params.get('scan_id'), int):
      raise p.ParamsError("`scan_id` is required")
    return {"scan_id": params['scan_id'], "paths": ids_or_paths(params, 'paths', str), "requested_by": params.get('requested_by')}

  @staticmethod
  def describe(params):
    return f"Add to QA-Board {len(params['paths'])} runs found by scan #{params['scan_id']}"

  @staticmethod
  def run(params, report: Reporter):
    batch_ids = set()
    for path in params['paths']:
      if report.should_stop():
        break
      entry = db_session.get(StorageScanEntry, (params['scan_id'], path))
      if entry is None or entry.kind != 'untracked_run' or entry.action:
        continue
      batch_id = (entry.ref or {}).get('batch_id')
      batch = db_session.get(Batch, batch_id) if batch_id else None
      if batch is None:
        report.error('other', f"{path} isn't in a batch's folder: QA-Board can't know its commit", path=path)
        continue
      # runs in a storage location store its URL (backend/locations.py)
      if Output.query.filter(Output.output_dir_override.in_([path, locations.location_of(path)])).first():
        entry.action = 'imported'
        continue
      # What `qa` couldn't remove of a run that was done again (qaboard/attempts.py): its row has the latest attempt
      first_dir, attempt = split_attempt(path)
      if latest_attempt(first_dir) > attempt:
        report.error('other', f"{path} is an earlier attempt of a run that was done again: delete it", path=path)
        continue
      run_info = read_json(Path(path) / 'run.json')
      if not isinstance(run_info, dict) or not run_info.get('input_path'):
        report.error('other', f"{path}/run.json is missing or doesn't say which input it ran on", path=path)
        continue
      manifest = read_json(Path(path) / 'manifest.outputs.json') or {}
      metrics = read_json(Path(path) / 'metrics.json') or {}
      size = sum(f.get('st_size', 0) for f in manifest.values() if isinstance(f, dict)) if isinstance(manifest, dict) else entry.bytes
      database = str(run_info.get('database') or '/')
      project_id = getattr(getattr(batch, 'ci_commit', None), 'project_id', None)
      scope = input_scopes.scope_of(project_id, database) if project_id else input_scopes.SERVER
      if scope:
        input_scopes.ensure_scoped_uniqueness(db_session)
      test_input = TestInput.query.filter(TestInput.scope == scope, TestInput.database == database, TestInput.path == str(run_info['input_path'])).one_or_none()
      if test_input is None:
        test_input = TestInput(database, run_info['input_path'], scope=scope)
        db_session.add(test_input)
      output = Output(
        batch_id=batch_id, test_input=test_input, platform=run_info.get('platform') or 'linux',
        configurations=run_info.get('configurations') or [], extra_parameters=run_info.get('extra_parameters') or {},
        output_dir_override=path, is_pending=False, is_running=False,
        is_failed=bool(metrics.get('is_failed')) if isinstance(metrics, dict) else False,
        metrics={k: v for k, v in metrics.items() if v == v} if isinstance(metrics, dict) else {},
        data={"storage": size or entry.bytes, "user": accounts.resolve(entry.owner), "imported": {"at": utcnow().isoformat() + 'Z', "by": params.get('requested_by'), "scan_id": params['scan_id']}},
        created_date=entry.newest_mtime or clock.utcnow(),
      )
      save_missed(output, batch, getattr(batch, 'ci_commit', None))
      db_session.add(output)
      # the project's Inputs tab lists the input, like for runs `qa` sends (api/outputs.py): never fails the import
      if project_id:
        db_session.flush() # a new input gets its id
        record_run_in_savepoint(db_session, test_input.id, project_id, new_output=True, now=output.created_date)
      entry.action = 'imported'
      db_session.commit()
      batch_ids.add(batch_id)
      report.add(runs_imported=1, bytes=size or 0)
    storage_usage.refresh_batches(batch_ids)
