"""
Tests for qaboard.config
https://docs.python.org/3/library/unittest.html
"""
import ast
import dataclasses
import io
import json
import os
import sys
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from contextlib import redirect_stderr
from importlib import import_module

import click

from tests.sample_project import root_repo
from tests.test_git import make_broken_checkout, git


class TestFindConfigs(unittest.TestCase):
  """Tests for find_configs' handling of symlinked project paths."""

  def setUp(self):
    # tmp/real contains a root qaboard.yaml, and tmp/link is a symlink to tmp/real.
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.tmp = Path(tmp.name)
    real = self.tmp / 'real'
    real.mkdir()
    (real / 'qaboard.yaml').write_text('root: true' + os.linesep)
    self.link = self.tmp / 'link'
    self.link.symlink_to(real, target_is_directory=True)
    # Lazy import: qaboard.config caches module-level state from the cwd at first import,
    # and test_cli relies on importing it first, after chdir'ing into the sample project.
    from qaboard.config import find_configs
    self.find_configs = find_configs

  def test_preserves_symlink_spelling(self):
    # abspath keeps the path spelling, unlike resolve() which dereferences mapped drives on Windows.
    results = self.find_configs(Path(str(self.link)))
    self.assertTrue(results, "find_configs should find the root qaboard.yaml")
    configs = [config for config, _ in results]
    paths = [path for _, path in results]
    self.assertEqual(paths[0].parent, self.link)
    self.assertIs(configs[0].get('root'), True)

  def test_from_symlinked_cwd(self):
    # On POSIX getcwd() (inside abspath) already resolves the cwd, so this is only meaningful on Windows.
    original_cwd = os.getcwd()
    self.addCleanup(os.chdir, original_cwd)
    os.chdir(self.link)
    results = self.find_configs(Path())
    self.assertTrue(results, "find_configs should find the root qaboard.yaml from a symlinked cwd")
    configs = [config for config, _ in results]
    self.assertIs(configs[0].get('root'), True)


class TestStorageRoots(unittest.TestCase):
  def setUp(self):
    # Lazy import, see TestFindConfigs
    from qaboard.config import storage_roots
    self.storage_roots = storage_roots
    self.config = {"storage": {"outputs": "/algo/outputs/{user}", "artifacts": "/algo/artifacts/{project}"}}
    previous = os.environ.pop('QA_STORAGE', None)
    if previous is not None:
      self.addCleanup(os.environ.__setitem__, 'QA_STORAGE', previous)

  def test_user_name(self):
    # The server uses it to know the folders of restricted projects, with any user
    outputs, artifacts, _ = self.storage_roots(self.config, Path('group/repo'), Path('.'), user_name='{user}')
    self.assertEqual(outputs, Path('/algo/outputs/{user}'))
    self.assertEqual(artifacts, Path('/algo/artifacts/group/repo'))
    outputs, _, _ = self.storage_roots(self.config, Path('group/repo'), Path('.'), user_name='alice')
    self.assertEqual(outputs, Path('/algo/outputs/alice'))

  def test_current_user(self):
    from qaboard.config import user
    outputs, _, _ = self.storage_roots(self.config, Path('group/repo'), Path('.'))
    self.assertEqual(outputs, Path(f'/algo/outputs/{user}'))


class TestGitHeadFallback(unittest.TestCase):
  def test_unresolvable_head_warns_and_uses_placeholders(self):
    from qaboard.config import _git_head_or_placeholder, user, Project
    with tempfile.TemporaryDirectory() as tmp:
      project = Project(repo_root=make_broken_checkout(Path(tmp)), is_in_git_repo=True)
      self.assertEqual(_git_head_or_placeholder(project), (f'<local:{user}>', f'<local:{user}>'))
    self.assertIn('Could not read the git HEAD', project.config_warnings[0][0])


class TestStorageNeededBy(unittest.TestCase):
  def test_commands(self):
    from qaboard.config import storage_needed_by
    # Local runs save their results in output/
    for command in ('run', 'batch', 'get', 'postprocess', 'check-bit-accuracy-manifest', None):
      self.assertIsNone(storage_needed_by(command, share=False, is_ci=False), command)
    for command in ('run', 'batch', 'get'):
      self.assertIn('`qa` saves results there', storage_needed_by(command, share=True, is_ci=False))
      self.assertIn('CI', storage_needed_by(command, share=False, is_ci=True))
    for command in ('save-artifacts', 'check-bit-accuracy', 'optimize'):
      self.assertIn(f'`qa {command}`', storage_needed_by(command, share=False, is_ci=False))
    for command in ('auth', 'init'):
      self.assertIsNone(storage_needed_by(command, share=True, is_ci=True), command)


class TestMissingStorage(unittest.TestCase):
  """
  A project from `qa init` that uses a shared storage, which can't be created (e.g. /mnt/qaboard isn't mounted):
  local runs work, and only the commands that use the storage stop.
  """
  @classmethod
  def setUpClass(cls):
    qa = Path(sys.executable).parent / 'qa'
    if not qa.exists():
      raise unittest.SkipTest('needs the qa executable')
    cls.qa_executable = qa
    tmp = tempfile.TemporaryDirectory()
    cls.addClassCleanup(tmp.cleanup)
    cls.tmp = Path(tmp.name)
    cls.project = cls.tmp / 'project'
    cls.project.mkdir()
    # shared results are saved in the commit's folder
    git('init', '-q', cwd=cls.project)
    git('-c', 'commit.gpgsign=false', 'commit', '-q', '--allow-empty', '-m', 'first commit', cwd=cls.project)
    init = cls.qa('init')
    assert init.returncode == 0, init.stderr
    # Even root can't create a folder in a file
    (cls.tmp / 'a-file').write_text('')
    cls.storage = cls.tmp / 'a-file' / 'qaboard'
    config = cls.project / 'qaboard.yaml'
    config.write_text(f'{config.read_text()}\nstorage:\n  linux: {cls.storage}\n')
    cls.input = cls.tmp / 'input.txt'
    cls.input.write_text('hello')

  @classmethod
  def qa(cls, *args, **environ):
    """Runs `qa` in the project, outside CI and without our settings, or the site's"""
    env = {k: v for k, v in os.environ.items() if (k == 'QABOARD_IGNORE_SITE' or not k.startswith(('QA_', 'QABOARD_'))) and k not in ('CI', 'GIT_COMMIT')}
    env.update({
      'QA_NO_CHECK_FOR_UPDATES': 'true', 'QA_OFFLINE': 'true',
      'QABOARD_URL': 'http://localhost:5151', 'QABOARD_SITE_CONFIG': '',
      **environ,
    })
    return subprocess.run([str(cls.qa_executable), *args], cwd=cls.project, env=env, capture_output=True, encoding='utf-8')

  def test_local_run_warns_once(self):
    out = self.qa('run', '--input', str(self.input), 'echo hi')
    self.assertEqual(out.returncode, 0, out.stderr)
    # in a real process too, the last line of stdout is the metrics, as JSON
    self.assertIs(json.loads(out.stdout.splitlines()[-1])['is_failed'], False, out.stdout)
    self.assertTrue((self.project / 'output').is_dir())
    # the outputs and artifacts are both saved in the storage: one warning for both
    self.assertEqual(out.stderr.count('storage path does not exist'), 1, out.stderr)
    self.assertIn('warning:', out.stderr)
    self.assertNotIn('error:', out.stderr)

  def test_runs_started_by_batch_dont_warn_again(self):
    out = self.qa('get', 'commit_id', QA_BATCH='true')
    self.assertEqual(out.returncode, 0, out.stderr)
    self.assertNotIn('storage path', out.stderr)

  def test_commands_that_need_the_storage(self):
    for args, environ, reason in [
      (['run', '--input', str(self.input), 'echo hi'], {'CI': 'true'}, 'In CI'),
      (['save-artifacts'], {}, '`qa save-artifacts`'),
    ]:
      with self.subTest(args=args, environ=environ):
        out = self.qa(*args, **environ)
        self.assertEqual(out.returncode, 1, out.stderr)
        # in CI, the diagnostics are colored: CI logs are read in web pages that render colors
        if 'CI' in environ:
          self.assertIn('\x1b[', out.stderr)
        self.assertIn(f'error: The storage path does not exist, and qa could not create it: "{self.storage}"', click.unstyle(out.stderr))
        self.assertIn(reason, out.stderr)
        self.assertIn('QA_STORAGE', out.stderr)
        self.assertNotIn('is_failed', out.stdout)

  def test_valid_storage(self):
    # As before: `qa` creates the storage, and shared runs save their results there
    storage = self.tmp / 'storage'
    # with a server, qa shares: it doesn't answer here, the run goes on
    out = self.qa('run', '--input', str(self.input), 'echo hi', QA_STORAGE=str(storage), QABOARD_URL='http://127.0.0.1:9', QA_OFFLINE='false')
    self.assertEqual(out.returncode, 0, out.stderr)
    self.assertIn(f'Created: {storage}', out.stderr)
    self.assertNotIn('storage path', out.stderr)
    self.assertTrue(list(storage.rglob('metrics.json')))



class TestReadingTheConfiguration(unittest.TestCase):
  """Reading qaboard.yaml prints nothing and creates nothing: `qa` does it, for the commands that use the project"""
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.tmp = Path(tmp.name).resolve()
    self.storage = self.tmp / 'storage'
    self.project = self.write('project/qaboard.yaml', f"project: {{name: group/repo, url: u}}\nstorage: {self.storage}\n").parent
    git('init', '-q', cwd=self.project)
    git('-c', 'commit.gpgsign=false', 'commit', '-q', '--allow-empty', '-m', 'first commit', cwd=self.project)

  def write(self, path, content) -> Path:
    path = self.tmp / path
    path.parent.mkdir(exist_ok=True)
    path.write_text(content)
    return path

  def python(self, *args, cwd=None, **environ):
    """Outside CI and without our settings, or the site's"""
    env = {k: v for k, v in os.environ.items() if (k == 'QABOARD_IGNORE_SITE' or not k.startswith(('QA_', 'QABOARD_'))) and k not in ('CI', 'GIT_COMMIT')}
    env.update({'QA_NO_CHECK_FOR_UPDATES': 'true', 'QABOARD_URL': 'http://127.0.0.1:9', 'QABOARD_SITE_CONFIG': '', 'PYTHONPATH': str(root_repo), **environ})
    return subprocess.run([sys.executable, *args], cwd=cwd or self.project, env=env, capture_output=True, encoding='utf-8')

  def qa(self, *args, cwd=None, **environ):
    return self.python('-m', 'qaboard', *args, cwd=cwd, **environ)

  def test_import(self):
    self.write('project/qaboard.yaml', f"project: {{name: group/repo, url: u}}\nstorage: {self.storage}\noutputs: {{metrics: missing.yaml}}\n")
    out = self.python('-c', 'from qaboard.config import outputs_commit; print(outputs_commit)')
    self.assertEqual((out.returncode, out.stderr), (0, ''))
    self.assertTrue(out.stdout.startswith(str(self.storage)), out.stdout)
    self.assertFalse(self.storage.exists())

  def test_the_commit_has_the_date_git_gives_it(self):
    git('-c', 'commit.gpgsign=false', 'commit', '-q', '--allow-empty', '--date', '2024-02-03T04:05:06+00:00', '-m', 'an old commit', cwd=self.project)
    read = ('-c', 'from qaboard.config import commit_authored_datetime as date; print(date)')
    self.assertRegex(self.python(*read).stdout, '^2024-02-03T04:05:06')
    # what the CI says first
    self.assertEqual(self.python(*read, GIT_AUTHORED_DATETIME='2023-01-01T00:00:00Z').stdout.strip(), '2023-01-01T00:00:00Z')
    # a commit that a shallow clone doesn't have: a date all the same
    self.assertRegex(self.python(*read, GIT_COMMIT='c' * 40).stdout, r'^20\d\d-')

  def test_commands_that_dont_use_the_project_create_nothing(self):
    for args in (['--help'], ['batch', '--help'], ['--version'], ['version'], ['doctor'], ['init'], ['auth', 'status']):
      with self.subTest(args=args):
        self.qa(*args, QA_OFFLINE='true')
        self.assertFalse(self.storage.exists())

  def test_commands_that_dont_use_the_project_dont_read_it(self):
    self.write('project/qaboard.yaml', "project: [\n")
    for args in (['--help'], ['batch', '--help'], ['doctor', '--help'], ['--version'], ['version'], ['completion', 'bash'], ['project', 'create', '--help'], ['sync', '.']):
      with self.subTest(args=args):
        out = self.qa(*args)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn('YAML', out.stderr)
    code = '''
import sys
from importlib import import_module
qa, config = import_module('qaboard.qa'), import_module('qaboard.config')
sys.argv = ['qa', *sys.argv[1:]]
try:
  qa.main()
except SystemExit as e:
  print('exit code', e.code, file=sys.stderr)
print('read' if config._current else 'not read', file=sys.stderr)
'''
    for args in (['--help'], ['version'], ['auth', 'status'], ['runs', '--help'], ['agent', '--help'], ['sync', '.']):
      with self.subTest(args=args):
        self.assertTrue(self.python('-c', code, *args).stderr.endswith('\nnot read\n'))
    # the others say what's wrong, without a traceback, and `qa doctor` too
    for args in (['run', '-i', 'a.jpg'], ['batch', 'x'], ['sync', '--input', 'a.jpg']):
      with self.subTest(args=args):
        out = self.qa(*args)
        self.assertEqual(out.returncode, 1)
        self.assertRegex(out.stderr, 'error: .*qaboard.yaml is not valid YAML')
        self.assertNotIn('Traceback', out.stderr)
    self.assertIn('not valid YAML', self.qa('doctor').stdout)

  def test_sync_input_uses_the_project(self):
    self.write('project/qaboard.yaml', "project: {name: group/repo, url: u}\nstorage: upload\ninputs: {database: .}\n")
    out = self.qa('--offline', 'sync', '--input', 'a.jpg')
    self.assertIn(f"The input a.jpg doesn't exist: no {self.project / 'a.jpg'}", out.stderr)

  def test_invalid_defaults_from_the_environment(self):
    for args, returncode in ((['batch', 'x'], 2), (['batch', 'x', '--local-concurrency', '2'], None), (['doctor'], None), (['version'], 0)):
      with self.subTest(args=args):
        out = self.qa('--offline', *args, QA_BATCH_CONCURRENCY='many')
        self.assertEqual("'many' is not a valid integer" in out.stderr, returncode == 2, out.stderr)
        self.assertNotIn('Traceback', out.stderr)

  def test_upload_without_the_storage(self):
    # `qa` created the storage's folder: the next `qa upload` then took it for the storage the server reads
    file = self.write('results.txt', 'hello')
    for _ in range(2):
      out = self.qa('--dryrun', 'upload', str(file))
      self.assertEqual(out.returncode, 0, out.stderr)
      self.assertIn("the shared storage isn't here", out.stderr)
      self.assertIn('files: sent to http://127.0.0.1:9', out.stdout)
      self.assertFalse(self.storage.exists())

  def test_refuses_to_run(self):
    self.write('project/sub/qaboard.yaml', "project: {name: other}\n")
    out = self.qa('--offline', 'get', 'commit_id', cwd=self.project / 'sub')
    self.assertEqual((out.returncode, out.stdout), (1, ''), out.stderr)
    self.assertIn('changes project.name', out.stderr)
    # a warning doesn't change it
    self.write('project/sub/qaboard.yaml', "project: {name: other}\noutputs: {metrics: missing.yaml}\n")
    out = self.qa('--offline', 'get', 'commit_id', cwd=self.project / 'sub')
    self.assertEqual((out.returncode, out.stdout), (1, ''), out.stderr)
    self.assertIn("The metrics file missing.yaml doesn't exist", out.stderr)
    out = self.qa('--offline', 'get', 'commit_id', cwd=self.tmp)
    self.assertEqual((out.returncode, out.stdout), (1, ''), out.stderr)
    self.assertIn('No qaboard.yaml in', out.stderr)

  def test_storage_with_an_unknown_variable(self):
    out = self.qa('--offline', 'get', 'commit_id', QA_STORAGE='/mnt/{nope}')
    self.assertEqual(out.returncode, 0, out.stderr)
    self.assertIn('unknown variable: {nope}', out.stderr)


class TestNames(unittest.TestCase):
  """
  `from qaboard.config import commit_id` gives a field of the current project (config.__getattr__): type checkers don't
  see that a name doesn't exist, so we check here all those the package and the backend import.
  """
  def test_imported_names_exist(self):
    config = import_module('qaboard.config')
    known = {f.name for f in dataclasses.fields(config.Project)} | set(vars(config))
    found = 0
    for path in sorted([*(root_repo / 'qaboard').rglob('*.py'), *(root_repo / 'backend' / 'backend').rglob('*.py')]):
      package = path.parent.relative_to(root_repo).parts
      for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
        if isinstance(node, ast.ImportFrom):
          base = package[:len(package) - node.level + 1] if node.level else ()
          if '.'.join([*base, *([node.module] if node.module else [])]) == 'qaboard.config':
            for alias in node.names:
              found += 1
              self.assertIn(alias.name, known, f"{path}:{node.lineno}: qaboard.config has no {alias.name}")
    self.assertGreater(found, 50)

  def test_project_is_imported_in_functions(self):
    """At the top of a module, `from .config import commit_id` reads the project when it's imported, and keeps those values for good"""
    # deprecated or run alone: docs/todo/cli-sdk.md
    exceptions = {'gitlab.py', 'idb.py', 'qa_aggregate.py', 'runners/celery_app.py'}
    project_fields = {f.name for f in dataclasses.fields(import_module('qaboard.config').Project)}
    def imports(node):
      for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.ImportFrom):
          yield child
        elif not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
          yield from imports(child)
    for path in sorted((root_repo / 'qaboard').rglob('*.py')):
      name = path.relative_to(root_repo / 'qaboard').as_posix()
      if name in exceptions:
        continue
      for node in imports(ast.parse(path.read_text(encoding='utf-8'))):
        if node.module in ('config', 'qaboard.config'):
          self.assertFalse({a.name for a in node.names} & project_fields, f"{name}:{node.lineno}: import these in the functions that use them")

  def test_names(self):
    config = import_module('qaboard.config')
    with mock.patch.object(config, '_current', None), mock.patch.object(config, 'load_project', return_value=config.Project(commit_id='abc')) as load:
      # what Python asks for doesn't read the project
      self.assertFalse(hasattr(config, '__path__') or hasattr(config, 'nope'))
      load.assert_not_called()
      from qaboard.config import commit_id
      self.assertEqual((commit_id, config.commit_id), ('abc', 'abc'))
      load.assert_called_once()
      with mock.patch('qaboard.config.commit_id', 'patched'):
        self.assertEqual(config.commit_id, 'patched')
      self.assertEqual(config.commit_id, 'abc')


class TestStorageHelp(unittest.TestCase):
  """Sites say how to get storage for new projects (QABOARD_STORAGE_HELP), instead of a hardcoded internal URL"""
  def messages(self, env):
    config = import_module('qaboard.config') # qaboard.config is also the configuration (qaboard/__init__.py)
    with mock.patch.dict(os.environ, env), \
         mock.patch.object(config, '_current', config.Project(missing_storage=[Path('/algo/new-project/storage')])), \
         redirect_stderr(io.StringIO()) as stderr:
      self.assertTrue(config.report_missing_storage('`qa --share` saves results there'))
    return stderr.getvalue()

  def test_site_explains_how_to_get_storage(self):
    messages = self.messages({'QABOARD_STORAGE_HELP': 'Ask IT at https://helpdesk.example.com'})
    self.assertIn('The storage path does not exist', messages)
    self.assertIn('Ask IT at https://helpdesk.example.com', messages)
    # before sending files: the servers of sites with a storage of their own may not accept them
    self.assertLess(messages.index('Ask IT'), messages.index('storage: upload'))

  def test_no_site_help(self):
    messages = self.messages({'QABOARD_STORAGE_HELP': ''})
    self.assertIn('The storage path does not exist', messages)
    self.assertNotIn('INFO', messages)
    self.assertNotIn('jenmaster', messages)


if __name__ == '__main__':
  unittest.main()
