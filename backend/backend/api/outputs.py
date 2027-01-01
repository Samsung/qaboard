import logging
import datetime
from backend import clock
import hmac
import json
import math
import re
import time
from pathlib import Path
from urllib.parse import unquote

from typing import Optional

from flask import request, jsonify, make_response, g
from sqlalchemy.orm import joinedload
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import NoResultFound

from qaboard.api import json_ready
from qaboard.conventions import deserialize_config, Reason
from qaboard.manifests import outputs_manifest

from backend.flask_app import app
from backend.database import db_session, end_transaction
from ..models import Batch, TestInput, CiCommit, Output
from ..origins import run_origin, run_user, claim_batch
from ..fs_utils import measure
from ..storage import check_storage_path, UnsafePathError, shared_folders, shared_paths, NO_SHARED_FOLDERS
from ..run_folders import SharedFolderError, describe
from .. import buckets, bucket_files, heartbeats, limits, local_changes, locations, quotas, uploads, tokens
from ..inputs import previews as input_previews, scopes as input_scopes
from ..metrics_definitions import MAX_KEY_LENGTH, FORBIDDEN_KEYS
from ..redo import redo_response
from ..metrics_definitions import completed_definitions, save_metrics_definitions
from ..missed import save_missed
from ..notifications.batches import on_run_ended
from ..tokens import end_batch_token
from ..attempts import SENT_LATER, is_same_attempt, newer_attempt, record_attempt, sent_later_of
from ..inputs.annotations import annotations_of_run, annotations_used_of_run
from ..inputs.catalog import record_run_in_savepoint, metadata_changed as input_metadata_changed_in
from ..access import invalid_project
from ..runs_list import mark_runs_from_code
from ..audit import audit, capped, diff
from .auth import login_required, ingest_access, require_project_access, hidden_refusal
from ..public_ids import ref_filter, ref_of, is_public_id, RefConverter
from ..actor import batch_token_limits, output_batch_token_limits, batch_token_refused, is_batch_request, unauthenticated

logger = logging.getLogger(__name__)

# Keys of a run's data that only the server sets
# - optimization_best allows `qa optimize` to replace this run (see api/batch.py)
# - submitted_by is who really sent it (api/auth.py:ingest_access)
# - added_metrics records the metrics scripts added after the run (add_output_metrics)
# - attempt and previous_attempts say how many times the run was done (backend/attempts.py)
# - sent_later says when a run that `qa sync` sent really started (backend/attempts.py)
# - uploads_files says that the run sends us its files, in a folder we chose (backend/uploads.py)
# - storage_bucket (bytes) and bucket_left are what we measured of the run's files in its project's bucket (backend/buckets.py)
# - files_moved says the files the server kept while the run went on moved to its bucket (backend/bucket_moves.py)
# - failed_reason says why the server ended a run that didn't say it ended (stuck, silent, its batch stopped)
# - storage_left is what we measured a deleted run left (Output.measure_left): its usage
# The run's own size, `storage`, is the client's: quotas count at least what the server let it store (backend/quotas.py)
SERVER_KEYS = {'optimization_best', 'submitted_by', 'added_metrics', 'attempt', 'previous_attempts', 'uploads_files', 'heartbeat', 'silent_since', 'storage_bucket', 'storage_bucket_files', 'bucket_left', 'files_moved', 'failed_reason', 'storage_left', SENT_LATER}
# Metrics that only the run itself sets
RUN_ONLY_METRICS = {'is_failed', 'compute_time'}
# What scripts can say about themselves when they add metrics
SOURCE_KEYS = ('script', 'script_sha256', 'qaboard_version', 'note')
# At most that many metrics added per request, and their text values' length: they're parsed by every view of the batch
MAX_ADDED_METRICS = 500
MAX_ADDED_TEXT = 500
# What a running run reports (report_output_progress): its metrics so far, its parameters and what it uses of its
# machine (qaboard/system_metrics.py: a summary of a few hundred bytes, more with many GPUs), as JSON
MAX_PROGRESS_METRICS = 2000
MAX_PROGRESS_PARAMS_SIZE = 100_000
MAX_RESOURCES_SIZE = 20_000
# "stopped by SIGTERM after 3 min 5 s (Slurm job 1234)"
MAX_STOPPED_TEXT = 300


def checked_resources(resources) -> Optional[dict]:
  """
  What a run says it uses of its machine (qaboard/system_metrics.py), if it looks like it: an object, small enough
  to send with every run of a batch. Else None: we ignore it rather than refuse the report, heartbeats included.
  """
  if not isinstance(resources, dict):
    return None
  try:
    return resources if len(json.dumps(resources)) <= MAX_RESOURCES_SIZE else None
  except (TypeError, ValueError):
    return None


# qaboard/git.py INPUT_GIT_STATES: why a run's commit doesn't have its input, when the input is in the repository
INPUT_GIT_STATES = ('outside', 'ignored', 'untracked', 'modified')


def update_run_data(output, data: dict) -> None:
  """Saves what a run says in `data`, but what only the server sets. Ignores a `resources` that doesn't look like one"""
  kept = {k: v for k, v in data.items() if k not in SERVER_KEYS}
  if 'resources' in kept and checked_resources(kept['resources']) is None:
    del kept['resources']
  # as much as the server allows of how the run's code differs from its commit (backend/local_changes.py)
  local_changes.allowed_data(kept)
  # whether the run's commit has its input (in the repository) as it is: one of qaboard/git.py INPUT_GIT_STATES, null when it does
  if kept.get('input_git') is not None and kept['input_git'] not in INPUT_GIT_STATES:
    del kept['input_git']
  # the saved artifacts it ran from (qaboard/commit_artifacts.py folder_hash), null from a checkout
  if kept.get('artifacts') is not None and not re.fullmatch(r'[0-9a-f]{64}', str(kept['artifacts'])):
    del kept['artifacts']
  # how many files a run couldn't send (qaboard/reporting.py): null when it sent them all
  if not isinstance(kept.get('files_missing'), int) or kept['files_missing'] <= 0:
    kept.pop('files_missing', None)
    if 'files_missing' in data:
      output.data.pop('files_missing', None)
  # the annotations it used: we don't keep what doesn't look like one
  if 'annotations' in kept:
    kept['annotations'] = annotations_of_run(kept['annotations']) or None
  if 'annotations_used' in kept:
    kept['annotations_used'] = annotations_used_of_run(kept['annotations_used'])
  # a run started without a collection says so with nulls (qaboard/payloads.py RUN_DATA_FIELDS): it forgets the one of before
  # `region_not_read`: its code didn't read which region of its input the run is about (qaboard/region_use.py)
  for key in ('collection', 'collection_version', 'collection_id', 'annotations', 'annotations_used', 'input_git', 'artifacts', 'region_not_read'):
    if key in kept and kept[key] is None:
      del kept[key]
      output.data.pop(key, None)
  output.data.update(kept)
  # an older `qa` lists the earlier attempts' logs without their runners': what a newer one listed is stale
  if 'attempt_logs' in kept and 'attempt_log_files' not in kept:
    output.data.pop('attempt_log_files', None)


def all_project_ids() -> list:
  from ..models import Project
  return [row[0] for row in Project.query.with_entities(Project.id)]


def added_metrics_of(data) -> dict:
  data = data if isinstance(data, dict) else {}
  added = data.get('added_metrics')
  return added if isinstance(added, dict) else {}


def with_added_metrics(output, metrics: dict, data: dict) -> dict:
  """
  The metrics a run sent, plus those scripts added to it before (`run.log()`), unless the run now returns them itself:
  then the run's value wins and the addition is forgotten. `data` is the run's data as the database has it now, read
  under a lock: a script may have added metrics while the run ran. Updates output.data.
  """
  added = added_metrics_of(data)
  kept = {k: v for k, v in added.items() if k not in metrics and isinstance(v, dict) and 'value' in v}
  if kept != added_metrics_of(output.data):
    if not output.data:
      output.data = {}
    output.data['added_metrics'] = kept
    flag_modified(output, "data")
  return {**{k: v['value'] for k, v in kept.items()}, **metrics}


def current_data(output) -> dict:
  """The run's data as the database has it now, locked until the transaction ends. The in-memory copy may be stale."""
  if getattr(output, 'id', None) is None:
    return output.data if isinstance(output.data, dict) else {}
  try:
    data = db_session.query(Output.data).filter(Output.id == output.id).with_for_update().scalar()
  except Exception:
    data = None
  return data if isinstance(data, dict) else (output.data if isinstance(output.data, dict) else {})


def invalid_added_metrics(metrics, max_metrics=MAX_ADDED_METRICS, allow_empty=False) -> Optional[str]:
  """Why scripts can't add these metrics: values must be finite numbers, booleans, short texts or null, with sane keys."""
  if not isinstance(metrics, dict):
    return '`metrics` must be an object: {"metrics": {"sharpness": 0.4}}'
  if not metrics and not allow_empty:
    return '`metrics` must be an object with at least one metric: {"metrics": {"sharpness": 0.4}}'
  if len(metrics) > max_metrics:
    return f"at most {max_metrics} metrics per request"
  for key, value in metrics.items():
    if not isinstance(key, str) or not key or len(key) > MAX_KEY_LENGTH or key in FORBIDDEN_KEYS:
      return f"invalid metric name: {str(key)[:50]!r}"
    if key in RUN_ONLY_METRICS:
      return f"only the run itself sets {key}"
    if isinstance(value, bool) or value is None:
      continue
    if isinstance(value, (int, float)):
      if isinstance(value, float) and not math.isfinite(value):
        return f"{key} is not a finite number: NaN and infinity can't be saved"
      continue
    if isinstance(value, str):
      if len(value) > MAX_ADDED_TEXT:
        return f"{key}: texts are limited to {MAX_ADDED_TEXT} characters"
      continue
    return f"{key}: metrics added to runs are numbers, booleans, texts or null, not {type(value).__name__}"
  return None


def run_not_found(ref):
  """The answer for runs that don't exist, and for those the caller can't see (hidden_refusal)"""
  return jsonify({"error": f"There is no run {ref}, or you can't see it.", "reason": "not_found"}), 404


def find_output(ref, lock: bool = False, options=()):
  """
  The run whose integer or public id is `ref` (backend/public_ids.py), or None. `lock`: only the run's row
  (Output.test_input is loaded with an outer join, which PostgreSQL can't lock).
  """
  condition = ref_filter(Output, ref)
  if condition is None:
    return None
  query = Output.query.filter(condition)
  if options:
    query = query.options(*options)
  if lock:
    query = query.with_for_update(of=Output)
  try:
    return query.one()
  except NoResultFound:
    return None


def readable_output(ref, lock: bool = False, options=()):
  """(the run, None) if it exists and the caller can see its project, else (None, the same 404 either way)"""
  output = find_output(ref, lock, options)
  if output is None:
    return None, run_not_found(ref)
  if refused := hidden_refusal(output.batch.ci_commit.project_id, run_not_found(ref)):
    return None, refused
  return output, None


@app.route("/api/v1/output/<ref:output_id>", methods=['GET'])
@app.route("/api/v1/output/<ref:output_id>/", methods=['GET'])
def get_output(output_id):
  output, error = readable_output(output_id)
  if error:
    return error
  # Where the run is: from a run's id alone, scripts and agents find its batch, commit and the reference's run
  batch = output.batch
  # `qa batch` asks once its runs ended: what is left for who asks, after the files they sent with this batch
  caller = getattr(g.get('actor'), 'user', None)
  quota = storage_quota(output, batch.ci_commit.project_id, caller.user_name, whole_batch=True) if request.args.get('storage_quota') and caller is not None else None
  return jsonify({
    **({"storage_quota": quota} if quota else {}),
    **output.to_dict(),
    'project': batch.ci_commit.project_id,
    'commit_id': batch.ci_commit.hexsha,
    'batch_id': batch.id,
    'batch_public_id': batch.public_id,
    'batch_label': batch.label,
    # when someone stopped the `qa batch` that started it
    'batch_stopped_at': ((batch.data or {}).get('stopped_commands') or {}).get((output.data or {}).get('root_command_id')),
  })


def storage_quota(output, project_id: str, user_name: Optional[str], whole_batch: bool = False) -> Optional[dict]:
  """
  What `qa` prints once a run's files are sent (quotas.left): the limit nearly full where they went, if any. None for runs
  that don't send files. `whole_batch`: after the files of all the batch's runs, not only this one's.
  """
  if not (output.data or {}).get('uploads_files'):
    return None
  bucket = buckets.of_url(output.storage_url, project_id) if output.storage_url else None
  said = output.data.get('storage')
  size = None if whole_batch or not isinstance(said, (int, float)) else int(said)
  return quotas.left(project_id, user_name, 'bucket' if bucket is not None else 'server', bucket=bucket, batch_id=output.batch_id, size=size)


def run_label(output) -> str:
  """How people recognize a run: its input, and its configuration"""
  input_path = str(output.test_input.path) if output.test_input is not None else f"run {ref_of(output)}"
  configurations = output.configurations if isinstance(output.configurations, list) else []
  # configurations can be objects: only their names
  names = [c for c in configurations if isinstance(c, str)]
  return capped(f"{input_path} ({', '.join(names)})" if names else input_path)


def run_meta(output) -> dict:
  batch, ci_commit = output.batch, output.batch.ci_commit
  return capped({
    "commit": ci_commit.hexsha,
    "batch": batch.label,
    "batch_id": batch.id,
    "input": str(output.test_input.path) if output.test_input is not None else None,
    "database": str(output.test_input.database) if output.test_input is not None else None,
    "platform": output.platform,
    "configurations": output.configurations,
    "extra_parameters": output.extra_parameters,
  }, items=20)


def delete_run(output, soft: bool, also=(), **meta):
  """
  Deletes a run and its files (with `soft`, only its files), records it in the audit log, and commits. The callers checked
  who asks, that it ended, and its milestones. Returns the runs whose files are in its folder, when it was kept for them.
  `also`: the ids of the runs deleted with it. `meta`: more for the audit log. Raises SharedFolderError, UnsafePathError.
  """
  # which folder is deleted: with it, admins can tell what else was in it. Only where people see the server's paths
  folder = {"folder": str(output.output_dir)} if shared_paths() else {}
  others = output.delete(soft=soft, also=also)
  audit('run.delete', 'run', output.id, run_label(output), project_id=output.batch.ci_commit.project_id,
        meta={**run_meta(output), "soft": soft, **folder, **({"files_kept": True} if others else {}), **meta})
  if not soft:
    db_session.delete(output)
  # soft deletes mark the run as deleted
  db_session.commit()
  return others


def delete_empty_batches(batch_ids) -> None:
  """
  The batches whose last run was deleted go too: else their commit's page keeps listing an experiment without runs.
  Not the CI's, nor those that remember commands (`qa batch`, tunings): they still say what was started, and with
  what log. People delete those from the batch's menu.
  """
  from .. import deleted_batches
  from ..models import Batch
  for batch_id in sorted(set(batch_ids)):
    # locked: a run that starts in it now waits, then is refused, and `start_run()` tells the server about it again
    batch = db_session.query(Batch).filter(Batch.id == batch_id).with_for_update().one_or_none()
    data = (batch.data or {}) if batch is not None else {}
    if (batch is None or batch.origin in (None, 'ci') or data.get('commands') or data.get('submissions')
        or db_session.query(Output.id).filter(Output.batch_id == batch_id).first() is not None):
      db_session.rollback()
      continue
    # lists still say people ran there (models/DeletedBatch.py)
    deleted = deleted_batches.snapshot(db_session, batch)
    db_session.delete(batch)
    db_session.flush()
    deleted_batches.record(db_session, deleted, deleted_by=g.user.get('user_name'))
    db_session.commit()


# What run.update events say changed
AUDITED_STATUS = ('is_failed', 'is_pending', 'is_running')

def run_state(output) -> dict:
  # copies: updates change output.data in place
  return {
    **{k: getattr(output, k) for k in AUDITED_STATUS},
    "metrics": dict(output.metrics or {}),
    "data": dict(output.data or {}),
  }


def run_changes(before: dict, after: dict) -> dict:
  """{field: {from, to}} for the statuses that changed, and {metrics|data: {key: {from, to}}} for the keys that did"""
  changes = diff({k: before[k] for k in AUDITED_STATUS}, {k: after[k] for k in AUDITED_STATUS})
  for field in ('metrics', 'data'):
    changed = diff(before[field], after[field])
    if changed:
      changes[field] = capped(changed)
  return changes


# Only the web app changes or deletes outputs, the CLI uses POST /api/v1/output/
# Deleting removes the output's folder, which comes from unauthenticated API calls
@app.route("/api/v1/output/<ref:output_id>", methods=['PUT', 'DELETE'])
@app.route("/api/v1/output/<ref:output_id>/", methods=['PUT', 'DELETE'])
@login_required
def update_output(output_id):
  output, error = readable_output(output_id)
  if error:
    # deleting a run that isn't there (anymore) is done; the same for runs the caller can't see
    if request.method == 'DELETE' and error[1] == 404:
      return {"status": "OK"}
    return error
  if forbidden := require_project_access(g.user, output.batch.ci_commit.project_id):
    return forbidden

  if request.method == 'PUT':
    data = request.get_json()
    # editing results is tampering with them: the audit log says who changed what
    before = run_state(output)
    if 'is_pending' in data or 'is_running' in data:
      is_pending = data.get('is_pending', output.is_pending)
      output.set_status(is_pending, data.get('is_running', output.is_running if is_pending else False))
    if 'is_failed' in data:
      output.is_failed = data['is_failed']
    if 'data' in data:
      if not isinstance(data['data'], dict):
        return jsonify({"error": "`data` must be an object"}), 400
      if not output.data:
        output.data = {}
      update_run_data(output, data['data'])
      flag_modified(output, "data")
    if data.get('batch'):
      output.data["batch"] = data["batch"]
      flag_modified(output, "data")
    if 'metrics' in data:
      output.metrics = {**output.metrics,  **data['metrics']}
      flag_modified(output, "metrics")
    save_missed(output, output.batch, output.batch.ci_commit, keep_reasons=True)
    if changes := run_changes(before, run_state(output)):
      audit('run.update', 'run', output.id, run_label(output), project_id=output.batch.ci_commit.project_id, changes=changes, meta=run_meta(output))
    db_session.add(output)
    db_session.commit()
    if before['is_pending'] and not output.is_pending and (output.data or {}).get('root_command_id'):
      # marked as failed, like in Activity: maybe the batch's last run, then no "batch ended" email but no wait forever
      from ..run_activity import cancel_notifications
      cancel_notifications([output.data['root_command_id']], f"A run was marked as failed by {g.user.get('user_name') or 'a user'}.")
    return jsonify(output.to_dict())

  if request.method == 'DELETE':
    if output.is_pending:
      return {"error": "Please wait for the Output to finish running before deleting it"}, 409
    soft = request.args.get('soft') == 'true'
    # Milestones keep their runs, like when deleting their batch: only their files, or their failed runs, can be deleted
    if not soft and not output.is_failed:
      from .batch import milestone_names
      if names := milestone_names(output.batch, g.user.get('user_id')):
        return jsonify({"error": f"This run is in a milestone ({', '.join(names)}): it is kept. Delete the milestone first, or delete only its files."}), 403
    batch_id = output.batch_id
    try:
      others = delete_run(output, soft=soft)
    except SharedFolderError as e:
      return jsonify({"error": f"Its files were kept: {describe(e.others)} saved theirs in the same folder. Delete those first."}), 409
    except UnsafePathError as e:
      return jsonify({"error": f"{e}"}), 400
    if not soft:
      delete_empty_batches([batch_id])
    from ..storage_usage import refresh_soon
    refresh_soon([batch_id])
    if others:
      return {"status": "OK", "warning": f"The run was deleted, but not its files: {describe(others)} saved theirs in the same folder."}
    return {"status": "OK"}


@app.route("/api/v1/output/<ref:output_id>/metrics", methods=['PATCH'])
@app.route("/api/v1/output/<ref:output_id>/metrics/", methods=['PATCH'])
def add_output_metrics(output_id):
  """
  Adds metrics to a finished run, from a script (`run.log()` in the Python SDK): they are merged into the run's metrics,
  and QA-Board remembers who added each one, when and with which script (output.data.added_metrics). The run's own
  metrics.json is not changed, and nothing is written to the storage. Needs a token with the ingest scope and the
  developer role, whatever ingest.auth says: unlike `qa`'s results, this has no legacy anonymous clients.
  """
  output, error = readable_output(output_id, lock=True)
  if error:
    return error
  # the session may hold the run from the access check above: read it again, now that it's locked
  db_session.refresh(output)
  project_id = output.batch.ci_commit.project_id
  submitted_by, error = ingest_access(project_id, require_token=True)
  if error:
    return error
  if refused := output_batch_token_limits(output, what="add metrics to this run"):
    return refused
  assert submitted_by
  data = request.get_json(silent=True) or {}
  metrics = data.get('metrics')
  if problem := invalid_added_metrics(metrics):
    return jsonify({"error": problem}), 400
  assert isinstance(metrics, dict)  # else invalid_added_metrics said so
  if output.is_pending:
    return jsonify({"error": "The run hasn't finished: wait for it before adding metrics"}), 409
  if output.deleted:
    return jsonify({"error": "The run's files were deleted: nothing to add metrics to"}), 409
  previous_metrics = output.metrics or {}
  previously_added = added_metrics_of(output.data)
  # the run's own values are not replaced silently
  owned = sorted(k for k in metrics if k in previous_metrics and k not in previously_added)
  if owned and not data.get('overwrite'):
    return jsonify({"error": f"The run itself returned {', '.join(owned)}: pass overwrite=True to replace its values", "reason": Reason.METRICS_EXIST, "metrics": owned}), 409

  source = value if isinstance(value := data.get('source'), dict) else {}
  source = {k: str(source[k])[:500] for k in SOURCE_KEYS if source.get(k) is not None}
  # who: the token's user, never what the script claims
  source['user'] = submitted_by.get('user_name')
  if submitted_by.get('token_name'):
    source['token'] = submitted_by['token_name']
  now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')
  added = {}
  for key, value in metrics.items():
    entry = {'value': value, 'at': now, **source}
    if key in previous_metrics:
      entry['replaced'] = previously_added[key]['value'] if key in previously_added and isinstance(previously_added[key], dict) and 'value' in previously_added[key] else previous_metrics[key]
    if key in previously_added and isinstance(previously_added[key], dict) and 'replaced' in previously_added[key]:
      entry['replaced'] = previously_added[key]['replaced']  # the run's own value, before any script
    added[key] = entry

  if not output.data:
    output.data = {}
  output.data['added_metrics'] = {**previously_added, **added}
  flag_modified(output, "data")
  output.metrics = {**previous_metrics, **metrics}
  flag_modified(output, "metrics")
  ci_commit = output.batch.ci_commit
  # only for the metrics added: not a way to redefine the others
  definitions = data.get('metrics_definitions')
  definitions = {k: v for k, v in definitions.items() if k in metrics} if isinstance(definitions, dict) else {}
  definitions = completed_definitions(definitions, ci_commit)
  save_missed(output, output.batch, ci_commit, declared=definitions, keep_reasons=True)
  db_session.add(output)
  db_session.commit()

  if definitions:
    project_config = (ci_commit.project.data or {}).get('qatools_config') if isinstance(getattr(ci_commit.project, 'data', None), dict) else None
    try:
      save_metrics_definitions(db_session, ci_commit, {'metrics_definitions': definitions, 'commit_branch': ci_commit.branch, 'qaboard_config': project_config})
    except Exception as e:
      db_session.rollback()
      logger.warning("Could not save the metrics definitions added to output %s: %s", output_id, e)
  return jsonify({**output.to_dict(), "added": added})


@app.route("/api/v1/output/<ref:output_id>/progress", methods=['PATCH'])
@app.route("/api/v1/output/<ref:output_id>/progress/", methods=['PATCH'])
def report_output_progress(output_id):
  """
  What a running run looks like so far: its metrics, the parameters it reported, and what it uses of its machine
  (`resources`, also sent with heartbeats). Runs started from code
  (`qaboard.start_run()`) send it every few seconds while they log, so that the web app shows them before they end.
  It replaces what the run said before: the run sends everything each time, nothing has to arrive in order.
  Only for runs that are running: when a run ends, POST /api/v1/output/ says its final metrics, as always.
  Same access as the results `qa` sends (ingest.auth). Much lighter than POST /api/v1/output/: no commit, batch or
  configuration to find or update.
  """
  # who can't see the project doesn't learn whether the run exists
  # Thousands of runs send this every few seconds: one query, without the commit's data (its whole configuration)
  found, error = readable_output(output_id, options=[joinedload(Output.batch).joinedload(Batch.ci_commit).defer(CiCommit.data)])
  if error:
    return error
  project_id = found.batch.ci_commit.project_id
  submitted_by, error = ingest_access(project_id)
  if error:
    return error
  if refused := output_batch_token_limits(found, what="report the progress of this run"):
    return refused
  data = request.get_json(silent=True) or {}
  metrics = data.get('metrics', {})
  if problem := invalid_added_metrics(metrics, max_metrics=MAX_PROGRESS_METRICS, allow_empty=True):
    return jsonify({"error": problem}), 400
  params = data.get('params')
  if params is not None and (not isinstance(params, dict) or len(json.dumps(params)) > MAX_PROGRESS_PARAMS_SIZE):
    return jsonify({"error": f"`params` must be an object, of at most {MAX_PROGRESS_PARAMS_SIZE} characters as JSON"}), 400
  # heartbeats carry it: an odd one is ignored, a refused heartbeat would fail the run once it's silent
  resources = checked_resources(data.get('resources'))
  # only now the lock: callers we refuse don't hold up the run's own updates
  try:
    # only the run's row: Output.test_input is loaded with an outer join, which PostgreSQL can't lock
    # the session holds the run since the access check above: populate_existing reads it again, now that it's locked
    batch = found.batch  # (kept: else its commit and project are read again too)
    output = Output.query.filter(Output.id==found.id).with_for_update(of=Output).populate_existing().one()
  except NoResultFound:
    return run_not_found(output_id)
  # a run we failed because it was silent is running again (backend/heartbeats.py)
  if not output.is_running and 'silent_since' not in (output.data or {}):
    return jsonify({"error": "The run isn't running: only running runs report their progress", "reason": Reason.NOT_RUNNING}), 409
  heartbeats.reported(output)

  # the metrics scripts added to a previous attempt stay, unless the run now logs them.
  # Heartbeats (backend/heartbeats.py) say no metrics: they change nothing
  if 'metrics' in data:
    output.metrics = with_added_metrics(output, metrics, current_data(output))
    flag_modified(output, "metrics")
  if params is not None:
    if not output.data:
      output.data = {}
    output.data['params'] = params
    flag_modified(output, "data")
  # heartbeats say it too: a run that is killed said what it used until then
  if resources is not None:
    if not output.data:
      output.data = {}
    output.data['resources'] = resources
    flag_modified(output, "data")
  db_session.add(output)
  # keeps what we loaded: reading the run, its batch, commit and project again only to answer costs 4 queries
  end_transaction(db_session)

  definitions = data.get('metrics_definitions')
  if isinstance(definitions, dict) and definitions:
    ci_commit = batch.ci_commit
    definitions = {k: v for k, v in definitions.items() if k in metrics}
    project_data = getattr(ci_commit.project, 'data', None)
    project_config = project_data.get('qatools_config') if isinstance(project_data, dict) else None
    try:
      save_metrics_definitions(db_session, ci_commit, {'metrics_definitions': definitions, 'commit_branch': ci_commit.branch, 'qaboard_config': project_config})
    except Exception as e:
      db_session.rollback()
      logger.warning("Could not save the metrics definitions of the running output %s: %s", output_id, e)
  return jsonify(output.to_dict())


@app.route("/api/v1/uploads/authorize", methods=['PUT'])
def authorize_upload():
  """
  Whether the request may send files: 204 with a token that can send results (or a session), else 401 or 403 with why.
  nginx asks before it receives the body of a file (services/nginx/snippets/qaboard-uploads-auth.conf): who has no
  token can't fill its disk. For runs' files, commits' artifacts and batch logs: their endpoints check the project
  and the role with the file.
  """
  actor = g.get('actor')
  if actor is None or actor.user is None:
    return jsonify({"error": "No token that can send results: run `qa auth login`, or in CI set QABOARD_TOKEN to a token with the ingest scope.", "reason": "login_required"}), 401
  if actor.token is not None and not actor.has_scope('ingest'):
    return jsonify({"error": "This token can't send results: it needs the \"ingest\" scope.", "reason": "missing_scope", "required": "ingest"}), 403
  if tokens.is_batch_token(actor.token) and (refused := batch_token_upload_limits(request.environ.get('QABOARD_ORIGINAL_URI'))):
    return refused
  if request.environ.get('QABOARD_UPLOAD_REFUSED'):
    # nginx's first check failed (e.g. we were restarting) and it answers the upload with what we say now, without
    # its file: not a yes (@qaboard_upload_refused in services/nginx/snippets/qaboard-files-server.conf)
    return jsonify({"error": "QA-Board couldn't check this request when it came: send the file again.", "reason": Reason.UNAVAILABLE, "retry_after": 1}), 503, {'Retry-After': '1'}
  # nginx passes it on with the file: the endpoints know it asked (uploads.unchecked_by_proxy)
  return '', 204, {uploads.PROXY_CHECKED_HEADER: '1'}


def batch_token_upload_limits(uri: Optional[str]):
  """
  For authorize_upload: None if a batch token may send this file, else the 403. The endpoints check it again with
  the file, this only keeps other batches' files from nginx's disk. nginx says the URL (QABOARD_ORIGINAL_URI).
  """
  # the path as nginx routes it: decoded, with `..` resolved, without the query. A `?` or `#` may be in file names
  path = uri or ''
  # runs are named by their integer or public id (qaboard/public_ids.py: with api.hide_integer_ids, only the latter)
  if match := re.fullmatch(r'/api/v1/output/(%s)/files/.+' % RefConverter.regex, path, re.DOTALL):
    output = find_output(match.group(1))
    # the endpoint says it doesn't exist
    return output_batch_token_limits(output, what="send files of this run") if output is not None else None
  # (configurations from before nginx sent $uri send the query)
  if match := re.fullmatch(r'/api/v1/batch/submissions/([^/?]+)/log(?:\?.*)?', path, re.DOTALL):
    if tokens.batch_token_for(g.actor, unquote(match.group(1))) is None:
      return batch_token_refused("send the log of another batch")
    return None
  # the commits' artifacts (only `qa save-artifacts` sends them), or a URL nginx didn't say
  return batch_token_refused("send these files")


@app.route("/api/v1/output/<ref:output_id>/files/<path:path>", methods=['PUT'])
def upload_output_file(output_id, path):
  """
  Saves a file of a run that doesn't share a storage with the server, in the folder the server chose for it when the
  run started (POST /api/v1/output/ with "storage": "upload"). The request's body is the file.
  - `path` is the file's path in the run's folder. Sending it again replaces it.
  - `?offset=<size>` adds the body at the end of the file instead, for the files runs append to (log.txt): the file
    must have that size, else 409 with its `size`.
  - `X-Content-SHA256`: the body's SHA-256 (hexadecimal). When sent, the server checks what it received.
  Only while the run is pending or running: finished runs don't change.
  Always with a token that can send results to the project, whatever ingest.auth says: the files are served to
  everyone who opens the run.
  """
  if refused := uploads.unchecked_by_proxy(request.environ):
    return jsonify({"error": str(refused), "reason": refused.reason}), refused.status
  # who can't see the project doesn't learn whether the run exists
  output, error = readable_output(output_id)
  if error:
    return error
  project_id = output.batch.ci_commit.project_id
  submitted_by, error = ingest_access(project_id, require_token=True)
  if error:
    return error
  if refused := output_batch_token_limits(output, what="send files of this run"):
    return refused
  if not uploads.enabled(project_id):
    return jsonify({"error": uploads.disabled_message(), "reason": Reason.UPLOADS_DISABLED}), 400
  try:
    offset = int(request.args['offset']) if 'offset' in request.args else None
  except ValueError:
    return jsonify({"error": "?offset= is the file's current size, in bytes"}), 400
  if request.content_length is None:
    return jsonify({"error": "Send the file's size (Content-Length): chunked uploads aren't supported."}), 411

  directory = locations.local_path(output.output_dir_override) if output.output_dir_override else None
  # not any folder the database has: one we chose for a run of this project, that said it uploads
  if not directory or not (output.data or {}).get('uploads_files') or not uploads.is_run_dir(directory, project_id):
    return jsonify({"error": "This run saves its files in a storage shared with the server: it doesn't upload them.", "reason": Reason.NOT_UPLOADED}), 409
  if not output.is_pending:
    return jsonify({"error": "The run has ended: its files don't change anymore.", "reason": Reason.NOT_RUNNING}), 409
  if local_changes.refuses_file(path):
    return jsonify({"error": "This server doesn't keep the code of the runs' local changes (runs.local_changes): only their summary.", "reason": Reason.LOCAL_CHANGES_NOT_ALLOWED}), 422
  # the run's big files belong in its project's bucket: when it isn't connected anymore, they don't land here instead
  bucket = buckets.of_url(output.storage_url, project_id) if output.storage_url and offset is None else None
  if output.storage_url and offset is None and bucket is None and not buckets.is_index_file(path) and request.content_length >= buckets.inline_max():
    return jsonify({"error": f"The bucket this run's files go to isn't connected anymore ({output.storage_url}): ask the project's owners (Admin → Storage).", "reason": Reason.BUCKET_REFUSED}), 409
  # a client that doesn't ask where files go (older `qa`) gets the bucket's limit here, before we receive the file
  if bucket is not None and offset is None and request.content_length > bucket.max_file_size and buckets.goes_to_bucket(bucket, path, request.content_length):
    return jsonify({"error": buckets.too_large_message(path, request.content_length, bucket.max_file_size, bucket), "reason": Reason.TOO_LARGE, "max_file_size": bucket.max_file_size}), 413
  # older `qa` send big files here, and we pass them on to the bucket: they count where they end up
  relayed = bucket is not None and buckets.goes_to_bucket(bucket, path, request.content_length)
  admitted: dict = dict(project_id=project_id, user_name=(submitted_by or {}).get('user_name'), size=request.content_length,
                  where='bucket' if relayed else 'server', bucket=bucket if relayed else None, output_id=output.id)
  if refusal := quotas.admit(**admitted):
    return jsonify({"error": refusal.message, "reason": Reason.QUOTA_EXCEEDED, **refusal.details}), 507
  started = time.monotonic()
  try:
    size = uploads.save_file(Path(directory), path, request.stream, request.content_length, sha256=request.headers.get('X-Content-SHA256'), offset=offset, relayed=relayed)
  except uploads.UploadError as e:
    # nothing was saved: the run counts for what it stores (storage_received)
    quotas.release(**admitted)
    return jsonify({"error": str(e), "reason": e.reason, **e.details}), e.status
  # A client that doesn't know about buckets (older `qa`) sent us a file that belongs in the project's: we pass it on,
  # so that where files are never depends on who sent them. Recent clients send those straight there (plan_upload)
  if bucket is not None and buckets.goes_to_bucket(bucket, path, size):
    saved = Path(directory) / path
    try:
      buckets.upload_file(bucket, buckets.key_of(output.storage_url, path), saved)
    except buckets.BucketError as e:
      quotas.release(**admitted)
      return jsonify({"error": str(e), "reason": Reason.BUCKET_REFUSED}), e.status
    finally:
      try:
        saved.unlink()
      except OSError:
        pass
  # the request's line says the rest
  logger.debug("Uploaded to output %s: %s, %s bytes in %.1fs", output_id, path, request.content_length, time.monotonic() - started)
  return jsonify({"path": path, "size": size})


def bucket_url_for(project_id: str, upload_dir: Path) -> Optional[str]:
  """Where a new run's big files go when its project connected a bucket: the run's folder, in the bucket"""
  bucket = buckets.for_project(project_id)
  if bucket is None:
    return None
  runs_dir = uploads.project_runs_dir(project_id)
  relative = Path(project_id.strip('/')) / uploads.RUNS_FOLDER / upload_dir.relative_to(runs_dir)
  return buckets.run_storage_url(bucket, relative.as_posix())


def clean_bucket_files(project_id: str, storage_urls) -> set:
  """
  Removes what a run that starts again left in its project's bucket, like clean_run_dir in the server's storage. Never
  raises. Returns the URLs where files may be left: QA-Board may not delete there, or the bucket didn't answer.
  """
  left = set()
  for storage_url in filter(None, storage_urls):
    try:
      bucket = buckets.of_url(storage_url, project_id)
      if bucket is None or not bucket.deletes:
        left.add(storage_url)
      else:
        buckets.delete_run_files(storage_url, project_id)
    except Exception as e:
      left.add(storage_url)
      logger.warning("Could not remove the previous files in %s: %s", storage_url, e)
  return left


def empty_for_new_attempt(output, project_id: str, upload_dir: Path, storage_url: Optional[str], user_name: Optional[str]) -> None:
  """
  A run that sends its files starts: what its previous attempt sent is deleted, and doesn't count in quotas anymore. What
  couldn't be deleted still does.
  """
  uploads.clean_run_dir(upload_dir, project_id)
  bucket_kept = output.storage_url in clean_bucket_files(project_id, {output.storage_url, storage_url})
  data = output.data or {}
  in_bucket = data.get('storage_bucket') if bucket_kept else None
  quotas.starts_again(db_session, getattr(output, 'id', None), project_id, user_name,
                      left=measure(upload_dir)["bytes"] + (in_bucket if isinstance(in_bucket, int) else 0))
  # the size it said, and what we measured in its bucket: until it says how much it stores now
  if not bucket_kept and data.get('uploads_files') and output.output_dir_override == locations.location_of(upload_dir):
    output.data = {k: v for k, v in data.items() if k not in ('storage', 'storage_bucket', 'storage_bucket_files')}


def too_large_files(body) -> dict:
  """Among the files of a plan's request, those the server itself doesn't take, with why: {path: {"error", "reason", "max_file_size"}}"""
  files, limit = body.get('files') if isinstance(body, dict) else None, uploads.config.upload_max_file_size
  return {
    file['path']: {"error": uploads.too_large_message(file['path'], file['size']), "reason": Reason.TOO_LARGE, "max_file_size": limit}
    for file in (files[:buckets.MAX_PLANNED_FILES] if isinstance(files, list) else [])
    if isinstance(file, dict) and isinstance(file.get('path'), str) and isinstance(file.get('size'), int) and file['size'] > limit
  }


@app.route("/api/v1/output/<ref:output_id>/upload-plan", methods=['POST'])
@app.route("/api/v1/output/<ref:output_id>/upload-plan/", methods=['POST'])
def plan_upload(output_id):
  """
  Where a run that sends its files sends them: {"files": [{"path", "size", "sha256"}]} gets, for the files that go
  to the project's bucket, a URL to PUT each one to, signed for that file, its size and its SHA-256:
    {"direct": true, "min_size": 1048576, "expires_in": 3600,
     "files": {"<path>": {"url": "https://...", "headers": {...}}}}
  The files it doesn't list are sent to the server (PUT .../files/<path>), like the files that grow.
  {"direct": false, "max_file_size": ...} when the project has no bucket: all go to the server. Clients ask again for
  the files over that size only, to hear why they are `refused` before they send them: a proxy in front of us would
  refuse them first, without our words.
  With "parts": true (clients that send files in parts), files from buckets.MULTIPART_MIN get an upload in parts
  instead of a URL: {"upload_id", "size", "part_size", "parts_count", "token", "parts": [{"number", "url", "headers"}]},
  the first parts' URLs; the next ones, completing and aborting: plan_upload_parts, complete_upload_parts,
  abort_upload_parts, with the same `upload_id`, `size`, `part_size` and `token`.
  Same rules as sending the server a file: a token that can send the project's results, a run that hasn't ended.
  """
  output, error = readable_output(output_id)
  if error:
    return error
  project_id = output.batch.ci_commit.project_id
  submitted_by, error = ingest_access(project_id, require_token=True)
  if error:
    return error
  if refused := output_batch_token_limits(output, what="send files of this run"):
    return refused
  directory = locations.local_path(output.output_dir_override) if output.output_dir_override else None
  if not directory or not (output.data or {}).get('uploads_files') or not uploads.is_run_dir(directory, project_id):
    return jsonify({"error": "This run saves its files in a storage shared with the server: it doesn't upload them.", "reason": Reason.NOT_UPLOADED}), 409
  if not output.is_pending:
    return jsonify({"error": "The run has ended: its files don't change anymore.", "reason": Reason.NOT_RUNNING}), 409
  bucket = buckets.of_url(output.storage_url, project_id) if output.storage_url else None
  if bucket is None:
    if output.storage_url:
      return jsonify({"error": f"The bucket this run's files go to isn't connected anymore ({output.storage_url}): ask the project's owners (Admin → Storage).", "reason": Reason.BUCKET_REFUSED}), 409
    refused_files = too_large_files(request.get_json(silent=True))
    return jsonify({"direct": False, "max_file_size": uploads.config.upload_max_file_size, **({"refused": refused_files} if refused_files else {})})
  body = request.get_json(silent=True) or {}
  files = body.get('files')
  if not isinstance(files, list) or len(files) > buckets.MAX_PLANNED_FILES:
    return jsonify({"error": f"`files` is a list of at most {buckets.MAX_PLANNED_FILES} {{path, size, sha256}}."}), 400
  planned, refused_files, total = {}, {}, 0
  try:
    for file in files:
      if not isinstance(file, dict) or isinstance(file.get('size'), bool) or not isinstance(file.get('size'), int) or file['size'] < 0:
        return jsonify({"error": "Each file is {path, size, sha256}, with its size in bytes.", "reason": Reason.INVALID_SIZE}), 400
      path, size, sha256 = file.get('path'), file['size'], file.get('sha256')
      relative = uploads.clean_path(path).as_posix()
      if sha256 is not None and (not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', sha256)):
        return jsonify({"error": "`sha256` is the file's SHA-256, in hexadecimal.", "reason": Reason.DIGEST_MISMATCH}), 400
      if not buckets.goes_to_bucket(bucket, relative, size) or local_changes.refuses_file(relative):
        continue
      if size > bucket.max_file_size:
        refused_files[path] = {"error": buckets.too_large_message(path, size, bucket.max_file_size, bucket), "reason": Reason.TOO_LARGE, "max_file_size": bucket.max_file_size}
        continue
      if size > buckets.SINGLE_PUT_MAX and body.get('parts') is not True:
        refused_files[path] = {"error": f"{path} is {buckets.human_size(size)}: this version of qa sends files up to {buckets.human_size(buckets.SINGLE_PUT_MAX)} to buckets. Update qaboard (pip install -U qaboard).",
                               "reason": Reason.TOO_LARGE, "max_file_size": buckets.SINGLE_PUT_MAX}
        continue
      total += size
      planned[path] = (relative, size, sha256)
    if refusal := quotas.admit(project_id, (submitted_by or {}).get('user_name'), total, 'bucket', bucket=bucket, output_id=output.id):
      return jsonify({"error": refusal.message, "reason": Reason.QUOTA_EXCEEDED, **refusal.details}), 507
    signed, budget = {}, buckets.PLAN_MAX_PARTS
    for path, (relative, size, sha256) in planned.items():
      key = buckets.key_of(output.storage_url, relative)
      if body.get('parts') is True and buckets.uses_parts(size):
        signed[path] = start_upload_parts(output, bucket, key, size, first_parts=min(budget, buckets.PARTS_PER_PAGE))
        budget -= len(signed[path]["parts"])
      else:
        signed[path] = buckets.sign_upload(bucket, key, size, sha256.lower() if sha256 else None)
  except uploads.UploadError as e:
    return jsonify({"error": str(e), "reason": e.reason, **e.details}), e.status
  except buckets.BucketError as e:
    return jsonify({"error": str(e), "reason": Reason.BUCKET_REFUSED}), e.status if e.status >= 500 else 502
  return jsonify({"direct": True, "min_size": bucket.inline_max, "max_file_size": bucket.max_file_size, "expires_in": buckets.UPLOAD_URL_LIFETIME, "files": signed, "refused": refused_files})


def start_upload_parts(output, bucket, key: str, size: int, first_parts: int) -> dict:
  """A file's upload in parts, for plan_upload: started in the bucket, with the URLs of its first parts"""
  part_size = buckets.part_size_for(size)
  upload_id = buckets.start_parts(bucket, key)
  return {
    "upload_id": upload_id, "size": size, "part_size": part_size, "parts_count": buckets.parts_count(size, part_size),
    "token": buckets.parts_token(output.id, key, upload_id, size, part_size),
    "parts": buckets.sign_parts(bucket, key, upload_id, size, part_size, 1, first_parts) if first_parts > 0 else [],
  }


def upload_in_parts(output_id, pending: bool = True):
  """
  For the requests about a file sent in parts: (output, bucket, its key, the request's body) or (None, ..., the
  error). The same checks as plan_upload, and the upload must be the one the plan made for this run, key and size
  (its `token`): an upload id alone never completes or drops another key's upload. With `pending=False`, also for
  runs that ended (dropping parts changes no file).
  """
  def refused(response):
    return None, None, None, response

  output, error = readable_output(output_id)
  if error:
    return refused(error)
  project_id = output.batch.ci_commit.project_id
  _, error = ingest_access(project_id, require_token=True)
  if error:
    return refused(error)
  if denied := output_batch_token_limits(output, what="send files of this run"):
    return refused(denied)
  if pending and not output.is_pending:
    return refused((jsonify({"error": "The run has ended: its files don't change anymore.", "reason": Reason.NOT_RUNNING}), 409))
  bucket = buckets.of_url(output.storage_url, project_id) if output.storage_url else None
  if bucket is None:
    return refused((jsonify({"error": "This run's files don't go to a bucket that is connected.", "reason": Reason.BUCKET_REFUSED}), 409))
  body = request.get_json(silent=True) or {}
  upload_id, size, part_size, token = body.get('upload_id'), body.get('size'), body.get('part_size'), body.get('token')
  if not isinstance(upload_id, str) or not upload_id or not isinstance(token, str) or not isinstance(size, int) or not isinstance(part_size, int) \
     or any(isinstance(n, bool) or n < 1 for n in (size, part_size)):
    return refused((jsonify({"error": "Give the `path`, `upload_id`, `size`, `part_size` and `token` the plan gave."}), 400))
  try:
    key = buckets.key_of(output.storage_url, uploads.clean_path(body.get('path')).as_posix())
  except uploads.UploadError as e:
    return refused((jsonify({"error": str(e), "reason": e.reason, **e.details}), e.status))
  if not hmac.compare_digest(token, buckets.parts_token(output.id, key, upload_id, size, part_size)):
    return refused((jsonify({"error": "This upload in parts isn't one planned for this file of this run, of this size."}), 400))
  return output, bucket, key, body


@app.route("/api/v1/output/<ref:output_id>/upload-plan/parts", methods=['POST'])
def plan_upload_parts(output_id):
  """
  The URLs of more parts of a file sent in parts, or of the same again when they expired: {"path", "upload_id",
  "size", "part_size", "token", "first": <part number>} gives {"parts": [...], "expires_in"}, PARTS_PER_PAGE at most.
  """
  output, bucket, key, body = upload_in_parts(output_id)
  if output is None:
    return body
  first = body.get('first', 1)
  if isinstance(first, bool) or not isinstance(first, int) or not 1 <= first <= buckets.parts_count(body['size'], body['part_size']):
    return jsonify({"error": "`first` is the number of a part of the file, from 1."}), 400
  try:
    parts = buckets.sign_parts(bucket, key, body['upload_id'], body['size'], body['part_size'], first, buckets.PARTS_PER_PAGE)
  except buckets.BucketError as e:
    return jsonify({"error": str(e), "reason": Reason.BUCKET_REFUSED}), e.status if e.status >= 500 else 502
  return jsonify({"parts": parts, "expires_in": buckets.UPLOAD_URL_LIFETIME})


@app.route("/api/v1/output/<ref:output_id>/upload-plan/complete", methods=['POST'])
def complete_upload_parts(output_id):
  """
  Completes a file sent in parts: {"path", "upload_id", "size", "part_size", "token", "parts": [{"number", "etag"}]},
  with the ETag the storage answered for each part. The server checks the file in the bucket has the planned size.
  """
  output, bucket, key, body = upload_in_parts(output_id)
  if output is None:
    return body
  parts, count = body.get('parts'), buckets.parts_count(body['size'], body['part_size'])
  if (not isinstance(parts, list) or len(parts) != count
      or any(not isinstance(part, dict) or part.get('number') != number or not isinstance(part.get('etag'), str) or not part['etag'] for number, part in enumerate(parts, 1))):
    return jsonify({"error": f"`parts` is the {count} parts of the file, in order: {{number, etag}}."}), 400
  try:
    buckets.complete_parts(bucket, key, body['upload_id'], parts, body['size'])
  except buckets.BucketError as e:
    return jsonify({"error": str(e), "reason": Reason.BUCKET_REFUSED}), e.status
  return jsonify({"path": body.get('path'), "size": body['size']})


@app.route("/api/v1/output/<ref:output_id>/upload-plan/abort", methods=['POST'])
def abort_upload_parts(output_id):
  """Drops what was sent of a file in parts, when the client gives up: {"path", "upload_id", "size", "part_size", "token"}"""
  output, bucket, key, body = upload_in_parts(output_id, pending=False)
  if output is None:
    return body
  try:
    buckets.abort_parts(bucket, key, body['upload_id'])
  except buckets.BucketError as e:
    return jsonify({"error": str(e), "reason": Reason.BUCKET_REFUSED}), e.status
  return jsonify({"aborted": True})


@app.route('/api/v1/output/redo/<ref:output_id>', methods=['POST'])
@app.route('/api/v1/output/redo/<ref:output_id>/', methods=['POST'])
@login_required
def output_redo(output_id):
  output, error = readable_output(output_id)
  if error:
    return error
  if forbidden := require_project_access(g.user, output.batch.ci_commit.project_id):
    return forbidden
  return redo_response(output.batch, [output], g.user)


def manifest_output(output_id):
  """The run whose manifest is asked for, else the error to answer"""
  return readable_output(output_id)


def saved_manifest(output):
  """The text of the run's manifest, None if it saved none, or if it's not one, e.g. half written"""
  try:
    text = (output.output_dir / "manifest.outputs.json").read_text()
    return text if isinstance(json.loads(text), dict) else None
  except (OSError, ValueError):
    return None


@app.route("/api/v1/output/<ref:output_id>/manifest", methods=['GET'])
@app.route("/api/v1/output/<ref:output_id>/manifest/", methods=['GET'])
def get_output_manifest(output_id):
  """
  The run's files: its saved manifest, else (while it runs, or none we can read was saved) its folder listed now, not
  saved
  """
  output, error = manifest_output(output_id)
  if error:
    return error
  # older `qa` asked for ?refresh=1: ignored, POST refreshes
  saved = None if output.is_running else saved_manifest(output)
  if saved is None:
    try:
      check_storage_path(output.output_dir)
    except UnsafePathError as e:
      return jsonify({"error": f"{e}"}), 400
    config = output.batch.ci_commit.project.data.get('qatools_config', {})
    # runs that keep files in their project's bucket: what they have now in both places, never rebuilt from the folder
    # alone (e.g. a run failed for being silent: its files moved to its bucket when it ended)
    if output.storage_url:
      return jsonify(bucket_files.run_manifest(output, config))
    return jsonify(outputs_manifest(output.output_dir, config, compute_hashes=False))
  # We return the manifest's content instead of redirecting to dir_to_url(manifest_path):
  # in dev, redirects pointed to http://backend/, which the frontend cannot reach.
  response = make_response(saved)
  response.headers['Content-Type'] = 'application/json'
  return response


@app.route("/api/v1/output/<ref:output_id>/manifest", methods=['POST'])
@app.route("/api/v1/output/<ref:output_id>/manifest/", methods=['POST'])
def refresh_output_manifest(output_id):
  """
  Lists the run's folder again and updates its manifest: after run.log_artifact(). It hashes nothing: only the files
  that didn't change since the last manifest keep their hash. Only `qa run` creates manifests, with hashes: for a run
  that didn't end, or whose manifest we don't see, we list the folder and save nothing
  """
  output, error = manifest_output(output_id)
  if error:
    return error
  # it changes the run's files: signed-in users who send results to the project (run.log_artifact()). The web app
  # lists the files with GET, which saves nothing
  if g.get('actor') is None or g.actor.user is None:
    return unauthenticated()
  if forbidden := require_project_access(None, output.batch.ci_commit.project_id, 'runs.ingest'):
    return forbidden
  # run.log_artifact() in batches the server started: their own runs only
  if refused := output_batch_token_limits(output, what="list the files of this run again"):
    return refused
  # Uploaded runs sent their manifest, with hashes: it stays as they sent it.
  # Pending runs save theirs when they end, maybe while we list their files. We may not see it yet, or not know yet
  # that they ended (NFS caches, older web apps ask for this as soon as a manifest is missing): saving ours would
  # replace it with one without hashes, and nothing in the run's log would say so
  if (output.data or {}).get('uploads_files') or output.is_pending or output.is_running or saved_manifest(output) is None:
    return get_output_manifest(output_id)
  try:
    return jsonify(output.update_manifest(compute_hashes=False))
  except UnsafePathError as e:
    return jsonify({"error": f"{e}"}), 400


INVALID_PUBLIC_ID = ("public_id must be 16 characters of a-z and 2-7, not only digits, and not another run's. "
                     "Send the run without it: the server chooses one.")


def invalid_public_id():
  """The one answer to a public id we don't take, whatever the reason: it says nothing about other runs"""
  return jsonify({"error": INVALID_PUBLIC_ID, "reason": Reason.INVALID_PUBLIC_ID}), 400


def is_public_id_conflict(error: IntegrityError) -> bool:
  """Whether the database refused a row because another has its public id (ix_outputs_public_id)"""
  constraint = getattr(getattr(error.orig, 'diag', None), 'constraint_name', None)
  return 'public_id' in str(constraint or error.orig)


def uploads_refusal(project_id):
  """None, or the 400 for a run that will send its files when we don't take those of its project"""
  if not uploads.enabled(str(project_id or '')):
    return jsonify({"error": uploads.disabled_message(), "reason": Reason.UPLOADS_DISABLED}), 400
  if not uploads.supports_project(str(project_id)):
    return jsonify({"error": f"Projects with a folder named \"{uploads.RUNS_FOLDER}\" can't upload their files.", "reason": Reason.UPLOADS_UNSUPPORTED_PROJECT}), 400
  return None


def folders_it_says(data):
  """
  Where a run that doesn't send its files says they are, and its commit's artifacts: (output_directory, artifacts_commit,
  None), each None when it doesn't say. Or (None, None, the 400) when it's a folder we don't take.
  """
  # Servers without a storage shared with runs (storage.shared_folders): a run that says where it saved its files
  # would show none. `qa` says where they are even when it uploads them: then we choose, as always.
  if data.get('output_directory') and not shared_folders():
    return None, None, (jsonify({"error": NO_SHARED_FOLDERS, "reason": Reason.NO_SHARED_STORAGE}), 400)

  # The server will write, delete and run code in those folders
  output_directory = data.get('output_directory')
  # prefix_output_dir for backward-compatibility
  artifacts_commit = data.get('artifacts_commit', data.get('commit_ci_dir'))
  if not artifacts_commit or not artifacts_commit.startswith('/'): # or "some-protocol://"
    artifacts_commit = None # just ignore...
  try:
    if output_directory:
      check_storage_path(output_directory)
    if artifacts_commit:
      check_storage_path(artifacts_commit)
  except UnsafePathError as e:
    return None, None, (jsonify({"error": f"{e}"}), 400)
  # the folders of uploaded runs are the server's to choose: no client says its results (or artifacts) are there, or
  # above them, else deleting its run would delete them
  for folder in (output_directory, artifacts_commit):
    if folder and uploads.overlaps_uploads(folder, project_ids=all_project_ids):
      return None, None, (jsonify({"error": f"{folder} is where the server saves the files runs send it: results can't be saved there directly.", "reason": Reason.UPLOADS_FOLDER}), 400)
  return output_directory, artifacts_commit, None


# How often the dates of the latest results of a project, a commit and a batch are written: a crude debouncing, to avoid
# keeping locks on the tables too long
LATEST_OUTPUT_EVERY = datetime.timedelta(seconds=5)


def note_latest_output(ci_commit, now) -> None:
  """Updates the last_output times of the commit and its project"""
  # the column may be read back as timezone-aware (e.g. on fresh databases
  # created from the model's DateTime(timezone=True), unlike legacy
  # alembic-migrated databases), while `now` is naive: normalize before
  # subtracting to avoid TypeError
  def _naive(dt):
    return dt.replace(tzinfo=None) if dt is not None else dt
  if not ci_commit.project.latest_output_datetime or now - _naive(ci_commit.project.latest_output_datetime) > LATEST_OUTPUT_EVERY:
      ci_commit.project.latest_output_datetime = now
  if not ci_commit.latest_output_datetime or now - _naive(ci_commit.latest_output_datetime) > LATEST_OUTPUT_EVERY:
      ci_commit.latest_output_datetime = now


def update_input(test_input, metadata) -> bool:
  """What a run says of its input, by running on it. Whether something changed: the Inputs page's facets then do too"""
  # A run on it: its file is back (the Inputs page hid it, backend/inputs/files.py). A write only when it was marked
  file_back = test_input.file_missing_since is not None
  if file_back:
    test_input.file_missing_since = None
  # Runs send their input's metadata every time: written only when it changes (else a write, and a dead row, per run)
  metadata_changed = bool(metadata) and (test_input.data or {}).get('metadata') != metadata
  if metadata_changed:
    test_input.data['metadata'] = metadata
    flag_modified(test_input, "data")
    # it may say when the input was recorded (backend/inputs/dates.py)
    test_input.dates_checked_at = None
  return metadata_changed or file_back


def run_refusal(output, data, project_id: str, submitted_by, sender, from_batch: bool, is_new: bool):
  """
  None, or why a run (`output`, not saved yet if `is_new`) can't be what `data` says, once we know which run it is. Changes
  nothing: the caller undoes the transaction. `sender`: the user who sends it, verified, for the limits.
  `from_batch`: is_batch_request().
  """
  # a redo's token only changes the runs it does again
  if from_batch and not tokens.run_allowed(g.actor.token, output):
    return batch_token_refused("send the results of runs it doesn't do again")
  # the run is found by what anyone can say about it: without a token, no one replaces a run that sent its files
  if not submitted_by and (output.data or {}).get('uploads_files'):
    return jsonify({"error": "This run's files were sent to the server with a token: send it with a token too.", "reason": "ingest_token_required"}), 403
  requested_public_id = data.get('public_id')
  # `qa sync` sends a run that ended a while ago: an attempt that started since is what people want to see
  if newer := newer_attempt(output, data.get('sent_later'), requested_public_id):
    return jsonify({"error": f"A newer attempt of this run started on {newer:%Y-%m-%d at %H:%M} UTC: QA-Board keeps its results.", "reason": Reason.NEWER_ATTEMPT}), 409
  # the most runs the server, the person who sends it and the project create, when admins set them (backend/limits.py)
  if is_new and (refused := limits.new_run_refusal(project_id, sender)):
    return refused
  if requested_public_id is not None and output.public_id != requested_public_id:
    # it's free, or this run's: the unique index checks again when we save (new_output_webhook)
    with db_session.no_autoflush:
      taken = Output.query.with_entities(Output.id).filter(Output.public_id == requested_public_id).first()
    if taken is not None:
      return invalid_public_id()
  return None


def input_path_of(data):
  return data.get('rel_input_path', data.get('input_path'))


def folder_to_send_to(output, data, ci_commit, platform: str, configurations, submitted_by):
  """
  Where the files of a run that sends them go: (its folder, its URL in the project's bucket or None, None), or
  (None, None, the answer) when it can't have one. When the run starts, empties them.
  """
  starts = bool(data.get('is_running') and not data.get('keep_previous'))
  current = output.output_dir_override if (output.data or {}).get('uploads_files') else None
  if current and not starts and uploads.is_run_dir(locations.local_path(current), ci_commit.project_id):
    # a run that goes on or ends stays where it sent its files, even if the project's new runs now go elsewhere
    return current, output.storage_url, None
  try:
    upload_dir = uploads.run_dir(ci_commit.project_id, ci_commit.hexsha, data['batch_label'], platform, configurations, data['extra_parameters'], input_path_of(data), database=data['database'])
  except uploads.UploadError as e:
    return None, None, (jsonify({"error": str(e), "reason": e.reason}), e.status)
  # the run stores its location in full: a URL when it's in a storage location, e.g. s3://... (backend/locations.py)
  output_directory = locations.location_of(upload_dir)
  # The run starts: what its previous attempt uploaded goes, like `qa run` cleans the folder it starts in.
  # Not when `qa batch` only says the run is pending, nor for runs that continue (--keep-previous, resume=True)
  storage_url = bucket_url_for(ci_commit.project_id, upload_dir)
  if starts:
    empty_for_new_attempt(output, ci_commit.project_id, upload_dir, storage_url, (submitted_by or {}).get('user_name'))
  return output_directory, storage_url, None


def set_run_data(output, data, submitted_by, uploads_files: bool) -> None:
  """What the run says of itself (`output.data`), and what we know of who sends it"""
  if not output.data:
    output.data = {}
  if "data" in data: # e.g. storage, job_options, batch name
    update_run_data(output, data['data'])
    # The `qa batch` command that started the run: the first one when they are nested, e.g. in pipelines.
    # Older clients only send the command of their own `qa batch`. Used to know when batches end (backend/notifications/)
    job_options = data['data'].get('job_options') if isinstance(data['data'].get('job_options'), dict) else {}
    root_command_id = data['data'].get('root_command_id') or job_options.get('command_id')
    if root_command_id:
      output.data['root_command_id'] = str(root_command_id)
    flag_modified(output, "data")
  if data.get('is_pending') or data.get('is_running'):
    # what an earlier attempt, or its earlier end, couldn't send: we'll know once it ends
    output.data.pop('files_missing', None)
  output.data["user"] = data['user']
  # the changes below are in place: tell SQLAlchemy, also when the client sent no `data`
  flag_modified(output, "data")
  # who really sent it, `user` is who it claims to be
  if submitted_by:
    output.data["submitted_by"] = submitted_by
  else:
    output.data.pop("submitted_by", None)
  # only runs that asked for it, with a token, send us files (upload_output_file)
  if uploads_files:
    output.data["uploads_files"] = True
  else:
    output.data.pop("uploads_files", None)
  # we can only trust CI outputs to run on the exact code from the commit
  output.data["ci"] = data['job_type'] == 'ci'


def set_run_status(output, data, now) -> None:
  """Whether the run is pending, running or ended, and since when"""
  # A run the server ended (stuck, silent, its batch stopped) that reports anyway: what it says replaces the server's guess
  ended_by_server = not output.is_pending and 'failed_reason' in output.data
  output.set_status(data.get('is_pending', False), data.get('is_running', False))
  output.data.pop('failed_reason', None)
  if sent_later := sent_later_of(data.get('sent_later')):
    output.data[SENT_LATER] = sent_later
  elif output.is_pending:
    output.data.pop(SENT_LATER, None)
  if ended_by_server and not output.is_pending:
    # it ends now, not when the server gave up on it: Activity's durations
    output.finished_at = now
  # runs that report at least every few minutes while they run: failed if they stay silent
  heartbeats.started(output, data)


def set_run_results(output, data, sent_data: dict) -> None:
  """Its metrics, whether it failed and why. `sent_data`: what the run says of itself (data['data'])"""
  # A run that starts again (redo, qa batch...) is not failed anymore, until it says so when it ends.
  # Else re-runs of failed runs show as failed (and count as failed) while they are pending or running.
  if output.is_pending:
    output.is_failed = False
  # We save the output's metrics
  else:
    metrics = data.get('metrics') or {}
    # the metrics scripts added to a previous run of this test stay, unless the run now computes them
    output.metrics = with_added_metrics(output, metrics, current_data(output))
    # False when the metrics don't say: batches count NULL as neither valid nor failed
    output.is_failed = bool(data.get('is_failed', False) or metrics.get('is_failed'))
  # why the run says it was stopped (qaboard/stopped.py), shown on its card: only what this end says
  # ...the error it failed with, in a line, and its metrics that ended NaN or infinite: {name: since which step}
  # (qaboard/active_run.py, qa.py)
  for key in ('stopped', 'error', 'not_finite'):
    output.data.pop(key, None)
  error, not_finite = sent_data.get('error'), sent_data.get('not_finite')
  if output.is_failed and isinstance(error, str) and error.strip():
    output.data['error'] = error.strip()[:MAX_STOPPED_TEXT]
  if isinstance(not_finite, dict) and not_finite:
    output.data['not_finite'] = {str(name)[:MAX_KEY_LENGTH]: step for name, step in list(not_finite.items())[:100]
                                 if isinstance(step, int) and not isinstance(step, bool)}
  why = sent_data.get('stopped')
  if output.is_failed and isinstance(why, str) and why.strip():
    output.data['stopped'] = why.strip()[:MAX_STOPPED_TEXT]


def after_saved(output, ci_commit, hexsha: str, data, input_changed: bool) -> None:
  """What follows once the run is saved, in transactions of their own"""
  if input_changed:
    # the Inputs page's cached facets (input_catalog.facets_version), those of every project: they share inputs
    input_metadata_changed_in(ci_commit.project_id)
  # Runs started from code (qaboard.start_run()): their batch says so, and their project gets the Runs page
  if isinstance(data.get('data'), dict) and data['data'].get('sdk'):
    batch = output.batch
    try:
      mark_runs_from_code(db_session, batch.id, ci_commit.project_id)
    except Exception as e:
      db_session.rollback()
      logger.warning("Could not mark the batch %s as having runs from code: %s", batch.id, e)
  if not output.is_pending:
    # maybe the batch's last run: users may want to know
    on_run_ended(db_session, output.data.get('root_command_id'))
    # and its token soon no longer needed (tokens.mint_for_batch)
    end_batch_token(db_session, output.data.get('root_command_id'))
  # The metrics the run's code declared, e.g. qaboard.Metric(12.3, suffix="ms")
  if data.get('metrics_definitions'):
    try:
      save_metrics_definitions(db_session, ci_commit, data, trust_branch=not is_batch_request())
    except Exception as e:
      db_session.rollback()
      logger.warning("Could not save the metrics definitions of a run of %s: %s", hexsha, e)


@app.route('/api/v1/output', methods=['POST'])
@app.route('/api/v1/output/', methods=['POST'])
def new_output_webhook():
  """Updates the database when we get new results."""
  # PostgreSQL's JSON has no NaN nor infinities: null, like `qa` sends
  data = json_ready(request.get_json())
  try:
    return save_output(data)
  except IntegrityError as e:
    # a request for the same run, with the same public id, created it meanwhile (e.g. a retry after a timeout):
    # we find it now, by what it ran on, and update it. Another run with this id: refused, like any id we don't take
    if not (isinstance(data, dict) and data.get('public_id') is not None and is_public_id_conflict(e)):
      raise
    db_session.rollback()
    return save_output(data)


# what a run can't be saved without, with its `configurations` (`configuration` from older clients)
RUN_FIELDS = ('user', 'job_type', 'batch_label', 'platform', 'database', 'extra_parameters')


def save_output(data):
  """new_output_webhook. Raises IntegrityError when another request just gave the run's public id to a run"""
  if not isinstance(data, dict):
    return jsonify({"error": "results are sent as a JSON object"}), 400
  # git_commit_sha for backward-compatibility
  hexsha = data.get('commit_sha') or data.get('git_commit_sha')
  if not hexsha:
    return jsonify({"error": "the commit (commit_sha) was not provided"}), 400
  # The run's public id, chosen by the client (qaboard/public_ids.py), so that it knows the run's link before we
  # answer. New runs take it; a run we know keeps its own (docs/design/public-ids.md). Older clients send none: we choose
  requested_public_id = data.get('public_id')
  if requested_public_id is not None and not is_public_id(requested_public_id):
    return invalid_public_id()

  # Runs without a storage shared with us send their files after this request: we choose their folder (backend/uploads.py)
  uploads_files = data.get('storage') == 'upload'
  if uploads_files:
    if refused := uploads_refusal(data.get('project')):
      return refused
    output_directory = artifacts_commit = None
  else:
    output_directory, artifacts_commit, refused = folders_it_says(data)
    if refused:
      return refused

  if error := invalid_project(data.get('project')):
    return error
  # files are always sent with a token, whatever ingest.auth says: say it when the run starts, not at its first file
  submitted_by, error = ingest_access(data.get('project'), require_token=uploads_files)
  if error:
    return error
  if refused := batch_token_limits(data.get('project'), hexsha, data.get('batch_label')):
    return refused
  # its commit exists, and stays as it is: where its artifacts are, its config, the project's...
  from_batch = is_batch_request()
  # on a shared storage, its runs stay in the folder the server gave the batch: the server deletes their folders with them
  if from_batch and not tokens.output_dir_allowed(g.actor.token, output_directory):
    return batch_token_refused(f"save runs outside of the folder of its batch ({output_directory})")

  # before anything is saved
  missing = [field for field in RUN_FIELDS if field not in data]
  if 'configuration' not in data and data.get('configurations') is None:
    missing.append('configurations')
  if missing:
    return jsonify({"error": f"The run needs {', '.join(f'`{field}`' for field in missing)}: not provided"}), 400

  # We get a handle on the Commit object related to our new output
  try:
    ci_commit = CiCommit.get_or_create(
      session=db_session,
      hexsha=hexsha,
      project_id=data['project'],
      data=data,
      existing_only=from_batch,
    )
  except Exception as e:
    return jsonify({"error": f"Could not find your commit ({hexsha}). {e}"}), 404

  now = clock.utcnow()
  note_latest_output(ci_commit, now)

  # We make sure the Test on which we ran exists in the database 
  test_input_path = input_path_of(data)
  if not test_input_path:
    return jsonify({"error": "the input path was not provided"}), 400
  test_input = TestInput.get_or_create(
    db_session,
    path=test_input_path,
    database=data['database'],
    autocommit=True,
    scope=input_scopes.scope_of(ci_commit.project_id, data['database']),
  )
  input_changed = update_input(test_input, data.get('input_metadata'))

  # We save the basic information about our result
  batch = ci_commit.get_or_create_batch(data['batch_label'])
  if not batch.data:
    batch.data = {}
  batch.data.update({"type": data['job_type']})

  platform = data['platform']
  # for backward-compat with old clients
  if platform == 'lsf':
    platform = 'linux'

  configurations = deserialize_config(data['configuration']) if 'configuration' in data else data['configurations']
  output = Output.get_or_create(db_session,
                                         batch=batch,
                                         platform=platform,
                                         configurations=configurations,
                                         extra_parameters=data['extra_parameters'],
                                         test_input=test_input,
                                        )
  # not saved yet: a new run of the input (input_projects counts them)
  is_new_output = getattr(output, "id", None) is None
  # who sends it, verified (never data['user']). Batch tokens are the person's who started the batch
  sender = getattr(g.get('actor'), 'user', None) if submitted_by else None
  # before anything changes: a run that starts empties its folder
  if refused := run_refusal(output, data, ci_commit.project_id, submitted_by, sender, from_batch=from_batch, is_new=is_new_output):
    db_session.rollback()
    return refused
  # before the run takes the public id it's sent with: having it already is how we know the attempt
  same_attempt = is_same_attempt(output, data.get('sent_later'), requested_public_id)
  # runs created before public ids have none until the public_ids job: they take the client's
  if requested_public_id is not None and (is_new_output or output.public_id is None):
    output.public_id = requested_public_id
  output.output_type = data.get('input_type', '')
  # where the files the server doesn't keep go: the project's bucket, if it connected one (backend/buckets.py)
  storage_url = None
  if uploads_files:
    output_directory, storage_url, refused = folder_to_send_to(output, data, ci_commit, platform, configurations, submitted_by)
    if refused:
      db_session.rollback()
      return refused
  # A run that is done again, in a new directory or in place: we remember the attempt it replaces
  record_attempt(output, output_directory, is_pending=bool(data.get('is_pending') or data.get('is_running')), same_attempt=same_attempt)

  set_run_data(output, data, submitted_by, uploads_files)
  # where it comes from, and the batch's if it's new (backend/origins.py)
  sent_data = value if isinstance(value := data.get('data'), dict) else {}
  sent_job_options = value if isinstance(value := sent_data.get('job_options'), dict) else {}
  origin = run_origin(data, batch.data, submitted_by, [sent_data.get('root_command_id'), sent_job_options.get('command_id')])
  output.data["origin"] = origin
  claim_batch(batch, origin, run_user(data, submitted_by), (submitted_by or {}).get('user_id'))
  if not isinstance(batch.latest_output_datetime, datetime.datetime) or now - batch.latest_output_datetime > LATEST_OUTPUT_EVERY:
    batch.latest_output_datetime = now
  if data.get('batch'):
    output.data["batch"] = data["batch"]
  if output.deleted:
    output.deleted = False

  if not from_batch:
    ci_commit.commit_dir_override = artifacts_commit
  output.output_dir_override = output_directory
  output.storage_url = storage_url

  set_run_status(output, data, now)
  set_run_results(output, data, sent_data)
  # and whether it misses its targets, by the definitions it comes with: they're saved below
  save_missed(output, batch, ci_commit, declared=data.get('metrics_definitions'))

  # what the run has in its bucket (data.storage_bucket) is measured by the jobs worker once the files the server
  # kept moved there (backend/bucket_moves.py), not here: a listing of the bucket would hold up the request
  db_session.add(ci_commit)
  db_session.add(output)
  # Which projects used the input, for their Inputs tab, saved with the run: in a savepoint, it never fails the run.
  # Only new runs: the updates of a run (pending, running, done) don't count again.
  if is_new_output:
    record_run_in_savepoint(db_session, test_input.id, ci_commit.project_id, new_output=True)
    # counted for its person in this transaction, last: their counter's row stays locked until the commit
    if refused := limits.count_new_run(sender):
      db_session.rollback()
      return refused
  # keeps what we loaded: reading the run, its batch, commit and project again to answer costs 4 queries. What follows
  # and changes them reads them again first, locked (save_metrics_definitions), or is SQL (mark_runs_from_code)
  end_transaction(db_session)
  after_saved(output, ci_commit, hexsha, data, input_changed)
  # the most the run may record of its local changes: runs in a storage shared with us don't write more
  answer = {**output.to_dict(), "local_changes_level": local_changes.level()}
  # a run that starts on an input whose file we don't read: its side sends a preview (backend/inputs/previews.py)
  if data.get('is_running') and input_previews.wanted(ci_commit.project_id, test_input):
    answer["input_preview"] = {"input_id": test_input.id}
  # it ended, all its files are here: `qa` says when a storage quota is nearly full
  if not output.is_pending and (quota := storage_quota(output, ci_commit.project_id, (submitted_by or {}).get('user_name'))):
    answer["storage_quota"] = quota
  return jsonify(answer)




