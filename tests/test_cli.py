import os
import shutil
import json
import re
import tempfile
from importlib import import_module
from pathlib import Path

import yaml
import unittest
import click
from contextlib import nullcontext
from click.testing import CliRunner

from qaboard._testing import reset_process_state
from tests.sample_project import forget_runs, lsf_tests, sample_project_class_fixture

os.environ['QA_TESTING'] = 'true'


def mock_environ(**env):
  from unittest import mock
  return mock.patch.dict(os.environ, env)

# Missing:
# - tests with --share
# - tests with CI=ON CI_COMMIT=XXXXXX


class TestQaCli(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    # a copy of qaboard/sample_project, committed in a git repository of its own, with a storage next to it
    database = str(Path())
    images = {'images': {
      "globs": ['*.jpg'],
      "inputs": ['cli_tests'],
      "database": {"linux": database, "windows": database},
      }
    }
    files = {'image.batches.yaml': yaml.dump(images)}
    cls.project_dir = sample_project_class_fixture(cls, files, QA_DATABASE=database, QA_OFFLINE='true')

  def setUp(self):
    forget_runs(self)
    # the qa CLI chdirs without restoring the cwd
    os.chdir(self.project_dir)
    self.addCleanup(reset_process_state)
    def qa_(*argv):
      # as in a new process: earlier commands, here or in other tests, kept nothing
      reset_process_state()
      import qaboard
      runner = CliRunner()
      # qa always shares results when it can (config.default_share): `--share` in these tests means a machine that can,
      # whose results go to the storage, without a server (QA_OFFLINE)
      from unittest import mock
      can_share = mock.patch('qaboard.qa.default_share', return_value=(True, None)) if '--share' in argv else nullcontext()
      with can_share:
        result = runner.invoke(qaboard.qa, argv, obj={}, auto_envvar_prefix='QA', color=False)
      if result.exception:
        print("EXCEPTION: ", result.exception)
      if result.exc_info and result.exception:
        import traceback
        exc_type, exc_value, exc_traceback = result.exc_info
        click.secho(''.join(traceback.format_exception(exc_type, exc_value, exc_traceback)), fg='red')
        # traceback.print_exception(exc_type, exc_value, exc_traceback)
        # traceback.print_tb(exc_traceback)
      if result.exit_code:
        print("EXIT CODE:", result.exit_code)
        print('stdout:', result.stdout)
        try:
          print('stderr:', result.stderr)
        except:
          pass
      return result
    self.qa = qa_


  def test_help(self):
    result = self.qa('--help')
    assert result.exit_code == 0
    assert 'Usage:' in result.output

  def test_batch_help(self):
    result = self.qa('batch', '--help')
    assert result.exit_code == 0
    # joblib's n_jobs=-1 uses all CPUs
    assert '-1=one per CPU' in ' '.join(result.output.split())
    # options by section, each runner's apart, each option once
    qa_module = import_module('qaboard.qa')
    titles = [title for title, *_ in qa_module.BATCH_HELP_SECTIONS]
    lines = result.output.splitlines()
    self.assertEqual([line[:-1] for line in lines if line[:-1] in titles], titles)
    self.assertIn('Options:', lines)
    self.assertLess(lines.index('LSF runner (--runner lsf):'), next(i for i, line in enumerate(lines) if line.strip().startswith('--lsf-queue')))
    command = qa_module.qa.commands['batch']
    in_sections = [name for _, names, *_ in qa_module.BATCH_HELP_SECTIONS for name in names]
    self.assertEqual(len(in_sections), len(set(in_sections)))
    self.assertLessEqual(set(in_sections), {p.name for p in command.params})
    for param in command.params:
      if isinstance(param, click.Option) and not param.hidden:
        row = re.compile(rf'^  (-[\w-]+, )*{re.escape(max(param.opts, key=len))}( |$)')
        self.assertEqual(sum(bool(row.match(line)) for line in lines), 1, param.opts)

  def test_run(self):
    result = self.qa('run', '-i', 'cli_tests/a.jpg', 'echo "{input_path} => {output_dir}"')
    assert result.exit_code == 0
    assert 'a.jpg =>' in result.output
    # the metrics, as JSON on the last line of stdout
    metrics = json.loads(result.stdout.splitlines()[-1])
    self.assertIs(metrics['is_failed'], False)
    self.assertIn('compute_time', metrics)
    self.assertEqual(metrics['output_size'], 0)
    # the sample shows how to declare metrics in code: `qa init` copies it
    # what qa writes in the folder meanwhile doesn't count: system.series.json, and the file that replaces it
    result = self.qa('run', '-i', 'cli_tests/a.jpg', 'echo hello > out.txt; echo {{}} > .system.series.json.x1y2; echo {{}} > system.series.json')
    output_dir = Path(self.qa('get', '-i', 'cli_tests/a.jpg', 'output_dir').output.strip())
    size = len((output_dir / 'out.txt').read_bytes())
    self.assertEqual(json.loads(result.stdout.splitlines()[-1])['output_size'], size / 1e6)
    self.assertEqual(json.loads((output_dir / 'metrics_definitions.json').read_text())['output_size'],
                     {"label": "Output size", "suffix": " MB", "smaller_is_better": True})
    result = self.qa('run', '-i', '/dev/null', 'echo "{input_path} => {output_dir}"')
    assert result.exit_code == 0
    assert '/dev/null =>' in result.output
    self.assertIs(json.loads(result.stdout.splitlines()[-1])['is_failed'], False)

  def test_get(self):
    result = self.qa('get', '-i', 'cli_tests/a.jpg', 'output_dir')
    assert result.exit_code == 0, result.output
    output_dir = result.stdout.splitlines()[-1]
    result = self.qa('get', '-i', 'cli_tests/a.jpg', '--json', 'output_dir')
    assert result.exit_code == 0, result.output
    self.assertEqual(json.loads(result.stdout), output_dir)
    result = self.qa('get', '--json', 'configurations')
    assert result.exit_code == 0, result.output
    self.assertIsInstance(json.loads(result.stdout), list)
    result = self.qa('get', '--json', 'not_a_variable')
    self.assertEqual(result.exit_code, 1)
    self.assertEqual(result.stdout, '')

  def test_postprocess_exit_code_and_metrics(self):
    """qa postprocess prints the metrics as JSON, and exits with 1 when the run failed, like qa run"""
    import tempfile
    from types import SimpleNamespace
    from unittest import mock
    qa_module = import_module('qaboard.qa') # qaboard.qa is the click command
    for is_failed, exit_code in ((False, 0), (True, 1)):
      entrypoint = SimpleNamespace(postprocess=lambda metrics, context, is_failed=is_failed: {"score": 0.5, "nan": float('nan'), "is_failed": is_failed})
      with tempfile.TemporaryDirectory() as tmp, \
           mock.patch.object(qa_module, 'entrypoint_module', return_value=entrypoint), \
           mock.patch.object(qa_module, 'notify_qa_database'):
        result = self.qa('postprocess', '-i', 'cli_tests/a.jpg', '-o', tmp)
        self.assertEqual(result.exit_code, exit_code, result.output)
        # strict JSON: NaN is null, as sent to the server
        self.assertEqual(json.loads(result.stdout.splitlines()[-1], parse_constant=self.fail), {"score": 0.5, "nan": None, "is_failed": is_failed})
        self.assertEqual('The run has failed.' in result.stderr, is_failed)

  def shared_output_dir(self, *qa_args):
    result = self.qa('--share', *qa_args, 'get', '-i', 'cli_tests/a.jpg', 'output_dir')
    assert result.exit_code == 0, result.output
    return Path(result.stdout.splitlines()[-1])

  def test_shared_runs_done_again_get_a_new_directory(self):
    """Results saved in the storage are not replaced in place (qaboard/attempts.py), also offline"""
    import tempfile
    with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage):
      first = self.shared_output_dir()
      assert Path(storage) / 'me' in first.parents
      for attempt in (1, 2, 3):
        result = self.qa('--share', 'run', '-i', 'cli_tests/a.jpg', f'echo "attempt {attempt}" > "{{output_dir}}/out.txt"')
        assert result.exit_code == 0, result.output
        output_dir = self.shared_output_dir()
        assert output_dir == (first if attempt == 1 else first.with_name(f'{first.name}_attempt{attempt}'))
        assert f"Outputs: {output_dir}\n" in click.unstyle(result.output)
        assert (output_dir / 'out.txt').read_text().strip() == f'attempt {attempt}'
        assert json.loads((output_dir / 'manifest.outputs.json').read_text()).keys() >= {'out.txt', 'run.json'}
      # the previous attempts' files are removed, the first attempt's directory says where the run is
      assert [p.name for p in first.iterdir()] == ['latest_attempt.txt']
      assert (first / 'latest_attempt.txt').read_text() == '3\n'
      assert not first.with_name(f'{first.name}_attempt2').exists()
      # but their logs are kept with the latest attempt's, and listed with its files
      for previous in (1, 2): # logs start with the command that ran
        assert f'attempt {previous}' in (output_dir / f'log.attempt{previous}.txt').read_text()
      assert 'attempt 2' not in (output_dir / 'log.txt').read_text()
      assert json.loads((output_dir / 'manifest.outputs.json').read_text()).keys() >= {'log.attempt1.txt', 'log.attempt2.txt'}
      # later commands find the latest attempt
      result = self.qa('--share', 'postprocess', '-i', 'cli_tests/a.jpg')
      assert f"Outputs: {output_dir}\n" in click.unstyle(result.output)
      # --keep-previous continues in the latest attempt's directory, with its files
      samples = lambda: json.loads((output_dir / 'system.series.json').read_text())['series']['memory_mb']['points']
      before = samples()
      result = self.qa('--share', 'run', '-i', 'cli_tests/a.jpg', '--keep-previous', 'cat "{output_dir}/out.txt"')
      assert result.exit_code == 0, result.output
      assert self.shared_output_dir() == output_dir
      assert (output_dir / 'out.txt').read_text().strip() == 'attempt 3'
      assert samples() > before, "the earlier samples of what it used of its machine are kept"
      # projects can opt out: the run is done again in place
      with mock_environ(QA_RERUNS='in-place'):
        result = self.qa('--share', 'run', '-i', 'cli_tests/a.jpg', 'echo "in place" > "{output_dir}/out.txt"')
        assert result.exit_code == 0, result.output
        assert self.shared_output_dir() == output_dir
        assert (output_dir / 'out.txt').read_text().strip() == 'in place'

  def test_local_runs_are_done_again_in_place(self):
    """Runs saved in the working directory keep their path: people's editors and viewers are open on it"""
    from tests.environment import on_a_laptop
    # in CI, runs are saved in the storage, like shared runs
    with on_a_laptop():
      result = self.qa('get', '-i', 'cli_tests/a.jpg', 'output_dir')
      output_dir = Path(result.stdout.splitlines()[-1])
      assert Path('output').resolve() in output_dir.resolve().parents
      self.addCleanup(shutil.rmtree, output_dir, ignore_errors=True)
      for attempt in (1, 2):
        result = self.qa('run', '-i', 'cli_tests/a.jpg', f'echo "attempt {attempt}" > "{{output_dir}}/out.txt"')
        assert result.exit_code == 0, result.output
        assert (output_dir / 'out.txt').read_text().strip() == f'attempt {attempt}'
      assert not (output_dir / 'latest_attempt.txt').exists()
      assert not output_dir.with_name(f'{output_dir.name}_attempt2').exists()

  def test_batch_reserves_the_directories_of_the_runs_it_starts(self):
    """`qa batch` says where runs will be before they start, and their `qa run` uses the same directory"""
    import tempfile
    batch = ('--share', 'batch', '--batches-file', 'image.batches.yaml', 'images')
    def output_dirs(*args):
      result = self.qa(*batch, '--list-output-dirs', *args)
      assert result.exit_code == 0, result.output
      return [Path(d) for d in result.stdout.splitlines()[-3:]]
    with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage, QA_BATCH_QUIET='true'):
      first = output_dirs()
      # listing reserves nothing
      assert not any(d.exists() for d in first)
      self.qa('--share', 'run', '-i', 'cli_tests/a.jpg', 'echo first')
      started = []
      def start_jobs(jobs, job_options, blocking=True):
        started.extend(job.run_context.output_dir for job in jobs)
      from unittest import mock
      with mock.patch('qaboard.runners.local.LocalRunner.start_jobs', side_effect=start_jobs):
        result = self.qa(*batch)
      # a.jpg ran before: it gets a new directory, the others their first
      a_again = first[0].with_name(f'{first[0].name}_attempt2')
      assert started == [a_again, first[1], first[2]], result.output
      assert (first[0] / 'latest_attempt.txt').read_text() == '2\n'
      assert output_dirs() == started
      # the job's `qa run` finds the directory its batch reserved, and removes the previous attempt's files
      result = self.qa('--share', 'run', '-i', 'cli_tests/a.jpg', 'echo again > "{output_dir}/out.txt"')
      assert f"Outputs: {a_again}\n" in click.unstyle(result.output)
      assert [p.name for p in first[0].iterdir()] == ['latest_attempt.txt']
      # runs that only do the postprocessing again stay where they are
      with mock.patch('qaboard.runners.local.LocalRunner.start_jobs', side_effect=start_jobs):
        started.clear()
        self.qa(*batch, '--action-on-existing', 'postprocess')
      assert started[0] == a_again
      assert (first[0] / 'latest_attempt.txt').read_text() == '2\n'

  def test_batch_list_and_save_runs_say_where_runs_are(self):
    """
    --list says where the runs the batch would start would be saved, and where those it would skip are.
    --save-runs writes where they were saved, once they ran: e.g. for the scripts of a pipeline's next steps.
    """
    import tempfile
    from unittest import mock
    batch = ('--share', 'batch', '--batches-file', 'image.batches.yaml', 'images')
    def listed(*args):
      result = self.qa(*batch, '--list', *args)
      assert result.exit_code == 0, result.output
      return json.loads(result.stdout)
    with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage, QA_BATCH_QUIET='true'):
      first = [Path(run['output_dir']) for run in listed()]
      self.qa('--share', 'run', '-i', 'cli_tests/a.jpg', 'echo first')
      # a.jpg ran: done again, it would be in a new directory. Listing reserves nothing
      a_again = first[0].with_name(f'{first[0].name}_attempt2')
      assert [Path(run['output_dir']) for run in listed()] == [a_again, first[1], first[2]]
      assert not (first[0] / 'latest_attempt.txt').exists()
      assert [run['skipped'] for run in listed()] == [False, False, False]
      # skipped, a.jpg stays where it is
      runs = listed('--action-on-existing', 'skip')
      assert [(Path(run['output_dir']), run['skipped']) for run in runs] == [(first[0], True), (first[1], False), (first[2], False)]
      assert 'command' in runs[1] and runs[0]['command'] is None

      started = []
      def start_jobs(jobs, job_options, blocking=True):
        started.extend(job.run_context.output_dir for job in jobs)
      saved = Path(storage) / 'pipeline' / 'runs.json'
      with mock.patch('qaboard.runners.local.LocalRunner.start_jobs', side_effect=start_jobs):
        result = self.qa(*batch, '--save-runs', str(saved))
      # the batch starts its runs where --list said
      assert started == [a_again, first[1], first[2]], result.output
      runs = json.loads(saved.read_text())
      assert [Path(run['output_dir']) for run in runs] == started
      assert [run['skipped'] for run in runs] == [False, False, False]
      assert {'input_path', 'configurations', 'extra_parameters', 'platform', 'database'} <= set(runs[0])

  @unittest.skipIf(os.name == 'nt', "no SIGTERM")
  @unittest.skipIf(os.name != 'posix', 'on Windows, log.txt has only what Python prints')
  def test_run_logs_what_executables_print(self):
    """log.txt has what the executables a run starts write themselves, not only what python prints"""
    import sys
    import tempfile
    import subprocess
    with tempfile.TemporaryDirectory() as tmp:
      output_dir = Path(tmp) / 'output'
      command = [sys.executable, '-c', 'from qaboard.qa import main; main()', 'run', '-i', 'cli_tests/a.jpg', '-o', str(output_dir),
                 # what the shell prints isn't in the command: $((6*7))
                 'echo stdout-$((6*7)); echo stderr-$((6*7)) >&2']
      env = {k: v for k, v in os.environ.items() if k != 'QA_NO_STREAM_REDIRECT'}
      process = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8', env=env, timeout=60)
      self.assertEqual(process.returncode, 0, process.stdout)
      log = (output_dir / 'log.txt').read_text()
      # still printed, once
      self.assertEqual(process.stdout.count('stdout-42'), 1, process.stdout)
      self.assertIn('stdout-42\nstderr-42\n', log)
      self.assertIn('{"compute_time": ', log)

  def test_aborted_run_is_failed(self):
    """LSF sends SIGINT then SIGTERM when users bkill the job or it uses too much memory: the run says it failed"""
    import sys
    import time
    import signal
    import tempfile
    import subprocess
    for signo in (signal.SIGINT, signal.SIGTERM):
      with tempfile.TemporaryDirectory() as tmp:
        output_dir = Path(tmp) / 'output'
        command = [sys.executable, '-c', 'from qaboard.qa import main; main()', 'run', '-i', 'cli_tests/a.jpg', '-o', str(output_dir), 'sleep 30']
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8')
        try:
          log = output_dir / 'log.txt'
          deadline = time.time() + 30
          # what run() prints first: the header, with the command, comes before qa catches interrupts
          while not (log.exists() and 'Edit qa/main.py' in log.read_text()) and time.time() < deadline:
            time.sleep(0.1)
          process.send_signal(signo)
          output, _ = process.communicate(timeout=20)
        finally:
          process.kill()
        self.assertEqual(process.returncode, 1, output)
        self.assertIn('The run was aborted', output)
        self.assertEqual('stopped by SIGTERM after' in output, signo == signal.SIGTERM, output)
        self.assertEqual(json.loads((output_dir / 'metrics.json').read_text()), {"is_failed": True})

  def test_aborted_run_updates_qaboard(self):
    from unittest import mock
    from qaboard.run import RunContext
    import tempfile
    qa_module = import_module('qaboard.qa') # qaboard.qa is the click command
    with tempfile.TemporaryDirectory() as tmp_dir:
      tmp = Path(tmp_dir)
      (tmp / 'metrics.json').write_text(json.dumps({"is_failed": False, "partial": 1}))
      run_context = RunContext(type='default', input_path=Path('a.jpg'), database=Path(), output_dir=tmp, configurations=[], platform='linux')
      with mock.patch.object(qa_module, 'notify_qa_database') as notify:
        qa_module.mark_aborted(run_context)
      self.assertEqual(json.loads((tmp / 'metrics.json').read_text()), {"is_failed": True, "partial": 1})
    self.assertEqual(notify.call_count, 1)
    self.assertEqual({k: notify.call_args.kwargs[k] for k in ('is_failed', 'is_pending', 'is_running')}, {'is_failed': True, 'is_pending': False, 'is_running': False})
    self.assertEqual(notify.call_args.kwargs['metrics'], {"is_failed": True, "partial": 1})

  def test_runs_returning_numpy_metrics(self):
    """np.float32 isn't JSON: the run used to crash after its work was done, and QA-Board showed it running"""
    import tempfile
    import numpy as np
    from types import SimpleNamespace
    from unittest import mock
    qa_module = import_module('qaboard.qa') # qaboard.qa is the click command
    entrypoint = SimpleNamespace(run=lambda context: {"loss": np.float32(0.5), "frames": np.int64(3), "curve": np.arange(2), "ratio": float("nan"), "is_failed": False})
    with tempfile.TemporaryDirectory() as tmp, \
         mock.patch.object(qa_module, 'entrypoint_module', return_value=entrypoint), \
         mock.patch.object(qa_module, 'notify_qa_database') as notify:
      output_dir = Path(tmp)
      # the project's code wrote it half
      (output_dir / 'metrics.json').write_text('{"partial": ')
      result = self.qa('run', '-i', 'cli_tests/a.jpg', '-o', tmp)
      assert result.exit_code == 0, result.output
      metrics = json.loads((output_dir / 'metrics.json').read_text(), parse_constant=self.fail)
      self.assertEqual({k: metrics[k] for k in ('loss', 'frames', 'curve', 'ratio', 'is_failed')}, {"loss": 0.5, "frames": 3, "curve": [0, 1], "ratio": None, "is_failed": False})

  def test_metrics_written_by_a_program(self):
    """metrics.json says the values with how to show them, in any language. What run() returns wins, value by value"""
    import tempfile
    from types import SimpleNamespace
    from unittest import mock
    from qaboard.metrics import Metric, define_metric
    from qaboard._testing import reset_process_state
    self.addCleanup(reset_process_state)
    qa_module = import_module('qaboard.qa') # qaboard.qa is the click command
    def run(context):
      (context.output_dir / 'metrics.json').write_text(json.dumps({
        "psnr": {"value": 31.2, "label": "PSNR", "suffix": " dB", "smaller_is_better": False, "key": True},
        "latency": {"p50": 3, "p99": {"value": 12, "suffix": " ms"}},
        "ap": {"cat": 0.5}, "frames": 1, "params": {"model": "v2"},
      }))
      define_metric("ap/*", suffix="%", scale=100)
      return {"frames": Metric(240, label="Frames"), "ap": {"dog": 0.7}, "is_failed": False}
    with tempfile.TemporaryDirectory() as tmp, \
         mock.patch.object(qa_module, 'entrypoint_module', return_value=SimpleNamespace(run=run)), \
         mock.patch.object(qa_module, 'notify_qa_database') as notify:
      result = self.qa('run', '-i', 'cli_tests/a.jpg', '-o', tmp)
      assert result.exit_code == 0, result.output
      saved, definitions = (json.loads((Path(tmp) / name).read_text()) for name in ('metrics.json', 'metrics_definitions.json'))
      self.assertEqual({k: v for k, v in saved.items() if k not in ('compute_time', 'is_failed')}, {
        "psnr": 31.2, "latency/p50": 3, "latency/p99": 12, "ap/cat": 0.5, "ap/dog": 0.7, "frames": 240, "params": {"model": "v2"},
      })
      self.assertEqual({k: v for k, v in definitions.items() if k != 'compute_time'}, {
        "psnr": {"label": "PSNR", "suffix": " dB", "smaller_is_better": False, "key": True},
        "latency/p99": {"suffix": " ms"}, "ap/cat": {"suffix": "%", "scale": 100}, "ap/dog": {"suffix": "%", "scale": 100},
        "frames": {"label": "Frames"},
      })
      # people edit the file, then send it again: with the same rules
      (Path(tmp) / 'metrics.json').write_text(json.dumps({**saved, "psnr": {"value": 32, "label": "PSNR (Y)"}}))
      result = self.qa('sync', '-i', 'cli_tests/a.jpg', '-o', tmp)
      assert result.exit_code == 0, result.output
      sent = notify.call_args.kwargs
      self.assertEqual((sent['metrics']['psnr'], 'params' in sent['metrics']), (32, False))
      self.assertEqual(sent['metrics_definitions']['psnr'], {"label": "PSNR (Y)", "suffix": " dB", "smaller_is_better": False, "key": True})

  def test_runs_end_when_qa_fails_to_save_their_results(self):
    import tempfile
    from types import SimpleNamespace
    from unittest import mock
    qa_module = import_module('qaboard.qa') # qaboard.qa is the click command
    entrypoint = SimpleNamespace(run=lambda context: {"is_failed": False})
    with tempfile.TemporaryDirectory() as tmp, \
         mock.patch.object(qa_module, 'entrypoint_module', return_value=entrypoint), \
         mock.patch.object(qa_module, 'normalize', side_effect=RuntimeError("a bug")), \
         mock.patch.object(qa_module, 'mark_aborted') as mark_aborted:
      result = self.qa('run', '-i', 'cli_tests/a.jpg', '-o', tmp)
      self.assertNotEqual(result.exit_code, 0)
      self.assertIsInstance(result.exception, RuntimeError)
      # it says the run failed, in metrics.json and to QA-Board (test_aborted_run_updates_qaboard)
      mark_aborted.assert_called_once()
      self.assertIn("could not save the run's results", mark_aborted.call_args.kwargs['message'])

  def test_runs_survive_an_upgrade_of_qaboard(self):
    """
    qaboard is upgraded in a shared environment while run() runs: what we import after it is the new version's, and
    fails with the modules we loaded before. So everything is loaded before run().
    Except qaboard.idb, loaded only where a site's idb_client is installed: results are already sent, and if it fails
    qa only warns.
    """
    import subprocess
    import sys
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
      project = Path(tmp)
      (project / 'a.txt').write_text('')
      (project / 'qaboard.yaml').write_text(yaml.dump({
        "project": {"name": "group/upgraded", "entrypoint": "main.py"},
        "inputs": {"globs": "*.txt", "database": {"linux": tmp, "windows": tmp}},
      }))
      for name, ending in (('returns', 'return {"loss": 0.5}'), ('raises', 'raise ValueError("oops")')):
        (project / 'main.py').write_text(f"""
import atexit, sys
def run(context):
  before = set(sys.modules)
  atexit.register(lambda: print("LATE", *sorted(m for m in set(sys.modules) - before if m.startswith("qaboard") and m != "qaboard.idb"), file=sys.__stderr__))
  {ending}
def postprocess(metrics, context):
  return {{**metrics, "score": 1}}
""")
        env = {k: v for k, v in os.environ.items() if not k.startswith('QA')}
        env['PYTHONPATH'] = str(Path(__file__).resolve().parent.parent)
        done = subprocess.run([sys.executable, '-m', 'qaboard', '--offline', 'run', '-i', 'a.txt'], cwd=tmp, env=env, capture_output=True, text=True, timeout=60)
        late = [line for line in done.stderr.splitlines() if line.startswith('LATE')]
        self.assertEqual(late, ['LATE'], f"run() {name}: add those modules to USED_AT_THE_END in qaboard/qa.py\n{done.stderr}")

  def test_run_saves_the_definitions_of_its_metrics(self):
    """Metric(...) definitions outlive the run: qa sync, and qa postprocess which doesn't call run(), still have them"""
    import tempfile
    from types import SimpleNamespace
    from unittest import mock
    from qaboard.metrics import Metric
    qa_module = import_module('qaboard.qa') # qaboard.qa is the click command
    entrypoint = SimpleNamespace(run=lambda context: {"latency": Metric(12.0, suffix=" ms", smaller_is_better=True), "frames": 3, "is_failed": False})
    with tempfile.TemporaryDirectory() as tmp, \
         mock.patch.object(qa_module, 'entrypoint_module', return_value=entrypoint), \
         mock.patch.object(qa_module, 'notify_qa_database') as notify:
      output_dir = Path(tmp)
      result = self.qa('run', '-i', 'cli_tests/a.jpg', '-o', tmp)
      assert result.exit_code == 0, result.output
      metrics = json.loads((output_dir / 'metrics.json').read_text())
      self.assertEqual({k: metrics[k] for k in ('latency', 'frames')}, {"latency": 12.0, "frames": 3})
      # qa says how to show the run time it adds
      saved = {"latency": {"suffix": " ms", "smaller_is_better": True},
               "compute_time": {"label": "Run time", "short_label": "Run time", "suffix": " s", "smaller_is_better": True}}
      self.assertEqual(json.loads((output_dir / 'metrics_definitions.json').read_text()), saved)

      result = self.qa('postprocess', '-i', 'cli_tests/a.jpg', '-o', tmp)
      assert result.exit_code == 0, result.output
      self.assertEqual(json.loads((output_dir / 'metrics_definitions.json').read_text()), saved)

      result = self.qa('sync', '-i', 'cli_tests/a.jpg', '-o', tmp)
      assert result.exit_code == 0, result.output
      self.assertEqual(notify.call_args.kwargs['metrics_definitions'], saved)

  def test_run_in_ci_when_the_server_refuses_results(self):
    from unittest import mock
    from tests.test_auth import response
    config = import_module('qaboard.config')
    expired = response(401, {"error": "This token expired on 2026-09-01.", "reason": "token_expired"})
    env = {k: v for k, v in os.environ.items() if k not in ('QA_OFFLINE', 'QABOARD_TOKEN', 'QA_TOKEN')}
    with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(config, 'is_ci', True), \
         mock.patch('requests.Session.post', return_value=expired) as post:
      result = self.qa('run', '-i', 'cli_tests/a.jpg', 'echo "{input_path} => {output_dir}"')
    self.assertEqual(result.exit_code, 1)
    # the results would be lost: it doesn't run
    self.assertEqual(post.call_count, 1)
    self.assertNotIn('a.jpg =>', result.output)
    output = click.unstyle(result.output)
    self.assertIn('warning: QA-Board refused the results: This token expired on 2026-09-01.', output)
    self.assertEqual(output.strip().splitlines()[-2:], ['error: QA-Board refused the results (token_expired): they were not saved.',
                     f'hint: Set QABOARD_TOKEN to a valid token with the ingest scope for {Path(config.project).as_posix()}.'])

  def test_run_in_ci_when_the_server_never_gets_its_end(self):
    from unittest import mock
    qa_module = import_module('qaboard.qa')
    env = {k: v for k, v in os.environ.items() if k not in ('QA_OFFLINE',)}
    # the server took the run's start, then was away: notify_qa_database warned and gave up
    def notify(**kwargs):
      return {'id': 1} if kwargs.get('is_running') else None
    with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(qa_module, 'is_ci', True), \
         mock.patch.object(qa_module, 'notify_qa_database', side_effect=notify):
      # in a shared storage, the run keeps its files: a warning only
      result = self.qa('run', '-i', 'cli_tests/a.jpg', 'echo "{input_path} => {output_dir}"')
      self.assertEqual(result.exit_code, 0, result.output)
      # sent to the server, its results are lost
      with mock.patch('qaboard.config.uploads_files', True), mock.patch.object(qa_module, 'run_reporter', return_value=mock.MagicMock(files_sent=True, files_missing=0)):
        result = self.qa('run', '-i', 'cli_tests/a.jpg', 'echo "{input_path} => {output_dir}"')
    self.assertEqual(result.exit_code, 1, result.output)
    self.assertIn("QA-Board doesn't know how the run ended", result.output)

  def test_batch_in_ci_when_the_server_refuses_results(self):
    from unittest import mock
    from tests.test_auth import response
    config = import_module('qaboard.config')
    refused = response(403, {"error": "This server only accepts results sent with a token.", "reason": "ingest_token_required"})
    env = {k: v for k, v in os.environ.items() if k not in ('QA_OFFLINE', 'QABOARD_TOKEN', 'QA_TOKEN')}
    # qa.py binds is_ci when it's imported
    with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(config, 'is_ci', True), mock.patch.object(import_module('qaboard.qa'), 'is_ci', True), \
         mock.patch('requests.get', return_value=response(404, {"error": "Not found"})), \
         mock.patch('requests.Session.post', return_value=refused) as post:
      result = self.qa('batch', '--batches-file', 'image.batches.yaml', 'images', '--runner=local')
    self.assertEqual(result.exit_code, 1, result.output)
    # only the batch was sent, no run started
    self.assertEqual([c.args[0].rstrip('/').rsplit('/', 1)[-1] for c in post.call_args_list], ['batch'], result.output)
    self.assertNotIn('a.jpg =>', result.output)
    output = click.unstyle(result.output)
    self.assertEqual(output.count('This server only accepts results sent with a token.'), 1)
    self.assertEqual(output.strip().splitlines()[-2:], ['error: QA-Board refused the results (ingest_token_required): they were not saved.',
                     f'hint: Set QABOARD_TOKEN to a valid token with the ingest scope for {Path(config.project).as_posix()}.'])

  def test_batch_in_ci_names_the_runs_the_server_doesnt_have_entirely(self):
    """A run's `qa run` exits with 1 when its files didn't all arrive: the batch says which, and fails"""
    from unittest import mock
    self.qa('batch', '--batches-file', 'image.batches.yaml', 'images', '--list') # loads the modules
    qa_module, config = import_module('qaboard.qa'), import_module('qaboard.config')
    from qaboard.runners import JobGroup
    env = {k: v for k, v in os.environ.items() if k not in ('QA_OFFLINE',)}
    def start(jobs, **kwargs):
      jobs.failed_jobs, jobs.unsent_jobs = [], [(jobs[0], '2 files missing')]
      return config.is_ci
    for is_ci in (True, False):
      with self.subTest(is_ci=is_ci), mock.patch.dict(os.environ, env, clear=True), mock.patch.object(qa_module, 'is_ci', is_ci), mock.patch.object(config, 'is_ci', is_ci), \
           mock.patch.object(qa_module, 'get_outputs', return_value={}), mock.patch.object(qa_module, 'notify_qa_database', return_value={}), \
           mock.patch.object(JobGroup, 'start', start):
        result = self.qa('batch', '--batches-file', 'image.batches.yaml', 'images', '--runner=local')
      output = click.unstyle(result.output)
      self.assertEqual(result.exit_code, 1 if is_ci else 0, output)
      self.assertIn(f"{'error' if is_ci else 'warning'}: QA-Board doesn't have everything from 1 of ", output)
      self.assertRegex(output, r"a\.jpg .*2 files missing")

  def test_batch_does_runs_with_missing_files_again(self):
    """--action-on-existing=skip keeps the runs that passed, not those whose files didn't all reach the server"""
    from unittest import mock
    batch = ('batch', '--batches-file', 'image.batches.yaml', 'images', '--list')
    qa_module = import_module('qaboard.qa')
    for data, skipped in (({}, True), ({'files_missing': None}, True), ({'files_missing': 2}, False)):
      output = {'id': 1, 'is_pending': False, 'is_failed': False, 'data': data}
      with self.subTest(data=data), mock.patch('qaboard.config.uploads_files', True), mock.patch.object(qa_module, 'get_outputs', return_value={1: output}), \
           mock.patch('qaboard.api.matching_output', return_value=output):
        result = self.qa(*batch, '--action-on-existing=skip')
      self.assertEqual('"skipped": true' in result.output, skipped, result.output)

  def test_batch_tells_qaboard_about_its_runs_before_they_start(self):
    """The runs are sent several at a time (api.notify_runs): each job gets the id QA-Board gave its run"""
    from unittest import mock
    qa_module = import_module('qaboard.qa')
    from qaboard.runners import JobGroup
    env = {k: v for k, v in os.environ.items() if k not in ('QA_OFFLINE',)}
    def notify(object_type='output', **kwargs):
      return {} if object_type == 'batch' else {'id': f"id-of-{kwargs['rel_input_path']}"}
    started = []
    def start(jobs, **kwargs):
      started.extend(jobs)
      return False
    with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(qa_module, 'is_ci', True), mock.patch.object(qa_module, 'get_outputs', return_value={}), \
         mock.patch.object(qa_module, 'notify_qa_database', side_effect=notify) as notified, mock.patch.object(JobGroup, 'start', start):
      result = self.qa('batch', '--batches-file', 'image.batches.yaml', 'images', '--runner=local')
    self.assertEqual(result.exit_code, 0, result.output)
    sent = [c.kwargs for c in notified.call_args_list if c.kwargs.get('object_type', 'output') == 'output']
    self.assertEqual(len(sent), 3)
    self.assertTrue(all(run['is_pending'] for run in sent))
    self.assertEqual({job.id for job in started}, {f"id-of-{job.run_context.rel_input_path}" for job in started})
    self.assertEqual(len(started), 3)

  def test_batch_sends_a_snapshot_of_its_batches(self):
    """QA-Board keeps the batches as they ran, filtered to what ran, and how to run them again"""
    from unittest import mock
    qa_module = import_module('qaboard.qa')
    env = {k: v for k, v in os.environ.items() if k not in ('QA_OFFLINE',)}
    # we stop when the command is sent, before any run
    args = ('batch', '--batches-file', 'image.batches.yaml', 'images', '--tuning-search', '{"parameter_search": {"a": [1, 2]}}')
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('sys.argv', ['/venv/bin/qa', *args]), mock.patch.object(qa_module, 'is_ci', True), mock.patch.object(qa_module, 'get_outputs', return_value={}), \
         mock.patch.object(qa_module, 'notify_qa_database', side_effect=SystemExit(3)) as notify:
      result = self.qa(*args)
    self.assertEqual(result.exit_code, 3, result.output)
    command = next(iter(notify.call_args.kwargs['command'].values()))
    self.assertEqual(command['tuning_search'], {"parameter_search": {"a": [1, 2]}})
    snapshot = command['batches_snapshot']
    self.assertEqual(snapshot['batches'], ['images'])
    self.assertEqual(snapshot['names'], ['images'])
    self.assertEqual(snapshot['files'], ['image.batches.yaml'])
    self.assertIn('images', yaml.safe_load(snapshot['yaml']))
    self.assertEqual(snapshot['reproduce'], ['qa', 'batch', '--batches-file', 'batches.yaml', 'images', '--tuning-search', '{"parameter_search": {"a": [1, 2]}}'])

  def test_get(self):
    result = self.qa('get', 'commit_id')
    assert result.exit_code == 0

  def test_batch(self):
    result = self.qa('--dryrun', 'batch', 'cli_tests')
    assert result.exit_code == 0
    result = self.qa('--dryrun', 'batch', '/dev/null')
    assert result.exit_code == 0

  def test_batch_list(self):
    result = self.qa('--dryrun', 'batch', '--batches-file', 'image.batches.yaml', 'images', '--list')
    tests = json.loads(result.stdout)
    assert len(tests) == 3
    assert result.exit_code == 0

  def test_batch_list_batches(self):
    result = self.qa('batch', '--batches-file', 'image.batches.yaml', '--list-batches')
    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == ['images']
    result = self.qa('batch', '--list-batches', '--json')
    assert result.exit_code == 0, result.output
    batches = json.loads(result.stdout)['batches']
    assert {'name': 'ci', 'kind': 'batch'}.items() <= batches[0].items(), batches
    assert Path(batches[0]['file']).name == 'batches.yaml'

  def test_batch_json(self):
    """--json: a summary on stdout once the batch is done, what runs print on stderr"""
    from unittest import mock
    from tests.environment import on_a_laptop
    batch = ('batch', '--batches-file', 'image.batches.yaml', 'images', '--json')
    # as on a laptop: in CI, qa batch checks the folders of the runs, which our fake runner doesn't make
    with on_a_laptop():
      def start_jobs(jobs, job_options, blocking=True):
        print("what runs print")
        click.echo("on stdout")
        for job in jobs:  # like successful runs
          job.run_context.output_dir.mkdir(parents=True)
          made.append(job.run_context.output_dir)
          (job.run_context.output_dir / 'metrics.json').write_text('{"is_failed": false}')
      made: list[Path] = []
      try:
        with mock.patch('qaboard.runners.local.LocalRunner.start_jobs', side_effect=start_jobs):
          result = self.qa(*batch)
      finally:  # other tests find the runs' folders: they'd become attempts
        for directory in made:
          shutil.rmtree(directory)
    assert result.exit_code == 0, result.output
    summary = json.loads(result.stdout)
    assert 'what runs print' not in result.stdout and 'what runs print' in result.stderr
    assert {k: summary[k] for k in ('ok', 'exit_code', 'batch_label', 'label', 'shared', 'url', 'waited', 'dryrun')} == \
      {'ok': True, 'exit_code': 0, 'batch_label': 'default', 'label': 'default', 'shared': False, 'url': None, 'waited': True, 'dryrun': False}
    assert summary['counts'] == {'runs': 3, 'skipped': 0, 'missed': 0}
    assert sorted(Path(run['input_path']).name for run in summary['runs']) == ['a.jpg', 'b.jpg', 'c.jpg']
    assert {'output_dir', 'configurations', 'platform', 'skipped'} <= set(summary['runs'][0])
    # what each run returned
    assert [(run['is_failed'], run['metrics']) for run in summary['runs']] == [(False, {'is_failed': False})] * 3
    # failed runs: the same exit code, and the summary
    with mock.patch('qaboard.runners.job.JobGroup.start', return_value=True):
      result = self.qa(*batch)
    assert result.exit_code == 1
    summary = json.loads(result.stdout)
    assert (summary['ok'], summary['exit_code'], summary['counts']['runs']) == (False, 1, 3)
    # what --list prints is JSON already
    result = self.qa('--dryrun', *batch, '--list')
    assert len(json.loads(result.stdout)) == 3

  def test_run_never_deletes_other_runs_in_its_output(self):
    """`qa run --output` empties the folder first: not one that has other runs' folders"""
    with tempfile.TemporaryDirectory() as tmp:
      other = Path(tmp) / 'commit' / 'other-run'
      other.mkdir(parents=True)
      (other / 'run.json').write_text('{}')
      run = ['--offline', 'run', '-i', 'cli_tests/a.jpg', '--output', tmp]
      result = self.qa(*run, 'echo ok')
      assert result.exit_code == 1 and str(other) in result.output
      assert (other / 'run.json').exists() and os.listdir(tmp) == ['commit']
      assert self.qa(*run, '--keep-previous', 'echo ok').exit_code == 0
      assert (other / 'run.json').exists()

  def test_batch_list_output_dirs(self):
    result = self.qa('--dryrun', 'batch', '--batches-file', 'image.batches.yaml', 'images', '--list-output-dirs')
    output_dirs = result.stdout.splitlines()
    assert len(output_dirs) == 3
    assert result.exit_code == 0

  def test_batch_list_inputs(self):
    result = self.qa('--dryrun', 'batch', '--batches-file', 'image.batches.yaml', 'images', '--list-inputs')
    output_dirs = result.stdout.splitlines()
    assert len(output_dirs) == 3
    assert result.exit_code == 0

  def test_runs_of_collections_say_which_version_they_used(self):
    """qa batch sends the collection and its version with the runs it creates, without options on their command line"""
    from unittest import mock
    from tests.test_collections import FakeServer, resolved
    database = Path().resolve()
    batches = {'hard': {'collections': ['night/hard']}}
    with Path('collection.batches.yaml').open('w') as f:
      f.write(yaml.dump(batches))
    self.addCleanup(lambda: Path(self.project_dir / 'collection.batches.yaml').unlink(missing_ok=True))
    config = self.qa('get', 'project').stdout.splitlines()[-1]
    server = FakeServer({(config, 'night/hard'): (200, resolved(name='night/hard', version=4, project=config, inputs=[(str(database), 'cli_tests/a.jpg')]))})
    with mock.patch('requests.Session.request', side_effect=server):
      result = self.qa('--dryrun', 'batch', '--batches-file', 'collection.batches.yaml', 'hard', '--list')
    assert result.exit_code == 0, result.output
    run, = json.loads(result.stdout)
    assert (run['collection'], run['collection_version'], run['collection_id']) == ('night/hard', 4, 7)
    assert '--collection' not in run['command'] and ' run --input cli_tests/a.jpg' in run['command'], run['command']
    # what the batch sends when it creates the run (notify_qa_database(**run_context.obj)): the server saves it in its data
    from qaboard.run import RunContext
    context = RunContext(input_path=database / 'cli_tests/a.jpg', database=database, type='default', platform='linux', configurations=[], collection='night/hard', collection_version=4, collection_id=7)
    assert {k: context.obj[k] for k in ('collection', 'collection_version', 'collection_id')} == {'collection': 'night/hard', 'collection_version': 4, 'collection_id': 7}
    assert '--collection' not in self.qa('--help').output

  def test_runs_never_send_their_collection(self):
    """`qa batch` says which collection a run's input comes from when it creates it: `qa run` doesn't erase it"""
    import sys
    import tempfile
    from unittest import mock
    sent = []
    def notify(**kwargs):
      sent.append({k: kwargs[k] for k in ('collection', 'collection_version', 'collection_id') if k in kwargs})
      return None
    with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage, QA_OFFLINE='false', QABOARD_URL='http://127.0.0.1:9'):
      with mock.patch.object(sys.modules['qaboard.qa'], 'notify_qa_database', side_effect=notify):
        result = self.qa('--share', 'run', '-i', 'cli_tests/a.jpg', 'echo hi')
    assert result.exit_code == 0, result.output
    assert sent and all(s == {} for s in sent), sent

  def test_runs_choose_their_public_id(self):
    """`qa run` chooses the run's public id before the server knows the run, then uses the one the server answered"""
    import re
    import sys
    import tempfile
    from unittest import mock
    from qaboard.public_ids import is_public_id
    for answered in ['answeredpublicid', 'chosen', None]:
      with self.subTest(answered=answered):
        sent = []
        def notify(**kwargs):
          sent.append(kwargs.get('public_id'))
          # a new run takes ours; a run the server knew keeps its own; servers older than public ids answer none
          public_id = sent[0] if answered == 'chosen' else answered
          return {'id': 7, **({'public_id': public_id} if public_id else {})} if kwargs.get('is_running') else None
        with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage, QA_OFFLINE='false', QABOARD_URL='http://127.0.0.1:9'):
          with mock.patch.object(sys.modules['qaboard.qa'], 'notify_qa_database', side_effect=notify):
            result = self.qa('--share', 'run', '-i', 'cli_tests/a.jpg', 'echo hi')
        assert result.exit_code == 0, result.output
        assert len(sent) >= 2 and is_public_id(sent[0]), sent
        expected = sent[0] if answered == 'chosen' else answered
        # what follows the start sends the server's, or none
        assert all(public_id == expected for public_id in sent[1:]), sent
        # the run's own page, by the id the server knows: never one it doesn't
        url = re.search(r'Run: (\S+)', click.unstyle(result.output))
        assert url, result.output
        assert url.group(1).endswith(f"filter=id%3A{expected}" if expected else "filter=id%3A7%24"), url.group(1)

  def test_runs_say_when_their_commit_lacks_their_input(self):
    """Inputs in the repository (a relative database) that aren't committed: qa warns, and tells the server"""
    import sys
    import tempfile
    from unittest import mock
    sent = []
    def notify(**kwargs):
      if 'input_git' in (kwargs.get('data') or {}):
        sent.append(kwargs['data']['input_git'])
      return None
    untracked = Path('cli_tests/untracked.jpg')
    shutil.copy('cli_tests/a.jpg', untracked)
    self.addCleanup(untracked.unlink)
    with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage, QA_OFFLINE='false', QABOARD_URL='http://127.0.0.1:9'):
      with mock.patch.object(sys.modules['qaboard.qa'], 'notify_qa_database', side_effect=notify):
        committed = self.qa('--share', 'run', '-i', 'cli_tests/a.jpg', 'echo hi')
        new = self.qa('--share', 'run', '-i', str(untracked), 'echo hi')
    assert committed.exit_code == 0 and new.exit_code == 0, (committed.output, new.output)
    assert "can't be reproduced" not in committed.output
    assert "untracked.jpg isn't committed" in new.output and "can't be reproduced from its commit" in new.output
    # null: the server forgets what an earlier run of the input said
    self.assertEqual(sent, [None, 'untracked'])

  def test_batch_commands_keep_values_as_values(self):
    """Labels, inputs and parameters come from batch files, the web app, or the server through agents: no shell code"""
    import shlex
    import tempfile
    database = str(Path().resolve())
    awkward = "x $(touch pwned) `id` \"q\" 'r'; echo"
    runs = {"runs": [{"input_path": f"cli_tests/{awkward}.jpg", "database": database, "extra_parameters": {"p": awkward}}]}
    # qa sets QA_LABEL, which the next tests' --label would read
    with tempfile.TemporaryDirectory() as tmp, mock_environ():
      runs_file = Path(tmp) / 'runs.json'
      runs_file.write_text(json.dumps(runs))
      result = self.qa('--dryrun', '--label', awkward, 'batch', '--runs-file', str(runs_file), '--list')
    assert result.exit_code == 0, result.output
    run, = json.loads(result.stdout)
    args = shlex.split(run['command'])
    assert args[args.index('--label') + 1] == awkward, run['command']
    assert args[args.index('--input') + 1] == f"cli_tests/{awkward}.jpg", run['command']
    assert json.loads(args[args.index('--tuning') + 1]) == {"p": awkward}, run['command']

  def test_batch_runs_file(self):
    import tempfile
    database = str(Path().resolve())
    runs = {"runs": [
      {"input_path": "cli_tests/a.jpg", "database": database, "configurations": ["base"], "extra_parameters": {"forwarded_args": ["--x"], "p": 1},
       "job_options": {"type": "local", "concurrency": 3, "command_id": "old", "cwd": "/somewhere/else"}},
      {"input_path": "cli_tests/b.jpg", "database": database},
    ]}
    with tempfile.TemporaryDirectory() as tmp:
      runs_file = Path(tmp) / 'runs.json'
      runs_file.write_text(json.dumps(runs))
      result = self.qa('--dryrun', 'batch', '--runs-file', str(runs_file), '--list')
      assert result.exit_code == 0
      first, second = json.loads(result.stdout)
      assert first['input_path'] == f"{database}/cli_tests/a.jpg"
      assert first['configurations'] == ["base"]
      assert first['extra_parameters'] == {"forwarded_args": ["--x"], "p": 1}
      assert first['job_options']['type'] == 'local'
      assert first['job_options']['concurrency'] == 3
      assert first['job_options']['command_id'] != 'old'
      assert first['job_options']['cwd'] != '/somewhere/else'
      assert "--tuning '{\"p\": 1}'" in first['command'] and first['command'].endswith(' --x')
      assert second['input_path'] == f"{database}/cli_tests/b.jpg"
      assert second['extra_parameters'] == {}
      # --runs-file replaces batches
      result = self.qa('--dryrun', 'batch', '--runs-file', str(runs_file), 'images', '--list')
      assert result.exit_code != 0

  def test_batch_runner_settings(self):
    """A batch's runner settings apply to its runs, except the options given on the command line"""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
      batches_file = Path(tmp) / 'batches.yaml'
      images = yaml.safe_load(Path('image.batches.yaml').read_text())['images']
      batches_file.write_text(yaml.dump({'serial': {**images, 'local': {'concurrency': 1, 'timeout': 60}}}))
      def job_options(*args):
        result = self.qa('--dryrun', 'batch', '--batches-file', str(batches_file), '--runner=local', '--list', *args, 'serial')
        assert result.exit_code == 0
        return [(job['job_options']['concurrency'], job['job_options']['timeout']) for job in json.loads(result.stdout)]
      assert job_options() == [(1, 60)] * 3
      # qaboard.yaml has runners.local.concurrency: -1
      assert job_options('--local-concurrency', '-1') == [(-1, 60)] * 3

  def test_batch_action_on_existing_assert_exists(self):
    """--action-on-existing assert-exists fails if runs are missing, else does nothing with the runs that succeeded"""
    from unittest import mock
    from qaboard.api import dir_to_url
    result = self.qa('--dryrun', 'batch', '--batches-file', 'image.batches.yaml', 'images', '--list')
    runs = json.loads(result.stdout)
    assert len(runs) == 3
    def past_run(index, run, is_failed=False):
      return {
        "id": index, "output_dir_url": dir_to_url(Path(run['output_dir'])), "is_pending": False, "is_failed": is_failed,
        "test_input_path": run['rel_input_path'], "test_input_database": run['database'], "configurations": run['configurations'],
        "extra_parameters": run['extra_parameters'], "platform": run['platform'], "output_type": run['type'],
      }
    def batch(past_runs):
      with mock.patch('qaboard.qa.get_outputs', return_value=dict(enumerate(past_runs))):
        return self.qa('--dryrun', 'batch', '--batches-file', 'image.batches.yaml', 'images', '--action-on-existing', 'assert-exists', '--list')
    # a run is missing
    result = batch([past_run(0, runs[0]), past_run(1, runs[1])])
    assert result.exit_code == 1
    # they all exist: only the failed one runs again
    result = batch([past_run(0, runs[0]), past_run(1, runs[1], is_failed=True), past_run(2, runs[2])])
    assert result.exit_code == 0
    jobs = json.loads(result.stdout)
    # --list says where all the runs are, and which would be skipped
    assert [job['output_dir'] for job in jobs] == [run['output_dir'] for run in runs]
    assert [job['skipped'] for job in jobs] == [True, False, True]
    assert ' run --input ' in jobs[1]['command']

  def test_batch_chooses_the_public_ids_of_new_runs(self):
    """`qa batch` creates its runs with public ids it chose, and the ids of those QA-Board knows; it uses what it answers"""
    import sys
    import tempfile
    from unittest import mock
    from qaboard.api import dir_to_url
    from qaboard.public_ids import is_public_id
    with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage, QA_OFFLINE='false', QABOARD_URL='http://127.0.0.1:9'):
      result = self.qa('--share', 'batch', '--batches-file', 'image.batches.yaml', 'images', '--list')
      runs = json.loads(result.stdout)
      assert len(runs) == 3, result.output
      known = {"id": 1, "public_id": 'knownpublicidqqq', "output_dir_url": dir_to_url(Path(runs[0]['output_dir'])), "is_pending": False, "is_failed": True,
               "test_input_path": runs[0]['rel_input_path'], "test_input_database": runs[0]['database'], "configurations": runs[0]['configurations'],
               "extra_parameters": runs[0]['extra_parameters'], "platform": runs[0]['platform'], "output_type": runs[0]['type']}
      # by input: the runs are sent several at a time, in any order (notify_runs)
      inputs = [str(run['rel_input_path']) for run in runs]
      sent_ids = {}
      def notify(**kwargs):
        if kwargs.get('object_type', 'output') == 'output' and kwargs.get('is_pending'):
          run_input = str(kwargs['rel_input_path'])
          sent_ids[run_input] = kwargs.get('public_id')
          # for the last run, like an older server: no public id
          return {'id': 11 + inputs.index(run_input), **({'public_id': kwargs['public_id']} if run_input != inputs[-1] else {})}
        return None
      started = []
      def start(group, blocking=True, qa_context=None):
        started.extend(job.run_context.public_id for job in group)
        return False
      with mock.patch.object(sys.modules['qaboard.qa'], 'notify_qa_database', side_effect=notify), \
           mock.patch.object(sys.modules['qaboard.qa'], 'get_outputs', return_value={1: known}), \
           mock.patch('qaboard.runners.job.JobGroup.start', autospec=True, side_effect=start):
        result = self.qa('--share', 'batch', '--batches-file', 'image.batches.yaml', 'images', '--no-wait')
    assert result.exit_code == 0, result.output
    sent = [sent_ids[run_input] for run_input in inputs]
    assert sent[0] == 'knownpublicidqqq' and all(is_public_id(p) for p in sent[1:]) and len(set(sent)) == 3, sent
    assert started == [*sent[:2], None], started

  def test_batch_when_the_server_wont_read_runs(self):
    """When signing in is required: qa batch says so, and doesn't redo every run when asked to skip the existing ones"""
    from unittest import mock
    from tests.test_auth import response
    api = import_module('qaboard.api')
    refused = api.ResultsUnreadable(response(401, {"error": "Sign in to do this.", "reason": "sign_in_required"}))
    def batch(*args):
      with mock.patch('qaboard.qa.get_outputs', side_effect=refused):
        return self.qa('--dryrun', 'batch', '--batches-file', 'image.batches.yaml', 'images', *args, '--list')
    result = batch('--action-on-existing', 'skip')
    assert result.exit_code == 1, result.output
    output = click.unstyle(result.output)
    assert "warning: QA-Board refused to read the batch's runs: Sign in to do this." in output
    assert "--action-on-existing=skip needs the batch's runs" in output
    # by default runs are done again anyway: a warning
    result = batch()
    assert result.exit_code == 0, result.output
    assert len(json.loads(result.stdout)) == 3
    assert "can't see which runs are pending" in click.unstyle(result.output)

  # qa check-bit-accuracy: the reference is a CI run in the storage, saved by another user than us
  REFERENCE = 'a' * 40
  CI_USER = 'ci-bot'

  def bit_accuracy_env(self, storage, **env):
    """Outside of CI, as "me", with a {user} in the storage settings"""
    from tests.environment import on_a_laptop
    return on_a_laptop(**{'QA_STORAGE': str(Path(storage) / '{user}'), 'QA_USER': 'me', **env})

  def list_output_dirs(self, *qa_args):
    result = self.qa('--configuration', 'base', *qa_args, 'batch', '--batches-file', 'image.batches.yaml', 'images', '--list')
    output_dirs = [Path(run['output_dir']) for run in json.loads(result.stdout)]
    assert len(output_dirs) == 3
    return output_dirs

  def reference_dirs(self, storage, *qa_args):
    """Where the reference commit's CI saved its runs"""
    commit_dir = Path(storage) / self.CI_USER / 'user/sample_project' / self.REFERENCE[:2] / self.REFERENCE[2:16]
    return [commit_dir / d.relative_to(Path().resolve()) for d in self.list_output_dirs(*qa_args)]

  def write_runs(self, dirs, md5='same'):
    for d in dirs:
      d.mkdir(parents=True, exist_ok=True)
      for manifest in ['manifest.outputs.json', 'manifest.inputs.json']:
        (d / manifest).write_text(json.dumps({"out.txt": {"md5": md5}}))
      self.addCleanup(shutil.rmtree, d, ignore_errors=True)

  def check_bit_accuracy(self, *qa_args, args=(), runs_known_by_qaboard=None, with_batch=True):
    import sys
    from unittest import mock
    from qaboard.git import Reference
    reset_process_state()
    known_runs = {'return_value': runs_known_by_qaboard} if runs_known_by_qaboard is not None else {'side_effect': AssertionError('QA-Board was asked')}
    with mock.patch('qaboard.config.is_in_git_repo', True), \
         mock.patch('qaboard.git.find_reference', return_value=Reference(self.REFERENCE)), \
         mock.patch('qaboard.git_hosts.lastest_successful_ci_commit', side_effect=lambda commit: commit), \
         mock.patch('qaboard.bit_accuracy.runs_known_by_qaboard', **known_runs):
      batch = ['--batches-file', 'image.batches.yaml', '--batch', 'images'] if with_batch else []
      result = self.qa('--configuration', 'base', *qa_args, 'check-bit-accuracy', *batch, *args)
    result.unstyled_output = click.unstyle(result.output)
    return result

  def test_check_bit_accuracy(self):
    """Local runs versus the reference's runs, saved by its CI in the storage under another {user}"""
    import tempfile
    with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage):
      output_dirs, reference_dirs = self.list_output_dirs(), self.reference_dirs(storage)
      self.write_runs(output_dirs)
      self.write_runs(reference_dirs)
      result = self.check_bit_accuracy()
      assert result.exit_code == 0, result.output
      assert result.output.count('ok  cli_tests') == 6 # outputs and inputs of each run
      self.write_runs(reference_dirs[1:2], 'other')
      result = self.check_bit_accuracy()
      assert result.exit_code == 1
      assert 'Mismatch' in result.output
      assert 'cli_tests/b.jpg  ["base"]  @manifest.outputs.json' in result.unstyled_output

  def test_check_bit_accuracy_of_an_unknown_batch(self):
    """A typo compares nothing: it fails, even when the other batches are bit-accurate"""
    import tempfile
    with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage):
      self.write_runs(self.list_output_dirs() + self.reference_dirs(storage))
      assert self.check_bit_accuracy().exit_code == 0
      result = self.check_bit_accuracy(args=['--batch', 'imagez'])
      assert result.exit_code == 1, result.output
      assert 'error: "imagez" is not a batch defined in image.batches.yaml.' in result.unstyled_output
      assert 'Did you mean images?' in result.unstyled_output
      result = self.qa('check-bit-accuracy-manifest', '--batches-file', 'image.batches.yaml', '--batch', 'imagez')
      assert result.exit_code == 1, result.output
      assert 'error: "imagez" is not a batch' in click.unstyle(result.output)

  def test_check_bit_accuracy_saved_runs(self):
    """Without --batch, the runs saved with the label are compared"""
    import tempfile
    with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage):
      # first: qa sets QA_LABEL for the wrapped code, and the next commands in this process would use it
      other_label_dirs = self.list_output_dirs('--label', 'other')
      os.environ.pop('QA_LABEL', None)
      output_dirs, reference_dirs = self.list_output_dirs(), self.reference_dirs(storage)
      self.write_runs(output_dirs + other_label_dirs)
      self.write_runs(reference_dirs)
      for d, input in zip(output_dirs + other_label_dirs, 2 * ['cli_tests/a.jpg', 'cli_tests/b.jpg', 'cli_tests/dir/c.jpg']):
        (d / 'run.json').write_text(json.dumps({"database": ".", "input_path": input, "configurations": ["base"], "extra_parameters": {}, "platform": "linux"}))
      # other tests leave runs in the project's output directory: we only look at ours
      checked = lambda result: [f'ok  {input}  ["base"]  @{manifest}' in result.unstyled_output for input in ['cli_tests/a.jpg', 'cli_tests/b.jpg', 'cli_tests/dir/c.jpg'] for manifest in ['manifest.outputs.json', 'manifest.inputs.json']]
      result = self.check_bit_accuracy(with_batch=False)
      assert all(checked(result)), result.output
      assert result.unstyled_output.count('ok  cli_tests/a.jpg  ["base"]  @manifest.outputs.json') == 1 # not the run with the other label
      self.write_runs(reference_dirs[:1], 'other')
      result = self.check_bit_accuracy(with_batch=False)
      assert result.exit_code == 1
      assert checked(result) == [False, False] + 4 * [True] # write_runs changes both manifests
      assert 'Mismatch' in result.output

  def test_check_bit_accuracy_finds_runs_done_again(self):
    """Runs that were done again are in their latest attempt's directory (qaboard/attempts.py)"""
    import tempfile
    def done_again(first_dir, md5='same', run_info=None):
      first_dir.mkdir(parents=True, exist_ok=True)
      for path in first_dir.iterdir():
        path.unlink()
      (first_dir / 'latest_attempt.txt').write_text('2\n')
      self.addCleanup(shutil.rmtree, first_dir, ignore_errors=True)
      latest = first_dir.with_name(f'{first_dir.name}_attempt2')
      self.write_runs([latest], md5)
      if run_info:
        (latest / 'run.json').write_text(json.dumps(run_info))
    with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage):
      output_dirs, reference_dirs = self.list_output_dirs(), self.reference_dirs(storage)
      self.write_runs(output_dirs)
      self.write_runs(reference_dirs[1:])
      done_again(reference_dirs[0])
      result = self.check_bit_accuracy()
      assert result.exit_code == 0, result.output
      assert result.output.count('ok  cli_tests') == 6
      done_again(reference_dirs[0], md5='other')
      result = self.check_bit_accuracy()
      assert result.exit_code == 1
      assert 'cli_tests/a.jpg  ["base"]  @manifest.outputs.json' in result.unstyled_output
    # also when looking for the reference's closest run
    with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage):
      ours = ['--configuration', 'delta-v1']
      self.write_runs(self.list_output_dirs(*ours))
      inputs = ['cli_tests/a.jpg', 'cli_tests/b.jpg', 'cli_tests/dir/c.jpg']
      for d, input in zip(self.reference_dirs(storage, '--configuration', 'delta-v2'), inputs):
        done_again(d, run_info={"database": ".", "input_path": input, "configurations": ["base", "delta-v2"], "extra_parameters": {}, "platform": "linux"})
      result = self.check_bit_accuracy(*ours, args=['--reference-match', 'closest'])
      assert result.exit_code == 0, result.output
      assert result.output.count('ok  cli_tests') == 6

  def test_check_bit_accuracy_closest_reference(self):
    """--reference-match closest compares with the reference's closest run on each input, like the web app"""
    import tempfile
    with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage):
      ours = ['--configuration', 'delta-v1']
      output_dirs = self.list_output_dirs(*ours)
      inputs = ['cli_tests/a.jpg', 'cli_tests/b.jpg', 'cli_tests/dir/c.jpg']
      # the reference's CI only ran with other configurations
      references = {configuration: self.reference_dirs(storage, '--configuration', configuration) for configuration in ['delta-v2', 'other']}
      for configuration, dirs in references.items():
        self.write_runs(dirs, md5='same' if configuration == 'delta-v2' else 'other')
        for d, input in zip(dirs, inputs):
          (d / 'run.json').write_text(json.dumps({"database": ".", "input_path": input, "configurations": ["base", configuration], "extra_parameters": {}, "platform": "linux"}))
      self.write_runs(output_dirs)
      result = self.check_bit_accuracy(*ours)
      assert result.exit_code == 1
      assert result.unstyled_output.count('error: No reference for') == 3
      result = self.check_bit_accuracy(*ours, args=['--reference-match', 'closest'])
      assert result.exit_code == 0, result.output
      assert result.output.count('ok  cli_tests') == 6
      assert '≈  cli_tests/a.jpg  ["base", "delta-v1"]  versus the closest run, with configurations: ["base", "delta-v2"]' in result.unstyled_output
      self.write_runs(references['delta-v2'][:1], md5='other')
      result = self.check_bit_accuracy(*ours, args=['--reference-match', 'closest'])
      assert result.exit_code == 1
      assert 'cli_tests/a.jpg  ["base", "delta-v1"]  @manifest.outputs.json' in result.unstyled_output
      # the same run when there is one
      self.write_runs(self.reference_dirs(storage, *ours)[:1])
      result = self.check_bit_accuracy(*ours, args=['--reference-match', 'closest'])
      assert result.exit_code == 0, result.output
      assert '≈  cli_tests/a.jpg' not in result.unstyled_output

  def test_check_bit_accuracy_reference_platform(self):
    """--reference-platform compares with the reference's runs on another platform"""
    import tempfile
    with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage):
      output_dirs, reference_dirs = self.list_output_dirs(), self.reference_dirs(storage, '--platform', 'hw')
      # the platform is part of the output directory
      assert [d.relative_to(Path().resolve()) for d in output_dirs] != [d.relative_to(reference_dirs[0].parents[3]) for d in reference_dirs]
      self.write_runs(output_dirs)
      self.write_runs(reference_dirs)
      result = self.check_bit_accuracy()
      assert result.exit_code == 1
      assert result.unstyled_output.count('error: No reference for') == 3
      result = self.check_bit_accuracy(args=['--reference-platform', 'hw'])
      assert result.exit_code == 0, result.output
      assert result.output.count('ok  cli_tests') == 6
      self.write_runs(reference_dirs[1:2], 'other')
      result = self.check_bit_accuracy(args=['--reference-platform', 'hw'])
      assert result.exit_code == 1
      assert 'Mismatch' in result.output

  def test_check_bit_accuracy_share(self):
    """With --share, our runs are in the storage, in our {user} folder and with our label prefixed by "@me|",
    while the reference's CI runs have the label as-is"""
    import tempfile
    with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage):
      output_dirs, reference_dirs = self.list_output_dirs('--share'), self.reference_dirs(storage)
      assert all(Path(storage) / 'me' in d.parents for d in output_dirs)
      self.write_runs(output_dirs)
      self.write_runs(reference_dirs)
      result = self.check_bit_accuracy('--share')
      assert result.exit_code == 0, result.output
      assert result.output.count('ok  cli_tests') == 6
      # --reference-label picks the reference's runs with another label
      result = self.check_bit_accuracy('--share', args=['--reference-label', 'other'])
      assert result.exit_code == 1
      assert result.unstyled_output.count('error: No reference for') == 3
      assert f"nothing at {reference_dirs[0].parents[2] / 'output' / 'other'}" in result.unstyled_output
      self.write_runs(reference_dirs[2:], 'other')
      result = self.check_bit_accuracy('--share')
      assert result.exit_code == 1
      assert 'cli_tests/dir/c.jpg  ["base"]  @manifest.outputs.json' in result.unstyled_output

  def test_check_bit_accuracy_missing_runs(self):
    import tempfile
    with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage):
      output_dirs, reference_dirs = self.list_output_dirs(), self.reference_dirs(storage)
      self.write_runs(output_dirs[1:])
      result = self.check_bit_accuracy()
      assert result.exit_code == 1
      assert result.unstyled_output.count('error: No reference for') == 3
      # it says where it looked, with {user} for any user
      assert f"nothing at {Path(storage) / '{user}' / 'user/sample_project' / self.REFERENCE[:2]}" in result.unstyled_output
      self.write_runs(reference_dirs)
      result = self.check_bit_accuracy()
      assert result.exit_code == 1
      assert 'error: Missing run for cli_tests/a.jpg  ["base"]' in result.unstyled_output
      assert f'nothing at {output_dirs[0]}' in result.unstyled_output
      assert result.output.count('ok  cli_tests') == 4

  def test_check_bit_accuracy_asks_qaboard(self):
    """QA-Board knows where the reference's runs are: we don't guess"""
    import tempfile
    from qaboard.api import dir_to_url
    with tempfile.TemporaryDirectory() as storage, self.bit_accuracy_env(storage, QA_OFFLINE=''):
      del os.environ['QA_OFFLINE']
      output_dirs = self.list_output_dirs()
      self.write_runs(output_dirs)
      # anywhere, not where conventions would save them
      reference_dirs = [Path(storage) / 'anywhere' / str(i) for i in range(3)]
      self.write_runs(reference_dirs)
      inputs = ['cli_tests/a.jpg', 'cli_tests/b.jpg', 'cli_tests/dir/c.jpg']
      runs = [{
        'test_input_path': input, 'test_input_database': '.', 'platform': 'linux', 'configurations': ['base'],
        'extra_parameters': {'forwarded_args': ['--verbose']}, # not part of what identifies runs
        'output_dir_url': dir_to_url(d),
      } for input, d in zip(inputs, reference_dirs)]
      result = self.check_bit_accuracy(runs_known_by_qaboard=tuple(runs))
      assert result.exit_code == 0, result.output
      assert result.output.count('ok  cli_tests') == 6
      self.write_runs(reference_dirs[:1], 'other')
      result = self.check_bit_accuracy(runs_known_by_qaboard=tuple(runs))
      assert result.exit_code == 1
      assert 'cli_tests/a.jpg  ["base"]  @manifest.outputs.json' in result.unstyled_output
      # it doesn't know this run: we look in the storage
      result = self.check_bit_accuracy(runs_known_by_qaboard=tuple(runs[1:]))
      assert result.exit_code == 1
      assert 'error: No reference for cli_tests/a.jpg' in result.unstyled_output
      self.write_runs(self.reference_dirs(storage)[:1])
      result = self.check_bit_accuracy(runs_known_by_qaboard=tuple(runs[1:]))
      assert result.exit_code == 0, result.output
      assert result.output.count('ok  cli_tests') == 6

  def test_check_bit_accuracy_manifest(self):
    """Versus the manifests saved next to the inputs, which are folders"""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp, self.bit_accuracy_env(Path(tmp) / 'storage'):
      database = Path(tmp) / 'database'
      batches_file = Path(tmp) / 'tvs.batches.yaml'
      batches_file.write_text(yaml.dump({'tvs': {'inputs': ['tv*'], 'globs': [], 'database': {'linux': str(database), 'windows': str(database)}}}))
      for tv in ['tv1', 'tv2']:
        (database / tv).mkdir(parents=True)
      self.write_runs([database / 'tv1', database / 'tv2'])
      qa = lambda *args, **kwargs: self.qa('--configuration', 'base', *args, '--batches-file', str(batches_file), **kwargs)
      result = qa('batch', 'tvs', '--list')
      output_dirs = [Path(run['output_dir']) for run in json.loads(result.stdout)]
      assert len(output_dirs) == 2
      result = qa('check-bit-accuracy-manifest', '--batch', 'tvs')
      assert result.exit_code == 1
      assert 'error: 2 runs are missing!' in click.unstyle(result.output)
      self.write_runs(output_dirs)
      result = qa('check-bit-accuracy-manifest', '--batch', 'tvs')
      assert result.exit_code == 0, result.output
      assert result.output.count('ok  tv') == 4
      self.write_runs(output_dirs[1:], 'other')
      result = qa('check-bit-accuracy-manifest', '--batch', 'tvs')
      assert result.exit_code == 1
      assert 'tv2  ["base"]  @manifest.outputs.json' in click.unstyle(result.output)

  def test_optimize(self):
    """qa optimize: searches, tells QA-Board what the web app shows, and resumes where it stopped"""
    import tempfile
    from unittest import mock
    with tempfile.TemporaryDirectory() as tmp:
      config_file = Path(tmp) / 'optimize.yaml'
      config_file.write_text(yaml.dump({
        "evaluations": 3,
        "objective": {"is_failed": {}},
        "search_space": [{"Integer": {"name": "x", "low": 0, "high": 10}}],
        "preset_params": {"fixed": 1},
      }))
      def optimize(*args, evaluations=None):
        if evaluations:
          config = yaml.safe_load(config_file.read_text())
          config_file.write_text(yaml.dump({**config, "evaluations": evaluations}))
        # qaboard.optimize binds the metrics when it's first imported, maybe by another test's project
        with mock.patch('qaboard.config.available_metrics', {"is_failed": {"smaller_is_better": True}}), \
             mock.patch('qaboard.optimize.batch_objective_components', side_effect=lambda *a: {"is_failed": -1.0}) as objective, \
             mock.patch('qaboard.optimize.notify_qa_database') as notify, \
             mock.patch('qaboard.api.aggregated_metrics', return_value={"is_failed": 0.0}):
          result = self.qa('--dryrun', 'optimize', '--batches-file', 'image.batches.yaml', '--batch', 'images', '--config-file', str(config_file), *args)
        return result, objective, [c.kwargs for c in notify.call_args_list]

      checkpoint = Path(tmp) / 'checkpoint.pkl'
      result, objective, notified = optimize('--checkpoint', str(checkpoint))
      assert result.exit_code == 0, result.output
      assert objective.call_count == 3
      # older servers ask for scikit-optimize's pickle: we save the search next to it
      assert not checkpoint.exists()
      assert (Path(tmp) / 'checkpoint.optuna.log').exists()

      batch_updates = [n['data'] for n in notified if n.get('object_type') == 'batch']
      start, *iterations, end = batch_updates
      assert start['optimization_status'] == 'running'
      assert start['iterations'] == 3
      assert start['optimization_config']['search_space'] == [{'name': 'x', 'type': 'integer', 'low': 0, 'high': 10, 'log': False}]
      assert start['optimization_config']['preset_params'] == {"fixed": 1}
      assert start['optimization_config']['config']['evaluations'] == 3 and start['optimization_config']['batches'] == ['images']
      assert start['optimization_config']['sampler'] in ('gp', 'tpe')
      assert [i['iteration'] for i in iterations] == [1, 2, 3]
      assert iterations[0]['is_best_iter'] and iterations[0]['best_params']['fixed'] == 1
      assert end['optimization_status'] == 'done' and end['evaluations_completed'] == 3
      runs = [n for n in notified if n.get('object_type', 'output') == 'output']
      assert [r['metrics']['iteration'] for r in runs] == [1, 2, 3]
      assert runs[0]['metrics']['objective'] == -1.0 and runs[0]['metrics']['is_failed'] == 0.0

      # the same command with a bigger budget runs only the new evaluations
      result, objective, notified = optimize('--checkpoint', str(checkpoint), evaluations=5)
      assert result.exit_code == 0, result.output
      assert objective.call_count == 2
      assert [n['data']['iteration'] for n in notified if n.get('object_type') == 'batch'][1:-1] == [4, 5]

      # an error fails the search, Ctrl-C interrupts it
      for raised, status in ((RuntimeError('boom'), 'failed'), (KeyboardInterrupt(), 'interrupted')):
        with mock.patch('qaboard.optimization.run_optimization', side_effect=raised):
          result, _, notified = optimize('--checkpoint', str(checkpoint))
        assert result.exit_code != 0
        end = [n['data'] for n in notified if n.get('object_type') == 'batch'][-1]
        assert end['optimization_status'] == status, end
        assert ('boom' in end.get('optimization_error', '')) == (status == 'failed')

      # a pickle from scikit-optimize where the search is saved: we say what to do
      old = Path(tmp) / 'old.log'
      old.write_bytes(b'\x80\x04pickle')
      result, _, _ = optimize('--checkpoint', str(old))
      assert result.exit_code != 0
      assert 'older qa optimize' in result.output

  def test_optimize_iterations_are_arguments_not_shell(self):
    """Labels and batches come from requests when an agent runs `qa optimize`, forwarded arguments from people"""
    from types import SimpleNamespace
    from qaboard.optimize import iteration_args
    from qaboard.config import default_platform
    ctx = SimpleNamespace(params={}, obj={
      'offline': False, 'share': True, 'platform': default_platform, 'configuration': None,
      'batches_files': ['my batches.yaml'], 'batches': ["x'; touch pwned #"],
      'forwarded_args': ('--threshold', '0.5; touch pwned', '$(id)'),
    })
    args = iteration_args(ctx, 'label|iter1 $(id)', {"gain": "`id`"})
    assert args == [
      '--label', 'label|iter1 $(id)', '--tuning', '{"gain": "`id`"}', 'batch',
      '--batches-file', 'my batches.yaml', '--batch', "x'; touch pwned #", '--threshold', '0.5; touch pwned', '$(id)',
    ]

  def test_optimize_checks_the_config_first(self):
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
      config_file = Path(tmp) / 'optimize.yaml'
      config_file.write_text(yaml.dump({
        "evaluations": 3,
        "objective": {"is_failed": {}},
        "search_space": [{"Real": {"name": "x", "low": 0, "high": 1}}],
        "solver": {"base_estimator": "GP"},
      }))
      result = self.qa('--dryrun', 'optimize', '--batches-file', 'image.batches.yaml', '--batch', 'images', '--config-file', str(config_file))
      assert result.exit_code != 0
      assert 'scikit-optimize' in result.output and 'sampler' in result.output

  def test_optimize_without_a_metrics_file(self):
    """Which way is better comes from the objective (`psnr: max`), else from the code that computes the metric"""
    import tempfile
    from unittest import mock
    outputs = {'outputs': {1: {'metrics': {'psnr': 30.0}, 'output_dir_url': '/s/run', 'test_input_path': 'a.jpg'}}}
    with tempfile.TemporaryDirectory() as tmp:
      config_file = Path(tmp) / 'optimize.yaml'
      searches = iter(range(100))  # each search saved apart
      def optimize(objective, code_definitions):
        config_file.write_text(yaml.dump({
          "evaluations": 2,
          "objective": objective,
          "search_space": [{"Real": {"name": "x", "low": 0, "high": 1}}],
        }))
        with mock.patch('qaboard.config.available_metrics', {}), \
             mock.patch('qaboard.optimize.code_definitions', side_effect=code_definitions) as server, \
             mock.patch('qaboard.optimize.batch_info', return_value=outputs), \
             mock.patch('qaboard.optimize.notify_qa_database') as notify, \
             mock.patch('qaboard.api.aggregated_metrics', return_value={"psnr": 30.0}):
          result = self.qa('--dryrun', 'optimize', '--batches-file', 'image.batches.yaml', '--batch', 'images',
                           '--config-file', str(config_file), '--checkpoint', str(Path(tmp) / f'{next(searches)}.log'))
        batches = [c.kwargs['data'] for c in notify.call_args_list if c.kwargs.get('object_type') == 'batch']
        runs = [c.kwargs for c in notify.call_args_list if c.kwargs.get('object_type', 'output') == 'output']
        return result, server, batches, runs

      # said in the objective: QA-Board isn't asked
      result, server, batches, runs = optimize({"psnr": "max"}, [])
      assert result.exit_code == 0, result.output
      assert server.call_count == 0
      assert [r['metrics']['objective'] for r in runs] == [-30.0, -30.0]
      assert batches[0]['optimization_config']['objective']['psnr'] == {'goal': 'max', 'weight': 1, 'loss': 'identity', 'reduce': 'sum', 'margin': 0.0}

      # declared by the code when it runs (qaboard.Metric): known after the first evaluation, and the web app is told
      result, server, batches, runs = optimize({"psnr": {"weight": 2}}, [{}, {"psnr": {"smaller_is_better": False}}])
      assert result.exit_code == 0, result.output
      assert 'will read which way is better for psnr' in result.output
      assert [r['metrics']['objective'] for r in runs] == [-60.0, -60.0]
      assert batches[0]['optimization_config']['objective']['psnr']['goal'] is None
      assert batches[1]['optimization_config']['objective']['psnr']['goal'] == 'max'

      # nothing says: the search stops after the first evaluation, and says what to write
      result, server, batches, runs = optimize({"psnr": {}}, [{}, {}])
      assert result.exit_code != 0
      assert '`psnr: max`' in result.output
      assert batches[-1]['optimization_status'] == 'failed' and '`psnr: max`' in batches[-1]['optimization_error']

      # the runs returned it without saying: we know before running anything
      result, server, batches, runs = optimize({"psnr": {}}, [{"psnr": {"smaller_is_better": None}}])
      assert result.exit_code != 0
      assert '`psnr: max`' in result.output
      assert not batches

  def test_wait(self):
    """qa wait waits for the run to finish, and fails when the run failed"""
    from unittest import mock
    pending, failed, succeeded = {"is_pending": True, "is_failed": False}, {"is_pending": False, "is_failed": True}, {"is_pending": False, "is_failed": False}
    with mock.patch('qaboard.api.get_output', side_effect=[pending, failed]) as get_output, mock.patch('time.sleep'):
      result = self.qa('wait', '--output-id', '1')
    assert get_output.call_count == 2
    assert result.exit_code == 1
    with mock.patch('qaboard.api.get_output', side_effect=[succeeded]):
      result = self.qa('wait', '--output-id', '1')
    assert result.exit_code == 0

  def test_runner_local(self):
    result = self.qa('batch', '--batches-file', 'image.batches.yaml', 'images', '--runner=local')
    print('stdout:', result.stdout)
    print('stderr:', result.stderr)
    assert result.exit_code == 0
    # shared batches with the local runner: tests/test_upload_command.py, with a server

  def test_batch_unknown_runner(self):
    """An unknown runner is a usage error that lists the runners, not a traceback"""
    result = self.qa('batch', '--batches-file', 'image.batches.yaml', 'images', '--runner=nope')
    assert result.exit_code == 2
    assert not isinstance(result.exception, KeyError)
    assert "error: Unknown runner: nope. The runners are `celery`, `dask`, `kubernetes`, `local`, `lsf`. Site packages can add runners." in result.output
    assert "hint: Try `qa batch --help`" in result.output
    # the runner of runs done again
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
      runs_file = Path(tmp) / 'runs.json'
      runs_file.write_text(json.dumps({"runs": [{"input_path": "cli_tests/a.jpg", "database": str(Path().resolve()), "job_options": {"type": "nope"}}]}))
      result = self.qa('--dryrun', 'batch', '--runs-file', str(runs_file), '--list')
      assert result.exit_code == 2
      assert f"error: Unknown runner: nope (the runs' job_options in {runs_file})." in result.output


  def test_batch_prints_the_results_url_at_the_start_and_the_end(self):
    from unittest import mock
    import requests
    # other tests run `qa batch` in this process, and leave QA_BATCH set as if we were started by a batch
    env = {k: v for k, v in os.environ.items() if k != 'QA_OFFLINE' and not k.startswith('QA_BATCH')}
    # the runs (subprocesses) can't reach any server, and neither can this process
    env['QABOARD_URL'] = 'http://127.0.0.1:9'
    no_server = requests.ConnectionError('no server in tests')
    with mock.patch.dict(os.environ, env, clear=True), \
         mock.patch('requests.Session.post', side_effect=no_server), mock.patch('requests.get', side_effect=no_server):
      result = self.qa('--share', 'batch', '--batches-file', 'image.batches.yaml', 'images', '--runner=local')
      qa_batch = os.environ.get('QA_BATCH')
    assert result.exit_code == 0
    self.assertEqual(result.stderr.count('Results: '), 2, result.stderr)
    self.assertIsNone(qa_batch) # restored when the batch ends

  def test_batch_restores_its_environment_on_early_returns(self):
    """`qa batch` marks its environment for its runs (QA_BATCH): it's restored however it ends"""
    from unittest import mock
    env = {k: v for k, v in os.environ.items() if not k.startswith('QA_BATCH')}
    batch = ('batch', '--batches-file', 'image.batches.yaml', 'images')
    with mock.patch.dict(os.environ, env, clear=True):
      for args in (('--list',), ('--list-output-dirs',), ('--list-inputs',)):
        result = self.qa(*batch, *args)
        assert result.exit_code == 0, result.output
        self.assertIsNone(os.environ.get('QA_BATCH'), args)
        self.assertIsNone(os.environ.get('QA_BATCHES_FILES'), args)
      # sys.exit after it was set: offline, no past run can be found
      result = self.qa(*batch, '--action-on-existing=assert-exists')
      self.assertEqual(result.exit_code, 1, result.output)
      self.assertIsNone(os.environ.get('QA_BATCH'))
      result = self.qa(*batch, '--runner=local')
      assert result.exit_code == 0, result.output
      self.assertIsNone(os.environ.get('QA_BATCH'))
    # a nested batch keeps its parent's
    with mock.patch.dict(os.environ, {**env, 'QA_BATCH': 'parent', 'QA_BATCHES_FILES': '["parent.yaml"]'}, clear=True):
      for args in (('--list',), ('--action-on-existing=assert-exists',), ('--runner=local',)):
        self.qa(*batch, *args)
        self.assertEqual(os.environ.get('QA_BATCH'), 'parent', args)
        self.assertEqual(os.environ.get('QA_BATCHES_FILES'), '["parent.yaml"]', args)

  @unittest.skipUnless(lsf_tests(), 'sends jobs to LSF: QA_TESTS_LSF=1, with bsub on the PATH')
  def test_runner_lsf(self):
    result = self.qa('batch', '--batches-file', 'image.batches.yaml', 'images', '--runner=lsf')
    assert result.exit_code == 0
    # we also test subprojects
    os.chdir('subproject')
    result = self.qa('batch', '--batches-file', 'image.batches.yaml', 'images', '--runner=local')

  def test_save_artifacts(self):
    result = self.qa('save-artifacts')
    print('stdout:', result.stdout)
    # print('stderr:', result.stderr)
    assert result.exit_code == 0
    # => Gitlab/QA-Board: 404: Project not found

  def test_init(self):
    import tempfile
    prev = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp_dir:
      os.chdir(tmp_dir)
      assert not os.system('git init')
      assert not os.system('echo OK > file')
      assert not os.system('git add file')
      assert not os.system('git commit -m "first commit"')
      assert not os.system('git remote add origin git@gitlab.example.com:common-infrastructure/qaboard.git')
      # assert not os.system('git remote add origin git@github.com:Samsung/qaboard.git')
      # assert not os.system('git remote add origin https://github.com/Samsung/qaboard.git')
      assert not os.system('qa init')
      assert not os.system('qa get project')
      # local runs stay out of git, once
      assert Path('.gitignore').read_text().splitlines() == ['output/']
      assert not Path('qa/__pycache__').exists()
      # the remote doesn't answer: the reference branch is main
      assert 'reference_branch: main' in Path('qaboard.yaml').read_text()
    os.chdir(prev)


  def test_messages_name_the_qa_cli(self):
    """qa talks about QA-Board, qaboard.yaml and `qa`, not their old name"""
    import sys
    import subprocess
    import tempfile
    qa = Path(sys.executable).parent / 'qa'
    if not qa.exists():
      self.skipTest('needs the qa executable')
    with tempfile.TemporaryDirectory() as tmp:
      # outside a project
      out = subprocess.run([str(qa), 'get', 'commit_id'], cwd=tmp, capture_output=True, encoding='utf-8')
      self.assertIn('`qa init` to start a new one', out.stderr)
      out_init = subprocess.run([str(qa), '--dryrun', 'init'], cwd=tmp, capture_output=True, encoding='utf-8')
      self.assertIn('Creating a `qaboard.yaml` configuration', out_init.stdout)
      for output in [out.stdout, out.stderr, out_init.stdout, out_init.stderr]:
        self.assertNotIn('qatools', output)


  @unittest.skip("tendency to fail for no reason")
  def test_batch_lsf_interrupt(self):
      # https://stackoverflow.com/a/59303823/5993501
      from multiprocessing import Queue, Process
      from threading import Timer
      from time import sleep
      from os import kill, getpid
      from signal import SIGINT

      q = Queue()
      # Running out app in SubProcess and after a while using signal sending 
      # SIGINT, results passed back via channel/queue  
      def background():
          Timer(2, lambda: kill(getpid(), SIGINT)).start()
          result = self.qa('batch', '--batches-file', 'image.batches.yaml', 'images', '--runner=lsf')
          q.put(('exit_code', result.exit_code))
          q.put(('output', result.output))
      p = Process(target=background)
      p.start()
      results = {}
      while p.is_alive():
          sleep(0.1)
      else:
          while not q.empty():
              key, value = q.get()
              results[key] = value
      # print(results['output'])
      assert "Aborted." in results['output']
      # we could also check for "bkill" if we run with QA_BATCH_VERBOSE=1



if __name__ == '__main__':
  unittest.main()
