"""
Why a run ended when a scheduler killed it: the reason its card shows (qaboard/stopped.py)
"""
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from qaboard import stopped
from qaboard._testing import reset_process_state

ROOT = Path(__file__).resolve().parent.parent


class TestReason(unittest.TestCase):
  def setUp(self):
    reset_process_state()
    self.addCleanup(reset_process_state)

  def test_duration(self):
    for seconds, text in [(0.2, '0 s'), (45, '45 s'), (60, '1 min'), (185.3, '3 min 5 s'), (7200, '2 h'), (7830, '2 h 10 min')]:
      self.assertEqual(stopped.duration(seconds), text)

  def test_the_schedulers_job(self):
    self.assertIsNone(stopped.scheduler_job({}))
    self.assertEqual(stopped.scheduler_job({'SLURM_JOB_ID': '1234'}), 'Slurm job 1234')
    # the task's own job id isn't the one people see
    self.assertEqual(stopped.scheduler_job({'SLURM_JOB_ID': '1241', 'SLURM_ARRAY_JOB_ID': '1234', 'SLURM_ARRAY_TASK_ID': '7'}), 'Slurm job 1234_7')

  def test_only_for_sigterm_during_the_run(self):
    self.assertIsNone(stopped.reason(time.time() - 185))
    stopped.note(signal.SIGINT)
    self.assertFalse(stopped.was())
    with mock.patch.dict(os.environ, {'SLURM_JOB_ID': '12'}):
      os.environ.pop('SLURM_ARRAY_JOB_ID', None)
      stopped.note(signal.SIGTERM)
      self.assertEqual(stopped.reason(time.time() - 185), 'stopped by SIGTERM after 3 min 5 s (Slurm job 12)')
    # a run that starts later has nothing to do with it
    self.assertIsNone(stopped.reason(time.time() + 1))


@unittest.skipIf(os.name == 'nt', "no SIGTERM")
class TestHandlers(unittest.TestCase):
  def setUp(self):
    reset_process_state()
    self.addCleanup(reset_process_state)
    if threading.current_thread() is not threading.main_thread():
      self.skipTest("signals are handled in the main thread")
    self.addCleanup(signal.signal, signal.SIGTERM, signal.getsignal(signal.SIGTERM))

  def test_the_users_handler_decides(self):
    calls = []
    signal.signal(signal.SIGTERM, lambda signo, frame: calls.append(signo))
    self.assertTrue(stopped.left_to_users_handler())
    # once is enough
    noting = signal.getsignal(signal.SIGTERM)
    self.assertTrue(stopped.left_to_users_handler())
    self.assertIs(signal.getsignal(signal.SIGTERM), noting)
    signal.raise_signal(signal.SIGTERM)
    self.assertEqual((calls, stopped.was()), ([signal.SIGTERM], True))

  def test_nobody_handles_it(self):
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    self.assertFalse(stopped.left_to_users_handler())
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    self.assertTrue(stopped.left_to_users_handler())
    self.assertIs(signal.getsignal(signal.SIGTERM), signal.SIG_IGN)

  def test_a_handler_installed_in_the_block_stays(self):
    from qaboard.signals import interrupted_by_sigterm
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    users = lambda signo, frame: None
    with interrupted_by_sigterm():
      signal.signal(signal.SIGTERM, users)
    self.assertIs(signal.getsignal(signal.SIGTERM), users)


@unittest.skipIf(os.name == 'nt', "no SIGTERM")
class TestBatches(unittest.TestCase):
  def test_the_batch_stops_its_runs_and_starts_no_other(self):
    """On this machine: the runs get SIGTERM, with the time to save why they stop. Those that wait never start"""
    with tempfile.TemporaryDirectory() as tmp:
      run = "import signal, sys, time, pathlib\n" \
            "def stop(*_): pathlib.Path(sys.argv[1] + '.saved').touch(); sys.exit(1)\n" \
            "signal.signal(signal.SIGTERM, stop); pathlib.Path(sys.argv[1] + '.started').touch(); time.sleep(60)"
      Path(tmp, 'run.py').write_text(run)
      Path(tmp, 'batch.py').write_text(f"""
import sys
from types import SimpleNamespace
from qaboard import stopped
from qaboard.runners.local import LocalRunner
class Job:
  def __init__(self, name):
    # `cd`, as for subprojects: the shell doesn't replace itself by the run
    self.runner = LocalRunner(SimpleNamespace(command=f"cd {tmp} && {sys.executable} run.py {{name}}; true", job_options={{'cwd': '{tmp}'}}, rel_input_path=name))
  def start(self, **kwargs):
    return self.runner.start(**kwargs)
try:
  LocalRunner.start_jobs([Job(name) for name in 'abc'], {{'concurrency': 2}})
except KeyboardInterrupt:
  print(stopped.was(), flush=True)
""")
      process = subprocess.Popen([sys.executable, 'batch.py'], cwd=tmp, env={**os.environ, 'PYTHONPATH': str(ROOT)}, stdout=subprocess.PIPE, text=True)
      self.addCleanup(process.kill)
      deadline = time.time() + 30
      while len(list(Path(tmp).glob('*.started'))) < 2 and time.time() < deadline:
        time.sleep(0.05)
      process.terminate()
      out, _ = process.communicate(timeout=30)
      self.assertEqual(out.strip(), 'True')
      self.assertEqual(sorted(p.name for p in Path(tmp).glob('?.*')), ['a.saved', 'a.started', 'b.saved', 'b.started'])

  def test_runs_that_never_started_say_so(self):
    from qaboard.runners import job as job_module
    run_context = SimpleNamespace(obj={}, rel_input_path='c.csv', is_failed=lambda verbose: True, output_dir=Path('/none'))
    job = SimpleNamespace(run_context=run_context, qaboard_output=None, why_failed=None, returncode=None)
    with mock.patch.object(job_module, 'notify_qa_database') as notify, mock.patch.object(job_module, 'saved_metrics', return_value={}), mock.patch('qaboard.config.uploads_files', False, create=True):
      job_module.JobGroup.settle_pending_run(job, {}, stopped_batch='stopped by SIGTERM after 12 s')
      self.assertEqual(notify.call_args.kwargs['data'], {'stopped': 'its batch was stopped by SIGTERM after 12 s'})
      job_module.JobGroup.settle_pending_run(job, {})
      self.assertNotIn('data', notify.call_args.kwargs)


if __name__ == '__main__':
  unittest.main()
