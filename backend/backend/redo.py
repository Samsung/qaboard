"""
Redo runs from QA-Board.

We start a single `qa batch --runs-file` for all the runs we redo, so that the runner settings of the batch apply
to them together, e.g. how many runs are in flight (concurrency). Like other batches started from QA-Board,
its script, the list of runs and the logs are saved in the batch directory, and users see them with the batch's logs.

Where `qa batch` runs is server_runner.redo_runner(). With QABOARD_TUNING_RUNNER=kubernetes, in a pod, like batches
started from the web app (runner_jobs.submit_driver), and we don't wait for it. With the LSF bridge, we run it there and
wait. With local or celery, on the server, detached like batches started from the web app with the local runner
(local_jobs.py): the request doesn't wait for it, and it gets the server's environment minus its secrets. Otherwise
(QABOARD_TUNING_RUNNER unset, or lsf without the bridge) we refuse, before writing anything.

Note: almost everything used here comes from unauthenticated API calls (see shell_utils.py).
"""
import logging
import re
import json
import uuid
from backend import clock
import subprocess

from backend.database import db_session
from qaboard.conventions import Reason
from .shell_utils import quote, is_shell_safe, safe_user_name, lsf_bridge_command
from .storage import check_storage_path
from .fs_utils import mkdir_shared
from .artifacts import ArtifactsUnavailable, EXIT_TRAP, cd_lines, runner_unsupported
from .server_runner import server_runner, redo_runner, refusal
from . import tokens
from .audit import audit, capped, update_meta
from .submissions import record_submission, user_batch_dir, batch_outputs_dir, submission_dir, startup_logs

logger = logging.getLogger(__name__)


def _is_int(value) -> bool:
  return isinstance(value, int) and not isinstance(value, bool)

def _is_number(value) -> bool:
  return _is_int(value) or isinstance(value, float)

def _is_megabytes(value) -> bool:
  # from the CLI (--lsf-max-memory) it's a string
  return _is_int(value) or (isinstance(value, str) and value.isdigit())

def _is_word(value) -> bool:
  return isinstance(value, str) and is_shell_safe(value)

# LSF resource requirements, e.g. "select[mem>4000] rusage[mem=4000] span[hosts=1]". `qa` puts them in double quotes.
_lsf_resources_re = re.compile(r'^[\w .,:;=<>\[\](){}|&!*+/#%@~-]*$')

# The job options of the runs we redo. `qa batch` uses them to build shell commands (e.g. bsub),
# so we keep only those needed to run like before, with safe values. Others come from the project's qaboard.yaml.
def _is_runner(value) -> bool:
  # Kubernetes runs only when the server starts `qa batch` there too: its pod's ServiceAccount, not the server's
  # credentials, may create them. Otherwise they'd run as the server's user (run_as: user).
  return value in ("lsf", "dask", "local", "celery") or (value == "kubernetes" and server_runner() == 'kubernetes')

SAFE_JOB_OPTIONS = {
  "type": _is_runner,
  "concurrency": _is_int,
  "timeout": _is_number,
  # Kubernetes: the namespace, image... come from qaboard.yaml
  "runs_per_pod": _is_int,
  # LSF
  "queue": _is_word,
  "project": _is_word,
  "priority": _is_int,
  "max_memory": _is_megabytes,
  "max_threads": _is_int,
  "resources": lambda value: isinstance(value, str) and bool(_lsf_resources_re.match(value)),
  "concurrency_strategy": lambda value: value in ("array", "waves"),
}

def safe_job_options(job_options) -> dict:
  if not isinstance(job_options, dict):
    return {}
  return {k: v for k, v in job_options.items() if k in SAFE_JOB_OPTIONS and SAFE_JOB_OPTIONS[k](v)}


def run_spec(output) -> dict:
  """How `qa batch --runs-file` redoes an output"""
  data = output.data or {}
  return {
    "input_path": str(output.test_input.path),
    "database": str(output.test_input.database),
    "type": output.output_type,
    "platform": output.platform,
    "configurations": output.configurations,
    "extra_parameters": output.extra_parameters,
    "batch": data.get("batch"),
    "job_options": safe_job_options(data.get("job_options")),
    # redone runs of a collection's inputs keep saying which version they used, and which annotations they're about
    **{key: data[key] for key in ("collection", "collection_version", "collection_id", "annotations") if data.get(key) is not None},
  }


def output_runner(output):
  job_options = (output.data or {}).get("job_options")
  return job_options.get("type") if isinstance(job_options, dict) else None


def redo_script(ci_commit, user, command_id, batch_command) -> str:
  # CI results are saved under the CI user's folder (QABOARD_DEFAULT_USER), runs started here under the user's.
  # Without a shared storage, runs save their files in their copy of the artifacts, then send them (cd_lines)
  outputs_dir_prefix = batch_outputs_dir(ci_commit, user)
  return '\n'.join([
    '#!/bin/bash',
    # Tells users how it went, like other batches started from QA-Board
    EXIT_TRAP,
    'set -ex',
    "export CI=true",
    f"export GIT_COMMIT={quote(ci_commit.hexsha)}",
    *([f"export QA_OUTPUTS_COMMIT={quote(str(outputs_dir_prefix))}",
       # backward compatibility with previous qa versions, remove later...
       f"export QATOOLS_CI_COMMIT_DIR={quote(str(outputs_dir_prefix))}"] if outputs_dir_prefix is not None else []),
    "export QABOARD_TUNING=true",
    f'export QA_BATCH_COMMAND_ID={quote(command_id)}',
    "",
    # get the env right
    'umask 0',
    *cd_lines(ci_commit),
    'set +ex',
    '[[ -f ".envrc" ]] && source .envrc',
    '[[ -f "../.envrc" ]] && source ../.envrc',
    '[[ -f "../../.envrc" ]] && source ../../.envrc',
    '[[ -f "../../../.envrc" ]] && source ../../../.envrc',
    'set -ex',
    "",
    batch_command,
    "",
  ])


def redo_outputs(batch, outputs, user_info, actor=None, selection=None) -> dict:
  """
  Redo the `outputs` from `batch`, as `user_info` (the logged-in user who asked, g.user, and `actor`, g.actor: the
  batch's token is theirs, tokens.mint_for_batch).
  Returns the submission (see submissions.py): its status is "done" if `qa batch` could start the runs, "failed" otherwise,
  "submitted" when `qa batch` was started in a pod (QABOARD_TUNING_RUNNER=kubernetes) or still runs on the server.
  Raises ValueError (e.g. UnsafePathError) if the user name or folders are not safe to use, or the server redoes no runs.
  `selection` says how the runs were chosen, for the audit log, e.g. {"only_failed": True}.
  """
  user = safe_user_name(user_info['user_name'])
  ci_commit = batch.ci_commit
  # We run code from there
  ci_commit.check_artifacts_dir()
  # redo_response refuses first, with its reason
  if refused := refusal(redo=True):
    raise ValueError(refused)
  runner = redo_runner()
  on_kubernetes = runner == 'kubernetes'
  # first: no need to restore artifacts for runs that couldn't start
  if problem := runner_unsupported(ci_commit, runner):
    raise ArtifactsUnavailable(problem)
  # We never run from missing artifacts: e.g. without its qaboard.yaml, a subproject's runs would be saved in the parent project.
  # Raises ArtifactsUnavailable if they are missing and can't be restored right now.
  restored = ci_commit.ensure_artifacts(user=user_info)
  if restored and restored.get("status") == "restored":
    # code ran to restore them (artifacts.restore): saved even if the redo fails below
    db_session.add(ci_commit)
    db_session.commit()

  command_id = str(uuid.uuid4())
  created_at = clock.utcnow()
  log_dir = submission_dir(user_batch_dir(batch.batch_dir, user), created_at, command_id)
  # We write and run scripts there
  check_storage_path(log_dir)
  # users' `qa batch` writes there under their own accounts
  mkdir_shared(log_dir)

  runs_path = log_dir / 'runs.json'
  with runs_path.open('w') as f:
    json.dump({"runs": [run_spec(output) for output in outputs]}, f, indent=2, default=str)
  batch_command = ' '.join([
    'qa',
    '--label', quote(batch.label),
    'batch',
    '--no-wait',
    '--action-on-existing=run',
    '--action-on-pending=run',
    '--runs-file', quote(str(runs_path)),
  ])
  script = redo_script(ci_commit, user, command_id, batch_command)
  script_path = log_dir / 'redo.sh'
  with script_path.open('w') as f:
    f.write(script)
  # raises if the user or path are not safe to use in the LSF bridge
  command = None if on_kubernetes else lsf_bridge_command(user, script_path)

  submission = {
    "id": command_id,
    "created_at": created_at.isoformat() + 'Z',
    "user": user,
    "kind": "redo",
    "runs": len(outputs),
    # we run `qa batch` via the LSF bridge and wait for it, or start it on the server (detached) or in a pod
    "runner": runner,
    "command": batch_command,
    "log_dir": str(log_dir),
    "status": "submitting",
  }
  if restored:
    # e.g. only the source files could be restored, or some files are missing
    submission["warning"] = restored["message"]
  record_submission(batch, submission)
  db_session.add(batch)
  # It runs code: recorded before it starts, with the submission, then with how it went
  event = audit('batch.redo', 'batch', batch.id, batch.label, project_id=ci_commit.project_id, meta={
    "commit": ci_commit.hexsha,
    "runs": len(outputs),
    "output_ids": capped([output.id for output in outputs]),
    "runner": runner,
    "command_id": command_id,
    **(selection or {}),
    "status": "submitting",
  })
  db_session.commit()

  try:
    # runs without a shared storage, or on servers that require tokens, send results with a token of the user. Until
    # the batch is stopped: runs that were pending run again under their first command id, not this one. It changes
    # these runs only, not the others of the batch (e.g. the CI's, still running), and saves them where we said
    token = tokens.mint_for_batch(actor, ci_commit, command_id, runner, batch_label=batch.label, log_dir=log_dir, until_stopped=True,
                                  runs=[output.id for output in outputs], outputs_dir=batch_outputs_dir(ci_commit, user))
    if on_kubernetes:
      from .runner_jobs import submit_driver
      def record_driver(driver):
        # before it's submitted: the batch can be stopped whatever happens next
        submission.update(driver)
        record_submission(batch, submission)
        db_session.add(batch)
        db_session.commit()
      submission.update(submit_driver(script_path, log_dir, user_info, ci_commit, command_id, on_prepared=record_driver, token=token))
      submission["status"] = "submitted"
    elif runner == 'bridge' and command is not None:
      logger.info("Running the batch %s with the bridge: %s", command_id, command)
      with (log_dir / 'log.txt').open('a') as log:
        process = subprocess.run(command, shell=True, stdout=log, stderr=subprocess.STDOUT)
      submission.update({"status": "done" if process.returncode == 0 else "failed", "exit_code": process.returncode})
    else:
      from .local_jobs import start_detached, qa_environment, project_uses_celery
      # the runs are done again with their runner: they may need the broker
      celery = (server_runner() == 'celery' or project_uses_celery(ci_commit)
                or any(output_runner(output) == 'celery' for output in outputs))
      submission.update(start_detached(script_path, log_dir, qa_environment(command_id, celery=celery, token=token)))
  except Exception as e:
    submission.update({"status": "failed", "error": str(e)})
    tokens.revoke_batch_tokens([command_id], reason="its batch failed to start")
  # `qa batch` updated the batch meanwhile
  db_session.refresh(batch)
  record_submission(batch, submission)
  db_session.add(batch)
  update_meta(event, status=submission["status"], **capped({k: submission[k] for k in ("exit_code", "error") if k in submission}))
  db_session.commit()
  return submission


# what an agent is asked to redo at once, at most
AGENT_MAX_RUNS = 5000


def agent_run_spec(output) -> dict:
  """
  How an agent redoes an output: what run_spec says, without the runner (the agent takes it from the commit's
  qaboard.yaml, in its checkout: we don't choose where its runs go).
  """
  spec = run_spec(output)
  return {**spec, "job_options": {k: v for k, v in spec["job_options"].items() if k != "type"}}


def redo_with_agent(batch, outputs, user_info, selection=None):
  """The runs wait for an agent of the project, as a request: recorded like the redos we start ourselves"""
  from flask import jsonify, g
  from . import agents, agent_dispatch, uploads
  from .models import BatchRequest
  ci_commit = batch.ci_commit
  project_id = ci_commit.project_id
  if not outputs:
    return jsonify({"error": "There are no runs to redo."}), 400
  if len(outputs) > AGENT_MAX_RUNS:
    return jsonify({"error": f"Agents redo at most {AGENT_MAX_RUNS} runs at once: {len(outputs)} were asked."}), 400
  if batch.label in agents.RESERVED_LABELS:
    return jsonify({"error": f"The runs of '{batch.label}' are the CI's: an agent doesn't replace them. Run it again from your CI."}), 400
  if problem := agents.refusal(project_id):
    return jsonify({"error": problem}), 400
  if not uploads.enabled(project_id):
    return jsonify({"error": f"Agents' runs send their files to QA-Board, which doesn't take them for {project_id}: {uploads.disabled_message()}"}), 400
  if agents.waiting_of(g.actor.user.id, project_id) >= agents.MAX_WAITING:
    return jsonify({"error": f"{agents.MAX_WAITING} batches you started in {project_id} already wait for an agent: wait for them to start.", "reason": Reason.RATE_LIMITED}), 429
  user = safe_user_name(user_info['user_name'])
  command_id = str(uuid.uuid4())
  created_at = clock.utcnow()
  submission = {
    "id": command_id, "created_at": created_at.isoformat() + 'Z', "user": user, "kind": "redo", "runs": len(outputs),
    "runner": "agent", "status": "submitting", "agent_status": agents.WAITING,
  }
  record_submission(batch, submission)
  db_session.add(batch)
  request = BatchRequest(
    id=command_id, project_id=project_id, batch_id=batch.id, hexsha=ci_commit.hexsha, status=agents.WAITING,
    requested_by_id=g.actor.user.id, created_at=created_at,
    # data only, like the batches agents run: which runs, not how or where
    request={"kind": "redo", "batch_label": batch.label, "batches": [], "runs": [agent_run_spec(output) for output in outputs],
             "platform": None, "tuning_search": {}, "overwrite": True,
             # (for us: the only runs its token changes, tokens.run_allowed)
             "run_ids": [output.id for output in outputs]},
  )
  db_session.add(request)
  audit('batch.redo', 'batch', batch.id, batch.label, project_id=project_id, meta={
    "commit": ci_commit.hexsha, "runs": len(outputs), "output_ids": capped([output.id for output in outputs]),
    "runner": "agent", "command_id": command_id, **(selection or {}), "status": "waiting",
  })
  db_session.commit()
  online = [a for a in agents.serving(project_id) if a['online']]
  if not any(not a['busy'] for a in online) and agent_dispatch.available(project_id):
    if problem := agent_dispatch.dispatch(request):
      agents.end(request, agents.FAILED, problem)
      db_session.commit()
      return jsonify({"error": problem}), 502
    workflow = agent_dispatch.label(agent_dispatch.for_project(project_id))
    request.request = {**request.request, "dispatched": workflow}
    agents._update_submission(request, dispatched=workflow)
    db_session.commit()
  from .local_changes import redo_warning
  return jsonify({"status": "OK", "submission": submission, "warning": redo_warning(outputs)})


def log_tail(submission, size=4000) -> str:
  """The end of the logs, to tell users why the runs failed to start"""
  try:
    logs = startup_logs(submission['log_dir'], size=size)
  except (KeyError, TypeError):
    logs = None
  return submission.get('error', '') if logs is None else logs


def redo_response(batch, outputs, user_info, selection=None):
  """The API's response when users ask to redo runs. `selection`: how they were chosen (only_failed...), for the audit log"""
  from flask import jsonify, g
  from . import agents
  if agents.wanted(batch.ci_commit.project_id, 'agent' if agents.ran_by_agent(outputs) else None):
    # the project's agents run its batches (or ran these runs): they redo them, from their own copy of the commit
    return redo_with_agent(batch, outputs, user_info, selection)
  # before anything is restored or written
  if refused := refusal(redo=True):
    return jsonify({"error": refused, "reason": Reason.NO_SERVER_RUNNER}), 400
  if not outputs:
    return jsonify({"error": "There are no runs to redo."}), 400
  try:
    submission = redo_outputs(batch, outputs, user_info, actor=g.get('actor'), selection=selection)
  except ArtifactsUnavailable as e:
    # we remember that the artifacts are missing, and that we asked to recreate them
    db_session.add(batch.ci_commit)
    db_session.commit()
    return jsonify(e.to_dict()), 409
  except ValueError as e: # e.g. the user name or folders are not safe to use
    return jsonify({"error": f"{e}"}), 400
  except Exception as e:
    return jsonify({"error": f"{e}"}), 500
  if submission['status'] == 'failed':
    reason = f"qa batch exited with code {submission['exit_code']}" if 'exit_code' in submission else submission.get('error')
    return jsonify({
      "error": f"The runs failed to start ({reason}). Its logs are with the batch's logs.",
      "logs": log_tail(submission),
      "submission": submission,
    }), 500
  # runs that ran code their commit doesn't have: redone, they run the commit (backend/local_changes.py)
  from .local_changes import redo_warning
  warning = ' '.join(w for w in (submission.get("warning"), redo_warning(outputs)) if w) or None
  return jsonify({"status": "OK", "submission": submission, "warning": warning})
