import logging
import re
from pathlib import Path

from flask import request, jsonify, g
from sqlalchemy.orm.attributes import flag_modified

from backend.flask_app import app
from backend.database import db_session
from ..models import CiCommit, Batch
from .. import deleted_batches
from ..storage import check_storage_path, UnsafePathError, shared_folders
from .. import uploads
from ..tokens import batch_token_for
from qaboard.conventions import Reason
from ..redo import redo_response
from ..origins import run_origin, run_user, claim_batch, clean_run_context
from ..notifications.batches import request_batch_notification, notify_failure
from .export_to_folder import filter_outputs
from ..access import invalid_project
from .auth import login_required, require_project_access, ingest_access, hidden_refusal
from sqlalchemy.orm.exc import NoResultFound
from ..public_ids import parse_ref, ref_filter
from ..milestone_numbers import link_ref
from ..actor import batch_token_limits, is_batch_request
from ..audit import audit, capped

logger = logging.getLogger(__name__)


def refresh_soon(batch_ids):
  """The storage usage of these batches changed (backend/storage_usage.py). It never fails the change itself."""
  try:
    from ..storage_usage import refresh_soon
  except Exception as e:  # e.g. the unit tests, without a database
    logger.warning("Could not update the storage usage: %s", e)
    return
  refresh_soon(batch_ids)


# Keys of batch.data that only the server writes: clients (POST /api/v1/batch, unauthenticated) can't send them in `data`
SERVER_OWNED_BATCH_DATA = ('submitted_by', 'run_context', 'submissions', 'commands', 'stopped_commands', 'best_iter')


def find_batch(batch_id):
  """(the batch, None), or (None, a 404 response). `batch_id`: its integer or public id (backend/public_ids.py)"""
  # ids come from JSON bodies too: anything but an integer or a public id would fail in the SQL query
  condition = ref_filter(Batch, batch_id)
  try:
    batch = Batch.query.filter(condition).one() if condition is not None else None
  except NoResultFound:
    batch = None
  # who can't see its project gets the same answer as for batches that don't exist
  if batch is not None and not (refused := hidden_refusal(batch.ci_commit.project_id, batch_not_found(batch_id))):
    return batch, None
  if batch is not None:
    return None, refused
  return None, batch_not_found(batch_id)


def batch_not_found(batch_id):
  return jsonify({"error": f"There is no batch {batch_id}, or you can't see it.", "reason": "not_found"}), 404


@app.route('/api/v1/batch', methods=['POST'])
@app.route('/api/v1/batch/', methods=['POST'])
def update_batch():
  data = request.get_json()
  # prefix_output_dir for backward-compatibility
  batch_dir = data.get("batch_dir", data.get("prefix_output_dir"))
  if batch_dir and not shared_folders():
    # no storage shared with runs (storage.shared_folders): clients don't say where folders are
    batch_dir = None
  if batch_dir:
    # The server will write, delete and run code in this folder
    try:
      check_storage_path(batch_dir)
    except UnsafePathError as e:
      return jsonify({"error": f"{e}"}), 400
  batch_data = data.get('data') or {}
  if not isinstance(batch_data, dict):
    return jsonify({"error": "`data` must be an object"}), 400
  if not isinstance(data.get('batch_label'), str) or not data['batch_label']:
    return jsonify({"error": "`batch_label` is required"}), 400
  # Only the server writes these: who really sent results, the batches users started from QA-Board (Batch.stop deletes
  # their Kubernetes jobs), and the commands (with `command`, below: they're merged, never replaced)
  batch_data = {k: v for k, v in batch_data.items() if k not in SERVER_OWNED_BATCH_DATA}
  if error := invalid_project(data.get('project')):
    return error
  submitted_by, error = ingest_access(data.get('project'))
  if error:
    return error
  if refused := batch_token_limits(data.get('project'), data.get('commit_sha') or data.get('git_commit_sha'), data['batch_label'], what="change this batch"):
    return refused
  if batch_data.get('optimization'):
    iteration = batch_data.get('iteration')
    if not isinstance(iteration, int):
      return jsonify({"error": "optimization: `iteration` must be an integer"}), 400
    expected_label = f"{data['batch_label']}|iter{iteration}"
    if batch_data.get('is_best_iter') and batch_data.get('iteration_label') != expected_label:
      return jsonify({"error": f"optimization: `iteration_label` must be {expected_label}"}), 400

  # git_commit_sha for backward-compatibility
  hexsha = data.get('commit_sha') or data.get('git_commit_sha')
  try:
    ci_commit = CiCommit.get_or_create(
      session=db_session,
      hexsha=hexsha,
      project_id=request.json['project'],
      data=data,
      # batch tokens: their commit exists, and stays as it is
      existing_only=is_batch_request(),
    )
  except Exception as e:
    # usually a commit we don't know, and whose git repository we can't read
    db_session.rollback()
    return jsonify({"error": f"({data.get('project')}): There is an issue with your commit id ({hexsha}): {e}"}), 404

  batch = ci_commit.get_or_create_batch(data['batch_label'])
  batch.batch_dir_override = batch_dir

  # Clients can store any metadata in each batch.
  # Currently it's used by `qa optimize` to store info on iterations
  if not batch.data:
    batch.data = {}

  for attr in ("qaboard_config", "qaboard_metrics"):
    if attr in data:
      attr_backward_compat = attr.replace("qaboard", "qatools")
      # the first time we see a commit's data, we'll save it
      # we used to do it when receiving hooks from source control,
      # but it led to huge growth of the ci_commits table in a monorepo
      # with 100s of subprojects each full of config data
      if attr_backward_compat not in ci_commit.data and not is_batch_request():
        ci_commit.data[attr_backward_compat] = data[attr]
        flag_modified(ci_commit, "data")
        db_session.add(ci_commit)
        db_session.commit()
      # And each batch can have changes vs its commit's config and metrics.
      # The use case is usually working locally with `qa --share` and
      # seeing updated visualizations and metrics.
      if ci_commit.data.get(attr_backward_compat) != data[attr]:
        batch.data[attr_backward_compat] = data[attr]
        flag_modified(batch, "data")
      elif attr_backward_compat in batch.data:
        # back to the commit's
        del batch.data[attr_backward_compat]
        flag_modified(batch, "data")

  batch.data = {**batch.data, **batch_data}
  # the latest sender, if verified: a batch can have runs from many people
  if submitted_by:
    batch.data["submitted_by"] = submitted_by
  else:
    batch.data.pop("submitted_by", None)

  # Save info on each "qa batch" command in the batch, mainly to list them in logs
  command = request.json.get('command')
  # where it comes from, if it's new (backend/origins.py)
  command_ids = list(command) if isinstance(command, dict) else []
  origin = run_origin(data, batch.data, submitted_by, command_ids)
  claim_batch(batch, origin, run_user(data, submitted_by), (submitted_by or {}).get('user_id'))
  # links to the CI pipeline
  run_context = clean_run_context(data.get('run_context'))
  if origin == 'ci' and len(run_context) > 1:
    batch.data["run_context"] = run_context
    flag_modified(batch, "data")
  if isinstance(command, dict) and command:
    batch.data["commands"] = merge_commands(batch.data.get('commands', {}), command)
    flag_modified(batch, "data")

  # It's a `qa optimize` experiment. Like all ingest, this call is unauthenticated (the CLI rarely has a token),
  # so it may only replace the optimization's own results: the best iteration's runs, moved into this batch by
  # earlier calls, and the iteration batches named "<label>|iter<N>". Never other runs.
  if batch_data.get('optimization'):
    optim_prefix = f"{data['batch_label']}|iter"
    iteration = batch_data['iteration']
    if batch_data.get('is_best_iter'):
      iteration_label = batch_data['iteration_label']
      batch.data['best_iter'] = iteration
      flag_modified(batch, "data")
      # we will save the outputs from the best iteration in the batch,
      # so first we need to remove any previous best results
      if not batch_data.get("keep_all_best_iters"):
        for o in list(batch.outputs):
          if o.output_type != 'optim_iteration' and (o.data or {}).get('optimization_best'):
            logger.debug("Deleting the previous best run %s", o)
            o.delete(soft=False)
            db_session.delete(o)
      db_session.add(batch)
      db_session.commit()

      # Move results from the best iteration in this batch
      best_batch = ci_commit.get_or_create_batch(iteration_label)
      # (a copy: moving a run takes it out of the list we go through, which skipped every other one)
      for o in list(best_batch.outputs):
        o.batch = batch
        o.data = {**(o.data or {}), 'optimization_best': iteration_label}
        db_session.add(o)
      db_session.commit()

    # delete past iterations (we can have "future iters when running in parallel")
    # results from the best iter are already in the "main" batch
    for b in ci_commit.batches:
      match = re.fullmatch(re.escape(optim_prefix) + r"(\d+)", b.label)
      if match and int(match.group(1)) <= iteration:
        logger.info("Deleting the tuning iteration %s of %s", match.group(1), b)
        b.delete(db_session)
        db_session.delete(b)

  db_session.add(batch)
  db_session.commit()
  response = {"status": "OK", "id": batch.id, "public_id": batch.public_id}
  notification = failure_notification(data, command, ci_commit, batch, submitted_by) or cli_notification(data, command, ci_commit, batch, submitted_by)
  if notification:
    response["notification"] = notification
  return jsonify(response)


def merge_commands(commands, command):
  """
  What we know of each `qa batch` command: what it sends again is merged with what it sent, e.g. when it fails
  (`failed`, qaboard/disk_full.py) after it said how it started
  """
  merged = dict(commands or {})
  for command_id, command_data in command.items():
    previous = merged.get(command_id)
    merged[command_id] = {**previous, **command_data} if isinstance(previous, dict) and isinstance(command_data, dict) else command_data
  return merged


# Why `qa batch` says it can't go on (qaboard/disk_full.py), and how much of what it says we keep
FAILURE_REASONS = ('disk_full',)
MAX_FAILURE_TEXT = 500


def clean_failure(failed):
  """The `failed` of a command, as we store and email it, or None if it isn't one we know"""
  if not isinstance(failed, dict) or failed.get('reason') not in FAILURE_REASONS:
    return None
  return {
    "reason": failed['reason'],
    **{key: str(failed[key])[:MAX_FAILURE_TEXT] for key in ('errno', 'error', 'path', 'at') if isinstance(failed.get(key), (str, int)) and failed.get(key) != ''},
  }


def notified_user(data, command_data, submitted_by):
  """The user name `qa batch`'s emails are for: who sent the request, when we know it. Else who it says it is, or None"""
  if submitted_by:
    return submitted_by.get('user_name')
  user_name = command_data.get('user') or data.get('user')
  return user_name if isinstance(user_name, str) and user_name else None


def notified(notification, user_name, submitted_by):
  """What `qa batch` tells users: their address, or only the user name they gave when we don't know who asks"""
  own = submitted_by and notification.user_name == user_name
  return {"channel": "email", "recipient": notification.recipient if own else user_name}


def failure_notification(data, command, ci_commit, batch, submitted_by=None):
  """
  `qa batch` says it can't go on, e.g. it ran out of disk space where nobody watched it: who started it gets an email
  now (notifications/batches.py notify_failure), once. Returns what the CLI is told, like cli_notification, or None.
  """
  for command_id, command_data in (command or {}).items():
    if not isinstance(command_data, dict) or 'failed' not in command_data:
      continue
    failure = clean_failure(command_data['failed'])
    if failure is None:
      return {"error": "QA-Board doesn't know this failure."}
    # stored with the command as we keep it, not as it was sent
    batch.data["commands"][command_id]["failed"] = failure
    flag_modified(batch, "data")
    db_session.add(batch)
    db_session.commit()
    notify = command_data.get('notify')
    if not isinstance(notify, dict) or notify.get('channel') != 'email':
      return None
    if data.get('job_type') == 'ci':
      return {"error": "QA-Board doesn't send emails for CI runs."}
    # We only ever email the user's own address, or the one the batch had asked for
    user_name = notified_user(data, command_data, submitted_by)
    if not user_name:
      return {"error": "qa batch didn't say who you are."}
    try:
      notification, error = notify_failure(db_session, str(command_id), ci_commit, batch, user_name, failure, data={
        "source": "cli",
        "label": data['batch_label'],
        "platform": data.get('platform'),
      })
    except Exception as e:
      # the failure is saved with the batch: the email is a bonus
      logger.warning("Could not email about the failure of %s: %s: %s", command_id, type(e).__name__, e)
      db_session.rollback()
      return {"error": "QA-Board could not send the email."}
    if error:
      return {"error": error}
    return notified(notification, user_name, submitted_by)
  return None


def cli_notification(data, command, ci_commit, batch, submitted_by=None):
  """
  `qa batch` asks for an email when its runs end, unless users turned it off with QA_NOTIFY=none.
  Returns what the CLI tells users: {"channel", "recipient"} or {"error"}, or None if nothing was asked.
  """
  for command_id, command_data in (command or {}).items():
    notify = command_data.get('notify') if isinstance(command_data, dict) else None
    # (failures are failure_notification's)
    if not isinstance(notify, dict) or notify.get('channel') != 'email' or 'failed' in command_data:
      continue
    # `qa batch` doesn't ask in CI, we double-check (runs started from QA-Board are notified by QA-Board itself)
    if data.get('job_type') == 'ci':
      return {"error": "QA-Board doesn't send emails for CI runs."}
    # We only ever email the user's own address (their account's, or user@domain)
    user_name = notified_user(data, command_data, submitted_by)
    if not user_name:
      return {"error": "qa batch didn't say who you are."}
    notification, error = request_batch_notification(db_session, str(command_id), ci_commit, batch, user_name, data={
      "source": "cli",
      "label": data['batch_label'],
      "selected_group": ' '.join(str(b) for b in notify.get('batches') or []) or None,
      "platform": data.get('platform'),
    })
    if error:
      return {"error": error}
    return notified(notification, user_name, submitted_by)
  return None



@app.route('/api/v1/batch/stop', methods=['POST'])
@app.route('/api/v1/batch/stop/', methods=['POST'])
@login_required
def stop_batch():
  data = request.get_json()
  batch, not_found = find_batch(data.get('id'))
  if not_found:
    return not_found
  if forbidden := require_project_access(g.user, batch.ci_commit.project_id):
    return forbidden
  batch_id, label, project_id, hexsha = batch.id, batch.label, batch.ci_commit.project_id, batch.ci_commit.hexsha
  try:
    status = batch.stop(db_session)
  except Exception as e:
    # some of its jobs may be stopped already (stop() commits as it goes): recorded, then the error is raised
    db_session.rollback()
    audit('batch.stop', 'batch', batch_id, label, project_id=project_id, meta={"commit": hexsha, "status": "error", "error": capped(str(e))})
    db_session.commit()
    raise
  # also when it failed: some of its jobs may be stopped
  audit('batch.stop', 'batch', batch_id, label, project_id=project_id, meta={
    "commit": hexsha, "status": "failed" if "error" in status else "stopped", **capped(status, items=20),
  })
  db_session.commit()
  return jsonify(status), 200 if not "error" in status else 500

@app.route('/api/v1/batch/submissions/<command_id>/log', methods=['PUT'])
def append_submission_log(command_id):
  """
  Appends the request's body to the log of a `qa batch` QA-Board started (log.txt in its folder), for drivers that
  don't see the server's storage: Kubernetes pods of projects without a shared storage (`qa send-batch-log`).
  `?offset=<size>`: the log's current size, else 409 with its `size`. Only with the batch's own token
  (tokens.mint_for_batch): it says which folder.
  """
  if refused := uploads.unchecked_by_proxy(request.environ):
    return jsonify({"error": str(refused), "reason": refused.reason}), refused.status
  token = batch_token_for(g.get('actor'), command_id)
  if token is None:
    return jsonify({"error": "Only the batch's own token can send its log.", "reason": Reason.BATCH_TOKEN_REQUIRED}), 403
  # still allowed to send the project's results
  _, error = ingest_access(token.projects[0], require_token=True)
  if error:
    return error
  try:
    offset = int(request.args['offset'])
  except (KeyError, ValueError):
    return jsonify({"error": "?offset= is the log's current size, in bytes"}), 400
  if request.content_length is None:
    return jsonify({"error": "Send the size of what you add (Content-Length): chunked uploads aren't supported."}), 411
  log_dir = Path(token.data['log_dir'])
  try:
    check_storage_path(log_dir)
    size = uploads.save_file(log_dir, 'log.txt', request.stream, request.content_length, offset=offset)
  except UnsafePathError:
    # without the folder: it's the server's path
    return jsonify({"error": "The batch's log isn't in QA-Board's storage anymore.", "reason": Reason.INVALID_LOG_DIR}), 400
  except uploads.UploadError as e:
    return jsonify({"error": str(e), "reason": e.reason, **e.details}), e.status
  return jsonify({"size": size})


@app.route('/api/v1/batch/redo', methods=['POST'])
@app.route('/api/v1/batch/redo/', methods=['POST'])
@login_required
def redo_batch():
  """Redo the batch's runs: all of them, or only those that failed, were deleted, and/or are listed in output_ids."""
  data = request.get_json()
  batch, not_found = find_batch(data.get('id'))
  if not_found:
    return not_found
  if forbidden := require_project_access(g.user, batch.ci_commit.project_id):
    return forbidden
  only_failed = data.get('only_failed', False)
  only_deleted = data.get('only_deleted', False)
  try:
    # the web application sends the runs users see, e.g. those matching a filter
    # their integer or public ids (backend/public_ids.py)
    refs = [parse_ref(id) for id in data['output_ids']] if data.get('output_ids') is not None else None
    if refs is not None and None in refs:
      raise ValueError
    output_ids = {ref[1] for ref in refs if ref is not None} if refs is not None else None
  except (TypeError, ValueError):
    return jsonify({"error": "output_ids must be a list of run ids"}), 400
  outputs = [
    o for o in batch.outputs
    if (not only_failed or o.is_failed) and (not only_deleted or o.deleted)
    and (output_ids is None or o.id in output_ids or (o.public_id is not None and o.public_id in output_ids))
  ]
  selection = {"only_failed": bool(only_failed), "only_deleted": bool(only_deleted), "selected": output_ids is not None}
  return redo_response(batch, outputs, g.user, selection=selection)

@app.route('/api/v1/batch/rename', methods=['POST'])
@app.route('/api/v1/batch/rename/', methods=['POST'])
@login_required
def rename_batch():
  data = request.get_json()
  batch, not_found = find_batch(data.get('id'))
  if not_found:
    return not_found
  if forbidden := require_project_access(g.user, batch.ci_commit.project_id):
    return forbidden
  label = data.get('label')
  if not label or not isinstance(label, str):
    return jsonify({"error": "`label` is required"}), 400
  if any(b.label == label for b in batch.ci_commit.batches):
    return jsonify({"error": "already exists"}), 409
  # committed by rename()
  audit('batch.rename', 'batch', batch.id, label, project_id=batch.ci_commit.project_id, changes={"label": {"from": batch.label, "to": label}},
        meta={"commit": batch.ci_commit.hexsha})
  batch.rename(label=label, db_session=db_session)
  refresh_soon([batch.id])
  return jsonify({"status": "OK"})

# Check move: existing, delete if empty, filter

@app.route('/api/v1/batch/move', methods=['POST'])
@app.route('/api/v1/batch/move/', methods=['POST'])
@login_required
def move_batch():
  data = request.get_json()
  batch, not_found = find_batch(data.get('id'))
  if not_found:
    return not_found
  # The runs move to another batch of the same commit, so in the same project
  if forbidden := require_project_access(g.user, batch.ci_commit.project_id):
    return forbidden
  if not isinstance(data.get('label'), str) or not data['label']:
    return jsonify({"error": "`label` is required"}), 400
  # a copy: moving a run removes it from batch.outputs. Before we create the batch: the filter may be refused
  outputs = list(filter_outputs(data.get('filter'), batch.outputs))
  dst_batch = batch.ci_commit.get_or_create_batch(data['label'])
  moved = 0
  for o in outputs:
    o.batch = dst_batch
    db_session.add(o)
    moved += 1
  batch_id, dst_batch_id = batch.id, dst_batch.id
  source_deleted = not batch.outputs
  audit('batch.move', 'batch', batch.id, batch.label, project_id=batch.ci_commit.project_id, meta={
    "commit": batch.ci_commit.hexsha, "to": dst_batch.label, "to_batch_id": dst_batch_id, "runs": moved,
    # an empty batch is deleted: it's this event, not a batch.delete
    "source_deleted": source_deleted, **({"filter": capped(data['filter'])} if data.get('filter') else {}),
  })
  if source_deleted:
    batch.delete(session=db_session)
  db_session.commit()
  refresh_soon([batch_id, dst_batch_id])
  return jsonify({"status": "OK"})


def milestone_names(batch, user_id):
  """The milestones a batch is, to say why its runs are kept. Others' personal milestones aren't named."""
  milestones = [m for m in batch.ci_commit.project.milestones_on(batch.ci_commit.hexsha) if (m.batch or 'default') == batch.label]
  names = [f'"{m.label}"' if m.label else f"#{link_ref(m)}" for m in milestones if m.shared or m.user_id == user_id]
  others = len(milestones) - len(names)
  if others:
    names.append(f"{others} personal milestone{'s' if others > 1 else ''} of other users")
  return names


@app.route('/api/v1/batch/<ref:batch_id>', methods=['DELETE'])
@app.route('/api/v1/batch/<ref:batch_id>/', methods=['DELETE'])
@login_required
def delete_batch(batch_id):
  batch, not_found = find_batch(batch_id)
  if not_found:
    return not_found
  if forbidden := require_project_access(g.user, batch.ci_commit.project_id):
    return forbidden
  soft = request.args.get('soft') == 'true'
  only_failed = request.args.get('only_failed') == 'true'
  # Milestones keep their runs: only their files, or their failed runs, can be deleted
  if not soft and not only_failed:
    if names := milestone_names(batch, g.user.get('user_id')):
      return jsonify({"error": f"This batch is a milestone ({', '.join(names)}): its runs are kept. Delete the milestone first, or delete only the files or the failed runs."}), 403
  stop_status = batch.stop(db_session)
  if "error" in stop_status:
    logger.warning("Could not stop %s: %s", batch, stop_status['error'])
    return jsonify(stop_status), 500
  filter = request.args.get('filter')
  ci_commit = batch.ci_commit
  event = audit('batch.delete', 'batch', batch.id, batch.label, project_id=ci_commit.project_id, meta={
    "commit": ci_commit.hexsha, "soft": soft, "only_failed": only_failed, **({"filter": filter} if filter else {}),
  })
  batch_id = batch.id
  # lists still say people ran there (models/DeletedBatch.py)
  deleted = None if soft else deleted_batches.snapshot(db_session, batch)
  files_kept = batch.delete(session=db_session, soft=soft, only_failed=only_failed, filter=filter)
  if files_kept:
    event.meta = {**event.meta, "files_kept": files_kept}
  deleted_batches.record(db_session, deleted, deleted_by=g.user.get('user_name'))
  db_session.commit()
  refresh_soon([batch_id])
  if files_kept:
    return {"status": "OK", "warning": f"The files of {files_kept} run{'s' if files_kept > 1 else ''} were kept: other runs' files are in the same folder."}
  return {"status": "OK"}


