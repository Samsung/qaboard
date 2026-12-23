"""
The project `qa` runs in: its configuration (qaboard.yaml), its commit, where its results and artifacts are saved.

- `Project` lists all we know, `load_project()` reads it from the current folder: it prints and creates nothing.
- `current()` is the project of this process, read when it's first needed, then kept: `qa` changes directory.
- Everyone, here and in users' code, imports its fields from this module: `from qaboard.config import commit_id`
  reads the project if needed (`__getattr__`). Import them in the functions that use them, not at the top of modules:
  they would keep the values they had then.
- What only depends on the environment is a constant: `user`, `is_ci`, `on_windows`, `platform`.
"""
import os
import json
import logging
import datetime
from getpass import getuser
from pathlib import Path
from functools import cached_property
from dataclasses import dataclass, field, fields
from typing import Any

import yaml
import click

from .utils import merge, getenvs
from .git import git_head, git_show, _Repo, _Commit
from .conventions import slugify, get_commit_dirs, location_from_spec, batches_files, sends_files, namespace_for
from .iterators import flatten
from .site_config import site_config, site_qaboard_config, without_locations_from

logger = logging.getLogger(__name__)

# It's useful to know what's the platform since code is often compiled a different locations.
# For instance Linux builds are often at `build/bin/` vs `/x64/Release/` on Windows.
on_windows = os.name == 'nt'
on_linux = not on_windows

platform = 'windows' if on_windows else 'linux'


user = os.environ.get('QA_USER', getuser())
local_commit_placeholder = f'<local:{user}>'

default_platform = platform
default_batch_label = 'default'


# This flag identifies runs that happen within the CI or tuning experiments
ci_env_variables = (
    # Set by most CI tools (GitlabCI, CircleCI, TravisCI, Github Actions...) except Jenkins,
    # and by the web application during tuning runs
    'CI',
    # set by Jenkins' git plugin
    'GIT_COMMIT',
)
is_ci = any([v in os.environ for v in ci_env_variables])


@dataclass
class Project:
  """What we know about the project of a folder. The defaults are what holds outside a project."""
  # The qaboard.yaml files that were read: the root project's first, the current subproject's last
  qatools_config_paths: list[Path] = field(default_factory=list)
  # Final merged config: the site's defaults, then each qaboard.yaml
  config: dict[str, Any] = field(default_factory=dict)
  # The root project's own configuration, where project.name is the git repository's name. {} outside a project
  root_qatools_config: dict[str, Any] = field(default_factory=dict)
  # The top-most qaboard.yaml is the root project, in the folder root_qatools
  # The current subproject corresponds to the lowest qaboard.yaml, in the folder project_dir
  # None without a qaboard.yaml, but typed as the paths they are in a project: commands that need one stop first
  # (report_config), and the others check (`if project`)
  root_qatools: Path = None  # ty: ignore[invalid-assignment]
  project_dir: Path = None  # ty: ignore[invalid-assignment]
  # The project's id in QA-Board, group/repo/subproject, and the root project's: group/repo
  project: Path = None  # ty: ignore[invalid-assignment]
  project_root: Path = None  # ty: ignore[invalid-assignment]
  # from root_qatools to project_dir
  subproject: Path = Path(".")

  # The errors in the configuration that make `qa` commands refuse to run, and how to fix them
  config_errors: list[tuple[str, str]] = field(default_factory=list)
  # What qa warns about in the configuration, and how to fix it
  config_warnings: list[tuple[str, str]] = field(default_factory=list)
  # Why the project's qaboard.yaml could not be loaded, only for `qa doctor`: the other commands fail on it
  config_error: str | None = None

  # Shared results are sent to the server, instead of saved in a storage it reads (uploads_files_with)
  # only in a project: outside one, `qa` shares nothing (qa upload and start_run() decide for themselves, active_run.py)
  uploads_files: bool = False
  # The storage's folders, and the project's in them. None outside a project, and when there is no storage because
  # uploads_files: the commands that need one say so (qa.py)
  outputs_root: Path | None = None
  outputs_project_root: Path | None = None
  outputs_project: Path | None = None
  artifacts_root: Path | None = None
  artifacts_project_root: Path | None = None
  artifacts_project: Path | None = None
  # storage.artifacts.subproject, see storage_roots
  subproject_for_artifacts: Path = Path()
  # whether the storage is mounted here, before `qa` creates its folder (if it can): `qa upload` sends the files to the
  # server when it isn't, e.g. on a CI runner that doesn't mount it (qaboard/upload_command.py)
  storage_found: bool = False
  # The storage folders that don't exist, and that we couldn't create (create_storage). Only the commands that save or
  # read results there need them (see `storage_needed_by`): local runs save theirs in the project's output/ folder.
  missing_storage: list[Path] = field(default_factory=list)

  # Where git is: the closest parent of the project's folder with a .git, else the project's folder
  repo_root: Path = Path()
  is_in_git_repo: bool = False
  # The commit and branch: what the CI says, else the git HEAD, else local_commit_placeholder
  commit_id: str = local_commit_placeholder
  commit_branch: str = local_commit_placeholder
  commit_tag: str | None = None
  # This field is not used at the moment, possibly in the future we'll want to support other VCS like SVN
  commit_type: str | None = None
  commit_committer_name: str | None = user
  commit_committer_email: str | None = None
  # who wrote it: commits merged from GitHub/GitLab have the forge, or the maintainer who rebased, as committer
  commit_author_email: str | None = None
  commit_authored_datetime: str = ''
  commit_message: str | None = None
  commit_parents: list[str] = field(default_factory=list)

  # Where the commit's results and artifacts are, and those of the root project: <project>/<commit>/<subproject>.
  # When uploads_files, shared runs are saved where local runs are, and there are no artifacts: Path(), like outside a
  # project.
  outputs_commit: Path = Path()
  outputs_commit_root: Path = Path()
  artifacts_commit: Path = Path() # / subproject? FIXME: check...
  artifacts_commit_root: Path = Path()
  # A folder that the branch's commits share, e.g. for a coverage report
  artifacts_branch: Path = Path()
  artifacts_branch_root: Path = Path()

  # The settings of the inputs, and the type `qa` uses without --type
  config_inputs: dict[str, Any] = field(default_factory=dict)
  config_inputs_types: dict[str, Any] = field(default_factory=dict)
  default_input_type: str = 'default'
  default_batches_files: list = field(default_factory=list)
  # The metrics file (outputs.metrics in qaboard.yaml)
  _metrics: Any = field(default_factory=dict)
  available_metrics: dict[str, dict[str, Any]] = field(default_factory=dict)
  main_metrics: list = field(default_factory=list)

  # backward compatibility for HW_ALG's runs. And tof/swip_tof's runs: has to exist
  commit_ci_dir: Path = Path()  # artifacts_commit, used for PRODUCT_DIR
  # backward compatibility for HW_ALG/tools/ci_tools/find_valid_build.py
  ci_dir: Path | None = None  # artifacts_project_root
  # backward compat only for HW_ALG's tools/find_valid_build.py (removed 28/07/20)
  repo: Any = None
  commit: Any = None

  @cached_property
  def default_branch(self) -> str | None:
    """The repository's, only read when it's needed: it takes a git command"""
    from .git import default_branch
    return default_branch(self.repo_root if self.is_in_git_repo else None)


def load_project(lenient: bool = False) -> Project:
  """
  Reads the project of the current folder. Raises if its qaboard.yaml, or its storage settings, can't be used:
  `lenient`, for `qa doctor`, does without them.
  """
  p = Project()
  _read_config(p, lenient)
  _find_storage(p, lenient)
  _find_commit(p)
  _find_commit_folders(p)
  _read_metrics(p)
  p.commit_ci_dir, p.ci_dir = p.artifacts_commit, p.artifacts_project_root
  p.repo = _Repo(p.repo_root)
  p.commit = _Commit(p.repo, p.commit_id)
  return p


# process-wide: reset for tests by qaboard/_testing.py reset_process_state()
_current: Project | None = None

def current(lenient: bool = False) -> Project:
  """The project of this process: of the folder it was in when it first needed it. `lenient`: see load_project"""
  global _current
  if _current is None:
    # threads that need it at the same time read the same thing twice: harmless
    _current = load_project(lenient)
  return _current


_FIELDS = {f.name for f in fields(Project)}

def __getattr__(name: str) -> Any:
  """`from qaboard.config import commit_id`: the current project's. tests/test_config.py checks the names we import"""
  if name in _FIELDS:
    return getattr(current(), name)
  # Python itself asks for names, like __path__: it must not read the project
  raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def find_configs(path : Path) -> list[tuple[dict, Path]]:
    """Returns the parsed content and paths of qaboard.yaml files that should be loaded for a (sub)project at the `path`.
    Returns a tuple (configs, paths). Each element is a list - the root qaboard.yaml is first and the subproject's is last.
    """
    configsxpaths = []
    # We need a full path to iterate on the parents
    path = Path(os.path.abspath(path)) # abspath() instead of resolve(), since it fails on Windows by dereferencing mapped drives
    # We look for qaboard.yaml configuration files in the path folder and its parents
    parents = [path, *list(path.parents)]
    for parent in parents:
        qatools_config_path = parent / 'qaboard.yaml'
        if not qatools_config_path.exists():
          qatools_config_path = parent / 'qatools.yaml' # backward compatibility
          if not qatools_config_path.exists():
            continue
        with qatools_config_path.open('r', encoding='utf-8') as f:
            qatools_config = yaml.load(f, Loader=yaml.SafeLoader)
            if not qatools_config: # support empty files that just mark subprojects
              qatools_config = {}
            configsxpaths.append((qatools_config, qatools_config_path))
            if qatools_config.get('root'):
              break
    configsxpaths.reverse()
    return configsxpaths




def unloadable_config(configsxpaths: list[tuple[dict, Path]]) -> str | None:
  """Why we can't load the project from these qaboard.yaml files (`qa doctor` reports it), None if we can."""
  for qatools_config, path in configsxpaths:
    if not isinstance(qatools_config, dict):
      return f"{path} is not a mapping"
    if not isinstance(qatools_config.get('project') or {}, dict):
      return f"project in {path} is not a mapping"
    if 'include' in qatools_config:
      include = configsxpaths[0][1].parent / str(qatools_config['include'])
      if not include.exists():
        return f"{path} includes a missing file: {qatools_config['include']}"
      try:
        with include.open() as f:
          included = yaml.load(f, Loader=yaml.SafeLoader)
      except Exception as e:
        return f"Can't read {include}, included by {path}: {e}"
      if not isinstance(included, dict) or not isinstance(included.get('project') or {}, dict):
        return f"{include}, included by {path}, is not a mapping of settings"
  root_project = configsxpaths[0][0].get('project')
  if not isinstance(root_project, dict) or not isinstance(root_project.get('name'), str) or not isinstance(root_project.get('url'), str):
    return f"{configsxpaths[0][1]} needs project.name and project.url"
  return None


# The type of the settings `qa` reads when it starts: path, types. None is always allowed (empty).
SETTING_TYPES: list[tuple[tuple[str, ...], tuple]] = [
  (('inputs',), (dict,)),
  (('inputs', 'types'), (dict,)),
  (('inputs', 'batches'), (str, list)),
  (('inputs', 'groups'), (str, list)),
  (('inputs', 'database'), (str, dict)),
  (('inputs', 'previews'), (bool,)),
  (('inputs', 'cache'), (str, dict)),
  (('inputs', 'mounts'), (dict,)),
  (('outputs',), (dict,)),
  (('outputs', 'metrics'), (str,)),
  (('storage',), (str, dict)),
  (('ci_root',), (str, dict)),
  (('agent',), (dict,)),
  (('agent', 'setup'), (str,)),
  (('runners',), (dict,)),
  (('runners', 'default'), (str,)),
  (('lsf',), (dict,)),
]

def invalid_settings(config: dict) -> list[tuple[tuple[str, ...], Any, tuple]]:
  """The settings of a qaboard.yaml whose type `qa` can't use: [(path, value, expected types)]"""
  invalid = []
  for path, types in SETTING_TYPES:
    parent: Any = config
    for key in path[:-1]:
      parent = parent.get(key) if isinstance(parent, dict) else None
    if not isinstance(parent, dict) or parent.get(path[-1]) is None:
      continue
    value = parent[path[-1]]
    if not isinstance(value, types):
      invalid.append((path, value, types))
    elif isinstance(value, list) and not all(isinstance(v, (str, dict)) for v in value):
      invalid.append((path, value, types))
  runners = config.get('runners')
  if isinstance(runners, dict):
    for name, settings in runners.items():
      if name != 'default' and settings is not None and not isinstance(settings, dict):
        invalid.append((('runners', str(name)), settings, (dict,)))
  return invalid


def drop_invalid_settings(config: dict):
  """For `qa doctor`: removes the settings qa can't use, so that it can start, and say what's wrong with them."""
  for path, _, _ in invalid_settings(config):
    parent = config
    for key in path[:-1]:
      parent = parent[key]
    del parent[path[-1]]

def expand_paths(value: str, interpolation_vars):
  if "{" not in value:
    return value
  else:
    return location_from_spec(value, interpolation_vars)


def _read_config(p: Project, lenient: bool) -> None:
  """The project's names, folders and settings, from the qaboard.yaml of the current folder and its parents"""
  try:
    qatools_configsxpaths = find_configs(path=Path())
  except Exception as e: # e.g. invalid YAML
    if not lenient:
      raise
    p.config_error, qatools_configsxpaths = str(e), []
  if lenient and qatools_configsxpaths:
    p.config_error = unloadable_config(qatools_configsxpaths)
    if p.config_error:
      qatools_configsxpaths = []
  qatools_configs = [q[0] for q in qatools_configsxpaths]
  p.qatools_config_paths = qatools_config_paths = [q[1] for q in qatools_configsxpaths]
  if not qatools_config_paths:
    return

  if len(qatools_config_paths)==1:
    root_qatools = qatools_config_paths[0].parent
    project_dir = root_qatools
    root_qatools_config = qatools_configs[0]
  else:
    root_qatools, *__, project_dir = [c.parent for c in qatools_config_paths]
    root_qatools_config, *_ = qatools_configs
  subproject = project_dir.relative_to(root_qatools) if root_qatools else Path(".")

  # The site's base qaboard.yaml (e.g. from qaboard-site-sirc) provides defaults for all projects
  config = without_locations_from(site_qaboard_config(), qatools_configs)
  # take care not to mutate the root config, as its project.name is the git repo name
  for c in qatools_configs:
    if "include" in c:
      # paths will be relative to the root qaboard.yaml
      c_include_path = root_qatools / c["include"]
      with c_include_path.open(encoding='utf-8') as f:
        c_include = yaml.load(f, Loader=yaml.SafeLoader)
      c = merge(c_include, c)
    config = merge(c, config)
  if lenient:
    drop_invalid_settings(config)

  # We check for consistency
  if root_qatools_config and config:
    if root_qatools_config.get('project', {}).get('url') != config.get('project', {}).get('url'):
      p.config_errors.append((
        f"The subproject's qaboard.yaml ({qatools_config_paths[-1]}) changes project.url, from {root_qatools_config.get('project', {}).get('url')} to {config.get('project', {}).get('url')}: qa refuses to run.",
        f"Remove project.url from {qatools_config_paths[-1]}: subprojects use the root qaboard.yaml's ({qatools_config_paths[0]}).",
      ))

  # we support "prefix/{root_path.name}" to make configuration easier for groups
  # that have tons of small repos configured the name
  interpolation_vars = {"root_path": root_qatools, "project_path": project_dir}
  root_qatools_config['project']['name'] = expand_paths(root_qatools_config['project']['name'], interpolation_vars)
  config['project']['name'] = expand_paths(config['project']['name'], interpolation_vars)
  # A name without namespace (`name: isp`) goes in project.namespace, else $QABOARD_NAMESPACE, when one is set:
  # `alice/isp`. Without either, names stay as they are (docs/design/user-management.md, Appendix G)
  namespace = namespace_for(root_qatools_config['project'])
  if namespace:
    original = root_qatools_config['project']['name']
    root_qatools_config['project']['name'] = f"{namespace}/{original}"
    if config['project']['name'] == original:
      config['project']['name'] = root_qatools_config['project']['name']
  # project.url is optional: the git remote, or the CI, say where the repository is
  for project_config in (root_qatools_config['project'], config['project']):
    if project_config.get('url'):
      project_config['url'] = expand_paths(project_config['url'], interpolation_vars)


  # We identify sub-qatools projects using the location of qaboard.yaml related to the project root
  # It's not something the user should change...
  project_root = Path(root_qatools_config['project']['name'])
  project = project_root / subproject
  uncoherent_name = config['project']['name'] not in [root_qatools_config['project']['name'], project]
  if uncoherent_name:
    p.config_errors.append((
      f"The subproject's qaboard.yaml ({qatools_config_paths[-1]}) changes project.name, from {root_qatools_config['project']['name']} to {config['project']['name']}: qa refuses to run.",
      f"Remove project.name from {qatools_config_paths[-1]}: subprojects are named after their folder, e.g. {project.as_posix()}.",
    ))
  # make sure everything is consistent even if users call this directly
  config['project']['name'] = project.as_posix()
  root_qatools_config['project']['name'] = project_root.as_posix()

  p.root_qatools, p.project_dir, p.root_qatools_config = root_qatools, project_dir, root_qatools_config
  p.config, p.project, p.project_root, p.subproject = config, project, project_root, subproject
  p.config_inputs = config.get('inputs', {})
  p.config_inputs_types = p.config_inputs.get('types', {})
  p.default_input_type = p.config_inputs_types.get('default', 'default')
  p.default_batches_files = batches_files(config, None, project, subproject, root_qatools)


def storage_roots(config: dict, project: Path, subproject: Path, user_name: str | None = None) -> tuple[Path, Path, Path]:
  """
  `user_name` replaces {user} in the storage settings, by default the current user.
  Invalid settings raise ValueError, TypeError, or KeyError for an unknown {variable}.
  """
  if user_name is not None:
    user_ = user_name
  # useful when migration results to a new default location
  elif 'QABOARD_NO_CACHE_USER' in os.environ:
    user_ = os.environ.get('QA_USER', getuser())
  else:
    user_ = user
  if 'ci_root' in config:
    # click.secho('DEPRECATION WARNING: the config key "ci_root" was renamed "storage"', fg='yellow', err=True)
    config['storage'] = config['ci_root']
  config_storage: str | dict = os.environ.get('QA_STORAGE') or config.get('storage', {})
  interpolation_vars = {"project": project, "subproject": subproject, "user": user_}
  spec_artifacts = config_storage.get('artifacts', config_storage) if isinstance(config_storage, dict) else config_storage
  spec_outputs = config_storage.get('outputs', config_storage) if isinstance(config_storage, dict) else config_storage
  artifacts_root = location_from_spec(spec_artifacts, interpolation_vars)
  outputs_root = location_from_spec(spec_outputs, interpolation_vars)
  # some project are submodules and rely in relative paths outside of the project itself
  # so we need some way to save their artifacts as if they were actually subprojects.
  # For example, if the real root is HW_ALG, with build in HW_ALG/CIS/build/Release/bin/cde_cis
  # and the project being HW_ALG/ALG_GEN/BAS/Block, defining artifacts as ../../../CIS/build/Release/bin/cde_cis
  # we'd need it to have in qaboard.yaml: storage.artifacts.subproject: ALG_GEN/BAS/{project.name}
  # and recreate the implicit hierarchy.
  if isinstance(spec_artifacts, dict) and "subproject" in spec_artifacts:
    subproject_for_artifacts = location_from_spec(spec_artifacts["subproject"], interpolation_vars)
  else:
    subproject_for_artifacts = Path()
  return outputs_root, artifacts_root, subproject_for_artifacts

def mkdir(path: Path, missing_storage: list[Path]):
  if not path.exists():
    try:
      path.mkdir(parents=True)
      click.secho(f'Created: {path}', fg='blue', err=True)
    except Exception:
      if path not in missing_storage:
        missing_storage.append(path)

def create_storage():
  """Creates the storage's folders if they don't exist and we can, else they are the `missing_storage`"""
  p = current()
  if p.outputs_root and p.artifacts_root:
    mkdir(p.outputs_root, p.missing_storage)
    mkdir(p.artifacts_root, p.missing_storage)


# Commands that always use the storage, and what for
commands_using_storage = {
  'save-artifacts': '`qa save-artifacts` saves the build there',
  'check-bit-accuracy': '`qa check-bit-accuracy` reads the reference results there',
  'optimize': '`qa optimize` saves its results there',
}

def storage_needed_by(command: str | None, share: bool, is_ci: bool) -> str | None:
  """Why a command needs the storage, or None if it doesn't. Runs in CI or with --share save their results there."""
  if command in ('auth', 'init', 'project'):
    return None
  if is_ci:
    return 'In CI, `qa` saves results there'
  if share:
    return '`qa` saves results there'
  return commands_using_storage.get(command) if command else None


def report_config() -> bool:
  """Prints what's wrong in the project's configuration, and how to fix it. Whether `qa` must refuse to run."""
  from .ui import error, warning
  p = current()
  if not p.qatools_config_paths:
    if 'QABOARD_TUNING' not in os.environ:
      error(f"No qaboard.yaml in {Path().resolve()} or its parent folders.",
            hint="Run `qa` in your project, or `qa init` to start a new one.")
    else:
      error(f"No qaboard.yaml in {Path().resolve()}: the commit's artifacts seem missing.",
            hint=f"To save them, in your project: git checkout {os.environ.get('GIT_COMMIT', 'your-commit')}, build what is needed, then `qa save-artifacts`.")
    return True
  for message, hint in p.config_errors:
    error(message, hint=hint)
  for message, hint in p.config_warnings:
    warning(message, hint=hint)
  return bool(p.config_errors)

def report_missing_storage(needed_by: str | None, environ=os.environ) -> bool:
  """
  Whether the command must stop because the storage it needs is missing, after an error that says what to do.
  When it doesn't need it, we warn about it, once: not again in the runs `qa batch` starts.
  `needed_by` is why the command needs the storage, see `storage_needed_by`.
  """
  missing_storage = current().missing_storage
  if not missing_storage:
    return False
  paths = ', '.join(f'"{p}"' for p in missing_storage)
  if needed_by:
    from .ui import error
    # Sites can explain how to get storage for new projects: first, their servers may not accept files
    storage_help = site_config('QABOARD_STORAGE_HELP')
    error(f'The storage path does not exist, and qa could not create it: {paths}\n{needed_by}.',
          hint=[storage_help,
                'Send the results to the QA-Board server instead: set `storage: upload` in qaboard.yaml, or QA_STORAGE=upload for this machine only.',
                'Or mount the storage that the server reads there. If it is elsewhere on this machine, set QA_STORAGE to its folder.'])
    return True
  if 'QA_BATCH' not in environ:
    from .ui import warning
    warning(f'The storage path does not exist: {paths}. Results stay in output/, not shown in QA-Board, and CI runs and `qa save-artifacts` need it.',
            hint='Set QA_STORAGE=upload (or `storage: upload` in qaboard.yaml) to send results to the QA-Board server, or mount the storage.')
  return False

def default_share(offline: bool = False) -> tuple[bool, str | None]:
  """
  Whether `qa` shows results in QA-Board, and if not, why, for people. Runs are always shared, like start_run()'s,
  unless --offline, when no server is set, or when the shared storage isn't on this machine.
  """
  p = current()
  if offline or not p.root_qatools_config:
    return False, None
  from .credentials import default_server, may_send_to
  server, source = default_server()
  if not may_send_to(server):
    return False, "no QA-Board server is configured: set QABOARD_URL, or sign in with `qa auth login --server <url>`"
  if is_ci:
    return True, None
  if source is None:
    return False, "no QA-Board server is set: set QABOARD_URL, or sign in with `qa auth login --server <url>`"
  if p.missing_storage and not p.uploads_files:
    paths = ', '.join(str(path) for path in p.missing_storage)
    return False, f"the shared storage isn't on this machine ({paths}): set QA_STORAGE=upload to send the files to the server, or mount it"
  return True, None


def uploads_files_with(config: dict, environ=os.environ) -> bool:
  """
  Whether shared results are sent to the server over HTTP (qaboard/upload.py), instead of saved in a storage it reads:
  `storage: upload` in qaboard.yaml (or the site's), QA_STORAGE=upload, or no storage settings at all.
  """
  return sends_files(config, environ.get('QA_STORAGE'))


def _find_storage(p: Project, lenient: bool) -> None:
  """The storage's folders, from the project's settings"""
  if not p.root_qatools_config:
    return
  p.uploads_files = uploads_files_with(p.config)
  if p.uploads_files:
    return
  try:
    p.outputs_root, p.artifacts_root, p.subproject_for_artifacts = storage_roots(p.config, p.project, p.subproject)
  except (KeyError, ValueError, TypeError) as e:
    # e.g. a storage without a "linux" key. `qa doctor` reports it
    if not isinstance(e, KeyError) and not lenient:
      raise
    p.outputs_root = p.artifacts_root = Path()
    if isinstance(e, KeyError):
      p.config_warnings.append((
        f"`storage` in qaboard.yaml, where outputs & artifacts are saved, uses an unknown variable: {{{e.args[0]}}}. qa uses {Path().resolve()} instead.",
        "Use {project}, {subproject} or {user}, e.g.:\nstorage:\n  linux: /mnt/qaboard\n  windows: \"\\\\server\\share\\qaboard\"",
      ))
  p.storage_found = p.outputs_root.is_dir()
  p.artifacts_project_root = p.artifacts_root / p.project_root
  p.artifacts_project = p.artifacts_root / p.project
  p.outputs_project_root = p.outputs_root / p.project_root
  p.outputs_project = p.outputs_root / p.project


# CI providers, and what tells them apart: QA-Board shows users their own runs, and can hide the CI's
ci_providers = (
  ('gitlab', 'GITLAB_CI'),
  ('github', 'GITHUB_ACTIONS'),
  ('jenkins', 'JENKINS_URL'),
  ('azure', 'TF_BUILD'),
  ('buildkite', 'BUILDKITE'),
  ('circleci', 'CIRCLECI'),
  ('teamcity', 'TEAMCITY_VERSION'),
  ('bitbucket', 'BITBUCKET_BUILD_NUMBER'),
  ('drone', 'DRONE'),
  ('travis', 'TRAVIS'),
)


# These always set CI too: without it, someone unset it to run on their own, e.g. to try a pipeline's script
providers_that_set_ci = ('gitlab', 'github', 'buildkite', 'circleci', 'bitbucket', 'drone', 'travis')


def run_context(environ=os.environ) -> dict:
  """
  Where `qa` runs: {"origin": "webapp" | "ci" | "local", ...}. Runs QA-Board starts set QABOARD_TUNING (and CI, like
  pipelines). For CI pipelines: the provider, links to the pipeline and job, and who triggered them, when we know.
  """
  if 'QABOARD_TUNING' in environ:
    return {"origin": "webapp"}
  provider = next((name for name, variable in ci_providers if environ.get(variable)), None)
  if not any(v in environ for v in ci_env_variables) and (not provider or provider in providers_that_set_ci):
    return {"origin": "local"}
  context = {"origin": "ci", "provider": provider or "unknown"}
  if provider == 'gitlab':
    context.update(pipeline_url=environ.get('CI_PIPELINE_URL'), job_url=environ.get('CI_JOB_URL'),
                   triggered_by=environ.get('GITLAB_USER_EMAIL') or environ.get('GITLAB_USER_LOGIN'))
  elif provider == 'github':
    server, repository, run_id = environ.get('GITHUB_SERVER_URL'), environ.get('GITHUB_REPOSITORY'), environ.get('GITHUB_RUN_ID')
    if server and repository and run_id:
      context['pipeline_url'] = f"{server}/{repository}/actions/runs/{run_id}"
    context['triggered_by'] = environ.get('GITHUB_TRIGGERING_ACTOR') or environ.get('GITHUB_ACTOR')
  elif provider == 'jenkins':
    context.update(job_url=environ.get('BUILD_URL'), triggered_by=environ.get('BUILD_USER_EMAIL') or environ.get('BUILD_USER_ID'))
  elif provider == 'buildkite':
    context.update(job_url=environ.get('BUILDKITE_BUILD_URL'), triggered_by=environ.get('BUILDKITE_BUILD_CREATOR_EMAIL'))
  return {k: v for k, v in context.items() if v}


def github_pull_request_head() -> str | None:
  """In Github Actions workflows triggered by pull requests, the last commit of the pull request."""
  if not os.environ.get('GITHUB_EVENT_NAME', '').startswith('pull_request'):
    return None
  try:
    with open(os.environ['GITHUB_EVENT_PATH'], encoding='utf-8') as f:
      return json.load(f)['pull_request']['head']['sha']
  except (KeyError, OSError, ValueError, TypeError):
    return None


def _git_head_or_placeholder(p: Project) -> tuple[str, str]:
  """The (branch, commit) of the git HEAD, or placeholders outside git or if the HEAD can't be read."""
  if p.is_in_git_repo:
    try:
      return git_head(p.repo_root)
    except (OSError, ValueError) as e: # e.g. a .git pointer to a missing directory, an undecodable file
      p.config_warnings.append((f'Could not read the git HEAD, using placeholders: {e}', "Run qa in a git checkout: `git status` says what's wrong with this one."))
  return local_commit_placeholder, local_commit_placeholder


def read_commit(commit_id: str) -> dict[str, Any]:
  """
  What git says about a commit: its committer, author, date, parents and message. Raises when the repository of the
  current directory doesn't have it. Also for runs that `qaboard.start_run()` attaches to another commit.
  """
  fields = ['%cn', '%ce', '%ae', '%aI', '%P', "%B"]
  committer_name, committer_email, author_email, authored_datetime, parents, message = git_show("%n".join(fields), commit_id).split('\n', maxsplit=len(fields)-1)
  return {
    'committer_name': committer_name, 'committer_email': committer_email, 'author_email': author_email,
    'authored_datetime': authored_datetime, 'parents': parents.split(), 'message': message,
  }


def _find_commit(p: Project) -> None:
  """The commit we run: what the CI says, and what git knows about it"""
  # TODO: refactor in git.py, consider calling git directly...
  # some projects are submodules, and for those the parent git repo is not what we are interested in
  # so we cannot start the search at root_qatools
  repo_root = Path(os.environ.get('QA_REPO', str(p.project_dir if p.project_dir else Path())))
  for d in (repo_root, *list(repo_root.parents)):
    if (d / '.git').exists():
      p.is_in_git_repo = True
      repo_root = d
      break
  p.repo_root = repo_root

  # If possible we'll complete the information later
  commit_id = commit_branch = None
  if is_ci:
    p.commit_type = p.config.get('project', {}).get('type', 'git')
    # Different CI tools use different environment variables to tell us
    # what commit and branch we're running on
    commit_sha_variables = (
        'CI_COMMIT_SHA', # GitlabCI
        'GIT_COMMIT',    # Jenkins, git plugin
        'CIRCLE_SHA1',   # CircleCI
        'TRAVIS_COMMIT', # TravisCI
        'GITHUB_SHA'     # Github Actions
    )
    # For pull requests, Github Actions' GITHUB_SHA is a temporary merge commit: we use the PR's last commit
    commit_id = github_pull_request_head() or getenvs(commit_sha_variables)

    branch_env_variables = (
        'CI_COMMIT_TAG',      # GitlabCI, only when building tags
        'CI_COMMIT_REF_NAME', # GitlabCI
        'GIT_BRANCH',         # Jenkins
        'gitlabBranch',       # Jenkins gitlab plugin
        'CIRCLE_BRANCH',      # CircleCI
        'TRAVIS_BRANCH',      # TravisCI
        'GITHUB_HEAD_REF',    # Github Actions, the source branch of pull requests
        'GITHUB_REF_NAME',    # Github Actions, the branch or tag
        'GITHUB_REF'          # Github Actions
    )
    commit_branch = getenvs(branch_env_variables)
    if commit_branch:
      commit_branch = commit_branch.replace('origin/', '').replace('refs/heads/', '').replace('refs/tags/', '')

    tag_env_variables = (
        'CI_COMMIT_TAG',      # GitlabCI
        'GIT_TAG_NAME',       # Jenkins git plugin
        'CIRCLE_TAG',         # CircleCI
        'TRAVIS_TAG',         # TravisCI
    )
    p.commit_tag = getenvs(tag_env_variables)
    if not p.commit_tag and os.environ.get('GITHUB_REF_TYPE') == 'tag':
      p.commit_tag = os.environ.get('GITHUB_REF_NAME')
  if not commit_id or not commit_branch:
    fallback_branch, fallback_id = _git_head_or_placeholder(p)
    commit_branch = commit_branch or fallback_branch
    commit_id = commit_id or fallback_id
  p.commit_id, p.commit_branch = commit_id, commit_branch

  p.commit_authored_datetime = os.environ.get("GIT_AUTHORED_DATETIME", datetime.datetime.now(datetime.UTC).isoformat())
  p.commit_message = os.environ.get("GIT_MESSAGE")
  if commit_id and p.is_in_git_repo:
    try:
      _commit = read_commit(commit_id)
      p.commit_committer_name, p.commit_committer_email, p.commit_author_email = _commit['committer_name'], _commit['committer_email'], _commit['author_email']
      if not p.commit_authored_datetime:
        p.commit_authored_datetime = _commit['authored_datetime']
      if not p.commit_message:
        p.commit_message = _commit['message']
      p.commit_parents = _commit['parents']
    except Exception as e:
      # The commit can be missing from the clone (shallow CI clones, the first commit in a repo like in our tests...),
      # or come from the CI's environment variables: we do without what git would tell us about it.
      logger.info("git doesn't know the commit %s: %s", commit_id, e)


def _find_commit_folders(p: Project) -> None:
  """Where the commit's results and artifacts are"""
  if p.artifacts_project_root:
    p.artifacts_branch_root = p.artifacts_project_root / 'branches' / slugify(p.commit_branch) / p.subproject_for_artifacts
    p.artifacts_branch = p.artifacts_branch_root / p.subproject

  if p.root_qatools_config and p.uploads_files:
    # Without a storage, shared runs are saved where local runs are, <project>/output/...: `qa` sends their files to the
    # server from there (qaboard/upload.py)
    p.outputs_commit_root = p.root_qatools
    p.outputs_commit = p.project_dir
  elif p.root_qatools_config:
    assert p.artifacts_project_root
    assert p.outputs_project_root
    commit_dirs = get_commit_dirs(p.commit_id, p.repo_root)
    p.artifacts_commit_root = p.artifacts_project_root / commit_dirs / p.subproject_for_artifacts
    p.artifacts_commit      = p.artifacts_commit_root / p.subproject
    p.outputs_commit_root   = p.outputs_project_root   / commit_dirs
    p.outputs_commit        = p.outputs_commit_root / p.subproject

  # When running qa from a folder with a commit's artifacts,
  # there is no information about the git commit, no .git/ folder.
  # During tuning/extra runs, QA-Board will provide this info using
  # the QA_OUTPUTS_COMMIT and GIT_COMMIT environment variables
  if 'QA_OUTPUTS_COMMIT' in os.environ:
    p.outputs_commit = Path(os.environ['QA_OUTPUTS_COMMIT'])


def repo_default_branch() -> str | None:
  """The repository's default branch (git.default_branch), read once"""
  return current().default_branch


def reference_branch() -> str:
  """
  The project's reference branch: project.reference_branch in qaboard.yaml, else the repository's default branch,
  else main. Like the server's (backend/reference_branch.py), which keeps the first default branch runs send it.
  """
  config = current().config
  configured = (config.get('project') or {}).get('reference_branch') if isinstance(config.get('project'), dict) else None
  return str(configured) if configured else (repo_default_branch() or 'main')


def commit_data() -> dict[str, Any]:
  """What we tell QA-Board about the commit, with results: enough for it to create a commit it doesn't know."""
  p = current()
  return {
    'commit_branch': p.commit_branch,
    'commit_tag': p.commit_tag,
    'commit_committer_name': p.commit_committer_name,
    'commit_committer_email': p.commit_committer_email,
    'commit_author_email': p.commit_author_email,
    'commit_authored_datetime': p.commit_authored_datetime,
    'commit_parents': p.commit_parents,
    'commit_message': p.commit_message,
  }


def commit_outputs_dir(commit, outputs_project_root: Path, subproject: Path) -> Path:
  """Where the runs of a (sub)project's commit are saved in the storage"""
  return outputs_project_root / get_commit_dirs(commit, current().repo_root) / subproject


def get_default_configuration(input_settings) -> str:
  from .conventions import serialize_config
  default_configuration = input_settings.get('configs', input_settings.get('configurations', input_settings.get('configuration', [])))
  default_configuration = list(flatten(default_configuration))
  return serialize_config(default_configuration)

def get_default_database(inputs_settings, interpolation_vars=None):
  # All recordings used should be stored at the same location
  # We will refer to them by their relative path related to the "database"
  # `interpolation_vars` fills {project} and {subproject}, by default with the current project's (the server passes the commit's)
  if 'type' in inputs_settings and inputs_settings['type'] in inputs_settings and 'database' in inputs_settings[inputs_settings['type']]:
    database_spec = inputs_settings[inputs_settings['type']]['database']
  else:
    database_spec = inputs_settings.get('database', {})
  if interpolation_vars is None:
    p = current()
    interpolation_vars = {"project": p.project, "subproject": p.subproject}
  try:
    database = location_from_spec(database_spec, interpolation_vars)
  except Exception:
    database = Path("/")
  return Path(database)


def _read_metrics(p: Project) -> None:
  """The metrics' names, units... from the file named by outputs.metrics in qaboard.yaml"""
  metrics_file = p.config.get('outputs', {}).get('metrics')
  if metrics_file:
    metrics_file_path = Path(p.root_qatools / metrics_file)
    if not metrics_file_path.exists():
      p.config_warnings.append((f"The metrics file {metrics_file} doesn't exist (outputs.metrics in qaboard.yaml): QA-Board shows your metrics without their names and units.",
                              f"Create it, or fix outputs.metrics in qaboard.yaml. `qa init` writes an example: qa/metrics.yaml"))
    else:
      with metrics_file_path.open(encoding="utf-8", errors="surrogateescape") as f:
        try:
          p._metrics = yaml.load(f, Loader=yaml.SafeLoader)
        except Exception as e:
          from .ui import yaml_problem
          p.config_errors.append((f"Can't parse the metrics file {metrics_file}: {yaml_problem(e)}", f"Fix the YAML syntax in {metrics_file_path}."))
        if p._metrics is not None and not isinstance(p._metrics, dict):
          p.config_errors.append((f"The metrics file {metrics_file} must be a mapping, with available_metrics: and main_metrics:.", f"Fix {metrics_file_path}. `qa init` writes an example."))
          p._metrics = {}
        # an empty file, or `available_metrics:` with only comments under it, are null
        p.available_metrics = (p._metrics or {}).get('available_metrics') or {}
        p.main_metrics = (p._metrics or {}).get('main_metrics') or []
