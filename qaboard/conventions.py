"""
The conventions about where QA-Board stores results.
"""
import os
import re
import json
import string
import hashlib
from pathlib import Path

from . import bucket_inputs
from .git import git_show
from . import pipelines


# Text of an input's metadata that filters read as a number ("800", " 1e-3 ", "-0.5"), as YAML and CSVs often give them:
# batch files' comparisons (iterators.match), the server's (input_collections.match_sql), its facets and ranges.
# A regular expression for Python (re.ASCII) and PostgreSQL. Exponents of 1-3 digits: PostgreSQL's numeric can't hold
# "1e999999". Not NaN, Infinity, "1,000" or hex. Its spaces are ASCII's, written out: PostgreSQL's \s also matches
# Unicode's in most locales, and its numeric then refuses the text. The database's triggers have a copy: changing it
# needs a migration (backend/backend/inputs/metadata_sync.py).
NUMERIC_TEXT = r"^[ \t\n\r\f\v]*[-+]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][-+]?[0-9]{1,3})?[ \t\n\r\f\v]*$"


# Which $VARIABLES of the environment paths in qaboard.yaml get: True for all of them, else the names allowed. The
# server allows only those its admins list (backend/backend/config.py): there, qaboard.yaml is whatever its senders
# wrote, and the environment is the server's own, with its secrets. Set once when the backend is imported, never by `qa`.
EXPAND_ENVIRONMENT_VARIABLES: bool | frozenset = True
ENVIRONMENT_VARIABLE = re.compile(r'\$(\w+|\{([^}]*)\})')


def expand_variables(location: str) -> str:
  """os.path.expandvars, with only the variables EXPAND_ENVIRONMENT_VARIABLES allows"""
  allowed = EXPAND_ENVIRONMENT_VARIABLES
  if allowed is True:
    return os.path.expandvars(location)
  def replace(match):
    name = match.group(2) if match.group(2) is not None else match.group(1)
    return os.environ[name] if allowed and name in allowed and name in os.environ else match.group(0)
  return ENVIRONMENT_VARIABLE.sub(replace, location)


class PathFormatter(string.Formatter):
  """
  str.format for qaboard.yaml's paths: {subproject.name} and {subproject.parts[0]}, but no private attribute
  ({project.__class__...} reaches any module's globals, e.g. os.environ).
  """
  def get_field(self, field_name, args, kwargs):
    # the attributes: what isn't between [] (those index what the values hold)
    attributes = re.sub(r'\[[^\]]*\]', '', field_name).split('.')[1:]
    if any(attribute.startswith('_') for attribute in attributes):
      raise ValueError(f"Paths in qaboard.yaml can't use private attributes: {{{field_name}}}")
    return super().get_field(field_name, args, kwargs)


def location_from_spec(spec: str | dict | os.PathLike, interpolation_vars: dict | None = None) -> Path:
  if isinstance(spec, dict):
    # Mounts are often called differently on linux and windows
    mount_flavor = 'windows' if os.name == 'nt' else 'linux'
    try:
      location = spec[mount_flavor] if mount_flavor in spec else spec["path"]
    except Exception:
      raise ValueError(f"Expected a key named {mount_flavor} or path in {spec}.")
  else:
    location = spec
  location = expand_variables(os.fspath(location))
  if interpolation_vars:
    location = PathFormatter().format(str(location), **interpolation_vars)
  # a database of inputs in a bucket (s3://bucket/folder): the folder that stands for it here (qaboard/bucket_inputs.py)
  from .bucket_inputs import location as bucket_location
  return bucket_location(location) or Path(location)


# `qa run` says where the run it is doing is saved, to the code it runs and what that code starts: qaboard.start_run()
# must not start that run again (qaboard/active_run.py)
RUN_DIR_VARIABLE = 'QABOARD_RUN_DIR'

# The token QA-Board gives the runs of a batch it starts (tokens.mint_for_batch in backend/backend/tokens.py): runners forward it to the
# machines and pods that run them, unlike other secrets (qaboard/runners/env.py)
BATCH_TOKEN_PREFIX = 'qab_bat_'

# `storage: upload` (or QA_STORAGE=upload): results are sent to the server over HTTP, see qaboard/upload.py
UPLOAD_STORAGE = 'upload'

def is_upload_storage(storage) -> bool:
  """Whether storage settings (`storage` in qaboard.yaml, $QA_STORAGE) say to send results to the server, not to save them in a folder it reads"""
  return isinstance(storage, str) and storage.strip().lower() == UPLOAD_STORAGE


def ci_project() -> str | None:
  """The project of runs created without a qaboard.yaml, from the environment: QA_PROJECT, else the CI's repository"""
  return os.environ.get('QA_PROJECT') or os.environ.get('GITHUB_REPOSITORY') or os.environ.get('CI_PROJECT_PATH') or None


# How the server names its rows (runs, inputs, collections...): an integer id, or a public id (16 characters of a-z and
# 2-7). Servers with api.hide_integer_ids answer with public ids only, `id` included (backend/backend/integer_ids.py):
# code reads ids as either, never as an int. ID_HEADER says it to the server: older `qa` are refused there.
PUBLIC_ID = re.compile(r'^[a-z2-7]{16}$')
ID_HEADER = ('X-QABoard-Ids', 'public')


def is_id(value) -> bool:
  """An id the server gave: an integer id or a public id"""
  if isinstance(value, bool):
    return False
  return isinstance(value, int) or (isinstance(value, str) and PUBLIC_ID.match(value) is not None)


# --- exports that agents write (qaboard/export_agent.py; the server: backend/backend/export_agents.py, api/export_agents.py) ---
# the name of a folder agents export to (`qa agent run --export-to NAME=FOLDER`): what people choose in the export dialog
EXPORT_ROOT_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')


class ExportFailure:
  """
  What an agent says of a file of an export it didn't write: {to, file, step, code, error}. `step` is one of
  backend/backend/export_problems.py STEPS ('download': getting it, 'copy': writing it, 'crop'); `code` an errno name
  (its disk), a storage's code (the bucket it downloaded from), or one of these
  """
  REFUSED_FILE = 'refused_file'                                # the server doesn't send the file (403)
  GONE = 'gone'                                                # the file isn't there anymore (404)
  UNSAFE_PATH = 'UnsafePathError'                              # a name the agent doesn't write: outside its folder
  STEPS = ('download', 'copy', 'crop', 'folder')


class Reason:
  """
  Why the server refuses what clients send: the `reason` of its JSON errors, {"error": <for people>, "reason": <for
  programs>}. The server answers with these (backend/uploads.py UploadError, api/outputs.py, api/commit_artifacts.py,
  api/batch.py) and qa compares them (qaboard/http_client.py `ResultsError.reason`): change them on both sides at once.
  The sign-in and access refusals (missing_scope, missing_role...) are backend/auth's, explained in qaboard/credentials.py.
  """
  # --- projects (backend/backend/projects.py): 403s with a `hint` that says what to do ---
  PROJECT_CREATE_DENIED = 'project_create_denied'              # the project doesn't exist, and projects.create doesn't let the sender create it
  PROJECT_ARCHIVED = 'project_archived'                        # the project is archived: it takes no new results
  # 429, with `limit`, `per` ("minute", "day", "month") and `retry_after` (seconds, also in Retry-After): too many requests
  # this minute (limits.requests_per_minute: wait), or no more new runs of the project today (limits.runs_per_day), of
  # the person this month (limits.runs_per_person_month, `scope` "person") or of the server today
  # (limits.runs_per_day_total, `scope` "server"). Longer than http_client.MAX_RETRY_AFTER: not worth waiting for, say it
  RATE_LIMITED = 'rate_limited'
  # --- the run or the project can't send files ---
  UPLOADS_DISABLED = 'uploads_disabled'                        # the server takes no files (QABOARD_UPLOAD_ROOT), or not this project's
  UPLOADS_UNSUPPORTED_PROJECT = 'uploads_unsupported_project'  # the project has a folder named like the server's runs folder
  NO_SHARED_STORAGE = 'no_shared_storage'                      # the server reads no folder runs name: set `storage: upload`
  UPLOADS_FOLDER = 'uploads_folder'                            # results saved directly in the folder of uploaded files
  INVALID_RUN = 'invalid_run'                                  # the run's names can't be folders' names
  # --- exports (backend/api/export_files.py) ---
  NO_SHARED_PATHS = 'no_shared_paths'                          # people don't open the server's folders (storage.shared_paths): exports are zips, not folders
  NO_ARCHIVES = 'no_archives'                                  # the server keeps no zips to prepare: no exports folder, nor uploads' folder
  EXPORT_DESTINATION_OFF = 'export_destination_off'            # the server doesn't offer this destination (storage.export_destinations): /api/v1/config's `exports.destinations` says which it does
  UNKNOWN_WINDOWS_SHARE = 'unknown_windows_share'              # a Windows path on no share the server maps (QABOARD_PATH_MAPPINGS): `shares` lists those it knows
  FOLDER_NOT_WRITABLE = 'folder_not_writable'                  # links into a folder the server can't write in: copies, made as the user, may work
  # an export made later (backend/backend/api/exports.py), and its zip's download
  EXPORT_NOT_READY = 'export_not_ready'                        # 409: the export is still being made: nothing to download yet
  EXPORT_FAILED = 'export_failed'                              # 409: the export failed (`error` says why): nothing to download
  EXPORT_GONE = 'export_gone'                                  # 410: the export was deleted, or expired (`deleted_at`, `expired`), or its zip is gone
  NOT_A_ZIP = 'not_a_zip'                                      # 409: the export isn't a zip to download (it went to a bucket, a team machine...)
  EXPORT_TOKEN = 'export_token'                                # 403: only the token an agent got with the export it claimed, for that export while it writes it
  NO_EXPORTS_BUCKET = 'no_exports_bucket'                      # the project connected no bucket for exports (Admin → Storage)
  NO_EXPORT_AGENT = 'no_export_agent'                          # the export's agent doesn't exist, has no such folder (--export-to), or isn't running
  # --- the run's public id, that qa chooses (qaboard/public_ids.py) ---
  # not 16 characters of a-z and 2-7, only digits, or another run's: one answer for all, it says nothing of other runs. qa sends the run again without it
  INVALID_PUBLIC_ID = 'invalid_public_id'
  # 409: `qa sync` sends a run later, and another attempt of it started since: the server keeps that one (backend/attempts.py)
  NEWER_ATTEMPT = 'newer_attempt'
  NOT_UPLOADED = 'not_uploaded'                                # the run (or commit's artifacts) is in a shared storage, not sent
  # a commit's artifacts were sent by someone else: only they, the project's owners and its service accounts replace them
  ARTIFACTS_OWNED = 'artifacts_owned'
  NOT_RUNNING = 'not_running'                                  # the run ended: its files and progress don't change anymore
  PROXY_MISCONFIGURED = 'proxy_misconfigured'                  # nginx didn't check the token first: its configuration misses a snippet
  METRICS_EXIST = 'metrics_exist'                              # run.log_metrics() of metrics the run returned, without overwrite
  LOCAL_CHANGES_NOT_ALLOWED = 'local_changes_not_allowed'      # a patch of the run's local changes, above runs.local_changes
  # --- one file ---
  INVALID_PATH = 'invalid_path'
  INVALID_SIZE = 'invalid_size'
  INCOMPLETE = 'incomplete'                                    # the body ended before its Content-Length
  DIGEST_REQUIRED = 'digest_required'                          # no X-Content-SHA256
  DIGEST_MISMATCH = 'digest_mismatch'
  TOO_LARGE = 'too_large'                                      # 413, with `max_file_size`
  STORAGE_FULL = 'storage_full'                                # 507
  QUOTA_EXCEEDED = 'quota_exceeded'                            # 507: a storage quota of the user in the project, the user, the project or its group, with `scope` (member, user, project, group), `place`, `limit`, `used`, `needed`
  BUCKET_REFUSED = 'bucket_refused'                            # the project's bucket (Admin → Storage) refused a file, or can't be reached
  PATH_CONFLICT = 'path_conflict'                              # a file where there is a folder, or the other way
  OFFSET_MISMATCH = 'offset_mismatch'                          # 409 with the file's `size`: send it whole, or from there
  # --- a commit's artifacts ---
  INVALID_COMMIT = 'invalid_commit'
  UNKNOWN_COMMIT = 'unknown_commit'
  DELETED = 'deleted'
  # --- batches started from the web app ---
  NO_SERVER_RUNNER = 'no_server_runner'                        # QABOARD_TUNING_RUNNER unset: the server starts no batches
  # --- batch tokens (tokens.mint_for_batch in backend/backend/tokens.py) ---
  BATCH_TOKEN_REQUIRED = 'batch_token_required'                # only the batch's own token sends its log
  INVALID_LOG_DIR = 'invalid_log_dir'
  BATCH_TOKEN_LIMITED = 'batch_token_limited'                  # a batch's token only changes its batch (commit + label; a redo's runs) of its project, reads what runs need
  # --- api.hide_integer_ids (backend/backend/integer_ids.py) ---
  CLIENT_OUTDATED = 'client_outdated'                          # 409: this qa reads ids as integers, the server sends public ids: upgrade
  # --- maintenance (backend/backend/maintenance.py; nginx answers the last two too, services/nginx/) ---
  # Answered with `retry_after` (seconds, also in Retry-After), maybe a `message` from the admins. qa keeps trying the
  # requests whose failure loses results for a while (http_client.MAINTENANCE_WAIT), the web app shows one banner.
  READ_ONLY = 'read_only'                                      # 503: the server is in read-only mode (maintenance.read_only): changes are refused, reads work
  UNAVAILABLE = 'unavailable'                                  # 502/503/504: the server or its database isn't answering (nginx when the backend is down, the backend when its database is)
  MAINTENANCE = 'maintenance'                                  # 503: an admin put the whole server in maintenance (nginx's flag file): nothing answers


# Refusals whose fix the server says (`hint`), e.g. whom to ask to create the project: qa shows it as is
SERVER_HINTED_REFUSALS = (Reason.PROJECT_CREATE_DENIED, Reason.PROJECT_ARCHIVED)
# Refusals that say it all in their error: nothing to fix on the sender's side
SERVER_LIMITS = (Reason.RATE_LIMITED,)
# The server is under maintenance or down for a while: the same request works later (qaboard/http_client.py)
MAINTENANCE_REASONS = (Reason.READ_ONLY, Reason.UNAVAILABLE, Reason.MAINTENANCE)
# Why the server refuses runs that send their files (fix: UPLOAD_FIX)...
UPLOAD_REFUSALS = (Reason.UPLOADS_DISABLED, Reason.UPLOADS_UNSUPPORTED_PROJECT, Reason.INVALID_RUN)
# ...or runs that say where they saved them, to a server without a storage shared with runs (storage.shared_folders).
# qa run, qa batch, start_run() and qa upload say it with what to do (storage_fix); in CI, `qa` fails
STORAGE_REFUSALS = (*UPLOAD_REFUSALS, Reason.NO_SHARED_STORAGE)
# For who runs the proxy in front of the server, when it refuses files for their size
PROXY_LIMIT_DOCS = "https://samsung.github.io/qaboard/docs/backend-admin/uploads#limits"
# Why the server takes no more file of a run: the uploader stops asking (qaboard/upload.py)
RUN_FILES_REFUSALS = (Reason.UPLOADS_DISABLED, Reason.NOT_UPLOADED, Reason.NOT_RUNNING, Reason.PROXY_MISCONFIGURED, Reason.QUOTA_EXCEEDED)
# Why the server has no artifacts of a commit to give (qaboard/commit_artifacts.py): none to fetch, not an error
NO_ARTIFACTS = (Reason.NOT_UPLOADED, Reason.DELETED, Reason.UNKNOWN_COMMIT)
UPLOAD_FIX = ("Set `storage` in qaboard.yaml (or QA_STORAGE) to a folder the server reads too, at the same path as this machine: its administrators know which. "
              "Or ask them to accept files (QABOARD_UPLOAD_ROOT: https://samsung.github.io/qaboard/docs/backend-admin/uploads#enable). "
              "If your organization has a site package (qaboard-site-...), install it: it says where results are saved.")


# What qa says of a no_shared_storage refusal: the server's error ends with a fix too (backend/storage.py
# NO_SHARED_FOLDERS), that storage_fix says more precisely. Not two fixes one after the other
NO_SHARED_STORAGE_WHY = "This QA-Board server has no storage shared with runs: they send it their files."


def storage_refusal(reason: str | None, error: str | None) -> str | None:
  """The server's `error` of a refusal in STORAGE_REFUSALS, without a fix: storage_fix says it after"""
  if reason == Reason.UPLOADS_DISABLED and error:
    # backend/uploads.py disabled_message: "<why>. Save results in a storage shared with it, or ask..."
    return error.partition(' Save results in a storage')[0]
  return NO_SHARED_STORAGE_WHY if reason == Reason.NO_SHARED_STORAGE else error


def storage_fix(reason: str | None, environ=None) -> str | None:
  """What to do about a refusal in STORAGE_REFUSALS: where the project saves its runs (qaboard.yaml or QA_STORAGE)"""
  if reason in UPLOAD_REFUSALS:
    return UPLOAD_FIX
  if reason != Reason.NO_SHARED_STORAGE:
    return None
  environ = os.environ if environ is None else environ
  qa_storage = environ.get('QA_STORAGE')
  if qa_storage and not is_upload_storage(qa_storage):
    # it wins over qaboard.yaml
    return "Unset QA_STORAGE, or set QA_STORAGE=upload: runs then send their files to the server."
  # `storage: upload` wins over a storage the site's settings name, where removing `storage` doesn't
  return "Set `storage: upload` in qaboard.yaml (or QA_STORAGE=upload): runs then send their files to the server."


def namespace_for(project_config: dict, environ=None) -> str | None:
  """
  The namespace to put a project.name without one in: project.namespace, else $QABOARD_NAMESPACE. None for names that
  have one (`group/repo`), or when neither is set.
  """
  environ = os.environ if environ is None else environ
  name = project_config.get('name')
  if not isinstance(name, str) or '/' in name.strip('/'):
    return None
  namespace = project_config.get('namespace') or environ.get('QABOARD_NAMESPACE') or ''
  namespace = str(namespace).strip().strip('/')
  return namespace or None


def names_no_storage(storage) -> bool:
  """Whether `storage` in qaboard.yaml only says how long results are kept (`garbage`), not where: they're then where they'd be without it"""
  return isinstance(storage, dict) and set(storage) == {'garbage'}


def storage_setting(config: dict | None, qa_storage: str | None = None):
  """
  The storage setting that applies to a project, for `qa` and the server alike: $QA_STORAGE, else `storage` in
  qaboard.yaml (or the site's), where `ci_root`, its former name, wins (like config.storage_roots). None if none.
  """
  config = config or {}
  storage = config.get('storage')
  return qa_storage or config.get('ci_root') or (None if names_no_storage(storage) else storage) or None


def sends_files(config: dict | None, qa_storage: str | None = None) -> bool:
  """Whether shared runs send their files to the server over HTTP: `storage: upload`, or no storage setting at all"""
  setting = storage_setting(config, qa_storage)
  return not setting or is_upload_storage(setting)


def get_settings(inputs_type, config):
  config_inputs = config.get('inputs', {})  
  config_inputs_types = config_inputs.get('types', {})
  if inputs_type == pipelines.PIPELINE_TYPE and inputs_type not in config_inputs_types and pipelines.engine(config) == 'builtin':
    # QA-Board's pipelines work without any setup: their input is a name, PIPELINE (qaboard/pipelines.py)
    return pipelines.default_settings(config_inputs)
  if inputs_type != 'default' and inputs_type not in config_inputs_types:
    error = f'Unknown input type {inputs_type}: it is not defined in your qaboard.yaml'
    from .ui import error as show_error
    known = ', '.join(sorted(config_inputs_types)) or 'none'
    hint = f"Define it in inputs.types, or use one of: {known}"
    if inputs_type == pipelines.PIPELINE_TYPE: # projects that run pipelines in their own run() define it
      hint = f"To run pipelines with QA-Board, {pipelines.OPT_IN}. Or define it in inputs.types"
    show_error(error, hint=hint)
    raise ValueError(error)
  settings = {
    **config_inputs,
    **config_inputs_types.get(inputs_type, {}),
    "type": inputs_type,
  }
  if 'globs' not in settings:
    settings['globs'] = settings.get('glob')
  return settings



# Batches files read after the others (theirs win), listed with the system's path separator: how `qa agent run
# --server-batches` adds the batches people keep in QA-Board to the commit's own, without knowing which those are
EXTRA_BATCHES_FILES = 'QA_EXTRA_BATCHES_FILES'


def with_extra_batches_files(files):
  import os
  extra = [Path(p) for p in os.environ.get(EXTRA_BATCHES_FILES, '').split(os.pathsep) if p]
  # (once: `qa optimize` passes its files on to the `qa batch` of each evaluation, which reads the variable too)
  return [*files, *(p for p in extra if p not in [Path(f) for f in files])] if extra else files


def batches_files(config, batch_paths, project, subproject, root_qatools):
  if root_qatools:
    assert bool(config) ^ bool(batch_paths)

  paths = []
  if config:
    config_inputs = config.get('inputs', {})
    # "batches" is preferred, but we want to stay backward compatible
    paths = config_inputs.get('groups', config_inputs.get('batches')) or []
  elif batch_paths:
    paths = batch_paths

  if not paths:
    return paths
  if not (isinstance(paths, list) or isinstance(paths, tuple)):
    paths = [paths]
  paths = [location_from_spec(p, {"project": project, "subproject": subproject}) for p in paths]

  if any(['*' in str(paths)]):
    from itertools import chain
    from glob import iglob
    # no chdir: the cwd is process-wide, the server calls us from many threads
    paths = list(chain.from_iterable([iglob(str(path), root_dir=root_qatools) for path in paths]))
  return paths

def slugify(s : str, maxlength=32):
  # lowercased and shortened to 63 bytes
  slug = s.lower()
  if maxlength:
    slug = slug[:(maxlength - 1)]
  # everything except 0-9 and a-z replaced with -. 
  slug = re.sub('[^0-9a-z.=]', '-', slug)
  slug = re.sub('-{2,}', '-', slug)
  # No leading / trailing -.
  # if len(slug) > 1: # empty config: -
  #   slug = slug.strip('-') 
  slug = slug.strip('-') 
  return slug

def slugify_hash(s, maxlength=32):
  if not isinstance(s, str):
    s_to_slugify = json.dumps(s, sort_keys=True)
  else:
    s_to_slugify = s
  if len(s_to_slugify) < maxlength:
    return slugify(s_to_slugify, maxlength)
  s_hash = make_hash(s)[:8]
  return f"{s_hash}-{slugify(s_to_slugify[-(maxlength-8):], maxlength=None)}"


def deserialize_config(configuration: str) -> list:
  if configuration == '-':
    return []
  configurations: list = []
  configuration_part = ''

  is_windows = os.name == 'nt'
  for token in configuration.split(':'):
    # FIXME: For users that work locally on Windows,
    #        we take care of the special case "base:C://Users:delta"
    #        Ideally we should provide configs via `qa -c config1 -c C://file` and avoid this issue...
    if is_windows and not configuration_part and token[0] in ['\\', '/']:
      maybe_absolute_path = configurations[-1] + token if configurations else token
      if os.path.exists(maybe_absolute_path):
        configurations[-1] = maybe_absolute_path
        continue

    # FIXME: Same issue here: we started with ":"-separated arrays of configs
    #        Of course, hell breaks loose when we try to use json...
    maybe_start_of_json = token.startswith('{')
    if not configuration_part and not maybe_start_of_json:
      configurations.append(token)
    else:
      configuration_part = f"{configuration_part}:{token}" if configuration_part else token
      try:
        configurations.append(json.loads(configuration_part))
        configuration_part = ''
      except Exception:
        # It's not perfect: we should deal with quoting...
        # For now let's say using "{" or "}" is discouraged as part of config strings
        # Again, the better fix is not to do this ":"-separated serialization in the first place
        if configuration_part.count('{') == configuration_part.count('}'):
          configurations.append(configuration_part)
          configuration_part = ''
        else:
          pass
  if configuration_part:
      configurations.append(configuration_part)
  return configurations


def serialize_config(configurations: list | str) -> str:
  if not configurations:
    return '-'
  if isinstance(configurations, str):
    return configurations
  configurations = [json.dumps(c, sort_keys=True) if isinstance(c, dict) else (c if c is not None else "null") for c in configurations]
  configuration = ":".join(configurations)
  return configuration


def pretty_hash(params_str, maxlen=20):
  """Best effort attempt at making a human-readable name from tuning parameters"""
  params_hash = make_hash(params_str)
  params_hash_pretty = params_str.replace(",","_")
  for char in "\\{}:[] \r\n\"/":
    params_hash_pretty = params_hash_pretty.replace(char,"")
  if len(params_hash_pretty) > maxlen:
    params_hash_pretty = params_hash[:8] + '-' + re.sub("[a-zA-Z_]+", lambda x: x.group(0)[-2:], params_hash_pretty)
  if len(params_hash_pretty) > maxlen:
    params_hash_pretty = params_hash_pretty[-10:] + '-' + params_hash[:10]
  return params_hash_pretty



def make_hash(obj):
  params_s = json.dumps(obj, sort_keys=True)
  return hashlib.md5(params_s.encode()).hexdigest()



def get_commit_dirs(commit, repo_root: Path | None=None) -> Path:
  # If there is no git data we store outputs in the current working directory,
  # or at the project root if using subprojects...
  # FIXME: on Windows the trick of returning an absolute path and have some_path / get_commit_dirs()
  #        be equal to get_commit_dirs() doesn't work...
  if not commit:
    if repo_root is None:
      raise ValueError("Not enough information about the commit to know where to store its data.")
    return repo_root.resolve()
  if isinstance(commit, str): # commit hexsha passed as string
    # we want to resolve the full hash if we weren't passed it already
    if re.match(r"[0-9a-f]{40}", commit):
      commit_id = commit
    else:
      try:
        commit_id = git_show(format='%H', reference=f"{commit}^{{commit}}") # a tag's commit, not the tag
      except Exception:
        if repo_root is None:
          raise ValueError("Not enough information about the commit to know where to store its data.")
        # if we run within an artifact directory, we're not in a git repo, so "git show" will fail.
        from .ui import warning
        warning(f"Could not resolve the commit {commit} locally: qa doesn't know where to store its artifacts and runs, and uses {repo_root.resolve()}.")
        return repo_root.resolve()
  else: # likely a gitpython Commit object...
    commit_id = commit.hexsha
  return commit_dir_name(commit_id)


def commit_dir_name(commit_id: str) -> Path:
  """A commit's folder under its project's, in the storage. git hex hashes are size 40. For us 16 should be plenty enough..."""
  return Path(f'{commit_id[:2]}/{commit_id[2:16]}')


# backward compatibility: projects' CI scripts and runs import it
def get_commit_ci_dir(ci_dir, commit):
  return ci_dir / get_commit_dirs(commit)


def batch_folder_name(label: str | None) -> Path:
  return Path('output') if label == 'default' else Path('output') / slugify_hash(label)



def batch_dir(outputs_commit, batch_label, save_with_ci=False):
  from qaboard.config import is_ci, subproject
  batch_folder = batch_folder_name(batch_label)
  return outputs_commit / batch_folder if (is_ci or save_with_ci) else subproject.resolve() / batch_folder

def make_batch_dir(outputs_commit, batch_label, platform, configurations, extra_parameters, save_with_ci):
  return batch_dir(outputs_commit, batch_label, save_with_ci)

def batch_conf_dir_name(platform, configurations, extra_parameters) -> str:
  full_configurations = [platform] if platform != 'lsf' else []
  full_configurations.extend([*configurations, extra_parameters])
  return slugify_hash(full_configurations, maxlength=16)

def make_batch_conf_dir(outputs_commit, batch_label, platform, configurations, extra_parameters, save_with_ci):
  return (
    batch_dir(outputs_commit, batch_label, save_with_ci) /
    batch_conf_dir_name(platform, configurations, extra_parameters)
  )

def run_dir_in_commit(batch_label, platform, configurations, extra_parameters, rel_input_path, database, config) -> Path:
  """Where `qa run` saves a run, relative to its commit's outputs directory (or the project's, for local runs)"""
  # forwarded arguments (qa run -i input --some-arg) are not part of the run's directory
  extra_parameters = {k: v for k, v in (extra_parameters or {}).items() if k != 'forwarded_args'}
  return (
    batch_folder_name(batch_label) /
    batch_conf_dir_name(platform, configurations or [], extra_parameters) /
    output_dirs_for_input_part(Path(rel_input_path), Path(database), config)
  )

# The folder of runs whose input is the database itself (`--input .`, `use_parent_folder` with a file directly in the
# database...). Never the configuration's folder: it has the runs on every other input, that a run cleaning its folder would
# delete. The "_" can't come from another input's name (slugify_hash). Also used by the server (backend/models/TestInput.py)
DATABASE_INPUT_DIR = '_database'

def output_dirs_for_input_part(input_path, database, config):
    if input_path.name: # not Path('.'), that has no suffix to remove either
        input_dir = Path(slugify_hash(input_path.with_suffix('').as_posix(), maxlength=70))
    else:
        input_dir = Path(DATABASE_INPUT_DIR)
    if config.get('outputs', {}).get('output_dir_uses_database'):
        url = bucket_inputs.url_of(database)
        if url:
            # in a bucket: named by the bucket and its folder, not by where this machine keeps them
            input_dir = Path(*url[len(bucket_inputs.SCHEME):].split('/')) / input_dir
        elif not database.is_absolute():
            input_dir = database / input_dir
        else:
            input_dir = database.relative_to(database.anchor) / input_dir
    return input_dir
