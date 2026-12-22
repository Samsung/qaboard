"""
Provides a default QA configuration for the projects, by reading the configuration file and the environment variables.
"""
import os
import sys
import json
import datetime
from getpass import getuser
from pathlib import Path
from typing import Any

import yaml
import click

from .utils import merge, getenvs
from .git import git_head, git_show
from .conventions import slugify, get_commit_dirs, location_from_spec, batches_files, sends_files
from .iterators import flatten
from .site_config import site_config, site_qaboard_config, without_locations_from


# In case the qaboard.yaml configuration has errors, we don't want to exit directly.
# but first show all the errors that need to be fixed.
config_has_error = False


def invoked_command(argv: list[str]) -> str | None:
  """The `qa` command in argv, e.g. "batch" for `qa --share --label x batch my-batch`. None if there is none."""
  # the options of the `qa` group that take a value
  options_with_values = {'--platform', '-c', '--configuration', '--config', '-l', '--label', '--tuning', '--tuning-filepath', '--database', '--type'}
  args = iter(argv[1:])
  for arg in args:
    if arg in options_with_values:
      next(args, None)
    elif not arg.startswith('-'):
      return arg
  return None


def is_qa_program(argv: list[str]) -> bool:
  """Whether the program is `qa` (or `python -m qaboard`), not another program that imports qaboard."""
  if not argv:
    return False
  program = Path(argv[0])
  return program.stem in ('qa', 'qa-script') or (program.name == '__main__.py' and program.parent.name == 'qaboard')


# Don't lots of verbose info if the users just wants the help, or start a new project
ignore_config_errors = len(sys.argv)==1 or '--help' in sys.argv or 'init' in sys.argv
# `qa auth` and `qa runs` don't need a project: we don't even read qaboard.yaml, it may have errors
is_auth_command = sys.argv[1:2] in (['auth'], ['runs'])
ignore_config_errors = ignore_config_errors or is_auth_command
# `qa doctor` says what's wrong in qaboard.yaml, the storage... with how to fix it: it starts even if they are wrong
is_doctor_command = is_qa_program(sys.argv) and invoked_command(sys.argv) == 'doctor'
ignore_config_errors = ignore_config_errors or is_doctor_command
# `qa upload` saves files as a run, also outside a project: it says itself what it misses (qaboard/upload_command.py)
# `qa fetch-artifacts` and `qa send-batch-log` only talk to the server
# `qa completion` and `qa version` don't need one either, nor `qa project` (it uses the project's name when there is one)
COMMANDS_WITHOUT_PROJECT = ('upload', 'fetch-artifacts', 'send-batch-log', 'restore', 'completion', 'version', 'project', 'agent', 'api')


def sends_unsent_runs(argv: list[str]) -> bool:
  """`qa sync [folders]`, not `qa sync --input x`: it sends runs their server didn't get (qaboard/unsent.py), from any folder"""
  return invoked_command(argv) == 'sync' and not any(arg in ('-i', '--input') or arg.startswith('--input=') for arg in argv)


is_command_without_project = is_qa_program(sys.argv) and (invoked_command(sys.argv) in COMMANDS_WITHOUT_PROJECT or sends_unsent_runs(sys.argv))
ignore_config_errors = ignore_config_errors or is_command_without_project
# `qa --version`, and shell completion (qaboard/completion.py): it prints nothing but candidates, without a project too
ignore_config_errors = ignore_config_errors or '--version' in sys.argv or '_QA_COMPLETE' in os.environ
# The errors in the configuration that make `qa` commands refuse to run, and how to fix them: `qa doctor` reports them
config_errors: list[tuple[str, str]] = []
# What qa warns about in the configuration, and how to fix it
config_warnings: list[tuple[str, str]] = []
# When the code is imported we care less about warnings...
ignore_config_errors = ignore_config_errors or not sys.argv or not sys.argv[0].endswith('qa')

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

# Why the project's qaboard.yaml could not be loaded, only for `qa doctor`: the other commands fail on it
config_error: str | None = None
try:
  qatools_configsxpaths = find_configs(path=Path()) if not is_auth_command else []
except Exception as e: # e.g. invalid YAML
  if not is_doctor_command:
    from .ui import yaml_problem, verbose, fail
    # the `qa` command says what's wrong, without the traceback. Code that imports qaboard gets the exception.
    if isinstance(e, yaml.YAMLError) and is_qa_program(sys.argv) and not verbose():
      fail(f"{getattr(getattr(e, 'problem_mark', None), 'name', None) or 'qaboard.yaml'} is not valid YAML: {yaml_problem(e)}",
           hint="Fix the YAML syntax at that line. `qa doctor` checks qaboard.yaml.")
    raise
  config_error, qatools_configsxpaths = str(e), []
if is_doctor_command and qatools_configsxpaths:
  config_error = unloadable_config(qatools_configsxpaths)
  if config_error:
    qatools_configsxpaths = []
qatools_configs = [q[0] for q in qatools_configsxpaths]
qatools_config_paths = [q[1] for q in qatools_configsxpaths]
if not qatools_configsxpaths:
  config_has_error = True
  if not ignore_config_errors:
    from .ui import error
    if 'QABOARD_TUNING' not in os.environ:
      error(f"No qaboard.yaml in {Path().resolve()} or its parent folders.",
            hint="Run `qa` in your project, or `qa init` to start a new one.")
    else:
      error(f"No qaboard.yaml in {Path().resolve()}: the commit's artifacts seem missing.",
            hint=f"To save them, in your project: git checkout {os.environ.get('GIT_COMMIT', 'your-commit')}, build what is needed, then `qa save-artifacts`.")


def expand_paths(value: str, interpolation_vars):
  if "{" not in value:
    return value
  else:
    return location_from_spec(value, interpolation_vars)


# Final merged config
config : dict[str, Any] = {}

# The top-most qaboard.yaml is the root project
# The current subproject corresponds to the lowest qaboard.yaml
if not qatools_config_paths:
  # None without a qaboard.yaml, but typed as the paths they are in a project: commands that need one stop first
  # (ui.error above), and the others check (`if project`)
  root_qatools: Path = None  # ty: ignore[invalid-assignment]
  project_dir: Path = None  # ty: ignore[invalid-assignment]
  root_qatools_config: dict[str, Any] = {}
  project: Path = None  # ty: ignore[invalid-assignment]
  project_root: Path = None  # ty: ignore[invalid-assignment]
  subproject = Path(".")
  interpolation_vars = {}
else:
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
  if is_doctor_command:
    drop_invalid_settings(config)

  # We check for consistency
  if root_qatools_config and config:
    if root_qatools_config.get('project', {}).get('url') != config.get('project', {}).get('url'):
      config_has_error = True
      config_errors.append((
        f"The subproject's qaboard.yaml ({qatools_config_paths[-1]}) changes project.url, from {root_qatools_config.get('project', {}).get('url')} to {config.get('project', {}).get('url')}: qa refuses to run.",
        f"Remove project.url from {qatools_config_paths[-1]}: subprojects use the root qaboard.yaml's ({qatools_config_paths[0]}).",
      ))
      if not ignore_config_errors:
        from .ui import error
        error(f"The subproject's qaboard.yaml ({qatools_config_paths[-1]}) changes project.url, from {root_qatools_config.get('project', {}).get('url')} to {config.get('project', {}).get('url')}.",
              hint=f"Remove project.url from {qatools_config_paths[-1]}: subprojects use the root qaboard.yaml's.")

  # we support "prefix/{root_path.name}" to make configuration easier for groups
  # that have tons of small repos configured the name
  interpolation_vars = {"root_path": root_qatools, "project_path": project_dir}
  root_qatools_config['project']['name'] = expand_paths(root_qatools_config['project']['name'], interpolation_vars)
  config['project']['name'] = expand_paths(config['project']['name'], interpolation_vars)
  # A name without namespace (`name: isp`) goes in project.namespace, else $QABOARD_NAMESPACE, when one is set:
  # `alice/isp`. Without either, names stay as they are (docs/design/user-management.md, Appendix G)
  from .conventions import namespace_for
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
    config_has_error = True
    config_errors.append((
      f"The subproject's qaboard.yaml ({qatools_config_paths[-1]}) changes project.name, from {root_qatools_config['project']['name']} to {config['project']['name']}: qa refuses to run.",
      f"Remove project.name from {qatools_config_paths[-1]}: subprojects are named after their folder, e.g. {project.as_posix()}.",
    ))
    if not ignore_config_errors:
      from .ui import error
      error(f"The subproject's qaboard.yaml ({qatools_config_paths[-1]}) changes project.name, from {root_qatools_config['project']['name']} to {config['project']['name']}.",
            hint=f"Remove project.name from {qatools_config_paths[-1]}: subprojects are named after their folder, e.g. {project.as_posix()}.")
  # make sure everything is consistent even if users call this directly
  config['project']['name'] = project.as_posix()
  root_qatools_config['project']['name'] = project_root.as_posix()


# It's useful to know what's the platform since code is often compiled a different locations.
# For instance Linux builds are often at `build/bin/` vs `/x64/Release/` on Windows.
on_windows = os.name == 'nt'
on_linux = not on_windows

platform = 'windows' if on_windows else 'linux'


user = os.environ.get('QA_USER', getuser())
local_commit_placeholder = f'<local:{user}>'


def storage_roots(config: dict, project: Path, subproject: Path, user_name: str | None = None, raise_errors: bool = False) -> tuple[Path, Path, Path]:
  """
  `user_name` replaces {user} in the storage settings, by default the current user.
  Invalid settings raise ValueError or TypeError, except for `qa doctor` (it reports them), unless `raise_errors`.
  """
  if user_name is not None:
    user_ = user_name
  # useful when migration results to a new default location
  elif 'QABOARD_NO_CACHE_USER' in os.environ:
    user_ = os.environ.get('QA_USER', getuser())
  else:
    user_ = user
  try:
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
    if not artifacts_root or not outputs_root:
      raise KeyError
  except (KeyError, ValueError, TypeError) as e:
    # e.g. a storage without a "linux" key. `qa doctor` reports it
    if not isinstance(e, KeyError) and (raise_errors or not is_doctor_command):
      raise
    artifacts_root = Path()
    outputs_root = Path()
    subproject_for_artifacts = Path()
    if not ignore_config_errors:
      from .ui import error
      error('Could not find the storage settings that define where outputs & artifacts are saved.',
            hint=['Add to qaboard.yaml:\nstorage:\n  linux: /mnt/qaboard\n  windows: "\\\\server\\share\\qaboard"',
                  None if site_config('QABOARD_SITE_CONFIG') else 'If your organization has a site package (qaboard-site-...), install it to get default settings.'])
  return outputs_root, artifacts_root, subproject_for_artifacts

# The storage folders that don't exist, and that we couldn't create. Only the commands that save or read results
# there need them (see `storage_needed_by`): local runs save theirs in the project's output/ folder.
missing_storage: list[Path] = []

def mkdir(path: Path):
  # `qa doctor` changes nothing: it says whether qa could create it
  if is_doctor_command:
    return
  if not path.exists():
    try:
      path.mkdir(parents=True)
      click.secho(f'Created: {path}', fg='blue', err=True)
    except Exception:
      if path not in missing_storage:
        missing_storage.append(path)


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


# No messages for --help, `qa init`, `qa auth` or when imported. Unlike `ignore_config_errors`, it doesn't change
# once a warning was shown.
shows_config_messages = not ignore_config_errors

def report_missing_storage(needed_by: str | None, environ=os.environ) -> bool:
  """
  Whether the command must stop because the storage it needs is missing, after an error that says what to do.
  When it doesn't need it, we warn about it, once: not again in the runs `qa batch` starts.
  `needed_by` is why the command needs the storage, see `storage_needed_by`.
  """
  if not missing_storage or not shows_config_messages:
    return False
  paths = ', '.join(f'"{p}"' for p in missing_storage)
  if needed_by:
    from .ui import error
    # Sites can explain how to get storage for new projects
    storage_help = site_config('QABOARD_STORAGE_HELP')
    error(f'The storage path does not exist, and qa could not create it: {paths}\n{needed_by}.',
          hint=['Create the folder, mount your shared storage there, or set QA_STORAGE (or `storage` in qaboard.yaml) to a folder your QA-Board server reads.',
                storage_help])
    return True
  if 'QA_BATCH' not in environ:
    from .ui import warning
    warning(f'The storage path does not exist: {paths}. Results stay in output/, not shown in QA-Board, and CI runs and `qa save-artifacts` need it.',
            hint='Create or mount it, or set QA_STORAGE (QA_STORAGE=upload sends results to the server).')
  return False

def default_share(offline: bool = False) -> tuple[bool, str | None]:
  """
  Whether `qa` shows results in QA-Board, and if not, why, for people. Runs are always shared, like start_run()'s,
  unless --offline, when no server is set, or when the shared storage isn't on this machine.
  """
  if offline or not root_qatools_config:
    return False, None
  from .credentials import default_server, may_send_to
  server, source = default_server()
  if not may_send_to(server):
    return False, "no QA-Board server is configured: set QABOARD_URL, or sign in with `qa auth login --server <url>`"
  if is_ci:
    return True, None
  if source is None:
    return False, "no QA-Board server is set: set QABOARD_URL, or sign in with `qa auth login --server <url>`"
  if missing_storage and not uploads_files:
    paths = ', '.join(str(p) for p in missing_storage)
    return False, f"the shared storage isn't on this machine ({paths}): mount it, or set QA_STORAGE=upload to send the files to the server"
  return True, None


def uploads_files_with(config: dict, environ=os.environ) -> bool:
  """
  Whether shared results are sent to the server over HTTP (qaboard/upload.py), instead of saved in a storage it reads:
  `storage: upload` in qaboard.yaml (or the site's), QA_STORAGE=upload, or no storage settings at all.
  """
  return sends_files(config, environ.get('QA_STORAGE'))

# only in a project: outside one, `qa` shares nothing (qa upload and start_run() decide for themselves, active_run.py)
uploads_files = bool(root_qatools_config) and uploads_files_with(config)

outputs_root: Path | None
storage_found = False
artifacts_root: Path | None
artifacts_project_root: Path | None
artifacts_project: Path | None
outputs_project_root: Path | None
outputs_project: Path | None
if root_qatools_config:
  assert project
  assert project_root
  if uploads_files:
    # There is no storage: like outside a project, its folders are None. The commands that need one say so (qa.py)
    outputs_root = artifacts_root = None
    subproject_for_artifacts = Path()
    artifacts_project_root = artifacts_project = outputs_project_root = outputs_project = None
  else:
    outputs_root, artifacts_root, subproject_for_artifacts = storage_roots(config, project, subproject)
    # whether the storage is mounted here, before we create its folder (if we can): `qa upload` sends the files to the
    # server when it isn't, e.g. on a CI runner that doesn't mount it (qaboard/upload_command.py)
    storage_found = outputs_root.is_dir()
    mkdir(outputs_root)
    mkdir(artifacts_root)
    artifacts_project_root = artifacts_root / project_root
    artifacts_project = artifacts_root / project
    outputs_project_root = outputs_root / project_root
    outputs_project = outputs_root / project
else:
  outputs_root = None
  artifacts_root = None
  subproject_for_artifacts = Path()
  artifacts_project_root = None
  artifacts_project = None
  outputs_project_root = None
  outputs_project = None


# This flag identifies runs that happen within the CI or tuning experiments
ci_env_variables = (
    # Set by most CI tools (GitlabCI, CircleCI, TravisCI, Github Actions...) except Jenkins,
    # and by the web application during tuning runs
    'CI',
    # set by Jenkins' git plugin
    'GIT_COMMIT',
)
is_ci = any([v in os.environ for v in ci_env_variables])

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


if is_ci:
    # This field is not used at the moment, possibly in the future we'll want to support other VCS like SVN
    commit_type = config.get('project', {}).get('type', 'git')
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
    commit_tag = getenvs(tag_env_variables)
    if not commit_tag and os.environ.get('GITHUB_REF_TYPE') == 'tag':
      commit_tag = os.environ.get('GITHUB_REF_NAME')
else:
    commit_type = None
    # If possible we'll complete the information later
    commit_id = None
    commit_branch = None
    commit_tag = None


# TODO: refactor in git.py, consider calling git directly...
# some projects are submodules, and for those the parent git repo is not what we are interested in
# so we cannot start the search at root_qatools
repo_root = Path(os.environ.get('QA_REPO', str(project_dir if project_dir else Path())))
is_in_git_repo = False
for d in (repo_root, *list(repo_root.parents)):
  if (d / '.git').exists():
    is_in_git_repo = True
    repo_root = d
    break


def _git_head_or_placeholder(repo_root: Path) -> tuple[str, str]:
  """The (branch, commit) of the git HEAD, or placeholders outside git or if the HEAD can't be read."""
  if is_in_git_repo:
    try:
      return git_head(repo_root)
    except (OSError, ValueError) as e: # e.g. a .git pointer to a missing directory, an undecodable file
      from .ui import warning
      warning(f'Could not read the git HEAD, using placeholders: {e}')
  return local_commit_placeholder, local_commit_placeholder


if not commit_id or not commit_branch:
    fallback_branch, fallback_id = _git_head_or_placeholder(repo_root)
    commit_branch = commit_branch or fallback_branch
    commit_id = commit_id or fallback_id

if artifacts_project_root:
    artifacts_branch_root = artifacts_project_root / 'branches' / slugify(commit_branch) / subproject_for_artifacts
    artifacts_branch = artifacts_branch_root / subproject
else:
    artifacts_branch_root = Path()
    artifacts_branch = Path()

commit_committer_name: str | None = user
commit_committer_email: str | None = None
# who wrote it: commits merged from GitHub/GitLab have the forge, or the maintainer who rebased, as committer
commit_author_email: str | None = None
commit_authored_datetime = os.environ.get("GIT_AUTHORED_DATETIME", datetime.datetime.now(datetime.UTC).isoformat())
commit_message: str | None = os.environ.get("GIT_MESSAGE")
commit_parents: list[str] = []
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


if commit_id and is_in_git_repo:
  try:
    _commit = read_commit(commit_id)
    commit_committer_name, commit_committer_email, commit_author_email = _commit['committer_name'], _commit['committer_email'], _commit['author_email']
    if not commit_authored_datetime:
      commit_authored_datetime = _commit['authored_datetime']
    if not commit_message:
      commit_message = _commit['message']
    commit_parents = _commit['parents']
  except Exception as e:
    # The commit can be missing from the clone (shallow CI clones, the first commit in a repo like in our tests...),
    # or come from the CI's environment variables: we do without what git would tell us about it.
    if 'QA_VERBOSE' in os.environ:
      print(e, file=sys.stderr)


# process-wide: reset for tests by qaboard/_testing.py reset_process_state()
_default_branch: list[str | None] = []

def repo_default_branch() -> str | None:
  """The repository's default branch (git.default_branch), read once"""
  if not _default_branch:
    from .git import default_branch
    _default_branch.append(default_branch(repo_root if is_in_git_repo else None))
  return _default_branch[0]


def reference_branch() -> str:
  """
  The project's reference branch: project.reference_branch in qaboard.yaml, else the repository's default branch,
  else main. Like the server's (backend/reference_branch.py), which keeps the first default branch runs send it.
  """
  configured = (config.get('project') or {}).get('reference_branch') if isinstance(config.get('project'), dict) else None
  return str(configured) if configured else (repo_default_branch() or 'main')


def commit_data() -> dict[str, Any]:
  """What we tell QA-Board about the commit, with results: enough for it to create a commit it doesn't know."""
  return {
    'commit_branch': commit_branch,
    'commit_tag': commit_tag,
    'commit_committer_name': commit_committer_name,
    'commit_committer_email': commit_committer_email,
    'commit_author_email': commit_author_email,
    'commit_authored_datetime': commit_authored_datetime,
    'commit_parents': commit_parents,
    'commit_message': commit_message,
  }


def commit_outputs_dir(commit, outputs_project_root: Path, subproject: Path) -> Path:
  """Where the runs of a (sub)project's commit are saved in the storage"""
  return outputs_project_root / get_commit_dirs(commit, repo_root) / subproject


if root_qatools_config and uploads_files:
  assert project_dir and root_qatools
  # Without a storage, shared runs are saved where local runs are, <project>/output/...: `qa` sends their files to the
  # server from there (qaboard/upload.py). There are no artifacts: placeholders, like outside a project
  artifacts_commit_root = Path()
  artifacts_commit = Path()
  outputs_commit_root = root_qatools
  outputs_commit = project_dir
elif root_qatools_config:
  assert artifacts_project_root
  assert outputs_project_root
  commit_dirs = get_commit_dirs(commit_id, repo_root)
  artifacts_commit_root = artifacts_project_root / commit_dirs / subproject_for_artifacts
  artifacts_commit      = artifacts_commit_root / subproject
  outputs_commit_root   = outputs_project_root   / commit_dirs
  outputs_commit        = commit_outputs_dir(commit_id, outputs_project_root, subproject)
else:
  artifacts_commit_root = Path()
  artifacts_commit = Path() # / subproject? FIXME: check...
  outputs_commit_root = Path()
  outputs_commit = Path() # / subproject? FIXME: check...
# backward compatibility for HW_ALG's runs. And tof/swip_tof's runs: has to exist
commit_ci_dir = artifacts_commit  # used for PRODUCT_DIR
# backward compatibility for HW_ALG/tools/ci_tools/find_valid_build.py
ci_dir = artifacts_project_root

# When running qa from a folder with a commit's artifacts,
# there is no information about the git commit, no .git/ folder.
# During tuning/extra runs, QA-Board will provide this info using
# the QA_OUTPUTS_COMMIT and GIT_COMMIT environment variables
if 'QA_OUTPUTS_COMMIT' in os.environ:
  outputs_commit = Path(os.environ['QA_OUTPUTS_COMMIT'])



default_platform = platform
default_batch_label = 'default'

config_inputs = config.get('inputs', {})

default_batches_files = batches_files(config, None, project, subproject, root_qatools)

config_inputs_types = config_inputs.get('types', {})
default_input_type = config_inputs_types.get('default', 'default')


def get_default_configuration(input_settings) -> str:
  from .conventions import serialize_config
  default_configuration = input_settings.get('configs', input_settings.get('configurations', input_settings.get('configuration', [])))
  default_configuration = list(flatten(default_configuration))
  return serialize_config(default_configuration)

def get_default_database(inputs_settings, interpolation_vars=None):
  # All recordings used should be stored at the same location
  # We will refer to them by their relative path related to the "database"
  # `interpolation_vars` fills {project} and {subproject}, by default with the current project's (the server passes the commit's)
  global ignore_config_errors
  if 'type' in inputs_settings and inputs_settings['type'] in inputs_settings and 'database' in inputs_settings[inputs_settings['type']]:
    database_spec = inputs_settings[inputs_settings['type']]['database']
  else:
    database_spec = inputs_settings.get('database', {})
  if interpolation_vars is None:
    interpolation_vars = {"project": project, "subproject": subproject}
  try:
    database = location_from_spec(database_spec, interpolation_vars)
  except Exception:
    database = Path("/")
  if not database:
    database = "."
    if not ignore_config_errors:
      from .ui import warning
      warning('Could not find the default database location, defaulting to "."',
              hint='Add to qaboard.yaml:\ninputs:\n  database:\n    linux: /mnt/datasets\n    windows: "\\\\server\\datasets"')
      ignore_config_errors = True
  return Path(database)




_metrics: dict = {}
available_metrics: dict[str, dict[str, Any]] = {}
main_metrics: list = []

metrics_file = config.get('outputs', {}).get('metrics')
if metrics_file:
  metrics_file_path = Path(root_qatools / metrics_file)
  if not metrics_file_path.exists():
    config_warnings.append((f"The metrics file {metrics_file} doesn't exist (outputs.metrics in qaboard.yaml): QA-Board shows your metrics without their names and units.",
                            f"Create it, or fix outputs.metrics in qaboard.yaml. `qa init` writes an example: qa/metrics.yaml"))
    if not ignore_config_errors:
      from .ui import warning
      warning(f'Could not find the file containing metrics: {metrics_file} (outputs.metrics in qaboard.yaml)',
              hint='Create it, or fix outputs.metrics in qaboard.yaml. `qa init` writes an example: qa/metrics.yaml')
      ignore_config_errors = True
  else:
    with metrics_file_path.open(encoding="utf-8", errors="surrogateescape") as f:
      try:
        _metrics = yaml.load(f, Loader=yaml.SafeLoader)
      except Exception as e:
        config_has_error = True
        config_errors.append((f"Can't parse the metrics file {metrics_file}: {e}", f"Fix the YAML syntax in {metrics_file_path}."))
        if not ignore_config_errors:
          from .ui import error, yaml_problem
          error(f'Unable to parse {metrics_file}: {yaml_problem(e)}', hint=f"Fix the YAML syntax in {metrics_file_path}.")
          ignore_config_errors = False
      if _metrics is not None and not isinstance(_metrics, dict):
        config_has_error = True
        config_errors.append((f"The metrics file {metrics_file} must be a mapping, with available_metrics: and main_metrics:.", f"Fix {metrics_file_path}. `qa init` writes an example."))
        if not ignore_config_errors:
          from .ui import error
          error(f'The metrics file {metrics_file} must be a mapping, with available_metrics: and main_metrics:', hint="`qa init` writes an example: qa/metrics.yaml")
        _metrics = {}
      # an empty file, or `available_metrics:` with only comments under it, are null
      available_metrics = (_metrics or {}).get('available_metrics') or {}
      main_metrics = (_metrics or {}).get('main_metrics') or []

# reexport for backward compat

# backward compat only for HW_ALG's tools/find_valid_build.py (removed 28/07/20)
from .git import _Repo, _Commit
repo = _Repo(repo_root)
commit = _Commit(repo, commit_id)
