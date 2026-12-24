import os
import json
import subprocess
from pathlib import Path

import click

from .compat import linux_to_windows


def git_show(format: str, reference: str | None = None) -> str:
  """
  Wrapper around git show --format={format} [reference]

  https://git-scm.com/docs/git-show
  Common options:
    %H hash, %P parent hashes
    %an author name, %ae author email, %cn/%ce for commit
    %at author date t/i/D for timestamp/iso/..
    %B %s%b suject/body
  """
  command = ["git", "show", "-s", f"--format={format}"]
  if reference:
    command.append(reference)
  p = subprocess.run(
    command,
    encoding='utf8',
    capture_output=True,
  )
  try:
    p.check_returncode()
  except Exception as e:
    if p.stdout:
      click.secho(p.stdout, fg='red', err=True)
    raise e
  return p.stdout.strip()


def files_in_git() -> set[str] | None:
  """The files under the current folder that are the commit's own: tracked, and not modified since. None if git can't say"""
  def paths(*args: str) -> set[str]:
    out = subprocess.run(["git", *args], capture_output=True, check=True).stdout
    return {os.fsdecode(path) for path in out.split(b'\0') if path}
  try:
    return paths('ls-files', '-z') - paths('diff', '--relative', '--no-renames', '--name-only', '-z', 'HEAD')
  except (OSError, subprocess.CalledProcessError): # no git, not a repository, no commit yet
    return None


def git_parents(reference: str) -> list[str]:
  # returns a list of the parent hashes
  return git_show('%P', reference).split()


def git_remotes() -> list[str]:
  # returns a list of the remote names
  p = subprocess.run(
    ["git", "remote", "show"],
    encoding='utf8',
    capture_output=True,
    check=True,
  )
  return p.stdout.strip().splitlines()


def latest_commit(reference: str) -> str:
    """Returns the latest commit on a reference (commit, tag or branch)."""
    remotes = git_remotes()
    remote = remotes[-1] if remotes else None
    if len(remotes) > 1:
      from .ui import warning
      warning(f"Several git remotes: qa uses {remote}.")

    if remote:
      p = subprocess.run(
        ["git", "ls-remote", remote, reference],
        encoding='utf8',
        capture_output=True,
      )
      lines = p.stdout.strip().splitlines()
      if lines:
        return lines[0].split()[0]

    p = subprocess.run(
        ["git", "show", "-s", f"--format=%H", reference],
        encoding='utf8',
        capture_output=True,
    )
    local_commit = p.stdout.strip()
    if local_commit:
      return local_commit
    return reference


def _safe_linux_to_windows(path: str) -> str:
  """On Windows, translate an absolute linux path in a .git pointer or commondir. Relative paths resolve as-is."""
  if os.name != 'nt' or not path.startswith(('/', '\\')):
    return path
  return linux_to_windows(path)


def git_dirs(repo_root: Path) -> tuple[Path, Path]:
  """
  Return the git directory (HEAD) and the common directory (refs/, packed-refs) of a checkout.

  They differ in a git worktree: there .git is a file pointing to <main>/.git/worktrees/<name>,
  whose "commondir" file points back to the main repository's .git, where the branches live.
  In submodules, .git is also a file, pointing to a (often relative) path under the parent's .git/modules.
  """
  git_dir = repo_root / '.git'
  if git_dir.is_file():
    pointer = git_dir.read_text(encoding='utf-8').strip()
    if pointer.startswith('gitdir:'):
      pointer = pointer[len('gitdir:'):].strip()
    pointer = _safe_linux_to_windows(pointer)
    git_dir = repo_root / pointer # stays absolute if the pointer is absolute
  # .git/worktrees/some-worktree/commondir points to the main repository's .git
  common_dir = git_dir
  commondir_path = git_dir / 'commondir'
  if commondir_path.is_file():
    common_dir = git_dir / _safe_linux_to_windows(commondir_path.read_text(encoding='utf-8').strip())
  return git_dir, common_dir


def git_head(repo_root : Path) -> tuple[str, str]:
  """Return the git ref and sha for the HEAD"""
  git_dir, common_dir = git_dirs(repo_root)
  # branch names are UTF-8, whatever the locale
  with (git_dir / 'HEAD').open(encoding='utf-8') as f:
    head_data = f.read().strip()
  if not head_data.startswith('ref: refs/heads/'):
    # detached HEAD
    return head_data, head_data
  commit_branch = head_data[16:]

  # We read the refs ourselves to avoid the overhead of calling git at import time
  for refs_dir in dict.fromkeys([git_dir, common_dir]):
    refs_head_path = refs_dir / 'refs' / 'heads' / commit_branch
    if refs_head_path.is_file():
      with refs_head_path.open(encoding='utf-8') as f:
        return commit_branch, f.read().strip()

  packed_refs_path = common_dir / 'packed-refs'
  if packed_refs_path.exists():
    with packed_refs_path.open(encoding='utf-8') as f:
      for line in f.readlines():
        if line.startswith('#'):
          continue
        try:
          hexsha, ref = line.strip().split(maxsplit=1)
          if ref == f"refs/heads/{commit_branch}":
            return commit_branch, hexsha
        except Exception:
            pass

  # Other ref storage backends (e.g. reftable), or layouts we don't know about
  p = subprocess.run(
    ["git", "rev-parse", "--verify", "--quiet", "HEAD"],
    cwd=repo_root,
    encoding='utf8',
    capture_output=True,
  )
  if p.returncode == 0 and p.stdout.strip():
    return commit_branch, p.stdout.strip()
  # e.g. a branch without commits yet
  return commit_branch, commit_branch




class GitWrapperError(ValueError, AttributeError):
  """
  Raised by the _Repo/_Commit wrappers when GitPython can't give them what they wrap.
  It's also an AttributeError so that, like before, hasattr(config.repo, ...) is False outside a git repository
  (or without GitPython), and getattr(config.repo, name, default) returns the default.
  """


# for backward compatibility only
class _Repo:
  """Lazily wraps gitpython's Repo to avoid high import times and stay backward-compatible"""
  def __init__(self, repo_root):
    self.repo = None
    self.repo_root = repo_root

  def init(self):
    try:
      import git # GitPython is not a dependency of qaboard
      self.repo = git.Repo(str(self.repo_root))
    except Exception:
      self.repo = None

  def __getattribute__(self, name):
    if name in ['repo_root']:
      return object.__getattribute__(self, name)
    if not object.__getattribute__(self, 'repo'):
      object.__getattribute__(self, 'init')()

    repo = object.__getattribute__(self, 'repo')
    if not repo:
      raise GitWrapperError(f"ERROR: Not a git repository, or GitPython is not installed: {object.__getattribute__(self, 'repo_root')}")
    return getattr(repo, name)

# for backward compatibility only
class _Commit:
  """Lazily wraps gitpython's Commit to avoid high import times and stay backward-compatible"""
  def __init__(self, repo, commit_id):
    self.commit = None
    self.repo = repo
    self.commit_id = commit_id

  def init(self):
    try:
      self.commit = self.repo.commit(self.commit_id) if self.commit_id else self.repo.head.commit
    except Exception: # not a git repository, a commit missing from the clone...
      self.commit = None

  def __getattribute__(self, name):
    if name in ['commit_id', 'repo']:
      return object.__getattribute__(self, name)
    if not object.__getattribute__(self, 'commit'):
      object.__getattribute__(self, 'init')()

    commit = object.__getattribute__(self, 'commit')
    if not commit:
      raise GitWrapperError(f"ERROR: Could not init a GitPython Commit: {object.__getattribute__(self, 'commit_id')}")
    # getattr() and not __getattribute__: GitPython reads most attributes lazily, in __getattr__
    return getattr(commit, name)


def default_branch(repo_root: Path | None, environ=os.environ) -> str | None:
  """
  The repository's default branch: the CI's, else the branch the clone's origin points to. None when nothing says.
  Projects whose qaboard.yaml doesn't set project.reference_branch use it as their reference (backend/reference_branch.py).
  """
  if environ.get('CI_DEFAULT_BRANCH'):
    return environ['CI_DEFAULT_BRANCH']
  if environ.get('GITHUB_EVENT_PATH'):
    try:
      event = json.loads(Path(environ['GITHUB_EVENT_PATH']).read_text(encoding='utf-8'))
      branch = (event.get('repository') or {}).get('default_branch')
      if isinstance(branch, str) and branch:
        return branch
    except (OSError, ValueError, AttributeError):
      pass
  if repo_root is None:
    return None
  try:
    p = subprocess.run(['git', 'symbolic-ref', '--quiet', '--short', 'refs/remotes/origin/HEAD'], cwd=repo_root,
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20)
  except (OSError, subprocess.SubprocessError):
    return None
  ref = p.stdout.decode('utf-8', errors='replace').strip() if p.returncode == 0 else ''
  return ref.split('/', 1)[1] if ref.startswith('origin/') else None


# What `input_git_state` says of an input in the repository that its commit doesn't have as it is. The server keeps
# only these (backend/backend/api/outputs.py update_run_data), the web app shows them (webapp/src/inputs/).
INPUT_GIT_STATES = ('outside', 'ignored', 'untracked', 'modified')


def input_git_state(path: Path, repo_root: Path, timeout: float = 10.0) -> str | None:
  """
  Whether a run can get its input back from its commit, for inputs whose database is relative (in the repository):
  None when it can (committed, unchanged), or when we can't tell (no git, a timeout, a missing input: qa says it).
  Else, of INPUT_GIT_STATES: 'outside' (not in the repository, e.g. `../data`), 'ignored' (.gitignore),
  'untracked' (never committed, or added but not committed), 'modified' (changed since the commit). For a folder, the
  first of these that one of its files is. QA-Board doesn't keep inputs: those runs can't be reproduced.
  """
  path, repo_root = Path(path), Path(repo_root)
  try:
    absolute, root = path.resolve(), repo_root.resolve()
  except OSError:
    return None
  if not absolute.exists():
    return None
  if not absolute.is_relative_to(root):
    return 'outside'
  try:
    status = subprocess.run(
      ['git', 'status', '--porcelain', '--ignored=matching', '--untracked-files=all', '--', str(absolute)],
      cwd=root, capture_output=True, timeout=timeout,
    )
  except (OSError, subprocess.TimeoutExpired):
    return None
  if status.returncode != 0:
    return None
  codes = {line[:2].decode(errors='replace') for line in status.stdout.splitlines() if line.strip()}
  if '!!' in codes:
    return 'ignored'
  # `A `: added to the index, not committed: the commit doesn't have it either
  if '??' in codes or any(code.startswith('A') for code in codes):
    return 'untracked'
  if codes:
    return 'modified'
  return None


def input_git_warning(state: str, input_path: Path) -> str:
  """What `qa run` says of a run whose input (in the repository) its commit doesn't have as it is"""
  why = {
    'outside': "isn't in the repository",
    'ignored': "is ignored by git (.gitignore)",
    'untracked': "isn't committed",
    'modified': "has changes that aren't committed",
  }[state]
  return (f"The input {input_path} {why}: QA-Board doesn't keep inputs, so this run can't be reproduced from its commit. "
          "Commit it, or keep your inputs in a database with an absolute path (inputs.database in qaboard.yaml).")
