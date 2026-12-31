"""
`qa --help`, `qa --version` and shell completion stay fast: `import qaboard.qa` doesn't import what only some
commands need (requests, the runners' clients, rich's tracebacks, scikit-learn, optuna, the other commands' modules...):
qaboard/lazy.py, `add_lazy_command` in qaboard/ui.py.
"""
import os
import sys
import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_PROJECT = ROOT / 'qaboard' / 'sample_project'

# what `qa` imports only in the commands that need it
NOT_IMPORTED = (
  'requests', 'urllib3', 'qaboard.api', 'qaboard.runners', 'rich.traceback', 'rich.console',
  'scipy', 'optuna', 'numpy', 'joblib', 'psutil', 'sentry_sdk',
  'celery', 'distributed', 'kubernetes',
  # qaboard/installed.py, qaboard/yaml_files.py
  'importlib.metadata', 'yaml',
  # the commands of other modules
  'qaboard.agent', 'qaboard.annotations', 'qaboard.api_command', 'qaboard.auth', 'qaboard.bit_accuracy', 'qaboard.commit_artifacts', 'qaboard.gate',
  'qaboard.input_collections', 'qaboard.inputs', 'qaboard.mcp_server', 'qaboard.optimize', 'qaboard.projects_command',
  'qaboard.restore', 'qaboard.upload_command',
)


def imported(code: str, argv0: str = 'qa', env=None, cwd=SAMPLE_PROJECT):
  """The modules imported by `code`, run in a new interpreter with sys.argv[0] = argv0"""
  script = f"import sys, json\nsys.argv = [{argv0!r}, *sys.argv[1:]]\n{code}\nprint(json.dumps(sorted(sys.modules)))"
  p = subprocess.run(
    [sys.executable, '-c', script],
    cwd=str(cwd), capture_output=True, text=True,
    env={**os.environ, 'PYTHONPATH': str(ROOT), 'QA_NO_CHECK_FOR_UPDATES': '1', 'QA_OFFLINE': 'true', **(env or {})},
  )
  if p.returncode != 0:
    raise AssertionError(f"{p.returncode}\n{p.stdout}\n{p.stderr}")
  return set(json.loads(p.stdout.strip().splitlines()[-1]))


class TestStartup(unittest.TestCase):
  def assertNotImported(self, modules, but=()):
    heavy = sorted(m for m in NOT_IMPORTED if m in modules and m not in but)
    self.assertEqual(heavy, [], "imported eagerly: make them lazy (qaboard/lazy.py, imports inside the commands)")

  def test_import_qa(self):
    self.assertNotImported(imported("import qaboard.qa"))

  def test_help(self):
    code = "from qaboard.qa import main\ntry:\n  main()\nexcept SystemExit:\n  pass"
    # in CI too: logs have colors there (qaboard/terminal.py), from rich, imported only when something is logged
    for env in ({}, {'CI': 'true'}):
      for args in (['--help'], ['runs', '--help'], ['batch', '--help'], ['--version']):
        with self.subTest(args=args, env=env):
          # defaults of the options are in qaboard.yaml
          self.assertNotImported(imported(f"sys.argv += {args!r}\n{code}", env=env), but=('yaml',) if args[0] == 'batch' else ())

  def test_import_qaboard(self):
    modules = imported("import qaboard")
    self.assertNotImported(modules)
    self.assertNotIn('click', modules)
    self.assertEqual({m for m in modules if m.startswith('qaboard')}, {'qaboard'})

  def test_start_run(self):
    modules = imported("import qaboard; qaboard.start_run")
    self.assertEqual([m for m in ('requests', 'importlib.metadata', 'yaml', 'numpy', 'psutil') if m in modules], [])

  def test_offline_commands(self):
    """What doesn't talk to the server doesn't import requests: it takes longer than all of qaboard"""
    code = "from qaboard.qa import main\ntry:\n  main()\nexcept SystemExit as e:\n  assert not e.code, e.code"
    # in CI too, without an ID token to exchange
    for env in ({}, {'CI': 'true'}):
      for args in (['get', 'commit_id'], ['--database', '.', 'batch', '--list', 'ci']):
        with self.subTest(args=args, env=env):
          modules = imported(f"sys.argv += {args!r}\n{code}", env=env)
          self.assertEqual([m for m in ('requests', 'asyncio', 'importlib.metadata') if m in modules], [])

  def test_lazy_commands(self):
    """--help and completion say what the commands' own help says, without importing them"""
    from qaboard.qa import qa
    listed = qa._listed().commands
    self.assertEqual(sorted(listed), sorted(qa.commands))
    for name, command in qa.commands.items():
      with self.subTest(command=name):
        self.assertEqual(command.name, name)
        self.assertEqual(listed[name].get_short_help_str(1000), command.get_short_help_str(1000), "change it in qaboard/qa.py too")
        self.assertEqual((listed[name].hidden, listed[name].deprecated), (command.hidden, command.deprecated))

  def test_lazy_commands_are_imported_when_used(self):
    code = "from qaboard.qa import main\ntry:\n  main()\nexcept SystemExit as e:\n  assert e.code == {code}, e.code"
    modules = imported(f"sys.argv += ['gate', '--help']\n{code.format(code=0)}")
    self.assertIn('qaboard.gate.command', modules)
    self.assertNotIn('qaboard.agent', modules)
    # suggestions for a typo only need the names
    self.assertNotImported(imported(f"sys.argv += ['gatee']\n{code.format(code=2)}"))

  def test_completion(self):
    code = "from qaboard.qa import main\ntry:\n  main()\nexcept SystemExit:\n  pass"
    env = {'_QA_COMPLETE': 'bash_complete', 'COMP_WORDS': 'qa batch --runner ', 'COMP_CWORD': '3'}
    self.assertNotImported(imported(code, env=env))

  def test_excepthook_shows_rich_tracebacks(self):
    p = subprocess.run(
      [sys.executable, '-c', "import qaboard.qa\nraise ValueError('boom')"],
      cwd=str(SAMPLE_PROJECT), capture_output=True, text=True,
      env={**os.environ, 'PYTHONPATH': str(ROOT), 'QA_NO_CHECK_FOR_UPDATES': '1', 'COLUMNS': '120'},
    )
    self.assertEqual(p.returncode, 1)
    self.assertIn('ValueError: boom', p.stderr)
    # rich's frame
    self.assertIn('Traceback (most recent call last)', p.stderr)
    self.assertIn('╭', p.stderr)


if __name__ == '__main__':
  unittest.main()
