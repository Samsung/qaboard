"""
The dask runner's worker jobs on Slurm, PBS, SGE...: which ended before the batch did, why, and others in their place.

dask-jobqueue submits jobs and doesn't look at them again. Jobs end before the batch all the time: they reach their
time limit, their node dies, they are preempted, someone cancels them. Dask starts their runs again on the workers that
are left (4 times at most, `distributed.scheduler.allowed-failures`), but when none is left, the batch would wait for nothing.

A job has ended when:
- its worker was connected and isn't anymore, for LOST_AFTER seconds. dask-jobqueue cancels the job by then (after
  `distributed.deploy.lost-worker-timeout`, 15 s): if the scheduler put it back in its queue (Slurm does when a node
  dies), it doesn't start next to its replacement.
- its worker never connected, and the scheduler doesn't have it in its queue anymore (LIST_COMMANDS): it was cancelled
  while it waited, or its script failed.
Then we submit another, if there are runs for it, unless they die in a row without a run ending.
"""
import math
import re
import subprocess
import time
from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any

from .. import ui

# How long a worker may be away, in seconds: Dask's nanny restarts its worker when it uses too much memory
LOST_AFTER = 20.0
# Jobs that end within so many seconds of each other end for the same reason
LOST_TOGETHER = 5.0
# How often we ask the scheduler for the jobs whose worker didn't connect yet
LIST_EVERY = 30.0
# Jobs that end before their worker connects, in a row, before we give up: the same would happen to the next ones
MAX_FAILED_STARTS = 3
# Worker jobs that end without a run ending in between, for each we want: as many as Dask's tries of a run
MAX_LOST_PER_JOB = 4

# Our jobs that wait or run: the first number of each line is an id. Not for LSF and Moab, never tried on real ones:
# there, jobs that end before their worker connects aren't found. HTCondor: not the jobs on hold (5), nor removed (3),
# done (4): they won't run.
LIST_COMMANDS = {
  'slurm': ['squeue', '--me', '--noheader', '--format=%i'],
  'pbs': ['sh', '-c', 'qselect -u "$(id -un)"'],
  'sge': ['sh', '-c', 'qstat -u "$(id -un)"'],
  'htcondor': ['condor_q', '-constraint', 'JobStatus < 3 || JobStatus > 5', '-autoformat', 'ClusterId'],
  'oar': ['sh', '-c', 'oarstat --user "$(id -un)"'],
}

# What schedulers write in the logs of the jobs they kill. HTCondor puts them on hold, and says why on the next line
SCHEDULER_SAYS = re.compile(r'^\s*(slurmstepd.*\*\*\* .*|slurmstepd.*oom.?kill.*|=>> PBS: .*|.*## OAR .*KILLED.*)$|Job was held\.\n\s*(.*)$',
                            re.IGNORECASE | re.MULTILINE)

# Those that only write why some seconds after the job ended, and how long we wait for it: PBS copies the job's logs (once
# dask-jobqueue cancels it, 15 s later, when some of its processes are left), Grid Engine writes its accounting (flush_time: 15 s),
# HTCondor its event log once the job is on hold
LATE_WORDS = {'pbs': 30.0, 'sge': 30.0, 'htcondor': 10.0}
# What isn't why: run_command's lines and Dask's
OUR_LINES = re.compile(r'\[qaboard\] .*|logs: .*|.* - distributed\..*')


def queued_jobs(cluster_type: str) -> set[str] | None:
  """The ids of our jobs that wait or run. None when we can't tell, e.g. the scheduler is busy"""
  command = LIST_COMMANDS.get(cluster_type)
  if command is None:
    return None
  try:
    listed = subprocess.run(command, capture_output=True, text=True, timeout=60)
  except (OSError, subprocess.TimeoutExpired):
    return None
  if listed.returncode != 0:
    return None
  return {match.group(1) for line in listed.stdout.splitlines() if (match := re.match(r'\s*(\d+)', line))}


def grid_engine_says(job_id: str) -> str | None:
  """Grid Engine writes nothing in the job's logs, but in its accounting, some seconds after the job ends (flush_time)"""
  try:
    accounting = subprocess.run(['qacct', '-j', job_id], capture_output=True, text=True, timeout=30).stdout
  except (OSError, subprocess.TimeoutExpired):
    return None
  # `failed       37  : qmaster enforced h_rt, h_cpu, or h_vmem limit`. 0: it ended well. 100, "assumedly after job":
  # it was killed, but Grid Engine doesn't say why
  failed = re.search(r'^failed\s+(?!0\b|100\b)\d+\s*:\s*(.+?)\s*$', accounting, re.MULTILINE)
  memory = re.search(r'^maxvmem\s+(\S+)', accounting, re.MULTILINE)
  return f"{failed.group(1)} (its maxvmem: {memory.group(1)})" if failed and memory else failed.group(1) if failed else None


def oar_says(job_id: str) -> str | None:
  """OAR's job logs only say `Job 1 KILLED`: its events say when it's the time limit"""
  try:
    events = subprocess.run(['oarstat', '-fj', job_id], capture_output=True, text=True, timeout=30).stdout
  except (OSError, subprocess.TimeoutExpired):
    return None
  walltime = re.search(r'> WALLTIME: (.+?)(?: \(|$)', events, re.MULTILINE)
  return walltime.group(1) if walltime else None


def end_of_log(log_directory: Path, job_id: str, lines: int = 3) -> str | None:
  """Why the scheduler killed the job, if it says so in the job's logs, else the last lines they have, but Dask's and ours"""
  last = []
  names_job = re.compile(rf'(?<!\d){re.escape(job_id)}(?!\d)')
  for path in sorted(log_directory.glob('*')):
    if not names_job.search(path.name):
      continue
    try:
      with path.open('rb') as f:
        f.seek(max(0, path.stat().st_size - 20_000))
        text = f.read().decode(errors='replace')
    except OSError:
      continue
    if said := [line or held for line, held in SCHEDULER_SAYS.findall(text)]:
      return said[-1]
    if path.suffix != '.log':  # HTCondor's events
      last.extend([line for line in map(str.strip, text.splitlines()) if line and not OUR_LINES.fullmatch(line)][-lines:])
  return '\n'.join(last[-lines:]) or None


def lost_together():
  """
  A plugin of Dask's scheduler. Jobs that started together reach their time limit together: Dask gives the runs of the
  first one to the next, that ends a moment later, and so on. Each time is one of the run's 4 tries: a run could fail
  without having had the time to run once more. Here, tries lost within LOST_TOGETHER seconds are one.
  """
  from distributed.diagnostics.plugin import SchedulerPlugin

  class LostTogether(SchedulerPlugin):
    def __init__(self):
      self.lost: dict[Any, tuple[int, float]] = {}  # task: how many tries it lost, and when the last one

    def remove_worker(self, scheduler, worker, **kwargs):
      now = time.time()
      for key, task in scheduler.tasks.items():
        tries, last = self.lost.get(key, (0, -math.inf))
        if task.suspicious <= tries:
          continue
        if now - last < LOST_TOGETHER:
          task.suspicious = tries
        self.lost[key] = (task.suspicious, now)
  return LostTogether()


class WorkerJobs:
  """`cluster`: dask-jobqueue's, scaled to `wanted` jobs that do `runs_per_job` runs at the same time"""
  def __init__(self, cluster, cluster_type: str, wanted: int, runs_per_job: int, log_directory: Path):
    self.cluster = cluster
    self.cluster_type = cluster_type
    self.wanted = wanted
    self.runs_per_job = runs_per_job
    self.log_directory = log_directory
    # name of the job for Dask -> its id for the scheduler: those that wait or run, and all we had
    self.jobs: dict[str, str] = {}
    self.ids: dict[str, str] = {}
    self._connected: set[str] = set()
    self._away_since: dict[str, float] = {}
    self._not_queued: set[str] = set()
    self._listed_at = time.time()
    self._wait_until: dict[str, float] = {}
    self._failed_starts = 0
    self._lost = 0
    # why the last job that ended before the batch did, when we know
    self.last_why: str | None = None

  def run_ended(self) -> None:
    self._lost = 0

  @property
  def finds_unstarted_jobs(self) -> bool:
    return self.cluster_type in LIST_COMMANDS

  def why_ended(self, name: str) -> str | None:
    job_id = self.ids.get(self._job_of(name))
    if not job_id:
      return self.last_why
    why = self._why(job_id)
    if self.cluster_type in LATE_WORDS and not why and not self.last_why:
      # once per job: several runs may have died with it
      until = self._wait_until.setdefault(job_id, time.time() + LATE_WORDS[self.cluster_type])
      while not why and time.time() < until:
        time.sleep(1)
        why = self._why(job_id)
    return why or self.last_why

  def _why(self, job_id: str) -> str | None:
    ask = {'sge': grid_engine_says, 'oar': oar_says}.get(self.cluster_type)
    return (ask(job_id) if ask else None) or end_of_log(self.log_directory, job_id)

  def _job_of(self, worker_name: str) -> str:
    """Jobs with several `processes` have a worker for each, named after the job: `SLURMCluster-0-1`"""
    return worker_name if worker_name in self.ids else worker_name.rpartition('-')[0]

  def check(self, runs_left: int, was_stopped: Callable[[], bool] = lambda: False) -> str | None:
    """
    Replaces the jobs that ended. Returns why the batch can't go on, when it can't. `was_stopped`: whether someone
    stopped the batch in the web app, where the server cancels its jobs.
    """
    now = time.time()
    ended: list[tuple[str, bool]] = []  # their ids, and whether their worker connected
    # SpecCluster forgets the jobs it lost: we keep them
    for name, job in list(self.cluster.workers.items()):
      if not getattr(job, 'job_id', None):
        continue
      # HTCondor's are "12.0"; PBS's, "12" as dask-jobqueue keeps them, are listed as "12.server"
      job_id = str(job.job_id).partition('.')[0]
      if self.ids.get(name) == job_id:
        continue
      # when we scale it, the cluster also starts again the jobs it just lost, and it reuses their names
      if name in self.jobs:
        ended.append(self._forget(name))
      self.jobs[name] = self.ids[name] = job_id
    connected = {self._job_of(str(worker['name'])) for worker in list(self.cluster.scheduler_info['workers'].values())}
    if connected - self._connected:
      self._failed_starts = 0
    self._connected |= connected
    for name in [*self._lost_jobs(connected, now), *self._unstarted_jobs(now)]:
      ended.append(self._forget(name))
      # The cluster forgets it too: it gives its name to the next one, that it wouldn't start if it still had this one
      self.cluster.worker_spec.pop(name, None)
      if job := self.cluster.workers.pop(name, None):
        self.cluster.loop.add_callback(job.close) # cancels it, e.g. when the scheduler put it back in its queue
    for job_id, started in ended:
      self._lost += started
      self._failed_starts += not started
      why = self.last_why = self._why(job_id)
      ui.warning(f"Worker job {job_id} ended {'before the batch did' if started else 'before its worker started'}: "
                 + (why or "cancelled, or its node died? Its logs don't say"))
    if ended and was_stopped():
      return "the batch was stopped from QA-Board"
    gives_up = self._failed_starts >= MAX_FAILED_STARTS or self._lost >= MAX_LOST_PER_JOB * self.wanted
    missing = min(self.wanted, math.ceil(runs_left / self.runs_per_job)) - len(self.jobs)
    if ended and missing > 0 and not gives_up:
      ui.echo(f"Starting {missing} worker job(s) instead: {runs_left} run{'s' if runs_left != 1 else ''} left.")
      self.cluster.scale(jobs=len(self.cluster.worker_spec) + missing)
    if gives_up and not self.jobs:
      return ((f"{self._failed_starts} worker jobs in a row ended before their worker started" if self._failed_starts >= MAX_FAILED_STARTS
               else f"{self._lost} worker jobs in a row ended before any run did") + (f": {self.last_why}" if self.last_why else ''))
    return None

  def _forget(self, name: str) -> tuple[str, bool]:
    """The job ended: its id, and whether its worker connected"""
    started = name in self._connected
    self._connected.discard(name)
    self._away_since.pop(name, None)
    return self.jobs.pop(name), started

  def _lost_jobs(self, connected: Collection[str], now: float) -> list[str]:
    lost = []
    for name in self.jobs:
      if name in connected or name not in self._connected:
        self._away_since.pop(name, None)
      elif now - self._away_since.setdefault(name, now) >= LOST_AFTER:
        lost.append(name)
    return lost

  def _unstarted_jobs(self, now: float) -> list[str]:
    """Those that the scheduler doesn't have, twice in a row: their worker may just be connecting"""
    waiting = [name for name in self.jobs if name not in self._connected]
    if not waiting or not self.finds_unstarted_jobs or (now - self._listed_at < LIST_EVERY and not self._not_queued):
      return []
    self._listed_at = now
    queued = queued_jobs(self.cluster_type)
    if queued is None:
      return []
    not_queued = {name for name in waiting if self.jobs[name] not in queued}
    gone = [name for name in waiting if name in not_queued & self._not_queued]
    self._not_queued = not_queued.difference(gone)
    return gone
