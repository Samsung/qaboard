"""
`qa agent run`: runs the batches people start from QA-Board (Run Tests, tuning, `qa batch --commit`) on a machine
of the project's team, for servers that don't reach their compute. It asks the server for work every few seconds
(HTTPS, outbound only) and runs `qa batch` for each request. Design: docs/design/batch-agents.md.
Server side: backend/backend/agents.py. It also describes the parameters of commits for the tuning form, with
`qa batch --list-params` (kind "params", backend/backend/params_agents.py). With --export-to, it also writes exports people send to this machine
(qaboard/export_agent.py).

**What it trusts is its own checkout, not the server.** The server only says: which project and commit, which batch
names, the label, the platform, the tuning values. Here we decide:
- which repositories (`--repos`): the project's repository must be one of them;
- which commits (`--refs`, by default the remote's default branch; `--all-branches`): checked in our clone, after
  a fetch of the remote's branches only (never pull requests' refs);
- everything else comes from the commit: the code, qaboard.yaml, the batch files, the runner and its options.
The command is built here as a list of arguments (no shell); the batch gets an environment we choose (not ours:
our token never reaches the runs), with the batch's own token.
"""
from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Generator, Sequence

import click

from . import bucket_inputs, params_contract

logger = logging.getLogger(__name__)

TOKEN_VARIABLE = 'QABOARD_AGENT_TOKEN'
# what the batch's process keeps of our environment: where programs and the user's files are, the locale
KEPT_ENVIRONMENT = ('PATH', 'HOME', 'USER', 'LOGNAME', 'SHELL', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TMPDIR', 'TZ',
                    'SSL_CERT_FILE', 'REQUESTS_CA_BUNDLE', 'HTTPS_PROXY', 'HTTP_PROXY', 'NO_PROXY', 'https_proxy', 'http_proxy', 'no_proxy',
                    # where this machine keeps or mounts the inputs of buckets (bucket_inputs.py)
                    'QABOARD_INPUTS_CACHE', 'QABOARD_INPUTS_MOUNTS', 'XDG_CACHE_HOME')
# also how long a batch stopped from QA-Board goes on
REPORT_EVERY = 10
LOG_TAIL = 32 * 1024
COMMIT = re.compile(r'^[0-9a-f]{40}([0-9a-f]{24})?$')


class Refused(Exception):
  """The agent doesn't run this request: said to who asked, as it is"""


class Stopped(Exception):
  """The server, or whoever runs the agent, wants the request stopped before its command started"""


class Declined(Refused):
  """This agent isn't the one to run the request (its repositories, its branches, who it runs as): another may be"""


def repository_key(url: str) -> str:
  """host/path of a repository's URL, to compare with --repos: github.com/acme/app for its https and ssh URLs"""
  url = url.strip()
  scp = re.match(r'^(?:[\w.-]+@)?([\w.-]+):(?!//)(.+)$', url)
  if scp and '://' not in url:
    host, path = scp.group(1), scp.group(2)
  else:
    # (file:///srv/git/acme/app: a repository on this machine, "localhost")
    match = re.match(r'^[a-z][a-z0-9+.-]*://(?:[^@/]*@)?([^/:]*)(?::\d+)?/(.+)$', url, re.IGNORECASE)
    if not match:
      raise Refused(f"{url!r} isn't a repository's URL.")
    host, path = match.group(1) or 'localhost', match.group(2)
  path = path.strip('/')
  if path.endswith('.git'):
    path = path[:-4]
  return f"{host.lower()}/{path}"


def repository_allowed(url: str, patterns: Sequence[str]) -> bool:
  key = repository_key(url)
  return any(fnmatch.fnmatchcase(key, pattern.strip().rstrip('/').removesuffix('.git')) for pattern in patterns if pattern.strip())


def git(cwd: Path | None, *args: str, check: bool = True, timeout: float | None = 600) -> subprocess.CompletedProcess:
  # no prompts (credentials come from the machine's helpers or keys), no hooks or config of the repository's choosing
  env = {**os.environ, 'GIT_TERMINAL_PROMPT': '0'}
  return subprocess.run(['git', *args], cwd=str(cwd) if cwd else None, check=check, capture_output=True, text=True, env=env, timeout=timeout)


@dataclass
class Settings:
  server: str
  token: str
  workdir: Path
  repos: tuple[str, ...]
  refs: tuple[str, ...] = ()
  all_branches: bool = False
  clone_url: str | None = None
  pass_env: tuple[str, ...] = ()
  interval: float = 5.0
  # how many requests it runs at the same time
  jobs: int = 4
  # batches run as who started them: the command that switches user, as arguments with {user} ("sudo -n -E -u {user}"),
  # put before `qa batch`. Only for the users `run_as_users` allows (patterns). Ours, never the server's.
  run_as_command: str | None = None
  run_as_users: tuple[str, ...] = ()
  # where runs to redo may read their inputs from, besides where the commit's qaboard.yaml says (patterns of folders)
  databases: tuple[str, ...] = ()
  # how long we keep the logs and searches of batches that ended (0: forever)
  keep_days: float = 30
  # how many commits' working copies (checked out, built, with their runs' files) we keep
  keep_builds: int = 5
  # the QA-Board projects it runs batches of (patterns), besides what its token covers: () for all of those
  projects: tuple[str, ...] = ()
  # also run the batches people keep in QA-Board (and send with a request), not only the commit's own batch files
  server_batches: bool = True
  # the commit's saved artifacts (what its CI built: `qa save-artifacts`) are fetched into its working copy:
  # 'any', 'trusted' (only those the project's CI or an owner sent), or 'none'
  artifacts: str = 'any'
  # folders it writes exports into (--export-to NAME=FOLDER): {name: folder}. Without --repos it only writes exports
  export_roots: dict[str, Path] = field(default_factory=dict)
  # describe the parameters of commits for the tuning form. Not with --once: that job was started for a batch
  params: bool = True
  qa: tuple[str, ...] = field(default_factory=lambda: (sys.executable, '-c', 'from qaboard.qa import main; main()'))


# git commands on our clones, one at a time: requests run in threads, and share the clones
_git_lock = threading.RLock()
# set when the agent is asked to stop (Ctrl+C): what it runs is stopped, and said stopped
# (reset by _testing.reset_process_state)
_shutdown = threading.Event()
# the biggest search (a tuning's journal) we send to the server, so that another agent can continue it
JOURNAL_MAX = 2_000_000
# how long a project's params() may take, once the commit is built: someone waits for it in the tuning form
PARAMS_TIMEOUT = 600


def check_project(request: dict[str, Any], settings: Settings) -> None:
  """Declined unless the request's project is one this agent serves (--projects): its own list, besides its token's"""
  project = request.get('project')
  if settings.projects and not (isinstance(project, str) and any(fnmatch.fnmatchcase(project, pattern) for pattern in settings.projects)):
    raise Declined(f"This agent doesn't run batches of {project}: its projects are {', '.join(settings.projects)} (--projects).")


# what batches files from the server may weigh, and how many
SERVER_BATCHES_MAX, SERVER_BATCHES_SIZE = 20, 1_000_000


def server_batches(request: dict[str, Any], settings: Settings) -> list[Path]:
  """
  The batches files that come with the request (those people keep in QA-Board, or sent for one run), written for
  `qa batch` to read after the commit's own: only when who runs the agent asked for it (--server-batches). A batch
  chooses its runner, its options and where inputs are: with them, whoever starts batches in the project chooses
  what the agent's machine runs, not only who pushes to its branches.
  """
  files = request.get('batches_files')
  if not settings.server_batches or not isinstance(files, list):
    return []
  folder = request_folder(request, settings) / 'batches'
  written = []
  for index, file in enumerate(files[:SERVER_BATCHES_MAX]):
    content = file.get('content') if isinstance(file, dict) else None
    if not isinstance(content, str) or len(content) > SERVER_BATCHES_SIZE:
      continue
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{index}.yaml"
    path.write_text(content, encoding='utf-8')
    written.append(path)
  return written


def repository_url(request: dict[str, Any], settings: Settings) -> str:
  """Where to clone the project's repository from: allowed by --repos, or Refused"""
  value = request.get('repository')
  repository: dict[str, Any] = value if isinstance(value, dict) else {}
  url = repository.get('url')
  if settings.clone_url:
    path = str(repository.get('path') or '')
    if not path or '..' in path.split('/') or not re.fullmatch(r'[\w./-]+', path):
      raise Refused(f"The project's repository ({path!r}) isn't a path this agent clones.")
    url = settings.clone_url.replace('{path}', path)
  if not isinstance(url, str) or not url:
    raise Refused("QA-Board doesn't know the project's repository: set project.url in qaboard.yaml, or start the agent with --clone-url.")
  if not repository_allowed(url, settings.repos):
    raise Declined(f"This agent doesn't run code of {repository_key(url)}: its repositories are {', '.join(settings.repos)} (--repos).")
  return url


def clone_of(url: str, settings: Settings, commit: str | None = None) -> Path:
  """Our clone of the repository, with the remote's branches as they are now (and nothing else: no pull requests)"""
  clone = settings.workdir / 'repos' / hashlib.sha1(repository_key(url).encode()).hexdigest()[:16]
  if not (clone / 'HEAD').exists():
    clone.parent.mkdir(parents=True, exist_ok=True)
    git(None, 'init', '--bare', '--quiet', str(clone))
    git(clone, 'remote', 'add', 'origin', url)
  else:
    git(clone, 'remote', 'set-url', 'origin', url)
    if commit is not None and _is_allowed_here(clone, commit, settings):
      # we have it, on a branch we run: a sweep of batches on one commit fetches once
      return clone
  git(clone, 'fetch', '--quiet', '--prune', '--no-tags', 'origin', '+refs/heads/*:refs/remotes/origin/*', timeout=1800)
  return clone


def _is_allowed_here(clone: Path, commit: str, settings: Settings) -> bool:
  """Whether the commit is in our clone already, on one of the branches we run, as they were when we last fetched"""
  if not isinstance(commit, str) or not COMMIT.match(commit):
    return False
  if git(clone, 'cat-file', '-e', f'{commit}^{{commit}}', check=False).returncode != 0:
    return False
  try:
    branches = allowed_branches(clone, settings)
  except Exception:
    return False
  return any(git(clone, 'merge-base', '--is-ancestor', commit, f'refs/remotes/origin/{b}', check=False).returncode == 0 for b in branches)


def default_branch(clone: Path) -> str | None:
  out = git(clone, 'ls-remote', '--symref', 'origin', 'HEAD', check=False).stdout
  match = re.search(r'^ref: refs/heads/(\S+)\s+HEAD', out, re.MULTILINE)
  return match.group(1) if match else None


def allowed_branches(clone: Path, settings: Settings) -> list[str]:
  branches = [line.strip().removeprefix('origin/') for line in git(clone, 'for-each-ref', '--format=%(refname:short)', 'refs/remotes/origin').stdout.splitlines() if line.strip()]
  branches = [b for b in branches if b != 'HEAD' and b != 'origin']
  if settings.all_branches:
    return branches
  patterns = list(settings.refs) or [b for b in [default_branch(clone)] if b]
  return [b for b in branches if any(fnmatch.fnmatchcase(b, pattern) for pattern in patterns)]


def check_commit(clone: Path, commit: str, settings: Settings) -> None:
  """Refused unless the commit is one of the branches this agent runs, in our clone"""
  if not isinstance(commit, str) or not COMMIT.match(commit):
    raise Refused("The request doesn't name a commit by its full id.")
  if git(clone, 'cat-file', '-e', f'{commit}^{{commit}}', check=False).returncode != 0:
    raise Refused(f"The commit {commit[:12]} isn't on a branch of the repository's remote: push it first.")
  branches = allowed_branches(clone, settings)
  for branch in branches:
    if git(clone, 'merge-base', '--is-ancestor', commit, f'refs/remotes/origin/{branch}', check=False).returncode == 0:
      return
  if settings.all_branches:
    raise Refused(f"The commit {commit[:12]} isn't on a branch of the repository's remote.")
  shown = ', '.join(settings.refs) or (default_branch(clone) or 'the default branch')
  raise Declined(f"The commit {commit[:12]} isn't on {shown}: this agent only runs those branches. "
                "Merge it, or ask who runs the agent to allow more (--refs, --all-branches).")


def batch_command(request: dict[str, Any], settings: Settings) -> list[str]:
  """
  `qa batch` for the request (`qa optimize` for an automated tuning), as arguments: values are never options
  (--name=value) nor shell.
  """
  label, batches = request.get('batch_label'), request.get('batches')
  if request.get('kind') != 'params' and (not isinstance(label, str) or not label.strip()):
    raise Refused("The request has no label.")
  if request.get('kind') == 'redo':
    batches = []
  elif not isinstance(batches, list) or not batches or not all(isinstance(b, str) and b.strip() for b in batches):
    raise Refused("The request names no batch.")
  if request.get('kind') == 'params':
    # (--list-inputs: the project's folder may have a `qa` older than --list-params, that would run the batch)
    changes = request.get('changes')
    return [*settings.qa, *([f"--tuning={json.dumps(changes)}"] if isinstance(changes, dict) and changes else []),
            'batch', *(f'--batch={b}' for b in batches), '--list-params', '--list-inputs']
  value = request.get('tuning_search')
  tuning: dict[str, Any] = value if isinstance(value, dict) else {}
  search_type = tuning.get('search_type', 'grid')
  if search_type not in ('grid', 'sampler', 'optimize'):
    raise Refused(f"This agent doesn't know the search {str(search_type)[:40]!r}: update its `qa`?")
  command = [*settings.qa, f'--label={label}']
  if request.get('kind') == 'redo':
    # runs to do again: listed in a file we write (redo_runs checks them, once the commit is here)
    return [*command, 'batch', f"--runs-file={request_folder(request, settings) / 'runs.json'}", '--action-on-existing=run', '--action-on-pending=run']
  if isinstance(request.get('platform'), str) and request['platform']:
    command.append(f"--platform={request['platform']}")
  if search_type == 'optimize':
    folder = optimization_folder(request, settings)
    config = tuning.get('parameter_search')
    if not isinstance(config, str) or not config.strip():
      raise Refused("The request has no configuration for the automated tuning.")
    folder.mkdir(parents=True, exist_ok=True)
    # data for `qa optimize`: the search space, the objective, the budget (qaboard/optimization.py check_config)
    (folder / 'optim-config.yaml').write_text(config, encoding='utf-8')
    # the search so far, as the agent that last ran it left it (us, or another): we continue from it
    journal = request.get('journal')
    if isinstance(journal, str) and journal:
      (folder / 'optuna-journal.log').write_text(journal, encoding='utf-8')
    return [*command, 'optimize', *(f'--batch={b}' for b in batches), f"--config-file={folder / 'optim-config.yaml'}",
            f"--checkpoint={folder / 'optuna-journal.log'}"]
  command += ['batch', *(f'--batch={b}' for b in batches), f'--tuning-search={json.dumps(tuning)}',
              f"--action-on-existing={'run' if request.get('overwrite') is True else 'sync'}"]
  return command


# Working copies of commits, built once and shared by the batches on that commit (<workdir>/builds/<clone>-<commit>):
# how many requests use each, and a lock per working copy while it is checked out or built.
# (reset by _testing.reset_process_state)
_builds_in_use: dict[Path, int] = {}
_build_locks: dict[Path, threading.Lock] = {}
_builds_guard = threading.Lock()


def build_lock(build: Path) -> threading.Lock:
  with _builds_guard:
    return _build_locks.setdefault(build, threading.Lock())


@contextlib.contextmanager
def waiting_for_build(build: Path, api: Api, request: dict[str, Any]) -> Generator[None, None, None]:
  """The lock of the working copy. Someone else's build can take longer than the server waits for silent agents: we say we're here"""
  lock = build_lock(build)
  while not lock.acquire(timeout=REPORT_EVERY):
    try:
      stop = api.report(request, 'running').get('stop')
    except Exception as e:  # the server is away
      logger.warning("could not report on the batch %s: %s", request.get('id'), e)
      continue
    if stop or _shutdown.is_set():
      raise Stopped()
  try:
    yield
  finally:
    lock.release()


def acquire_build(clone: Path, commit: str, settings: Settings) -> Path:
  """
  The working copy of the commit, checked out if we don't have it, and marked as in use until release_build: every
  batch on a commit runs in the same one, so the commit is checked out and built once (built_marker), and what runs
  recorded about where their inputs were stays true while we keep it.
  """
  build = settings.workdir / 'builds' / f"{clone.name}-{commit}"
  with _builds_guard:
    _builds_in_use[build] = _builds_in_use.get(build, 0) + 1
  try:
    with build_lock(build):
      if not (build / '.git').exists():
        with _git_lock:
          shutil.rmtree(build, ignore_errors=True)
          build.parent.mkdir(parents=True, exist_ok=True)
          git(clone, 'worktree', 'prune', check=False)
          git(clone, 'worktree', 'add', '--quiet', '--detach', '--force', str(build), commit)
      os.utime(build)
  except BaseException:
    release_build(build)
    raise
  return build


def release_build(build: Path) -> None:
  with _builds_guard:
    left = _builds_in_use.get(build, 0) - 1
    if left > 0:
      _builds_in_use[build] = left
    else:
      _builds_in_use.pop(build, None)


def built_marker(build: Path, folder: Path, setup: str) -> Path:
  """Says that `setup` ran in the project's `folder` of the working copy: next to it, not in it (the commit's files stay the commit's)"""
  key = hashlib.sha1(f"{folder.relative_to(build).as_posix()}\0{setup}".encode()).hexdigest()[:12]
  return build.parent / f".{build.name}.{key}.built"


def evict_builds(settings: Settings) -> int:
  """Removes the working copies used the longest ago, beyond `keep_builds`, that no request uses. Returns how many."""
  builds = settings.workdir / 'builds'
  try:
    entries = sorted((e for e in builds.iterdir() if e.is_dir()), key=lambda e: e.stat().st_mtime, reverse=True)
  except OSError:
    return 0
  removed = 0
  for build in entries[max(0, settings.keep_builds):]:
    with _builds_guard:
      if _builds_in_use.get(build):
        continue
      # (taken while we remove it: nobody checks it out half-removed)
      lock = _build_locks.setdefault(build, threading.Lock())
    if not lock.acquire(blocking=False):
      continue
    try:
      with _builds_guard:
        if _builds_in_use.get(build):
          continue
      shutil.rmtree(build, ignore_errors=True)
      for marker in (*builds.glob(f".{build.name}.*.built"), builds / f".{build.name}.artifacts"):
        marker.unlink(missing_ok=True)
      removed += 1
    finally:
      lock.release()
  if removed:
    with _git_lock:
      for clone in (settings.workdir / 'repos').glob('*'):
        git(clone, 'worktree', 'prune', check=False)
  return removed


def fetch_artifacts(build: Path, request: dict[str, Any], settings: Settings, log: Path) -> None:
  """
  Adds the commit's saved artifacts to its working copy, once: what its CI built and saved with `qa save-artifacts`
  (binaries, models), from QA-Board, with the batch's token. Only files git doesn't track there: the commit's source
  stays the commit's. Without artifacts, or when they can't be fetched, the batch goes on, and its log says so:
  projects that build with `agent.setup` have none.
  """
  from . import commit_artifacts
  marker = build.parent / f".{build.name}.artifacts"
  if settings.artifacts == 'none' or marker.exists():
    return

  def note(message: str) -> None:
    with log.open('ab') as out:
      out.write(f"(artifacts) {message}\n".encode())
  project, commit = str(request.get('project')), str(request.get('commit'))
  sent_by: dict[str, Any] = {}
  try:
    known = commit_artifacts.listing(settings.server, project, commit, token=str(request['token']), shared=True)
    if not known:
      note("QA-Board has no artifacts for this commit: the batch runs from its checkout (and agent.setup, if any).")
      marker.write_text('none')
      return
    value = known.get('sent_by')
    sent_by: dict[str, Any] = value if isinstance(value, dict) else {}
    if settings.artifacts == 'trusted' and not (sent_by.get('trusted') or known.get('shared_storage')):
      note(f"not fetched: they were sent by {sent_by.get('user_name') or 'someone'}, not by the project's CI or an owner (--artifacts trusted).")
      return
    folder = commit_artifacts.fetch(settings.server, project, commit, token=str(request['token']), cache=settings.workdir / 'artifacts', echo=note, known=known)
  except (commit_artifacts.ArtifactsError, OSError) as e:
    note(f"could not be fetched: {e}")
    return
  tracked = set(git(build, 'ls-files', '-z').stdout.split('\0'))
  copied = 0
  for file in folder.rglob('*'):
    relative = file.relative_to(folder).as_posix()
    if not file.is_file() or relative == commit_artifacts.MARKER or relative in tracked:
      continue
    target = build / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(file, target)
    copied += 1
  note(f"{copied} files added to the working copy" + (f", sent by {sent_by['user_name']}" if sent_by.get('user_name') else '') + ".")
  marker.write_text(str(known.get('hash')))


def request_folder(request: dict[str, Any], settings: Settings) -> Path:
  """Where we write what a request's command reads (the runs to redo): ours, removed with the request"""
  return settings.workdir / 'requests' / request_name(request)


def request_name(request: dict[str, Any]) -> str:
  """For its files. A question about parameters asked again has the same id: another claim, maybe before the first one ended"""
  parts = [str(request.get('id'))[:80], *([str(request.get('claim_id'))[:40]] if request.get('kind') == 'params' else [])]
  return re.sub(r'[^\w.-]', '_', '-'.join(parts))


# the keys of a run to redo that `qa batch --runs-file` reads, and that we pass on
RUN_KEYS = ('input_path', 'database', 'type', 'platform', 'configurations', 'extra_parameters', 'batch', 'job_options',
            'collection', 'collection_version', 'collection_id', 'annotations')
# job options a request may set for the runs it redoes: how much they get, never where they go or as whom
RUN_JOB_OPTIONS = ('concurrency', 'timeout', 'max_memory', 'max_threads')
MAX_RUNS = 5000


def project_databases(folder: Path) -> list[Path]:
  """Where the commit's qaboard.yaml says the project's inputs are (inputs.database, per platform or not)"""
  import yaml
  try:
    config = yaml.safe_load((folder / 'qaboard.yaml').read_text()) or {}
  except Exception:
    return []
  inputs = config.get('inputs') if isinstance(config, dict) else None
  value = inputs.get('database') if isinstance(inputs, dict) else None
  values = list(value.values()) if isinstance(value, dict) else [value]
  return [Path(os.path.normpath(folder / v)) for v in values if isinstance(v, str) and v and not bucket_inputs.as_url(v)]


def project_bucket_databases(folder: Path) -> list[str]:
  """The databases the commit's qaboard.yaml names in buckets (s3://bucket/folder)"""
  import yaml
  try:
    config = yaml.safe_load((folder / 'qaboard.yaml').read_text()) or {}
  except Exception:
    return []
  inputs = config.get('inputs') if isinstance(config, dict) else None
  value = inputs.get('database') if isinstance(inputs, dict) else None
  values = list(value.values()) if isinstance(value, dict) else [value]
  return [url for url in (bucket_inputs.as_url(v) for v in values if isinstance(v, str)) if url]


def redo_runs(request: dict[str, Any], folder: Path, run_dir: Path, settings: Settings) -> Path:
  """
  Writes the runs a request redoes, for `qa batch --runs-file`, after checking them. Which runs is the server's to
  say; where their inputs are read from is ours: a run's database must be where the commit's qaboard.yaml says the
  project's inputs are (or under it, or in the commit's files), or one this agent allows (--databases). Inputs that
  were in an earlier working copy of ours are looked for in this one.
  """
  runs = request.get('runs')
  if not isinstance(runs, list) or not runs or len(runs) > MAX_RUNS or not all(isinstance(r, dict) for r in runs):
    raise Refused("The request lists no runs to redo.")
  allowed = [*project_databases(folder), run_dir]
  checked = []
  for run in runs:
    if not isinstance(run.get('input_path'), str) or not isinstance(run.get('database'), str):
      raise Refused("A run to redo doesn't say its input.")
    if '..' in Path(run['input_path']).parts or Path(run['input_path']).is_absolute():
      raise Refused(f"A run to redo names an input outside of its database: {run['input_path'][:200]!r}.")
    url = bucket_inputs.as_url(run['database'])
    if url:
      # in a bucket: a name the server resolves for the project, with the buckets its owners connected
      if '..' in url.split('/') or not (any(url == root or url.startswith(f"{root}/") for root in project_bucket_databases(folder))
                                        or any(fnmatch.fnmatchcase(url, p) for p in settings.databases)):
        raise Refused(f"A run to redo reads its input from {url[:200]}, which isn't where this commit's qaboard.yaml says the project's inputs are "
                      "(inputs.database): who runs the agent can allow it (--databases), or redo it from a terminal.")
      job_options = run.get('job_options') if isinstance(run.get('job_options'), dict) else {}
      checked.append({**{k: run[k] for k in RUN_KEYS if k in run}, 'database': url,
                      'job_options': {k: v for k, v in job_options.items() if k in RUN_JOB_OPTIONS}})
      continue
    database = Path(os.path.normpath(run['database']))
    for earlier in (settings.workdir / 'builds', settings.workdir / 'runs'):
      if database.is_relative_to(earlier) and len(database.relative_to(earlier).parts) >= 1:
        # a working copy of ours (maybe removed since): the same folder of this commit's
        database = run_dir.joinpath(*database.relative_to(earlier).parts[1:])
        break
    if not database.is_absolute():
      database = Path(os.path.normpath(folder / database))
    if not any(database == root or database.is_relative_to(root) for root in allowed) and not any(fnmatch.fnmatchcase(str(database), p) for p in settings.databases):
      raise Refused(f"A run to redo reads its input from {database}, which isn't where this commit's qaboard.yaml says the project's inputs are "
                    "(inputs.database): who runs the agent can allow it (--databases), or redo it from a terminal.")
    job_options = run.get('job_options') if isinstance(run.get('job_options'), dict) else {}
    checked.append({**{k: run[k] for k in RUN_KEYS if k in run}, 'database': str(database),
                    'job_options': {k: v for k, v in job_options.items() if k in RUN_JOB_OPTIONS}})
  path = request_folder(request, settings) / 'runs.json'
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(json.dumps({"runs": checked}), encoding='utf-8')
  return path


def optimization_folder(request: dict[str, Any], settings: Settings) -> Path:
  """
  Where an automated tuning keeps its search (the journal `qa optimize` resumes from): one per project, commit,
  label and platform, like the batch's folder on a server that starts batches. Starting the same tuning again, with
  a bigger budget, continues it: on this agent.
  """
  import hashlib
  key = json.dumps([request.get('project'), request.get('commit'), request.get('batch_label'), request.get('platform')])
  return settings.workdir / 'optimize' / hashlib.sha256(key.encode()).hexdigest()[:24]


# account names we accept from the server, before the agent's own list is asked
USER_NAME = re.compile(r'[a-z_][a-z0-9_.-]{0,31}')


def run_as(command: list[str], request: dict[str, Any], settings: Settings) -> list[str]:
  """
  The batch's command, run as who started it when the agent has a command for that (--run-as-command). The name
  comes from the server: it must look like an account's, not be root, and be one the agent allows (--run-as-users).
  It is one argument of our command, never text a shell reads.
  """
  if not settings.run_as_command:
    return command
  import shlex
  user = request.get('requested_by')
  if not isinstance(user, str) or not USER_NAME.fullmatch(user) or user == 'root':
    raise Refused(f"This agent runs batches as who started them, and {str(user)[:40]!r} isn't an account name it accepts.")
  if not any(fnmatch.fnmatchcase(user, pattern) for pattern in settings.run_as_users):
    raise Declined(f"This agent runs batches as who started them, and doesn't run them as {user}: ask who runs it (--run-as-users).")
  prefix = [part.replace('{user}', user) for part in shlex.split(settings.run_as_command)]
  return [*prefix, *command]


def batch_environment(request: dict[str, Any], settings: Settings) -> dict[str, str]:
  """The batch's environment: not ours. Our token isn't in it; the batch's is."""
  env = {k: os.environ[k] for k in (*KEPT_ENVIRONMENT, *settings.pass_env) if k in os.environ and k != TOKEN_VARIABLE}
  env.update({
    'QABOARD_URL': settings.server, 'QABOARD_TOKEN': str(request['token']),
    'CI': 'true', 'GIT_COMMIT': str(request['commit']), 'QA_USER': str(request.get('requested_by') or 'agent'),
    'QA_BATCH_COMMAND_ID': str(request['id']), 'QABOARD_TUNING': 'true',
    # our disk isn't the server's: runs send their files
    'QA_STORAGE': 'upload', 'MPLBACKEND': 'agg',
  })
  return env


def project_folder(worktree: Path, request: dict[str, Any]) -> Path:
  value = request.get('repository')
  subdir = str(value.get('subdir') or '') if isinstance(value, dict) else ''
  parts = [p for p in subdir.split('/') if p]
  if any(p in ('.', '..') for p in parts):
    raise Refused("The project's folder in its repository isn't valid.")
  folder = worktree.joinpath(*parts)
  if not (folder / 'qaboard.yaml').is_file():
    raise Refused(f"No qaboard.yaml in {'/'.join(parts) or 'the root'} of the repository at this commit.")
  return folder


def describes_params(folder: Path) -> bool:
  """
  Whether the project's entrypoint has a params(context) hook, read without running it: most have none, and need no
  build to say so. Its qaboard.yaml may leave the entrypoint to the repository's, which paths are relative to.
  True when we can't tell (a file the build makes, a disk that doesn't answer): the server remembers "no hook" for the
  commit, and `qa batch --list-params` says what is wrong.
  """
  import yaml
  from .config import find_configs
  try:
    configs = find_configs(folder)
    root, entrypoint = configs[0][1].parent, None
    for config, _ in configs:
      included = yaml.safe_load((root / config['include']).read_text()) if config.get('include') else {}
      entrypoint = next((c['project']['entrypoint'] for c in (config, included) if (c.get('project') or {}).get('entrypoint')), entrypoint)
    return entrypoint is not None and params_contract.has_params_hook((root / entrypoint).read_text(encoding='utf-8', errors='replace'))
  except (OSError, LookupError, AttributeError, TypeError, ValueError, yaml.YAMLError) as e:
    logger.info("Can't tell if %s has a params() hook without running it: %s", folder, e)
    return True


def setup_command(folder: Path) -> str | None:
  """`agent.setup` of the commit's qaboard.yaml: what builds the project before its batches, e.g. `make`"""
  import yaml
  try:
    config = yaml.safe_load((folder / 'qaboard.yaml').read_text()) or {}
  except Exception as e:
    raise Refused(f"The commit's qaboard.yaml can't be read: {e}")
  agent = config.get('agent') if isinstance(config, dict) else None
  setup = agent.get('setup') if isinstance(agent, dict) else None
  return setup if isinstance(setup, str) and setup.strip() else None


def tail(path: Path, size: int = LOG_TAIL, start: int = 0) -> str:
  """The end of a file. `start`: what comes before isn't wanted"""
  try:
    with path.open('rb') as f:
      f.seek(0, os.SEEK_END)
      f.seek(max(start, f.tell() - size))
      return f.read().decode('utf-8', 'replace')
  except OSError:
    return ''


def journal_of(request: dict[str, Any], settings: Settings) -> Path | None:
  """Where the request's search is saved, for automated tunings"""
  value = request.get('tuning_search')
  if not isinstance(value, dict) or value.get('search_type') != 'optimize':
    return None
  return optimization_folder(request, settings) / 'optuna-journal.log'


def read_journal(path: Path | None) -> str | None:
  """The search so far, to send to the server: None without one, or when it is too big to send"""
  try:
    if path is None or not 0 < path.stat().st_size <= JOURNAL_MAX:
      return None
    return path.read_text(encoding='utf-8', errors='replace')
  except OSError:
    return None


def not_allowed_warning(value) -> str | None:
  """The projects whose batches and exports the server doesn't give this agent because of its account's role (backend/agents.py not_allowed)"""
  projects = value.get('projects') if isinstance(value, dict) else None
  if not isinstance(projects, list) or not projects:
    return None
  return f"This agent gets nothing to do from {', '.join(map(str, projects))}: its account ({value.get('account')}) isn't a developer there."


class Api:
  """The server, as the agent sees it (backend/api/agents.py)"""
  def __init__(self, settings: Settings):
    self.settings = settings
    self.access_checked = False

  def _post(self, path: str, body: dict[str, Any], retries: Sequence[float] = ()) -> dict[str, Any]:
    from . import http_client
    return http_client.request_json(self.settings.server, path, method='POST', json=body, token=self.settings.token, timeout=(10, 60), retries=retries)

  def claim(self, busy: bool = False) -> dict[str, Any] | None:
    from . import __version__
    answer = self._post('agents/claim', {"version": __version__, "refs": list(self.settings.refs) or (["*"] if self.settings.all_branches else None),
                                         "repositories": list(self.settings.repos), "busy": busy,
                                         # what the server tells people: whether batches kept in QA-Board run here
                                         "server_batches": self.settings.server_batches,
                                         # exports it writes, in these folders (qaboard/export_agent.py), and whether it runs batches
                                         "export_roots": list(self.settings.export_roots), "batches": bool(self.settings.repos),
                                         "params": bool(self.settings.repos) and self.settings.params,
                                         # once: why some projects give it nothing (older servers don't say)
                                         **({} if self.access_checked else {"check_access": True})})
    if not self.access_checked:
      self.access_checked = True
      if warning := not_allowed_warning(answer.get('not_allowed')):
        from .ui import warning as warn
        warn(warning, hint="Its account needs the developer role, given by the project's owners on its Access page.")
    request = answer.get('request')
    return request if isinstance(request, dict) else None

  def report(self, request: dict[str, Any], status: str, **more: Any) -> dict[str, Any]:
    return self._post(f"agents/{work_of(request).reports_to}/{request['id']}/report", {"claim_id": request['claim_id'], "status": status, **more})

  def report_end(self, request: dict[str, Any], status: str, **more: Any) -> dict[str, Any]:
    """A report that must arrive (e.g. an export is written): tried again like a run's end (http_client.FINAL_RETRY_DELAYS)"""
    from .http_client import FINAL_RETRY_DELAYS
    return self._post(f"agents/{work_of(request).reports_to}/{request['id']}/report", {"claim_id": request['claim_id'], "status": status, **more},
                      retries=FINAL_RETRY_DELAYS)


def stop_process(process: subprocess.Popen) -> None:
  """Like Ctrl+C on the batch, then harder: it and what it started (its own process group)"""
  for sig, wait in ((signal.SIGINT, 20), (signal.SIGTERM, 10), (signal.SIGKILL, 5)):
    try:
      os.killpg(process.pid, sig) if hasattr(os, 'killpg') else process.send_signal(sig)
    except (ProcessLookupError, OSError):
      return
    try:
      process.wait(wait)
      return
    except subprocess.TimeoutExpired:
      continue


def run_logged(command: Sequence[str] | str, cwd: Path, env: dict[str, str], log: Path, api: Api, request: dict[str, Any], shell: bool = False,
               journal: Path | None = None, stdout: Path | None = None, timeout: float | None = None) -> int | None:
  """
  Runs the command, its output appended to `log`, and says it is running. Its exit code, None if the server (or
  whoever stops the agent) stopped it. `journal`: a tuning's search, sent as it grows. `stdout`: a file for what it
  prints there, instead of the log. Refused after `timeout` seconds.
  """
  with log.open('ab') as out, (stdout.open('wb') if stdout else contextlib.nullcontext(out)) as printed:
    process = subprocess.Popen(command, cwd=str(cwd), env=env, stdout=printed, stderr=out, stdin=subprocess.DEVNULL,
                               shell=shell, start_new_session=True)
    started, reported = time.monotonic(), 0.0
    sent = 0.0
    while True:
      try:
        return process.wait(1)
      except subprocess.TimeoutExpired:
        pass
      if _shutdown.is_set():
        stop_process(process)
        return None
      if timeout is not None and time.monotonic() - started > timeout:
        stop_process(process)
        raise Refused(f"It took more than {timeout:.0f}s: the agent stopped it.")
      if time.monotonic() - reported < REPORT_EVERY:
        continue
      reported = time.monotonic()
      more: dict[str, Any] = {}
      try:
        if journal is not None and journal.stat().st_mtime != sent and (text := read_journal(journal)) is not None:
          more, sent = {"journal": text}, journal.stat().st_mtime
      except OSError:
        pass
      try:
        if api.report(request, 'running', log=tail(log), **more).get('stop'):
          stop_process(process)
          return None
      except Exception as e:  # the server is away: the batch goes on, its runs report themselves
        logger.warning("could not report on the batch %s: %s", request.get('id'), e)


def handle(request: dict[str, Any], settings: Settings, api: Api) -> str:
  """Runs one request and reports how it went. Returns its final status. Never raises for the request's own problems."""
  log = settings.workdir / 'logs' / f"{request_name(request)}.log"
  log.parent.mkdir(parents=True, exist_ok=True)
  build = None
  asks_params = request.get('kind') == 'params'
  try:
    check_project(request, settings)
    url = repository_url(request, settings)
    command = batch_command(request, settings)
    run_as(command, request, settings)  # refused before anything is cloned
    names = ', '.join(request.get('batches') or [])
    what = f"redoes {len(request.get('runs') or [])} runs" if request.get('kind') == 'redo' else f"describes the parameters of {names}" if asks_params else f"runs {names}"
    click.echo(f"{describe_batch(request, settings)}: {what} (for {request.get('requested_by')})")
    with _git_lock:
      clone = clone_of(url, settings, request.get('commit'))
      check_commit(clone, request['commit'], settings)
    # the commit's working copy: shared by the batches on it, checked out and built once
    build = acquire_build(clone, request['commit'], settings)
    folder = project_folder(build, request)
    if asks_params and not describes_params(folder):
      api.report(request, 'done', answer=params_contract.describe([], None))
      return 'done'
    env = batch_environment(request, settings)
    if extra := server_batches(request, settings):
      from .conventions import EXTRA_BATCHES_FILES
      env[EXTRA_BATCHES_FILES] = os.pathsep.join(str(path) for path in extra)
    if request.get('kind') == 'redo':
      redo_runs(request, folder, build, settings)
    api.report(request, 'running')
    with waiting_for_build(build, api, request):
      fetch_artifacts(build, request, settings, log)
    setup = setup_command(folder)
    if setup:
      marker = built_marker(build, folder, setup)
      # one request builds, those that came meanwhile wait for it
      with waiting_for_build(build, api, request):
        if marker.exists():
          with log.open('ab') as out:
            out.write(f"(agent.setup already ran for this commit: {setup})\n".encode())
        else:
          # the commit's own command: code of the repository, like the batch
          code = run_logged(setup, folder, env, log, api, request, shell=True)
          if code is None:
            api.report(request, 'stopped', log=tail(log))
            return 'stopped'
          if code != 0:
            api.report(request, 'failed', exit_code=code, message=f"agent.setup of qaboard.yaml failed with exit code {code}.", log=tail(log))
            return 'failed'
          marker.write_text(setup, encoding='utf-8')
    if asks_params:
      return answer_params(run_as(command, request, settings), folder, env, log, api, request, settings)
    journal = journal_of(request, settings)
    code = run_logged(run_as(command, request, settings), folder, env, log, api, request, journal=journal)
    # the search as it ended: whoever continues it, on any agent, starts from it
    search = {"journal": text} if (text := read_journal(journal)) is not None else {}
    if code is None:
      api.report(request, 'stopped', log=tail(log), **search)
      return 'stopped'
    status = 'done' if code == 0 else 'failed'
    api.report(request, status, exit_code=code, log=tail(log), **search, **({} if code == 0 else {"message": f"`qa {'optimize' if 'optimize' in command else 'batch'}` failed with exit code {code}: see the batch's log."}))
    return status
  except Stopped:
    _report_quietly(api, request, 'stopped')
    return 'stopped'
  except Declined as e:
    click.secho(f"  not for this agent: {e}", fg='yellow', err=True)
    try:
      # the request waits for another agent of the project, and fails with our reason when there is none
      api.report(request, 'declined', message=str(e))
      return 'declined'
    except Exception:  # a server that doesn't know agents give requests back
      _report_quietly(api, request, 'failed', message=str(e))
      return 'failed'
  except Refused as e:
    click.secho(f"  refused: {e}", fg='yellow', err=True)
    _report_quietly(api, request, 'failed', message=str(e))
    return 'failed'
  except subprocess.CalledProcessError as e:
    message = f"git {' '.join(e.cmd[1:3])} failed: {(e.stderr or '').strip()[-500:]}"
    click.secho(f"  {message}", fg='red', err=True)
    _report_quietly(api, request, 'failed', message=message)
    return 'failed'
  except Exception as e:
    click.secho(f"  failed: {e}", fg='red', err=True)
    _report_quietly(api, request, 'failed', message=f"The agent failed: {e}", log=tail(log))
    return 'failed'
  finally:
    shutil.rmtree(request_folder(request, settings), ignore_errors=True)
    if build is not None:
      release_build(build)
      evict_builds(settings)


def answer_params(command: list[str], folder: Path, env: dict[str, str], log: Path, api: Api, request: dict[str, Any], settings: Settings) -> str:
  """Runs `qa batch --list-params` and reports what it says of the project's parameters, or why it failed"""
  printed = request_folder(request, settings) / 'params.json'
  printed.parent.mkdir(parents=True, exist_ok=True)
  # the errors of the commit's build are above, in the same log
  start = log.stat().st_size if log.exists() else 0
  code = run_logged(command, folder, env, log, api, request, stdout=printed, timeout=PARAMS_TIMEOUT)
  if code is None:
    api.report(request, 'stopped')
    return 'stopped'
  if printed.stat().st_size > params_contract.MAX_ANSWER_BYTES:
    raise Refused(f"params() describes too much: over {params_contract.MAX_ANSWER_BYTES >> 20} MB.")
  try:
    answer = params_contract.read_description(code, printed.read_text(encoding='utf-8', errors='replace'), tail(log, start=start))
  except ValueError as e:
    raise Refused(str(e)) from None
  # (the commit may have been built for it, for minutes)
  api.report_end(request, 'done', answer=answer)
  return 'done'


def _report_quietly(api: Api, request: dict[str, Any], status: str, **more: Any) -> None:
  try:
    api.report(request, status, **more)
  except Exception as e:
    logger.warning("could not report that the batch %s %s: %s", request.get('id'), status, e)


def clean_up(settings: Settings, now: float | None = None) -> int:
  """
  Removes what the agent kept of batches that ended long ago (`keep_days`): their logs, their tunings' searches
  (the server has them), and working copies and run lists a stopped agent left. Returns how many it removed.
  """
  if settings.keep_days <= 0:
    return 0
  limit = (now or time.time()) - settings.keep_days * 86400
  removed = 0
  # (runs/: the working copies of agents before commits' were shared, builds/)
  for folder in ('logs', 'optimize', 'runs', 'requests', 'builds', 'artifacts'):
    try:
      entries = list((settings.workdir / folder).iterdir())
    except OSError:
      continue
    for entry in entries:
      try:
        if entry.stat().st_mtime >= limit:
          continue
        shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
        removed += 1
      except OSError:
        continue
  if removed:
    # (working copies we removed by hand)
    for clone in (settings.workdir / 'repos').glob('*'):
      git(clone, 'worktree', 'prune', check=False)
    logger.info("Removed %d logs, searches and working copies older than %d days from %s", removed, settings.keep_days, settings.workdir)
  return removed


def describe_batch(request: dict[str, Any], settings: Settings) -> str:
  label = "parameters" if request.get('kind') == 'params' else repr(request.get('batch_label'))
  return f"{request.get('project')} {str(request.get('commit'))[:12]} {label}"


def handle_export(request: dict[str, Any], settings: Settings, api: Api) -> str:
  from .export_agent import handle_export
  return handle_export(request, settings, api, _shutdown.is_set)


def describe_export(request: dict[str, Any], settings: Settings) -> str:
  from .export_agent import describe
  return describe(request, settings)


@dataclass(frozen=True)
class Work:
  """A kind of request the agent claims: what does it, where it reports (agents/<reports_to>/<id>/report), how the output names it"""
  run: Callable[[dict[str, Any], Settings, Api], str]
  reports_to: str
  describe: Callable[[dict[str, Any], Settings], str]


# batches (their `kind` says what they do, e.g. 'redo'), and exports (backend/backend/export_agents.py)
BATCH = Work(run=handle, reports_to='requests', describe=describe_batch)
WORK = {'export': Work(run=handle_export, reports_to='exports', describe=describe_export),
        # parameters for the tuning form (backend/backend/params_agents.py): prepared like a batch
        'params': Work(run=handle, reports_to='params', describe=describe_batch)}


def work_of(request: dict[str, Any]) -> Work:
  return WORK.get(str(request.get('kind')), BATCH)


def loop(settings: Settings, api: Api | None = None, once: bool = False, timeout: float | None = None) -> int:
  """
  Asks for work and does it, `settings.jobs` requests at a time, until interrupted (or once: after one request, or
  `timeout` seconds without any). A request that runs for hours doesn't keep the others waiting.
  """
  from concurrent.futures import ThreadPoolExecutor, Future
  from .http_client import ResultsError
  api = api or Api(settings)
  started, said_away = time.monotonic(), False
  jobs = 1 if once else max(1, settings.jobs)
  running: dict[Future, dict[str, Any]] = {}
  result: int | None = None
  _shutdown.clear()
  cleaned = 0.0

  with ThreadPoolExecutor(max_workers=jobs, thread_name_prefix='qa-agent') as pool:
    try:
      while result is None:
        for future in [f for f in running if f.done()]:
          request = running.pop(future)
          status = future.result()
          click.echo(f"{work_of(request).describe(request, settings)}: {status}")
          if once:
            result = 0 if status == 'done' else 1
        if result is not None:
          break
        if not running and time.monotonic() - cleaned > 6 * 3600:
          # (with nothing running: a working copy that is old isn't one in use)
          cleaned = time.monotonic()
          with _git_lock:
            clean_up(settings)
        try:
          # with every slot taken we only say that we are here
          request = api.claim(busy=len(running) >= jobs)
          if said_away:
            click.echo("QA-Board answers again.", err=True)
            said_away = False
        except ResultsError as e:
          if e.status in (401, 403, 409):
            click.secho(f"QA-Board refused this agent: {e}", fg='red', err=True)
            result = 1
            break
          if not said_away:
            click.secho(f"QA-Board doesn't answer ({e}): trying again every {settings.interval:.0f}s.", fg='yellow', err=True)
            said_away = True
          request = None
        if request is not None:
          running[pool.submit(work_of(request).run, request, settings, api)] = request
          # more may wait: ask again at once, unless we are full
          if len(running) < jobs:
            continue
        elif once and not running and timeout is not None and time.monotonic() - started > timeout:
          if said_away:
            # (a job that never reached the server didn't do its work: its CI must not show it green)
            click.secho("QA-Board never answered: no batch was run.", fg='red', err=True)
            result = 1
          else:
            click.echo("No batch to run." if settings.repos else "Nothing to do.", err=True)
            result = 0
          break
        # (a request that ends is seen within a second)
        waited = 0.0
        while waited < settings.interval and not any(f.done() for f in running):
          time.sleep(min(1.0, settings.interval - waited))
          waited += 1.0
    finally:
      # leaving (Ctrl+C, a refusal): what still runs is stopped, and reported stopped, before the pool ends
      if running:
        _shutdown.set()
  if once:
    # The server counts us as here for a while after we last asked: a batch started meanwhile would wait for us, instead of starting
    # the project's CI job for it (backend/agent_dispatch.py)
    try:
      api.claim(busy=True)
    except ResultsError:
      pass
  return result if result is not None else 0


@click.group()
def agent():
  """Run the batches people start from QA-Board, and write their exports, on your machines."""


@agent.command()
@click.option('--repos', multiple=True, help="Repositories this agent runs code of, as host/path with wildcards: 'github.com/acme/*'. Repeat it for several. A project of another repository is refused. Needed to run batches.")
@click.option('--refs', multiple=True, help="Branches whose commits it runs, with wildcards: main, 'release/*'. Repeat it. Default: the repository's default branch.")
@click.option('--all-branches', is_flag=True, help="Run commits of any branch of the repositories. Anyone who can push a branch there then chooses what runs on this machine: only where that is already true (your CI's runners). Pull requests from forks are never fetched.")
@click.option('--projects', multiple=True, metavar='PATTERN', help="QA-Board projects it runs batches of, with wildcards: 'acme/camera/*'. Repeat it. Default: every project its token covers. Its own list: the token's is set on the server.")
@click.option('--server-batches/--commit-batches-only', default=True, show_default=True, help="Also run the batches people keep in QA-Board, or send with a batch, besides those of the commit's own batch files. A batch chooses its runner, its options and where inputs are: with them, whoever may start batches in the project chooses what runs on this machine, not only who pushes to its branches. --commit-batches-only: the commit's files alone.")
@click.option('--artifacts', type=click.Choice(['any', 'trusted', 'none']), default='any', show_default=True, help="The commit's saved artifacts (what its CI built: `qa save-artifacts`) are added to its working copy, except over files git tracks. trusted: only those sent by the project's CI (a service account) or an owner. none: never, the commit builds with agent.setup.")
@click.option('--clone-url', help="How to clone a project's repository, when its qaboard.yaml has no project.url: 'git@github.com:{path}.git'. Still checked against --repos.")
@click.option('--workdir', type=click.Path(file_okay=False, path_type=Path), default=None, help="Where it keeps its clones, the batches' working copies and their logs. Default: ~/.cache/qaboard/agent.")
@click.option('--token-file', type=click.Path(dir_okay=False, exists=True, path_type=Path), help=f"A file with the agent's token. Default: ${TOKEN_VARIABLE}.")
@click.option('--pass-env', multiple=True, help="An environment variable of the agent that batches get too (e.g. a license server's address). Repeat it. They get PATH, HOME and the locale; not the agent's token.")
@click.option('--once', is_flag=True, help="Run one batch and exit (0 if it succeeded), for agents started by a CI job.")
@click.option('--timeout', type=float, default=120, show_default=True, help="With --once: exit after this many seconds without a batch to run.")
@click.option('--interval', type=float, default=5, show_default=True, help="Seconds between two questions to the server.")
@click.option('--jobs', type=click.IntRange(1, 64), default=4, show_default=True, help="How many batches it runs at the same time: a long one, like an automated tuning, doesn't keep the others waiting. They share this machine and this account.")
@click.option('--keep-builds', type=click.IntRange(1, 1000), default=5, show_default=True, help="How many commits' working copies it keeps: each is checked out and built once (agent.setup), and shared by the batches on that commit, with their runs' files.")
@click.option('--keep-days', type=float, default=30, show_default=True, help="Days it keeps the logs and searches of batches that ended, in its work folder. 0: forever.")
@click.option('--databases', multiple=True, metavar='PATTERN', help="Folders that runs to redo may read their inputs from, besides where the commit's qaboard.yaml says the project's inputs are: '/data/shared/*'. Repeat it.")
@click.option('--run-as-command', metavar='COMMAND', help="Run each batch as who started it, with this command put before `qa batch`: 'sudo -n -E -u {user}'. {user} is their QA-Board user name, which must be an account here. The batch keeps its environment only if your command keeps it (sudo -E). Needs --run-as-users.")
@click.option('--run-as-users', multiple=True, metavar='PATTERN', help="With --run-as-command: the users batches may run as, with wildcards ('*' for any but root). Repeat it. Batches of others are refused.")
@click.option('--export-to', 'export_to', multiple=True, metavar='NAME=FOLDER', help="Also write the exports people send to this machine, from the web app's export dialog, in a new folder inside FOLDER: 'results=/data/qaboard-exports'. People see NAME. Repeat it for several. Without --repos, the agent only writes exports. The server's admins must offer team machines: 'agent' in Export destinations (Admin → Settings → Storage).")
def run(repos, refs, all_branches, projects, server_batches, artifacts, clone_url, workdir, token_file, pass_env, once, timeout, interval, jobs, keep_builds, keep_days, databases, run_as_command, run_as_users, export_to):
  """
  Ask QA-Board for the batches people start in your projects, and run them here with `qa batch`.

  The agent's token is a service account's, with the "agent" scope (a project's or a folder's Access page).
  It runs code of your repositories with what this machine reaches: start it as an account, or in a container,
  that only reaches what batches need. Docs: /docs/backend-admin/agents

  With --export-to, it also writes the exports people send to this machine from the web app: copies of runs'
  files, in a new folder inside the folder you give. The web app offers it once the server's admins add "agent" to
  its Export destinations (storage.export_destinations).
  """
  from .credentials import default_server
  from .export_agent import offered_by, parse_export_roots
  export_roots = parse_export_roots(export_to)
  if not repos and not export_roots:
    raise click.ClickException("Give the repositories it runs batches of (--repos), or folders it writes exports into (--export-to), or both.")
  token = token_file.read_text().strip() if token_file else os.environ.get(TOKEN_VARIABLE, '').strip()
  if not token:
    raise click.ClickException(f"Give the agent's token in ${TOKEN_VARIABLE}, or with --token-file.")
  if refs and all_branches:
    raise click.ClickException("--refs and --all-branches: choose one.")
  if run_as_command and ('{user}' not in run_as_command or not run_as_users):
    raise click.ClickException("--run-as-command needs {user} in it, and --run-as-users: who batches may run as ('*' for anyone but root).")
  if run_as_users and not run_as_command:
    raise click.ClickException("--run-as-users needs --run-as-command.")
  if repos and shutil.which('git') is None:
    raise click.ClickException("git isn't installed here: the agent clones your repositories with it.")
  server = os.environ.get('QABOARD_URL') or default_server()[0]
  settings = Settings(
    server=server.rstrip('/'), token=token, workdir=(workdir or Path.home() / '.cache' / 'qaboard' / 'agent').resolve(),
    repos=tuple(repos), refs=tuple(refs), all_branches=all_branches, clone_url=clone_url, pass_env=tuple(pass_env), interval=max(1.0, interval), jobs=jobs,
    run_as_command=run_as_command, run_as_users=tuple(run_as_users), databases=tuple(databases), keep_days=keep_days, keep_builds=keep_builds,
    projects=tuple(projects), server_batches=server_batches, artifacts=artifacts, export_roots=export_roots, params=not once,
  )
  settings.workdir.mkdir(parents=True, exist_ok=True)
  if not run_as_command and os.name != 'nt':
    # the batches' logs, working copies and searches are the agent's alone (other users run in them with --run-as-command)
    try:
      settings.workdir.chmod(0o700)
    except OSError:
      pass
  branches = "any branch" if all_branches else (', '.join(refs) if refs else "their default branch")
  does = [f"runs {branches} of {', '.join(repos)}"] if repos else []
  does += [f"exports to {name}={folder}" for name, folder in export_roots.items()]
  click.echo(f"Agent of {settings.server}: {', '.join(does)}. Ctrl+C stops it.", err=True)
  if export_roots and offered_by(settings.server, token) is False:
    click.secho("This QA-Board server doesn't offer exports to team machines: people can't choose this one until its admins "
                "add \"agent\" to Export destinations (Admin → Settings → Storage, storage.export_destinations).", fg='yellow', err=True)
  try:
    sys.exit(loop(settings, once=once, timeout=timeout))
  except KeyboardInterrupt:
    click.echo("Stopped.", err=True)
