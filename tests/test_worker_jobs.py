"""
Tests for the dask runner's worker jobs (qaboard/runners/worker_jobs.py) and for what QA-Board is told of the runs they
take with them. The logs and answers of schedulers are those of real ones: tests/realworld/schedulers/ runs `qa batch` on them.
"""
import gc
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from qaboard import stopped
from qaboard.runners import worker_jobs
from qaboard.runners.worker_jobs import WorkerJobs, end_of_log, grid_engine_says, oar_says, queued_jobs

try:
  import dask_jobqueue # noqa: F401
  has_dask = True
except ImportError:
  has_dask = False


class FakeCluster:
  """What WorkerJobs uses of dask-jobqueue's clusters: they name jobs again after those they lost"""
  def __init__(self):
    self.worker_spec: dict = {}
    self.workers: dict = {}
    self.scheduler_info: dict = {'workers': {}}
    self.submitted = 0
    self.closed: list[str] = []
    self.loop = SimpleNamespace(add_callback=lambda close: close())

  def scale(self, jobs: int):
    while len(self.worker_spec) < jobs:
      self.worker_spec[next(f'SLURMCluster-{i}' for i in range(100) if f'SLURMCluster-{i}' not in self.worker_spec)] = {}
    for name in self.worker_spec:
      if name not in self.workers:
        self.submitted += 1
        job_id = str(self.submitted)
        self.workers[name] = SimpleNamespace(job_id=job_id, close=lambda job_id=job_id: self.closed.append(job_id))

  def connect(self, *names):
    for name in names:
      self.scheduler_info['workers'][f'tcp://{name}'] = {'name': name}

  def lose(self, name):
    self.scheduler_info['workers'].pop(f'tcp://{name}', None)
    self.workers.pop(name, None)


class TestWorkerJobs(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.logs = Path(tmp.name)
    self.now = 1000.0
    self.cluster = FakeCluster()
    self.queued: set | None = set()
    for patch in (mock.patch.object(worker_jobs.time, 'time', lambda: self.now), mock.patch.object(worker_jobs, 'queued_jobs', lambda _: self.queued)):
      patch.start()
      self.addCleanup(patch.stop)
    ui = mock.patch.object(worker_jobs, 'ui')
    self.ui = ui.start()
    self.addCleanup(ui.stop)

  def start(self, wanted=2, runs_per_job=2, cluster_type='slurm') -> WorkerJobs:
    self.cluster.scale(wanted)
    return WorkerJobs(self.cluster, cluster_type, wanted, runs_per_job, self.logs)

  def said(self) -> str:
    return '\n'.join(str(call.args[0]) for call in self.ui.mock_calls if call.args)

  def check(self, jobs: WorkerJobs, runs_left: int, after: float = 0):
    self.now += after
    return jobs.check(runs_left)

  def test_replaces_the_jobs_that_end(self):
    jobs = self.start()
    self.cluster.connect('SLURMCluster-0', 'SLURMCluster-1')
    self.assertIsNone(self.check(jobs, 10))
    (self.logs / 'qa12345678_dask-1.err').write_text("[qaboard] start: qa run\nslurmstepd-node2: error: *** JOB 1 ON node2 CANCELLED AT 2026-12-28T05:59:15 DUE TO TIME LIMIT ***\n")
    self.cluster.lose('SLURMCluster-0')
    self.check(jobs, 10, after=5)
    self.assertEqual(self.cluster.submitted, 2)  # the worker may come back
    self.check(jobs, 10, after=20)
    self.assertEqual(self.cluster.submitted, 3)
    self.assertIn('Worker job 1 ended before the batch did: slurmstepd-node2: error: *** JOB 1 ON node2', self.said())
    self.assertIn('Starting 1 worker job(s) instead: 10 runs left.', self.said())
    # under the name of the one it replaces: we know the new one
    self.check(jobs, 10, after=5)
    self.assertEqual(jobs.jobs, {'SLURMCluster-0': '3', 'SLURMCluster-1': '2'})
    self.assertEqual(jobs.why_ended('SLURMCluster-0'), jobs.last_why)

  def test_stopped_in_the_web_app(self):
    """The server cancels the jobs: we don't start others"""
    from qaboard.runners.dask_runner import batch_was_stopped
    jobs = self.start()
    self.cluster.connect('SLURMCluster-0', 'SLURMCluster-1')
    self.check(jobs, 10)
    self.cluster.lose('SLURMCluster-0')
    self.check(jobs, 10, after=1)
    self.now += 30
    with mock.patch('qaboard.api.get_output', return_value={'id': 7, 'batch_stopped_at': '2026-12-28T08:29:37Z'}) as get_output:
      self.assertEqual(jobs.check(10, lambda: batch_was_stopped([{}, {'id': 7}])), "the batch was stopped from QA-Board")
    get_output.assert_called_once_with(7)
    self.assertEqual(self.cluster.submitted, 2)
    with mock.patch('qaboard.api.get_output', return_value=None):  # the server is away
      self.assertFalse(batch_was_stopped([{'id': 7}]))
    self.assertFalse(batch_was_stopped([{}]))  # offline

  def test_words_that_come_later(self):
    """PBS copies the job's logs once it ended"""
    jobs = self.start(cluster_type='pbs')
    self.cluster.connect('SLURMCluster-0')
    self.check(jobs, 1)
    def sleep(seconds):
      self.now += seconds
      if self.now >= 1005:
        (self.logs / '1.controller.ER').write_text("=>> PBS: job killed: mem 3291544kb exceeded limit 976896kb\n")
    with mock.patch.object(worker_jobs.time, 'sleep', sleep):
      self.assertEqual(jobs.why_ended('SLURMCluster-0'), "=>> PBS: job killed: mem 3291544kb exceeded limit 976896kb")
      self.assertEqual(self.now, 1005)
      # never more than once for a job
      self.assertIsNone(jobs.why_ended('SLURMCluster-1'))
      waited = self.now
      self.assertIsNone(jobs.why_ended('SLURMCluster-1'))
      self.assertEqual(self.now, waited)

  def test_not_more_than_the_runs_left_need(self):
    jobs = self.start()
    self.cluster.connect('SLURMCluster-0', 'SLURMCluster-1')
    self.check(jobs, 10)
    self.cluster.lose('SLURMCluster-0')
    self.check(jobs, 2, after=1)
    self.check(jobs, 2, after=30)
    self.assertEqual(self.cluster.submitted, 2)
    self.assertEqual(list(jobs.jobs), ['SLURMCluster-1'])

  def test_several_workers_per_job(self):
    jobs = self.start(wanted=1)
    self.cluster.connect('SLURMCluster-0-0', 'SLURMCluster-0-1')
    self.check(jobs, 10)
    self.cluster.lose('SLURMCluster-0-1')
    self.check(jobs, 10, after=1)
    self.check(jobs, 10, after=30)
    self.assertEqual(jobs.jobs, {'SLURMCluster-0': '1'})
    self.cluster.lose('SLURMCluster-0-0')
    self.check(jobs, 10, after=1)
    self.check(jobs, 10, after=30)
    self.assertEqual(self.cluster.submitted, 2)

  def test_jobs_that_wait_in_the_queue(self):
    jobs = self.start()
    self.queued = {'1', '2'}
    for _ in range(100):
      self.assertIsNone(self.check(jobs, 10, after=60))
    self.queued = None  # the scheduler doesn't answer: we can't tell
    self.check(jobs, 10, after=60)
    self.check(jobs, 10, after=60)
    self.assertEqual(self.cluster.submitted, 2)
    # cancelled: missing twice in a row
    self.queued = {'2'}
    self.check(jobs, 10, after=60)
    self.assertEqual(self.cluster.submitted, 2)
    self.check(jobs, 10, after=5)
    self.assertEqual((self.cluster.submitted, self.cluster.closed), (3, ['1']))
    self.assertIn("Worker job 1 ended before its worker started", self.said())

  def test_gives_up_on_jobs_that_cannot_start(self):
    jobs = self.start(wanted=1)
    why = None
    for number in range(1, 10):
      (self.logs / f'qa12345678_dask-{number}.err').write_text("slurm_script: line 11: module: command not found\n")
    for _ in range(20):
      why = why or self.check(jobs, 10, after=31)
    self.assertEqual(why, "3 worker jobs in a row ended before their worker started: slurm_script: line 11: module: command not found")
    self.assertEqual(self.cluster.submitted, 3)

  def test_gives_up_when_jobs_end_without_a_run_ending(self):
    def loses_jobs(run_ends: bool):
      self.cluster = FakeCluster()
      jobs = self.start(wanted=1)
      for number in range(1, 20):
        name = next(iter(self.cluster.workers))
        self.cluster.connect(name)
        self.check(jobs, 10, after=1)
        self.cluster.lose(name)
        self.check(jobs, 10, after=1)
        if run_ends:
          jobs.run_ended()
        if why := self.check(jobs, 10, after=30):
          return number, why
      return None
    self.assertEqual(loses_jobs(run_ends=False), (4, "4 worker jobs in a row ended before any run did"))
    self.assertIsNone(loses_jobs(run_ends=True))


class TestSchedulersWords(unittest.TestCase):
  def test_end_of_log(self):
    cases = {
      'qa12_dask-37.err': ("slurmstepd-node1: error: Detected 1 oom_kill event in StepId=37.batch. Some of the step tasks have been OOM Killed.\n",
                           "slurmstepd-node1: error: Detected 1 oom_kill event in StepId=37.batch. Some of the step tasks have been OOM Killed."),
      '37.controller.ER': ("2026-12-28 06:23:51,728 - distributed.dask_worker - INFO - End worker\n=>> PBS: job killed: walltime 76 exceeded limit 60\n",
                           "=>> PBS: job killed: walltime 76 exceeded limit 60"),
      'worker-37.log': ("001 (037.000.000) 2026-12-28 06:50:24 Job executing on host: <172.20.0.4:9618>\n...\n012 (037.000.000) 2026-12-28 06:50:44 Job was held.\n\t"
                        "Error from slot1_1@node1: memory usage exceeded request_memory\n\tCode 34 Subcode 0\n...\n",
                        "Error from slot1_1@node1: memory usage exceeded request_memory"),
      'qa12_dask.o37': ("[qaboard] start: qa run\n          logs: /runs/a/log.dask.txt\n2026-12-28 06:54:11,902 - distributed.worker - INFO - Threads: 2\nmodule: command not found\n",
                        "module: command not found"),
      'qa12_dask.o137': ("another job's\n", None),
    }
    for name, (log, expected) in cases.items():
      with self.subTest(name), tempfile.TemporaryDirectory() as directory:
        Path(directory, name).write_text(log)
        self.assertEqual(end_of_log(Path(directory), '37'), expected)

  def on_path(self, **commands: str):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    for name, output in commands.items():
      path = Path(tmp.name, name)
      path.write_text(f"#!/bin/sh\ncat <<'EOF'\n{output}\nEOF\n")
      path.chmod(0o755)
    return mock.patch.dict(os.environ, {'PATH': f"{tmp.name}:/usr/bin:/bin"})

  def test_grid_engine(self):
    accounting = "jobnumber    4\nfailed       {}\nexit_status  137                  (Killed)\nmaxvmem      195.691MB"
    with self.on_path(qacct=accounting.format('37  : qmaster enforced h_rt, h_cpu, or h_vmem limit')):
      self.assertEqual(grid_engine_says('4'), "qmaster enforced h_rt, h_cpu, or h_vmem limit (its maxvmem: 195.691MB)")
    for nothing in ('0', '100 : assumedly after job'):
      with self.on_path(qacct=accounting.format(nothing)):
        self.assertIsNone(grid_engine_says('4'))
    with mock.patch.dict(os.environ, {'PATH': '/nowhere'}):
      self.assertIsNone(grid_engine_says('4'))

  def test_oar(self):
    events = "    state = Error\n    events = \n2026-12-28 07:31:12> FRAG_JOB_REQUEST: User root requested to frag the job 1\n"
    with self.on_path(oarstat=events + "2026-12-28 07:31:12> WALLTIME: Job [1] reached its walltime (start: 1798443002 + walltime:60 > current time: 1798443072)"):
      self.assertEqual(oar_says('1'), "Job [1] reached its walltime")
    with self.on_path(oarstat=events):
      self.assertIsNone(oar_says('1'))

  def test_queued_jobs(self):
    with self.on_path(squeue="38\n39", qselect="20.controller\n21.controller", condor_q="7",
                      qstat="job-ID  prior   name       user\n------------\n     17 0.50000 qa860009b9 alice        r     12/28/2026 06:53:04"):
      self.assertEqual({t: queued_jobs(t) for t in ('slurm', 'pbs', 'sge', 'htcondor', 'lsf')},
                       {'slurm': {'38', '39'}, 'pbs': {'20', '21'}, 'sge': {'17'}, 'htcondor': {'7'}, 'lsf': None})
    with mock.patch.dict(os.environ, {'PATH': '/nowhere'}):
      self.assertIsNone(queued_jobs('slurm'))

  def test_killed_by(self):
    self.assertEqual(stopped.killed_by(139), "killed by SIGSEGV (segmentation fault)")
    self.assertEqual(stopped.killed_by(-11), "killed by SIGSEGV (segmentation fault)")
    self.assertIn("killed by SIGKILL", stopped.killed_by(137) or '')
    for code in (None, 0, 1, 3, 128, 255):
      self.assertIsNone(stopped.killed_by(code), code)


class TestRunsThatCannotSayWhy(unittest.TestCase):
  """What the runner knows of them reaches QA-Board"""
  def run_command(self, command, oom_kills=(0, 0)):
    from qaboard.runners import dask_runner
    cgroup = mock.Mock(**{'oom_kills.side_effect': oom_kills, 'limit.return_value': 954 * 2**20})
    with mock.patch.object(dask_runner, 'job_cgroup', return_value=cgroup), mock.patch('builtins.print'):
      return dask_runner.run_command(command, None, {}, None, 'abcdefgh')

  def test_run_command(self):
    self.assertEqual(self.run_command('exit 3'), 3)
    self.assertEqual(self.run_command('kill -SEGV $$'), {'return_code': -signal.SIGSEGV, 'why': "killed by SIGSEGV (segmentation fault)"})
    self.assertEqual(self.run_command('kill -KILL $$', oom_kills=(0, 1)),
                     {'return_code': -signal.SIGKILL, 'why': "out of memory: killed by the kernel, its worker job may use 1 GB for all its runs"})
    # the kernel killed a neighbour
    self.assertEqual(self.run_command('exit 3', oom_kills=(0, 1)), 3)

  def test_shared_job(self):
    """The cgroup of a worker job counts the memory of all its runs"""
    from qaboard.runners.dask_runner import run_env
    from qaboard.system_metrics import SHARED_JOB, job_cgroup
    self.assertEqual(run_env({})[SHARED_JOB], '1')
    self.assertIsNone(job_cgroup(environ={SHARED_JOB: '1', 'SLURM_JOB_ID': '1'}))

  def settle(self, output, **job_fields):
    from qaboard.runners import job as job_module
    run_context = SimpleNamespace(obj={}, rel_input_path='c.csv', is_failed=lambda verbose: True, output_dir=Path('/none'), job_options={})
    job = SimpleNamespace(**{'run_context': run_context, 'qaboard_output': None, 'id': 1, 'why_failed': None, 'returncode': None, 'killed_by_scheduler': False, **job_fields})
    class Runner:
      type, reports_failures = 'dask', False
      start_groups = staticmethod(lambda groups, blocking: None)
    group = job_module.JobGroup([job], {'type': 'dask'}, split_by_job_options=False)
    group.Runner = Runner
    outputs = {1: {'id': 1, 'output_dir_url': '/s/none', 'is_failed': False, 'is_pending': False, **output}}
    with mock.patch.object(job_module, 'notify_qa_database') as notify, mock.patch.object(job_module, 'saved_metrics', return_value={}), \
         mock.patch.object(job_module, 'get_outputs', return_value=outputs), mock.patch('qaboard.config.uploads_files', True, create=True):
      failed = group.start(qa_context={})
    return failed, notify.call_args.kwargs.get('data') if notify.called else None

  def test_settled_with_why(self):
    why = "out of memory: killed by the kernel"
    self.assertEqual(self.settle({'is_pending': True}, why_failed=why), (True, {'stopped': why}))
    # the local runner knows what its processes exited with
    self.assertEqual(self.settle({'is_pending': True}, returncode=-11), (True, {'stopped': "killed by SIGSEGV (segmentation fault)"}))
    # PBS sent SIGTERM first: the run could only say that
    job_ended = "its worker job ended 4 times while it ran: =>> PBS: job killed: mem 3291544kb exceeded limit 976896kb"
    self.assertEqual(self.settle({'is_failed': True}, why_failed=job_ended, killed_by_scheduler=True), (True, {'stopped': job_ended}))
    # else what the run said stays
    self.assertEqual(self.settle({'is_failed': True}, why_failed=why), (True, None))
    self.assertEqual(self.settle({}), (False, None))


@unittest.skipUnless(has_dask, "requires the dask extra")
class TestDriverReports(unittest.TestCase):
  def test_report_failed(self):
    from qaboard.runners import dask_runner
    with tempfile.TemporaryDirectory() as directory:
      tasks_path = Path(directory) / 'tasks.json'
      tasks = [{'id': i, 'output_dir': f'/{i}', 'failed_report': {'project': 'group/repo', 'output_dir': f'/{i}'}} for i in range(3)]
      dask_runner.write_tasks(tasks_path, {'tasks': tasks})
      data = json.loads(tasks_path.read_text())
    self.assertEqual(data['failed_report'], {'project': 'group/repo'})
    self.assertEqual(data['tasks'][1]['failed_report'], {'output_dir': '/1'})
    killed, reported, by_scheduler = data['tasks']
    killed['why'] = "killed by SIGSEGV"
    reported['why'] = "killed by SIGTERM"  # it said it failed: that stays
    by_scheduler.update(why="its worker job ended", killed_by_scheduler=True)
    outputs = {0: {'is_pending': True, 'is_failed': False}, 1: {'is_pending': False, 'is_failed': True}, 2: {'is_pending': False, 'is_failed': True}}
    with mock.patch('qaboard.api.get_output', side_effect=outputs.get), mock.patch('qaboard.api._post_results') as post:
      dask_runner.report_failed(data['tasks'], data['failed_report'])
    sent = sorted((json.loads(call.args[1]) for call in post.call_args_list), key=lambda sent: sent['output_dir'])
    self.assertEqual(sent, [{'project': 'group/repo', 'output_dir': '/0', 'data': {'stopped': "killed by SIGSEGV"}},
                            {'project': 'group/repo', 'output_dir': '/2', 'data': {'stopped': "its worker job ended"}}])

  def test_one_run(self):
    """All of its report is in common"""
    from qaboard.runners import dask_runner
    with tempfile.TemporaryDirectory() as directory:
      dask_runner.write_tasks(Path(directory) / 'tasks.json', {'tasks': [{'id': 1, 'failed_report': {'project': 'group/repo'}}]})
      data = json.loads((Path(directory) / 'tasks.json').read_text())
    with mock.patch('qaboard.api.get_output', return_value={'is_pending': True}), mock.patch('qaboard.api._post_results') as post:
      dask_runner.report_failed([{**data['tasks'][0], 'why': 'killed'}], data['failed_report'])
    self.assertEqual(json.loads(post.call_args.args[1]), {'project': 'group/repo', 'data': {'stopped': 'killed'}})


@unittest.skipUnless(has_dask, "requires the dask extra")
class TestWithDaskJobqueue(unittest.TestCase):
  def test_ctrl_c(self):
    """Importing dask_jobqueue replaces the SIGINT handler by one that exits with 0"""
    code = """
import signal, sys
signal.signal(signal.SIGINT, lambda *_: sys.exit(7))
from qaboard.runners.dask_runner import import_jobqueue
import_jobqueue()
signal.raise_signal(signal.SIGINT)
"""
    self.assertEqual(subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).parent.parent).returncode, 7)

  def test_jobs_lost_together(self):
    """It's one of the 4 tries of a run, however many jobs end at that moment"""
    now = 1000.0
    task = SimpleNamespace(suspicious=0)
    scheduler = SimpleNamespace(tasks={'run': task, 'other': SimpleNamespace(suspicious=0)})
    with mock.patch.object(worker_jobs.time, 'time', lambda: now):
      plugin = worker_jobs.lost_together()
      for wave in (1, 2, 3):
        for _ in range(6):
          task.suspicious += 1
          self.assertLessEqual(task.suspicious, wave + 1)
          plugin.remove_worker(scheduler, 'tcp://worker')
          now += 0.1
        self.assertEqual(task.suspicious, wave)
        now += 60

  def test_folder_with_a_space(self):
    from qaboard.runners.dask_runner import DaskOptions, jobqueue_kwargs, path_for_directives
    with tempfile.TemporaryDirectory() as directory:
      home, logs = Path(directory, 'home'), Path(directory, "my project (v2)", 'dask', 'abcdefgh')
      home.mkdir()
      logs.mkdir(parents=True)
      with mock.patch.dict(os.environ, {'HOME': str(home)}), mock.patch.object(sys, 'executable', '/my venv/bin/python'):
        kwargs = jobqueue_kwargs(DaskOptions(cluster={'type': 'slurm'}), 'slurm', 'qaabcdefgh_dask', logs)
        self.assertEqual(path_for_directives(logs), Path(kwargs['log_directory']))
      self.assertNotIn(' ', kwargs['log_directory'])
      self.assertEqual(Path(kwargs['log_directory']).resolve(), logs.resolve())
      self.assertEqual(kwargs['python'], "'/my venv/bin/python'")
      self.assertEqual(path_for_directives(home), home)

  def test_finished_runs_are_forgotten(self):
    """Dask starts again finished tasks whose worker is gone, while someone holds their future: `wait` does after a timeout"""
    import distributed
    from qaboard.runners.dask_runner import run_tasks
    held = []
    close = distributed.Client.close
    def record_then_close(client, *args, **kwargs):
      time.sleep(0.5)  # the client's loop handles what was released
      held.extend(client.futures)
      return close(client, *args, **kwargs)
    with tempfile.TemporaryDirectory() as directory:
      tasks = [{'command': f'sleep {seconds}', 'cwd': directory, 'output_dir': f'{directory}/{seconds}'} for seconds in ('0.5', '0.6', '1.5')]
      gc.disable()  # or it would collect them sooner or later
      try:
        with mock.patch.object(distributed.Client, 'close', record_then_close), mock.patch('qaboard.runners.dask_runner.poll_interval', 0.1), \
             mock.patch('qaboard.runners.dask_runner.signal.signal'), mock.patch('qaboard.runners.dask_runner.ui'), mock.patch('builtins.print'):
          run_tasks(tasks, {'command_id': 'abcdefgh-1234', 'batch_dir': directory, 'concurrency': 3, 'cluster': {'type': 'local'}})
      finally:
        gc.enable()
    self.assertEqual(held, [])

  def test_jobs_that_ended_are_closed(self):
    """PBS, SGE... refuse to cancel a job that ended: the cluster would then not start others"""
    import asyncio
    from qaboard.runners.dask_runner import recording_job_class
    class Job:
      job_id: str | None = '12'
      async def close(self):
        raise RuntimeError("qdel: Unknown Job Id 12")
    job = recording_job_class(Job, [])()
    asyncio.run(job.close())
    job.job_id = None
    with self.assertRaises(RuntimeError):
      asyncio.run(job.close())


if __name__ == '__main__':
  unittest.main()
