"""
APIs related to parameter tuning
"""
import logging
import re
import os
import json
import time
import uuid
import shutil
import signal
import fnmatch
import datetime
from backend import clock
import tempfile
import itertools
import subprocess
from glob import glob
from copy import deepcopy
from shlex import quote
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, List, Any, Optional

import yaml
from flask import request, jsonify, g, after_this_request
from sqlalchemy.orm.exc import NoResultFound

from qaboard.utils import merge
from qaboard.iterators import iter_inputs, resolve_aliases, recording_missing_inputs, resolving_collections_with, BATCH_FILE_SETTINGS
from qaboard.conventions import deserialize_config, location_from_spec, Reason
from qaboard.input_collections import RESOLVED_COLLECTIONS_ENV

from backend import app, db_session
from ..models import CiCommit, Project, Batch
from ..config import qaboard_data_shared_dir
from ..shell_utils import safe_user_name, lsf_bridge_command
from ..storage import check_storage_path, UnsafePathError
from ..submissions import record_submission, MAX_SUBMISSIONS, user_batch_dir, submission_dir, append_log, startup_logs # noqa: F401
from ..submissions import submission_request, history_entry
from ..artifacts import ArtifactsUnavailable, EXIT_TRAP, cd_lines, runner_unsupported
from ..server_runner import server_runner, runs_in_server, refusal as runner_refusal, DOCS
from ..runner_jobs import driver_without_storage
from .. import tokens, agents, agent_dispatch, uploads, limits
from ..audit import audit, capped, fingerprint, update_meta
from ..notifications.batches import request_batch_notification, cancel_batch_notification
from .auth import login_required, reads_only, require_project_access, is_authorized_user, forbidden_project

logger = logging.getLogger(__name__)


# The project's batches everyone can edit in the web app. Users also have their private file, named after them.
SHARED_BATCHES_FILE = "extra-batches"

# Where the docs explain `recreate_artifacts`
RECREATE_ARTIFACTS_DOCS = "/docs/storage/deleting-old-data#recreating-artifacts"

def docs_link(path):
    """A link to this server's docs (web.docs_root, like the web app's links), absolute: the CLI shows it too"""
    from ..settings import setting
    root = (setting('web.docs_root') or '/').rstrip('/')
    if not re.match(r'^https?://', root):
        from .tokens import public_url
        try:
            root = public_url() + root
        except RuntimeError: # outside requests
            pass
    return root + path


def get_groups_path(project_id, name=SHARED_BATCHES_FILE, create=True):
    """
    Return the path of the file where we save the groups of tests we defined for a project.
    Creates it if it does not exist yet (unless `create` is False).
    """
    name = str(name)
    if not re.match(r'^[\w.@-]+$', name) or name.startswith('.'):
        raise ValueError(f"Invalid group file name: {name!r}")
    root = qaboard_data_shared_dir.resolve()
    path = (root / project_id / f"{name}.yml").resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"Invalid project: {project_id!r}")
    if create and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w") as f:
            f.write("""# Docs:\n# https://samsung.github.io/qaboard/docs/batches-running-on-multiple-inputs""")
    return path



@app.route("/api/v1/tests/groups", methods=["GET", "POST"])
def groups():
    """
    Return or update the groups of tests we defined for a project.
    TODO: We could just make it part of the database, why bother with files...
          It could be saved as test as project.data.test_groups
          We would *just* need to write the migration, and it would save 30 lines of code.
    """
    project_id = request.args["project"]
    name = request.args["name"]
    if not is_authorized_user(None, project_id):
        return forbidden_project(project_id)
    try:
        # reading doesn't create the file
        groups_path = get_groups_path(project_id, name=name, create=request.method == "POST")
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if request.method == "POST":
        return login_required(lambda path: require_project_access(None, project_id) or update_groups(path))(groups_path)
    else:
        if not groups_path.exists():
            return "# Docs:\n# https://samsung.github.io/qaboard/docs/batches-running-on-multiple-inputs"
        try:
            with groups_path.open("r") as f:
                return f.read()
        except:
            return (
                jsonify(
                    {"error": f"Could not open or read {groups_path}"}
                ),
                500,
            )


def update_groups(groups_path):
    data = request.get_json()
    try:
      yaml.load(data["groups"], Loader=yaml.SafeLoader)
    except Exception as e:
      return jsonify(str(e)), 400
    with groups_path.open("w") as f:
        f.write(data["groups"])
    return jsonify("OK")


def commit_interpolation_vars(project):
  """Fills {project} and {subproject} in a commit's qaboard.yaml, like `qa` does."""
  return {"project": Path(project.id), "subproject": Path(project.id_relative)}


def commit_qaboard_config(ci_commit):
  """The commit's qaboard.yaml, or the project's if `qa` never told us about the commit's."""
  return ci_commit.data.get('qatools_config') or ci_commit.project.data.get('qatools_config', {})


def _is_file(path):
  try:
    return path.is_file(), None
  except OSError as e:
    return False, str(e)


def outside_artifacts(path: Path, root: Path) -> Optional[str]:
  """
  None if the server may read a batches file the commit's qaboard.yaml names: in the commit's artifacts, else why not.
  Its senders choose the path: not any file the server reads (another project's, the server's own...). Servers with a
  storage shared with runs (storage.shared_folders) also read those in that storage, outside of the uploaded runs.
  """
  from ..storage import shared_folders
  from ..files import is_readable
  real = Path(os.path.realpath(path))
  if real.is_relative_to(os.path.realpath(root)):
    return None
  if shared_folders() and is_readable(str(real)) and not uploads.project_of(str(real)):
    return None
  return "QA-Board only reads the batches files in the commit's artifacts: give its path relative to the root qaboard.yaml."


def _readable_batches_file(path: Path, root: Path):
  """(exists, error) of a batches file the commit's qaboard.yaml names: see outside_artifacts"""
  if problem := outside_artifacts(path, root):
    return False, problem
  return _is_file(path)


def commit_batches_files(ci_commit, config):
  """
  The batch files listed in a commit's qaboard.yaml (`inputs.batches`), as saved in its artifacts.
  They are in the same order as for `qa batch`: when several define a batch, the last one wins.
  Returns [{"source": "commit", "path": as in qaboard.yaml, "location": Path or None, "exists": bool, "error"?: str}]
  """
  root = ci_commit.repo_artifacts_dir
  config_inputs = config.get('inputs') or {}
  # "batches" is prefered, "groups" is for backward compatibility
  specs = config_inputs.get('groups', config_inputs.get('batches')) or []
  if not isinstance(specs, (list, tuple)):
    specs = [specs]
  files = []
  for spec in specs:
    try:
      path = location_from_spec(spec, commit_interpolation_vars(ci_commit.project))
    except Exception as e:
      files.append({"source": "commit", "path": str(spec), "location": None, "exists": False, "error": f"Could not understand this path: {e}"})
      continue
    if '*' in str(path):
      # Patterns are relative to the root qaboard.yaml, like for `qa batch`.
      # We don't chdir like it does: other requests run in parallel.
      matches = sorted(glob(str(path), root_dir=root)) if root.is_dir() else []
      if not matches:
        files.append({"source": "commit", "path": str(path), "location": root / path, "exists": False})
      for match in matches:
        exists, error = _readable_batches_file(root / match, root)
        files.append({"source": "commit", "path": match, "location": root / match, "exists": exists, **({"error": error} if error else {})})
    else:
      exists, error = _readable_batches_file(root / path, root)
      files.append({"source": "commit", "path": str(path), "location": root / path, "exists": exists, **({"error": error} if error else {})})
  return files


def read_batches_file(batches_file):
  """
  Returns the batches defined in a file, or None if it can't be read.
  Sets the file's status: ok, empty, missing or invalid (with an error).
  """
  if batches_file.get("error"):
    batches_file["status"] = "invalid"
    return None
  if not batches_file["exists"]:
    batches_file["status"] = "missing"
    return None
  try:
    if "content" in batches_file:
      # sent with the request (sent_batches_files)
      batches = yaml.load(batches_file["content"], Loader=yaml.SafeLoader)
    else:
      with batches_file["location"].open() as f:
        batches = yaml.load(f, Loader=yaml.SafeLoader)
  except Exception as e:
    batches_file["status"] = "invalid"
    batches_file["error"] = str(e)
    return None
  if batches is None:
    batches_file["status"] = "empty"
    return {}
  if not isinstance(batches, dict):
    batches_file["status"] = "invalid"
    batches_file["error"] = f"Expected batch names and their definitions, got a {type(batches).__name__}"
    return None
  batches_file["status"] = "ok"
  return batches


def batch_definitions(files_batches):
  """
  Where each batch is defined, and the aliases, from [(file, batches)].
  Returns ({batch: [the files defining it, in order, as {"path", "source"}]}, aliases).
  Like for `qa batch`, the last file defining a batch wins.
  """
  defined: Dict[str, List[Dict[str, str]]] = {}
  aliases: Dict[str, Any] = {}
  for batches_file, batches in files_batches:
    if not batches:
      continue
    file_aliases = batches.get('aliases', batches.get('groups', {})) or {}
    if isinstance(file_aliases, dict):
      aliases.update(file_aliases)
    names = [n for n in batches if isinstance(n, str) and not n.startswith('.') and n not in BATCH_FILE_SETTINGS]
    batches_file["batches"] = len(names)
    for name in names:
      defined.setdefault(name, []).append({"path": batches_file["path"], "source": batches_file["source"]})
  return defined, aliases


def definitions_of(batches, defined):
  """
  Where the batches are defined, from batch_definitions(). `batches` can be patterns, like `qa batch --batch 'night-*'`.
  Returns ([{"name", "files", "sources"}], the batches that are not defined).
  `files` are the paths of the files defining the batch, and `sources` where each comes from:
  "commit" for the commit's files (paths as in its qaboard.yaml), "qaboard" for QA-Board's shared and private files,
  "sent" for files sent with the request (`qa batch --commit --batches-file`, paths as the client gave them).
  """
  definitions, undefined = [], []
  for batch in batches:
    matches = [batch] if batch in defined else [n for n in defined if fnmatch.fnmatch(n, batch)]
    definitions.extend({
      "name": m,
      "files": [f["path"] for f in defined[m]],
      "sources": [f["source"] for f in defined[m]],
    } for m in matches)
    if not matches:
      undefined.append(batch)
  return definitions, undefined


def batches_warnings(name, files, defined, aliases, tests, missing_inputs, artifacts_dir=None):
  """Explains, in sentences, what may be wrong with the batch files, or why a batch has no tests."""
  warnings = []
  commit_files = [f for f in files if f["source"] == "commit"]
  if artifacts_dir is not None and not artifacts_dir.is_dir():
    warnings.append(f"This commit's artifacts folder does not exist: `{artifacts_dir}`. Run `qa save-artifacts` on this commit (the CI usually does it).")
  else:
    not_saved = [f"`{f['path']}`" for f in commit_files if f["status"] == "missing"]
    if not_saved:
      warnings.append(
        f"Not in this commit's artifacts (`{artifacts_dir}`): {', '.join(not_saved)}. "
        "Check the names in `inputs.batches`, and run `qa save-artifacts` on this commit: it saves the files listed in `inputs.batches`."
      )
  for f in files:
    if f["status"] == "invalid":
      warnings.append(f"Could not read `{f['path']}`: {f['error']}")

  definitions, undefined = definitions_of(list(resolve_aliases(name if isinstance(name, list) else [name], aliases)), defined)
  # Names that are not batches are used as input paths, like with `qa batch`
  used_as_paths = any(getattr(t, 'batch', None) is None for t in tests)
  if undefined and not used_as_paths:
    read = [f"`{f['path']}`" for f in files if f["status"] in ("ok", "empty")]
    where = f"the batch files QA-Board could read: {', '.join(read)}" if read else "any batch file: QA-Board could not read any"
    if artifacts_dir is not None and not commit_files:
      where += ". This commit's qaboard.yaml has no `inputs.batches`"
    warnings.append(f"{' and '.join(f'`{b}`' for b in undefined)} {'is' if len(undefined) == 1 else 'are'} not defined in {where}.")

  if missing_inputs:
    shown = [f"`{m['input']}` under `{m['database']}`" + (f" (`{', '.join(m['globs'])}`)" if m.get('globs') else '') for m in missing_inputs[:5]]
    more = f", and {len(missing_inputs) - 5} more" if len(missing_inputs) > 5 else ""
    warnings.append(f"Inputs not found by the QA-Board server: {'; '.join(shown)}{more}.")
    for database in sorted({m['database'] for m in missing_inputs}):
      if not Path(database).is_dir():
        warnings.append(f"The QA-Board server can't see the database `{database}`: it is not mounted on the server, or not readable by it.")
  return warnings, definitions


def missing_inputs_from_logs(logs):
  """The inputs `qa batch` warned it didn't find, like recording_missing_inputs()."""
  pattern = r'No inputs found (?:for the batch|matching) "(.*?)".*? under "?(.*?)"?\.?$'
  return [{"input": m.group(1), "database": m.group(2)} for m in re.finditer(pattern, logs, re.MULTILINE)]


# Below nginx's uwsgi_read_timeout (300s): users get our message, not a 504 from the proxy
LIST_TESTS_TIMEOUT = 240

# the `collections` of batches in batch files: at most that many are resolved for a `qa batch --list` (api/tuning.py)
MAX_LISTED_COLLECTIONS = 100


def collection_refs(value, refs=None) -> List[str]:
  """
  The references in the `collections` of batches in parsed batch files, in order, once each (like qaboard.iterators.parse_collections,
  without its errors: `qa` reports them):
      collections: night@2
      collections: [night@2, {name: hdr/regression, configurations: [...]}]
  Anywhere in the batch files: batches can be nested in other keys (YAML anchors, matrices...).
  """
  refs = [] if refs is None else refs
  def add(ref):
    if isinstance(ref, str) and ref.strip() and ref.strip() not in refs:
      refs.append(ref.strip())
  if isinstance(value, dict):
    for key, v in value.items():
      if key == 'collections':
        for item in (v if isinstance(v, list) else [v]):
          add(item.get('name') if isinstance(item, dict) else item)
      else:
        collection_refs(v, refs)
  elif isinstance(value, list):
    for v in value:
      collection_refs(v, refs)
  return refs


def write_resolved_collections(files_batches, project_id) -> Optional[str]:
  """
  For `qa batch --list` with the project's code: the collections of the batch files, resolved as the current user,
  in a temporary file (qaboard/input_collections.py:resolver_from_file reads it). Its path, None without collections.
  The caller removes it.
  Only the collections the project sees (its own and its ancestors'): the commit's code reads the file, and whoever
  pushed it may not read the other projects the viewer reads (they would name them to get their inputs).
  """
  refs = collection_refs([batches for _, batches in files_batches if batches])[:MAX_LISTED_COLLECTIONS]
  if not refs:
    return None
  from qaboard.input_collections import CollectionError
  from ..input_collections import parse_ref, is_visible_from
  from .collections import in_process_resolver
  resolve = in_process_resolver(project_id)
  resolved = {}
  for ref in refs:
    try:
      named = parse_ref(ref).project
    except Exception:
      named = None  # resolve() says what's wrong with it
    if named and not is_visible_from(named, project_id):
      resolved[ref] = {"error": f"{ref}: batches of {project_id} can only use its collections and its parent projects' when the server lists them.", "status": 403}
      continue
    try:
      resolved[ref] = resolve(ref).to_dict()
    except CollectionError as e:
      resolved[ref] = {"error": e.message, "status": e.status}
    except Exception as e:
      resolved[ref] = {"error": f"QA-Board could not resolve the collection {ref!r}: {e}"}
  fd, path = tempfile.mkstemp(prefix='qaboard-collections-', suffix='.json')
  with os.fdopen(fd, 'w', encoding='utf-8') as f:
    json.dump({"collections": resolved}, f)
  return path


def run_with_timeout(cmd, cwd, timeout, env=None):
  """
  Like subprocess.run(capture_output=True, timeout=...), but on timeout it kills what the command started too
  (e.g. `qa` started by bash): they would keep running, and keep the pipes open.
  """
  with subprocess.Popen(cmd, cwd=cwd, env=env, encoding="utf-8", stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True) as process:
    try:
      stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
      try:
        os.killpg(process.pid, signal.SIGKILL)
      except ProcessLookupError:
        pass
      process.communicate()
      raise
  return subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)


def mkdir_for_everyone(path):
  """
  Creates a folder and its missing parents, writable by all users: runs started as the users write in them.
  We don't change the umask: it's the process', so it would apply to what other threads create meanwhile.
  """
  missing = [p for p in [path, *path.parents] if not p.exists()]
  path.mkdir(parents=True, exist_ok=True)
  for p in missing:
    p.chmod(0o777)


def commit_database(database, ci_commit=None):
    """
    The inputs database of a commit's runs. A relative one (`inputs.database: inputs` in qaboard.yaml: inputs in the
    project) is relative to the commit's artifacts: the batches started from QA-Board run there, and like `qa`,
    from the root qaboard.yaml's folder.
    """
    database = Path(database)
    if ci_commit is None or database.is_absolute():
        return database
    return ci_commit.repo_artifacts_dir / database


@app.route("/api/v1/tests/group", methods=["POST"])
@login_required
def get_group():
    """
    Lists the tests in a batch, as `qa batch` would on a commit.
    Besides the tests, explains what was used to find them: the batch files ("files") and their status,
    where the batch is defined ("definitions"), and what may be wrong ("warnings").
    """
    # several batches: ?name=a&name=b, or name[]= like the web app writes lists
    names = [n for n in [*request.args.getlist("name"), *request.args.getlist("name[]")] if n]
    if not names:
        return jsonify({"tests": []})
    name = names if len(names) > 1 else names[0]

    project_id = request.args["project"]
    # it may run `qa batch --list` in the commit's artifacts
    if forbidden := require_project_access(None, project_id):
        return forbidden
    if agents.wanted(project_id, request.args.get('run_on')):
        # an agent of the project runs its batches, from its own copy of the repository: we have neither the commit's
        # batch files nor its inputs. The form says so, and lets people start (`unlisted`)
        return jsonify({"tests": [], "unlisted": True, "files": [], "definitions": [], "warnings": []})
    project = Project.get_or_create(session=db_session, id=project_id)
    data = request.get_json()
    try:
        groups = list(data["groups"])
    except Exception as e:
        return jsonify({"error": f"Invalid groups: {e}"}), 400

    # the files shared with the project, and the user's
    try:
        files = [{"source": "qaboard", "path": f"{group}.yml", "location": get_groups_path(project_id, name=group), "exists": True} for group in groups]
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    # e.g. the snapshot of the batches of an earlier batch, to run them again: read last, like when starting
    sent, sent_errors = sent_batches_files(data.get("batches_files"))
    if sent_errors:
        return jsonify({"error": " ".join(sent_errors)}), 400
    if sent:
        sent_dir = Path(tempfile.mkdtemp(prefix="qaboard-sent-batches-"))
        @after_this_request
        def remove_sent(response):
            shutil.rmtree(sent_dir, ignore_errors=True)
            return response
        for idx, sent_file in enumerate(sent):
            sent_file["location"] = sent_dir / f"{idx}.yaml"
            sent_file["location"].write_text(sent_file.pop("content"), encoding="utf-8")

    warnings = []
    ci_commit = None
    artifacts_dir = None
    commit_id = request.args.get("commit")
    if commit_id:
      try:
          ci_commit = CiCommit.query.filter(
              CiCommit.project_id == project_id,
              CiCommit.hexsha.startswith(commit_id),
          ).one()
      except NoResultFound:
          return jsonify("Sorry, the commit id was not found"), 404
      if not ci_commit.data.get("qatools_config"):
          warnings.append("QA-Board doesn't have this commit's qaboard.yaml: `qa` never told it, so it uses the project's.")
      qatools_config = deepcopy(commit_qaboard_config(ci_commit))
      artifacts_dir = ci_commit.repo_artifacts_dir
      # custom files have priority over the commit's
      files = [*commit_batches_files(ci_commit, qatools_config), *files]
    else:
      qatools_config = deepcopy(project.data.get("qatools_config", {}))
    files = [*files, *sent]

    files_batches = [(f, read_batches_file(f)) for f in files]
    defined, aliases = batch_definitions(files_batches)
    batches_paths = [f["location"] for f, batches in files_batches if batches is not None]
    logger.debug("Tests of %s %s %s, from: %s", project_id, commit_id, names, [(f['path'], f['status']) for f in files])

    def as_in_qaboard_yaml(message):
        """Errors name batch files by their path in the artifacts: show them as users wrote them."""
        for f in files:
            if f["location"]:
                message = message.replace(str(f["location"]), f["path"])
        return message

    def response(tests, missing_inputs, **extra):
        batch_warnings, definitions = batches_warnings(name, files, defined, aliases, tests, missing_inputs, artifacts_dir)
        all_warnings = [*warnings, *batch_warnings]
        for warning in all_warnings:
            logger.info("Tests of %s %s %s: %s", project_id, commit_id, name, warning)
        return jsonify({
            "tests": [{"input_path": str(t.rel_input_path), "configurations": t.configurations} for t in tests],
            "files": [{
                "source": f["source"],
                "path": f["path"],
                "location": str(f["location"]) if f["location"] else None,
                "status": f["status"],
                **{k: f[k] for k in ("error", "batches") if k in f},
            } for f in files],
            "definitions": definitions,
            "artifacts_dir": str(artifacts_dir) if artifacts_dir else None,
            "warnings": all_warnings,
            **extra,
        })

    has_custom_iter_inputs = False
    entrypoint = (qatools_config.get('project') or {}).get('entrypoint')
    if ci_commit and entrypoint:
        # TODO: make it more robust in case of "from iters import *"
        qatools_config['project']['entrypoint'] = ci_commit.repo_artifacts_dir / entrypoint
        if qatools_config['project']['entrypoint'].exists():
            with qatools_config['project']['entrypoint'].open() as f:
                entrypoint_source = f.read()
            has_custom_iter_inputs = re.search(r'^\s*(def iter_inputs\(|from .* import.* iter_inputs)', entrypoint_source, re.MULTILINE)
    if has_custom_iter_inputs and not runs_in_server(server_runner()):
        # Listing them runs the commit's code (its .envrc, iter_inputs) here: only for servers that opted in to run it.
        # `qa batch` still lists them where it runs: the web app lets users start the batch without knowing its tests.
        warnings.append(
            "This project lists its inputs with its own `iter_inputs`, and this QA-Board server doesn't run projects' code "
            "itself (QABOARD_TUNING_RUNNER isn't local or celery), so it can't list the tests here. "
            f"The batch still runs them: `qa batch` lists them where it runs. To check them, run `qa batch {' '.join(names)} --list`. See {docs_link(DOCS)}"
        )
        return response([], [], unlisted=True)
    if has_custom_iter_inputs:
        cwd = ci_commit.artifacts_dir
        # We run code from this folder, which comes from unauthenticated API calls
        try:
            check_storage_path(cwd)
        except UnsafePathError as e:
            return jsonify({"error": str(e)}), 400
        parent_including_cwd = [*list(reversed(list(cwd.parents))), cwd]
        envrcs = [f'source {quote(str(p / ".envrc"))}\n' for p in parent_including_cwd if (p / '.envrc').exists()]
        cmd = ' '.join([
            'qa',
            'batch',
            *list(itertools.chain.from_iterable((('--batches-file', quote(str(f))) for f in batches_paths))),
            '--list',
            *('--batch=' + quote(n) for n in names),
        ])
        cmd = '\n'.join([*envrcs, cmd])
        logger.debug("Listing the tests of %s %s %s: %s", project_id, commit_id, name, cmd)
        # `qa` has no token to ask us for the batches' `collections`: we resolve them first, as the user
        collections_file = write_resolved_collections(files_batches, project_id)
        try:
            # without the server's secrets, like the batches it starts (local_jobs.py)
            from ..local_jobs import qa_environment
            env = qa_environment(f"list-{uuid.uuid4()}", celery=False)
            if collections_file:
                env[RESOLVED_COLLECTIONS_ENV] = collections_file
            process = run_with_timeout(['bash', '-c', cmd], cwd=cwd, timeout=LIST_TESTS_TIMEOUT, env=env)
        except subprocess.TimeoutExpired:
            return jsonify({"error": f"Listing the tests with the project's code took more than {LIST_TESTS_TIMEOUT}s: QA-Board stopped it.", "cmd": str(cmd)}), 504
        except OSError as e:
            # e.g. the artifacts folder doesn't exist
            return jsonify({"error": f"Could not list the tests with the project's code: {e}", "cmd": str(cmd)}), 500
        finally:
            if collections_file:
                Path(collections_file).unlink(missing_ok=True)
        if process.stderr:
            logger.debug("Listing the tests of %s %s %s: stderr: %s", project_id, commit_id, name, process.stderr)
        try:
            process.check_returncode()
            runs = json.loads(process.stdout)
        except Exception:
            # `qa` ends with "Error: <message>" for errors it understands
            errors = re.findall(r'^Error: (.*)$', process.stderr, re.MULTILINE)
            error = errors[-1] if errors else (process.stderr[-5000:] or process.stdout[-5000:])
            return jsonify({"error": as_in_qaboard_yaml(error), "cmd": str(cmd)}), 500
        tests = [SimpleNamespace(rel_input_path=r.get("rel_input_path", r.get("input_path")), configurations=r.get("configurations", []), batch=r.get("batch")) for r in runs]
        return response(tests, missing_inputs_from_logs(process.stderr))

    # We don't need to separate the two cases, but
    # doing so might let us avoid a fork and qa startup...
    # like in qaboard/config.py
    config_inputs = qatools_config.get('inputs', {})
    config_inputs_types = config_inputs.get('types', {})
    default_input_type = config_inputs_types.get('default', 'default')
    from qaboard.conventions import get_settings
    try:
        input_settings = get_settings(default_input_type, qatools_config)
        # like in qaboard/qa.py
        from qaboard.config import get_default_configuration, get_default_database
        default_configuration = get_default_configuration(input_settings)
        default_configurations = deserialize_config(default_configuration)
        default_database = commit_database(get_default_database(input_settings, commit_interpolation_vars(project)), ci_commit)
        # batches' `collections` resolve here, not with a request to our own API (api/collections.py)
        from .collections import in_process_resolver
        with recording_missing_inputs() as missing, resolving_collections_with(in_process_resolver(project_id)):
            tests = list(
                iter_inputs(
                    names,                   # batches
                    batches_paths,           # batches_files,
                    default_database,        # database
                    default_configurations,  # default_configuration
                    'linux',                 # platform
                    {"type": 'lsf'},         # default_job_configuration
                    qatools_config,
                    default_inputs_settings=input_settings,
                )
            )
    except Exception as e:
        logger.warning("Could not list the tests of %s %s %s: %s: %s", project_id, commit_id, name, type(e).__name__, e)
        return response([], [], error=as_in_qaboard_yaml(str(e)) or f"{type(e).__name__} while listing the tests, see the server's logs")
    return response(tests, missing)


# What `qa batch --params` answered, per commit, batches and structural changes: the form asks again when a batch
# is picked again. Per process, a few minutes: the commit's code doesn't change, its batch files may (users' files).
PARAMS_CACHE: Dict[str, Any] = {}
PARAMS_CACHE_SIZE = 64
PARAMS_CACHE_SECONDS = 10 * 60


def entrypoint_has_params_hook(entrypoint: Path) -> bool:
  """Whether the entrypoint defines or imports `params`: without it we don't run the project's code at all."""
  try:
    source = entrypoint.read_text(encoding="utf-8", errors="replace")
  except OSError:
    return False
  return bool(re.search(r'^\s*(def params\(|from .* import.*\bparams\b)', source, re.MULTILINE))


@app.route("/api/v1/tests/params", methods=["POST"])
@login_required
def get_params():
    """
    The parameters the project describes for the tuning form, for the tests of a batch on a commit: its entrypoint's
    optional `params(context)`, called by `qa batch --params` in the commit's artifacts once per configuration
    (qaboard/params_contract.py). Body: {"groups": [...], "batches_files"?: [...], "changes"?: {key: value}}: the
    structural changes the person made, given to the hook. Runs don't read the answer: it's a menu for the form.
    {"available": false} when the project has no hook, or when we can't run its code here.
    """
    names = [n for n in [*request.args.getlist("name"), *request.args.getlist("name[]")] if n]
    project_id = request.args["project"]
    unavailable = {"version": 1, "available": False, "configurations": [], "warnings": []}
    if not names:
        return jsonify(unavailable)
    # it runs `qa batch --params` in the commit's artifacts
    if forbidden := require_project_access(None, project_id):
        return forbidden
    if agents.wanted(project_id, request.args.get('run_on')):
        # agents run the commit's code on their machines: we don't have it
        return jsonify({**unavailable, "agents": True})
    data = request.get_json(silent=True) or {}
    changes = data.get("changes") or {}
    if not isinstance(changes, dict):
        return jsonify({"error": "changes must be an object of parameter values"}), 400
    try:
        groups = list(data.get("groups") or [])
    except Exception as e:
        return jsonify({"error": f"Invalid groups: {e}"}), 400
    commit_id = request.args.get("commit")
    if not commit_id:
        return jsonify(unavailable)
    try:
        ci_commit = CiCommit.query.filter(CiCommit.project_id == project_id, CiCommit.hexsha.startswith(commit_id)).one()
    except NoResultFound:
        return jsonify("Sorry, the commit id was not found"), 404
    qatools_config = deepcopy(commit_qaboard_config(ci_commit))
    entrypoint = (qatools_config.get('project') or {}).get('entrypoint')
    if not entrypoint or not entrypoint_has_params_hook(ci_commit.repo_artifacts_dir / entrypoint):
        return jsonify(unavailable)
    if not runs_in_server(server_runner()):
        return jsonify({**unavailable, "warnings": [
            "This project describes its parameters with `params()`, but this QA-Board server doesn't run projects' code "
            f"itself (QABOARD_TUNING_RUNNER isn't local or celery). See {docs_link(DOCS)}"
        ]})
    try:
        files = [{"source": "qaboard", "path": f"{group}.yml", "location": get_groups_path(project_id, name=group), "exists": True} for group in groups]
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    sent, sent_errors = sent_batches_files(data.get("batches_files"))
    if sent_errors:
        return jsonify({"error": " ".join(sent_errors)}), 400
    if sent:
        sent_dir = Path(tempfile.mkdtemp(prefix="qaboard-sent-batches-"))
        @after_this_request
        def remove_sent(response):
            shutil.rmtree(sent_dir, ignore_errors=True)
            return response
        for idx, sent_file in enumerate(sent):
            sent_file["location"] = sent_dir / f"{idx}.yaml"
            sent_file["location"].write_text(sent_file.pop("content"), encoding="utf-8")
    files = [*commit_batches_files(ci_commit, qatools_config), *files, *sent]
    files_batches = [(f, read_batches_file(f)) for f in files]
    batches_paths = [f["location"] for f, batches in files_batches if batches is not None]

    # the batch files' contents are part of the key: users edit theirs
    cache_key = json.dumps({
        "commit": ci_commit.hexsha, "project": project_id, "names": names, "changes": changes,
        "files": [[str(f["path"]), batches] for f, batches in files_batches],
    }, sort_keys=True, default=str)
    now = time.monotonic()
    cached = PARAMS_CACHE.get(cache_key)
    if cached and now - cached[0] < PARAMS_CACHE_SECONDS:
        return jsonify({**cached[1], "cached": True})

    cwd = ci_commit.artifacts_dir
    # We run code from this folder, which comes from unauthenticated API calls
    try:
        check_storage_path(cwd)
    except UnsafePathError as e:
        return jsonify({"error": str(e)}), 400
    parent_including_cwd = [*list(reversed(list(cwd.parents))), cwd]
    envrcs = [f'source {quote(str(p / ".envrc"))}\n' for p in parent_including_cwd if (p / '.envrc').exists()]
    cmd = ' '.join([
        'qa',
        'batch',
        *list(itertools.chain.from_iterable((('--batches-file', quote(str(f))) for f in batches_paths))),
        '--params',
        # a qa older than --params would forward it to `qa run` and *run* the batch: with this, it only lists the inputs
        '--list-inputs',
        *(['--params-changes', quote(json.dumps(changes))] if changes else []),
        *('--batch=' + quote(n) for n in names),
    ])
    cmd = '\n'.join([*envrcs, cmd])
    logger.debug("Parameters of %s %s %s: %s", project_id, commit_id, names, cmd)
    collections_file = write_resolved_collections(files_batches, project_id)
    try:
        from ..local_jobs import qa_environment
        env = qa_environment(f"params-{uuid.uuid4()}", celery=False)
        if collections_file:
            env[RESOLVED_COLLECTIONS_ENV] = collections_file
        process = run_with_timeout(['bash', '-c', cmd], cwd=cwd, timeout=LIST_TESTS_TIMEOUT, env=env)
    except subprocess.TimeoutExpired:
        return jsonify({"error": f"params() took more than {LIST_TESTS_TIMEOUT}s: QA-Board stopped it."}), 504
    except OSError as e:
        return jsonify({"error": f"Could not run the project's params(): {e}"}), 500
    finally:
        if collections_file:
            Path(collections_file).unlink(missing_ok=True)
    try:
        process.check_returncode()
        described = json.loads(process.stdout)
        if not isinstance(described, dict):
            raise ValueError("not an object")
    except Exception:
        errors = re.findall(r'^Error: (.*)$', process.stderr, re.MULTILINE)
        if errors:
            error = errors[-1]
        elif process.returncode == 0:
            error = "The project's qa is too old for `qa batch --params`: upgrade qaboard where its artifacts run."
        else:
            error = process.stderr[-5000:] or process.stdout[-5000:]
        logger.info("Parameters of %s %s %s: %s", project_id, commit_id, names, error[-500:])
        return jsonify({"error": error}), 500
    if len(PARAMS_CACHE) >= PARAMS_CACHE_SIZE:
        PARAMS_CACHE.pop(next(iter(PARAMS_CACHE)))
    PARAMS_CACHE[cache_key] = (now, described)
    return jsonify(described)


# What makes a top-level mapping of a batch file a batch, rather than a value reused in batches, like
# `lab-db: &lab-db {linux: /mnt/lab, windows: //lab}`
BATCH_KEYS = (
    'inputs', 'tests', 'configs', 'configurations', 'configuration', 'database', 'platform', 'type', 'runner',
    'matrix', 'only', 'exclude', 'globs', 'glob', 'use_parent_folder',
)

def describe_batches(files_batches):
    """
    The batches and aliases people can run, from [(file, batches)] in the order `qa batch` reads the files:
    [{"name", "kind": "batch"|"alias", "files", "sources", "inputs"?: how many it lists, "batches"?: an alias's}].
    Like for `qa batch` the last file wins. Names that start with "." are templates, not listed.
    """
    defined, aliases = batch_definitions(files_batches)
    merged: Dict[str, Any] = {}
    for _, batches in files_batches:
        if batches:
            merged.update({k: v for k, v in batches.items() if isinstance(k, str)})
    described = []
    for name, files in defined.items():
        definition = merged.get(name)
        if not isinstance(definition, dict) or not any(key in definition for key in BATCH_KEYS):
            continue
        inputs = definition.get('inputs', definition.get('tests'))
        configurations = next((definition[k] for k in ('configs', 'configurations', 'configuration') if k in definition), None)
        described.append({
            "name": name,
            "kind": "batch",
            "files": [f["path"] for f in files],
            "sources": [f["source"] for f in files],
            **({"inputs": len(inputs)} if isinstance(inputs, (list, dict)) else {"inputs": 1} if isinstance(inputs, str) else {}),
            **({"configurations": len(configurations)} if isinstance(configurations, list) else {}),
            **({"type": str(definition['type'])} if definition.get('type') else {}),
        })
    for name, members in aliases.items():
        if not isinstance(name, str) or name.startswith('.'):
            continue
        members = [members] if isinstance(members, str) else members
        if not isinstance(members, (list, tuple)):
            continue
        described.append({
            "name": name,
            "kind": "alias",
            "batches": [str(b) for b in resolve_aliases(list(members), aliases)],
        })
    return described


def batch_definition(files_batches, name):
    """
    A batch's definition as `qa batch` reads it, to copy it to another file: the last file defining it wins, and its
    file's defaults (platform, database, configurations) apply when the batch doesn't set them. None if it's not a batch.
    """
    definition = None
    for _, batches in files_batches:
        if not batches or not isinstance(batches.get(name), dict):
            continue
        definition = dict(batches[name])
        if definition.get('type') != 'pipeline':
            for attr in ('platform', 'database', 'configurations', 'configs'):
                if attr in batches and attr not in definition:
                    definition[attr] = batches[attr]
    return definition


@app.route("/api/v1/tests/batches", methods=["POST"])
@login_required
@reads_only
def list_batches():
    """
    Lists the batches people can run on a commit: those of its batch files, and of QA-Board's shared and private files
    (`groups`). Returns {"batches": see describe_batches(), "files": the batch files and their status, "warnings"}.
    With ?definition=name, also that batch's "definition": see batch_definition().
    """
    project_id = request.args["project"]
    if forbidden := require_project_access(None, project_id):
        return forbidden
    data = request.get_json(silent=True) or {}
    for_agents = agents.wanted(project_id, data.get('run_on') or request.args.get('run_on'))
    if for_agents and not agents.takes_server_batches(project_id):
        # agents run the batches of the commit's own files, which we don't have: people type their names
        return jsonify({"batches": [], "files": [], "warnings": [], "agents": True, **({"definition": None} if request.args.get("definition") else {})})
    try:
        files = [{"source": "qaboard", "path": f"{group}.yml", "location": get_groups_path(project_id, name=group, create=False), "exists": True} for group in list(data.get("groups") or [])]
    except (ValueError, TypeError) as e:
        return jsonify({"error": f"Invalid groups: {e}"}), 400
    for f in files:
        f["exists"] = f["location"].exists()
    # nobody saved them yet: not an error
    files = [f for f in files if f["exists"]]

    warnings = []
    # for agents that also run the batches kept in QA-Board: those are listed; the commit's own are still typed
    # (`agents`: names that aren't listed are the commit's, not typos)
    commit_id = None if for_agents else request.args.get("commit")
    artifacts_dir = None
    if commit_id:
        try:
            ci_commit = CiCommit.query.filter(CiCommit.project_id == project_id, CiCommit.hexsha.startswith(commit_id)).one()
        except NoResultFound:
            return jsonify({"error": "The commit was not found"}), 404
        artifacts_dir = ci_commit.repo_artifacts_dir
        files = [*commit_batches_files(ci_commit, commit_qaboard_config(ci_commit)), *files]
    files_batches = [(f, read_batches_file(f)) for f in files]
    not_saved = [f"`{f['path']}`" for f in files if f["source"] == "commit" and f["status"] == "missing"]
    if not_saved:
        warnings.append(f"Not in this commit's artifacts (`{artifacts_dir}`): {', '.join(not_saved)}. Run `qa save-artifacts` on this commit: it saves the files listed in `inputs.batches`.")
    warnings.extend(f"Could not read `{f['path']}`: {f['error']}" for f in files if f["status"] == "invalid")
    definition = {}
    if request.args.get("definition"):
        definition = {"definition": batch_definition(files_batches, request.args["definition"])}
    return jsonify({
        **definition,
        "batches": describe_batches(files_batches),
        "files": [{"source": f["source"], "path": f["path"], "status": f["status"], **{k: f[k] for k in ("error", "batches") if k in f}} for f in files],
        "warnings": warnings,
        **({"agents": True} if for_agents else {}),
    })


# How many batches with submissions we look at for a project's history, and how many submissions we return
HISTORY_BATCHES = 200
HISTORY_LIMIT = 50

def tuning_history_entries(batches, user=None, limit=HISTORY_LIMIT):
    """
    The batches started from QA-Board, the most recent first, from [(batch, ci_commit)]: see history_entry().
    With `user`, only what they started.
    """
    entries = []
    for batch, ci_commit in batches:
        submissions = (batch.data or {}).get('submissions')
        if not isinstance(submissions, dict):
            continue
        for submission in submissions.values():
            if user and (not isinstance(submission, dict) or submission.get('user') != user):
                continue
            entry = history_entry(
                submission,
                batch_label=batch.label,
                commit_id=ci_commit.hexsha,
                branch=ci_commit.branch,
                message=(ci_commit.message or '').split('\n')[0][:120],
            )
            if entry:
                entries.append(entry)
    entries.sort(key=lambda e: e.get('created_at') or '', reverse=True)
    return entries[:limit]


@app.route("/api/v1/tuning/history", methods=["GET"])
@login_required
def tuning_history():
    """
    What people started from QA-Board in a project, on any commit, to start from it again: {"history": [...]}.
    ?scope=mine (default): what the user started, ?scope=all: everyone's.
    """
    from sqlalchemy import func
    project_id = request.args["project"]
    if not is_authorized_user(None, project_id):
        return forbidden_project(project_id)
    user = None
    if request.args.get("scope", "mine") != "all":
        try:
            user = safe_user_name(g.user['user_name'])
        except (ValueError, KeyError, TypeError):
            return jsonify({"history": []})
    batches = (
        db_session.query(Batch, CiCommit)
        .join(CiCommit, Batch.ci_commit_id == CiCommit.id)
        .filter(CiCommit.project_id == project_id, Batch.data.has_key('submissions'))  # noqa: W601
        .order_by(func.coalesce(Batch.latest_output_datetime, Batch.created_date).desc())
        .limit(HISTORY_BATCHES)
        .all()
    )
    return jsonify({"history": tuning_history_entries(batches, user=user)})


def _generate_batch_script(ci_commit, user, working_directory, command_id, batch_command, data):
    """Generate the qa_batch.sh script (shared across all runners)."""
    parent_including_cwd = [*list(reversed(list(working_directory.parents))), working_directory]
    envrcs = [f'source {quote(str(p / ".envrc"))}\n' for p in parent_including_cwd if (p / '.envrc').exists()]

    uploaded = ci_commit.uploaded_artifacts_dir is not None
    default_user = os.environ.get('QABOARD_DEFAULT_USER', 'qaboard')
    outputs_dir_prefix = str(ci_commit.outputs_dir).replace(f'/outputs/{default_user}/', f'/outputs/{user}/')
    script = "".join([
        "#!/bin/bash\n",
        # Helps users understand why they see no runs
        f'{EXIT_TRAP}\n',
        'export LC_ALL=en_US.utf8;\n',
        'export LANG=en_US.utf8;\n\n',
        'export MPLBACKEND=agg;\n',
        ('\n'.join(envrcs) + '\n') if envrcs else "",
        "set -xe\n\n",
        # without a shared storage, the batch fetches its copy of the artifacts
        "".join(f"{line}\n" for line in cd_lines(ci_commit, source_envrc=True)) if uploaded else f'cd {quote(str(working_directory))};\n',
        "\n",
        f"\nexport CI=true;\n",
        f"\nexport GIT_COMMIT={quote(ci_commit.hexsha)};\n",
        # the runs are the logged-in user's
        f"export QA_USER={quote(user)};\n",

        f"export QABOARD_TUNING=true;\n\n",
        # without a shared storage, runs save their files in their copy of the artifacts, then send them
        f"export QA_OUTPUTS_COMMIT={quote(outputs_dir_prefix)};\n\n" if not uploaded else "",
        f"export QATOOLS_CI_COMMIT_DIR={quote(str(ci_commit.outputs_dir))};\n\n" if not uploaded else "",
        f"export QA_BATCH_COMMAND_ID={quote(command_id)};\n",
        # this `qa batch` is the first: the runs of the commands it starts (e.g. pipeline steps) are its runs
        "unset QA_BATCH_ROOT_COMMAND_ID;\n\n",
        f"{batch_command};\n\n",
    ])
    return script


def _run_script(qa_batch_path, log_dir, command_id, celery=False, token=None):
    """
    Runs the bash script on the server, detached: it outlives the request (see local_jobs.py), with the server's
    environment minus its secrets, and its output appended to log_dir/log.txt.
    Returns the submission's {"status", "pid", "pgid", "host"}, and "exit_code" if it already ended.
    `token`: the batch's token (tokens.mint_for_batch), for runs that send their results over HTTP.
    """
    from ..local_jobs import start_detached, qa_environment
    return start_detached(qa_batch_path, log_dir, qa_environment(command_id, celery=celery, token=token))


def _dispatch_local(qa_batch_path, log_dir, command_id, ci_commit=None, token=None):
    """Run batch script locally, detached. It gets the broker if the project's runner may be celery."""
    from ..local_jobs import project_uses_celery
    return _run_script(qa_batch_path, log_dir, command_id, celery=project_uses_celery(ci_commit), token=token)


def _dispatch_celery(qa_batch_path, log_dir, command_id, token=None):
    """Run batch script locally, detached, with the broker's URL (in its environment, not in the script: it has the password)."""
    # if it's not set, `qa` uses qaboard/runners/celeryconfig.py's default (qaboard.yaml's runners.celery wins anyway)
    qaboard_host = os.environ.get('QABOARD_HOST', 'localhost')
    qaboard_protocol = os.environ.get('QABOARD_PROTOCOL', 'http')

    celery_env = "".join([
        f"export QABOARD_PROTOCOL={quote(qaboard_protocol)}\n",
        f"export QABOARD_HOST={quote(qaboard_host)}\n",
        f"export no_proxy={quote(f'{qaboard_host},proxy,rabbitmq,qaboard')}\n",
    ])
    with qa_batch_path.open("r") as f:
        content = f.read()
    content = content.replace("#!/bin/bash\n", f"#!/bin/bash\n{celery_env}", 1)
    with qa_batch_path.open("w") as f:
        f.write(content)
    return _run_script(qa_batch_path, log_dir, command_id, celery=True, token=token)


def parse_bsub_job_id(output: str):
    """Returns the job ID from bsub's output: "Job <1234> is submitted to queue <normal>." """
    match = re.search(r'Job <(\d+)> is submitted', output or '')
    return match.group(1) if match else None


def _dispatch_lsf(qa_batch_path, log_dir, user, ci_commit, do_optimize):
    """
    Run batch script via LSF job submission (SSH + bsub).
    Returns {"lsf_job_id", "queue"}. The job writes its output in log_dir/log.txt, and LSF its report in log_dir/log.lsf.txt.
    """
    # TODO: We use a bridge server to submit - ideally we should use
    #       some LSF API to do it, but their docs/auth are terrible. 
    qatools_config = ci_commit.project.data.get("qatools_config", {})
    lsf_config = qatools_config.get('runners', qatools_config).get("lsf", {})
    default_queue = lsf_config.get('queue', 'default')
    queue = lsf_config.get('long_queue', 'default') if do_optimize else default_queue

    # The command given to bsub is parsed again by a shell on the execution host, so it's quoted twice
    job_command = f'bash {quote(str(qa_batch_path))} &>> {quote(f"{log_dir}/log.txt")}'
    start_script = "\n".join([
        "#!/bin/bash",
        "set -xe",
        "",
        f'mkdir -p {quote(str(log_dir))}',
        f'bsub -q {quote(str(queue))} -o {quote(f"{log_dir}/log.lsf.txt")} -sp 4000 {quote(job_command)}',
    ])
    logger.debug("LSF start script: %s", start_script)

    start_path = log_dir / "start.sh"
    with start_path.open("w") as f:
        f.write(start_script)

    # raises if the user or path are not safe to use in the LSF bridge
    cmd = lsf_bridge_command(user, start_path)
    logger.info("Submitting to LSF: %s", cmd)
    out = subprocess.run(cmd, shell=True, encoding="utf-8", stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    logger.log(logging.INFO if out.returncode == 0 else logging.WARNING, "LSF submission (exit code %s): %s", out.returncode, out.stdout)
    if out.returncode != 0:
        # Users see this log in QA-Board
        append_log(log_dir, f"ERROR: Could not submit the job to LSF (exit code {out.returncode}):\n{out.stdout}\n")
    out.check_returncode()
    return {"lsf_job_id": parse_bsub_job_id(out.stdout), "queue": queue}


def _dispatch_kubernetes(qa_batch_path, log_dir, user_info, ci_commit, do_optimize, command_id, on_prepared=None, token=None):
    """
    Run the batch script on Kubernetes, in a "driver" pod (a 1-pod Job named qa-<command_id[:8]>-driver) that runs as
    the signed-in user (`user_info`, g.user), with the commit's runners.kubernetes (image, mounts...) as far as the
    server allows it, see backend/runner_jobs.py. Its `qa batch` starts the runs' Jobs with the pod's ServiceAccount
    (QABOARD_KUBERNETES_SERVICE_ACCOUNT), and stopping the batch deletes them all: they have the batch's command id.
    `on_prepared({"kubernetes_job", "namespace"})` is called before the job is submitted, to record it.
    Returns {"kubernetes_job", "namespace"}. The pod writes its output in log_dir/log.txt, and so do we if it can't start.
    `do_optimize`: the pod has no deadline either way, `qa optimize` runs as long as its experiment.
    """
    from ..runner_jobs import submit_driver
    return submit_driver(qa_batch_path, log_dir, user_info, ci_commit, command_id, on_prepared=on_prepared, token=token)


def find_commit(project_id, hexsha):
    return (CiCommit.query
            .filter(CiCommit.project_id == project_id, CiCommit.hexsha.startswith(hexsha))
            .order_by(CiCommit.id)
            .first())


def lookup_commit(project_id, hexsha):
    """
    The project's commit to start a batch on: the one with this id, else the only one whose id starts with it.
    Returns (commit, None), or (None, ({error, errors, warnings}, HTTP status)) saying why we can't find it.
    """
    exact = CiCommit.query.filter(CiCommit.project_id == project_id, CiCommit.hexsha == hexsha).first()
    if exact is not None:
        return exact, None
    matches = (CiCommit.query
               .filter(CiCommit.project_id == project_id, CiCommit.hexsha.startswith(hexsha))
               .order_by(CiCommit.id)
               .limit(3)
               .all())
    if len(matches) == 1:
        return matches[0], None
    if matches:
        shown = len(hexsha) + 6
        message = (f"Several commits of {project_id} start with {hexsha} ({', '.join(c.hexsha[:shown] for c in matches[:2])}...): "
                   "give more of the commit id.")
        status = 400
    else:
        message = (f"QA-Board doesn't know the commit {hexsha} in {project_id}. Was it pushed, and did its CI run `qa` on it "
                   "(e.g. `qa save-artifacts`)? If the CI is still running, try again when it saved the artifacts.")
        status = 404
    return None, ({"error": message, "errors": [message], "warnings": []}, status)


# A batch can't stand for more batches than this, e.g. with aliases of aliases
MAX_RESOLVED_BATCHES = 10_000

def resolved_batches(names, aliases) -> List[str]:
    """resolve_aliases(), with a limit: sent batch files are untrusted. Raises ValueError."""
    try:
        resolved = list(itertools.islice(resolve_aliases(names, aliases), MAX_RESOLVED_BATCHES + 1))
    except RecursionError: # older qaboard packages, whose resolve_aliases didn't stop
        raise ValueError("The aliases refer to each other.")
    if len(resolved) > MAX_RESOLVED_BATCHES:
        raise ValueError(f"The aliases stand for more than {MAX_RESOLVED_BATCHES} batches: check that they don't refer to each other.")
    return resolved


# Batch files sent with a request (`qa batch --commit --batches-file`)
MAX_SENT_BATCHES_FILES = 20
MAX_SENT_BATCHES_FILE_SIZE = 1024 * 1024

def sent_batches_files(value):
    """
    The batch files sent with a request, [{"path", "content"}], as files like commit_batches_files' (source "sent").
    `qa batch` reads them after the commit's files and QA-Board's: they win when they define the same batches.
    Returns (files, errors).
    """
    if value is None:
        return [], []
    if not isinstance(value, list):
        return [], ["`batches_files` should be a list of {path, content}."]
    if len(value) > MAX_SENT_BATCHES_FILES:
        return [], [f"Too many batch files ({len(value)}): send at most {MAX_SENT_BATCHES_FILES}."]
    files, errors = [], []
    for sent in value:
        path = sent.get('path') if isinstance(sent, dict) else None
        content = sent.get('content') if isinstance(sent, dict) else None
        if not isinstance(path, str) or not isinstance(content, str) or not batches_file_copy_parts(path) or len(path) > 512 or '\0' in path or not is_utf8(path) or not is_utf8(content):
            errors.append(f"Invalid batch file {str(path)[:100]!r}: each of `batches_files` should be {{path, content}}, as text.")
            continue
        if len(content.encode('utf-8')) > MAX_SENT_BATCHES_FILE_SIZE:
            errors.append(f"The batch file {path} is too large: at most {MAX_SENT_BATCHES_FILE_SIZE // 1024 // 1024} MB.")
            continue
        batches_file = {"source": "sent", "path": path, "content": content, "location": None, "exists": True}
        # unlike the commit's files, users can fix them before starting
        if read_batches_file(batches_file) is None:
            errors.append(f"Could not read the batches in {path}: {batches_file.get('error', 'it should define a mapping of batches')}")
            continue
        files.append(batches_file)
    return files, errors


def is_utf8(text: str) -> bool:
    """False for strings we can't write, e.g. with lone surrogates (JSON allows "\\ud800")"""
    try:
        text.encode('utf-8')
        return True
    except UnicodeEncodeError:
        return False


def load_batches(ci_commit, project_id, groups, sent=()):
    """
    Merges the batches defined in the commit's batches files, in the custom groups and in the files sent with the
    request (sent_batches_files), to check them.
    Returns (merged_batches, errors, defined, files): `defined` says which files define each batch, see batch_definitions(),
    and `files` are the files we could read, in the order `qa batch` should read them.
    """
    errors = []
    # the commit's files as in its qaboard.yaml, the custom groups as users see them in QA-Board
    files = [f for f in commit_batches_files(ci_commit, commit_qaboard_config(ci_commit)) if f["exists"]]
    for group in groups:
        try:
            files.append({"source": "qaboard", "path": f"{group}.yml", "location": get_groups_path(project_id, name=group), "exists": True})
        except ValueError as e:
            errors.append(str(e))
    files.extend(sent)
    merged_batches: Dict[str, Any] = {}
    files_batches = []
    for batches_file in files:
        batches = read_batches_file(batches_file)
        if batches is None:
            errors.append(f"Could not read the batches in {batches_file['path']}: {batches_file.get('error', 'it should define a mapping of batches')}")
            continue
        files_batches.append((batches_file, batches))
        merged_batches = merge(batches, merged_batches)
    merged_batches['aliases'] = merged_batches.get('aliases', merged_batches.get('groups', {})) or {} # backward-compat
    defined, _ = batch_definitions(files_batches)
    return merged_batches, errors, defined, [f for f, _ in files_batches]


def pipeline_batches(batches, merged_batches):
    # FIXME:  handle pipelines. replace with a generic solution.
    for b in list(batches):
        batch_context = merged_batches.get(b, {}) or {}
        if not isinstance(batch_context, dict) or batch_context.get('type', " ") != 'pipeline':
            continue
        for key in batch_context.keys():
            if key.lower() in ['configuration', 'configurations', 'configs']:
                for step in batch_context.get(key, []) or []:
                    if isinstance(step, dict) and 'batch' in step.keys():
                        step_config = step.get('batch')
                        if isinstance(step_config, str): batches.append(step_config)
                        elif isinstance(step_config, list): batches = batches + [b for b in step_config if isinstance(b, str)]
                        batches = resolved_batches(batches, merged_batches['aliases'])
    return batches


# Where the snapshot of the batches is, in the submission's folder
SNAPSHOT_FILE = "batches.yaml"

def snapshot_label(batches_file):
    """How the snapshot names the file a batch comes from"""
    if batches_file["source"] == "qaboard":
        return f"{batches_file['path']} (in QA-Board)"
    if batches_file["source"] == "sent":
        return f"{batches_file['path']} (sent with qa batch --commit)"
    return batches_file["path"]


def write_batches_snapshot(files, names, config, log_dir, command=None, when=None):
    """
    Writes the batches that will run in the submission's folder: the definitions as they are now, from the files
    `qa batch` would read (load_batches), filtered to what runs (qaboard/batch_snapshot.py). `qa batch` reads it:
    users see what ran, and can run it again, even after the files change.
    Returns (its path, a summary for the submission: {batches, aliases, files, inputs}).
    """
    from qaboard.batch_snapshot import snapshot, header_lines
    contents = [(snapshot_label(f), read_batches_file(f)) for f in files]
    allow_duplicates = bool((config.get('inputs') or {}).get('allow_duplicate_batches')) if isinstance(config.get('inputs'), dict) else False
    result = snapshot(names, contents, allow_duplicates, header=header_lines(names, command=command, when=when))
    path = Path(log_dir) / SNAPSHOT_FILE
    path.write_text(result["yaml"], encoding="utf-8")
    return path, {k: result[k] for k in ("batches", "aliases", "files", "inputs")}


def batches_file_copy_parts(path) -> List[str]:
    """Where a batch file is copied, under the submission's batches/<source>/: paths can be absolute, go up, or be Windows paths."""
    return [part for part in re.split(r'[/\\]', str(path)) if part not in ("", "..", ".") and not re.fullmatch(r'[a-zA-Z]:', part)]


def check_tuning_search(tuning_search) -> list:
    if not isinstance(tuning_search, dict):
        return ["The tuning parameters are missing."]
    search_type = tuning_search.get('search_type', 'grid')
    parameter_search = tuning_search.get('parameter_search')
    if search_type == 'optimize':
        try:
            optim_config = yaml.load(parameter_search or '', Loader=yaml.SafeLoader)
        except Exception as e:
            return [f"The automated tuning configuration is not valid YAML: {e}"]
        if not isinstance(optim_config, dict):
            return ["The automated tuning configuration should be a YAML mapping, with an `objective`, an `evaluations` budget and a `search_space`."]
        # the same checks as `qa optimize`, with the same messages as the web app's (which link to the same docs)
        from qaboard.optimization import check_config
        return check_config(optim_config, docs=docs_link('/docs/auto-optimization'))
    if search_type not in ('grid', 'sampler'):
        return [f"Unknown search type: {search_type}"]
    if parameter_search is None:
        return []
    params = parameter_search if isinstance(parameter_search, list) else [parameter_search]
    if not all(isinstance(p, dict) for p in params):
        return ["The tuning parameters should be a mapping of parameters to the values to try, or a list of them."]
    return []


def with_defaults(data, user_name=None):
    """
    A request to start a batch, with the defaults of the web app's form for what API clients (`qa batch --commit`) leave out:
    the shared and the user's private batches, a batch without tuning, no overwriting of existing runs.
    `selected_group` can also be a list of batches, like `qa batch a b`.
    """
    data = dict(data) if isinstance(data, dict) else {}
    if data.get('groups') is None:
        data['groups'] = [SHARED_BATCHES_FILE, *([user_name] if user_name else [])]
    tuning_search = data.get('tuning_search')
    if tuning_search is None:
        data['tuning_search'] = {"search_type": "grid", "parameter_search": {}}
    elif isinstance(tuning_search, dict) and tuning_search.get('search_type', 'grid') != 'optimize' and tuning_search.get('parameter_search') is None:
        # `qa batch` needs it
        data['tuning_search'] = {"search_type": "grid", **tuning_search, "parameter_search": {}}
    data.setdefault('overwrite', False)
    return data


def selected_batches(data):
    """The batches a request selects (`selected_group`: a name, or a list of names), and errors."""
    selected = data.get('selected_group')
    names = selected if isinstance(selected, list) else [selected]
    if not all(isinstance(n, str) or n is None for n in names):
        return [], ["`selected_group` should be the name of a batch, or a list of names."]
    names = [n.strip() for n in names if n and n.strip()]
    return names, [] if names else ["Select the batch of inputs to run on."]


def check_tuning_request(ci_commit, data, user_name=None):
    """
    Checks a request to run a batch from QA-Board, before we start anything.
    Returns {errors, warnings, artifacts, batches, definitions, batches_files}: with errors we don't start.
    `definitions` says in which files the batches that would run are defined: [{"name", "files", "sources"}].
    """
    from .commit import commit_artifacts_info
    errors, warnings = [], []
    data = with_defaults(data, user_name)
    project_config = ci_commit.project.data.get("qatools_config")
    config = ci_commit.data.get("qatools_config") or project_config
    if not config:
        errors.append("QA-Board doesn't know this project's configuration: run `qa save-artifacts` or `qa batch` on this commit, with qaboard.yaml.")
        config = {}

    # where the server runs `qa batch`, if anywhere
    # (the web app says why nothing runs it in its own words, before people fill the form: runner_problems)
    refused = runner_refusal()
    runner_problems = [refused] if refused else []
    if problem := refused or runner_unsupported(ci_commit, server_runner()):
        errors.append(problem)

    label = str(data.get('batch_label') or '').strip()
    if not label:
        errors.append("Give a name to the batch.")
    elif label in ('default',) and data.get('tuning_search', {}).get('search_type') == 'optimize':
        warnings.append("Automated tuning creates one batch per iteration: give it a more specific name than \"default\".")

    platforms = config.get('inputs', {}).get('platforms') if isinstance(config.get('inputs'), dict) else None
    if isinstance(platforms, list):
        # the web app shows them as {name, label}
        platforms = [str(p.get('name')) if isinstance(p, dict) else str(p) for p in platforms]
        if data.get('platform') and platforms and str(data['platform']) not in platforms:
            errors.append(f"Unknown platform {data['platform']!r}. Available in qaboard.yaml: {', '.join(platforms)}")

    errors.extend(check_tuning_search(data.get('tuning_search')))

    # with where the docs explain how QA-Board can recreate them (the CLI says it)
    artifacts = {**commit_artifacts_info(ci_commit), "recreate_docs": docs_link(RECREATE_ARTIFACTS_DOCS)}
    if not artifacts["ok"]:
        problems = " ".join(artifacts.get("problems", []))
        if artifacts.get("recreate") and not artifacts.get("recreate_errors"):
            warnings.append(f"The artifacts are missing: {problems} When you start, QA-Board will first ask {artifacts['recreate']} to recreate them.")
        else:
            warnings.append(f"The artifacts are missing: {problems} When you start, QA-Board will try to restore them from the source code, but not build outputs (e.g. binaries)."
                            + ("" if artifacts.get("recreate_errors") else f" To rebuild them, QA-Board can ask your CI: set `recreate_artifacts` in qaboard.yaml ({artifacts['recreate_docs']})."))
    # e.g. files listed in the manifests are missing: the runs may not need them
    warnings.extend(f"{w} Runs that need them will fail." for w in artifacts.get("warnings", []))
    for error in artifacts.get("recreate_errors", []):
        warnings.append(f"qaboard.yaml: {error}")

    entrypoint = config.get('project', {}).get('entrypoint') if isinstance(config.get('project'), dict) else None
    if entrypoint and artifacts["ok"] and not (ci_commit.repo_artifacts_dir / entrypoint).exists():
        warnings.append(f"The project's entrypoint ({entrypoint}) is not in the artifacts: runs will likely fail. Check `artifacts` in qaboard.yaml.")

    batches, definitions, batches_files = [], [], []
    selected, selected_errors = selected_batches(data)
    errors.extend(selected_errors)
    groups = data.get('groups') or []
    if not isinstance(groups, list):
        errors.append("`groups` should be a list.")
        groups = []
    sent, sent_errors = sent_batches_files(data.get('batches_files'))
    errors.extend(sent_errors)
    if selected:
        merged_batches, batches_errors, defined, batches_files = load_batches(ci_commit, ci_commit.project_id, groups, sent)
        warnings.extend(batches_errors)
        try:
            batches = resolved_batches(selected, merged_batches['aliases'])
            batches = pipeline_batches(batches, merged_batches)
        except ValueError as e:
            errors.append(str(e))
            batches = []
        definitions, _ = definitions_of(batches, defined)
        # `qa batch` also accepts wildcards (batch-*), and input paths (semi-deprecated)
        unknown = [b for b in batches if b not in defined and not fnmatch.filter(defined, b)]
        as_inputs = [b for b in unknown if '/' in b or '.' in b]
        unknown = [b for b in unknown if b not in as_inputs]
        if as_inputs:
            warnings.append(f"Not defined as batches, so they will be used as input paths: {', '.join(as_inputs)}")
        if unknown and not artifacts["ok"]:
            # the batches files are in the artifacts: starting restores them first, then checks again
            warnings.append(f"Can't check the batch {', '.join(unknown)} until the artifacts are back.")
        elif unknown:
            names = sorted(defined)
            hint = f" Defined: {', '.join(names[:20])}{'...' if len(names) > 20 else ''}" if names else " No batches are defined: check `inputs.batches` in qaboard.yaml, and that the batches files are in the artifacts."
            errors.append(f"Unknown batch{'es' if len(unknown) > 1 else ''}: {', '.join(unknown)}.{hint}")
    return {
        "errors": errors,
        "warnings": warnings,
        "artifacts": artifacts,
        "batches": batches,
        "definitions": definitions,
        "batches_files": batches_files,
        # those of the errors that say that nothing runs batches from here (webapp/src/batchSituation.js says it first)
        "runner_problems": runner_problems,
    }


@app.route("/api/v1/commit/<hexsha>/batch/check", methods=["POST"], strict_slashes=False)
@login_required
def check_tuning(hexsha):
    """Validates a request to start a batch, without starting it. Returns {errors, warnings, artifacts}."""
    project_id = request.args["project"]
    ci_commit, not_found = lookup_commit(project_id, hexsha)
    if not_found:
        return jsonify(not_found[0]), not_found[1]
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Send the request as a JSON object.", "errors": ["Send the request as a JSON object."], "warnings": []}), 400
    if agents.wanted(project_id, data.get('run_on')):
        return jsonify(check_agent_request(project_id, with_defaults(data, g.user.get('user_name'))))
    check = check_tuning_request(ci_commit, data, user_name=g.user.get('user_name'))
    return jsonify({k: v for k, v in check.items() if k in ("errors", "warnings", "artifacts", "batches", "definitions", "runner_problems")})


@app.route("/api/v1/commit/<hexsha>/batch", methods=["POST"], strict_slashes=False)
@login_required
def start_tuning(hexsha):
    """
    Request that we run extra tests for a given project.
    """
    project_id = request.args["project"]

    if forbidden := require_project_access(None, project_id):
        return forbidden
    # its runs would be refused: the server's runs of the day, or the person's of the month (backend/limits.py)
    if refused := limits.batch_refusal(getattr(g.get('actor'), 'user', None)):
        return refused
    # We run as the logged-in user, ignoring data['user']
    try:
        user = safe_user_name(g.user['user_name'])
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    ci_commit, not_found = lookup_commit(project_id, hexsha)
    if not_found:
        return jsonify(not_found[0]), not_found[1]
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Send the request as a JSON object.", "errors": ["Send the request as a JSON object."], "warnings": []}), 400
    # the project's team runs its batches: an agent of theirs takes the request (backend/agents.py)
    if agents.wanted(project_id, data.get('run_on')):
        return start_with_agent(ci_commit, with_defaults(data, user_name=user), user)
    # before anything is restored or written
    if refused := runner_refusal():
        return jsonify({"error": refused, "errors": [refused], "warnings": [], "reason": Reason.NO_SERVER_RUNNER}), 400

    # API clients (`qa batch --commit`) get the web app's defaults
    data = with_defaults(data, user_name=user)
    check = check_tuning_request(ci_commit, data, user_name=user)
    restored_message, artifacts_restored = None, False
    if not check["artifacts"]["ok"]:
        # We never run from missing artifacts: e.g. without its qaboard.yaml, a subproject's runs would be saved in the parent project
        try:
            restored = ci_commit.ensure_artifacts(user=g.user)
        except ArtifactsUnavailable as e:
            db_session.add(ci_commit)
            db_session.commit()
            return jsonify(e.to_dict()), 409
        db_session.add(ci_commit)
        db_session.commit()
        # the batches files come from the artifacts
        restored_message = restored["message"] if restored else None
        artifacts_restored = True
        check = check_tuning_request(ci_commit, data, user_name=user)
    if check["errors"]:
        return jsonify({"error": " ".join(check["errors"]), "errors": check["errors"], "warnings": check["warnings"]}), 400

    # Now that we updated the last_output_datetime, the artifacts won't be deleted again until a little while
    ci_commit.latest_output_datetime = datetime.datetime.now(datetime.timezone.utc)
    batch = ci_commit.get_or_create_batch(data['batch_label'])
    db_session.add(ci_commit)
    db_session.commit()

    # We store in this directory the scripts used to run this new batch, as well as the logs
    # We may instead want to use the folder where this batch's results are stored
    # Or even store the metadata in the database itself...

    # FIXME: if the output directory includes "{user}", we will use the current user (qaboard)
    # but it's likely better to use the user that requested the tuning
    batch_dir = user_batch_dir(batch.batch_dir, user)
    # We write scripts in the batch's folder, and run code from the artifacts folder
    try:
        check_storage_path(batch_dir)
        check_storage_path(ci_commit.artifacts_dir)
    except UnsafePathError as e:
        return jsonify({"error": str(e)}), 400
    if not batch.batch_dir_override:
        batch.batch_dir_override = str(batch_dir)
        db_session.add(batch)
        db_session.commit()

    mkdir_for_everyone(batch_dir)

    command_id = str(uuid.uuid4())
    # Each batch started from QA-Board has its own scripts and logs
    created_at = clock.utcnow()
    log_dir = submission_dir(batch_dir, created_at, command_id)
    mkdir_for_everyone(log_dir)

    working_directory = ci_commit.artifacts_dir

    # This will make us do automated tuning, versus a single manual batch
    # one of server_runner.RUNNERS: runner_refusal() refused the others
    runner = server_runner()
    do_optimize = data['tuning_search'].get('search_type') == 'optimize'
    batches_names, _ = selected_batches(data)
    if do_optimize:
        # we write somewhere the optimization search configuration
        # it needs to be accessed from LSF so we can't use temporary files...
        # A Kubernetes pod without a shared storage gets the files of the submission's folder (runner_jobs.driver_files):
        # its experiment can't be resumed when it starts again
        optimize_dir = log_dir if driver_without_storage(ci_commit, runner) else batch_dir
        config_path = optimize_dir / 'optim-config.yaml'
        # qa optimize saves the search there as it goes, and resumes from it when the experiment starts again
        checkpoint_path = optimize_dir / 'optuna-journal.log'
        config_option = f"--config-file {quote(str(config_path))} --checkpoint {quote(str(checkpoint_path))}"
        with config_path.open("w") as f:
            f.write(data['tuning_search']['parameter_search'])
    else:
        config_option = f"--tuning-search {quote(json.dumps(data['tuning_search']))}"

    # we know the batch names: the snapshot is the only batch file `qa batch` reads
    snapshot_path, snapshot_summary = write_batches_snapshot(
        check["batches_files"], batches_names, commit_qaboard_config(ci_commit), log_dir,
        when=created_at.isoformat() + 'Z',
    )

    overwrite = "--action-on-existing run" if data["overwrite"] in ("on", True) else "--action-on-existing sync"
    batch_command = " ".join([
        "qa",
        f"--platform {quote(str(data['platform']))}" if "platform" in data else "",
        f"--label {quote(str(data['batch_label']))}",
        "optimize" if do_optimize else "batch",
        f"--batches-file {quote(str(snapshot_path))}",
        *(f"--batch {quote(name)}" for name in batches_names),
        # f"--runner=local", # uncomment if testing from Samsung SIRC where LSF is the default
        config_option,
        f"{overwrite} --no-wait" if not do_optimize else '',
    ])
    qa_batch_script = _generate_batch_script(ci_commit, user, working_directory, command_id, batch_command, data)
    logger.info("Starting the batch %s of %s: %s", command_id, ci_commit, batch_command)
    logger.debug("Its script, in %s: %s", working_directory, qa_batch_script)
    qa_batch_path = log_dir / "qa_batch.sh"
    with qa_batch_path.open("w") as f:
        f.write(qa_batch_script)

    submission = {
        "id": command_id,
        "created_at": created_at.isoformat() + 'Z',
        "user": user,
        "runner": runner,
        "command": batch_command,
        "log_dir": str(log_dir),
        # where the batches are defined: the command reads copies of the batch files
        "batch": " ".join(batches_names),
        "definitions": check["definitions"],
        # what the snapshot of the batches has (SNAPSHOT_FILE in log_dir), and what the form had: to start it again
        "batches_snapshot": {**snapshot_summary, "path": SNAPSHOT_FILE},
        # what the form had, to start it again (Run again in the logs, Start from a previous batch in the form)
        "request": submission_request({**data, "selected_group": batches_names}),
        # local/celery: `qa batch` runs detached on the server, LSF/kubernetes: `qa batch` is an LSF job/a pod
        "status": "submitting",
    }
    record_submission(batch, submission)
    db_session.add(batch)
    # It runs code: recorded before it starts, with the submission, then with how it went
    event = audit('batch.start', 'batch', batch.id, batch.label, project_id=ci_commit.project_id, meta={
        "commit": ci_commit.hexsha,
        "batch_label": str(data['batch_label']),
        "runner": runner,
        "search_type": data['tuning_search'].get('search_type'),
        # the submission's scripts and logs: SNAPSHOT_FILE says which inputs, qa_batch.sh which command
        "command_id": command_id,
        "artifacts_restored": artifacts_restored,
        "batches": capped(batches_names),
        "groups": capped(data.get('groups') or []),
        "definitions": capped(check["definitions"], items=20),
        "platform": data.get('platform'),
        "overwrite": data["overwrite"] in ("on", True),
        **fingerprint(data['tuning_search']),
        "status": "submitting",
    })
    db_session.commit()

    # Before we start: with the local runner, runs can end before the dispatch returns
    notification = notify_when_done(data, command_id, ci_commit, batch, user, do_optimize)

    try:
        # runs without a shared storage, or on servers that require tokens, send results with a token of the user
        token = tokens.mint_for_batch(g.get('actor'), ci_commit, command_id, runner, batch_label=str(data['batch_label']), log_dir=log_dir, until_stopped=do_optimize, optimize=do_optimize)
        if runner == 'lsf':
            submission.update(_dispatch_lsf(qa_batch_path, log_dir, user, ci_commit, do_optimize))
            submission["status"] = "submitted"
        elif runner == 'kubernetes':
            def record_driver(driver):
                # before it's submitted: the batch can be stopped whatever happens next
                submission.update(driver)
                record_submission(batch, submission)
                db_session.add(batch)
                db_session.commit()
            submission.update(_dispatch_kubernetes(qa_batch_path, log_dir, g.user, ci_commit, do_optimize, command_id, on_prepared=record_driver, token=token))
            submission["status"] = "submitted"
        elif runner == 'celery':
            # status: "submitted" while it runs, "done"/"failed" if it ended already
            submission.update(_dispatch_celery(qa_batch_path, log_dir, command_id, token=token))
        elif runner == 'local':
            submission.update(_dispatch_local(qa_batch_path, log_dir, command_id, ci_commit, token=token))
        else:
            raise RuntimeError(f"Unknown runner: {runner}")
    except Exception as e:
        submission["status"] = "failed"
        # its token is of no use
        tokens.revoke_batch_tokens([command_id], reason="its batch failed to start")
        if isinstance(e, subprocess.CalledProcessError):
            submission["exit_code"] = e.returncode
        else:
            submission["error"] = str(e)
    # `qa batch` may have updated the batch meanwhile
    db_session.refresh(batch)
    record_submission(batch, submission)
    db_session.add(batch)
    update_meta(event, status=submission["status"], **capped({k: submission[k] for k in ("exit_code", "error") if k in submission}))
    db_session.commit()

    if submission["status"] == "failed":
        cancel_batch_notification(db_session, command_id, "The batch failed to start")
        # what `qa batch` wrote, and why it waited (e.g. its Kubernetes pod was pending)
        error_log = startup_logs(log_dir) or submission.get("error", "Failed to start batch")
        return jsonify({"error": error_log, "cmd": runner, "submission": submission}), 500
    return jsonify({"cmd": runner, "stdout": "OK", "submission": submission, "warning": restored_message, "notification": notification})


def check_agent_request(project_id, data):
    """
    Like check_tuning_request, for a batch an agent of the project would run: the server has neither the commit's
    files nor its inputs, the agent reads the batches in its checkout. {errors, warnings, artifacts, batches, definitions}
    """
    errors = agents.check_request(data)
    runner_problems = [problem] if (problem := agents.refusal(project_id, data.get('run_on'))) else []
    errors += runner_problems
    if data.get('batches_files') and not agents.takes_server_batches(project_id):
        errors.append("The project's agents only run the batches of the commit's own batch files: commit the ones you send, "
                      "or who runs an agent starts it with --server-batches.")
    if not uploads.enabled(project_id):
        # an agent's disk isn't ours: its runs send their files. Said before anything is cloned or built there
        errors.append(f"Agents' runs send their files to QA-Board, which doesn't take them for {project_id}: {uploads.disabled_message()}")
    names, _ = selected_batches(data)
    serving = [a for a in agents.serving(project_id) if a['online'] and agents.named(data.get('run_on')) in (None, a['name'])]
    online = [a['name'] for a in serving]
    # with every agent busy (e.g. a CI job running the batch it was started for), the project's CI can start another
    idle = [a['name'] for a in serving if not a['busy']]
    warnings = [f"An agent of the project runs it ({', '.join(online[:3])}), from its own copy of the repository: the batches are the commit's."] if online else []
    ci = None if idle or errors or agents.named(data.get('run_on')) else agent_dispatch.available(project_id)
    if ci:
        warnings = [f"A CI job runs it: QA-Board starts {ci['label']}, which takes the time a job takes to start there. The batches are the commit's."]
    return {"errors": errors, "warnings": warnings, "artifacts": {"ok": True}, "batches": names, "definitions": [], "agents": online, "dispatch": bool(ci),
            "runner_problems": runner_problems}


def start_with_agent(ci_commit, data, user):
    """The batch waits for an agent of the project: recorded like the batches we start, with nothing on our disk"""
    check = check_agent_request(ci_commit.project_id, data)
    if check["errors"]:
        return jsonify({"error": " ".join(check["errors"]), "errors": check["errors"], "warnings": check["warnings"]}), 400
    if agents.waiting_of(g.actor.user.id, ci_commit.project_id) >= agents.MAX_WAITING:
        message = f"{agents.MAX_WAITING} batches you started in {ci_commit.project_id} already wait for an agent: wait for them to start."
        return jsonify({"error": message, "errors": [message], "warnings": [], "reason": Reason.RATE_LIMITED}), 429
    batch = ci_commit.get_or_create_batch(data['batch_label'])
    db_session.add(ci_commit)
    db_session.commit()
    command_id = str(uuid.uuid4())
    created_at = clock.utcnow()
    names, _ = selected_batches(data)
    submission = {
        "id": command_id,
        "created_at": created_at.isoformat() + 'Z',
        "user": user,
        "runner": "agent",
        "batch": " ".join(names),
        "request": submission_request({**data, "selected_group": names}),
        # submitted once an agent took it (agents.claim), then done or failed
        "status": "submitting",
        "agent_status": agents.WAITING,
    }
    record_submission(batch, submission)
    db_session.add(batch)
    batch_request = agents.create_request(ci_commit, batch, data, g.actor.user, command_id)
    audit('batch.start', 'batch', batch.id, batch.label, project_id=ci_commit.project_id, meta={
        "commit": ci_commit.hexsha, "batch_label": str(data['batch_label']), "runner": "agent",
        "search_type": data['tuning_search'].get('search_type'), "command_id": command_id,
        "batches": capped(names), "platform": data.get('platform'), "overwrite": data["overwrite"] in ("on", True),
        **fingerprint(data['tuning_search']), "status": "waiting",
    })
    db_session.commit()
    if check["dispatch"]:
        # no agent is free: the project's CI workflow is the agent, started for this batch
        problem = agent_dispatch.dispatch(batch_request)
        if problem:
            agents.end(batch_request, agents.FAILED, problem)
            db_session.commit()
            return jsonify({"error": problem, "errors": [problem], "warnings": []}), 502
        workflow = agent_dispatch.label(agent_dispatch.for_project(ci_commit.project_id))
        batch_request.request = {**batch_request.request, "dispatched": workflow}
        agents._update_submission(batch_request, dispatched=workflow)
        db_session.commit()
    # (who runs it was said when the request was checked)
    return jsonify({"cmd": "agent", "stdout": "OK", "submission": submission, "warning": None})


def notify_when_done(data, command_id, ci_commit, batch, user, do_optimize):
    """
    We email users when the batch's runs end (for now everyone gets them, clients can send notify: false).
    Returns what the web app tells users: {"channel", "recipient"} or {"error"}, or None without email.
    """
    if data.get('notify', 'email') not in ('email', True):
        return None
    if do_optimize:
        # not supported yet: its iterations are separate batches, between them no runs are pending
        return None
    notification, error = request_batch_notification(
        db_session, command_id, ci_commit, batch, user,
        email=g.user.get('email'),
        data={
            "source": "webapp",
            "label": data['batch_label'],
            "selected_group": " ".join(selected_batches(data)[0]),
            "platform": data.get('platform'),
        },
    )
    if error:
        return {"error": error}
    return {"channel": "email", "recipient": notification.recipient}
