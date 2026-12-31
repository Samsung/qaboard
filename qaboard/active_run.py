"""
Runs created from your own code, without `qa run`: training loops, notebooks, evaluation scripts, test suites.

    import qaboard as qb

    with qb.start_run(input="train/coco-mini", configs=["resnet50", {"lr": 1e-3}], batch="lr-sweep") as run:
      for step, batch in enumerate(loader):
        run.log({"train/loss": train_step(batch)}, step=step)     # a point of a series, at each step
      run.log_metrics({"mAP": evaluate(model)})                  # the run's metrics
      torch.save(model.state_dict(), run.output_dir / "model.pt")  # its files

The run shows in the web app like a `qa run`: same identity (project, commit, batch, input, configurations), same
folder conventions (qaboard/conventions.py, qaboard/attempts.py), same files (run.json, metrics.json, log.txt,
manifest.outputs.json), plus its series (qaboard/series.py). Design: docs/rfcs/python-sdk-runs.md.

How it talks to the server: logging only changes memory and files. A background thread tells the server what the
run looks like *now* (its metrics and parameters so far) every few seconds, and `finish()` what it looks like in the
end. There is no queue of events to replay: when the server is away, the next message that gets through says
everything, and the last one alone creates the run. When none gets through, the run's folder keeps that last one,
sent later by `qa sync <folder>` (qaboard/unsent.py). So logging never waits for the network, and never fails
because of it. Series never go through the server: the web app reads them from the run's folder.
"""
import atexit
import datetime
import functools
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
import time
import traceback
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from types import MappingProxyType
from fnmatch import fnmatchcase
from typing import Any, Literal
from collections.abc import Callable, Iterable, Mapping, Sequence

from . import attempts, bucket_inputs, heartbeat, input_previews, local_changes, process_exit, stopped, storage_quota, system_metrics
from .commit_artifacts import folder_hash
from .conventions import run_dir_in_commit, slugify, get_settings, is_id, RUN_DIR_VARIABLE, STORAGE_REFUSALS, storage_fix, storage_refusal, ci_project, Reason
from .credentials import default_server, may_send_to
from .metrics import DEFINITIONS_FILE, METRICS_FILE, declared_metrics, is_badge, merge_definitions, normalize, read_definitions_file, read_metrics_file, with_default_direction
from .payloads import results_payload, sent_input_metadata, serialize_path
from .public_ids import new_public_id, is_public_id
from .http_client import FINAL_RETRY_DELAYS
from .input_collections import CollectionInput
from .matching import INPUT_REGION
from .run_annotations import told
from .results import ResultsError, Run, outcome_text, _request, _script_source
from .targets import KEY as MISSED, as_reasons, describe, misses, split_reasons
from .series import NOT_AXES, Point, SeriesWriter, as_number, read_series
from . import media as media_module
from .reporting import RunReporter

# How often the series' files are written and the server told about the run, in seconds, at least
FLUSH_INTERVAL = 2.0
SYNC_INTERVAL = 10.0
# When the server doesn't answer, we ask less and less often, up to this
MAX_SYNC_INTERVAL = 120.0
# (connect, read) timeouts: a training doesn't start, or end, minutes late because the server is away
TIMEOUT = (5.0, 30.0)
SUMMARIES = ('last', 'min', 'max', 'mean', 'none')
# Only the run sets them, like for `qa run`
RESERVED_METRICS = ('is_failed', 'compute_time')
# What the server accepts (backend/api/outputs.py): longer names and texts would be refused with everything sent with them
MAX_NAME_LENGTH = 200
OFFLINE_VALUES = ('1', 'true', 'yes', 'on')

def _same(value: Any) -> Any:
  return value


def _parse_step(step: Any, method: str) -> int | None:
  """A step given to run.log() and co.: an integer, also as a numpy integer or 3.0. Raises TypeError"""
  if step is None or (isinstance(step, int) and not isinstance(step, bool)):
    return step
  try:
    number = as_number(step)
  except TypeError:
    raise TypeError(f"run.{method}(step=...) is an integer, not {step!r}") from None
  if isinstance(step, bool) or number != int(number):
    raise TypeError(f"run.{method}(step=...) is an integer, not {step!r}")
  return int(number)


# The runs started and not finished, the latest last
_active: list['ActiveRun'] = []
_active_lock = threading.Lock()
_hooks_installed = False


def _say(message: str) -> None:
  print(f"qaboard: {message}", file=sys.stderr)


def current_run() -> 'ActiveRun | None':
  """The run started last with `start_run()` and not finished, for code that logs from deep inside a library. None without one."""
  with _active_lock:
    return _active[-1] if _active else None


def jsonable(value: Any) -> Any:
  """What we send or save as JSON: plain data, paths as texts, numpy scalars as numbers, no NaN"""
  if isinstance(value, Mapping):
    return {str(k): jsonable(v) for k, v in value.items()}
  if isinstance(value, (set, frozenset)):
    # in a stable order: configurations make the run's identity and its folder
    return sorted((jsonable(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))
  if isinstance(value, (list, tuple)):
    return [jsonable(v) for v in value]
  if isinstance(value, Path):
    return serialize_path(value)
  if isinstance(value, float):
    return value if math.isfinite(value) else None
  if value is None or isinstance(value, (str, bool, int)):
    return value
  if hasattr(value, 'tolist'): # numpy arrays and scalars
    try:
      return jsonable(value.tolist())
    except Exception:
      pass
  if hasattr(value, 'item'):
    try:
      return jsonable(value.item())
    except Exception:
      pass
  return str(value)


# Its name until December 2026. `qa` processes that started before an upgrade import it when their run ends
# (load_what_the_end_uses in qa.py): without it, they lose the run's results. To remove once none can be left.
_jsonable = jsonable


def metric_value(key: str, value: Any) -> Any:
  """A metric's value (after qaboard.metrics.normalize): a finite number, a boolean, a short text, a badge or None"""
  if value is None or isinstance(value, (str, bool)):
    return value
  if is_badge(value):
    return jsonable(value)
  try:
    number = as_number(value)
  except TypeError:
    raise TypeError(f"{key}: metrics are numbers, booleans, texts or None, not {type(value).__name__}: save other data as files in the run's folder") from None
  return number


def checked_metrics(values: Mapping[str, Any]) -> dict[str, Any]:
  """
  The metrics log_metrics() saves, after qaboard.metrics.normalize. Raises ValueError and TypeError for names and values
  that can't be metrics.
  """
  cleaned: dict[str, Any] = {}
  for key, value in values.items():
    if not key:
      raise ValueError("run.log_metrics(): metrics' names are not empty")
    if key in RESERVED_METRICS:
      raise ValueError(f"run.log_metrics(): the run sets {key} itself: use run.fail() to say it failed")
    if len(key) > MAX_NAME_LENGTH:
      raise ValueError(f"run.log_metrics(): metrics' names have at most {MAX_NAME_LENGTH} characters: {key[:40]!r}...")
    cleaned[key] = metric_value(key, value)
  return cleaned


def _open(path: Path, mode: int) -> None:
  if os.name == 'nt':
    return
  try:
    current = os.stat(path).st_mode
    if current & mode != mode:
      os.chmod(path, current | mode)
  except OSError:
    pass


def _mkdir_shared(directory: Path) -> None:
  """
  Creates a folder of the run, and its missing parents, open to others: the server lists the run's files, and people
  delete runs from the web app. `qa` sets the process's umask to 0 for that; a library doesn't change the umask of
  the program that imports it, where other threads create files too.
  """
  missing = []
  for parent in (directory, *directory.parents):
    if parent.exists():
      break
    missing.append(parent)
  directory.mkdir(parents=True, exist_ok=True)
  for created in missing:
    _open(created, 0o777)


def _share_permissions(directory: Path) -> None:
  """Lets others read, write and delete what the run wrote in its folder, like `qa run` does. Best effort."""
  if os.name == 'nt':
    return
  for root, dirs, files in os.walk(directory):
    for name, bits in [(d, 0o777) for d in dirs] + [(f, 0o666) for f in files]:
      path = os.path.join(root, name)
      try:
        mode = os.stat(path).st_mode
        if mode & bits != bits and not os.path.islink(path):
          os.chmod(path, mode | bits)
      except OSError:
        pass


def _same_run(run_dir: Path) -> list['ActiveRun']:
  """The active runs of this process whose folder is `run_dir`, or another attempt of the same run"""
  first_dir, _ = attempts.split(run_dir)
  with _active_lock:
    return [run for run in _active if attempts.split(run.output_dir)[0] == first_dir and run._pid == os.getpid()]


def _git(repo_root: Path, *args: str) -> str | None:
  try:
    p = subprocess.run(['git', *args], cwd=repo_root, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20)
  except (OSError, subprocess.SubprocessError):
    return None
  return p.stdout.decode('utf-8', errors='replace') if p.returncode == 0 else None


def default_input() -> str:
  """Runs without an input are named after their script: stable from a commit to the next, so they compare"""
  script = _script_source().get('script') or ''
  if script == '<notebook>':
    return 'notebook'
  stem = Path(script).stem if not script.startswith('<') else ''
  return stem or 'run'


class RunArgumentError(ValueError):
  """An error of start_run()'s arguments. `cli`: the same in the words of `qa upload`, which calls it with its options"""
  def __init__(self, message: str, cli: str):
    super().__init__(message)
    self.cli = cli


class RunArgumentTypeError(RunArgumentError, TypeError):
  """An argument of start_run() of the wrong type"""


class RunRefused(Exception):
  """
  `qa upload`'s runs only: the server refused the run when it started (no token, no access...). Its files are still
  where they were: `qa upload` says why, and they are uploaded again once that is fixed. `error`: the server's answer.
  """
  def __init__(self, error: ResultsError, server: str, output_dir: Path):
    super().__init__(str(error))
    self.error = error
    self.server = server
    # the copy of the files qa upload made
    self.output_dir = output_dir


def uploads_cache() -> Path:
  """
  Where `qa upload` keeps the copy of what it sends, outside a project: not the current folder, where an output/
  folder would show in `git status`. The copy is removed once the server has everything, kept for `qa sync` if not.
  """
  return Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'qaboard' / 'uploads'


def _error(message: str, cli: str, kind: type = RunArgumentError) -> RunArgumentError:
  return kind(message, cli)


def _batch_label(batch: str, share: bool, setup: '_Setup') -> str:
  """The batch in the web app: like with `qa --share`, shared runs outside the CI go to the user's own"""
  return batch if (not share or setup.is_ci) else f"@{setup.user}| {batch}"


class _Setup:
  """Where a run goes: the project, its commit, its folders, read like `qa` does (qaboard/config.py)."""
  def _storage_missing(self, storage) -> None:
    self.uploads_files = True
    self.notes.append(f"the shared storage isn't here ({storage}): the files are sent to the server")

  def __init__(self, project: str | None, commit: str | None, upload_without_storage: bool = False, from_upload: bool = False):
    """
    `upload_without_storage`: send the files to the server when the shared storage isn't mounted here (qa upload).
    `from_upload`: for `qa upload`, whose runs outside a project are saved in uploads_cache(), not the current folder.
    """
    self.from_upload = from_upload
    # what to tell the user about where the run goes, said when it starts
    self.notes: list[str] = []
    # reads the qaboard.yaml above the current directory, git and the CI's environment
    c = import_module('qaboard.config')
    self.is_ci: bool = c.is_ci
    self.user: str = c.user
    self.platform: str = c.platform
    self.run_context: dict[str, Any] = c.run_context()
    self.has_qaboard_yaml = c.project is not None
    # what gives the project: None for a qaboard.yaml, else "project=" or the environment variable
    self.project_source: str | None = None
    self.repo_root: Path | None = c.repo_root if c.is_in_git_repo else None
    if self.has_qaboard_yaml:
      self.project = c.project.as_posix()
      if project and Path(project).as_posix().strip('/') != self.project:
        raise _error(f"start_run(project={project!r}), but the qaboard.yaml here ({c.qatools_config_paths[-1]}) is the project {self.project!r}. Leave project= out, or run from outside this project.",
                     f"--project {project}, but the qaboard.yaml here ({c.qatools_config_paths[-1]}) is the project {self.project}. Leave --project out, or run `qa upload` from outside this project.")
      self.project_root = c.project_root.as_posix()
      self.subproject = c.subproject
      self.config: dict[str, Any] = c.config
      self.metrics_file: dict[str, Any] = c._metrics or {}
      self.available_metrics: dict[str, Any] = c.available_metrics or {}
      self.local_dir: Path = c.project_dir
      outputs_project_root, artifacts_commit = c.outputs_project_root, c.artifacts_commit
      self.uploads_files = c.uploads_files
      if upload_without_storage and not self.uploads_files and not c.storage_found:
        self._storage_missing(c.outputs_root)
      self.input_type = c.default_input_type
      self.database: Path = c.get_default_database(get_settings(self.input_type, self.config))
    else:
      # the CI says which repository it builds
      self.project_source = 'project=' if project else next((f"${v}" for v in ('QA_PROJECT', 'GITHUB_REPOSITORY', 'CI_PROJECT_PATH') if os.environ.get(v)), None)
      project = project or ci_project()
      if not project:
        raise _error("start_run() needs to know the project: run it from a project (a folder with a qaboard.yaml, see `qa init`), or pass project='group/repo'.",
                     "Which project? Give --project group/repo, or run `qa upload` in a project (a folder with a qaboard.yaml).")
      from .site_config import site_qaboard_config
      self.project = Path(project).as_posix().strip('/')
      self.project_root = self.project
      self.subproject = Path('.')
      site = site_qaboard_config()
      # we don't send a configuration: the project keeps the one its qaboard.yaml gave it
      self.config = {}
      self.metrics_file, self.available_metrics = {}, {}
      self.local_dir = Path.cwd()
      self.input_type = 'default'
      self.database = Path('.')
      outputs_project_root, artifacts_commit = None, None
      self.uploads_files = c.uploads_files_with(site)
      if not self.uploads_files:
        try:
          outputs_root, _, _ = c.storage_roots(dict(site), Path(self.project), self.subproject)
          outputs_project_root = outputs_root / self.project
          if upload_without_storage and not outputs_root.is_dir():
            self._storage_missing(outputs_root)
        except (KeyError, ValueError, TypeError):
          pass

    if self.uploads_files:
      # no storage shared with the server here: shared runs are saved like local ones, and send their files (qaboard/upload.py)
      outputs_project_root, artifacts_commit = None, None
      if from_upload and not self.has_qaboard_yaml:
        # a copy of files that are elsewhere already, until they are sent: not an output/ folder where qa upload runs
        self.local_dir = uploads_cache() / self.project
    self._config = c
    self.commit: str = c.commit_id
    self.commit_data: dict[str, Any] = c.commit_data()
    self.artifacts_commit: Path | None = artifacts_commit
    # where the commit's runs are saved in the storage, if there is one
    self.outputs_commit: Path | None = c.outputs_commit if self.has_qaboard_yaml and outputs_project_root else None
    # qaboard.config read the HEAD once, when it was first needed: a notebook, or any process that lives long, has moved since
    head = self._head() if not commit else None
    if head and head[1] != self.commit:
      self._use_commit(head[1], outputs_project_root)
      self.commit_data['commit_branch'] = head[0] or None
    elif commit and commit != self.commit:
      self._use_commit(commit, outputs_project_root)
    elif not self.has_qaboard_yaml and outputs_project_root:
      self.outputs_commit = self._outputs_dir(self.commit, outputs_project_root)
    self.is_default_commit = not commit or commit == c.commit_id
    # the project's reference branch when its qaboard.yaml doesn't say it (backend/reference_branch.py)
    self.default_branch: str | None = c.repo_default_branch()

  def _head(self) -> tuple[str, str] | None:
    """The repository's (branch, commit) now, outside the CI, which says which commit it tests"""
    if self.is_ci or self.repo_root is None:
      return None
    from .git import git_head
    try:
      branch, head = git_head(self.repo_root)
    except (OSError, ValueError):
      return None
    return (branch, head) if re.fullmatch(r'[0-9a-f]{40}', head) else None

  def _outputs_dir(self, commit: str, outputs_project_root: Path) -> Path:
    """Where the commit's runs are saved, like `qa` (config.commit_outputs_dir)"""
    if re.fullmatch(r'[0-9a-f]{40}', commit):
      return self._config.commit_outputs_dir(commit, outputs_project_root, self.subproject)
    # no git: `qa` saves in the working directory, which the server may not read. Here, in the storage, per user
    return outputs_project_root / 'local' / (slugify(self.user) or 'user') / self.subproject

  def _use_commit(self, commit: str, outputs_project_root: Path | None) -> None:
    """The run is attached to another commit than the code's, e.g. the commit that trained a model"""
    resolved = commit
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
      found = _git(self.repo_root, 'rev-parse', '--verify', '--quiet', f"{commit}^{{commit}}") if self.repo_root else None
      if not found or not found.strip():
        raise _error(f"start_run(commit={commit!r}): give the commit's full id (40 hexadecimal digits), or a branch, tag or short id of this folder's git repository.",
                     f"--commit {commit}: give the commit's full id (40 hexadecimal digits), or a branch, tag or short id of this folder's git repository.")
      resolved = found.strip()
    self.commit = resolved
    # only the date is required: the server knows the rest if it knows the commit
    self.commit_data = {'commit_authored_datetime': datetime.datetime.now(datetime.UTC).isoformat()}
    if self.repo_root:
      try:
        self.commit_data = {f"commit_{key}": value for key, value in self._config.read_commit(resolved).items()}
        self.commit_data['commit_message'] = self.commit_data['commit_message'].strip()
      except Exception: # the repository doesn't have the commit
        pass
    self.artifacts_commit = None
    self.outputs_commit = self._outputs_dir(resolved, outputs_project_root) if outputs_project_root else None


def _region_parameter(region: Mapping[str, Any] | None) -> dict[str, Any]:
  """The parameter that says which region of its input a run is about, like `qa batch` gives it: it makes it another run"""
  return {INPUT_REGION: dict(region)} if region else {}


@dataclass(frozen=True)
class RunPlan:
  """
  The run start_run() would start, and where: what plan_run() gives, before anything is written or sent. `qa upload
  --dryrun` prints it.
  """
  project: str
  commit: str
  # the batch in the web app: shared runs outside the CI go to the user's own, "@you| <raw_batch>"
  batch: str
  raw_batch: str
  # the group of tests shown on the run's card: start_run(label=..., batch=...)
  batch_name: str | None
  input: str
  database: Path
  configurations: tuple[Any, ...]
  platform: str
  # the region of the input it's about (iterators.region_of), and the annotation it came from, None when a script made it
  region: Mapping[str, Any] | None
  annotation: dict[str, Any] | None
  # those the code uses, given to start_run(annotations=...)
  annotations: list[dict[str, Any]] | None
  # shown in the web app; `offline`: the server isn't told about it
  share: bool
  offline: bool
  # its files are sent to the server, without a storage shared with it (qaboard/upload.py)
  uploads_files: bool
  # saved in the storage shared with the server, else in the project's output/ folder (or `custom_output`)
  in_storage: bool
  # the run's folder. With `new_attempt`, its latest attempt's: start_run() reserves the next one (qaboard/attempts.py)
  output_dir: Path
  new_attempt: bool
  custom_output: bool
  resume: bool
  summaries: Mapping[str, str]
  server: str
  # which setting gives the server, None when nothing does (qaboard/credentials.py:default_server)
  server_source: str | None
  # what to tell the user, e.g. that the shared storage isn't mounted here
  notes: tuple[str, ...] = ()
  # why the run isn't shared though share= wasn't given: "no_server", "no_storage", or None
  local_because: str | None = None
  setup: '_Setup | None' = field(default=None, repr=False, compare=False)


def plan_run(input: 'str | CollectionInput | None' = None, *, configs: Sequence[Any] | None = None, batch: str | None = None,
             label: str | None = None, project: str | None = None, commit: str | None = None,
             output_dir: str | Path | None = None, share: bool | Literal['later'] | None = None, resume: bool = False,
             summary: str | Mapping[str, str] = 'last', database: str | Path | None = None,
             platform: str | None = None, server: str | None = None, region: Mapping[str, Any] | None = None,
             annotations: Iterable[CollectionInput | Mapping[str, Any]] | None = None, _from_upload: bool = False, _setup: '_Setup | None' = None) -> RunPlan:
  """
  Which run `start_run()` would start with these arguments (see there), and where, without starting it: it reads the
  project, git and the settings, and checks the arguments like start_run(), but writes nothing and sends nothing.
  """
  said = None
  if isinstance(input, CollectionInput):
    database, region, said = database or input.database, region or input.region, input.annotation if region is None else None
    input = input.path
  if input is not None and (not isinstance(input, (str, os.PathLike)) or not str(input).strip()):
    raise TypeError(f"start_run(input=...) is a name or a path, like 'train/coco-mini', or an item of a collection, not {input!r}")
  from .iterators import region_of
  from .run_annotations import annotation_of
  region = jsonable(region)
  if region is not None and region_of(region) is None:
    raise TypeError(f"start_run(region=...) is a region of the input, in its pixels, like {{'x': 0, 'y': 0, 'w': 256, 'h': 128}}, or in seconds, like {{'start': 12.4, 'end': 15}}, not {region!r}")
  about = region_of(region)
  configurations = list(configs) if configs is not None and not isinstance(configs, (str, Mapping)) else ([configs] if configs is not None else [])
  for c in configurations:
    if not isinstance(c, (str, Mapping)):
      raise TypeError(f"start_run(configs=...) is a list of texts and mappings, like ['resnet50', {{'lr': 1e-3}}], not {c!r}")
  configurations = [c if isinstance(c, str) else jsonable(c) for c in configurations]
  if isinstance(summary, str):
    summaries: dict[str, str] = {'*': summary}
  else:
    summaries = {'*': 'last', **{str(k): v for k, v in summary.items()}}
  for how in summaries.values():
    if how not in SUMMARIES:
      raise ValueError(f"start_run(summary={summary!r}): expected one of {', '.join(SUMMARIES)}")

  # share="later": for the web app, but the server isn't told now: `qa sync` sends the run (qaboard/unsent.py)
  if share is not None and not isinstance(share, bool) and share != 'later':
    raise TypeError(f"start_run(share=...) is True, False or \"later\", not {share!r}")
  later = share == 'later'
  if later:
    share = True
  # (qa upload: send the files when the project's shared storage isn't mounted on this machine. A run sent later
  # may be on a machine without it too: it sends its files then)
  # (_setup: the one of another plan with the same project and commit, not to read them again for each row of a table)
  setup = _setup or _Setup(project, commit, upload_without_storage=_from_upload or later, from_upload=_from_upload)
  offline = os.environ.get('QA_OFFLINE', '').lower() in OFFLINE_VALUES or later
  server_url, server_source = (server.rstrip('/'), 'server=') if server else default_server()
  can_share = setup.uploads_files or setup.outputs_commit is not None or output_dir is not None
  # why the run stays here, when nobody asked for it: said once per process (start_run)
  local_because: str | None = None
  if share is None:
    # never to a server you didn't configure or sign in to (credentials.may_send_to)
    share = not offline and can_share and (setup.is_ci or server_source is not None) and may_send_to(server_url)
    if not share and not offline:
      local_because = 'no_server' if can_share else 'no_storage'
  elif share and not can_share:
    raise _error("start_run(share=True) can't show the run in QA-Board: the settings here save shared runs in a storage that this machine doesn't have.",
                 "Set QA_STORAGE=upload (or `storage: upload` in qaboard.yaml) to send the run's files to the server. Or mount the storage, or pass output_dir= with a folder the server reads.")
  in_storage = bool(share or setup.is_ci) and setup.outputs_commit is not None
  uploads_files = bool(share) and setup.uploads_files

  # the input: relative to its database, like `qa run --input`
  input_path = Path(input) if input is not None else Path(default_input())
  # (database="s3://bucket/folder": the folder that stands for it here, qaboard/bucket_inputs.py)
  database_path = (bucket_inputs.location(database) or Path(database)) if database is not None else setup.database
  if input_path.is_absolute():
    database_path = Path(input_path.anchor)
    input_path = input_path.relative_to(input_path.anchor)
  if '..' in input_path.parts:
    raise _error(f"start_run(input={input!r}): the input is a name or a path under its database, without '..'",
                 f"--input {input}: name the run like unit-tests or tests/unit, without '..'")

  for name, value in (('batch', batch), ('label', label)):
    if value is not None and (not isinstance(value, str) or not value.strip()):
      option = '--batch' if name == 'batch' else 'qa --label'
      raise _error(f"start_run({name}=...) is a name, like 'lr-sweep', not {value!r}", f"{option} is a name, like unit-tests, not {value!r}", RunArgumentTypeError)
  # one name is the batch in the web app, whichever is given; with both, `batch` names the group of tests on the run's card
  raw_batch = label or batch or 'default'
  batch_label = _batch_label(raw_batch, bool(share), setup)
  platform = platform or setup.platform

  new_attempt = False
  if output_dir is not None:
    run_dir = Path(output_dir).expanduser().resolve()
  else:
    base = setup.outputs_commit if in_storage else setup.local_dir
    assert base is not None
    # `qa run`'s inputs are files, and their folder is named without their extension. Ours are names, often with
    # dots: "v1.2" and "v1.3" are two runs, in two folders
    # (input=".", the database itself, has no name: conventions.DATABASE_INPUT_DIR)
    named_input = input_path.with_name(f"{input_path.name}.name") if input_path.name else input_path
    run_dir = base / run_dir_in_commit(batch_label, platform, configurations, _region_parameter(about), named_input, database_path, setup.config)
    if in_storage and attempts.reruns_mode(setup.config) != attempts.IN_PLACE:
      # like `qa run`: a run done again gets its own directory, and the previous attempt's log is kept
      run_dir = attempts.latest_dir(run_dir)
      new_attempt = not resume
  # The run that `qa run` is doing in this process or above it: starting it again would remove its files
  outer_run_dir = os.environ.get(RUN_DIR_VARIABLE)
  if outer_run_dir and attempts.split(Path(outer_run_dir))[0] == attempts.split(run_dir)[0]:
    raise _error(f"start_run() would replace the run that `qa run` is doing now, in {outer_run_dir}: they have the same batch, input and configurations. "
                 "Return metrics from run() and write files in context.output_dir instead, or give start_run() another input=.",
                 f"`qa upload` would replace the run that `qa run` is doing now, in {outer_run_dir}: give it another --input, or write the files in the run's folder.")
  return RunPlan(
    project=setup.project, commit=setup.commit, batch=batch_label, raw_batch=raw_batch,
    batch_name=batch if label and batch and batch != label else None,
    input=input_path.as_posix(), database=database_path, configurations=tuple(configurations), platform=platform,
    region=about, annotation=annotation_of(region, said), annotations=None if annotations is None else [_annotation_used(a) for a in annotations],
    share=bool(share), offline=offline or not share, uploads_files=uploads_files, in_storage=in_storage,
    output_dir=run_dir, new_attempt=new_attempt, custom_output=output_dir is not None, resume=resume,
    summaries=MappingProxyType(summaries), server=server_url, server_source=server_source, notes=tuple(setup.notes), local_because=local_because, setup=setup,
  )


def _annotation_used(annotation: Any) -> dict[str, Any]:
  """One of start_run(annotations=...), like those of context.annotations: from an item of qaboard.annotations.find(), its `annotation`, or the script's own {region, labels}"""
  said = annotation.annotation or {'region': annotation.region} if isinstance(annotation, CollectionInput) else annotation
  if not isinstance(said, Mapping) or not (said.get('region') is None or isinstance(said['region'], Mapping)):
    raise TypeError(f"start_run(annotations=...) is a list of what qaboard.annotations.find() gives, or of mappings like {{'labels': ['car'], 'region': {{'x': 0, 'y': 0, 'w': 8, 'h': 8}}}}, not {annotation!r}")
  return jsonable({'labels': [], **said})


# What we say of a run that failed or diverged: the server keeps as much (backend/api/outputs.py)
MAX_ERROR = 300
MAX_NOT_FINITE = 100
DOCS = 'https://samsung.github.io/qaboard/docs/log-from-code'
# in the run.json of the runs start_run() starts
STARTED_WITH = 'qaboard.start_run'
# process-wide: reset for tests by qaboard/_testing.py reset_process_state()
_explained: set[tuple[Any, ...]] = set()


def defaults_chosen(plan: RunPlan) -> list[str]:
  """
  What QA-Board decided for the run that its code didn't say, in words people act on: where the project, the commit
  and the batch come from, why the run stays on this machine, what the web app shows without a qaboard.yaml.
  """
  setup = plan.setup
  assert setup is not None
  # `qa upload` says it with its options
  cli = setup.from_upload
  lines = []
  in_git = re.fullmatch(r'[0-9a-f]{40}', plan.commit) is not None
  if not setup.has_qaboard_yaml and setup.project_source != 'project=':
    lines.append(f"project {plan.project!r}, from {setup.project_source}: {'--project' if cli else 'pass project='} to choose another")
  if not in_git:
    lines.append(f"not in a git repository: the run has no commit. It joins your other runs from this machine ({plan.commit}), with no reference to compare with. "
                 f"{'--commit <sha>' if cli else 'Pass commit= to'} attach{'es' if cli else ''} it to a commit.")
  if plan.share and plan.batch != plan.raw_batch:
    lines.append(f"outside the CI, your runs go to your own batch, {plan.batch!r}, so that they don't mix with the CI's")
  if plan.local_because == 'no_server':
    lines.append("not shown in the web app: no QA-Board server is set. Sign in with `qa auth login --server <url>`, or set QABOARD_URL; share=False keeps runs here without this message.")
  elif plan.local_because == 'no_storage':
    lines.append("not shown in the web app: QA-Board's settings here name a storage this machine doesn't have. Set QA_STORAGE=upload to send the files to the server.")
  if not setup.has_qaboard_yaml and plan.share:
    # the web app's views of runs without a project configuration: webapp/src/viewers/runView.js with_run_files
    compared = ", compared with your repository's default branch" if in_git else ''
    lines.append("without a qaboard.yaml, the web app shows the run's metrics, files and logs, plots what it logged, and opens its images, trajectories, 3D volumes, test reports, benchmarks and profiles"
                 f"{compared}. Milestones and the quality gate need a qaboard.yaml in the project.")
  return lines


def _explain_defaults(plan: RunPlan) -> None:
  """
  Says what defaults_chosen() says, once per process: a notebook that starts 50 runs isn't told 50 times. Again when
  the project, having a commit, or why the run stays here change, not for another batch (a sweep's).
  """
  chosen = (plan.project, re.fullmatch(r'[0-9a-f]{40}', plan.commit) is not None, plan.share, plan.local_because)
  if chosen in _explained or os.environ.get('QA_QUIET', '').lower() in OFFLINE_VALUES:
    return
  lines = defaults_chosen(plan)
  if not lines:
    return
  _explained.add(chosen)
  # (each `qa upload` is a process of its own: it says it each time)
  once = '' if plan.setup is not None and plan.setup.from_upload else 'said once per project; '
  _say(f"what QA-Board chose for you ({once}QA_QUIET=1 hides it, details: {DOCS}#defaults):")
  for line in lines:
    print(f"  - {line}", file=sys.stderr)


def start_run(input: 'str | CollectionInput | None' = None, *, configs: Sequence[Any] | None = None, metadata: Mapping[str, Any] | None = None,
              experiment: str | None = None, batch: str | None = None, label: str | None = None,
              project: str | None = None, commit: str | None = None, output_dir: str | Path | None = None,
              share: bool | Literal['later'] | None = None, resume: bool = False, summary: str | Mapping[str, str] = 'last',
              database: str | Path | None = None, platform: str | None = None, capture_output: bool = True,
              server: str | None = None, token: str | None = None, x: str | Mapping[str, str] | None = None,
              region: Mapping[str, Any] | None = None, annotations: Iterable[CollectionInput | Mapping[str, Any]] | None = None,
              _from_upload: bool = False) -> 'ActiveRun':
  """
  Starts a run from your code, and returns it: log to it, then `finish()` it, or use it as a context manager.

  A run is identified like `qa run`'s: the project, the commit, a batch, an input, and configurations.
  - `input`: what the run works on, e.g. a dataset, as a path relative to the inputs' database, or any name. With
    `database="s3://bucket/folder"` (a bucket connected for inputs), the input is downloaded first. Runs with
    the same input and configurations are compared from a commit to the next. Default: the script's name.
    Or an item of a collection, `for item in qaboard.collections.get("street/cars"): start_run(item)`: its path, its
    database, and the region it is about, if any.
  - `region`: the region of the input the run is about, `{"x": 0, "y": 0, "w": 256, "h": 128}` in its pixels, or
    `{"start": 12.4, "end": 15}` in seconds for a sound or a video (with `x`, `y`, `w`, `h` too for a part of the picture). It
    makes the run: another region of the input is another run, named and compared like those of `qa batch`. Your code
    does the crop, from `run.region`. When it's from an item, `run.annotation` has its labels too.
  - `annotations`: those your code uses of the input, e.g. as the ground truth: `list(qaboard.annotations.find("labels/cars", inputs=[path]))`.
    `run.annotations` has them, like `context.annotations` in `qa run` projects. QA-Board shows them on the run, and doesn't take for a
    regression a score that changed because they did: give an empty list when the input has none.
  - `configs`: the configurations, texts and mappings like `qa --config`: `["resnet50", {"lr": 1e-3}]`. They make the
    run: other configurations are another run. `run.params` merges the mappings.
  - `metadata`: what describes the input, e.g. `{"device": "watch-6", "activity": "running"}`: the web app groups runs
    and finds inputs by it. Like the `metadata()` of `qa run` projects, it belongs to the input: it doesn't identify the
    run, all the runs of the input show it, and the last given replaces it. What changes between two runs of an input
    goes in `configs`. `label` names the input's runs; `id`, `tags`, `roi` and `view` have a meaning too (docs).
  - `experiment`: what the run belongs to, e.g. "backbone/lr-sweep": the batch in the web app. Slashes make a
    hierarchy: the web app's Runs page shows experiments as a tree, and a level has the runs of everything under it.
    Name them `<area>/<question>`, and put seeds and trials in `configs`, not in the name. Default: "default". Like
    with `qa --share`, the runs you start outside the CI go to your own batch, "@you| <experiment>", in the same
    experiment as everyone's.
  - `batch`, `label`: the same as `experiment`, by the names `qa batch` and `qa --label` give it: give one. With
    `batch` and `label` (or `experiment`), like `qa --label nightly batch unit-tests`, `batch` names the group of
    tests the run belongs to, shown on its card: it tells apart runs whose inputs say little.
  - `project`, `commit`: by default the project of the qaboard.yaml above the current directory, and the git HEAD.
    Without a qaboard.yaml, give `project="group/repo"`; the CI's repository is the default there. `commit` attaches
    the run to another commit.
  - `share`: show the run in the web app, with its files: saved in the storage shared with the server, or sent to it
    when there is none (no `storage` in qaboard.yaml, or `storage: upload`). Default: in the CI, and when a server is
    configured. `share=False`, or `QA_OFFLINE=1`, keeps everything in `output/`. `share="later"`, e.g. on a machine
    without network: the server isn't told now, and `qa sync <run folder>` sends the run once it ended.
  - `output_dir`: your own folder for the run's files, instead of the one QA-Board's conventions give. A run started
    again there removes what the previous one logged (series, media), not your files.
  - `resume=True`: continue the previous run of the same identity: its files, metrics and parameters are kept, and
    steps go on from its last. Without a previous run, it starts one.
    Otherwise, starting a run again is a new attempt: the web app shows the latest, and remembers the earlier ones.
  - `summary`: which value of each logged series is the run's metric: "last" (default), "min", "max", "mean", or
    "none"; or a mapping by series, with `*` patterns: `{"val/loss": "min", "system/*": "none", "*": "last"}`.
  - `x`: the horizontal axis of the series' plots, by default their steps: another series the run logs, e.g.
    `x="epoch"`, or a mapping by series, with `*` patterns: `{"val/*": "epoch"}`. See `run.set_axis()`.
  - `capture_output`: also save what the process prints in the run's log.txt, shown in the web app's Logs.
  - `server`, `token`: by default those `qa` uses (QABOARD_URL..., `qa auth login`).
  """
  axes = _axes_argument(x)
  if metadata is not None and not isinstance(metadata, Mapping):
    raise TypeError(f"start_run(metadata=...) is a mapping that describes the input, like {{'device': 'watch-6'}}, not {metadata!r}")
  if experiment is not None:
    if not isinstance(experiment, str):
      raise TypeError(f"start_run(experiment=...) is a name like 'backbone/lr-sweep', not {experiment!r}")
    if label is not None and label != experiment:
      raise TypeError(f"start_run(experiment={experiment!r}, label={label!r}): they are the same argument, give one of them")
    if batch == experiment:
      batch = None
    # "a//b/" is the level "b" of "a" in the web app: one name, one folder
    label = '/'.join(part for part in experiment.split('/') if part.strip()) or experiment
  # which run, and where: no side effects, `qa upload --dryrun` prints the same
  plan = plan_run(input, configs=configs, batch=batch, label=label, project=project, commit=commit, output_dir=output_dir,
                  share=share, resume=resume, summary=summary, database=database, platform=platform, server=server, region=region,
                  annotations=annotations, _from_upload=_from_upload)
  for note in plan.notes:
    _say(note)
  if isinstance(input, CollectionInput):
    database = database or input.database
  if bucket_inputs.as_url(database) and input is not None and not _from_upload:
    # database="s3://bucket/folder": the input is a file there, downloaded like `qa run` does (qaboard/bucket_inputs.py).
    # A name that isn't there only gets said: runs from code often name what they work on
    try:
      bucket_inputs.fetch(plan.database, plan.input, echo=_say)
    except bucket_inputs.BucketInputsError as e:
      _say(f"the input {plan.input} wasn't downloaded from {bucket_inputs.as_url(database)}: {e}")
  # qa upload says it once the server took the run: else only why it didn't
  if not _from_upload:
    _explain_defaults(plan)
  # Starting the same run again while it goes on, e.g. a notebook's cell run twice: the first ends here. Else both
  # would write in the same folder, or the new attempt would remove the files of a run that still logs
  for active in _same_run(plan.output_dir):
    _say(f"the run in {active.output_dir} was not finished: finishing it before starting it again")
    active.finish()
  replaced = None if _from_upload else _replaces(plan)
  run = _planned_run(plan, _make_run_dir(plan), token=token, capture_output=capture_output, axes=axes, input_metadata=metadata)
  if replaced:
    attempt = attempts.attempt_of(run.output_dir)
    _say(f"WARNING: {f'attempt {attempt} of the same run' if attempt > 1 else 'the same run again'}: it replaces the earlier one, that ended well. {replaced}")
  run._start()
  if _from_upload:
    _explain_defaults(plan)
  return run


def _replaces(plan: RunPlan) -> str | None:
  """
  What to do to keep both, when the run takes the place of one that ended well: people who start their script twice, to
  see the noise, otherwise lose the first result without a word. Not after a failure: then they do want to replace it.
  """
  if plan.resume or plan.custom_output:
    return None
  try:
    before = json.loads((plan.output_dir / METRICS_FILE).read_text(encoding='utf-8'))
  except (OSError, ValueError):
    return None
  if not isinstance(before, dict) or before.get('is_failed') is not False:
    return None
  if _commit_in(plan.output_dir) not in (None, plan.commit):
    # the project's output/ has the last run, of whatever commit: QA-Board has both
    return None
  return "The same experiment, input and configs on the same commit are one run: to keep both, add what differs, e.g. {'seed': 1}, to configs=."


def _commit_in(run_dir: Path) -> str | None:
  """The commit of the run a folder has, as start_run() writes it (_write_run_json)"""
  try:
    return json.loads((run_dir / 'run.json').read_text()).get('commit')
  except (OSError, ValueError, AttributeError):
    return None


def _make_run_dir(plan: RunPlan) -> Path:
  """The run's folder, empty unless the run is resumed or the folder is the user's"""
  run_dir = plan.output_dir
  if plan.new_attempt:
    run_dir = attempts.reserve_or_keep(run_dir)
  if not plan.resume and not plan.custom_output and run_dir.exists():
    from .streams import clean_output_dir
    clean_output_dir(run_dir)
  _mkdir_shared(run_dir)
  if plan.new_attempt:
    attempts.remove_previous(run_dir)
    _open(run_dir, 0o777)
  return run_dir


def _planned_run(plan: RunPlan, run_dir: Path, *, token: str | None = None, capture_output: bool = False, axes: Mapping[str, str] | None = None,
                 input_metadata: Mapping[str, Any] | None = None) -> 'ActiveRun':
  assert plan.setup is not None
  return ActiveRun(
    setup=plan.setup, input=plan.input, database=plan.database, configurations=list(plan.configurations), batch=plan.batch,
    raw_batch=plan.raw_batch, batch_name=plan.batch_name, platform=plan.platform, output_dir=run_dir, share=plan.share,
    offline=plan.offline, resume=plan.resume, summaries=dict(plan.summaries), server=plan.server, token=token,
    capture_output=capture_output, uploads_files=plan.uploads_files, axes=axes,
    input_metadata=sent_input_metadata(jsonable(input_metadata or {})), region=plan.region, annotation=plan.annotation, annotations=plan.annotations,
  )


def save_ended_run(plan: RunPlan, metrics: Mapping[str, Any], *, params: Mapping[str, Any] | None = None,
                   metadata: Mapping[str, Any] | None = None, failed: bool = False, compute_time: float | None = None) -> 'ActiveRun':
  """
  A run that is only numbers, e.g. a row of a table (`qa upload --each-row`): told to the server at once, in one
  request, instead of started, followed, given files and ended. Without a storage shared with the server it has no
  files. Its `sent` says if the server took it, its `refusal` why not. Runs of other threads can be sent meanwhile.
  """
  run = _planned_run(plan, _make_run_dir(plan) if plan.in_storage else plan.output_dir, input_metadata=metadata)
  if metrics:
    run.log_metrics(metrics)
  if params:
    run.log_params(params)
  run._end_at_once(failed=failed, compute_time=compute_time)
  return run


def _axes_argument(x: Any) -> dict[str, str]:
  """start_run(x=...) as {pattern: series}. Checked before anything is written"""
  if x is None:
    return {}
  axes = {'*': x} if isinstance(x, str) else dict(x) if isinstance(x, Mapping) else None
  if axes is None or not all(isinstance(k, str) and k and isinstance(v, str) and v for k, v in axes.items()):
    raise TypeError(f"start_run(x=...) is the name of a series, like 'epoch', or a mapping like {{'val/*': 'epoch'}}, not {x!r}")
  for axis in axes.values():
    if axis.startswith('_') or axis in NOT_AXES:
      raise ValueError(f"start_run(x={x!r}): {axis!r} can't be an axis: plots are by step by default; an axis is a series the run logs, like 'epoch'")
  return axes


class ActiveRun:
  """
  A run your code is doing: what `start_run()` returns. `log()` its series, `log_metrics()`, `log_params()`,
  `log_artifact()`, `log_link()`, write files in `output_dir`, then `finish()`, or leave the `with` block.

  It has the attributes of the `Run` objects `qaboard.runs(url)` gives (`input`, `configs`, `params`, `metrics`,
  `output_dir`, `id`, `url`...), and `run.run` is such a `Run`, as it is now.
  """
  def __init__(self, *, setup: _Setup, input: str, database: Path, configurations: list[Any], batch: str, raw_batch: str,
               platform: str, output_dir: Path, share: bool, offline: bool, resume: bool, summaries: dict[str, str],
               server: str, token: str | None, capture_output: bool, batch_name: str | None = None, uploads_files: bool = False,
               axes: Mapping[str, str] | None = None, input_metadata: Mapping[str, Any] | None = None,
               region: Mapping[str, Any] | None = None, annotation: Mapping[str, Any] | None = None,
               annotations: Sequence[Mapping[str, Any]] | None = None):
    self._setup = setup
    self.project = setup.project
    self.commit = setup.commit
    self.batch = batch
    # the experiment, as named: the batch without "@you| ", the Runs page's tree
    self.experiment = raw_batch
    self.input = input
    # the region of the input the run is about, like context.annotation["region"] in run(): {type: 'bbox', x, y, w, h} or {type: 'interval', start, end}. None: the whole input
    self.region: dict[str, Any] | None = dict(region) if region else None
    # the annotation it comes from, with its labels, like context.annotation in run(). None for a whole input
    self.annotation: dict[str, Any] | None = dict(annotation) if annotation else None
    # those start_run(annotations=...) was given, like context.annotations in run()
    self.annotations: list[dict[str, Any]] | None = None if annotations is None else [dict(a) for a in annotations]
    # what start_run(metadata=) said of the input, for all its runs
    self.input_metadata: Mapping[str, Any] = MappingProxyType(dict(input_metadata or {}))
    self.database = database
    self.platform = platform
    self.configs: tuple[Any, ...] = tuple(configurations)
    self.output_dir = output_dir
    self.share = share
    self.server: str | None = server if share else None
    self.id: int | str | None = None
    # what links use (qaboard/public_ids.py), as the server answered: None until it does, and with servers older than it
    self.public_id: str | None = None
    # the one we chose for the run before the server knows it: sent until it answers. A new run takes it, a run it
    # knew (done again on the same commit, batch and input) keeps its own. None if the server refused it
    self._chosen_public_id: str | None = new_public_id()
    self.is_failed = False
    self.error: str | None = None
    # once finished: whether the server has the run's results, and its files if it sends them. None before, and when not shared
    self.sent: bool | None = None
    # as the server said when the run ended (qaboard/storage_quota.py)
    self._storage_quota: dict[str, Any] | None = None

    self._raw_batch = raw_batch
    self._batch_name = batch_name
    # without a storage shared with the server, the run's files are sent to it: its log and series as it goes, all at the end
    self._uploads_files = uploads_files
    self._offline = offline
    self._resume = resume
    self._summaries = summaries
    self._axes = dict(axes or {})
    self._token = token
    # how often the server is told about the run: not an argument, the default suits servers with thousands of runs
    try:
      self._sync_interval = max(0.1, float(os.environ.get('QA_SYNC_INTERVAL') or SYNC_INTERVAL))
    except ValueError:
      self._sync_interval = SYNC_INTERVAL
    self._capture_output = capture_output and not os.environ.get('QA_NO_STREAM_REDIRECT')
    # what the run tells the server besides its results: its files, heartbeats while the last ones go (qaboard/reporting.py).
    # While it runs, its progress reports say that it runs
    self._reporter = RunReporter(server, output_dir, token=token, uploads=uploads_files, live=(setup.config.get('outputs') or {}).get('live'),
                                 sync_interval=self._sync_interval, beat_while_running=False, extra=self._resources)
    # what the run uses of its machine, from _start() to _finish(): with each report, and plotted (qaboard/system_metrics.py)
    self._system_metrics: Any = None

    # what the run logged: guarded by _lock, written and sent by the background thread
    self._lock = threading.RLock()
    self._series: SeriesWriter | None = None
    self._media: media_module.MediaLog | None = None  # thread-safe
    self._metrics: dict[str, Any] = {}             # log_metrics()
    # the metrics.json that the run's code wrote, read when the run ends, and what the file was when it started
    self._metrics_in_file: dict[str, Any] = {}
    self._definitions_in_file: dict[str, dict[str, Any]] = {}
    self._metrics_file_before: tuple[int, int] | None = None
    self._missed: list[str] = []                   # missed()
    self._params: dict[str, Any] = {}              # log_params()
    self._definitions: dict[str, dict[str, Any]] = {}
    self._data: dict[str, Any] = {}
    self._local_changes: local_changes.ForRun | None = None
    # the most the server lets runs record, from its answer when the run starts
    self._local_changes_level: str | None = None
    self._changed = False                          # since the server was told
    self._finished = False
    self._started_at = time.time()
    self._ended_at: float | None = None
    # when the server says this attempt started, by its own clock: for `qa sync` (qaboard/unsent.py)
    self._server_started_at: str | None = None
    self._previous_time = 0.0                      # resume=True: how long the run ran before
    self._timed = True                             # False when nobody knows how long the run took
    self._saved_logged: Any = None                 # what run.json has of the metrics and parameters logged
    self._warned: set[str] = set()
    self._pid = os.getpid()

    self._thread: threading.Thread | None = None
    self._stop = threading.Event()
    self._send_lock = threading.Lock()
    self._refused: str | None = None            # the server refused the run: we stop asking until the end
    self._refused_error: ResultsError | None = None
    self._failures = 0
    self._next_sync = 0.0
    self._live_updates = True                      # False for servers that only take a run's metrics at its end
    self._sent_definitions: dict[str, dict[str, Any]] = {}
    self._log_file: Any = None
    self._tees: list[tuple[str, Any, Any]] = []
    self._entered_sigterm: Any = None

  # --- what the run is ---------------------------------------------------------------------------------------------
  @property
  def params(self) -> Mapping[str, Any]:
    """The mappings of `configs` merged, then what `log_params()` reported: like `context.params` in `run()`"""
    from .filters import run_params
    with self._lock:
      return MappingProxyType(run_params(list(self.configs), {**_region_parameter(self.region), **self._params}))

  @property
  def metrics(self) -> Mapping[str, Any]:
    """The run's metrics so far: `log_metrics()`'s, and each series' summary (by default its last value)"""
    with self._lock:
      return MappingProxyType(self._current_metrics())

  @property
  def state(self) -> str:
    return 'finished' if self._finished else 'running'

  @property
  def url(self) -> str | None:
    """The run in the web app, when it is shared"""
    return self.run.url if self.share else None

  @property
  def run(self) -> Run:
    """The run as a `Run`, like those of `qaboard.runs(url)`: a read-only picture of it now"""
    extra = _region_parameter(self.region)
    with self._lock:
      data = {**self._data, **({'params': dict(self._params)} if self._params else {})}
      metrics, _ = split_reasons(self._current_metrics(final=self._finished))
      run = Run(
        project=self.project, commit=self.commit, batch=self.batch, input=self.input, database=str(self.database),
        platform=self.platform, configs=(*self.configs, *([extra] if extra else [])), params=self.params, extra_parameters=extra, metrics=metrics, input_metadata=self.input_metadata,
        type=self._setup.input_type, id=self.id, public_id=self.public_id, output_dir=self.output_dir,
        is_pending=not self._finished, is_running=not self._finished, is_failed=self.is_failed, missed=self._misses(metrics) if self._finished else [], data=jsonable(data),
        created_at=datetime.datetime.fromtimestamp(self._started_at, datetime.UTC).isoformat(timespec='seconds'),
        server=self.server,
      )
    run._token = self._token
    return run

  def __repr__(self) -> str:
    where = f" id={self.id}" if self.id is not None else ''
    return f"<ActiveRun{where} {self.input} {list(self.configs)} {self.state}{outcome_text(self.run)}>"

  # --- logging -----------------------------------------------------------------------------------------------------
  def log(self, values: Mapping[str, Any], step: int | None = None) -> int:
    """
    Adds a point to series, e.g. at each training step: `run.log({"train/loss": loss, "lr": lr}, step=step)`.

    Values are numbers (also numpy and PyTorch scalars); nested mappings are flattened, {"train": {"loss": 1}} is
    "train/loss". Without `step`, steps count the calls. The series are saved in the run's folder, where the web app
    plots them next to the reference run's; each series' last value is also a metric of the run (see `summary=` in
    `start_run`). Wrap a value in `Metric(...)` to say how to show that metric. Returns the step.

    Values can also be media, or lists of them, shown at their step on the run's card: `qaboard.Image(...)`,
    `Audio`, `Video`, `Table`, `Histogram`, `Text`, `Html`, `Plotly`, Pillow images, matplotlib and Plotly figures
    (see `log_media()`).

    Never waits for the server. NaN and infinities are kept in the series, not in the metric.
    """
    if not isinstance(values, Mapping):
      raise TypeError("run.log() takes a mapping, e.g. run.log({'loss': 0.3}, step=10)")
    step = _parse_step(step, 'log')
    # texts aren't logged: we say so below, no need to say that they're long too
    flat, definitions = normalize(values, lambda _: None, series=True)
    numbers: dict[str, float] = {}
    media: dict[str, Any] = {}
    for key, value in flat.items():
      if not key or key.startswith('_') or len(key) > MAX_NAME_LENGTH or key in RESERVED_METRICS:
        raise ValueError(f"run.log(): {key!r} can't name a series: names are 1 to {MAX_NAME_LENGTH} characters, don't start with '_', and {' and '.join(RESERVED_METRICS)} are the run's own")
      if value is None:
        continue  # e.g. a scheduler without a learning rate yet
      if media_module.is_media(value):
        media[key] = value
        continue
      try:
        numbers[key] = as_number(value)
      except TypeError as e:
        # hours into a training, a value of the wrong type is not worth the run: said once, skipped
        self._warn_once(f"value:{key}", f"WARNING: run.log(): not logging {key}: {e}. Series are numbers; use log_metrics() for texts, log_artifact() for files.")
    if not self._can_log('log'):
      return -1
    with self._lock:
      if self._finished:
        return -1  # finished by another thread since _can_log(): the series' file is closed, and maybe sent
      assert self._series is not None
      logged_step = self._series.append(numbers, step=step)
      for key, definition in definitions.items():
        self._definitions[key] = {**self._definitions.get(key, {}), **definition}
      self._changed = True
    for key, value in media.items():
      self._add_media(key, logged_step, functools.partial(_same, value))
    return logged_step

  def set_axis(self, series: str, axis: str) -> None:
    """
    Plots `series` by another series instead of by step: `run.set_axis("val/*", "epoch")`, then
    `run.log({"val/loss": loss, "epoch": epoch})`. `series` is a name or a pattern ("val/*", "*" for all); a name wins
    over patterns. Each point keeps the value of `axis` logged with it, else the last one logged before. The web app
    plots by it by default, and can still plot by step, time, or any series. Like `start_run(x=...)`, at any time:
    points logged before keep no value of the axis.
    """
    if not isinstance(series, str) or not series or not isinstance(axis, str) or not axis:
      raise TypeError(f"run.set_axis() takes the names of two series, like run.set_axis('val/*', 'epoch'), not {series!r}, {axis!r}")
    if axis.startswith('_') or axis in NOT_AXES:
      raise ValueError(f"run.set_axis({series!r}, {axis!r}): {axis!r} can't be an axis: plots are by step by default; an axis is a series the run logs, like 'epoch'")
    with self._lock:
      self._axes[series] = axis
      if self._series is not None:
        self._series.set_axis(series, axis)
        self._changed = True

  # For the integrations with other trackers (qaboard/integrations/), not in the user docs: users give start_run(summary=)
  def set_summary(self, series: str, summary: str) -> None:
    """
    Changes the summary of `series` (a name or a pattern, like in `start_run(summary=)`), at any time: it is read each
    time the run's metrics are computed, so the server gets it with the run's next report.
    """
    if summary not in SUMMARIES:
      raise ValueError(f"run.set_summary({series!r}, {summary!r}): expected one of {', '.join(SUMMARIES)}")
    with self._lock:
      self._summaries[series] = summary

  @property
  def last_step(self) -> int:
    """The highest step logged so far, also before a `resume=True`: -1 before any"""
    with self._lock:
      return self._series.last_step if self._series is not None else -1

  def log_media(self, key: str, value: Any, step: int | None = None) -> int:
    """
    Saves media at a step, shown on the run's card next to the reference run's at the same step:
    `run.log_media("val/samples", [qaboard.Image(x, caption=c) for x, c in batch], step=step)`.

    `value` is a `qaboard.Image`, `Audio`, `Video`, `Table`, `Histogram`, `Text`, `Html`, `Plotly` or `File`, a
    Pillow image, a matplotlib or Plotly figure, or a list of them. Without `step`, the highest step logged so far
    (0 before any): unlike `log()`, it doesn't count as a step. The files go in the run's folder,
    media/<key>/<step>_<index>.<ext>, listed in media.jsonl (qaboard/media.py). Returns the step, -1 once the run ended.

    Mistakes in the call (a key, a step or a value of the wrong type) raise the first time it runs. A value that can't
    be saved (an array of the wrong shape, a missing file...) is said once and skipped: logging doesn't end trainings.
    """
    if not media_module.is_media(value):
      raise TypeError(f"run.log_media(): {key} is a {type(value).__name__}, not media: qaboard.Image(...), Audio, Video, Table, Histogram, Text, Html, Plotly, File, or a list of them")
    return self._log_made(key, lambda: value, step, 'log_media')

  # The helpers: everything after the value is a keyword, the same in each. See log_media().
  def log_image(self, key: str, image: Any, *, step: int | None = None, caption: str | None = None,
                boxes: Sequence[Mapping[str, Any]] | None = None, id: str | None = None) -> int:
    """
    An image at a step: a file's path, bytes, a Pillow image, a matplotlib figure, or an array (HxW, HxWxC or CxHxW,
    uint8 or floats in [0, 1]); or a list of them. `boxes`: [{"x", "y", "w", "h", "label"?, "score"?}] in pixels.
    `id`: the sample's name, to match it across steps and runs when samples come in another order.
    """
    if isinstance(image, (list, tuple)):
      if caption is not None or boxes is not None or id is not None:
        raise TypeError("run.log_image(): with a list of images, give each its caption, boxes and id: [qaboard.Image(x, caption=..., id=...), ...]")
      return self._log_made(key, lambda: [v if media_module.is_media(v) else media_module.Image(v) for v in image], step, 'log_image')
    return self._log_made(key, lambda: media_module.Image(image, caption=caption, boxes=boxes, id=id), step, 'log_image')

  def log_audio(self, key: str, audio: Any, *, sample_rate: int | None = None, step: int | None = None,
                caption: str | None = None, id: str | None = None) -> int:
    """A sound at a step: a file's path, bytes, or samples (N or NxC, floats in [-1, 1]) and their `sample_rate`."""
    return self._log_made(key, lambda: media_module.Audio(audio, sample_rate=sample_rate, caption=caption, id=id), step, 'log_audio')

  def log_video(self, key: str, video: Any, *, fps: float | None = None, step: int | None = None,
                caption: str | None = None, id: str | None = None) -> int:
    """A video at a step: a file's path, bytes, or frames (TxHxWxC, saved as a GIF with Pillow)."""
    return self._log_made(key, lambda: media_module.Video(video, fps=fps, caption=caption, id=id), step, 'log_video')

  def log_table(self, key: str, data: Any = None, *, columns: Sequence[str] | None = None, dataframe: Any = None,
                step: int | None = None, caption: str | None = None, id: str | None = None) -> int:
    """
    A table at a step: `run.log_table("predictions", rows, columns=["image", "label", "score"])`, a mapping of
    columns, a pandas DataFrame, or a `qaboard.Table`. Cells can be media, e.g. `qaboard.Image(x)`.
    """
    def table() -> Any:
      if isinstance(data, media_module.Table):
        return data
      if dataframe is not None or (hasattr(data, 'columns') and hasattr(data, 'values')):
        return media_module.Table(dataframe=dataframe if dataframe is not None else data, caption=caption, id=id)
      return media_module.Table(columns=columns, data=data, caption=caption, id=id)
    return self._log_made(key, table, step, 'log_table')

  def log_histogram(self, key: str, values: Any, *, bins: int = media_module.DEFAULT_BINS, step: int | None = None,
                    caption: str | None = None, id: str | None = None) -> int:
    """A distribution at a step, e.g. a layer's weights: shown over the steps."""
    return self._log_made(key, lambda: values if isinstance(values, media_module.Histogram) else media_module.Histogram(values, bins=bins, caption=caption, id=id), step, 'log_histogram')

  def log_text(self, key: str, text: str, *, step: int | None = None, caption: str | None = None, id: str | None = None) -> int:
    """A text at a step, e.g. what a model answers to a prompt."""
    return self._log_made(key, lambda: media_module.Text(text, caption=caption, id=id), step, 'log_text')

  def media(self, key: str | None = None) -> list[dict[str, Any]]:
    """What the run logged as media (of `key`): the lines of its media.jsonl, by key, step and index"""
    return media_module.read_media(self.output_dir, key)

  def _log_made(self, key: str, make: Callable[[], Any], step: Any, method: str) -> int:
    """Checks the call, then makes the media and saves them: what can't be is said once, the training goes on"""
    if not isinstance(key, str) or not key or key.startswith('_') or len(key) > MAX_NAME_LENGTH:
      raise ValueError(f"run.{method}(): {key!r} can't name media: names are 1 to {MAX_NAME_LENGTH} characters and don't start with '_'")
    parsed = _parse_step(step, method)
    if parsed is None:
      parsed = max(self.last_step, 0)
    elif parsed < 0:
      raise ValueError(f"run.{method}(step=...) is 0 or more, not {parsed}")
    if not self._can_log(method):
      return -1  # like log()
    self._add_media(key, parsed, make)
    return parsed

  def _add_media(self, key: str, step: int, make: Callable[[], Any]) -> None:
    if self._media is None:
      return
    try:
      self._media.add(key, step, make())
    except media_module.MediaError as e:
      self._warn_once(f"media:{key}", f"WARNING: not logging {key}: {e}")
    except Exception as e:  # a value's own code (savefig, to_json...) failing
      self._warn_once(f"media:{key}", f"WARNING: not logging {key}: {e!r}")

  def log_metrics(self, metrics: Mapping[str, Any]) -> None:
    """
    Sets metrics of the run, e.g. its evaluation at the end: `run.log_metrics({"mAP": 0.41})`. Values are numbers,
    booleans, short texts or None; wrap them in `Metric(...)` to say their unit, target and which way is better.
    Nested mappings are flattened: {"latency": {"p99": 12}} is "latency/p99". They replace a series' summary of the
    same name. The rules for values are those of the metrics `run()` returns.
    """
    if not isinstance(metrics, Mapping) or not metrics:
      raise TypeError("run.log_metrics() takes a mapping of metrics, e.g. run.log_metrics({'mAP': 0.41})")
    values, definitions = normalize(metrics, lambda message: self._warn_once(message, f"WARNING: {message}"))
    # like in what run() returns: the run's parameters
    params = values.pop('params') if isinstance(values.get('params'), Mapping) else None
    # like in what run() returns: reasons, unless it's a number
    values, reasons = split_reasons(values)
    if reasons:
      self.missed(reasons)
    cleaned = checked_metrics(values)
    if params:
      self.log_params(params)
    if not self._can_log('log_metrics'):
      return
    with self._lock:
      self._metrics.update(cleaned)
      for key, definition in definitions.items():
        self._definitions[key] = {**self._definitions.get(key, {}), **definition}
      self._changed = True

  def log_params(self, params: Mapping[str, Any]) -> None:
    """
    Reports parameters of the run, shown with its configuration in the web app: `run.log_params({"optimizer": "adamw"})`.
    Unlike `configs`, they don't identify the run: use them for what the run found out (the device, the number of
    weights, a resolved default), and `configs` for what you chose.
    """
    if not isinstance(params, Mapping):
      raise TypeError("run.log_params() takes a mapping, e.g. run.log_params({'optimizer': 'adamw'})")
    cleaned = jsonable(params)
    if not self._can_log('log_params'):
      return
    with self._lock:
      from .utils import merge
      self._params = merge(cleaned, self._params)
      self._changed = True

  def log_link(self, text: str, url: str, *, icon: str | None = None) -> None:
    """
    Links the run to a page: its model card, its dataset, a dashboard. `run.log_link("Model card", url)`. The web app
    shows it in the run's Links and as a badge on its card. The same text again replaces the link. `icon`: a
    Blueprint icon name, like "cube".
    """
    if not isinstance(text, str) or not text or not isinstance(url, str) or not url:
      raise TypeError("run.log_link() takes a text and a URL, e.g. run.log_link('Model card', 'https://...')")
    if not self._can_log('log_link'):
      return
    link = {'text': text, 'href': url, **({'icon': icon} if icon else {})}
    with self._lock:
      badges = [b for b in self._params.get('badges', []) if not (isinstance(b, dict) and b.get('text') == text)]
      self._params = {**self._params, 'badges': [*badges, link]}
      self._changed = True

  def log_artifact(self, name: str | Path, source: str | Path | bytes | None = None) -> Path | None:
    """
    Saves a file of the run: `run.log_artifact("checkpoints/last.pt", path)`. `name` is its path in the run's folder,
    `source` a file to copy, or `bytes` to write. `run.log_artifact(path)` alone copies the file under its own name.
    Saving the same name again replaces the file: they are the run's own.
    For big files, write in `run.output_dir` directly instead of copying. Returns the file's path.
    """
    if source is None:
      name, source = Path(name).name, name
    relative = self._relative(name, 'log_artifact')
    if not isinstance(source, bytes) and not Path(source).is_file():
      raise ValueError(f"{source!r} is not a file to copy. To write text, pass bytes: log_artifact(name, text.encode())")
    if not self._can_log('log_artifact'):
      return None
    return self._save_file(relative, source)

  def log_volume(self, name: str, volume: Any, *, spacing: float | Sequence[float] | None = None,
                 unit: Literal['mm', 'um', 'm'] = 'mm', axes: Literal['zyx', 'xyz'] = 'zyx') -> Path | None:
    """
    A 3D scan or a stack of images, as a file that the web app shows slice by slice next to the reference run's:
    `run.log_volume("volume", stack, spacing=(0.9, 0.3, 0.3))` saves volume.nii.gz in the run's folder (NIfTI).
    Label maps are volumes too, arrays of integers or booleans on the same grid.

    `volume` is an array or a tensor of slices, rows and columns, like stacks read with pydicom, tifffile or SimpleITK;
    `axes="xyz"` for nibabel's. `spacing`: the size of a voxel along each axis of the array, in the same order, in `unit`.
    More in write_volume() (qaboard/volumes.py). Unlike media, a volume has no step: the same name again replaces it.
    Returns the file's path, None if it can't be saved: like for media, it's said once and the run goes on.
    """
    from . import volumes
    if not isinstance(name, str) or not name:
      raise TypeError(f"run.log_volume() takes a name and an array, e.g. run.log_volume('volume', stack, spacing=0.5), not {name!r}")
    relative = self._relative(volumes.volume_name(name), 'log_volume')
    volumes.grid(spacing, unit, axes)
    if not self._can_log('log_volume'):
      return None
    try:
      array = media_module._array(volume)
      content = volumes.nifti(volume if array is None else array, spacing=spacing, unit=unit, axes=axes, compress=relative.name.endswith('.gz'))
    except media_module.MediaError as e:
      self._warn_once(f"volume:{name}", f"WARNING: not logging {name}: {e}")
      return None
    except Exception as e:  # lists that make no array, a tensor's own code
      self._warn_once(f"volume:{name}", f"WARNING: not logging {name}: {e!r}")
      return None
    if array.size > volumes.MAX_VOXELS:
      self._warn_once(f"volume:{name}", f"WARNING: {name} has {' x '.join(str(n) for n in array.shape)} voxels, the web app shows up to 512 x 512 x 512: log a cropped or smaller copy too.")
    return self._save_file(relative, content)

  def _relative(self, name: str | Path, method: str) -> Path:
    """A file's name, checked: in the run's folder"""
    relative = Path(name)
    if relative.is_absolute() or '..' in relative.parts or not relative.name:
      raise ValueError(f"{method}() takes a path inside the run's folder, like 'checkpoints/last.pt', not {str(name)!r}")
    return relative

  def _save_file(self, relative: str | Path, source: str | Path | bytes) -> Path:
    target = self.output_dir / relative
    _mkdir_shared(target.parent)
    # atomic: the web app may read the previous file
    # unique per call, and short: the file's own name can be near the system's limit
    temporary = target.with_name(f".{uuid.uuid4().hex[:16]}.tmp")
    try:
      if isinstance(source, bytes):
        temporary.write_bytes(source)
      else:
        shutil.copyfile(source, temporary)
      os.replace(temporary, target)
    finally:
      if temporary.exists():
        temporary.unlink()
    return target

  def series(self, key: str) -> list[Point]:
    """What the run logged for `key`: (step, value, time) rows"""
    if self._series is not None:
      self._series.flush(self._lock)
    return read_series(self.output_dir, key)

  def missed(self, reason: str | Sequence[str]) -> None:
    """
    Says that the run misses its targets, and why: it worked, and its result isn't good enough.
    `run.missed("no face found")`. It can miss several: each call adds a reason. The run goes on, and counts in the
    averages: use `run.fail()` when it didn't work. For a threshold on a metric, declare it instead:
    `Metric(28.1, smaller_is_better=False, target=30, target_passfail=True)`.
    """
    reasons = as_reasons(reason)
    if not reasons:
      raise TypeError("run.missed() takes the reason, that the web app shows, e.g. run.missed('no face found')")
    if not self._can_log('missed'):
      return
    with self._lock:
      self._missed = as_reasons([*self._missed, *reasons]) or []

  # --- lifecycle ---------------------------------------------------------------------------------------------------
  def finish(self) -> None:
    """Ends the run: saves its metrics and the list of its files, and tells the server. Leaving the `with` block does it."""
    self._finish(failed=False)

  def fail(self, error: BaseException | str | None = None) -> None:
    """Ends the run as failed, with the error in its log. An exception in the `with` block does it."""
    self._finish(failed=True, error=error)

  def __enter__(self) -> 'ActiveRun':
    # SIGTERM (a job that is killed, a preempted node) ends the block like Ctrl+C: the run is marked as failed.
    # Unless the program handles it: its handler decides
    if threading.current_thread() is threading.main_thread() and self._entered_sigterm is None and not stopped.left_to_users_handler():
      from .signals import interrupted_by_sigterm
      self._entered_sigterm = interrupted_by_sigterm()
      self._entered_sigterm.__enter__()
    return self

  def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
    try:
      failed = process_exit.is_failure(exc)
      self._finish(failed=failed, error=exc if failed else None)
    finally:
      if self._entered_sigterm is not None:
        self._entered_sigterm.__exit__(None, None, None)
        self._entered_sigterm = None

  # --- internals ---------------------------------------------------------------------------------------------------
  def _can_log(self, method: str) -> bool:
    """
    False, with a warning the first time, when what is logged can't be kept: the run is finished (callbacks that
    fire while a framework shuts down), or we are in a process forked from the run's (a data loader's worker), whose
    copy of the run the parent never sees. Not an error: logging doesn't end trainings.
    """
    if os.getpid() != self._pid:
      self._warn_once(f"fork:{os.getpid()}", f"WARNING: run.{method}() in another process than the run's ({os.getpid()}): not logged. Log from the process that called start_run().")
      return False
    if self._finished:
      self._warn_once('finished', f"WARNING: run.{method}(): the run is finished, not logged. Start another with start_run(), or continue this one with start_run(..., resume=True).")
      return False
    return True

  def _summary_of(self, key: str) -> str:
    """The summary of a series: its own, else the first pattern that matches its name ("val/*"), else "*"'s"""
    if key in self._summaries:
      return self._summaries[key]
    for pattern, how in self._summaries.items():
      if pattern != '*' and fnmatchcase(key, pattern):
        return how
    return self._summaries.get('*', 'last')

  def _metrics_file_state(self) -> tuple[int, int] | None:
    try:
      stat = (self.output_dir / METRICS_FILE).stat()
    except OSError:
      return None
    return stat.st_mtime_ns, stat.st_size

  def _read_metrics_file(self) -> None:
    """
    The metrics that a program wrote in the run's metrics.json while it ran, as `qa run` takes them: what the code logs
    wins. Not a file from before, e.g. an earlier attempt's: start_run() replaces it, as it always did.
    """
    state = self._metrics_file_state()
    if state is None or state == self._metrics_file_before:
      return
    try:
      metrics, definitions = read_metrics_file(self.output_dir / METRICS_FILE, lambda message: _say(f"WARNING: {message}"))
    except (OSError, ValueError) as e:
      _say(f"WARNING: could not read {self.output_dir / METRICS_FILE}, the run's code wrote it: {e}. It's replaced by the metrics the run logged.")
      return
    if metrics.get('is_failed') is True and not self.is_failed:
      _say("WARNING: the run's metrics.json says is_failed, but the run ends without an error: use run.fail() to say it failed")
    params = metrics.pop('params', None)
    metrics, reasons = split_reasons(metrics)
    with self._lock:
      if isinstance(params, Mapping):
        self._params = {**params, **self._params}
      if reasons:
        self._missed = as_reasons([*self._missed, *reasons]) or []
      self._metrics_in_file.update({key: jsonable(value) for key, value in metrics.items() if key not in RESERVED_METRICS})
      self._definitions_in_file.update(definitions)

  def _current_metrics(self, final: bool = False) -> dict[str, Any]:
    metrics: dict[str, Any] = dict(self._metrics_in_file)
    if self._series is not None:
      for key in self._series.series:
        how = self._summary_of(key)
        if how == 'none':
          continue
        value = self._series.aggregate(key, how)
        if value is not None:
          metrics[key] = value
    metrics.update(self._metrics)
    if final:
      # what the code logs under the same name wins
      metrics = {**self._measured_metrics(), **metrics}
      metrics['is_failed'] = self.is_failed
      if self._timed:
        metrics['compute_time'] = round(self._elapsed(), 3)
      if self._missed:
        metrics[MISSED] = list(self._missed)
    return metrics

  def _not_finite(self) -> dict[str, int]:
    """
    The metrics that are the last value of a series that ended NaN or infinite, and since which step: the metric is the
    last finite value, and the web app says that it isn't the run's result, nor the best one.
    """
    if self._series is None:
      return {}
    diverged = {key: step for key, step in self._series.not_finite.items()
                if key not in self._metrics and self._summary_of(key) in ('last', 'mean')}
    return dict(list(diverged.items())[:MAX_NOT_FINITE])

  def _misses(self, metrics: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What the server will say the run misses (qaboard/targets.py)"""
    return misses({**metrics, MISSED: self._missed} if self._missed else metrics, self._all_definitions(metrics))

  def _all_definitions(self, metrics: Mapping[str, Any]) -> dict[str, Any]:
    in_file = self._setup.available_metrics or {}
    in_code = with_default_direction(self._metrics_definitions(metrics, read_definitions_file(self.output_dir)), in_file)
    return {**in_file, **{key: {**(in_file.get(key) or {}), **definition} for key, definition in in_code.items()}}

  def _metrics_definitions(self, metrics: Mapping[str, Any], from_file: Mapping[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """
    Like at the end of a `qa run`: what we measure < metrics_definitions.json (`from_file`, read before taking the lock) < metrics.json
    < define_metric < Metric(...), for the run's metrics only
    """
    # how to show what we measure, unless the project's metrics file does
    measured = {} if self._system_metrics is None else {key: definition for key, definition in system_metrics.METRICS.items()
                                                       if key in system_metrics.metrics_asked(self._setup.config)[0] and key not in (self._setup.available_metrics or {})}
    return merge_definitions(metrics, measured, from_file, self._definitions_in_file, declared_metrics(), self._definitions,
                             warn=lambda message: self._warn_once(message, f"WARNING: {message}"))

  def _measured_metrics(self) -> dict[str, float]:
    """What we measured that the project wants as metrics: `outputs: {system_metrics: [peak_memory]}`"""
    if self._system_metrics is None:
      return {}
    names, unknown = system_metrics.metrics_asked(self._setup.config)
    if unknown:
      self._warn_once('system_metrics_names', f"WARNING: outputs.system_metrics in qaboard.yaml: {', '.join(unknown)} can't be a metric. Use: {', '.join(system_metrics.METRICS)}")
    return system_metrics.run_metrics(self._system_metrics.summary(), names)

  def _resources(self) -> dict[str, Any]:
    """What the server keeps as data.resources (qaboard/system_metrics.py)"""
    return {"resources": self._system_metrics.summary()} if self._system_metrics is not None else {}

  def _start(self) -> None:
    setup = self._setup
    self._metrics_file_before = self._metrics_file_state()
    if not self._resume and self._started_here_before():
      # QA-Board empties its own folders, not the one start_run(output_dir=) gave: its old media would be uploaded
      media_module.remove_logged(self.output_dir)
    with self._lock:
      self._series = SeriesWriter(self.output_dir, resume=self._resume, axes=self._axes)
      self._media = media_module.MediaLog(self.output_dir, resume=self._resume, save=self._save_file)
    # what an upload uses says nothing of what made its files
    if system_metrics.enabled(setup.config) and not setup.from_upload:
      try:
        self._system_metrics = system_metrics.SystemMetrics(self.output_dir, interval=system_metrics.interval(), resume=self._resume).start()
      except Exception as e:
        self._warn_once('system_metrics', f"WARNING: can't measure what the run uses of its machine: {e!r}")
    if setup.repo_root is not None and setup.is_default_commit:
      # what the code differs from its commit by (qaboard/local_changes.py): saved once the server says how much it may
      self._local_changes = local_changes.ForRun(
        (setup.config.get('outputs') or {}).get('local_changes'), repo_root=setup.repo_root, is_ci=setup.is_ci, commit=setup.commit,
        ignore=local_changes.inside(setup.repo_root, [self.output_dir, setup.local_dir / 'output' if setup.local_dir else None]),
      )
      for problem in self._local_changes.problems:
        self._warn_once('local_changes', f"WARNING: {problem}")
      self._data.update(self._local_changes.data())
    self._data['sdk'] = {k: v for k, v in _script_source().items() if k in ('script', 'script_sha256', 'qaboard_version')}
    if self._resume:
      self._restore()
    self._write_run_json()
    if self._capture_output:
      self._capture()
    with _active_lock:
      _active.append(self)
    install_exit_hooks()
    from_upload = self._setup.from_upload
    # (qa upload: the files are where they were, and the run is there when it says "finished")
    if not from_upload:
      _say(f"run files: {self.output_dir}")
    if self._offline:
      if self.share:
        _say("the server isn't told about the run now (share=\"later\" or QA_OFFLINE): `qa sync` sends it once it ended")
    else:
      # now, so that the run shows as running, and problems (no token, no access) show before hours of training
      self._sync(first=True)
      if self._refused_error is not None and from_upload:
        # qa upload has nothing to log meanwhile: it stops, and says why once
        self._abandon()
        raise RunRefused(self._refused_error, self.server or '', self.output_dir)
      if self.id is not None and not from_upload:
        _say(f"results: {self.url}")
        self._say_experiment()
    self._save_local_changes()
    self._thread = threading.Thread(target=self._loop, name='qaboard-run', daemon=True)
    self._thread.start()

  def _say_experiment(self) -> None:
    """
    The web app's page of the experiment: its runs on every commit, what people compare the run with. Once per process:
    a sweep's runs share it. Not the CI's, which the page hides by default
    """
    from urllib.parse import quote as url_quote
    url = f"{self.server}/{url_quote(self.project)}/runs/{url_quote(self.experiment)}"
    if self.batch != self.experiment and ('experiment', url) not in _explained:
      _explained.add(('experiment', url))
      _say(f"all the runs of {self.experiment}: {url}")

  def _save_local_changes(self) -> None:
    """The patches, in the run's folder, as far as the server allows"""
    if self._local_changes is None or self._local_changes.capture is None:
      return
    try:
      unanswered = not self._offline and bool(self.server) and self.id is None
      state = self._local_changes.save(self.output_dir, self._local_changes_level, unanswered=unanswered)
    except Exception as e:  # the run matters more
      self._warn_once('local_changes', f"WARNING: can't save the run's local changes: {e!r}")
      return
    with self._lock:
      self._data.update(self._local_changes.data())
      self._changed = True
    line = local_changes.describe(state, saved_in=str(self.output_dir / local_changes.PATCH_FILE) if (state or {}).get('patch', {}).get('path') else None)
    if line:
      _say(f"local changes: {line}")

  @property
  def refusal(self) -> ResultsError | None:
    """What the server answered when it refused the run, None when it took it or didn't answer"""
    return self._refused_error

  def _end_at_once(self, failed: bool, compute_time: float | None) -> None:
    """The end of a run that never started here: see save_ended_run()"""
    self._finished = True
    self.is_failed = failed
    # how long the row's run took, if the table says it: not how long we took to read it
    self._started_at = self._ended_at = time.time()
    self._timed, self._previous_time = compute_time is not None, compute_time or 0.0
    self._data['sdk'] = {k: v for k, v in _script_source().items() if k in ('script', 'script_sha256', 'qaboard_version')}
    if self.output_dir.is_dir():
      self._write_run_json()
      metrics = self._current_metrics(final=True)
      (self.output_dir / 'metrics.json').write_text(json.dumps(jsonable(metrics), sort_keys=True, indent=2, separators=(',', ': ')))
      if definitions := self._metrics_definitions(metrics, {}):
        (self.output_dir / DEFINITIONS_FILE).write_text(json.dumps(definitions, sort_keys=True, indent=2, separators=(',', ': ')))
      _share_permissions(self.output_dir)
    self.sent = self._sync(final=True)

  def _write_run_json(self) -> None:
    """
    What `qa run` writes when it starts, then what it doesn't: enough to know the run without the server, and what it
    logged that isn't in its series, so that `resume=True` finds it after the process was killed.
    """
    with self._lock:
      content = {
        'database': str(self.database),
        'input_path': self.input,
        'input_type': self._setup.input_type,
        'configurations': list(self.configs),
        'extra_parameters': _region_parameter(self.region),
        'platform': self.platform,
        'project': self.project,
        'commit': self.commit,
        'batch': self.batch,
        'started_with': STARTED_WITH,
        'logged': {'metrics': jsonable(self._metrics), 'metrics_file': jsonable(self._metrics_in_file), 'params': jsonable(self._params), 'compute_time': round(self._elapsed(), 3)},
      }
      self._saved_logged = (dict(self._metrics), json.dumps(jsonable(self._params), sort_keys=True))
    path = self.output_dir / 'run.json'
    temporary = path.with_name(f".run.json.{os.getpid()}.tmp")
    try:
      temporary.write_text(json.dumps(content, sort_keys=True, indent=2, separators=(',', ': ')))
      os.replace(temporary, path)
    except OSError:
      try:
        temporary.unlink()
      except OSError:
        pass
      raise

  def _started_here_before(self) -> bool:
    """Whether the folder has an earlier run of start_run(), not only files other programs wrote"""
    try:
      return json.loads((self.output_dir / 'run.json').read_text()).get('started_with') == STARTED_WITH
    except (OSError, ValueError, AttributeError):
      return False

  def _restore(self) -> None:
    """resume=True: the metrics and parameters the run logged before, and how long it ran"""
    try:
      logged = json.loads((self.output_dir / 'run.json').read_text()).get('logged') or {}
    except (OSError, ValueError, AttributeError):
      return
    if isinstance(logged.get('metrics'), dict):
      self._metrics.update(logged['metrics'])
    if isinstance(logged.get('metrics_file'), dict):
      self._metrics_in_file.update(logged['metrics_file'])
    if isinstance(logged.get('params'), dict):
      self._params.update(logged['params'])
    if isinstance(logged.get('compute_time'), (int, float)):
      self._previous_time = float(logged['compute_time'])

  def _elapsed(self) -> float:
    """How long the run ran, with what it ran before it was resumed"""
    return self._previous_time + (self._ended_at or time.time()) - self._started_at

  def _capture(self) -> None:
    from .streams import TeeStream
    try:
      self._log_file = open(self.output_dir / 'log.txt', 'a', encoding='utf-8', errors='replace')
    except OSError as e:
      _say(f"WARNING: could not save the run's log: {e}")
      return
    for name in ('stdout', 'stderr'):
      stream = getattr(sys, name)
      tee = TeeStream(stream, self._log_file)
      setattr(sys, name, tee)
      self._tees.append((name, tee, stream))

  def _release_output(self) -> None:
    from .streams import TeeStream
    for name, tee, stream in reversed(self._tees):
      current = getattr(sys, name)
      if current is tee:
        # tee.stream, not `stream`: a run we wrapped may have stepped out since
        setattr(sys, name, tee.stream)
        continue
      # another run started after us wraps our stream: we step out of the chain. What else replaced the streams stays
      while isinstance(current, TeeStream):
        if current.stream is tee:
          current.stream = tee.stream
          break
        current = current.stream
    self._tees = []
    if self._log_file is not None:
      try:
        self._log_file.close()
      except OSError:
        pass
      self._log_file = None

  def _loop(self) -> None:
    last_flush = 0.0
    last_saved = time.time()
    while not self._stop.wait(min(FLUSH_INTERVAL, self._sync_interval)):
      now = time.time()
      try:
        if now - last_flush >= FLUSH_INTERVAL:
          last_flush = now
          if self._series is not None:
            # copied under the lock, written outside: log() doesn't wait for the files
            self._series.flush(self._lock)
          with self._lock:
            unsaved = self._saved_logged != (self._metrics, json.dumps(jsonable(self._params), sort_keys=True))
          # also now and then for how long the run ran, that a resumed run adds to
          if unsaved or now - last_saved >= 15 * FLUSH_INTERVAL:
            last_saved = now
            self._write_run_json()
      except OSError as e:
        self._warn_once('files', f"WARNING: could not write the run's series: {e}")
      if not self._offline and now >= self._next_sync:
        self._sync()

  def _warn_once(self, kind: str, message: str) -> None:
    if kind not in self._warned:
      self._warned.add(kind)
      _say(message)

  def _payload(self, final: bool) -> dict[str, Any]:
    """What `qa run` sends to POST /api/v1/output/ (qaboard/api.py:notify_qa_database)"""
    setup = self._setup
    # files, read before taking the lock that log() waits for
    kept_logs = attempts.kept_logs_data(self.output_dir)
    from_file = read_definitions_file(self.output_dir)
    resources = self._resources()
    # the saved artifacts it runs from, like `qa run` says (qa.py saved_artifacts)
    artifacts = None if final else folder_hash(setup.local_dir)
    with self._lock:
      metrics = self._current_metrics(final=final)
      data = {**self._data, 'params': dict(self._params), **kept_logs, **resources, **({'artifacts': artifacts} if artifacts else {})}
      if final:
        # why it failed in a line, for lists, and the metrics not to trust
        if self.is_failed and self.error:
          data['error'] = self.error.strip()[:MAX_ERROR]
        if not_finite := self._not_finite():
          data['not_finite'] = not_finite
      if final and self._uploads_files:
        # None when the server has them all: it keeps the `data` of an earlier end
        data['files_missing'] = self._reporter.files_missing
      definitions = with_default_direction(self._metrics_definitions(metrics, from_file), setup.available_metrics)
      if final:
        self._changed = False
      # else: the server doesn't save the metrics sent with a run that starts. What was logged before it knew the run
      # (it was away) goes with the next progress report
    payload = results_payload({
      'project': self.project,
      'project_root': setup.project_root,
      'subproject': setup.subproject,
      'user': setup.user,
      'share': True,
      'batch_label': self.batch,
      'raw_batch_label': self._raw_batch,
      'platform': self.platform,
      'input_type': setup.input_type,
      'database': bucket_inputs.name_of(self.database),
      'input_path': self.input,
      'rel_input_path': self.input,
      # said by this run or not at all: the server then keeps what the input has
      **({'input_metadata': dict(self.input_metadata)} if self.input_metadata else {}),
      # not `configuration`, their legacy text: the server would parse it instead of the list
      'configurations': list(self.configs),
      'extra_parameters': _region_parameter(self.region),
      **(told(self.annotation, self.annotations) if self.region or self.annotations is not None else {}),
      'output_directory': self.output_dir,
      'is_pending': not final,
      'is_running': not final,
      # we report at least every few minutes while the run goes on: else the server fails it (qaboard/heartbeat.py)
      **({'heartbeat': True} if not final else {}),
      'metrics': jsonable(metrics),
      'data': jsonable(data),
      # the group of tests the run belongs to, shown on its card: start_run(label=..., batch=...)
      **({'batch': self._batch_name} if self._batch_name else {}),
      # the server keeps the files a resumed run sent before
      **({'keep_previous': True} if self._resume and self._uploads_files else {}),
      'public_id': self.public_id or self._chosen_public_id,
    }, is_ci=setup.is_ci, run_context=setup.run_context, commit_id=self.commit, commit=jsonable(setup.commit_data),
       # without a qaboard.yaml we send no configuration: the project keeps the one it has
       config=setup.config if setup.has_qaboard_yaml else None, metrics_file=jsonable(setup.metrics_file),
       uploads_files=self._uploads_files, default_branch=setup.default_branch)
    if setup.artifacts_commit is not None:
      payload['artifacts_commit'] = serialize_path(setup.artifacts_commit)
    if definitions:
      payload['metrics_definitions'] = definitions
    if final:
      payload['is_failed'] = self.is_failed
    return payload

  def _sync(self, first: bool = False, final: bool = False) -> bool:
    """Tells the server what the run looks like now. Returns whether it knows."""
    if self._offline or not self.server:
      return False
    if self._refused and not final:
      return False
    with self._send_lock:
      with self._lock:
        changed = self._changed
      try:
        if self.id is None or final:
          # creates the run, or says how it ended: everything, like `qa run` does
          # how it ended is lost if this fails: tried longer (idempotent, the server only empties a run's folder when it starts)
          try:
            answer = _request(self.server, 'output/', method='POST', json=self._payload(final), token=self._token, timeout=TIMEOUT,
                              retries=FINAL_RETRY_DELAYS if final else (), outlast_maintenance=final, kept=not self._uploads_files)
          except ResultsError as e:
            if e.reason != Reason.INVALID_PUBLIC_ID or not self._chosen_public_id:
              raise
            # the server doesn't take the public id we chose: it chooses one
            self._chosen_public_id = None
            answer = _request(self.server, 'output/', method='POST', json=self._payload(final), token=self._token, timeout=TIMEOUT,
                              retries=FINAL_RETRY_DELAYS if final else (), outlast_maintenance=final, kept=not self._uploads_files)
          self._reporter.reported()
          self._storage_quota = storage_quota.quota_in(answer)
          if answer.get('local_changes_level'):
            self._local_changes_level = answer['local_changes_level']
          # an integer id, or a public id from servers that hide integer ids
          if is_id(answer.get('id')):
            learned = self.id is None
            if learned or not final:
              self._server_started_at = answer.get('started_at')
            self.id = answer['id']
            # the server's: ours for a new run, its own for a run it knew, none from servers older than public ids
            self.public_id = answer['public_id'] if is_public_id(answer.get('public_id')) else None
            if not self._finished:
              # once the server knows the run: a thread sends its log and series as it goes
              self._reporter.start(self.id)
              if learned and input_previews.enabled(self._setup.config):
                # inputs that are files only: runs from code often name theirs freely
                self._reporter.send_input_preview(answer, self.project, Path(self.database) / self.input)
              if learned and self._local_changes is not None and ((self._local_changes.state or {}).get('patch') or {}).get('omitted') == 'no_answer':
                # it was away when the run started: we know now how much of the local changes it takes
                self._save_local_changes()
        elif self._live_updates and (changed or self._reporter.silent_for() >= heartbeat.INTERVAL):
          # what changed, or a heartbeat with what the run looks like: servers from before heartbeats replace the
          # run's metrics with what each request says (qaboard/heartbeat.py)
          from_file = read_definitions_file(self.output_dir)
          with self._lock:
            # the server takes badges when the run ends only
            metrics = {key: value for key, value in self._current_metrics().items() if not is_badge(value)}
            body: dict[str, Any] = {'metrics': jsonable(metrics), 'params': jsonable(self._params)}
            definitions = with_default_direction(self._metrics_definitions(metrics, from_file), self._setup.available_metrics)
            self._changed = False
          if definitions != self._sent_definitions:
            body['metrics_definitions'] = definitions
          try:
            self._reporter.progress(body, timeout=TIMEOUT)
            self._sent_definitions = definitions
          except ResultsError as e:
            # the server is away, or the token is refused: handled like the run's other requests
            if e.is_transient or e.status in (401, 403):
              raise
            # a server from before runs reported their progress (404), or one that doesn't take this run's:
            # it gets the metrics when the run ends
            self._live_updates = False
            if e.status not in (404, 405):
              self._warn_once('progress', f"WARNING: the web app will show the run's metrics when it ends, not before: {e}")
        elif self._reporter.heartbeats and self._reporter.silent_for() >= heartbeat.INTERVAL:
          # the server doesn't take this run's metrics while it runs: it must still know that it runs. Errors that
          # may pass (the server is away, the token is refused) are handled like the run's other requests
          self._reporter.beat()
      except ResultsError as e:
        with self._lock:
          self._changed = True
        # a limit of a minute (429, Retry-After we wait for) passes: asked again later. The day's or the month's is a refusal
        waits = e.status == 429 and e.is_transient
        if (e.reason and not waits) or (e.status is not None and 400 <= e.status < 500 and e.status not in (408, 429)):
          # said once: when the run ends we ask again (access can be given meanwhile), quietly if nothing changed
          self._refused_error = e
          if self._refused != str(e) and not (first and self._setup.from_upload):
            if e.reason in STORAGE_REFUSALS:
              # its error without the fix it says, then ours
              _say(f"WARNING: the server refused the run: {storage_refusal(e.reason, e.body.get('error')) or e}")
              _say(f"         {storage_fix(e.reason)}")
            else:
              _say(f"WARNING: the server refused the run: {e}")
            if not final:
              _say(f"         Logging goes on in {self.output_dir}; QA-Board is asked again when the run ends.")
          self._refused = str(e)
        else:
          self._failures += 1
          self._next_sync = time.time() + min(MAX_SYNC_INTERVAL, self._sync_interval * 2 ** min(self._failures, 6))
          if first or final:
            _say(f"WARNING: {e}")
          if first:
            _say(f"         Logging goes on in {self.output_dir}; the run will show in the web app when the server answers.")
        return False
      except Exception as e: # logging must never end a training
        self._warn_once('sync', f"WARNING: could not tell the server about the run: {e!r}")
        return False
      self._failures = 0
      self._refused = None
      self._refused_error = None
      self._next_sync = time.time() + self._sync_interval
      return True

  def _finish_upload(self) -> bool:
    """Sends the run's files before telling the server that it ended: finished runs' files don't change. Returns whether it has them"""
    if not self._uploads_files:
      return True

    def create() -> int | str | None:
      # the server never heard of the run: it has to know it, as running, to take its files
      self._sync()
      return self.id

    sent = self._reporter.finish(create=create)
    if self._reporter.uploader is None:
      if not self._refused:  # else we said why already
        _say(f"WARNING: the server doesn't have the run's files: it didn't take the run. They are in {self.output_dir}")
    elif not sent:
      _say("WARNING: the server doesn't have all the run's files:")
      for problem in self._reporter.problems():
        _say(f"         {problem}")
    return sent

  def quota_to_say(self) -> dict[str, Any] | None:
    """After the run ended, the storage quota its files nearly filled. Not when the server took none: we said why"""
    uploader = self._reporter.uploader
    return self._storage_quota if uploader is not None and uploader.refused is None else None

  def _abandon(self) -> None:
    """Ends the run without telling the server, which refused it: `qa upload`'s, before its background thread started"""
    with self._lock:
      self._finished = True
    with _active_lock:
      if self in _active:
        _active.remove(self)
    self._release_output()
    if self._system_metrics is not None:
      self._system_metrics.stop()
    if self._series is not None:
      self._series.close(self._lock)

  def _finish(self, failed: bool, error: BaseException | str | None = None) -> None:
    with self._lock:
      if self._finished:
        return
      self._finished = True
      self._ended_at = time.time()
      self.is_failed = bool(failed)
      if error is not None:
        self.error = f"{type(error).__name__}: {error}" if isinstance(error, BaseException) else str(error)
      if failed and (why := stopped.reason(self._started_at)):
        self.error = why
        self._data['stopped'] = why
    self._stop.set()
    if self._thread is not None and self._thread is not threading.current_thread():
      self._thread.join(timeout=TIMEOUT[1] + TIMEOUT[0] + 5)
    with _active_lock:
      if self in _active:
        _active.remove(self)

    if error is not None:
      text = ''.join(traceback.format_exception(type(error), error, error.__traceback__)) if isinstance(error, BaseException) else f"{error}\n"
      try:
        if self._log_file is not None:
          self._log_file.write(f"\n[ERROR] The run failed.\n{text}")
        else:
          with open(self.output_dir / 'log.txt', 'a', encoding='utf-8', errors='replace') as f:
            f.write(f"\n[ERROR] The run failed.\n{text}")
      except (OSError, ValueError):
        pass
    self._release_output()
    if self._system_metrics is not None:
      # before the manifest: system.series.json is final
      self._system_metrics.stop()

    metrics: dict[str, Any] = {}
    try:
      if self._series is not None:
        self._series.close(self._lock)
      self._read_metrics_file()
      from_file = read_definitions_file(self.output_dir)
      with self._lock:
        metrics = self._current_metrics(final=True)
        definitions = self._metrics_definitions(metrics, from_file)
      self._write_run_json()
      (self.output_dir / METRICS_FILE).write_text(json.dumps(jsonable(metrics), sort_keys=True, indent=2, separators=(',', ': ')))
      if definitions or (self.output_dir / DEFINITIONS_FILE).exists():
        (self.output_dir / DEFINITIONS_FILE).write_text(json.dumps(definitions, sort_keys=True, indent=2, separators=(',', ': ')))
      from .manifests import save_outputs_manifest, total_storage
      manifest = save_outputs_manifest(self.output_dir, config=self._setup.config)
      self._data['storage'] = total_storage(manifest)
      if self.share:
        _share_permissions(self.output_dir)
    except Exception as e:
      _say(f"WARNING: could not save the run's files: {e!r}")

    try:
      if not self.is_failed and (missed := self._misses(metrics)):
        _say(f"the run misses its targets: {describe(missed, self._all_definitions(metrics))}")
    except Exception as e:  # only words: the run ends anyway
      _say(f"WARNING: could not say which targets the run misses: {e!r}")
    if not self._offline:
      # before we send anything: killed meanwhile, the run is still there for `qa sync`
      self._save_unsent('it was stopped before the server had everything', sending=True)
      files_sent = self._finish_upload()
      known = self._sync(final=True)
      self._reporter.ended(known=known)
      self.sent = known and files_sent
      if known:
        _say(f"{'failed' if self.is_failed else 'finished'}: {self.url}")
      elif self._refused:
        _say(f"not sent, the server refused it: {self.output_dir}")
      else:
        _say(f"WARNING: the server doesn't know how the run ended. Its files are in {self.output_dir}")
      if not self._setup.from_upload and (nearly_full := self.quota_to_say()) and (message := storage_quota.message_once(nearly_full)):
        _say(f"WARNING: {message}")
      self._keep_for_later(why=None if self.sent else self._refused or ('not all its files were sent' if known else 'the server was away'))
    elif self._pid == os.getpid():
      _say(f"{'failed' if self.is_failed else 'finished'}: {self.output_dir}")
      if self.share:
        # share="later", or QA_OFFLINE=1 with share=True: a run meant for the web app, from a machine that can't reach it now
        self._keep_for_later(why='kept to send later')

  def _keep_for_later(self, why: str | None) -> None:
    """
    The server doesn't have the run, or how it ended (`why`): what to tell it is saved in the run's folder, and
    `qa sync <folder>` sends it later (qaboard/unsent.py). None: it has everything, nothing is left to send.
    """
    from . import unsent
    if why is None:
      unsent.discard(self.output_dir)
      return
    payload = self._save_unsent(why)
    if payload is None:
      return
    from shlex import quote as shell_quote
    url = unsent.url_of(self.server, payload, run_id=self.id, public_id=self.public_id or self._chosen_public_id)
    _say(f"         To send it later: qa sync {shell_quote(str(self.output_dir))}")
    if url:
      _say(f"         It will be at {url}")

  def _save_unsent(self, why: str, sending: bool = False) -> dict[str, Any] | None:
    """Saves what `qa sync` sends later. Returns it, None when it couldn't be saved"""
    from . import unsent
    if self._pid != os.getpid():
      return None
    try:
      payload = self._payload(final=True)
      unsent.save(self.output_dir, server=self.server, payload=payload, uploads_files=self._uploads_files, run_id=self.id, reason=why,
                  started_at=self._started_at, server_started_at=self._server_started_at, sending=sending)
    except Exception as e:  # the run's files are what matters, and they are there
      _say(f"WARNING: could not save the run to send it later: {e!r}")
      return None
    return payload


def install_exit_hooks() -> None:
  """
  What ends the runs nobody finished when the process does: installed once, by the first run. The integrations
  (qaboard/integrations/) start runs lazily, and call it early: a run first started at exit can't register atexit hooks.
  """
  global _hooks_installed
  with _active_lock:
    if _hooks_installed:
      return
    _hooks_installed = True
    atexit.register(_finish_at_exit)
    process_exit.watch()
    _watch_sigterm()


def _finish_at_exit() -> None:
  """Runs nobody finished end with the process: failed if it dies from an exception, or exits with an error code."""
  with _active_lock:
    runs = list(_active)
  error = process_exit.error()
  for run in reversed(runs):
    if run._pid != os.getpid(): # a forked worker: the run is its parent's
      continue
    if error is not None:
      run.fail(error)
    else:
      run.finish()


def _watch_sigterm() -> None:
  """
  A job that is killed politely (a scheduler's time limit, a preempted node, `kill`) gets SIGTERM, which ends Python
  without running what we registered: its runs would stay "running" in the web app. While runs are active, SIGTERM
  raises KeyboardInterrupt like Ctrl+C does, so that they end as failed. A program that handles SIGTERM itself keeps its
  handler: we only note that the signal came. From the main thread only, where Python lets us.
  """
  import signal
  if threading.current_thread() is not threading.main_thread():
    return
  try:
    if stopped.left_to_users_handler():
      return

    @stopped.interrupts
    def on_sigterm(signo: int, frame: Any) -> None:
      if _active:
        stopped.note(signo)
        raise KeyboardInterrupt
      signal.signal(signal.SIGTERM, signal.SIG_DFL)
      os.kill(os.getpid(), signal.SIGTERM)

    signal.signal(signal.SIGTERM, on_sigterm)
  except (ValueError, OSError):
    pass
