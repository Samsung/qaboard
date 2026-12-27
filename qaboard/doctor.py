"""
`qa doctor`: checks what you need to run batches with QA-Board, and says how to fix each problem.

Each check is a small function that returns Checks (qaboard/checks.py), from what it's given: they are tested alone
(tests/test_doctor.py). `run_doctor` gathers what they need from qaboard.config and the API settings, and prints
the checks as they come. Runners check themselves with BaseRunner.doctor().

Rules for the checks:
- Quick: the network checks have short timeouts, and stop at the first failure.
- They change nothing: writing tests create a temporary file and delete it. Only `--test-job` starts jobs.
- A failed check says what to do, in a form people can copy: commands, a qaboard.yaml snippet, whom to ask.
- They never print secrets: tokens and passwords are masked.
"""
import os
import sys
import re
import json
import uuid
import errno
import shutil
import fnmatch
import tempfile
import subprocess
from pathlib import Path
from urllib.parse import quote
from typing import Any
from collections.abc import Callable, Iterable, Iterator

import click
import yaml

from .checks import Check, OK, WARNING, ERROR, SKIPPED
from .http_client import LOG_HOOKS


DOCS = "https://samsung.github.io/qaboard/docs"
ISSUES = "https://github.com/Samsung/qaboard/issues"
SCHEMA_URL = "https://samsung.github.io/qaboard/qaboard.schema.json"

def docs(page: str) -> str:
  """The URL of a docs page, by its id, e.g. docs('lsf-integration#limiting-concurrency')"""
  return f"{DOCS}/{page}"


# (connect, read) timeouts of the requests to QA-Board: `qa doctor` must be quick even if the server is down
TIMEOUT = (3.05, 5)
# Below this, we warn that the storage may soon be full
LOW_DISK_SPACE = 1024 ** 3
CONFIG_NAMES = ('qaboard.yaml', 'qatools.yaml')


def run_command(command: str, timeout: float = 15, cwd: str | None = None) -> tuple[int | None, str]:
  """Runs a shell command: (its exit code, None if it timed out, and its output: stdout and stderr together)."""
  try:
    out = subprocess.run(command, shell=True, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         encoding='utf-8', errors='replace', timeout=timeout)
  except subprocess.TimeoutExpired as e:
    output = e.output.decode('utf-8', 'replace') if isinstance(e.output, bytes) else (e.output or '')
    return None, output
  return out.returncode, out.stdout or ''


def config_module():
  """The qaboard.config module: in qaboard/__init__.py, `qaboard.config` is the configuration's dict."""
  import importlib
  return importlib.import_module('qaboard.config')


def tail(text: str, lines: int = 5) -> str:
  """The last lines of a command's output, to quote it in a message."""
  return '\n'.join(line.rstrip() for line in (text or '').strip().splitlines()[-lines:])


def mask_token(token: str, prefix: str | None = None) -> str:
  """What we show of a token: the prefix the server shows too, or its first characters."""
  if prefix:
    return f"{prefix}..."
  shown = 12 if token.startswith('qab_') else 4
  return f"{token[:shown]}..." if len(token) > 2 * shown else "****"


def mask_url_password(url: str) -> str:
  """
  Hides the secrets in URLs: pyamqp://user:secret@host/vhost => pyamqp://user:****@host/vhost, ?password=secret...
  Also in each URL of a list, like kombu's failover brokers "url1;url2".
  """
  url = re.sub(r'(://[^/@:;\s]*:)[^@/;\s]*@', r'\1****@', str(url))
  return re.sub(r'((?:password|passwd|pwd|token|secret|api_key|apikey)=)[^&;\s]*', r'\1****', url, flags=re.IGNORECASE)


def plural(n: int, word: str, words: str | None = None) -> str:
  return f"{n} {word if n == 1 else (words or word + 's')}"


def human_size(size: float) -> str:
  for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
    if size < 1024 or unit == 'TB':
      return f"{size:.0f} {unit}" if unit in ('B', 'KB') else f"{size:.1f} {unit}"
    size /= 1024
  return f"{size:.1f} PB"


###############################################################################
# qa and qaboard.yaml
###############################################################################

def latest_version() -> str | None:
  """
  The latest qaboard version, from the cache `qa` keeps (see check_for_updates.py). When its last check failed, or
  there was none, asked now (1 s at most), and else the version an earlier check found.
  """
  from .check_for_updates import cache_path, read_cache, latest_qaboard_version
  cached = read_cache(cache_path()) or {}
  known = cached.get('version') if isinstance(cached.get('version'), str) else None
  if known and not cached.get('failed'):
    return known
  if 'QA_NO_CHECK_FOR_UPDATES' in os.environ:
    return known
  return latest_qaboard_version(quiet=True) or known


def check_version(current: str, latest: str | None, python: tuple[int, ...] = tuple(sys.version_info[:3])) -> Check:
  """`qa` is up to date, and Python is recent enough."""
  from .check_for_updates import version_key, upgrade_command
  python_str = '.'.join(str(n) for n in python)
  name = "qa version"
  if python[:2] < (3, 11):
    return Check(name, WARNING, f"qa {current} on Python {python_str}: qa needs Python 3.11 or later.",
                 fix=f"Use Python 3.11 or later, e.g. in a new virtual environment:\n  python3 -m venv .venv && . .venv/bin/activate && pip install qaboard\nDocs: {docs('installation')}")
  if current == 'unknown':
    return Check(name, OK, f"qa from a source checkout (its version is unknown), on Python {python_str}")
  current_key, latest_key = version_key(current), version_key(latest) if latest else None
  if current_key is not None and latest_key is not None and current_key < latest_key:
    return Check(name, WARNING, f"qa {current} is not the latest version ({latest}).", fix=f"{upgrade_command()}")
  checked = "" if latest else " (could not check for a newer version)"
  return Check(name, OK, f"qa {current}{checked}, on Python {python_str}")


def yaml_problem(e: Exception) -> str:
  """A YAML error in one line, with where it is."""
  mark = getattr(e, 'problem_mark', None)
  problem = getattr(e, 'problem', None) or str(e)
  where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark is not None else ''
  return f"{problem}{where}"


PROJECT_SNIPPET = """project:
  name: group/repo      # your project in QA-Board, usually your git repository's path
  url: https://github.com/group/repo
  entrypoint: qa/main.py"""


def find_config_files(start: Path) -> tuple[list[tuple[dict[str, Any], Path]], Check | None]:
  """
  The qaboard.yaml files of the project at `start`, root first, like config.find_configs,
  and an ERROR Check if one can't be read or is not valid YAML.
  """
  found: list[tuple[dict[str, Any], Path]] = []
  start = Path(os.path.abspath(start))
  for parent in [start, *start.parents]:
    path = next((parent / n for n in CONFIG_NAMES if (parent / n).is_file()), None)
    if path is None:
      continue
    try:
      with path.open(encoding='utf-8') as f:
        content = yaml.safe_load(f)
    except yaml.YAMLError as e:
      return found, Check("qaboard.yaml", ERROR, f"{path} is not valid YAML: {yaml_problem(e)}.",
                          fix=f"Fix the YAML syntax at that line: check the indentation (spaces, not tabs), and quote values with `:` or `#`.\nDocs: {docs('project-init')}")
    except (OSError, UnicodeDecodeError) as e:
      return found, Check("qaboard.yaml", ERROR, f"Can't read {path}: {e}.", fix=f"ls -l {path}")
    if content is None: # empty files mark subprojects
      content = {}
    if not isinstance(content, dict):
      return found, Check("qaboard.yaml", ERROR, f"{path} must be a mapping of settings (key: value), not a {type(content).__name__}.",
                          fix=f"For instance:\n{PROJECT_SNIPPET}\nDocs: {docs('project-init')}")
    found.append((content, path))
    if content.get('root'):
      break
  found.reverse()
  return found, None


def schema_errors(content: dict[str, Any]) -> list[str] | None:
  """The errors of a qaboard.yaml against its JSON schema, as "path: message". None if jsonschema isn't installed."""
  try:
    from jsonschema import Draft202012Validator
  except ImportError:
    return None
  schemas_dir = Path(__file__).parent / 'schemas'
  schema = json.loads((schemas_dir / 'qaboard.schema.json').read_text())
  kwargs: dict[str, Any] = {}
  try:
    from referencing import Registry, Resource
    schemas = [json.loads(p.read_text()) for p in schemas_dir.glob('*.schema.json')]
    kwargs['registry'] = Registry().with_resources((s['$id'], Resource.from_contents(s)) for s in schemas)
  except ImportError:
    pass
  validator = Draft202012Validator(schema, **kwargs)
  errors = sorted(validator.iter_errors(content), key=lambda e: list(str(p) for p in e.absolute_path))
  return [f"{'.'.join(str(p) for p in e.absolute_path) or '(top)'}: {e.message}" for e in errors]


def check_config(start: Path, load_error: str | None = None) -> Iterator[Check]:
  """
  qaboard.yaml is found from `start`, is valid YAML, has what `qa` needs, and matches its JSON schema
  (when jsonschema is installed). `load_error` is why qaboard.config could not load it, if it failed.
  """
  name = "qaboard.yaml"
  found, error = find_config_files(start)
  if error:
    yield error
    return
  if not found:
    yield Check(name, ERROR, f"No qaboard.yaml in {Path(os.path.abspath(start))} or its parent folders.",
                fix=f"Run qa in your project's folder: cd path/to/your/project\nTo add QA-Board to a project, run in its folder:\n  qa init\nDocs: {docs('project-init')}")
    return
  root_config, root_path = found[0]
  problems = []
  project = root_config.get('project')
  missing = [k for k in ('name', 'url') if not (isinstance(project, dict) and isinstance(project.get(k), str) and project.get(k))]
  if missing:
    problems.append(Check(name, ERROR, f"{root_path} needs project.{' and project.'.join(missing)}, as text.",
                          fix=f"In {root_path}:\n{PROJECT_SNIPPET}\nDocs: {docs('project-init')}"))
  for content, path in found:
    include = content.get('include')
    if include and not (root_path.parent / str(include)).exists():
      problems.append(Check(name, ERROR, f"{path} includes {include}, which doesn't exist (paths are relative to {root_path.parent}).",
                            fix=f"Fix `include:` in {path}, or create {root_path.parent / str(include)}"))
  # settings qa can't use: other commands fail on them
  from .config import invalid_settings
  wrong_types = []
  for content, path in found:
    entrypoint = (content.get('project') or {}).get('entrypoint') if isinstance(content.get('project'), dict) else None
    invalid = invalid_settings(content) + ([(('project', 'entrypoint'), entrypoint, (str,))] if entrypoint is not None and not isinstance(entrypoint, str) else [])
    for keys, value, types in invalid:
      kinds = ' or '.join({'str': 'a path or text', 'list': 'a list of paths', 'dict': 'a mapping (key: value)'}[t.__name__] for t in types)
      wrong_types.append(f"{path if len(found) > 1 else path.name}: {'.'.join(keys)} must be {kinds}, not {str(value)[:40]!r}")
  if wrong_types:
    problems.append(Check(name, ERROR, "qa can't use these settings:\n" + '\n'.join(f"  {e}" for e in wrong_types),
                          fix=f"Fix them in qaboard.yaml: see the examples in the docs: {docs('project-init')}\n"
                              f"Editors check qaboard.yaml as you type with this first line:\n  # yaml-language-server: $schema={SCHEMA_URL}"))
  if problems:
    yield from problems
    return
  if load_error:
    yield Check(name, ERROR, f"qa can't load the project's configuration: {load_error}", fix=f"Fix {root_path}\nDocs: {docs('project-init')}")
    return

  where = str(root_path) if len(found) == 1 else f"{root_path}, and {found[-1][1]} for this subproject"
  all_errors: list[str] = []
  checked = True
  for content, path in found:
    errors = schema_errors(content)
    if errors is None:
      checked = False
      break
    all_errors.extend(e if len(found) == 1 else f"{path}: {e}" for e in errors)
  if all_errors:
    shown = '\n'.join(f"  {e}" for e in all_errors[:5]) + (f"\n  ...and {len(all_errors) - 5} more" if len(all_errors) > 5 else '')
    yield Check(name, WARNING, f"{where} has settings qa doesn't know, or of the wrong type:\n{shown}",
                fix=f"Fix them: qa ignores unknown settings, e.g. with a typo.\nEditors check qaboard.yaml as you type with this first line:\n  # yaml-language-server: $schema={SCHEMA_URL}")
    return
  yield Check(name, OK, where + ('' if checked else " (not checked against the schema: pip install jsonschema)"))


def check_project(project: Path | None, project_root: Path | None, subproject: Path, config: dict[str, Any], root: Path) -> Iterator[Check]:
  """The project's name, its entrypoint (the code `qa run` runs), and its batches files."""
  if not project:
    return
  sub = f" (subproject {subproject.as_posix()} of {Path(project_root).as_posix()})" if project_root and str(subproject) not in ('', '.') else ''
  yield Check("Project", OK, f"{Path(project).as_posix()}{sub}")

  entrypoint = (config.get('project') or {}).get('entrypoint')
  name = "Entrypoint"
  if entrypoint is not None and not isinstance(entrypoint, str):
    # check_config says so
    return
  if not entrypoint:
    yield Check(name, ERROR, "project.entrypoint isn't set: `qa run` doesn't know what code to run.",
                fix=f"In qaboard.yaml, the Python file with your run(context) function:\nproject:\n  entrypoint: qa/main.py\nDocs: {docs('running-your-code')}")
  else:
    path = root / entrypoint
    if not path.is_file():
      yield Check(name, ERROR, f"{entrypoint} doesn't exist (project.entrypoint, relative to {root}).",
                  fix=f"Fix project.entrypoint in qaboard.yaml, or create it: qa init writes an example.\nDocs: {docs('running-your-code')}")
    else:
      try:
        compile(path.read_text(encoding='utf-8', errors='replace'), str(path), 'exec')
        yield Check(name, OK, f"{entrypoint}")
      except SyntaxError as e:
        yield Check(name, ERROR, f"{entrypoint} has a syntax error, line {e.lineno}: {e.msg}", fix=f"python -m py_compile {path}")
      except (OSError, ValueError) as e:
        yield Check(name, ERROR, f"qa can't read {entrypoint}: {e}", fix=f"ls -l {path}   # ask its owner for read access")


def check_batches_files(batches_files: list[Any], root: Path) -> Check:
  """The files that define the batches `qa batch` runs: listed, existing, valid YAML."""
  name = "Batches"
  snippet = "inputs:\n  batches: qa/batches.yaml"
  if not batches_files:
    return Check(name, WARNING, "No batches files: `qa batch` needs them to know what to run.",
                 fix=f"In qaboard.yaml:\n{snippet}\nand list your batches there.\nDocs: {docs('batches-running-on-multiple-inputs')}")
  names: list[str] = []
  for batches_file in batches_files:
    path = root / batches_file
    if not path.is_file():
      return Check(name, ERROR, f"{batches_file} doesn't exist (inputs.batches in qaboard.yaml, relative to {root}).",
                   fix=f"Create it, or fix inputs.batches in qaboard.yaml.\nDocs: {docs('batches-running-on-multiple-inputs')}")
    try:
      with path.open(encoding='utf-8') as f:
        batches = yaml.safe_load(f) or {}
    except yaml.YAMLError as e:
      return Check(name, ERROR, f"{batches_file} is not valid YAML: {yaml_problem(e)}.", fix="Fix the YAML syntax at that line.")
    except (OSError, UnicodeDecodeError) as e:
      return Check(name, ERROR, f"Can't read {batches_file}: {e}.", fix=f"ls -l {path}")
    if isinstance(batches, dict):
      names.extend(str(k) for k in batches if not str(k).startswith('.'))
  files = ', '.join(str(b) for b in batches_files)
  shown = ', '.join(names[:5]) + (', ...' if len(names) > 5 else '')
  return Check(name, OK, f"{files}: {plural(len(names), 'batch', 'batches')}" + (f" ({shown})" if names else ''))


def check_git(is_in_git_repo: bool, commit_id: str | None, commit_branch: str | None, is_ci: bool, placeholder: str) -> Check:
  """Results are saved per commit: qa needs to know which one."""
  name = "Git commit"
  if not commit_id or commit_id == placeholder:
    if is_ci:
      return Check(name, WARNING, f"qa can't tell the CI's commit: results are saved as \"{placeholder}\".",
                   fix="Run qa in the git clone of the commit, or set CI_COMMIT_SHA (or GIT_COMMIT) to the commit's hash.")
    if not is_in_git_repo:
      return Check(name, WARNING, f"Not in a git repository: QA-Board can't tell which commit results come from (they're all \"{placeholder}\"), "
                                  "and `qa run` saves them in your project's folder, not in the storage.",
                   fix=f"Use git for your project, then commit:\n  git init && git add -A && git commit -m \"First commit\"\nDocs: {docs('project-init')}")
    return Check(name, WARNING, f"The git repository has no commit yet: QA-Board can't tell which commit results come from (they're all \"{placeholder}\").",
                 fix="git add -A && git commit -m \"First commit\"")
  where = " (from the CI)" if is_ci else ''
  return Check(name, OK, f"{commit_id[:10]}{f' on {commit_branch}' if commit_branch else ', on no branch'}{where}")


###############################################################################
# QA-Board server
###############################################################################

def describe_error(e: Exception) -> str:
  from .credentials import describe_network_error
  return describe_network_error(e)


def json_of(r) -> Any:
  try:
    return r.json()
  except Exception:
    return None


def server_fix(server, reason: str) -> str:
  """What to do when we can't reach the server."""
  if 'TLS certificate' in reason:
    return ("The server's certificate is signed by an authority this machine doesn't trust. Give qa your company's CA bundle:\n"
            "  export QABOARD_API_VERIFY=/path/to/ca-bundle.pem\n"
            f"or skip the checks: export QABOARD_API_VERIFY=false\nDocs: {docs('installation#connecting-to-a-custom-qa-board-server')}")
  if not server.where:
    return ("Tell qa where your QA-Board server is, e.g. in your shell's profile:\n"
            "  export QABOARD_URL=https://<your-qaboard>\n"
            "Your QA-Board admins know its address, or your organization's site package sets it.\n"
            f"No server yet? Start one on your computer: {docs('get-started/quickstart')}, or for your team: {docs('deploy')}")
  return (f"Check {server.setting()} ({server.url}), and that you can reach the server from here:\n"
          f"  curl {server.api_prefix}/health\n"
          f"If it's down, tell your QA-Board admins.\nDocs: {docs('installation#connecting-to-a-custom-qa-board-server')}")


def check_server(server, verify: Any = True, timeout=TIMEOUT) -> tuple[Check, dict[str, Any] | None]:
  """
  The server answers like QA-Board, and its database works. Returns the Check and the server's settings
  (/api/v1/config: how it authenticates results...), or None if it can't be reached.
  `server` is an auth.Server: its URL, API prefix, and the setting that gives it.
  """
  import requests
  from .credentials import describe_body
  from .credentials import may_send_to, NOT_CONFIGURED, NOT_CONFIGURED_HINTS
  name = "QA-Board server"
  where = server.described()
  # qa never sends anything to a server you didn't configure or sign in to, not even this check
  if not may_send_to(server.url):
    return Check(name, ERROR, f"{NOT_CONFIGURED} (qa would use {server.url}, but you didn't configure it or sign in to it)",
                 fix='\n'.join(NOT_CONFIGURED_HINTS)), None
  try:
    r = requests.get(f"{server.api_prefix}/health", verify=verify, timeout=timeout, hooks=LOG_HOOKS)
  except requests.RequestException as e:
    reason = describe_error(e)
    return Check(name, ERROR, f"Can't reach QA-Board at {where}: {reason}.", fix=server_fix(server, reason)), None
  health = json_of(r)
  if r.status_code == 503 and isinstance(health, dict) and health.get('database'):
    return Check(name, ERROR, f"QA-Board at {server.url} answers, but can't use its database: {str(health['database'])[:200]}",
                 fix=f"Tell your QA-Board admins.\nDocs for them: {docs('backend-admin/troubleshooting')}"), None
  if r.status_code >= 500:
    return Check(name, ERROR, f"QA-Board at {server.url} answered {r.status_code}: it may be down or restarting.",
                 fix="Try again in a minute. If it lasts, tell your QA-Board admins."), None
  try:
    c = requests.get(f"{server.api_prefix}/config", verify=verify, timeout=timeout, hooks=LOG_HOOKS)
    site = json_of(c) if c.ok else None
  except requests.RequestException:
    site = None
  healthy = isinstance(health, dict) and health.get('status') == 'ok'
  # older servers don't have /health
  if not healthy and not isinstance(site, dict):
    return Check(name, ERROR, f"{server.api_prefix}/health answered {r.status_code} ({describe_body(r) or 'an empty body'}): that's not QA-Board's API.",
                 fix=f"{server.is_url_right()} It's the address of the web app, e.g. https://qaboard.example.com\n{server_fix(server, '')}"), None
  site = site if isinstance(site, dict) else {}
  if not server.where:
    return Check(name, WARNING, f"QABOARD_URL isn't set: qa uses {server.url}, which answers.",
                 fix=f"If it's your server, say so to remove the doubt, e.g. in your shell's profile:\n  export QABOARD_URL={server.url}"), site
  return Check(name, OK, f"{where}"), site


def token_matches_project(patterns: list[str], project: str | None) -> bool:
  """Like the server's tokens.matches_project: whether a token restricted to `patterns` can access a project."""
  if not patterns:
    return True
  if not project:
    return False
  for pattern in patterns:
    pattern = pattern.strip().rstrip('/')
    if not pattern:
      continue
    if project == pattern or project.startswith(pattern + '/'):
      return True
    if any(c in pattern for c in '*?[') and (fnmatch.fnmatchcase(project, pattern) or fnmatch.fnmatchcase(project, pattern + '/*')):
      return True
  return False


def auth_fix(refused: dict[str, Any], token_source: str | None, ci: bool, project: str | None, server: str) -> str | None:
  """credentials.fix_for, with the link to the web app's page where people create tokens."""
  from .credentials import fix_for, ACCESS_TOKENS_PAGE
  fix = fix_for(refused, token_source, ci=ci, project=project, server=server)
  return fix.replace(ACCESS_TOKENS_PAGE, f"{ACCESS_TOKENS_PAGE}: {server.rstrip('/')}/settings/tokens") if fix else fix


def sign_in_fix(server, ci: bool) -> str:
  if ci:
    return (f"Create a token with the Ingest scope in QA-Board: {server.url}/settings/tokens (Settings → Access tokens),\n"
            f"and set it as QABOARD_TOKEN in your CI's secrets.\nDocs: {docs('ci-integration#tokens')}")
  return (f"  {server.login_command()}\n"
          "It works over SSH too: open the link it prints in any browser.\n"
          f"Docs: {docs('installation#signing-in')}")


def check_sign_in(server, token: str | None, token_source: str | None, site: dict[str, Any], project: str | None,
                  ci: bool, verify: Any = True, timeout=TIMEOUT, now=None) -> tuple[list[Check], bool]:
  """
  Whether QA-Board accepts the results qa sends: signed in (with a valid token that can send results to the project),
  or the server accepts them without a token. Returns the Checks, and whether the token was accepted.
  `site` are the server's settings (/api/v1/config): ingest_auth is "off", "warn" or "token".
  """
  import requests
  import datetime
  from .credentials import refusal, describe_source, describe_body
  from .auth import parse_time, format_time
  name = "Signed in"
  ingest_auth = site.get('ingest_auth')
  # how bad it is when QA-Board won't verify the results qa sends
  severity = ERROR if (ingest_auth == 'token' or site.get('require_sign_in')) else WARNING
  if not token:
    if site.get('require_sign_in'):
      return [Check(name, ERROR, "Not signed in, and this QA-Board requires it.", fix=sign_in_fix(server, ci))], False
    if ingest_auth == 'token':
      return [Check(name, ERROR, "Not signed in, and this QA-Board only accepts results sent with a token.", fix=sign_in_fix(server, ci))], False
    if ingest_auth == 'warn':
      return [Check(name, WARNING, "Not signed in: QA-Board saves your results as unverified, and will soon require a token.", fix=sign_in_fix(server, ci))], False
    return [Check(name, OK, f"Not signed in: this QA-Board accepts results without it, as unverified. To sign them as yours: {server.login_command()}")], False

  source = describe_source(token_source)
  try:
    r = requests.get(f"{server.api_prefix}/user/me/", headers={'Accept': 'application/json', 'Authorization': f"Bearer {token}"}, verify=verify, timeout=timeout, hooks=LOG_HOOKS)
  except requests.RequestException as e:
    return [Check(name, SKIPPED, f"Couldn't check your token: {describe_error(e)}.")], False
  refused = refusal(r)
  if refused:
    fix = auth_fix(refused, token_source, ci=ci, project=project, server=server.url)
    return [Check(name, ERROR, f"QA-Board refused your token (from {source}): {refused['error']}", fix=fix)], False
  me = json_of(r)
  if not r.ok or not isinstance(me, dict) or 'is_authenticated' not in me:
    return [Check(name, WARNING, f"Couldn't check your token: {server.api_prefix}/user/me/ answered {r.status_code} ({describe_body(r) or 'an empty body'}).",
                  fix="The server may be an older version. `qa auth status` says more.")], False
  if not me.get('is_authenticated') or not me.get('user_name'):
    fix = auth_fix({'reason': 'token_invalid'}, token_source, ci=ci, project=project, server=server.url)
    return [Check(name, ERROR, f"QA-Board did not accept your token ({mask_token(token)}, from {source}).", fix=fix)], False

  token_info: dict[str, Any] = me['token'] if isinstance(me.get('token'), dict) else {}
  shown = mask_token(token, token_info.get('prefix'))
  checks = [Check(name, OK, f"as {me['user_name']} (token {shown} from {source})")]
  scopes = token_info.get('scopes')
  if isinstance(scopes, list) and 'ingest' not in scopes:
    fix = auth_fix({'reason': 'missing_scope', 'required': 'ingest'}, token_source, ci=ci, project=project, server=server.url)
    checks.append(Check("Token scopes", severity, f"Your token can't send results: it doesn't have the Ingest scope (it has: {', '.join(scopes) or 'none'}).", fix=fix))
  projects = token_info.get('projects')
  if isinstance(projects, list) and projects and project and not token_matches_project(projects, project):
    fix = auth_fix({'reason': 'token_project'}, token_source, ci=ci, project=project, server=server.url)
    checks.append(Check("Token projects", severity, f"Your token is only for {', '.join(projects)}, not {project}.", fix=fix))
  expires_at = parse_time(token_info.get('expires_at'))
  now = now or datetime.datetime.now(datetime.UTC)
  if expires_at and expires_at - now < datetime.timedelta(days=7):
    expired = expires_at <= now
    fix = auth_fix({'reason': 'token_expired'}, token_source, ci=ci, project=project, server=server.url)
    checks.append(Check("Token expiry", ERROR if expired else WARNING, f"Your token {'expired' if expired else 'expires'} on {format_time(token_info['expires_at'])}.", fix=fix))
  return checks, True


def check_project_access(server, token: str, token_source: str | None, project: str, site: dict[str, Any], ci: bool,
                         verify: Any = True, timeout=TIMEOUT) -> Check:
  """Signed-in users need the developer role to send results to a project (or QA-Board saves them as unverified)."""
  import requests
  from .credentials import refusal
  name = "Project access"
  severity = ERROR if site.get('ingest_auth') == 'token' else WARNING
  consequence = "QA-Board refuses the results you send" if severity == ERROR else "QA-Board saves the results you send as unverified"
  try:
    r = requests.get(f"{server.api_prefix}/project/access", params={'project': project},
                     headers={'Accept': 'application/json', 'Authorization': f"Bearer {token}"}, verify=verify, timeout=timeout, hooks=LOG_HOOKS)
  except requests.RequestException as e:
    return Check(name, SKIPPED, f"Couldn't check your role in {project}: {describe_error(e)}.")
  refused = refusal(r)
  if refused:
    refused = {**refused, 'required': refused.get('required') or 'developer', 'project': refused.get('project') or project}
    return Check(name, severity, f"{refused['error']} {consequence}.", fix=auth_fix(refused, token_source, ci=ci, project=project, server=server.url))
  body = json_of(r)
  if not r.ok or not isinstance(body, dict) or 'my_role' not in body:
    return Check(name, SKIPPED, f"This QA-Board doesn't say who can access projects (it answered {r.status_code}): it may be an older version.")
  role = body.get('my_role')
  if role in ('developer', 'owner'):
    return Check(name, OK, f"You're {'an' if role == 'owner' else 'a'} {role} of {project}")
  owners = [o.get('name') for o in body.get('owners') or [] if isinstance(o, dict) and o.get('name')]
  refused = {'reason': 'missing_role', 'required': 'developer', 'project': project, 'owners': owners}
  you_are = f"You're a {role} of {project}" if role else f"You don't have a role in {project}"
  return Check(name, severity, f"{you_are}: sending results needs the developer role, else {consequence}.",
               fix=auth_fix(refused, token_source, ci=ci, project=project, server=server.url))


def check_server_sees(server, path: Path, token: str | None, verify: Any = True, timeout=TIMEOUT) -> Check:
  """
  The server reads the storage at the same path as here: else the web app can't show the results.
  We ask for the folder's listing (/s/<path>), like the web app's file browser.
  """
  import requests
  from .api import serialize_path
  from .credentials import refusal, describe_body
  name = "Server sees the storage"
  posix = serialize_path(path)
  url = f"{server.url}/s{quote(posix)}/"
  headers = {'Accept': 'application/json', **({'Authorization': f"Bearer {token}"} if token else {})}
  from .credentials import may_send_to, NOT_CONFIGURED
  if not may_send_to(url):
    return Check(name, SKIPPED, NOT_CONFIGURED)
  try:
    r = requests.get(url, headers=headers, verify=verify, timeout=timeout, hooks=LOG_HOOKS)
  except requests.RequestException as e:
    return Check(name, SKIPPED, f"Couldn't ask QA-Board: {describe_error(e)}.")
  body = json_of(r)
  reason = body.get('reason') if isinstance(body, dict) else None
  if r.ok and body is not None:
    return Check(name, OK, f"QA-Board reads {posix}")
  if reason == 'not-listable':
    return Check(name, WARNING, f"QA-Board doesn't read the files in {posix}: it's not in its storage folders.",
                 fix=(f"{SEND_RESULTS},\n"
                      "or save them where QA-Board reads them: set `storage` (or QA_STORAGE) to one of its storage folders,\n"
                      f"or ask your QA-Board admins to mount {posix} on the server, at the same path, and add it to QABOARD_STORAGE_ROOTS.\n"
                      f"Docs: {docs('storage/uploads')}, {docs('storage/where-is-the-data')}"))
  if reason == 'not-found':
    return Check(name, WARNING, f"QA-Board doesn't see {posix}: the storage isn't mounted on the server at this path.",
                 fix=(f"{SEND_RESULTS},\n"
                      f"or ask your QA-Board admins to mount this storage on the server at {posix}, the same path as here.\n"
                      f"Docs: {docs('storage/uploads')}, and for them: {docs('deploy#2-create-the-results-storage')}"))
  if reason == 'permissions':
    return Check(name, WARNING, f"QA-Board can't read {posix}: the server's account doesn't have the permissions.",
                 fix=(f"Ask your QA-Board admins to give the server read access to {posix}\n"
                      "(e.g. add its account to the folder's group, with chmod -R g+rX), or save the results in a folder it reads,\n"
                      "or send them to the server: `storage: upload` in qaboard.yaml.\n"
                      f"Docs for them: {docs('backend-admin/storage')}"))
  if reason == 'forbidden':
    return Check(name, WARNING, f"QA-Board doesn't let your account read {posix}: {body.get('error')}",
                 fix="Ask the project's owners, or your QA-Board admins, for access to these files.")
  if reason in ('login', 'sign_in_required') or (refusal(r) and not token):
    if token:
      return Check(name, SKIPPED, f"QA-Board didn't accept your token to read {posix}: see \"Signed in\" above.")
    return Check(name, SKIPPED, "Sign in to check if QA-Board reads your storage: qa auth login")
  answer = f"{url} answered {r.status_code} ({describe_body(r) or 'an empty body'})"
  if r.status_code == 403:
    # it answered, and won't show these files: results saved there would have no files in the web app
    # (a 404 page is an older server, without folder listings)
    return Check(name, WARNING, f"QA-Board may not show the files in {posix}: {answer}.",
                 fix=(f"{SEND_RESULTS},\n"
                      "or save them where QA-Board reads them (`storage`, or QA_STORAGE).\n"
                      f"Docs: {docs('storage/uploads')}"))
  return Check(name, SKIPPED, f"Couldn't tell if QA-Board reads {posix}: {answer}.")


###############################################################################
# Storage and inputs
###############################################################################

# the default of new projects: a storage shared with the server is optional
SEND_RESULTS = ("Send the results to the QA-Board server: set `storage: upload` in qaboard.yaml, or QA_STORAGE=upload for this machine only\n"
                "(check that the server accepts them: QA_STORAGE=upload qa doctor)")


def closest_existing(path: Path) -> Path | None:
  """The path, or its closest parent that exists."""
  for candidate in [path, *path.parents]:
    if candidate.exists():
      return candidate
  return None


def make_test_dir(job_options: dict[str, Any]) -> tuple[Path, Path | None]:
  """
  Creates a folder for a test job's files, in the batch's folder like the runs' (<batch_dir>/doctor/<id>).
  Returns it, and its closest parent that existed before, for remove_test_dir. Raises OSError if it can't.
  """
  command_id = job_options.get('command_id') or 'qadoctor'
  path = Path(job_options.get('batch_dir') or '.').resolve() / 'doctor' / command_id[:8]
  existing = closest_existing(path)
  path.mkdir(parents=True, exist_ok=True)
  return path, existing


def remove_test_dir(path: Path, existing: Path | None):
  """Removes a test job's folder, and the parents make_test_dir created, if they're empty."""
  shutil.rmtree(path, ignore_errors=True)
  parent = path.parent
  while existing is not None and existing in parent.parents:
    try:
      parent.rmdir()
    except OSError:
      break
    parent = parent.parent


def write_error(folder: Path) -> OSError | None:
  """Whether we can create files in a folder: we create a temporary file there, and delete it. None if we can."""
  try:
    fd, tmp = tempfile.mkstemp(prefix='.qa-doctor-', dir=str(folder))
  except OSError as e:
    return e
  os.close(fd)
  try:
    os.unlink(tmp)
  except OSError:
    pass
  return None


def describe_os_error(e: OSError) -> str:
  reasons = {
    errno.EACCES: "permission denied", errno.EPERM: "permission denied", errno.EROFS: "read-only file system",
    errno.ENOSPC: "no space left on the disk", errno.EDQUOT: "disk quota exceeded",
  }
  return reasons.get(e.errno or 0, e.strerror or str(e))


def storage_help() -> str:
  from .site_config import site_config
  help_text = site_config('QABOARD_STORAGE_HELP')
  return f"\n{help_text}" if help_text else ''


def check_folder(name: str, path: Path, required: bool = True, root: Path | None = None, purpose: str = '') -> Check:
  """
  qa can write in `path`, or create it: we write a temporary file in its closest existing parent.
  `root` is the storage folder it's in: when it's missing, the fix is about the storage, not the permissions.
  `required`: an ERROR if it fails, else a WARNING. `purpose` says what needs it, e.g. "`qa save-artifacts` saves builds there".
  """
  severity = ERROR if required else WARNING
  why = f" {purpose}." if purpose else ''
  existing = closest_existing(path)
  root_missing = root is not None and not root.exists()
  storage_fix = (f"`storage` in qaboard.yaml (or QA_STORAGE) saves shared results (`qa run`, `qa batch`, CI) in {root}, for the QA-Board server to read them there.\n"
                 f"{SEND_RESULTS}.\n"
                 f"Or mount the storage that the server reads at {root} (if the server runs on this machine: mkdir -p {root}).\n"
                 "If it's elsewhere on this machine:\n  export QA_STORAGE=/path/to/storage"
                 f"{storage_help()}\nDocs: {docs('storage/uploads')}, {docs('storage/where-is-the-data')}")
  if existing is None or not existing.is_dir():
    return Check(name, severity, f"Can't create {path}: {existing} is not a folder.{why}", fix=f"ls -ld {existing}")
  error = write_error(existing)
  if error and root_missing:
    return Check(name, severity, f"The storage folder {root} doesn't exist, and qa can't create it ({describe_os_error(error)} in {existing}).{why}", fix=storage_fix)
  if root_missing:
    return Check(name, WARNING, f"The storage folder {root} doesn't exist: qa will create it, in {existing}. If it's a shared drive, it isn't mounted here.{why}",
                 fix=storage_fix)
  if error:
    reason = describe_os_error(error)
    if error.errno in (errno.ENOSPC, errno.EDQUOT):
      fix = f"Free some space: du -sh {existing}/* | sort -h\nOr ask your storage admins for more.{storage_help()}"
    else:
      fix = (f"  ls -ld {existing}   # who owns it\n"
             "Ask its owner or your admins for write access (e.g. add you to its group, with chmod g+w),\n"
             f"or use another storage folder: export QA_STORAGE=/path/to/storage{storage_help()}")
    return Check(name, severity, f"qa can't write in {existing}: {reason}.{why}", fix=fix)
  where = f"{path}" if existing == path else f"{path} (qa will create it, in {existing})"
  try:
    free = shutil.disk_usage(str(existing)).free
  except OSError:
    return Check(name, OK, f"{where}, writable")
  if free < LOW_DISK_SPACE:
    return Check(name, WARNING, f"{where}: only {human_size(free)} free.", fix=f"Free some space, or ask your storage admins for more.{storage_help()}")
  return Check(name, OK, f"{where}, writable, {human_size(free)} free")


def check_uploads(site: dict[str, Any] | None, token: str | None) -> Check:
  """
  Without a storage shared with the server (no `storage` in qaboard.yaml, or `storage: upload`), shared runs send it
  their files (qaboard/upload.py): whether the server takes them. `site` are its settings (/api/v1/config).
  """
  name = "Results sent to the server"
  if site is None:
    return Check(name, SKIPPED, "`qa run`, `qa batch` and CI runs send their files to the server. It didn't answer: fix that first.")
  uploads: dict[str, Any] = {}
  if isinstance(site.get('uploads'), dict):
    uploads = site['uploads']
  if not uploads.get('enabled'):
    why = f" ({uploads['off_reason']})" if isinstance(uploads.get('off_reason'), str) else ""
    return Check(name, ERROR, f"`qa run`, `qa batch` and CI runs send their files to the server (`storage` in qaboard.yaml names no folder), but this server doesn't accept files{why}.",
                 fix=f"Ask the server's administrators to accept files (QABOARD_UPLOAD_ROOT): {docs('backend-admin/uploads#enable')}\n"
                     "Or, if this machine mounts a storage that the server reads, at the same path, save results there. In qaboard.yaml:\n"
                     f"storage:\n  linux: /mnt/qaboard\n  windows: \\\\server\\share\\qaboard{storage_help()}\nDocs: {docs('storage/where-is-the-data')}")
  limit = f", up to {uploads['max_file_size'] // 1024 ** 2} MB per file" if isinstance(uploads.get('max_file_size'), int) else ''
  if not token:
    return Check(name, ERROR, "`qa run`, `qa batch` and CI runs send their files to the server: that always needs a token, and qa has none.",
                 fix="Sign in: qa auth login\nIn CI: set QABOARD_TOKEN to a token with the ingest scope.")
  return Check(name, OK, f"`qa run`, `qa batch` and CI runs send their files to the server{limit}. They are saved in the project's output/ folder first.")


def check_server_reads_folders(site: dict[str, Any] | None, config: dict[str, Any] | None = None, project: Path | None = None,
                               subproject: Path | None = None) -> Check | None:
  """
  The project saves runs in a folder (`storage` in qaboard.yaml, or QA_STORAGE): an ERROR if the server reads no
  folder runs name (`storage.shared_folders` in its settings, /api/v1/config): it refuses their results. None if it
  reads them, didn't answer, or is older than the setting. It names the folder and where it was set.
  """
  storage = site.get('storage') if isinstance(site, dict) else None
  if not isinstance(storage, dict) or storage.get('shared_folders') is not False:
    return None
  from .conventions import storage_fix, Reason
  from .site_config import site_qaboard_config
  if os.environ.get('QA_STORAGE'):
    where = "QA_STORAGE"
  else:
    where = "`storage` in qaboard.yaml" + (" or your site's settings" if site_qaboard_config().get('storage') else "")
  folder = ''
  if config is not None and project is not None:
    from .config import storage_roots
    try:
      outputs_root, _, _ = storage_roots(dict(config), project, subproject or Path())
      folder = f" ({outputs_root})" if str(outputs_root) not in ('', '.') else ''
    except (KeyError, ValueError, TypeError):
      pass
  return Check("Results storage", ERROR, f"Shared results are saved in a folder{folder}, set by {where}, but this QA-Board server has no storage shared with runs: "
               "it refuses the results of `qa run`, `qa batch` and CI runs saved there.",
               fix=f"{storage_fix(Reason.NO_SHARED_STORAGE)}\nDocs: {docs('storage/uploads')}")


def check_bucket(server, token: str | None, project: str | None, verify: Any = True, timeout=TIMEOUT) -> Check | None:
  """
  When the project connected a bucket (its Admin → Storage page), runs send their big files straight to it, with URLs
  the server signs: this machine must reach the bucket, not only QA-Board. None when there is nothing to check: no
  bucket, a server from before buckets, or one that doesn't answer us.
  """
  import requests
  name = "Project's bucket"
  from .credentials import may_send_to
  if not token or not project or not may_send_to(server.url):
    return None
  try:
    r = requests.get(f"{server.api_prefix}/project/storage/destination", params={'project': project},
                     headers={'Accept': 'application/json', 'Authorization': f"Bearer {token}"}, verify=verify, timeout=timeout, hooks=LOG_HOOKS)
  except requests.RequestException:
    return None
  body = json_of(r)
  bucket = body.get('bucket') if r.ok and isinstance(body, dict) else None
  if not isinstance(bucket, dict) or not isinstance(bucket.get('endpoint'), str):
    return None
  url, endpoint = bucket.get('url'), bucket['endpoint']
  size = human_size(bucket['min_size']) if isinstance(bucket.get('min_size'), int) and bucket['min_size'] > 0 else None
  what = f"The run's files of {size} or more" if size else "The run's files (but its log, metrics and manifest)"
  try:
    # any answer will do, even a refusal: we only ask whether this machine gets there. Nothing of ours is sent
    requests.head(endpoint, timeout=timeout, allow_redirects=False)
  except requests.RequestException as e:
    return Check(name, ERROR, f"{what} go straight from this machine to the project's bucket, {url}, but it can't reach {endpoint}: {describe_error(e)}.",
                 fix=f"Allow this machine (its firewall, its proxy: HTTPS_PROXY, NO_PROXY) to reach {endpoint}.\n"
                     f"The project's owners choose the bucket in its Admin → Storage page.\nDocs: {docs('storage/buckets')}")
  return Check(name, OK, f"{what} go straight from this machine to the project's bucket, {url} ({endpoint} answers). The rest goes to the server.")


def check_storage_setting(config: dict[str, Any], project: Path, subproject: Path) -> Check | None:
  """An ERROR if the `storage` of qaboard.yaml (or QA_STORAGE) has no folder for this machine. None otherwise: without one, runs send their files."""
  from .config import storage_roots, uploads_files_with
  fix = (f"{SEND_RESULTS}.\n"
         "Or give a folder that the server reads too, at the same path, in qaboard.yaml:\nstorage:\n  linux: /mnt/qaboard\n  windows: \\\\server\\share\\qaboard\n"
         f"If your organization has a site package, install it: it sets the storage.{storage_help()}\n"
         f"Docs: {docs('storage/uploads')}, {docs('storage/where-is-the-data')}")
  if uploads_files_with(config):
    return None
  try:
    outputs_root, artifacts_root, _ = storage_roots(dict(config), project, subproject)
    if str(outputs_root) not in ('', '.') and str(artifacts_root) not in ('', '.'):
      return None
    problem = "The storage setting doesn't give a folder for the outputs and the artifacts."
  except KeyError as e:
    problem = f"The storage setting uses an unknown variable: {{{e.args[0]}}}."
  except (ValueError, TypeError) as e:
    flavor = 'windows' if os.name == 'nt' else 'linux'
    problem = f"The storage setting has no path for this machine ({flavor}): {e}" if isinstance(e, ValueError) else f"The storage setting is wrong: {e}"
  return Check("Results storage", ERROR, problem, fix=fix)


def check_retention_setting(config: dict[str, Any]) -> Check | None:
  """A WARNING if qaboard.yaml still says how long to keep results: servers copy it once to the project's settings, then ignore it."""
  storage = config.get('storage')
  if not isinstance(storage, dict) or not storage.get('garbage'):
    return None
  return Check("Results retention", WARNING, "storage.garbage in qaboard.yaml no longer changes how long results are kept, once the server copied it to the project's settings.",
               fix="Choose how long in the web app, in the project's Admin → Retention page, and remove storage.garbage from qaboard.yaml.\n"
                   f"Servers older than June 2027 still read it: keep it until yours is upgraded.\nDocs: {docs('storage/deleting-old-data')}")


def check_visualizations(config: dict[str, Any]) -> Check | None:
  """A WARNING for visualizations whose `type` no viewer knows: the web app shows a message instead of the file"""
  from .evidence_outputs import closest_viewer_type, has_viewer, visualizations_of
  problems = []
  for view in visualizations_of({'qatools_config': config}):
    declared = view.get('type')
    if not declared or (isinstance(declared, str) and has_viewer(declared)):
      continue
    close = closest_viewer_type(str(declared))
    problems.append(f"  {view.get('name') or view.get('path') or 'a visualization'}: type: {declared}" + (f", did you mean {close}?" if close else ''))
  if not problems:
    return None
  return Check("Visualizations", WARNING, "The web app has no viewer for these types, in outputs.visualizations:\n" + '\n'.join(problems),
               fix=f"Fix `type` in qaboard.yaml, or remove it: the file's extension picks the viewer.\nTypes: {docs('visualizations')}#available-file-viewers")


SLOW_LOCAL_CHANGES_MS = 3000


def check_local_changes(value: Any, repo_root: Path, is_ci: bool, site: dict[str, Any] | None, ignore: Iterable[Path] = ()) -> Check:
  """What local runs record of their changes compared with their commit, and how long it takes (qaboard/local_changes.py)"""
  from . import local_changes
  name = "Local changes"
  settings, problems = local_changes.settings(value, is_ci=is_ci)
  if problems:
    return Check(name, WARNING, problems[0], fix=f"Docs: {docs('local-changes#settings')}")
  server_level = (site or {}).get('local_changes')
  level = local_changes.lowest(settings.level, server_level) if server_level in local_changes.LEVELS else settings.level
  if level == 'off':
    forced = os.environ.get(local_changes.ENV_LEVEL)
    why = f"${local_changes.ENV_LEVEL} is {forced}" if forced else \
          "in CI, checkouts are clean" if is_ci else \
          "the server's administrators turned it off (runs.local_changes)" if server_level == 'off' else "outputs.local_changes is off in qaboard.yaml"
    return Check(name, OK, f"Not recorded: {why}.")
  captured = local_changes.capture(repo_root, settings._replace(level=level), ignore=local_changes.inside(repo_root, list(ignore)))
  state = captured.state if captured else {}
  what = "Runs save the patch of their uncommitted changes" if level == 'patch' else "Runs save which files they changed, not the code"
  if server_level and level != settings.level:
    what += f" (the server allows {server_level})"
  ms = state.get('ms', 0)
  if state.get('timed_out') and settings.timeout < 1:
    return Check(name, WARNING, f"outputs.local_changes.timeout is {settings.timeout:g}s: too short for git to compare the working tree with HEAD.",
                 fix=f"Raise it, or remove it to use the default ({local_changes.DEFAULT_TIMEOUT:g}s). Docs: {docs('local-changes#settings')}")
  if state.get('timed_out') or ms > SLOW_LOCAL_CHANGES_MS:
    gave_up = f", and gave up after outputs.local_changes.timeout ({settings.timeout:g}s)" if state.get('timed_out') else ''
    return Check(name, WARNING, f"git took {ms / 1000:.1f}s to compare the working tree with HEAD{gave_up}: every local run waits for it.",
                 fix="Make git status faster on big repositories:\n  git config feature.manyFiles true\n  git config core.untrackedCache true\n"
                     "  git config core.fsmonitor true   # git >= 2.37 on macOS and Windows; on Linux, a hook like watchman's\n"
                     f"Or add big untracked folders to .gitignore. Docs: {docs('local-changes#performance')}")
  if state.get('error') and state.get('dirty') is None:
    return Check(name, WARNING, f"Can't tell what runs change: {state['error']}")
  now = local_changes.describe(state, saving=False)
  patch = state.get('patch') or {}
  if patch.get('omitted') == 'too_large':
    size = -(-patch.get('bytes', 0) // 1024)
    return Check(name, WARNING, f"{what}, but your changes' patch is {size} KB, above outputs.local_changes.max_patch_kb ({settings.max_patch_bytes / 1024:g}): runs would only save the summary. Now: {now}.",
                 fix=f"Commit some changes, exclude big files (outputs.local_changes.exclude), or raise max_patch_kb. Docs: {docs('local-changes#settings')}")
  return Check(name, OK, f"{what}. Now: {now} ({ms} ms).")


def check_database(database: Path, input_type: str = 'default', configured: bool = True) -> Check:
  """The inputs database (the folder input paths are relative to) exists and is readable."""
  name = "Inputs database" if input_type == 'default' else f"Inputs database ({input_type})"
  snippet = "inputs:\n  database:\n    linux: /mnt/datasets\n    windows: \\\\server\\datasets"
  if not configured:
    return Check(name, WARNING, f"inputs.database isn't set: input paths are relative to {Path(os.path.abspath(database))}.",
                 fix=f"If your inputs are elsewhere, in qaboard.yaml:\n{snippet}\nDocs: {docs('inputs')}")
  from . import bucket_inputs
  url = bucket_inputs.url_of(database)
  if url and bucket_inputs.is_downloaded(database):
    # in a bucket this machine downloads from: the folder fills as runs need inputs, the server must reach the bucket
    try:
      reached = bucket_inputs.connected(url)
    except bucket_inputs.BucketInputsError as e:
      return Check(name, ERROR, f"{url}: {e}", fix=f"Docs: {docs('inputs-in-buckets')}")
    if not reached:
      return Check(name, ERROR, f"{url}: no bucket connected to QA-Board for this project's inputs reaches it.",
                   fix=f"A project owner connects it in the project's Admin → Storage, for \"Inputs\". Or, if this machine has the files: "
                       f"QABOARD_INPUTS_MOUNTS=\"{url}=/path/to/them\"\nDocs: {docs('inputs-in-buckets')}")
    return Check(name, OK, f"{url} (read through QA-Board from {reached}, downloaded to {database})")
  if not database.exists():
    return Check(name, ERROR, f"{database} doesn't exist, or isn't mounted here.",
                 fix=f"Mount it, or fix inputs.database in qaboard.yaml:\n{snippet}\nFor one command: qa --database /path/to/inputs batch <batch>\nDocs: {docs('inputs')}")
  if not database.is_dir():
    return Check(name, ERROR, f"{database} is not a folder.", fix=f"Fix inputs.database in qaboard.yaml.\nDocs: {docs('inputs')}")
  if not os.access(str(database), os.R_OK | os.X_OK):
    return Check(name, ERROR, f"qa can't read {database}: permission denied.", fix=f"ls -ld {database}   # ask its owner or your admins for read access")
  return Check(name, OK, f"{database}")


###############################################################################
# Runners
###############################################################################

def runner_settings_key(runner: str, registry: dict[str, Any] | None = None) -> str:
  """Where a runner's settings are under `runners:` in qaboard.yaml: its name, unless the runner says (settings_key)"""
  if registry is None:
    from .runners import runners as registry
  assert registry is not None
  return getattr(registry.get(runner), 'settings_key', None) or runner


# The options of `qa batch` that set a runner's job options, also read from $QA_BATCH_<RUNNER>_<OPTION> like `qa batch` does
RUNNER_OPTIONS: dict[str, dict[str, type]] = {
  'local': {'concurrency': int, 'timeout': float},
  'lsf': {'queue': str, 'priority': int, 'max_threads': int, 'max_memory': int, 'resources': str, 'options': str, 'concurrency': int},
  'dask': {'concurrency': int},
}


def options_from_environment(runner: str, environ=os.environ) -> dict[str, Any]:
  """The job options set with $QA_BATCH_LSF_QUEUE and the like. What isn't a number stays as it is, for the runner's checks."""
  options: dict[str, Any] = {}
  for name, convert in RUNNER_OPTIONS.get(runner, {}).items():
    value = environ.get(f'QA_BATCH_{runner}_{name}'.upper())
    if value:
      try:
        options[name] = convert(value)
      except ValueError:
        options[name] = value
  return options


def runner_job_options(runner: str, config: dict[str, Any], project: Path | None, user: str, batch_dir: Path, cwd: Path,
                       command_id: str | None = None, environ=os.environ) -> dict[str, Any]:
  """
  The job options `qa batch` gives a runner, from qaboard.yaml and the environment (not the command line's options),
  for the runners' doctor(). A simpler version of what `batch` does in qa.py.
  """
  runners_config = config.get('runners') or {}
  lsf_config = config['lsf'] if 'lsf' in config else (runners_config.get('lsf') or {})
  settings = runners_config.get(runner_settings_key(runner))
  default_project = str(project) if project else 'qaboard'
  options: dict[str, Any] = {
    "type": runner,
    "command_id": command_id or str(uuid.uuid4()),
    **(settings if isinstance(settings, dict) else {}),
    "user": user,
    "batch_dir": str(batch_dir),
    "cwd": str(cwd),
  }
  if runner == 'lsf':
    options.update(lsf_config)
    options['max_memory'] = lsf_config.get('max_memory', lsf_config.get('memory', 0))
    options['project'] = lsf_config.get('project', default_project)
  elif runner == 'local':
    if environ.get('QA_BATCH_CONCURRENCY'):
      options['concurrency'] = environ['QA_BATCH_CONCURRENCY']
    if environ.get('QA_BATCH_TIMEOUT'):
      options['timeout'] = environ['QA_BATCH_TIMEOUT']
  elif runner == 'dask':
    options['lsf'] = {
      "project": lsf_config.get('project', default_project),
      **{k: v for k, v in lsf_config.items() if k in ('queue', 'project', 'resources', 'max_memory', 'options')},
    }
    if isinstance(options.get('cluster'), dict) and options['cluster'].get('type') == 'kubernetes':
      from .runners.dask_runner import kubernetes_defaults
      options['kubernetes'] = kubernetes_defaults(config)
  else:
    options.setdefault('project', default_project)
  options.update(options_from_environment(runner, environ))
  return options


def unknown_runner_fix(runner: str, known: dict[str, Any]) -> str:
  # e.g. a runner named `windows` with its settings under runners.jenkins
  named = next((name for name, Runner in known.items() if getattr(Runner, 'settings_key', None) == runner), None)
  if named:
    return (f"The runner is named `{named}`, while its settings are under runners.{runner}. In qaboard.yaml:\n"
            f"runners:\n  default: local   # or {named}\n  {runner}:\n    ...")
  return (f"Use one of them, e.g. qa doctor --runner local, or in qaboard.yaml:\nrunners:\n  default: local\n"
          f"Site packages can add runners. Docs: {docs('using-the-qa-cli#batch-runners')}")


def check_runner(runner: str, job_options: dict[str, Any], test_job: bool = False, registry: dict[str, Any] | None = None) -> Iterator[Check]:
  """The runner's own checks (BaseRunner.doctor). Its unexpected exceptions become ERROR checks."""
  if registry is None:
    from .runners import runners as registry
  assert registry is not None
  if runner not in registry:
    yield Check("Runner", ERROR, f"There is no runner named {runner!r}. Runners: {', '.join(sorted(registry))}.", fix=unknown_runner_fix(runner, registry))
    return
  Runner = registry[runner]
  name = f"{runner} runner"
  checks = 0
  try:
    for check in Runner.doctor(job_options, test_job=test_job):
      checks += 1
      yield check
  except Exception as e:
    yield Check(name, ERROR, f"Checking the {runner} runner failed unexpectedly: {type(e).__name__}: {e}",
                fix=f"Please report it, with the output of `qa doctor`: {ISSUES}")
    return
  if not checks:
    yield Check(name, SKIPPED, f"qa doctor doesn't know how to check the {runner} runner yet.")


###############################################################################
# Report
###############################################################################

def symbols() -> dict[str, str]:
  """✔ ! ✘ -, or ASCII when the terminal can't show them (e.g. Windows' legacy consoles)."""
  fancy = {OK: '✔', WARNING: '!', ERROR: '✘', SKIPPED: '-'}
  encoding = getattr(sys.stdout, 'encoding', None) or 'ascii'
  try:
    ''.join(fancy.values()).encode(encoding)
    return fancy
  except (UnicodeEncodeError, LookupError):
    return {OK: 'ok', WARNING: '!!', ERROR: 'XX', SKIPPED: '--'}

COLORS = {OK: 'green', WARNING: 'yellow', ERROR: 'red', SKIPPED: None}


class Report:
  """Prints the checks as they come, and says at the end what's wrong."""
  def __init__(self, echo=click.echo):
    self.checks: list[Check] = []
    self.echo = echo
    self.symbols = symbols()
    # for --json: the section of each check
    self.current_section: str | None = None
    self.sections: list[str | None] = []
    self.next_step: str | None = None
    self.exit_code: int | None = None

  def section(self, title: str):
    self.current_section = title
    self.echo('')
    self.echo(click.style(title, bold=True))

  def add(self, checks: Iterable[Check]) -> list[Check]:
    added = []
    for check in checks:
      if check is None:
        continue
      added.append(check)
      self.checks.append(check)
      self.sections.append(self.current_section)
      self.print_check(check)
    return added

  def print_check(self, check: Check):
    symbol = click.style(self.symbols.get(check.status, '?'), fg=COLORS.get(check.status), bold=True)
    title = click.style(check.name, fg=COLORS.get(check.status) if check.status != OK else None, bold=check.status in (ERROR, WARNING))
    message_lines = (check.message or '').splitlines() or ['']
    self.echo(f"  {symbol} {title}: {message_lines[0]}" if message_lines[0] else f"  {symbol} {title}")
    for line in message_lines[1:]:
      self.echo(f"      {line}")
    if check.fix and check.status in (ERROR, WARNING):
      for line in check.fix.splitlines():
        self.echo(f"      {line}")

  def summary(self, next_step: str = "qa batch <batch>") -> int:
    """Prints how it went, and the command to run next if nothing must be fixed. Returns the exit code: 1 if a check failed."""
    errors = [c for c in self.checks if c.status == ERROR]
    warnings = [c for c in self.checks if c.status == WARNING]
    self.next_step = next_step
    self.exit_code = 1 if errors else 0
    self.echo('')
    if errors:
      self.echo(click.style(f"{self.symbols[ERROR]} {plural(len(errors), 'problem')} to fix", fg='red', bold=True)
                + (f", {plural(len(warnings), 'warning')}" if warnings else '') + f": see above how to fix {'it' if len(errors) == 1 else 'them'}, then run `qa doctor` again.")
      return 1
    if warnings:
      self.echo(click.style(f"{self.symbols[WARNING]} {plural(len(warnings), 'warning')}", fg='yellow', bold=True)
                + f", nothing blocking. You can run batches: {next_step}")
      return 0
    self.echo(click.style(f"{self.symbols[OK]} All good", fg='green', bold=True) + f". Run your batches: {next_step}")
    return 0


  def as_json(self) -> dict[str, Any]:
    """`qa doctor --json`, documented in website/docs/using-the-qa-cli.mdx"""
    def count(status):
      return sum(1 for c in self.checks if c.status == status)
    return {
      "ok": self.exit_code == 0,
      "exit_code": self.exit_code,
      "errors": count(ERROR),
      "warnings": count(WARNING),
      "next_step": self.next_step,
      "checks": [
        {"section": section, "name": c.name, "status": c.status, "message": c.message or '', "fix": c.fix}
        for section, c in zip(self.sections, self.checks)
      ],
    }


def guarded(name: str, checks: Callable[[], Iterable[Check]]) -> Iterator[Check]:
  """The checks, or an ERROR check if they fail unexpectedly: `qa doctor` goes on with the next ones."""
  try:
    yield from checks()
  except Exception as e:
    yield Check(name, ERROR, f"qa doctor failed to check this: {type(e).__name__}: {e}",
                fix=f"Fix what the other checks say first. If it lasts, please report it, with the output of `qa doctor`: {ISSUES}")


def run_doctor(obj: dict[str, Any], runner: str, test_job: bool = False, echo=click.echo, report: Report | None = None) -> int:
  """
  `qa doctor`: prints the checks, and returns the exit code. `obj` is the `qa` command's context (ctx.obj).
  Like `qa batch` (or a CI), it checks what's needed for results that show in QA-Board:
  with `qa --offline doctor`, only what local runs need.
  Each section is guarded: if a check fails unexpectedly, it's an ERROR, and the next sections still run.
  With a `report`, it's the one filled (`qa doctor --json` reads it).
  """
  qaboard_config = config_module()
  from . import __version__
  from .config import config, project, project_root, subproject, root_qatools, user, is_ci
  from .conventions import make_batch_dir

  offline = bool(obj.get('offline'))
  cwd = Path(obj.get('previous_cwd') or os.getcwd())
  report = report if report is not None else Report(echo=echo)
  shared = "what you need for runs whose results show in QA-Board (like `qa batch`)" if not offline else "what you need for local runs (--offline)"
  echo(click.style("qa doctor", bold=True) + f": checking {shared}, with the {runner} runner.")
  root = Path(root_qatools) if root_qatools else cwd
  state: dict[str, Any] = {
    'has_project': False, 'server': None, 'site': None, 'token': None,
    'batch_dir': Path(obj.get('batch_dir') or (root / 'output')),
  }

  def project_checks() -> Iterator[Check]:
    yield check_version(__version__, latest_version())
    config_checks = []
    for check in check_config(cwd, qaboard_config.config_error):
      config_checks.append(check)
      yield check
    state['has_project'] = bool(project) and not any(c.status == ERROR for c in config_checks)
    for message, fix in qaboard_config.config_errors:
      yield Check("qaboard.yaml", ERROR, message, fix=fix)
    for message, fix in qaboard_config.config_warnings:
      yield Check("qaboard.yaml", WARNING, message, fix=fix)
    if state['has_project']:
      yield from check_project(project, project_root, subproject, config, root)
      yield check_batches_files(list(qaboard_config.default_batches_files), root)
      visualizations_check = check_visualizations(config)
      if visualizations_check:
        yield visualizations_check
      yield check_git(qaboard_config.is_in_git_repo, qaboard_config.commit_id, qaboard_config.commit_branch, is_ci, qaboard_config.local_commit_placeholder)

  def server_checks() -> Iterator[Check]:
    if offline:
      yield Check("QA-Board server", SKIPPED, "--offline: qa doesn't send anything to QA-Board.")
      return
    from .auth import server_api
    from .api import api_verify, qa_token, qa_token_source
    server = state['server'] = server_api(None)
    state['token'] = qa_token
    server_check, site = check_server(server, verify=api_verify)
    state['site'] = site
    state['verify'] = api_verify
    state['project_name'] = Path(project).as_posix() if project else None
    yield server_check
    if site is None:
      return
    project_name = Path(project).as_posix() if project else None
    sign_in_checks, accepted = check_sign_in(server, qa_token, qa_token_source, site, project_name, ci=is_ci, verify=api_verify)
    yield from sign_in_checks
    if accepted and qa_token and project_name:
      yield check_project_access(server, qa_token, qa_token_source, project_name, site, ci=is_ci, verify=api_verify)

  def storage_checks() -> Iterator[Check]:
    label = obj.get('raw_batch_label') or 'default'
    platform = obj.get('platform') or qaboard_config.default_platform
    configurations = obj.get('configurations') or []
    extra_parameters = obj.get('extra_parameters') or {}
    if not state['has_project']:
      yield Check("Storage", SKIPPED, "Fix qaboard.yaml first.")
      return
    retention = check_retention_setting(config)
    if retention is not None:
      yield retention
    if offline:
      state['batch_dir'] = make_batch_dir(qaboard_config.outputs_commit, label, platform, configurations, extra_parameters, False)
      yield check_folder("Local results", root / 'output', purpose="Local runs save their results there")
    elif qaboard_config.uploads_files:
      batch_label = label if is_ci else f"@{user}| {label}"
      state['batch_dir'] = make_batch_dir(qaboard_config.outputs_commit, batch_label, platform, configurations, extra_parameters, True)
      yield check_uploads(state['site'], state['token'])
      if state.get('server') is not None:
        bucket = check_bucket(state['server'], state['token'], state.get('project_name'), verify=state.get('verify', True))
        if bucket is not None:
          yield bucket
    else:
      assert project is not None
      # the server reads no folder: where results would go here doesn't matter
      setting_error = check_server_reads_folders(state['site'], config, project, subproject) or check_storage_setting(config, project, subproject)
      if setting_error:
        yield setting_error
      else:
        yield from shared_storage_checks(label, platform, configurations, extra_parameters)
    yield from database_checks(config, obj)
    if qaboard_config.is_in_git_repo:
      yield check_local_changes((config.get('outputs') or {}).get('local_changes'), Path(qaboard_config.repo_root), is_ci, state['site'],
                                ignore=[root / 'output'])

  def shared_storage_checks(label, platform, configurations, extra_parameters) -> Iterator[Check]:
    batch_label = label if is_ci else f"@{user}| {label}"
    state['batch_dir'] = make_batch_dir(qaboard_config.outputs_commit, batch_label, platform, configurations, extra_parameters, True)
    outputs_root = Path(qaboard_config.outputs_root or '')
    artifacts_root = qaboard_config.artifacts_root
    outputs_commit = Path(qaboard_config.outputs_commit)
    purpose = "`qa run`, `qa batch` and CI runs save their results there"
    if outputs_commit != outputs_root and outputs_root not in outputs_commit.parents:
      # without a git commit, qa saves shared results in the project's folder
      yield Check("Results location", WARNING, f"Without a git commit, `qa run` saves results in {outputs_commit}, not in the storage ({outputs_root}): QA-Board won't find them.",
                  fix=f"Use git for your project, then commit:\n  git init && git add -A && git commit -m \"First commit\"\nDocs: {docs('project-init')}")
      yield check_folder("Results storage", outputs_root, root=outputs_root, purpose=purpose)
    else:
      yield check_folder("Results storage", outputs_commit, root=outputs_root, purpose=purpose)
    if artifacts_root and Path(artifacts_root) != outputs_root:
      yield check_folder("Artifacts storage", Path(qaboard_config.artifacts_commit), root=artifacts_root, required=is_ci,
                         purpose="`qa save-artifacts` saves builds there, for runs started from the web app")
    if state['site'] is not None and str(outputs_root) not in ('', '.'):
      storage_path = closest_existing(Path(qaboard_config.outputs_project or outputs_root))
      if storage_path and storage_path.is_dir():
        from .api import api_verify
        yield check_server_sees(state['server'], storage_path, state['token'], verify=api_verify)

  def runner_checks() -> Iterator[Check]:
    job_options = runner_job_options(runner, config, project, user, state['batch_dir'], cwd)
    if runner == 'kubernetes':
      # like `qa batch`: {commit} in the image, and the repository's root for `workdir`
      job_options.update({"commit": qaboard_config.commit_id, "repo_root": str(qaboard_config.repo_root)})
    yield from check_runner(runner, job_options, test_job=test_job)

  report.section("qa and your project")
  report.add(guarded("qaboard.yaml", project_checks))
  report.section("QA-Board server")
  report.add(guarded("QA-Board server", server_checks))
  report.section("Storage")
  report.add(guarded("Storage", storage_checks))
  report.section(f"Runner: {runner}")
  report.add(guarded(f"{runner} runner", runner_checks))

  runner_option = f" --runner {runner}" if runner != default_runner_name() else ''
  if not test_job and not any(c.status == ERROR for c in report.checks):
    echo('')
    echo(click.style(f"To check that a job really runs (where, as who, what it can access): qa doctor --test-job{runner_option}", dim=True))
  names = batch_names(list(qaboard_config.default_batches_files), root) if state['has_project'] else []
  return report.summary(f"qa{' --offline' if offline else ''} batch{runner_option} {names[0] if names else '<batch>'}")


def batch_names(batches_files: list[Any], root: Path) -> list[str]:
  """The names of the batches in these files, for examples. Files we can't read are ignored."""
  names: list[str] = []
  for batches_file in batches_files:
    try:
      with (root / batches_file).open(encoding='utf-8') as f:
        batches = yaml.safe_load(f)
    except Exception:
      continue
    if isinstance(batches, dict):
      names.extend(str(k) for k in batches if not str(k).startswith('.'))
  return names


def default_runner_name() -> str:
  try:
    from .qa import runner_by_default
    from .config import config
    return runner_by_default(config)
  except Exception:
    return 'local'


def database_checks(config: dict[str, Any], obj: dict[str, Any]) -> Iterator[Check]:
  """The inputs databases: the default input type's (or --database), and those of the other input types."""
  from .config import get_default_database
  from .conventions import get_settings
  inputs = config.get('inputs') or {}
  types = inputs.get('types') or {}
  default_type = obj.get('input_type') or types.get('default', 'default')
  known = [t for t in types if t != 'default']
  if default_type != 'default' and default_type not in known:
    yield Check("Input type", ERROR, f"There is no input type named {default_type!r} (inputs.types in qaboard.yaml). Types: {', '.join(known) or 'none'}.",
                fix=f"Use one of them: qa --type <type> ..., or define it in qaboard.yaml under inputs.types.\nDocs: {docs('inputs')}")
    default_type = 'default'
  names = [default_type, *[t for t in types if t not in ('default', default_type) and isinstance(types[t], dict) and 'database' in types[t]]]
  for input_type in names:
    try:
      settings = get_settings(input_type, config)
    except ValueError:
      continue
    default_database = Path(get_default_database(settings))
    database = default_database
    # qa --database, or QA_DATABASE
    if input_type == default_type and obj.get('database') and Path(obj['database']) != default_database:
      database = Path(obj['database'])
    legacy = settings.get(input_type)
    configured = 'database' in settings or (isinstance(legacy, dict) and 'database' in legacy) or database != default_database
    yield check_database(database, input_type, configured=configured)
