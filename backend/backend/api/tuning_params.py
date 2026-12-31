"""
POST /api/v1/tests/params: the parameters a project describes for the tuning form.

They are what the entrypoint's optional `params(context)` answers, through `qa batch --list-params`
(qaboard/params_contract.py), for the tests of batches on a commit. The answer is kept in Redis (params_answers.py).
Who runs the project's code is who would run the batch: this server, in the commit's artifacts, or an agent of the
project, in its checkout (params_agents.py). While someone does, others get `pending` and the form asks again.
"""
import hashlib
import itertools
import json
import logging
import subprocess
import uuid
from copy import deepcopy
from pathlib import Path
from shlex import quote
from typing import Optional

from flask import g, jsonify, request

from qaboard import params_contract
from qaboard.conventions import Reason
from qaboard.input_collections import RESOLVED_COLLECTIONS_ENV

from backend import clock
from backend.flask_app import app
from .. import agents, params_agents, params_answers
from ..artifacts import manifests
from ..local_jobs import qa_environment
from ..server_runner import server_runner, runs_in_server, DOCS
from ..storage import UnsafePathError
from .auth import login_required, require_project_access
from .tuning import (
  commit_batches_files, commit_qaboard_config, docs_link, get_groups_path, lookup_commit, read_batches_file, read_entrypoint, resolve_collections,
  run_with_timeout, sent_batches_files, with_envrcs, write_collections_file, write_sent_batches_files,
)

logger = logging.getLogger(__name__)

NOTHING = {"version": params_contract.VERSION, "available": False, "configurations": [], "warnings": []}
# A manifest lists files, it's a few KB: a bigger one is known by its size alone
MAX_HASHED_MANIFEST_BYTES = 32 * 1024 * 1024


def digest_of(content) -> str:
  return hashlib.sha256(json.dumps(content, sort_keys=True, default=str).encode()).hexdigest()


def artifacts_digest(artifacts_dir: Path) -> str:
  """What a commit's artifacts hold, by their manifests (paths and hashes): the same files sent again don't change it, a rebuild does"""
  digest = hashlib.sha256()
  try:
    for manifest in manifests(artifacts_dir):
      size = manifest.stat().st_size
      digest.update(f"{manifest.name}\0{size}\0".encode())
      if size <= MAX_HASHED_MANIFEST_BYTES:
        digest.update(manifest.read_bytes())
  except OSError as e:  # deleted meanwhile, or not readable: the rest of the question still names it
    logger.debug("Could not read the manifests of %s: %s", artifacts_dir, e)
  return digest.hexdigest()


def pending(by: str, status: str, agent: Optional[str] = None):
  """Someone computes the answer: ask again. `by`: "server" or "agent", `status`: waiting (nobody took it yet) or running"""
  return jsonify({**NOTHING, "pending": {"by": by, "status": status, "agent": agent}}), 202


@app.route("/api/v1/tests/params", methods=["POST"])
@login_required
def get_params():
  """
  ?project=&commit=&name= (repeated for several batches)&run_on=, {groups, batches_files?, changes?, refresh?}: `changes`
  are the structural values people chose (another version of a block), given to the hook. `refresh`: forget the answer we have.
  => {version, available, configurations, warnings, cached, computed_at}, 202 with `pending` while it's computed.
  `available` is false without a hook, or when nobody can run the project's code: runs never need the answer.
  """
  # (a, b and b, a are the same question)
  names = sorted({n for n in [*request.args.getlist("name"), *request.args.getlist("name[]")] if n})
  project_id, commit_id, run_on = request.args["project"], request.args.get("commit"), request.args.get("run_on")
  # it runs the commit's code
  if forbidden := require_project_access(None, project_id):
    return forbidden
  if not names or not commit_id:
    return jsonify(NOTHING)
  data = request.get_json(silent=True)
  data = data if isinstance(data, dict) else {}
  changes, groups = data.get("changes") or {}, data.get("groups") or []
  if not isinstance(changes, dict):
    return jsonify({"error": "changes must be an object of parameter values"}), 400
  if not isinstance(groups, list):
    return jsonify({"error": "groups must be a list of names"}), 400
  sent, sent_errors = sent_batches_files(data.get("batches_files"))
  if sent_errors:
    return jsonify({"error": " ".join(sent_errors)}), 400
  ci_commit, not_found = lookup_commit(project_id, commit_id)
  if not_found:
    return jsonify(not_found[0]), not_found[1]

  config = deepcopy(commit_qaboard_config(ci_commit))
  by_agent = agents.wanted(project_id, run_on)
  entrypoint = None
  refresh = data.get("refresh") is True
  if by_agent:
    if refresh:
      params_answers.forget_no_hook(project_id, ci_commit.hexsha)
    if params_answers.has_no_hook(project_id, ci_commit.hexsha):
      return jsonify(NOTHING)
  else:
    entrypoint = read_entrypoint(ci_commit, config)
    if not params_contract.has_params_hook(entrypoint):
      return jsonify(NOTHING)
    if not runs_in_server(server_runner()):
      return jsonify({**NOTHING, "warnings": [
        "This project describes its parameters with `params()`, but this QA-Board server doesn't run projects' code "
        f"itself (QABOARD_TUNING_RUNNER isn't local or celery). See {docs_link(DOCS)}"
      ]})

  try:
    files = [{"source": "qaboard", "path": f"{group}.yml", "location": get_groups_path(project_id, name=group), "exists": True} for group in groups]
  except ValueError as e:
    return jsonify({"error": str(e)}), 400
  write_sent_batches_files(sent)
  files_batches = [(f, read_batches_file(f)) for f in [*commit_batches_files(ci_commit, config), *files, *sent]]
  collections = resolve_collections(files_batches, project_id)
  # Everything the answer depends on, and nothing else: a commit's configuration, artifacts and batches files can
  # change, and collections hold what this user sees of them
  key = params_answers.key_of({
    "format": [params_contract.VERSION, params_answers.FORMAT], "project": project_id, "commit": ci_commit.hexsha, "names": names, "changes": changes,
    # (a file that defines nothing changes nothing: people's empty files are the same question)
    "files": [[str(f["path"]), f["sha256"]] for f, batches in files_batches if batches],
    "entrypoint": digest_of(entrypoint), "config": digest_of(config), "collections": digest_of(collections),
    "artifacts": artifacts_digest(ci_commit.artifacts_dir),
    # an agent reads its own site's inputs, and resolves collections as who asked: we can't tell what they see
    **({"run_on": run_on, "user": g.actor.user.id} if by_agent else {}),
  })
  if refresh:
    params_answers.forget(key)
  elif answer := kept_answer(key):
    return answer
  if by_agent:
    return ask_an_agent(key, ci_commit, names, changes, data, run_on)
  with params_answers.computing(key) as ours:
    # (someone else may have answered between the two)
    if answer := kept_answer(key):
      return answer
    if not ours:
      return pending("server", agents.RUNNING)
    batches_paths = [f["location"] for f, batches in files_batches if batches is not None]
    return describe_here(key, ci_commit, names, changes, batches_paths, collections)


def kept_answer(key: Optional[str]):
  found = params_answers.kept(key)
  if found is None:
    return None
  if "error" in found:
    return jsonify({"error": found["error"]}), found["status"]
  return jsonify({**found["answer"], "cached": True, "computed_at": found["computed_at"]})


def ask_an_agent(key: Optional[str], ci_commit, names, changes: dict, data: dict, run_on):
  if key is None:
    return jsonify(NOTHING)
  if not params_agents.answering(ci_commit.project_id, run_on):
    # none is running (the form says it), or they're older than this
    online = agents.online_names(ci_commit.project_id, batches=True)
    return jsonify({**NOTHING, "agents": True, "warnings": [
      f"This project may describe its parameters, but its agents online ({', '.join(sorted(online))}) don't read them: update their `qa`.",
    ] if online else []})
  files = agents.batches_files_of(ci_commit.project_id, data)
  try:
    question = params_agents.ask(key, ci_commit.project_id, ci_commit.hexsha, g.actor.user.id, {
      "batches": names, "changes": changes, **({"batches_files": files} if files else {}), **({"agent": name} if (name := agents.named(run_on)) else {}),
    })
  except params_agents.TooMany as e:
    return jsonify({"error": str(e), "reason": Reason.RATE_LIMITED}), 429
  if question is None:
    return jsonify({**NOTHING, "warnings": ["QA-Board can't ask the project's agents for its parameters now: its cache (Redis) doesn't answer."]})
  return pending("agent", agents.WAITING if question["status"] == agents.WAITING else agents.RUNNING, question.get("agent"))


def describe_here(key: Optional[str], ci_commit, names, changes: dict, batches_paths, collections: Optional[dict]):
  """Runs `qa batch --list-params` in the commit's artifacts, and keeps what it answered, or why it failed"""
  def failed(error: str, status: int):
    logger.info("Parameters of %s %s %s: %s", ci_commit.project_id, ci_commit.hexsha, names, error[-500:])
    params_answers.keep_failure(key, error, status)
    return jsonify({"error": error}), status

  cwd = ci_commit.artifacts_dir
  try:
    # we run code from this folder, which comes from unauthenticated API calls
    ci_commit.check_artifacts_dir()
  except UnsafePathError as e:
    return failed(str(e), 400)
  cmd = with_envrcs(cwd, ' '.join([
    'qa',
    # what run() gets in context.params, given to the hook too
    *([f'--tuning={quote(json.dumps(changes))}'] if changes else []),
    'batch', *itertools.chain.from_iterable(('--batches-file', quote(str(f))) for f in batches_paths),
    # a qa older than --list-params would forward it to `qa run` and *run* the batch: with --list-inputs, it only lists the inputs
    '--list-params', '--list-inputs',
    *(f'--batch={quote(n)}' for n in names),
  ]))
  collections_file = write_collections_file(collections)
  try:
    env = qa_environment(f"params-{uuid.uuid4()}", celery=False)
    if collections_file:
      env[RESOLVED_COLLECTIONS_ENV] = collections_file
    process = run_with_timeout(['bash', '-c', cmd], cwd=cwd, timeout=params_answers.COMPUTE_SECONDS, env=env)
  except subprocess.TimeoutExpired:
    return failed(f"params() took more than {params_answers.COMPUTE_SECONDS}s: QA-Board stopped it.", 504)
  except (OSError, ValueError) as e:  # (a NUL in a batch's name)
    return failed(f"Could not run the project's params(): {e}", 500)
  finally:
    if collections_file:
      Path(collections_file).unlink(missing_ok=True)
  if len(process.stdout) > params_contract.MAX_ANSWER_BYTES:
    return failed(f"params() describes too much: over {params_contract.MAX_ANSWER_BYTES >> 20} MB for all the configurations of these tests.", 500)
  try:
    answer = params_contract.read_description(process.returncode, process.stdout, process.stderr)
  except ValueError as e:
    return failed(str(e), 500)
  computed_at = clock.utcnow().isoformat() + 'Z'
  params_answers.keep(key, answer, computed_at)
  return jsonify({**answer, "cached": False, "computed_at": computed_at})
