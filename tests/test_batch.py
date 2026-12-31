"""
What `qa batch` does step by step (the command `batch` in qaboard/qa.py): what it prints on stdout, that scripts parse, what it
tells QA-Board and when, which runs it starts with which command and runner options, and how it exits.

The runs aren't started, and there is no server: tests/test_cli.py, test_upload_command.py and the runners' tests do it for real.
"""
import inspect
import os
import json
import shlex
import tempfile
import unittest
from contextlib import ExitStack
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import click
import yaml
from click.testing import CliRunner

import qaboard
from qaboard import runner_options
from qaboard._testing import reset_process_state
from tests.environment import on_a_laptop
from tests.sample_project import forget_runs, sample_project_class_fixture, source

qa_module = import_module('qaboard.qa')  # qaboard.qa is the click command
config_module = import_module('qaboard.config')

INPUTS = ['cli_tests/a.jpg', 'cli_tests/b.jpg', 'cli_tests/dir/c.jpg']
images = {"globs": ['*.jpg'], "inputs": ['cli_tests']}
BATCHES = {'images': images, 'configured': {**images, 'configurations': ['base', {'x': 1}]}, 'one': {'inputs': [INPUTS[0]]}}


def exit_if_results_refused():
  """For the tests to patch"""


class Outcome(SimpleNamespace):
  """How a `qa batch` went: exit_code, stdout, stderr, its events in order, and the jobs it would have started"""
  events: list
  jobs: list

  def names(self) -> list[str]:
    return [name for name, *_ in self.events]

  def of(self, name) -> list:
    return [what[0] if len(what) == 1 else what for event, *what in self.events if event == name]

  def runs(self) -> list[dict]:
    return json.loads(self.stdout)

  def command(self) -> dict:
    """What QA-Board was told of the batch"""
    (command,) = self.of('tell QA-Board: batch')
    return command

  def job_options(self) -> dict:
    """The options of the runs' jobs, all the same, without what changes at each command"""
    first, *others = [{k: v for k, v in job.run_context.job_options.items() if k != 'command_id'} for job in self.jobs]
    assert all(other == first for other in others), others
    return first


class QaBatchTestCase(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    # its inputs are in the repository
    settings = yaml.safe_load((source / 'qaboard.yaml').read_text())
    settings['inputs']['database'] = {"linux": '.', "windows": '.'}
    cls.project_dir = sample_project_class_fixture(cls, {'image.batches.yaml': yaml.dump(BATCHES), 'qaboard.yaml': yaml.dump(settings)}, QA_TESTING='true')

  def setUp(self):
    self.maxDiff = None
    forget_runs(self)
    os.chdir(self.project_dir)  # the qa CLI chdirs without restoring the cwd
    self.addCleanup(reset_process_state)

  def qa(self, *args, known=(), ci=False, offline=False, config=None, answers=None, start=None, host=None, env=None, obj=None) -> Outcome:
    """
    Runs `qa *args` on a machine that can share its results, unless `offline`. `known`: the runs QA-Board has.
    `config`: replaces keys of qaboard.yaml. `answers`: what QA-Board says when it's told about a batch or a run.
    `start`: what starting the jobs does or returns. `host`: the git host CI statuses go to.
    """
    reset_process_state()
    events: list = []
    jobs: list = []

    def event(name, returns=None, *, wraps=None):
      def called(*a, **kw):
        events.append((name,))
        return wraps(*a, **kw) if wraps else returns
      return called

    def notify(object_type='output', **kwargs):
      if object_type == 'batch':
        (command_id, command), = kwargs['command'].items()
        events.append(('tell QA-Board: batch', {'id': command_id, **command}))
      else:
        events.append((f'tell QA-Board: {object_type}', {**kwargs, 'rel_input_path': str(kwargs['rel_input_path'])}))
      return answers(object_type, kwargs) if answers else {}

    def start_jobs(group, blocking=True, qa_context=None):
      events.append(('start', blocking))
      jobs.extend(group)
      group.failed_jobs = []
      return start(group) if start else False

    def print_url(ctx, status='starting'):
      events.append(('print url', status))

    def get_outputs(qa_context, ignore_errors=False):
      events.append(('read the known runs', ignore_errors))
      if isinstance(known, Exception):
        raise known
      return {run['id']: run for run in known}

    variables = {'QA_STORAGE': str(self.storage), 'QABOARD_URL': 'http://127.0.0.1:9', 'QA_NOTIFY': 'none', **(env or {})}
    if offline:
      variables['QA_OFFLINE'] = 'true'
    with ExitStack() as stack:
      stack.enter_context(on_a_laptop(**variables))
      stack.enter_context(mock.patch('sys.argv', ['qa', *args]))
      for name in ('QA_OFFLINE', 'QA_BATCH', 'QA_BATCHES_FILES', 'QA_BATCH_COMMAND_ID', 'QA_BATCH_ROOT_COMMAND_ID'):
        if name not in variables:
          os.environ.pop(name, None)
      stack.enter_context(mock.patch('qaboard.batch_logs.is_ci', ci))
      if ci:
        stack.enter_context(mock.patch.object(qa_module, 'is_ci', True))
        stack.enter_context(mock.patch.object(config_module, 'is_ci', True))
      if not offline:
        stack.enter_context(mock.patch.object(qa_module, 'default_share', return_value=(True, None)))
      if config:
        stack.enter_context(mock.patch('qaboard.config.config', {**config_module.config, **config}))
      for name, patched in {
        'get_outputs': get_outputs,
        'notify_qa_database': notify,
        'print_url': print_url,
        'exit_if_results_refused': event('stop if QA-Board refused results', wraps=lambda: exit_if_results_refused()),
        'share_local_changes': event('local changes: capture', 'before'),
        'shared_local_changes_ready': event('local changes: ready'),
        'restore_local_changes': lambda previous: events.append(('local changes: restore', previous)),
        'print_batch_summary': event('summary'),
        'warn_storage_quota': event('storage quota'),
      }.items():
        stack.enter_context(mock.patch.object(qa_module, name, patched))
      stack.enter_context(mock.patch('qaboard.runners.job.JobGroup.start', start_jobs))
      stack.enter_context(mock.patch('qaboard.attempts.reserve_or_keep', event('reserve a folder', wraps=import_module('qaboard.attempts').reserve_or_keep)))
      stack.enter_context(mock.patch('qaboard.git_hosts.git_host', return_value=host))
      stack.enter_context(mock.patch('qaboard.git_hosts.update_ci_status', lambda **status: events.append(('CI status', status))))
      result = CliRunner().invoke(qaboard.qa, args, obj=obj if obj is not None else {}, auto_envvar_prefix='QA', color=False)
    self.environ_after = {name: os.environ.get(name) for name in ('QA_BATCH', 'QA_BATCHES_FILES', 'QA_BATCH_ROOT_COMMAND_ID')}
    return Outcome(exit_code=result.exit_code, exception=result.exception, stdout=result.stdout, stderr=click.unstyle(result.stderr), events=events, jobs=jobs)

  def batch(self, *args, name='images', qa_args=(), **kwargs) -> Outcome:
    return self.qa(*qa_args, 'batch', '--batches-file', 'image.batches.yaml', name, *args, **kwargs)

  def known_run(self, id, output_dir, rel_input_path, **more) -> dict:
    """A run as QA-Board's API gives it"""
    from qaboard.api import dir_to_url
    return {
      "id": id, "output_dir_url": dir_to_url(Path(output_dir)), "is_pending": False, "is_failed": False, "data": {},
      "test_input_path": rel_input_path, "test_input_database": '.', "configurations": [], "extra_parameters": {},
      "platform": config_module.default_platform, "output_type": "default", **more,
    }

  def known_runs(self, *states: dict, **kwargs) -> list[dict]:
    """The runs of the batch `images`, as QA-Board knows them, in these states"""
    runs = self.batch('--list', **kwargs).runs()
    return [self.known_run(i + 1, run['output_dir'], str(run['rel_input_path']), **state) for i, (run, state) in enumerate(zip(runs, states))]


class TestSteps(QaBatchTestCase):
  """What happens, in which order"""
  def test_a_shared_batch(self):
    outcome = self.batch('--runner=local')
    self.assertEqual(outcome.exit_code, 0, outcome.stderr)
    self.assertEqual(outcome.names(), [
      'print url',
      'read the known runs',
      'local changes: capture',
      'tell QA-Board: batch',
      'stop if QA-Board refused results',
      *['reserve a folder'] * 3,
      *['tell QA-Board: output'] * 3,
      'stop if QA-Board refused results',
      'local changes: ready',
      'start',
      'summary',
      'storage quota',
      'stop if QA-Board refused results',
      'local changes: restore',
      'print url',
    ])
    self.assertEqual(outcome.of('print url'), ['starting', 'starting'])
    self.assertEqual(outcome.of('read the known runs'), [True])  # network errors don't stop it
    self.assertEqual(outcome.of('start'), [True])
    self.assertEqual(outcome.of('local changes: restore'), ['before'])
    self.assertEqual(outcome.stdout, '')
    self.assertEqual(self.environ_after, {'QA_BATCH': None, 'QA_BATCHES_FILES': None, 'QA_BATCH_ROOT_COMMAND_ID': None})

  def test_runs_that_failed(self):
    outcome = self.batch('--runner=local', start=lambda group: True)
    self.assertEqual(outcome.exit_code, 1)
    self.assertEqual(outcome.names()[-5:], ['summary', 'storage quota', 'stop if QA-Board refused results', 'local changes: restore', 'print url'])
    self.assertEqual(outcome.of('print url'), ['starting', 'failure'])

  def test_offline(self):
    for start, exit_code in ((lambda group: False, 0), (lambda group: True, 1)):
      outcome = self.batch('--runner=local', offline=True, start=start)
      self.assertEqual(outcome.exit_code, exit_code, outcome.stderr)
      # nothing about the runs is sent, and the page is only asked for at the start (print_url says nothing offline)
      self.assertEqual(outcome.names(), [
        'print url', 'read the known runs', 'local changes: capture', 'stop if QA-Board refused results', 'local changes: ready', 'start',
        'summary', 'storage quota', 'stop if QA-Board refused results', 'local changes: restore',
      ])
      self.assertTrue(all(' --offline run ' in f' {job.run_context.command} ' for job in outcome.jobs))

  def test_no_wait(self):
    # JobGroup.start returns True when it doesn't wait
    outcome = self.batch('--runner=local', '--no-wait', start=lambda group: True)
    self.assertEqual(outcome.exit_code, 0, outcome.stderr)
    self.assertEqual(outcome.of('start'), [False])
    self.assertNotIn('summary', outcome.names())
    self.assertNotIn('storage quota', outcome.names())
    self.assertEqual(outcome.of('print url'), ['starting', 'starting'])

  def test_dry_runs_change_nothing(self):
    for args, qa_args in ((('--list',), ()), (('--list-inputs',), ()), (('--list-output-dirs',), ()), ((), ('--dryrun',))):
      with self.subTest(args=args, qa_args=qa_args):
        outcome = self.batch(*args, qa_args=qa_args)
        self.assertEqual(outcome.exit_code, 0, outcome.stderr)
        self.assertEqual(outcome.names(), ['print url', 'read the known runs'])
        self.assertEqual(list(self.storage.rglob('latest_attempt.txt')), [])
        self.assertEqual(self.environ_after, {'QA_BATCH': None, 'QA_BATCHES_FILES': None, 'QA_BATCH_ROOT_COMMAND_ID': None})

  def test_dryrun_says_the_commands_on_stderr(self):
    outcome = self.batch(qa_args=('--dryrun',))
    self.assertEqual(outcome.stdout, '')
    lines = [line for line in outcome.stderr.splitlines() if line]
    self.assertEqual(lines[::2], [f'qa run --input {path}' for path in INPUTS])
    self.assertTrue(all(line.startswith(f'   {self.storage}') for line in lines[1::2]), lines)
    self.assertEqual(self.batch(qa_args=('--dryrun',), env={'QA_BATCH_QUIET': '1'}).stderr, '')

  def test_interrupted(self):
    """Ctrl-C while the runs run: nothing is said of how they went, and the environment is restored"""
    def interrupt(group):
      self.assertEqual(os.environ['QA_BATCH'], 'true')
      self.assertEqual(json.loads(os.environ['QA_BATCHES_FILES']), ['image.batches.yaml'])
      raise KeyboardInterrupt
    with tempfile.TemporaryDirectory() as tmp:
      outcome = self.batch('--runner=local', '--save-runs', f'{tmp}/runs.json', start=interrupt)
      self.assertEqual(os.listdir(tmp), [])
    self.assertEqual(outcome.exit_code, 1)
    self.assertEqual(outcome.names()[-2:], ['local changes: ready', 'start'])
    self.assertEqual(self.environ_after, {'QA_BATCH': None, 'QA_BATCHES_FILES': None, 'QA_BATCH_ROOT_COMMAND_ID': None})

  def test_results_refused(self):
    """QA-Board refuses the batch: nothing is computed. It refuses the runs: nothing starts"""
    for refuses_at, last in ((1, 'tell QA-Board: batch'), (2, 'tell QA-Board: output')):
      with self.subTest(last):
        times = iter(range(1, 10))
        def refused():
          if next(times) == refuses_at:
            raise SystemExit(1)
        with mock.patch(f'{__name__}.exit_if_results_refused', refused):
          outcome = self.batch('--runner=local')
        self.assertEqual(outcome.exit_code, 1)
        self.assertEqual(outcome.names()[-2:], [last, 'stop if QA-Board refused results'])

  def test_nested_batches(self):
    """A batch started by a run of another: its runs count as the first one's, which says how full the storage is"""
    parent = {'QA_BATCH': 'true', 'QA_BATCHES_FILES': '["parent.yaml"]', 'QA_BATCH_ROOT_COMMAND_ID': 'the-root'}
    outcome = self.batch('--runner=local', env=parent)
    self.assertEqual(outcome.exit_code, 0, outcome.stderr)
    self.assertNotIn('storage quota', outcome.names())
    self.assertEqual({run['data']['root_command_id'] for run in outcome.of('tell QA-Board: output')}, {'the-root'})

  def test_the_command_id_is_given_by_qaboard(self):
    seen = {}
    def start(group):
      seen.update({name: os.environ.get(name) for name in ('QA_BATCH_COMMAND_ID', 'QA_BATCH_ROOT_COMMAND_ID')})
      return False
    outcome = self.batch('--runner=local', env={'QA_BATCH_COMMAND_ID': 'from-qaboard'}, start=start)
    self.assertEqual(outcome.command()['id'], 'from-qaboard')
    self.assertEqual({job.run_context.job_options['command_id'] for job in outcome.jobs}, {'from-qaboard'})
    # the batches that runs start don't wait for this one
    self.assertEqual(seen, {'QA_BATCH_COMMAND_ID': None, 'QA_BATCH_ROOT_COMMAND_ID': 'from-qaboard'})

  def test_too_many_runs(self):
    def tuning(runs):
      return self.batch('--runner=local', '--tuning-search', json.dumps({'parameter_search': {'a': list(range(runs))}}), name='one', env={'QA_BATCH_QUIET': '1'})
    outcome = tuning(1000)
    self.assertEqual((outcome.exit_code, len(outcome.jobs)), (0, 1000), outcome.stderr)
    outcome = tuning(1001)
    self.assertEqual(outcome.exit_code, 1)
    self.assertIsInstance(outcome.exception, ValueError)
    self.assertIn('too many runs', str(outcome.exception))
    self.assertNotIn('tell QA-Board: output', outcome.names())
    self.assertNotIn('start', outcome.names())


class TestArguments(QaBatchTestCase):
  def test_nothing_to_run(self):
    outcome = self.qa('batch', '--batches-file', 'image.batches.yaml')
    self.assertEqual((outcome.exit_code, outcome.events, outcome.stdout), (1, [], ''))
    self.assertIn('error: Give the batch to run.', outcome.stderr)
    self.assertIn('Batches are defined in image.batches.yaml.', outcome.stderr)

  def test_no_batches_files(self):
    with mock.patch('qaboard.config.default_batches_files', []):
      outcome = self.qa('batch', 'images')
    self.assertEqual((outcome.exit_code, outcome.events, outcome.stdout), (0, [], ''))
    self.assertIn('warning: No batches are defined', outcome.stderr)

  def test_save_runs_with_commit(self):
    outcome = self.qa('--label', 'x', 'batch', 'images', '--commit', 'main', '--save-runs', 'runs.json')
    self.assertEqual((outcome.exit_code, outcome.events), (2, []))
    self.assertIn("--save-runs can't be used with --commit", outcome.stderr)

  def test_commit_is_started_by_qaboard(self):
    for args, action, forwarded in (((), None, []), (('--action-on-existing=skip', '--', '--x'), 'skip', ['--x'])):
      with mock.patch('qaboard.on_server.start_on_server') as start:
        outcome = self.qa('--label', 'x', 'batch', '--batches-file', 'image.batches.yaml', '--batch', 'more', '--tuning-search', '{}', '--commit', 'main', 'images', *args)
      self.assertEqual((outcome.exit_code, outcome.events), (0, []), outcome.stderr)
      (_, commit, batches, files), kwargs = start.call_args
      self.assertEqual((commit, batches, files), ('main', ['images', 'more'], (Path('image.batches.yaml'),)))
      self.assertEqual(kwargs, {'tuning_search': ('{}', None), 'action_on_existing': action, 'forwarded_args': forwarded})

  def test_unknown_default_runner(self):
    outcome = self.batch(config={'runners': {'default': 'nope'}})
    self.assertEqual((outcome.exit_code, outcome.events), (2, []))
    self.assertIn('Unknown runner: nope (runners.default in qaboard.yaml). The runners are ', outcome.stderr)

  def test_batches_order(self):
    outcome = self.qa('batch', '--batches-file', 'image.batches.yaml', '--batch', 'images', 'configured', '--runner=local')
    self.assertEqual(outcome.command()['batches_snapshot']['batches'], ['configured', 'images'])

  def test_forwarded_arguments(self):
    """After --, or from the first unknown option: given to the runs, and part of what identifies them"""
    for args in (('--', '--gain', 'a b', '--keep-previous'), ('--gain', 'a b', '--keep-previous')):
      with self.subTest(args=args):
        outcome = self.batch('--runner=local', *args)
        self.assertEqual(outcome.exit_code, 0, outcome.stderr)
        command = outcome.jobs[0].run_context.command
        self.assertTrue(command.endswith(" run --input cli_tests/a.jpg --gain 'a b' --keep-previous"), command)
        self.assertEqual(outcome.jobs[0].run_context.extra_parameters, {'forwarded_args': ['--gain', 'a b']})
        # --keep-previous: in the same folder
        self.assertNotIn('reserve a folder', outcome.names())
    outcome = self.batch('--runner=local', '--', '--keep-previous')
    self.assertEqual(outcome.jobs[0].run_context.extra_parameters, {})

  def test_run_commands(self):
    """Only what isn't the default is in the runs' commands"""
    outcome = self.batch('--runner=local', name='configured')
    commands = [job.run_context.command for job in outcome.jobs]
    self.assertEqual(commands[0], """python -m qaboard --configuration 'base:{"x": 1}' run --input cli_tests/a.jpg""")
    outcome = self.batch('--runner=local', qa_args=('--label', 'my label', '--platform', 'other', '--type', 'video', '--database', str(self.project_dir), '--tuning', '{"p": 1}'),
                         config={'inputs': {**config_module.config['inputs'], 'types': {'video': {}}}})
    self.assertEqual(outcome.exit_code, 0, outcome.stderr)
    self.assertEqual(shlex.split(outcome.jobs[0].run_context.command), [
      'python', '-m', 'qaboard', '--label', 'my label', '--platform', 'other', '--type', 'video', '--database', str(self.project_dir),
      '--tuning', '{"p": 1}', 'run', '--input', 'cli_tests/a.jpg'])

  def test_run_commands_on_windows(self):
    """The runs' commands are for cmd.exe there: double quotes"""
    with mock.patch('qaboard.run_command.on_windows', True), mock.patch('qaboard.compat.escaped_for_cli', lambda value: f'"{value}"'):
      outcome = self.batch('--runner=local', '--', '--gain', 'a b', name='configured', qa_args=('--tuning', '{"p": 1}'))
    self.assertEqual(outcome.jobs[0].run_context.command,
                     'python -m qaboard --configuration "base:{"x": 1}" --tuning "{"p": 1}" run --input "cli_tests/a.jpg" "--gain" "a b"')

  def test_runners_for_another_platform(self):
    """Their runs are for that platform. The first parameters' folder is still this machine's platform's"""
    from qaboard.runners import LocalRunner
    with mock.patch.object(LocalRunner, 'platform', 'other', create=True):
      outcome = self.batch('--runner=local', '--tuning-search', '{"parameter_search": {"a": [1, 2]}}')
    self.assertEqual({job.run_context.platform for job in outcome.jobs}, {'other'})
    self.assertTrue(all(' --platform other ' in job.run_context.command for job in outcome.jobs))
    from qaboard.conventions import batch_conf_dir_name
    self.assertEqual([job.run_context.output_dir.parent.name for job in outcome.jobs[:2]],
                     [batch_conf_dir_name(platform, [], {'a': a}) for platform, a in ((config_module.default_platform, 1), ('other', 2))])

  def test_prefix_outputs_path(self):
    with tempfile.TemporaryDirectory() as tmp:
      outcome = self.batch('--runner=local', '--prefix-outputs-path', tmp)
      self.assertEqual(outcome.exit_code, 0, outcome.stderr)
      dirs = [str(job.run_context.output_dir) for job in outcome.jobs]
      self.assertEqual([Path(d).parent for d in dirs], [Path(tmp)] * 3)
      self.assertEqual(shlex.split(outcome.jobs[0].run_context.command)[-2:], ['--output', dirs[0]])
      self.assertNotIn('reserve a folder', outcome.names())
      # a folder per set of parameters
      outcome = self.batch('--runner=local', '--prefix-outputs-path', tmp, '--tuning-search', '{"parameter_search": {"a": [1, 2]}}')
      self.assertEqual(len({job.run_context.output_dir for job in outcome.jobs}), 6)
      self.assertEqual({job.run_context.output_dir.parent.parent for job in outcome.jobs}, {Path(tmp)})

  def test_relative_prefix_outputs_path_needs_the_storage(self):
    missing = '`qa batch --prefix-outputs-path` saves results there'
    with mock.patch.object(qa_module, 'report_missing_storage', side_effect=lambda needed_by: needed_by == missing):
      outcome = self.batch('--prefix-outputs-path', 'elsewhere')
      self.assertEqual((outcome.exit_code, outcome.events), (1, []))
      self.assertEqual(self.batch('--prefix-outputs-path', '/elsewhere', '--list').exit_code, 0)


class TestListing(QaBatchTestCase):
  """What scripts read on stdout"""
  tuning = ('--tuning-search', '{"parameter_search": {"a": [1, 2]}}')

  def test_list_inputs(self):
    # once per input, whatever their parameters
    for args in ((), self.tuning):
      outcome = self.batch('--list-inputs', *args)
      self.assertEqual(outcome.stdout.splitlines(), INPUTS)
      self.assertEqual(outcome.stderr, '')

  def test_list_output_dirs(self):
    dirs = [run['output_dir'] for run in self.batch('--list').runs()]
    outcome = self.batch('--list-output-dirs')
    self.assertEqual(outcome.stdout.splitlines(), dirs)
    self.assertEqual(outcome.stderr, '')
    # only the first parameters' folder
    dirs = [run['output_dir'] for run in self.batch('--list', *self.tuning).runs()]
    self.assertEqual(self.batch('--list-output-dirs', *self.tuning).stdout.splitlines(), dirs[::2])

  def test_the_database_as_input(self):
    # `use_parent_folder` with a file directly in the database, or the input "."
    Path('in-the-database.marker').write_text('')
    self.addCleanup(Path('in-the-database.marker').unlink)
    for name, batch in {'parent': {'globs': ['*.marker'], 'use_parent_folder': True, 'inputs': ['*']}, 'dot': {'globs': [], 'inputs': ['.', INPUTS[0]]}}.items():
      with self.subTest(batch=name), tempfile.TemporaryDirectory() as tmp:
        batches_file = Path(tmp) / 'batches.yaml'
        batches_file.write_text(yaml.dump({name: batch}))
        outcome = self.qa('batch', '--batches-file', str(batches_file), '--list', name)
        self.assertEqual(outcome.exit_code, 0, outcome.stderr)
        run, *others = outcome.runs()
        self.assertEqual(run['rel_input_path'], '.')
        self.assertEqual(Path(run['output_dir']).name, '_database')
        # next to the other inputs' runs, never the folder they're in
        for other in others:
          self.assertEqual(Path(other['output_dir']).parent, Path(run['output_dir']).parent)

  def test_list(self):
    outcome = self.batch('--list', *self.tuning)
    runs = outcome.runs()
    self.assertEqual([(run['rel_input_path'], run['extra_parameters'], run['skipped']) for run in runs],
                     [(path, {'a': a}, False) for path in INPUTS for a in (1, 2)])
    self.assertEqual(shlex.split(runs[1]['command']), ['python', '-m', 'qaboard', '--tuning', '{"a": 2}', 'run', '--input', 'cli_tests/a.jpg'])

  def test_list_and_save_runs(self):
    with tempfile.TemporaryDirectory() as tmp:
      outcome = self.batch('--list', '--save-runs', f'{tmp}/new/runs.json')
      self.assertEqual(json.loads(Path(tmp, 'new', 'runs.json').read_text()), outcome.runs())
    # the other dry runs don't
    with tempfile.TemporaryDirectory() as tmp:
      self.batch('--list-inputs', '--save-runs', f'{tmp}/runs.json')
      self.batch('--save-runs', f'{tmp}/runs.json', qa_args=('--dryrun',))
      self.assertEqual(os.listdir(tmp), [])

  def test_save_runs(self):
    """After the runs, in failed batches too: those started and those skipped, in order"""
    known = self.known_runs({}, {'is_failed': True}, {})
    with tempfile.TemporaryDirectory() as tmp:
      outcome = self.batch('--runner=local', '--action-on-existing=skip', '--save-runs', f'{tmp}/runs.json', known=known, start=lambda group: True)
      saved = json.loads(Path(tmp, 'runs.json').read_text())
    self.assertEqual(outcome.exit_code, 1)
    self.assertEqual([(run['rel_input_path'], run['skipped']) for run in saved], list(zip(INPUTS, (True, False, True))))


class TestKnownRuns(QaBatchTestCase):
  """--action-on-existing and --action-on-pending: how the runs QA-Board has are matched, and what is done with them"""
  def commands(self, outcome):
    self.assertEqual(outcome.exit_code, 0, outcome.stderr)
    return {str(job.run_context.rel_input_path): job.run_context.command.removeprefix('python -m qaboard ') for job in outcome.jobs}

  def test_action_on_existing(self):
    known = self.known_runs({}, {'is_failed': True})  # the third one never ran
    ran, failed, new = INPUTS
    run = lambda path: f'run --input {path}'
    for action, expected in {
      'run': {ran: run(ran), failed: run(failed), new: run(new)},
      'postprocess': {ran: f'postprocess --input {ran}', failed: run(failed), new: run(new)},
      'sync': {ran: f'sync --input {ran}', failed: run(failed), new: run(new)},
      'skip': {failed: run(failed), new: run(new)},
    }.items():
      with self.subTest(action=action):
        forget_runs(self)
        outcome = self.batch('--runner=local', f'--action-on-existing={action}', known=known)
        self.assertEqual(self.commands(outcome), expected)
        # new folders only for the runs that start, not for those postprocessed or synced
        self.assertEqual(len(outcome.of('reserve a folder')), sum(' run ' in f' {command}' for command in expected.values()))
        self.assertEqual([run['rel_input_path'] for run in outcome.of('tell QA-Board: output')], list(expected))

  def test_keep_the_previous_files(self):
    known = self.known_runs({}, {}, {})
    outcome = self.batch('--runner=local', '--action-on-existing=run', known=known, env={'QABOARD_RUN_KEEP': '1'})
    self.assertEqual(len(self.commands(outcome)), 3)
    self.assertNotIn('reserve a folder', outcome.names())

  def test_assert_exists(self):
    outcome = self.batch('--runner=local', '--action-on-existing=assert-exists', known=self.known_runs({}, {}))
    self.assertEqual(outcome.exit_code, 1)
    self.assertIn('--action-on-existing=assert-exists: QA-Board has no run of cli_tests/dir/c.jpg', outcome.stderr)
    self.assertNotIn('start', outcome.names())
    self.assertNotIn('tell QA-Board: output', outcome.names())
    outcome = self.batch('--runner=local', '--action-on-existing=assert-exists', known=self.known_runs({}, {}, {}))
    self.assertEqual((outcome.exit_code, outcome.jobs), (0, []), outcome.stderr)

  def test_action_on_pending(self):
    known = self.known_runs({'is_pending': True})
    pending = INPUTS[0]
    run, wait = f'run --input {pending}', 'qa wait --output-id 1'
    for on_pending, on_existing, expected in (
      ('wait', 'run', f'{wait} || python -m qaboard {run}'),
      ('wait', 'sync', f'{wait} || python -m qaboard sync --input {pending}'),
      ('wait', 'skip', wait),
      ('sync', 'run', wait),
      ('sync', 'skip', wait),
      # `qa run` isn't what it does unless the action says so: `qa sync`
      ('run', 'run', run),
      ('run', 'postprocess', f'postprocess --input {pending}'),
      ('run', 'skip', run),
      ('skip', 'run', None),
      ('skip', 'skip', None),
    ):
      with self.subTest(on_pending=on_pending, on_existing=on_existing):
        forget_runs(self)
        outcome = self.batch('--runner=local', f'--action-on-pending={on_pending}', f'--action-on-existing={on_existing}', known=known)
        self.assertEqual(self.commands(outcome).get(pending), expected)
        # QA-Board isn't told again about a run that is pending, and its folder is its own
        self.assertEqual([run['rel_input_path'] for run in outcome.of('tell QA-Board: output')], INPUTS[1:])
        self.assertEqual(len(outcome.of('reserve a folder')), 2)
        self.assertEqual([job.id for job in outcome.jobs if str(job.run_context.rel_input_path) == pending], [1] if expected else [])

  def test_a_pending_run_asserted_to_exist(self):
    known = self.known_runs({'is_pending': True}, {}, {})
    outcome = self.batch('--runner=local', '--action-on-existing=assert-exists', known=known)
    self.assertEqual(self.commands(outcome), {INPUTS[0]: 'qa wait --output-id 1'})

  def test_runs_are_matched_by_folder(self):
    """Or by what they ran on, when their folder says nothing (`storage: upload`) or with QA_BATCH_COMPLEX_MATCHING"""
    database = str(self.project_dir)
    elsewhere = [self.known_run(i + 1, f'/elsewhere/{i}', path, test_input_database=database) for i, path in enumerate(INPUTS)]
    def started(known, **kwargs):
      outcome = self.batch('--runner=local', '--action-on-existing=skip', qa_args=('--database', database), known=known, **kwargs)
      self.assertEqual(outcome.exit_code, 0, outcome.stderr)
      return [job.id for job in outcome.jobs]
    self.assertEqual(started(elsewhere), [None] * 3)
    self.assertEqual(started(elsewhere, env={'QA_BATCH_COMPLEX_MATCHING': '1'}), [])
    with mock.patch('qaboard.config.uploads_files', True):
      self.assertEqual(started(elsewhere), [])
      # pending runs aren't matched this way: they're started again
      self.assertEqual(started([{**run, 'is_pending': True} for run in elsewhere]), [None] * 3)

  def test_runs_only_this_machine_knows(self):
    """Without the server, what their folder says"""
    dirs = [Path(run['output_dir']) for run in self.batch('--list', offline=True).runs()]
    for output_dir, is_failed in zip(dirs, ('false', 'true')):
      output_dir.mkdir(parents=True)
      (output_dir / 'metrics.json').write_text(f'{{"is_failed": {is_failed}}}')
    outcome = self.batch('--runner=local', '--action-on-existing=skip', offline=True)
    self.assertEqual([str(job.run_context.rel_input_path) for job in outcome.jobs], INPUTS[1:])

  def test_unreadable_runs(self):
    from tests.test_auth import response
    refused = import_module('qaboard.api').ResultsUnreadable(response(401, {"error": "Sign in to do this.", "reason": "sign_in_required"}))
    outcome = self.batch('--runner=local', '--action-on-existing=skip', known=refused)
    self.assertEqual((outcome.exit_code, outcome.names()), (1, ['print url', 'read the known runs']))
    outcome = self.batch('--runner=local', known=refused)
    self.assertEqual((outcome.exit_code, len(outcome.jobs)), (0, 3), outcome.stderr)


class TestWhatQaboardIsTold(QaBatchTestCase):
  def test_the_batch(self):
    outcome = self.batch('--runner=local', '--tuning-search', '{"parameter_search": {"a": [1]}}', qa_args=('--label', 'mine'),
                         env={'BUILD_URL': 'https://ci.example.com/1'})
    command = outcome.command()
    self.assertEqual(command['argv'][0], 'qa')
    self.assertEqual((command['runner'], command['raw_batch_label'], command['job_url']), ('local', 'mine', 'https://ci.example.com/1'))
    self.assertEqual(command['tuning_search'], {'parameter_search': {'a': [1]}})
    self.assertEqual(command['batches_snapshot']['batches'], ['images'])
    self.assertRegex(command['command_created_at_datetime'], r'^\d{4}-\d\d-\d\dT[\d:.]+$')
    self.assertNotIn('notify', command)
    # started from a terminal: its log, in the batch's folder, has the id of the command
    self.assertIn(command['id'][:8], command['log'])

  def test_notifications(self):
    notification = {'recipient': 'me@example.com'}
    outcome = self.batch('--runner=local', env={'QA_NOTIFY': 'email'}, answers=lambda object_type, _: {'notification': notification} if object_type == 'batch' else {})
    self.assertEqual(outcome.command()['notify'], {'channel': 'email', 'batches': ['images']})
    self.assertIn('QA-Board will email me@example.com when the runs end', outcome.stderr)
    outcome = self.batch('--runner=local', env={'QA_NOTIFY': 'email'}, offline=True)
    self.assertIn('QA_NOTIFY: QA-Board can only email you about runs it knows', outcome.stderr)
    # only asked for in a dry run: nothing to say
    self.assertNotIn('QA_NOTIFY', self.batch('--list', env={'QA_NOTIFY': 'email'}, offline=True).stderr)

  def test_no_notification_without_runs(self):
    outcome = self.batch('--runner=local', '--action-on-existing=skip', known=self.known_runs({}, {}, {}), env={'QA_NOTIFY': 'email'},
                         answers=lambda *_: {'notification': {'recipient': 'me@example.com'}})
    self.assertEqual((outcome.exit_code, outcome.jobs), (0, []), outcome.stderr)
    self.assertNotIn('will email', outcome.stderr)

  def test_hidden_batches(self):
    """QA_BATCH_COMMAND_HIDE_LOGS, for `qa optimize`: QA-Board is told of the runs only"""
    outcome = self.batch('--runner=local', env={'QA_BATCH_COMMAND_HIDE_LOGS': '1'})
    self.assertNotIn('tell QA-Board: batch', outcome.names())
    self.assertEqual(outcome.names().count('stop if QA-Board refused results'), 2)
    self.assertEqual(outcome.names().count('tell QA-Board: output'), 3)

  def test_the_runs(self):
    outcome = self.batch('--runner=local', '--tuning-search', '{"parameter_search": {"a": [1, 2]}}')
    runs = outcome.of('tell QA-Board: output')
    self.assertEqual([(run['rel_input_path'], run['extra_parameters']) for run in runs], [(path, {'a': a}) for path in INPUTS for a in (1, 2)])
    for run, job in zip(runs, outcome.jobs):
      self.assertTrue(run['is_pending'])
      self.assertEqual(run['output_directory'], job.run_context.output_dir)
      self.assertEqual(run['data'], {'job_options': job.run_context.job_options, 'root_command_id': outcome.command()['id']})

  def test_dask(self):
    outcome = self.batch('--runner=dask', config={'runners': {'dask': {'scheduler_address': 'tcp://host:1'}}})
    self.assertEqual({k: outcome.command().get(k) for k in ('scheduler_address', 'cluster_type', 'kubernetes')},
                     {'scheduler_address': 'tcp://host:1', 'cluster_type': 'lsf', 'kubernetes': None})
    runners = {'dask': {'cluster': {'type': 'kubernetes'}}, 'kubernetes': {'namespace': 'algo', 'context': 'dev'}}
    outcome = self.batch('--runner=dask', config={'runners': runners})
    self.assertEqual({k: outcome.command().get(k) for k in ('scheduler_address', 'cluster_type', 'kubernetes')},
                     {'scheduler_address': None, 'cluster_type': 'kubernetes', 'kubernetes': {'namespace': 'algo', 'context': 'dev'}})

  def test_kubernetes(self):
    outcome = self.batch('--runner=kubernetes', config={'runners': {'kubernetes': {'namespace': 'algo', 'context': 'dev', 'image': 'qa:1'}}})
    self.assertEqual({k: outcome.command().get(k) for k in ('namespace', 'context')}, {'namespace': 'algo', 'context': 'dev'})


class TestRunnerOptions(QaBatchTestCase):
  """What each runner is given: from qaboard.yaml, unless the command line says otherwise"""
  def options(self, *args, **kwargs):
    outcome = self.batch(*args, **kwargs)
    self.assertEqual(outcome.exit_code, 0, outcome.stderr)
    options = outcome.job_options()
    if 'batch_dir' in options:
      self.assertTrue(Path(options.pop('batch_dir')).is_absolute())
    return options

  def test_every_option_of_a_runner_is_used(self):
    """`batch` takes them as **runner_params: one that runner_options.py doesn't know would be ignored"""
    used = {*runner_options.LOCAL_OPTIONS, *runner_options.LSF_OPTIONS, *runner_options.DASK_OPTIONS}
    of_batch = inspect.signature(qa_module.batch.callback).parameters
    of_decorators = {'as_json', 'list_batches', 'show_params', 'params_changes', 'run_on'}
    self.assertEqual({param.name for param in qa_module.batch.params} - {*of_batch, *of_decorators}, used)
    self.assertEqual({option for title, options, *_ in qa_module.BATCH_HELP_SECTIONS if '(--runner ' in title for option in options}, used)

  def test_local(self):
    here = str(self.project_dir)
    self.assertEqual(self.options('--runner=local'), {'type': 'local', 'concurrency': -1, 'timeout': 0, 'cwd': here})
    self.assertEqual(self.options('--runner=local', '--local-concurrency=2', '--local-timeout=60'), {'type': 'local', 'concurrency': 2, 'timeout': 60, 'cwd': here})

  def test_celery(self):
    self.assertEqual(self.options('--runner=celery'), {'type': 'celery', 'cwd': str(self.project_dir)})

  lsf = {'queue': 'q', 'priority': 3, 'max_threads': 4, 'max_memory': 1000, 'resources': 'rusage[x=1]', 'options': '-W 1:00', 'concurrency': 5}

  def test_lsf(self):
    always = {'type': 'lsf', 'user': config_module.user}
    self.assertEqual(self.options(config={'runners': {'lsf': {}}}), {
      **always, 'project': 'user/sample_project', 'queue': None, 'priority': None, 'max_threads': 0, 'max_memory': 0, 'resources': None, 'options': None, 'concurrency': 0})
    config = {'runners': {'lsf': {**self.lsf, 'project': 'theirs', 'concurrency_strategy': 'array'}}}
    self.assertEqual(self.options(config=config), {**always, **self.lsf, 'project': 'theirs', 'concurrency_strategy': 'array'})
    given = {'queue': 'other', 'priority': 1, 'max_threads': 2, 'max_memory': 3, 'resources': 'r', 'options': '-x', 'concurrency': 6}
    args = [f"--lsf-{name.replace('_', '-')}={value}" for name, value in given.items()]
    self.assertEqual(self.options(*args, config=config), {**always, **given, 'project': 'theirs', 'concurrency_strategy': 'array'})

  def test_a_batchs_own_options(self):
    """In the batches file: over qaboard.yaml's, under the command line's"""
    with tempfile.TemporaryDirectory() as tmp:
      batches_file = Path(tmp) / 'batches.yaml'
      batches_file.write_text(yaml.dump({'mine': {**images, 'lsf': {'queue': 'batch', 'max_memory': 7, 'user': 'other'}}}))
      outcome = self.qa('batch', '--batches-file', str(batches_file), 'mine', '--lsf-max-memory=9', config={'runners': {'lsf': self.lsf}})
      options = outcome.job_options()
      self.assertEqual((options['queue'], options['max_memory'], options['user'], options['priority']), ('batch', 9, config_module.user, 3))

  def test_dask(self):
    lsf = {**self.lsf, 'project': 'theirs'}
    self.assertEqual(self.options('--runner=dask', config={'runners': {'dask': {'cluster': {'type': 'lsf'}, 'concurrency': 2}, 'lsf': lsf}}), {
      'type': 'dask', 'cluster': {'type': 'lsf'}, 'concurrency': 2,
      'lsf': {'project': 'theirs', 'queue': 'q', 'resources': 'rusage[x=1]', 'max_memory': 1000, 'options': '-W 1:00'}})
    kubernetes = {'namespace': 'algo', 'image': 'qa:1', 'queue': 'q'}
    options = self.options('--runner=dask', '--dask-concurrency=8', config={'runners': {'dask': {'cluster': {'type': 'kubernetes'}, 'concurrency': 2}, 'kubernetes': kubernetes}})
    self.assertEqual(options, {
      'type': 'dask', 'cluster': {'type': 'kubernetes'}, 'concurrency': 8, 'lsf': {'project': 'user/sample_project'},
      'kubernetes': {'namespace': 'algo', 'image': 'qa:1', 'project': 'user/sample_project', 'commit': config_module.commit_id}})

  def test_kubernetes(self):
    options = self.options('--runner=kubernetes', config={'runners': {'kubernetes': {'namespace': 'algo', 'image': 'qa:{commit}', 'user': 'ignored'}}})
    self.assertEqual(options, {
      'type': 'kubernetes', 'namespace': 'algo', 'image': 'qa:{commit}', 'user': config_module.user, 'project': 'user/sample_project',
      'commit': config_module.commit_id, 'repo_root': str(self.project_dir)})

  def runs_file(self, *job_options):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    path = Path(tmp.name) / 'runs.json'
    path.write_text(json.dumps({'runs': [
      {'input_path': input_path, 'database': str(self.project_dir), 'job_options': options} for input_path, options in zip(INPUTS, job_options)
    ]}))
    return str(path)

  def test_runs_done_again(self):
    """With the runner and options they had, unless they're given"""
    runs_file = self.runs_file({'type': 'lsf', 'queue': 'theirs', 'user': 'them', 'max_memory': 5}, {'type': 'lsf', 'queue': 'second'})
    def redo(*args):
      seen = []
      outcome = self.qa('batch', '--runs-file', runs_file, *args, start=lambda group: seen.append((group.job_options, group.split_by_job_options)))
      self.assertEqual(outcome.exit_code, 0, outcome.stderr)
      self.assertNotIn('batches_snapshot', outcome.command())
      ((group_options, split),) = seen
      self.assertFalse(split)
      keys = ('type', 'queue', 'user', 'max_memory')
      return [{k: options.get(k) for k in keys} for options in (group_options, *(job.run_context.job_options for job in outcome.jobs))]
    user = config_module.user
    self.assertEqual(redo(), [
      {'type': 'lsf', 'queue': 'theirs', 'user': user, 'max_memory': 5},
      {'type': 'lsf', 'queue': 'theirs', 'user': user, 'max_memory': 5},
      {'type': 'lsf', 'queue': 'second', 'user': user, 'max_memory': 0}])
    self.assertEqual({options['queue'] for options in redo('--lsf-queue=mine')}, {'mine'})
    # --runner is only an answer to another question when it isn't the default runner
    self.assertEqual({options['type'] for options in redo('--runner=local')}, {'lsf'})
    self.assertEqual(redo('--runner=celery'), [{'type': 'celery', 'queue': None, 'user': None, 'max_memory': None}] * 3)

  def test_dask_runs_done_again(self):
    runs_file = self.runs_file({'type': 'dask', 'scheduler_address': 'tcp://theirs:1', 'cluster': {'type': 'local'}})
    outcome = self.qa('batch', '--runs-file', runs_file, config={'runners': {'default': 'local', 'dask': {'scheduler_address': 'tcp://ours:1'}}})
    self.assertEqual((outcome.command()['scheduler_address'], outcome.command()['cluster_type']), ('tcp://theirs:1', 'local'))


class TestCiStatus(QaBatchTestCase):
  """The commit's status on the git host links to the results"""
  host = SimpleNamespace(token='x')

  def status(self, *args, **kwargs):
    outcome = self.batch('--runner=local', *args, **{'ci': True, 'host': self.host, **kwargs})
    self.assertEqual(outcome.names().count('CI status'), 1, outcome.stderr)
    # after what the runs say, before the batch exits
    self.assertLess(outcome.names().index('storage quota') if '--no-wait' not in args else 0, outcome.names().index('CI status'))
    self.assertEqual(outcome.names()[-4:], ['CI status', 'stop if QA-Board refused results', 'local changes: restore', 'print url'])
    return outcome.of('CI status')[0]

  def test_status(self):
    from qaboard.api import qaboard_url
    page = f"{qaboard_url}/user/sample_project/commit/{config_module.commit_id}"
    self.assertEqual(self.status(), {'state': 'success', 'name': 'QA ', 'target_url': page, 'description': '3 results'})
    self.assertEqual(self.status(start=lambda group: True)['state'], 'failed')
    self.assertEqual({k: v for k, v in self.status(qa_args=('--label', 'nightly')).items() if k in ('name', 'target_url')},
                     {'name': 'QA  | nightly', 'target_url': f'{page}?batch=nightly'})

  def test_no_wait(self):
    # JobGroup.start returns True when it doesn't wait: the status is failed before the runs end
    self.assertEqual(self.status('--no-wait', start=lambda group: True)['state'], 'failed')

  def test_no_status(self):
    for kwargs in ({'ci': False}, {'host': None}, {'host': SimpleNamespace(token=None)}, {'env': {'QABOARD_TUNING': '1'}}):
      with self.subTest(kwargs):
        outcome = self.batch('--runner=local', **{'ci': True, 'host': self.host, **kwargs})
        self.assertEqual(outcome.exit_code, 0, outcome.stderr)
        self.assertNotIn('CI status', outcome.names())
    # every run was skipped
    outcome = self.batch('--runner=local', '--action-on-existing=skip', ci=True, host=self.host, known=self.known_runs({}, {}, {}, ci=True))
    self.assertEqual(outcome.jobs, [])
    self.assertNotIn('CI status', outcome.names())


if __name__ == '__main__':
  unittest.main()
