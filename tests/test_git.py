"""
Tests for reading the HEAD commit, including from git worktrees.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock


def git_head(repo_root):
  # Importing qaboard reads qaboard.yaml from the current directory: import it late,
  # once the CLI tests changed directory into the sample projects
  from qaboard.git import git_head
  return git_head(repo_root)


def git(*args, cwd):
  env = {
    **os.environ,
    'GIT_AUTHOR_NAME': 'test', 'GIT_AUTHOR_EMAIL': 'test@example.com',
    'GIT_COMMITTER_NAME': 'test', 'GIT_COMMITTER_EMAIL': 'test@example.com',
  }
  return subprocess.run(['git', *args], cwd=cwd, env=env, check=True, encoding='utf8', stdout=subprocess.PIPE).stdout.strip()


@contextmanager
def windows_with_mappings(mappings):
  """Run the body as if on Windows, with these (windows_prefix, linux_prefix) path mappings."""
  from qaboard import compat
  with mock.patch('os.name', 'nt'), mock.patch.object(compat, 'mappings', tuple(mappings)):
    yield


def make_broken_checkout(root):
  """Create a checkout whose .git pointer cannot be resolved."""
  broken = root / 'broken'
  broken.mkdir(exist_ok=True)
  (broken / '.git').write_text('gitdir: /nonexistent/repo/.git/worktrees/broken\n')
  return broken


class TestPointerToWindows(unittest.TestCase):
  def test_absolute_pointer(self):
    from qaboard.git import _safe_linux_to_windows
    with windows_with_mappings(((r'\\fileserver\share', '/home'),)):
      self.assertEqual(_safe_linux_to_windows('/home/proj/.git/worktrees/x'), r'\\fileserver\share\proj\.git\worktrees\x')
    with windows_with_mappings((('C:', '/home'),)):
      self.assertEqual(_safe_linux_to_windows('/home/proj/.git'), r'C:\proj\.git')

  def test_relative_pointer(self):
    from qaboard.git import _safe_linux_to_windows
    with windows_with_mappings(((r'\\fileserver\share', '/home'),)):
      self.assertEqual(_safe_linux_to_windows('../main/.git/worktrees/x'), '../main/.git/worktrees/x')

  def test_linux(self):
    from qaboard.git import _safe_linux_to_windows
    self.assertEqual(_safe_linux_to_windows('/home/proj/.git'), '/home/proj/.git')


@unittest.skipIf(shutil.which('git') is None, "git is not installed")
class TestGitHead(unittest.TestCase):
  def setUp(self):
    self.tmp = Path(tempfile.mkdtemp())
    self.main = self.tmp / 'main'
    self.main.mkdir()
    git('init', '-q', '-b', 'master', cwd=self.main)
    git('commit', '-q', '--allow-empty', '-m', 'first', cwd=self.main)
    self.main_sha = git('rev-parse', 'HEAD', cwd=self.main)
    self.worktree = self.tmp / 'worktree'
    git('worktree', 'add', '-q', '-b', 'CIS/feature', str(self.worktree), cwd=self.main)
    git('commit', '-q', '--allow-empty', '-m', 'second', cwd=self.worktree)
    self.worktree_sha = git('rev-parse', 'HEAD', cwd=self.worktree)

  def tearDown(self):
    shutil.rmtree(self.tmp, ignore_errors=True)

  def test_main_checkout(self):
    self.assertEqual(git_head(self.main), ('master', self.main_sha))

  def test_worktree(self):
    self.assertEqual(git_head(self.worktree), ('CIS/feature', self.worktree_sha))

  def test_worktree_packed_refs(self):
    git('pack-refs', '--all', cwd=self.main)
    self.assertFalse((self.main / '.git' / 'refs' / 'heads' / 'CIS' / 'feature').exists())
    self.assertEqual(git_head(self.worktree), ('CIS/feature', self.worktree_sha))

  def test_worktree_relative_gitdir(self):
    # like `git worktree add --relative-paths`, or submodules
    dot_git = self.worktree / '.git'
    gitdir = Path(dot_git.read_text().split(':', 1)[1].strip())
    dot_git.write_text(f"gitdir: {os.path.relpath(gitdir, self.worktree)}\n")
    self.assertEqual(git_head(self.worktree), ('CIS/feature', self.worktree_sha))

  def test_worktree_detached(self):
    git('checkout', '-q', '--detach', cwd=self.worktree)
    self.assertEqual(git_head(self.worktree), ('', self.worktree_sha))

  def test_worktree_absolute_commondir(self):
    from qaboard.git import git_dirs
    commondir_path = self.main / '.git' / 'worktrees' / self.worktree.name / 'commondir'
    commondir_path.write_text(f'{self.main / ".git"}\n')
    git_dir, common_dir = git_dirs(self.worktree)
    self.assertEqual(git_dir, self.main / '.git' / 'worktrees' / self.worktree.name)
    self.assertEqual(common_dir, self.main / '.git')
    self.assertEqual(git_head(self.worktree), ('CIS/feature', self.worktree_sha))

  def test_unresolvable_pointer_raises(self):
    # config.py falls back to placeholders
    with self.assertRaises(OSError):
      git_head(make_broken_checkout(self.tmp))


@unittest.skipIf(shutil.which('git') is None, "git is not installed")
class TestReferences(unittest.TestCase):
  """The commit `qa check-bit-accuracy --reference` compares with, and its folder"""
  def setUp(self):
    self.tmp = Path(tempfile.mkdtemp())
    self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
    self.remote, self.clone = self.tmp / 'remote', self.tmp / 'clone'
    self.remote.mkdir()
    git('init', '-q', '-b', 'main', cwd=self.remote)
    self.released = self.commit('released')
    git('tag', '-a', 'v1.0', '-m', 'release', cwd=self.remote)
    git('tag', 'light', cwd=self.remote)
    # sorted before main: `git ls-remote origin main` lists it first
    git('checkout', '-q', '-b', 'feature/main', cwd=self.remote)
    self.feature = self.commit('feature')
    git('checkout', '-q', 'main', cwd=self.remote)
    git('clone', '-q', str(self.remote), str(self.clone), cwd=self.tmp)
    self.main = self.commit('pushed since the clone was made')
    git('tag', '-a', 'v2.0', '-m', 'release', cwd=self.remote)
    previous = os.getcwd()
    self.addCleanup(os.chdir, previous)
    os.chdir(self.clone)

  def commit(self, message):
    git('commit', '-q', '--allow-empty', '-m', message, cwd=self.remote)
    return git('rev-parse', 'HEAD', cwd=self.remote)

  def test_latest_commit(self):
    from qaboard.git import latest_commit
    self.assertEqual(latest_commit('main'), self.main)
    self.assertEqual(latest_commit('origin/main'), self.main)
    self.assertEqual(latest_commit('feature/main'), self.feature)
    # the commit of annotated tags, not the tag's object, also when the clone doesn't have the tag
    self.assertEqual([latest_commit(tag) for tag in ('v1.0', 'light', 'v2.0')], [self.released, self.released, self.main])
    self.assertEqual(latest_commit(self.released), self.released)
    self.assertEqual(latest_commit(self.released[:8]), self.released)
    self.assertEqual(latest_commit('no-such-ref'), 'no-such-ref')

  def test_a_branch_wins_over_a_tag_with_its_name(self):
    from qaboard.git import latest_commit
    git('tag', '-a', 'main', '-m', 'odd', self.released, cwd=self.remote)
    self.assertEqual(latest_commit('main'), self.main)

  def test_other_remotes(self):
    from qaboard.git import latest_commit
    git('remote', 'add', 'upstream', str(self.remote), cwd=self.clone)
    git('remote', 'set-url', 'origin', str(self.tmp / 'gone'), cwd=self.clone)
    self.assertEqual(latest_commit('upstream/main'), self.main)

  def test_without_the_remote(self):
    """Offline: what the last fetch brought, and we say so"""
    from qaboard.git import latest_commit
    git('remote', 'set-url', 'origin', str(self.tmp / 'gone'), cwd=self.clone)
    with mock.patch('qaboard.ui.warning') as warning:
      self.assertEqual(latest_commit('main'), self.released)
    self.assertIn('last `git fetch`', warning.call_args.args[0])
    self.assertEqual(latest_commit('v1.0'), self.released)
    # a branch the clone doesn't have, like in CI jobs: its name is all we know, and we don't say it's a commit
    with mock.patch('qaboard.ui.warning') as warning:
      self.assertEqual(latest_commit('release/2'), 'release/2')
    self.assertIn('Could not ask the git remote origin for release/2', warning.call_args.args[0])

  def on_a_branch(self, clone=None):
    """A commit on a branch that started from main's commit when the clone was made, before main moved"""
    clone = clone or self.clone
    git('checkout', '-q', '-b', 'mine', cwd=clone)
    git('commit', '-q', '--allow-empty', '-m', 'mine', cwd=clone)
    return git('rev-parse', 'HEAD', cwd=clone)

  def references(self, commit, reference='main', compare_with='merge-base', branch='mine', is_ci=True, **env):
    """What `qa check-bit-accuracy` compares with"""
    from qaboard.bit_accuracy import find_reference_commits
    with mock.patch.dict(os.environ, env), mock.patch('qaboard.git_hosts.git_host', return_value=self.host), mock.patch('qaboard.ui.warning') as self.warning:
      return find_reference_commits(reference, compare_with, commit, branch, is_ci)

  host = None

  def test_the_reference_doesnt_move_with_the_branch(self):
    mine = self.on_a_branch()
    self.assertEqual(self.references(mine), [self.released])
    self.assertEqual(self.references(mine, reference='origin/main'), [self.released])
    self.assertEqual(self.references(mine, compare_with='latest'), [self.main])
    # tags and commits are what they say
    self.assertEqual(self.references(mine, reference='v2.0'), [self.main])
    self.assertEqual(self.references(mine, reference=self.main), [self.main])
    self.assertFalse(self.warning.called)

  def test_after_merging_the_branch_in_ours(self):
    """With the clone's `origin/main` alone, the merge base would be an older commit"""
    self.on_a_branch()
    git('pull', '-q', '--no-rebase', '--no-edit', str(self.remote), 'main', cwd=self.clone)
    merged = git('rev-parse', 'HEAD', cwd=self.clone)
    newer = self.commit('main moves again')
    self.assertEqual(self.references(merged), [self.main])
    self.assertEqual(self.references(merged, compare_with='latest'), [newer])

  def test_commits_already_in_the_branch(self):
    git('pull', '-q', cwd=self.clone)
    # its CI's runs are its own: always the same. On someone's computer, their runs are compared with the CI's
    self.assertEqual(self.references(self.main, branch='release'), [self.released])
    self.assertEqual(self.references(self.main, branch='main', is_ci=False), [self.main])
    # the CI of the reference branch
    self.assertEqual(self.references(self.main, branch='main'), [self.released])

  def test_offline(self):
    mine = self.on_a_branch()
    git('remote', 'set-url', 'origin', str(self.tmp / 'gone'), cwd=self.clone)
    self.assertEqual(self.references(mine), [self.released])

  def test_shallow_clones(self):
    """Most CIs': the git host says where we started from, else we say that it's the latest commit"""
    git('checkout', '-q', '-b', 'mine', self.released, cwd=self.remote)
    mine = self.commit('mine')
    git('checkout', '-q', 'main', cwd=self.remote)
    shallow = self.tmp / 'shallow'
    git('clone', '-q', '--depth', '1', '-b', 'mine', self.remote.as_uri(), str(shallow), cwd=self.tmp)
    os.chdir(shallow)
    self.assertEqual(self.references(mine), [self.main])
    self.assertIn("can't tell where", self.warning.call_args.args[0])
    self.host = mock.Mock(token='token')
    self.host.merge_base.return_value = self.released
    self.assertEqual(self.references(mine), [self.released])
    self.host.merge_base.assert_called_once_with(mine, self.main)
    self.host.merge_base.side_effect = OSError('no network')
    self.assertEqual(self.references(mine), [self.main])
    # GitLab's merge requests tell their jobs
    gitlab = {'CI_MERGE_REQUEST_DIFF_BASE_SHA': self.released}
    self.assertEqual(self.references(mine, **gitlab, CI_MERGE_REQUEST_TARGET_BRANCH_NAME='main'), [self.released])
    self.assertEqual(self.references(mine, **gitlab, CI_MERGE_REQUEST_TARGET_BRANCH_NAME='release'), [self.main])
    self.assertEqual(self.references(mine, compare_with='latest'), [self.main])
    self.assertFalse(self.warning.called)

  def test_folder_of_a_tag(self):
    from qaboard.conventions import get_commit_dirs, commit_dir_name
    for reference in ('v1.0', 'light', self.released[:8], self.released):
      self.assertEqual(get_commit_dirs(reference, self.clone), commit_dir_name(self.released), reference)


class FakeGitPython:
  """Stands for GitPython (not a dependency): Repo(path) only works in /repo, and commits read their message lazily."""
  class Commit:
    def __init__(self, hexsha):
      self.hexsha = hexsha
    def __getattr__(self, name): # like GitPython's LazyMixin
      if name in ('message', 'committer'):
        return f'{name} of {self.hexsha}'
      raise AttributeError(name)

  class Repo:
    def __init__(self, path):
      if path != '/repo':
        raise Exception(f'InvalidGitRepositoryError: {path}')
      self.head = mock.Mock(commit=FakeGitPython.Commit('head-sha'))
    def commit(self, rev):
      if rev == 'missing':
        raise ValueError(f'BadName: {rev}')
      return FakeGitPython.Commit(rev)


class TestGitPythonWrappers(unittest.TestCase):
  """config.repo and config.commit, kept for backward compatibility"""
  def wrappers(self, repo_root, commit_id):
    from qaboard.git import _Repo, _Commit
    repo = _Repo(repo_root)
    return repo, _Commit(repo, commit_id)

  def test_wraps_the_commit_id(self):
    with mock.patch.dict('sys.modules', {'git': FakeGitPython}):
      repo, commit = self.wrappers('/repo', 'abc123')
      self.assertEqual(commit.hexsha, 'abc123')
      self.assertEqual(commit.message, 'message of abc123')
      self.assertEqual(repo.head.commit.hexsha, 'head-sha')
      # GitPython's own missing attributes
      self.assertFalse(hasattr(commit, 'not_an_attribute'))
      self.assertFalse(hasattr(repo, 'not_an_attribute'))

  def test_without_commit_id_wraps_the_head(self):
    with mock.patch.dict('sys.modules', {'git': FakeGitPython}):
      _, commit = self.wrappers('/repo', None)
      self.assertEqual(commit.hexsha, 'head-sha')

  def test_errors(self):
    from qaboard.git import GitWrapperError
    cases = {
      'not a repository': ('/not-a-repo', 'abc123', FakeGitPython),
      'missing commit': ('/repo', 'missing', FakeGitPython),
      'no GitPython': ('/repo', 'abc123', None), # import git raises ImportError
    }
    for case, (repo_root, commit_id, git_module) in cases.items():
      with self.subTest(case), mock.patch.dict('sys.modules', {'git': git_module}):
        repo, commit = self.wrappers(repo_root, commit_id)
        with self.assertRaises(ValueError) as e:
          commit.hexsha
        self.assertIsInstance(e.exception, GitWrapperError)
        self.assertIn(commit_id, str(e.exception))
        # Like before, the wrappers have no attributes when GitPython can't help
        self.assertFalse(hasattr(commit, 'hexsha'))
        self.assertEqual(getattr(commit, 'hexsha', 'default'), 'default')
        if case != 'missing commit':
          with self.assertRaisesRegex(ValueError, repo_root):
            repo.head
          self.assertFalse(hasattr(repo, 'head'))
        # their own attributes still work
        self.assertEqual(repo.repo_root, repo_root)
        self.assertEqual(commit.commit_id, commit_id)


if __name__ == '__main__':
  unittest.main()


class TestInputGitState(unittest.TestCase):
  """Whether a run's commit has its input as it is, for inputs in the repository (a relative database)"""
  def setUp(self):
    self.tmp = Path(tempfile.mkdtemp())
    self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
    self.repo = self.tmp / 'repo'
    data = self.repo / 'data'
    data.mkdir(parents=True)
    git('init', '-q', cwd=self.repo)
    (data / 'committed.png').write_bytes(b'a')
    (data / 'changed.png').write_bytes(b'a')
    (self.repo / '.gitignore').write_text('*.raw\n')
    git('add', '.', cwd=self.repo)
    git('commit', '-q', '-m', 'inputs', cwd=self.repo)
    (data / 'changed.png').write_bytes(b'b')
    (data / 'new.png').write_bytes(b'a')
    (data / 'staged.png').write_bytes(b'a')
    git('add', 'data/staged.png', cwd=self.repo)
    (data / 'big.raw').write_bytes(b'a')
    (self.tmp / 'elsewhere.png').write_bytes(b'a')

  def state(self, path):
    from qaboard.git import input_git_state
    return input_git_state(self.repo / path, self.repo)

  def test_files(self):
    self.assertIsNone(self.state('data/committed.png'))
    self.assertEqual(self.state('data/changed.png'), 'modified')
    self.assertEqual(self.state('data/new.png'), 'untracked')
    # added, not committed: the commit doesn't have it
    self.assertEqual(self.state('data/staged.png'), 'untracked')
    self.assertEqual(self.state('data/big.raw'), 'ignored')
    self.assertEqual(self.state('../elsewhere.png'), 'outside')
    # qa says missing inputs elsewhere
    self.assertIsNone(self.state('data/missing.png'))

  def test_folders_are_their_worst_file(self):
    self.assertEqual(self.state('data'), 'ignored')
    (self.repo / 'data' / 'big.raw').unlink()
    self.assertEqual(self.state('data'), 'untracked')

  def test_not_a_repository(self):
    from qaboard.git import input_git_state
    self.assertIsNone(input_git_state(self.tmp / 'elsewhere.png', self.tmp))

  def test_the_warning_says_what_to_do(self):
    from qaboard.git import input_git_warning, INPUT_GIT_STATES
    for state in INPUT_GIT_STATES:
      self.assertIn("can't be reproduced from its commit", input_git_warning(state, Path('data/a.png')))
