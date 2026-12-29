import os
import re
import json
import subprocess
from pathlib import Path
from typing import NamedTuple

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


def git_remotes(repo_root: Path | None = None) -> list[str]:
  # returns a list of the remote names
  p = subprocess.run(
    ["git", "remote", "show"],
    cwd=repo_root,
    encoding='utf8',
    capture_output=True,
    check=True,
  )
  return p.stdout.strip().splitlines()


def _commit_of(revision: str) -> str | None:
  """The commit of a revision this clone has: a tag's commit, not the tag's own object"""
  if revision.startswith('-'):
    return None
  p = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}"], encoding='utf8', capture_output=True)
  return p.stdout.strip() or None if p.returncode == 0 else None


class Reference(NamedTuple):
  """What a branch, tag or commit is now (find_reference)"""
  commit: str
  # for branches of a git remote: the remote and the branch's name there. None for tags, commits, local branches...
  remote: str | None = None
  branch: str | None = None


def find_reference(reference: str) -> Reference:
    """
    The latest commit of a branch, tag or commit, as the git remote knows it now: the clone's `origin/main` is from its
    last fetch, and CI clones often don't have the other branches nor the tags. The reference itself if nobody knows it.
    `origin/main` is the branch `main` of the remote `origin`. When a branch and a tag have the same name: the branch.
    """
    if re.fullmatch(r'[0-9a-f]{40}', reference):
      return Reference(reference)
    remotes = git_remotes()
    prefix, _, rest = reference.partition('/')
    if rest and prefix in remotes:
      remote, name = prefix, rest
    else:
      remote, name = ('origin' if 'origin' in remotes else remotes[-1] if remotes else None), reference
      if remote and len(remotes) > 1:
        from .ui import warning
        warning(f"Several git remotes: qa uses {remote}.")

    if remote:
      refs = [f"refs/heads/{name}", f"refs/tags/{name}^{{}}", f"refs/tags/{name}"]
      p = subprocess.run(["git", "ls-remote", remote, *refs], encoding='utf8', capture_output=True)
      if p.returncode == 0:
        found = {ref: hexsha for hexsha, _, ref in (line.partition('\t') for line in p.stdout.splitlines())}
        if refs[0] in found:
          return Reference(found[refs[0]], remote, name)
        # `^{}`: the commit of an annotated tag
        for ref in refs[1:]:
          if ref in found:
            return Reference(found[ref])
      else:
        known = _commit_of(f"refs/remotes/{remote}/{name}")
        if known:
          from .ui import warning
          warning(f"Could not ask the git remote {remote} for {name}: qa uses its commit from your last `git fetch`, {known[:8]}.")
          return Reference(known, remote, name)
        if not _commit_of(name) and not _commit_of(reference):
          # (without git's words: they can have the remote's address)
          from .ui import warning
          warning(f"Could not ask the git remote {remote} for {name}: qa compares with what QA-Board has last on it.",
                  hint=f"`git ls-remote {remote}` says why. In a CI job, git may need your git host's CA: GIT_SSL_CAINFO")
    # a short id, a branch that wasn't pushed, HEAD~2...
    return Reference(_commit_of(name) or _commit_of(reference) or reference)


def latest_commit(reference: str) -> str:
    """The latest commit of a branch, tag or commit, as the git remote knows it now (find_reference)"""
    return find_reference(reference).commit


def is_shallow() -> bool:
  """Whether the clone misses the history before some commits, like most CIs': git can't tell what is an ancestor of what"""
  p = subprocess.run(["git", "rev-parse", "--git-path", "shallow"], encoding='utf8', capture_output=True)
  return p.returncode == 0 and Path(p.stdout.strip()).exists()


def merge_base(commit: str, reference: Reference) -> str | None:
  """
  The commit where `commit` left a branch: the latest commit both have. None when this clone can't tell: it's shallow, or
  misses commits it can't fetch. Only fetches the branch's new commits, like `git fetch` does.
  """
  if is_shallow() or not _commit_of(commit):
    return None
  if not _commit_of(reference.commit):
    if not reference.remote:
      return None
    # an older `origin/main` would give an older commit, after a merge of main in our branch
    subprocess.run(["git", "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", reference.remote, f"refs/heads/{reference.branch}"], capture_output=True)
    if not _commit_of(reference.commit):
      return None
  p = subprocess.run(["git", "merge-base", commit, reference.commit], encoding='utf8', capture_output=True)
  return p.stdout.strip() or None if p.returncode == 0 else None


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
  """The (branch, commit) of the HEAD. The branch is '' when the HEAD is detached, like in most CI checkouts"""
  git_dir, common_dir = git_dirs(repo_root)
  # branch names are UTF-8, whatever the locale
  with (git_dir / 'HEAD').open(encoding='utf-8') as f:
    head_data = f.read().strip()
  if not head_data.startswith('ref: refs/heads/'):
    return '', head_data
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
