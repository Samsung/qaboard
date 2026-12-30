"""
Run `qa run` commands on a pool of long-lived Dask workers.

Why? With the LSF (or Kubernetes...) runner each run is 1 job, and pays the scheduling/allocation overhead.
Here we ask the scheduler for a few worker jobs, and each worker executes many runs, with a bounded concurrency.

Where the workers run: `cluster.type`
- `lsf` (default): dask_jobqueue.LSFCluster, with defaults from `runners.lsf` (queue, project, resources, max_memory, options).
- `slurm`, `pbs`, `sge`, `htcondor`, `oar`, `moab`: the matching dask_jobqueue class (SLURMCluster...).
  The rest of `cluster` are its kwargs. Defaults: cores=1, processes=1, memory=4GB (htcondor: disk=1GB), and no
  walltime directive (the queue decides, set `walltime` to choose). On OAR, set `walltime`: the walltime is on the
  same line as the cores, so dask-jobqueue's default (30 minutes) applies (`qa doctor` warns about it).
  `cores // processes` runs at the same time per worker, `cores` per job.
- `kubernetes`: dask_kubernetes.operator.KubeCluster (needs the Dask operator in the cluster: `qa doctor` checks it).
  Image, namespace, resources, env, run_as, mounts, image_pull_secrets, node_selector, tolerations default
  to `runners.kubernetes` (`cluster` can override image, namespace, resources, env). The image needs qa and distributed.
  The rest of `cluster` are KubeCluster kwargs (e.g. resource_timeout, idle_timeout, scheduler_service_type).
  `threads_per_worker` (default 1) runs per worker pod. The DaskCluster is named "qa-{command_id[:8]}-dask-{random}"
  (we never connect to an existing one) and labeled like the kubernetes runner's Jobs (qaboard.io/command-id,
  qaboard.io/project...): the operator puts the labels on its pods too. If `qa batch` dies without deleting it,
  the operator deletes it once idle for `idle_timeout` (default 600s).
  The scheduler pod requests 1 CPU and 2Gi, without the workers' mounts or node_selector. The pods get the kubernetes
  runner's security context (no privilege escalation, no capabilities, seccomp RuntimeDefault).
  The scheduler is unauthenticated, and the tasks it sends carry the runs' environment: restrict who can reach it
  with a NetworkPolicy (docs: dask-integration).
  KubeCluster always uses the current kubeconfig context (in a pod, its ServiceAccount): a different `context` is an error.
  Runs get qa's environment, minus PATH, HOME... (none with `runners.kubernetes.forward_env: false`).
  `pip install qaboard[dask-kubernetes]`.
- `local`: distributed.LocalCluster, on the machine running `qa batch`, for tests and big machines.
  `n_workers`/`threads_per_worker` default to 1 worker with `concurrency` threads. Other LocalCluster kwargs work too.

Modes:
- By default, `qa batch` starts a Dask scheduler in-process (Kubernetes: a scheduler pod), and starts worker jobs
  named "{command_id[:8]}_dask" on LSF, "qa{command_id[:8]}_dask" elsewhere (SGE and Torque want a letter first).
  They are stopped when the batch ends. If the scheduler refuses the worker jobs, we stop with its error. If no worker
  starts within `worker_start_timeout` seconds, we stop too (default: 900 on kubernetes and local, else 0: wait).
  Worker jobs that end before the batch (their time limit, a node that died...) are replaced: worker_jobs.py.
- With --no-wait, the same logic runs in a "driver" job, named "{command_id[:8]}_dask_driver" on LSF,
  "qa{command_id[:8]}_drv" on Slurm, PBS... (Torque keeps 15 characters), "qa-{command_id[:8]}-dask-driver" on Kubernetes.
  The driver gets qa's environment with the job on LSF and Slurm, else from a file in the home folder that only its
  user can read (write_driver_env), and its paths and the runs from logs_dir/tasks.json.
  It's sent with:
  - lsf, kubernetes: the matching runner's submit_detached(). `driver` are options of that runner for this job
    (e.g. a CPU queue). Default: `runners.lsf` / `runners.kubernetes`. On Kubernetes the driver pod creates the
    DaskCluster: its ServiceAccount needs the permissions `qa doctor` lists.
  - slurm, pbs...: the scheduler's submit command (sbatch, qsub...), with a job script made by dask-jobqueue from
    the workers' kwargs (queue, account...) but not their resources or walltime (cores, memory, walltime,
    resource_spec, job_extra_directives...): cores=1, processes=1, memory=2GB, overridden by `driver`.
    The driver then submits the workers from the node it runs on: it must be allowed to (it usually is).
  - local: a background process on this machine. Its PID is in the logs directory, in driver.pid.
- If `scheduler_address` is set, we connect to an existing Dask cluster (started by you, e.g. `dask scheduler`
  + `dask worker` sent via bsub/sbatch). With --no-wait, the driver job connects to it. If we can't send a driver
  (e.g. no bsub/sbatch here), we send all runs at once and `concurrency` is not enforced.

Stopping a batch (from QA-Board, which calls stop_jobs with the command's `cluster_type`, `scheduler_address`...):
- `scheduler_address`: we tell `qa batch` (or its driver) to stop, and kill the runs on the workers.
- lsf: `bkill -J "{command_id[:8]}*"` (via QA_RUNNERS_LSF_BRIDGE if set).
- slurm: `scancel --name`. sge: `qdel` with the job names. pbs, moab: `qselect -N` then `qdel` (moab: if it
  runs on Torque/PBS). oar: `oardel --sql` on the job names. htcondor: `condor_rm -constraint` on JobBatchName.
  With the job options' `user` (the server gives it), only that user's jobs: `--user`, `-u`, job_user, Owner.
  These run where stop_jobs runs: the QA-Board server needs the scheduler's command line tools.
- kubernetes: deletes the batch's DaskCluster(s) and its Jobs (the driver), by labels: `qaboard.io/command-id`, and
  `qaboard.io/project` when the job options' `kubernetes` has `project` (the server gives it).
- local: can't be stopped remotely, kill the driver (driver.pid) or `qa batch`.

Logs (driver, workers, list of runs) are saved in the batch directory, under dask/{command_id[:8]}.
Each run's output is in its output directory, in log.dask.txt.

Setup: `pip install qaboard[dask]`. Workers need the same python environment and see the same files (shared filesystem).

qaboard.yaml:
  runners:
    default: dask
    dask:
      concurrency: 20                # max runs in flight for a `qa batch`
      # scheduler_address: tcp://my-host:8786
      cluster:                       # type, then kwargs for its cluster class, they override the defaults
        type: lsf                    # default
        cores: 4                     # runs per worker job (each run is a thread in the worker)
        memory: 32GB                 # per worker job, so it should cover `cores` runs
        # walltime: "24:00"
        # interface: ib0
      driver:                        # LSF options for the --no-wait driver job. Default: runners.lsf
        queue: some_cpu_queue
        max_memory: 2000

  # Slurm
  runners:
    dask:
      cluster:
        type: slurm
        queue: gpu                   # partition
        account: algo
        cores: 4
        memory: 32GB
        walltime: "12:00:00"
        job_extra_directives: ["--gres=gpu:1"]
      driver:                        # kwargs for the --no-wait driver job, over the above (without the resources,
        queue: cpu                   # walltime and job_extra_directives) with cores=1, memory=2GB
        walltime: "48:00:00"         # it runs until the last run ends

  # Kubernetes
  runners:
    kubernetes:                      # also used by the kubernetes runner
      namespace: algo-qa
      image: registry.example.com/algo/qa-env:2026.11   # with qa, distributed, and your code's dependencies
      resources: {cpu: 4, memory: 16Gi}
      mounts: [{path: /algo, pvc: algo-nfs}]
    dask:
      concurrency: 20
      cluster:
        type: kubernetes
        threads_per_worker: 4        # runs per worker pod
        # resource_timeout: 300      # seconds to wait for the scheduler pod
"""
import os
import re
import sys
import json
import math
import shlex
import shutil
import getpass
import time
import signal
import logging
import warnings
import threading
import subprocess
from pathlib import Path
from copy import deepcopy
from dataclasses import dataclass, field, replace, fields
from typing import Any
from collections.abc import Callable, Iterable, Iterator

from .. import stopped, ui
from .base import BaseRunner
from .job import Job
from .env import is_secret
from .labels import label_value
from .worker_jobs import WorkerJobs, lost_together
from ..system_metrics import SHARED_JOB, job_cgroup
from ..run import RunContext
from ..checks import Check, OK, WARNING, ERROR, SKIPPED

logger = logging.getLogger(__name__)


@dataclass
class DaskOptions:
  # Max number of runs from a single `qa batch` running at the same time
  concurrency: int = 10
  # Connect to an existing cluster. If not set, we start worker jobs with `cluster`
  scheduler_address: str | None = None
  # `type` (lsf, slurm, pbs, sge, htcondor, oar, moab, kubernetes, local), then kwargs for its cluster class
  cluster: dict[str, Any] = field(default_factory=dict)
  # defaults for the LSF worker jobs, taken from `runners.lsf`: queue, project, resources, max_memory, options
  lsf: dict[str, Any] = field(default_factory=dict)
  # defaults for the Kubernetes workers, taken from `runners.kubernetes`: namespace, context, image, resources, run_as, mounts...
  kubernetes: dict[str, Any] = field(default_factory=dict)
  # Where we save logs. Set by `qa batch` to its batch directory
  batch_dir: str | None = None
  # For --no-wait, options of the job running the scheduler and sending runs:
  # for lsf/kubernetes the runner's options (defaults: `lsf`/`kubernetes`), for the others cluster kwargs.
  driver: dict[str, Any] = field(default_factory=dict)
  # If all workers are gone for that long (e.g. killed by LSF), we give up. Before the first worker starts we wait forever, like LSF.
  no_worker_timeout: float = 600 # seconds
  # How long we wait for the first worker (seconds, 0: forever). Default: 900 on kubernetes and local; forever on
  # LSF, Slurm... (like the LSF runner: queues can be long), but we stop if the scheduler refuses the worker jobs.
  worker_start_timeout: float | None = None
  # When the QA-Board server stops a batch, it gives the cluster type instead of `cluster`
  cluster_type: str | None = None

dask_option_names = set(f.name for f in fields(DaskOptions))

def dict_to_DaskOptions(job_options: dict[str, Any]) -> DaskOptions:
  filtered_options = {k: v for k, v in job_options.items() if k in dask_option_names and v is not None}
  return replace(DaskOptions(), **filtered_options)


# cluster.type -> dask_jobqueue class
jobqueue_classes = {
  'lsf': 'LSFCluster',
  'slurm': 'SLURMCluster',
  'pbs': 'PBSCluster',
  'sge': 'SGECluster',
  'htcondor': 'HTCondorCluster',
  'oar': 'OARCluster',
  'moab': 'MoabCluster',
}
# Same as dask_jobqueue's Job.submit_command, without having to import it
submit_commands = {
  'lsf': 'bsub',
  'slurm': 'sbatch',
  'pbs': 'qsub',
  'sge': 'qsub',
  'htcondor': 'condor_submit',
  'oar': 'oarsub',
  'moab': 'msub',
}
cluster_types = (*jobqueue_classes, 'kubernetes', 'local')
display_names = {
  'lsf': 'LSF', 'slurm': 'Slurm', 'pbs': 'PBS', 'sge': 'SGE', 'htcondor': 'HTCondor', 'oar': 'OAR', 'moab': 'Moab',
  'kubernetes': 'Kubernetes', 'local': 'this machine',
}


def get_cluster_type(options: DaskOptions) -> str:
  cluster_type = str(options.cluster.get('type') or options.cluster_type or 'lsf').lower()
  if cluster_type not in cluster_types:
    raise ValueError(f"Unknown runners.dask.cluster.type: {cluster_type!r}. Use one of: {', '.join(cluster_types)}.")
  return cluster_type


def cluster_kwargs(options: DaskOptions) -> dict[str, Any]:
  return {k: v for k, v in options.cluster.items() if k != 'type'}


# The client's environment is forwarded to the runs, minus what is specific to the client's host or LSF job
excluded_env = {'HOSTNAME', 'PWD', 'OLDPWD', 'SHLVL', 'TMPDIR', 'TMP', 'TEMP', 'CUDA_VISIBLE_DEVICES', '_'}
# and of the --no-wait driver's job
excluded_env_prefixes = ('LSB_', 'LSF_', 'DASK_', 'SLURM_', 'PBS_', 'SGE_', 'OAR_', '_CONDOR_')
def forwarded_env(cluster_type: str = 'lsf', kubernetes: dict[str, Any] | None = None) -> dict[str, str]:
  if cluster_type == 'kubernetes':
    # Pods run an image: like the kubernetes runner's, they keep its paths, and get what they need (HOME, USER...).
    # Secrets stay: tasks go through Dask, not in a ConfigMap others can read, and runs need e.g. QABOARD_TOKEN.
    from .kubernetes import run_env as pod_env, dict_to_KubernetesOptions
    return pod_env(dict_to_KubernetesOptions(kubernetes or {}), keep_secrets=True)
  return {k: v for k, v in os.environ.items() if k not in excluded_env and not k.startswith(excluded_env_prefixes)}


def run_env(env: dict[str, str]) -> dict[str, str]:
  """The environment of a run on a worker. Like with the LSF runner, runs are headless."""
  environment = {**os.environ, **env, "MPLBACKEND": "agg", SHARED_JOB: "1"}
  # Otherwise runs that use matplotlib, OpenCV or Qt open X11 connections back to the submitter's display
  environment.pop("DISPLAY", None)
  return environment


###
### What runs on the workers.
###
# command_id -> running processes. Used to kill runs, since Dask can't cancel a task that already started.
_processes: dict[str, set[subprocess.Popen]] = {}
_processes_lock = threading.Lock()


def run_command(command: str, cwd: str | None, env: dict[str, str], log_path: str | None, command_id: str) -> int | dict[str, Any]:
  """
  Executed on a worker thread. Returns the command's return code, or, when a signal killed it: it couldn't tell anyone,
  {"return_code", "why"}. (not always a dict: an existing cluster's workers may have another version of qaboard)
  """
  # Goes to the worker's logs
  print(f"[qaboard] start: {command}\n          logs: {log_path}", file=sys.stderr, flush=True)
  cgroup = job_cgroup()
  oom_kills = cgroup.oom_kills() if cgroup else None
  return_code = _run_command(command, cwd, env, log_path, command_id)
  print(f"[qaboard] end (return code {return_code}): {log_path}", file=sys.stderr, flush=True)
  why = stopped.killed_by(return_code)
  if why and cgroup and (cgroup.oom_kills() or 0) > (oom_kills or 0):
    limit = cgroup.limit()
    why = f"out of memory: killed by the kernel{f', its worker job may use {limit / 1e9:.3g} GB for all its runs' if limit else ''}"
  return {"return_code": return_code, "why": why} if why else return_code


def _run_command(command: str, cwd: str | None, env: dict[str, str], log_path: str | None, command_id: str) -> int:
  if log_path:
    Path(log_path).parent.mkdir(parents=True, exist_ok=True)
  with open(log_path if log_path else os.devnull, 'w') as log:
    process = subprocess.Popen(
      command,
      shell=True,
      cwd=cwd,
      env=run_env(env),
      stdout=log,
      stderr=subprocess.STDOUT,
    )
    with _processes_lock:
      _processes.setdefault(command_id, set()).add(process)
    try:
      return process.wait()
    finally:
      with _processes_lock:
        _processes[command_id].discard(process)
        if not _processes[command_id]:
          del _processes[command_id]


def kill_command(command_id: str) -> int:
  """Executed on each worker via client.run: kills the process trees of the runs from a given `qa batch`."""
  import psutil
  with _processes_lock:
    processes = list(_processes.get(command_id, []))
  for process in processes:
    try:
      descendants = psutil.Process(process.pid).children(recursive=True)
    except psutil.NoSuchProcess:
      continue
    for p in descendants:
      try:
        p.terminate()
      except psutil.NoSuchProcess:
        pass
    process.terminate()
    # Only Popen must reap its child: if psutil did, Popen.wait() would see ECHILD and return 0, as if the run succeeded
    _, alive = psutil.wait_procs(descendants, timeout=10)
    try:
      process.wait(timeout=10)
    except subprocess.TimeoutExpired:
      process.kill()
    for p in alive:
      try:
        p.kill()
      except psutil.NoSuchProcess:
        pass
  return len(processes)


def doctor_probe(cwd: str, env: dict[str, str]) -> dict[str, Any]:
  """
  Executed on a worker by `qa doctor --test-job`: where and as whom runs execute, and whether they see the project and
  `qa`, with the environment runs get: PBS, SGE... don't give their jobs the PATH of who submits them.
  """
  import socket
  out = subprocess.run('id; hostname', shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8', env=run_env(env))
  return {
    "host": socket.gethostname(),
    "output": out.stdout.strip(),
    "sees_cwd": os.path.isdir(cwd),
    "qa": shutil.which('qa', path=run_env(env).get('PATH')),
  }


# How often `qa batch` checks whether it was stopped, or if workers are gone
poll_interval = 5 # seconds


def stop_event_name(command_id: str) -> str:
  return f"qaboard-stop-{command_id}"


###
### Clusters
###
def logs_dir(options: DaskOptions, command_id: str) -> Path:
  if options.batch_dir:
    directory = Path(options.batch_dir) / 'dask' / command_id[:8]
  else:
    directory = Path.home() / '.qaboard' / 'dask-logs' / command_id[:8]
  directory.mkdir(parents=True, exist_ok=True)
  return directory


def path_for_directives(directory: Path) -> Path:
  """
  The folder of the jobs' logs, as dask-jobqueue can write it in the job script (`#SBATCH -e <path>`): it doesn't quote
  it, so when it has spaces, quotes... we give a link to it, in the home folder.
  """
  if shlex.quote(str(directory)) == str(directory):
    return directory
  link = Path.home() / '.qaboard' / 'dask-logs' / f"to-{directory.name}"
  link.parent.mkdir(parents=True, exist_ok=True)
  for old in link.parent.glob('to-*'):
    if old != link and time.time() - old.lstat().st_mtime > 30 * 24 * 3600:
      old.unlink(missing_ok=True)
  if not link.is_symlink():
    link.symlink_to(directory, target_is_directory=True)
  return link


def job_names(cluster_type: str, command_id: str) -> tuple[str, str]:
  """
  The names of the worker jobs and of the --no-wait driver job, so that we can stop them.
  LSF: as always "{prefix}_dask" and "{prefix}_dask_driver", stopped with `bkill -J "{prefix}*"`.
  Elsewhere, names must start with a letter (SGE, Torque), and Torque keeps 15 characters: "qa{prefix}_dask", "qa{prefix}_drv".
  """
  prefix = command_id[:8]
  if cluster_type == 'lsf':
    return f"{prefix}_dask", f"{prefix}_dask_driver"
  return f"qa{prefix}_dask", f"qa{prefix}_drv"


# Runs may be long: by default the queue decides the time limit, not dask-jobqueue's default walltime (30 minutes).
# We skip exactly the line dask-jobqueue adds for it. OAR's walltime is on the same line as the cores: we keep it.
walltime_formats = {'slurm': '#SBATCH -t {}', 'pbs': '#PBS -l walltime={}', 'moab': '#PBS -l walltime={}', 'sge': '#$ -l h_rt={}'}

def default_walltime_directive(cluster_type: str) -> str | None:
  if cluster_type == 'lsf':
    return '#BSUB -W' # as before cluster.type existed
  if cluster_type not in walltime_formats:
    return None
  import dask
  walltime = dask.config.get(f"jobqueue.{cluster_type}.walltime", None)
  return walltime_formats[cluster_type].format(walltime) if walltime else None


def jobqueue_kwargs(options: DaskOptions, cluster_type: str, job_name: str, log_directory: Path, user_kwargs: dict[str, Any] | None = None) -> dict[str, Any]:
  """kwargs for the dask_jobqueue class, from `cluster` (or `user_kwargs`). Jobs are named `job_name` so that we can stop them."""
  if user_kwargs is None:
    user_kwargs = cluster_kwargs(options)
  if cluster_type != 'htcondor' and user_kwargs.get('job_name') not in (None, job_name):
    ui.warning(f"runners.dask.cluster.job_name is ignored: jobs are named {job_name}, so that QA-Board can stop them.")
  kwargs: dict[str, Any]
  if cluster_type == 'lsf':
    lsf = options.lsf
    job_extra_directives = []
    if lsf.get('resources'):
      job_extra_directives.append(f'-R "{lsf["resources"]}"')
    if lsf.get('options'):
      job_extra_directives.append(lsf['options'])
    kwargs = {
      "queue": lsf.get('queue'),
      "project": lsf.get('project'),
      "cores": 1,
      "processes": 1,
      "memory": f"{lsf['max_memory']}MB" if lsf.get('max_memory') else "4GB",
      "job_extra_directives": job_extra_directives,
      # Otherwise LSF sends emails with the worker logs...
      "log_directory": str(path_for_directives(log_directory)),
      **user_kwargs,
    }
  else:
    kwargs = {
      "cores": 1,
      "processes": 1,
      "memory": "4GB",
      **({"disk": "1GB"} if cluster_type == 'htcondor' else {}),
      "log_directory": str(path_for_directives(log_directory)),
      **user_kwargs,
    }
  if cluster_type == 'oar':
    # dask-jobqueue doesn't use log_directory there: the logs would be in the folder where we submit, the project's
    logs = f"{kwargs['log_directory']}/%jobname%-%jobid%"
    kwargs['job_extra_directives'] = [f'-O {logs}.out', f'-E {logs}.err', *(kwargs.get('job_extra_directives') or [])]
  if shlex.quote(sys.executable) != sys.executable:
    # e.g. a virtual environment in a folder with a space: dask-jobqueue writes it as it is in the job's script
    kwargs.setdefault('python', shlex.quote(sys.executable))
  if cluster_type == 'htcondor':
    # HTCondor jobs have no name, but a batch name
    kwargs['job_extra_directives'] = {**(kwargs.get('job_extra_directives') or {}), 'batch_name': job_name}
  else:
    kwargs['job_name'] = job_name
  walltime_directive = default_walltime_directive(cluster_type)
  if walltime_directive and 'walltime' not in user_kwargs and 'job_directives_skip' not in user_kwargs:
    kwargs['job_directives_skip'] = [walltime_directive]
  return {k: v for k, v in kwargs.items() if v is not None}


def import_jobqueue():
  """dask_jobqueue. Importing it replaces the SIGINT handler (its runner.py): Ctrl-C would exit with 0, without stopping the runs"""
  handler = signal.getsignal(signal.SIGINT)
  import dask_jobqueue
  if threading.current_thread() is threading.main_thread() and signal.getsignal(signal.SIGINT) is not handler:
    signal.signal(signal.SIGINT, handler)
  return dask_jobqueue


def recording_job_class(job_class, submit_errors: list[str]):
  """
  The dask-jobqueue Job class, that also records why jobs could not be submitted. Else we would never know:
  the cluster logs the error and keeps waiting for the worker. And closing a job that ended already isn't an error:
  PBS, SGE... refuse to cancel it, and the cluster would then keep it, and not start others.
  """
  class Job(job_class):
    async def start(self):
      try:
        await super().start()
      except Exception as e:
        submit_errors.append(str(e))
        raise

    async def close(self):
      try:
        await super().close()
      except Exception as e:
        if not getattr(self, 'job_id', None):
          raise
        logger.debug("could not cancel job %s: %s", self.job_id, e)
  Job.__name__ = Job.__qualname__ = job_class.__name__
  return Job


def make_jobqueue_cluster(options: DaskOptions, cluster_type: str, command_id: str, nb_runs: int, log_directory: Path):
  cluster_class = getattr(import_jobqueue(), jobqueue_classes[cluster_type])
  kwargs = jobqueue_kwargs(options, cluster_type, job_names(cluster_type, command_id)[0], log_directory)
  Path(kwargs['log_directory']).mkdir(parents=True, exist_ok=True)
  submit_errors: list[str] = []
  with warnings.catch_warnings():
    # other `qa batch` run on this machine: the dashboard, that we don't use, gets another port
    warnings.filterwarnings('ignore', message='Port .* is already in use')
    cluster = cluster_class(job_cls=recording_job_class(cluster_class.job_cls, submit_errors), **kwargs)
  cluster.qaboard_submit_errors = submit_errors

  # Each job has `processes` workers, each running `cores // processes` runs at the same time
  runs_per_worker = max(1, kwargs['cores'] // kwargs['processes'])
  runs_per_job = runs_per_worker * kwargs['processes']
  nb_worker_jobs = math.ceil(nb_runs / runs_per_job)
  if 'QA_BATCH_VERBOSE' in os.environ:
    ui.echo(cluster.job_script(), dim=True)
  ui.echo(f"Starting {nb_worker_jobs} dask worker(s) on {display_names[cluster_type]} ({runs_per_job} runs each). Logs: {log_directory if kwargs['log_directory'] == str(path_for_directives(log_directory)) else kwargs['log_directory']}")
  cluster.scheduler.add_plugin(lost_together(), name='qaboard-lost-together')
  cluster.scale(jobs=nb_worker_jobs)
  cluster.qaboard_worker_jobs = WorkerJobs(cluster, cluster_type, nb_worker_jobs, runs_per_job, Path(kwargs['log_directory']))
  return cluster


def make_local_cluster(options: DaskOptions, nb_runs: int):
  from distributed import LocalCluster
  kwargs = cluster_kwargs(options)
  threads = kwargs.pop('threads_per_worker', None)
  if kwargs.get('n_workers'):
    n_workers = kwargs.pop('n_workers')
    threads = threads or math.ceil(nb_runs / n_workers)
  else:
    kwargs.pop('n_workers', None)
    threads = threads or nb_runs
    n_workers = math.ceil(nb_runs / threads)
  # Runs are subprocesses: threads in our process are enough. No dashboard, its port may be taken.
  kwargs = {"processes": False, "dashboard_address": None, **kwargs}
  ui.echo(f"Starting {n_workers} local dask worker(s) ({threads} runs each).")
  return LocalCluster(n_workers=n_workers, threads_per_worker=threads, **kwargs)


###
### Kubernetes
###
DASK_GROUP, DASK_VERSION, DASK_PLURAL = 'kubernetes.dask.org', 'v1', 'daskclusters'
OPERATOR_FIX = """Install the Dask operator in the cluster (needs cluster admin rights), see https://kubernetes.dask.org/en/latest/installing.html:
  helm install --repo https://helm.dask.org --create-namespace -n dask-operator --generate-name dask-kubernetes-operator"""


# The options of runners.kubernetes that apply to Dask's pods (Kueue's `queue` doesn't: the operator creates them)
kubernetes_pod_options = (
  'namespace', 'context', 'image', 'image_pull_secrets', 'resources', 'run_as', 'run_as_non_root', 'service_account',
  'priority_class', 'mounts', 'env', 'forward_env', 'node_selector', 'tolerations',
)

def kubernetes_defaults(config: dict[str, Any]) -> dict[str, Any]:
  """The job options' `kubernetes`, from qaboard.yaml's runners.kubernetes: what the workers' pods (and the --no-wait driver) use."""
  kubernetes_config = (config.get('runners') or {}).get('kubernetes') or {}
  return {k: v for k, v in kubernetes_config.items() if k in kubernetes_pod_options} if isinstance(kubernetes_config, dict) else {}


def kubernetes_name_prefix(command_id: str) -> str:
  """DNS-1123 names of the batch's objects start with "qa-{command_id[:8]}", like the kubernetes runner's Jobs."""
  from .kubernetes import dns_name
  return dns_name(f"qa-{command_id[:8]}")


def kubernetes_cluster_name(command_id: str) -> str:
  """Unique, so that we never connect to (and delete) someone else's DaskCluster."""
  import secrets
  return f"{kubernetes_name_prefix(command_id)}-dask-{secrets.token_hex(3)}"


def current_user() -> str:
  try:
    return getpass.getuser()
  except Exception: # e.g. in a pod, running as a UID without an account
    return f"uid-{os.getuid()}" if hasattr(os, 'getuid') else 'unknown'


def kubernetes_labels(command_id: str, k8s: dict[str, Any] | None = None) -> dict[str, str]:
  """Like the kubernetes runner's objects"""
  from .kubernetes import object_labels, dict_to_KubernetesOptions
  return object_labels(dict_to_KubernetesOptions({"user": current_user(), **(k8s or {}), "command_id": command_id}))


def kubernetes_cluster_spec(options: DaskOptions, command_id: str, nb_runs: int) -> tuple[dict[str, Any], dict[str, Any], int, int]:
  """The DaskCluster resource, the other KubeCluster kwargs, runs per worker, and how many workers. The pods are like the kubernetes runner's."""
  from dask_kubernetes.operator import make_cluster_spec
  from .kubernetes import resources_spec, pod_security_context, container_security_defaults, mounts_spec
  k8s = options.kubernetes
  kwargs = cluster_kwargs(options)
  threads = int(kwargs.pop('threads_per_worker', 1))
  n_workers = math.ceil(nb_runs / threads)
  image = kwargs.pop('image', None) or k8s.get('image')
  if not image:
    raise ValueError("Set runners.kubernetes.image (or runners.dask.cluster.image): an image with qa, distributed and your code's dependencies.")
  from .registry import commit_image
  # an image per commit (not looked up in its registry, unlike the kubernetes runner's)
  image = commit_image(image, k8s.get('commit'))
  resources = resources_spec(kwargs.pop('resources', None) or k8s.get('resources'))
  env = {k: str(v) for k, v in {**(k8s.get('env') or {}), **(kwargs.pop('env', None) or {})}.items()}
  # dask-kubernetes' defaults, `dask-worker` and `dask-scheduler`, were removed from recent versions of distributed
  worker_command = kwargs.pop('worker_command', 'dask worker')
  if isinstance(worker_command, str):
    worker_command = worker_command.split()
  spec = make_cluster_spec(
    name=kubernetes_cluster_name(command_id),
    image=image,
    n_workers=n_workers,
    resources=resources,
    env=env,
    worker_command=[*worker_command, '--nthreads', str(threads)],
    # If `qa batch` dies without deleting it, the operator deletes the cluster once its scheduler is idle
    idle_timeout=kwargs.pop('idle_timeout', 600),
    **{k: kwargs.pop(k) for k in ('scheduler_service_type',) if k in kwargs},
  )
  # The operator puts them on the pods too
  spec['metadata']['labels'] = kubernetes_labels(command_id, k8s)
  # Like the kubernetes runner's pods
  security_context = pod_security_context(k8s.get('run_as', 'user'), bool(k8s.get('run_as_non_root')))
  pull_secrets_option = k8s.get('image_pull_secrets') or []
  pull_secrets = [{"name": name} for name in ([pull_secrets_option] if isinstance(pull_secrets_option, str) else pull_secrets_option)]
  volumes, volume_mounts = mounts_spec(k8s.get('mounts'))
  worker, scheduler = spec['spec']['worker']['spec'], spec['spec']['scheduler']['spec']
  scheduler_args = scheduler['containers'][0]['args']
  if scheduler_args[0] == 'dask-scheduler':
    scheduler['containers'][0]['args'] = ['dask', 'scheduler', *scheduler_args[1:]]
  for pod in (worker, scheduler):
    pod['securityContext'] = security_context
    for container in pod['containers']:
      container['securityContext'] = {**deepcopy(container_security_defaults), **(container.get('securityContext') or {})}
    if pull_secrets:
      pod['imagePullSecrets'] = pull_secrets
    if k8s.get('service_account'):
      pod['serviceAccountName'] = k8s['service_account']
    if k8s.get('priority_class'):
      pod['priorityClassName'] = k8s['priority_class']
  # Only the workers run the runs: they need the files, and the nodes with e.g. GPUs
  if volumes:
    worker['volumes'] = volumes
    worker['containers'][0]['volumeMounts'] = volume_mounts
  if k8s.get('node_selector'):
    worker['nodeSelector'] = k8s['node_selector']
  if k8s.get('tolerations'):
    worker['tolerations'] = k8s['tolerations']
  # The scheduler only holds `concurrency` tasks at a time: it doesn't need the workers' resources
  if resources:
    scheduler['containers'][0]['resources'] = {"requests": {"cpu": "1", "memory": "2Gi"}, "limits": {"memory": "2Gi"}}
  kwargs['namespace'] = kwargs.get('namespace') or k8s.get('namespace')
  return spec, kwargs, threads, n_workers


def check_kubernetes_context(context: str | None):
  """KubeCluster always uses the current kubeconfig context (or, in a pod, its ServiceAccount)."""
  if not context:
    return
  try:
    from kubernetes import config
    _, active = config.list_kube_config_contexts()
  except Exception: # no kubeconfig, e.g. in a pod
    return
  if active and active.get('name') != context:
    raise ValueError(f"Dask's KubeCluster uses the current kubeconfig context ({active.get('name')}), not `context: {context}`. Run `kubectl config use-context {context}`, or remove `context`.")


def make_kubernetes_cluster(options: DaskOptions, command_id: str, nb_runs: int):
  from dask_kubernetes.operator import KubeCluster
  from dask_kubernetes.operator.kubecluster.kubecluster import CreateMode
  spec, kwargs, threads, n_workers = kubernetes_cluster_spec(options, command_id, nb_runs)
  check_kubernetes_context(options.kubernetes.get('context'))
  if 'QA_BATCH_VERBOSE' in os.environ:
    ui.echo(json.dumps(spec, indent=2), dim=True)
  ui.echo(f"Starting {n_workers} dask worker pod(s) on Kubernetes ({threads} runs each), DaskCluster {spec['metadata']['name']}.")
  # CREATE_ONLY: never connect to an existing cluster, that we would delete when we're done
  cluster_options: dict[str, Any] = {"quiet": True, **kwargs, "create_mode": CreateMode.CREATE_ONLY}
  return KubeCluster(custom_cluster_spec=spec, **cluster_options)


def make_cluster(options: DaskOptions, command_id: str, nb_runs: int, log_directory: Path):
  """Starts the workers for `nb_runs` runs, at most `concurrency` at the same time."""
  cluster_type = get_cluster_type(options)
  nb_runs = max(1, min(nb_runs, options.concurrency) if options.concurrency > 0 else nb_runs)
  if cluster_type == 'local':
    return make_local_cluster(options, nb_runs)
  if cluster_type == 'kubernetes':
    return make_kubernetes_cluster(options, command_id, nb_runs)
  return make_jobqueue_cluster(options, cluster_type, command_id, nb_runs, log_directory)


def worker_start_timeout(options: DaskOptions) -> float:
  """How long we wait for the first worker. Jobqueue schedulers: forever, like the LSF runner (queues can be long)."""
  if options.worker_start_timeout is not None:
    return options.worker_start_timeout
  if options.scheduler_address:
    return 0
  return 900 if get_cluster_type(options) in ('kubernetes', 'local') else 0


def close_cluster(cluster):
  try:
    cluster.close()
  except Exception as e: # e.g. dask-jobqueue fails to close workers it could not submit
    ui.warning(f"Could not close the dask cluster cleanly: {type(e).__name__}: {e}")


###
### What runs in `qa batch`
###
def task_path(path: str | Path, cluster_type: str) -> str:
  """
  A path as the workers see it. On Kubernetes, the pods see the mounts' paths: like the kubernetes runner, the path
  as the user sees it, with $PWD's symlinks (e.g. /algo, not where it points). Elsewhere, resolved.
  """
  if cluster_type == 'kubernetes':
    from .kubernetes import logical_path
    return logical_path(path)
  return str(Path(path).resolve())


def job_to_task(job: Job, job_options: dict[str, Any]) -> dict[str, Any]:
  """What we need to execute a run. Plain data, so that the --no-wait driver can read it from a JSON file."""
  output_dir = job.run_context.output_dir
  cluster_type = get_cluster_type(dict_to_DaskOptions(job_options))
  return {
    "command": job.run_context.command,
    # Like other runners, we run where `qa batch` runs: the root of the project (it changes directory there).
    # Commands start with "cd {subproject}" if needed. Note: job_options['cwd'] is where the user called `qa` from.
    "cwd": os.getcwd() if cluster_type != 'kubernetes' else task_path(os.getcwd(), cluster_type),
    "output_dir": task_path(output_dir, cluster_type) if output_dir else None,
    **({"id": job.id} if job.id is not None else {}),
    **({"failed_report": job.failed_report} if job.failed_report else {}),
  }


def batch_was_stopped(tasks: list[dict[str, Any]]) -> bool:
  """Whether QA-Board stopped it, that knows the runs by their `id` (servers from before August 2027 don't say)"""
  run_id = next((task['id'] for task in tasks if task.get('id') is not None), None)
  if run_id is None:
    return False
  from ..api import get_output
  return bool((get_output(run_id) or {}).get('batch_stopped_at'))


def tell_why(jobs: list[Job], tasks: list[dict[str, Any]]):
  """The runs that couldn't say why they failed: `qa batch` tells QA-Board (JobGroup.settle_pending_run)"""
  for job, task in zip(jobs, tasks, strict=True):
    job.why_failed = task.get('why')
    job.killed_by_scheduler = task.get('killed_by_scheduler', False)


def run_tasks(tasks: list[dict[str, Any]], job_options: dict[str, Any], env: dict[str, str] | None = None,
              on_failed: Callable[[list[dict[str, Any]]], None] = lambda tasks: None):
  """
  Executes the tasks on dask workers, with at most `concurrency` in flight. Blocks until all are done.
  `on_failed` gets those that failed without being able to say why (`why`).
  """
  from distributed import Client
  options = dict_to_DaskOptions(job_options)
  cluster_type = get_cluster_type(options)
  command_id = job_options['command_id']
  if env is None:
    env = forwarded_env(cluster_type, options.kubernetes)
  quiet = 'QA_BATCH_QUIET' in os.environ

  cluster = None
  client = None
  in_flight: dict[Any, dict[str, Any]] = {}
  def abort(_signo=None, _stackframe=None, why: str | None = None):
    stopped.note(_signo)
    left = [task for task in tasks if not task.get('ended')]
    if why:
      for task in left:
        task['why'] = why
    ui.echo('Aborted.')
    if client is not None:
      client.cancel(list(in_flight))
      client.run(kill_command, command_id)
    on_failed([{'why': "its batch was stopped", **task} for task in left])
    # sys.exit: the finally clause below closes the cluster (and stops the workers)
    sys.exit(1)
  # Before starting the cluster: if we're stopped while it starts, we still delete it
  signal.signal(signal.SIGTERM, abort)
  signal.signal(signal.SIGINT, abort)

  try:
    if options.scheduler_address:
      client = Client(options.scheduler_address)
    else:
      cluster = make_cluster(options, command_id, nb_runs=len(tasks), log_directory=logs_dir(options, command_id))
      client = Client(cluster)
    run_tasks_on(tasks, options, cluster, client, env, command_id, in_flight, abort, quiet, on_failed)
  finally:
    if client is not None:
      client.close()
    if cluster is not None:
      close_cluster(cluster)
    elif cluster_type == 'kubernetes' and not options.scheduler_address:
      # We were stopped while KubeCluster was starting the DaskCluster
      try:
        delete_dask_clusters(command_id, options.kubernetes, options.cluster.get('namespace'))
      except Exception as e:
        ui.warning(f"Could not delete the DaskCluster: {e}")


def run_tasks_on(tasks: list[dict[str, Any]], options: DaskOptions, cluster, client, env: dict[str, str], command_id: str, in_flight: dict[Any, dict[str, Any]], abort, quiet: bool,
                 on_failed: Callable[[list[dict[str, Any]]], None]):
  from distributed import Event, KilledWorker, wait
  def submit(index: int, task: dict[str, Any]):
    log_path = str(Path(task['output_dir']) / "log.dask.txt") if task['output_dir'] else None
    return client.submit(
      run_command,
      task['command'],
      task['cwd'],
      env,
      log_path,
      command_id,
      key=f"qaboard-{command_id}-{index}",
      pure=False,
    )

  # Lets `qa` in the backend stop the batch
  stop_event = Event(stop_event_name(command_id), client=client)

  # Sliding window of `concurrency` runs
  pending = list(enumerate(tasks))
  concurrency = options.concurrency if options.concurrency > 0 else len(tasks)
  # Tasks can also have the concurrency of their group, e.g. their batch's (see DaskRunner.start_groups)
  def can_start(task: dict[str, Any]) -> bool:
    limit = task.get('concurrency') or 0
    return limit <= 0 or sum(1 for t in in_flight.values() if t.get('group') == task.get('group')) < limit
  nb_done, nb_failed = 0, 0
  started_at, start_timeout = time.time(), worker_start_timeout(options)
  submit_errors: list[str] = getattr(cluster, 'qaboard_submit_errors', [])
  worker_jobs: WorkerJobs | None = getattr(cluster, 'qaboard_worker_jobs', None)
  seen_workers, no_worker_since, reported_errors = False, None, 0
  while pending or in_flight:
    if stop_event.is_set():
      ui.error("The batch was stopped.")
      abort()
    while len(in_flight) < concurrency:
      startable = next((i for i, (_, task) in enumerate(pending) if can_start(task)), None)
      if startable is None:
        break
      index, task = pending.pop(startable)
      in_flight[submit(index, task)] = task
    try:
      done, _ = wait(list(in_flight), timeout=poll_interval, return_when="FIRST_COMPLETED")
    except TimeoutError: # unlike concurrent.futures.wait, it raises. Different classes before python 3.11
      done = set()
    for future in done:
      task = in_flight.pop(future)
      nb_done += 1
      try:
        result = future.result()
        return_code = result['return_code'] if isinstance(result, dict) else result
        task['why'] = result['why'] if isinstance(result, dict) else None
        error = task['why'] or (f"return code {return_code}" if return_code != 0 else None)
      except KilledWorker as e:
        task['killed_by_scheduler'] = True
        ended_because = worker_jobs.why_ended(str(getattr(e.last_worker, 'name', ''))) if worker_jobs else None
        error = task['why'] = f"its worker job ended {f'{e.allowed_failures + 1} times ' if e.allowed_failures else ''}while it ran{f': {ended_because}' if ended_because else ''}"
      except Exception as e:
        error = task['why'] = f"{type(e).__name__}: {e}"
      # We have its result. Else, when the worker that ran it is gone, Dask runs it again to have the result back:
      # the exceptions of `wait`'s timeouts hold on to the futures until Python's garbage collector runs
      future.release()
      task['ended'] = True
      if worker_jobs:
        worker_jobs.run_ended()
      if task['why']:
        on_failed([task])
      if error:
        nb_failed += 1
        ui.echo(f"[{nb_done}/{len(tasks)}] Failed ({error}): {task['output_dir']}", fg='red')
      elif not quiet:
        ui.echo(f"[{nb_done}/{len(tasks)}] Done: {task['output_dir']}", dim=True)
    if len(submit_errors) > reported_errors:
      # The scheduler refused the worker jobs (unknown queue, bad resources...): it won't get better
      ui.error(f"Could not submit dask worker jobs:\n{submit_errors[-1]}")
      reported_errors = len(submit_errors)
      if not seen_workers:
        # dask-jobqueue's error: the command, its exit code, and what it said
        said = submit_errors[-1].partition('stderr:\n')[2].strip() or submit_errors[-1]
        abort(why=f"its worker job was refused: {' '.join(said.split())}")
    if worker_jobs and (pending or in_flight):
      if why := worker_jobs.check(len(pending) + len(in_flight), lambda: batch_was_stopped(tasks)):
        ui.error(f"{why[0].upper()}{why[1:]}, giving up.", hint=f"Their logs: {worker_jobs.log_directory}")
        abort(why=why)
    # when we can tell, jobs that wait in the queue may wait as long as they need, like the first ones
    in_queue = worker_jobs and worker_jobs.jobs and worker_jobs.finds_unstarted_jobs
    if client.scheduler_info()['workers']:
      seen_workers, no_worker_since = True, None
    elif seen_workers and in_queue:
      no_worker_since = None
    elif seen_workers:
      no_worker_since = no_worker_since or time.time()
      if time.time() - no_worker_since > options.no_worker_timeout:
        ui.error(f"No dask worker for {options.no_worker_timeout}s, giving up.")
        abort(why=f"no worker was left to run it for {options.no_worker_timeout:g}s")
    elif start_timeout and time.time() - started_at > start_timeout:
      ui.error(f"No dask worker started within {start_timeout}s, giving up.",
               hint=["Check the workers' logs and status", "Or wait longer with runners.dask.worker_start_timeout (seconds, 0: forever)"])
      abort(why=f"no worker started within {start_timeout:g}s")
  ui.echo(f"{len(tasks)} runs done, {nb_failed} failed.")


###
### The --no-wait driver
###
def can_start_driver(options: DaskOptions) -> bool:
  """Whether we can send the --no-wait driver job from here."""
  cluster_type = get_cluster_type(options)
  if cluster_type == 'local':
    return True
  if cluster_type == 'kubernetes':
    from . import runners
    return 'kubernetes' in runners
  if cluster_type == 'lsf' and os.environ.get('QA_RUNNERS_LSF_BRIDGE'):
    return True
  return bool(shutil.which(submit_commands[cluster_type]))


# tasks.json is in the batch directory, that may be served without authentication: no secrets there (e.g. QABOARD_TOKEN).
def driver_paths() -> dict[str, str]:
  """What the driver can't do without, even if it can't read driver_env_file: a login shell sets PATH again in its job"""
  names = ('PATH', 'LD_LIBRARY_PATH', 'PYTHONPATH', 'VIRTUAL_ENV', 'CONDA_PREFIX')
  return {k: v for k, v in os.environ.items() if not is_secret(k, v) and (k in names or k.startswith(('QABOARD_', 'QA_')))}


def write_driver_env(command_id: str, env: dict[str, str]) -> Path:
  """
  Our environment, for the driver's job, that reads it once and deletes it (read_driver_env). In the home folder, where
  `qa auth login` keeps tokens, and only we can read it: on PBS, Grid Engine and HTCondor, every user of the cluster can read
  the environment that is sent with a job (`qstat -f`, `qstat -j`, `condor_q -l`). OAR has no option to send it.
  """
  directory = Path.home() / '.qaboard' / 'dask-drivers'
  directory.mkdir(parents=True, exist_ok=True)
  directory.chmod(0o700)
  # those of drivers that never started
  for old in directory.glob('*.json'):
    if time.time() - old.stat().st_mtime > 30 * 24 * 3600:
      old.unlink(missing_ok=True)
  path = directory / f'{command_id}.json'
  with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as f:
    json.dump(env, f)
  return path


def driver_env(data: dict[str, Any]) -> dict[str, str]:
  """In the driver: what tasks.json says of its environment"""
  env = dict(data.get('paths') or {})
  if env_file := data.get('env_file'):
    try:
      env = {**env, **json.loads(Path(env_file).read_text())}
      Path(env_file).unlink()
    except FileNotFoundError:
      pass # we read it already, or the home folder isn't the same here
  return env


def write_tasks(path: Path, data: dict[str, Any]):
  # what the runs' failed_report have in common (the commit, qaboard.yaml...) is written once
  reports = [task['failed_report'] for task in data['tasks'] if task.get('failed_report')]
  common = {k: v for k, v in reports[0].items() if all(k in r and r[k] == v for r in reports[1:])} if reports else {}
  tasks = [{**task, 'failed_report': {k: v for k, v in task['failed_report'].items() if k not in common}} if task.get('failed_report') else task
           for task in data['tasks']]
  with path.open('w') as f:
    json.dump({**data, "tasks": tasks, "failed_report": common}, f, indent=2, default=str)


def report_failed(tasks: list[dict[str, Any]], common: dict[str, Any]):
  """
  Tells QA-Board why runs failed, when they couldn't: they were killed, or never started. `qa batch` does it when it
  waits for the runs (JobGroup.settle_pending_run); with --no-wait, only their driver knows.
  """
  def report(task: dict[str, Any]):
    from ..api import api_prefix, as_json, get_output, _post_results
    try:
      output = get_output(task['id'])
      if output and (output['is_pending'] or (task.get('killed_by_scheduler') and output['is_failed'])):
        data = {**common, **task['failed_report']}
        data['data'] = {**(data.get('data') or {}), 'stopped': task['why']}
        _post_results(f"{api_prefix}/output/", as_json(data), ends=True).raise_for_status()
    except Exception as e:
      ui.warning(f"Could not tell QA-Board that the run in {task['output_dir']} failed: {type(e).__name__}: {e}")
  told = [task for task in tasks if task.get('why') and 'failed_report' in task]
  if told:
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(4) as pool:
      list(pool.map(report, told))


# JobQueueCluster kwargs that its Job class doesn't take
_cluster_only_kwargs = {
  'n_workers', 'job_cls', 'loop', 'security', 'shared_temp_directory', 'silence_logs', 'name', 'asynchronous',
  'dashboard_address', 'host', 'scheduler_options', 'scheduler_cls',
}
# The workers' resources and time limit, that the driver doesn't get unless set in `driver`
_driver_ignored_kwargs = {'cores', 'processes', 'memory', 'disk', 'walltime', 'resource_spec', 'job_cpu', 'job_mem', 'job_extra_directives'}
# Slurm gives the driver job our environment, like bsub. The others: write_driver_env.
# HTCondor's execution machines usually can't submit jobs: its driver runs where we submit it (the local universe).
driver_directives: dict[str, Any] = {'slurm': ['--export=ALL'], 'htcondor': {'universe': 'local'}}


def jobqueue_driver_kwargs(options: DaskOptions, cluster_type: str, name: str, log_directory: Path) -> dict[str, Any]:
  """The workers' kwargs (queue, account...) without their resources and walltime, with cores=1, processes=1, memory=2GB, then `driver`."""
  user_kwargs = {
    **{k: v for k, v in cluster_kwargs(options).items() if k not in _driver_ignored_kwargs},
    "cores": 1, "processes": 1, "memory": "2GB",
    **options.driver,
  }
  kwargs = jobqueue_kwargs(options, cluster_type, name, log_directory, user_kwargs=user_kwargs)
  directives = driver_directives.get(cluster_type)
  if isinstance(directives, dict):
    kwargs['job_extra_directives'] = {**directives, **(kwargs.get('job_extra_directives') or {})}
  elif directives:
    kwargs['job_extra_directives'] = [*directives, *(kwargs.get('job_extra_directives') or [])]
  return kwargs


def submit_jobqueue_driver(options: DaskOptions, cluster_type: str, script: str, name: str, log_directory: Path) -> dict[str, Any]:
  """
  Submits `script` with the scheduler's submit command (sbatch, qsub...), reusing dask-jobqueue's Job class:
  it makes the job script's header from the same kwargs as the workers, and knows how to call the submit command.
  """
  cluster_class = getattr(import_jobqueue(), jobqueue_classes[cluster_type])
  kwargs = jobqueue_driver_kwargs(options, cluster_type, name, log_directory)
  job = cluster_class.job_cls(
    scheduler="tcp://unused:8786",
    name=name,
    **{k: v for k, v in kwargs.items() if k not in _cluster_only_kwargs},
  )
  # Instead of a dask worker, the job runs the driver
  command = script
  if cluster_type == 'htcondor' and job._job_script_prologue:
    command = "; ".join([*job._job_script_prologue, script]) # HTCondor jobs are a single command
  job._command_template = command
  if 'QA_BATCH_VERBOSE' in os.environ:
    ui.echo(job.job_script(), dim=True)
  try:
    with job.job_file() as script_path:
      import asyncio # slow to import, and all batches import this module
      out = asyncio.run(job._submit_job(script_path))
  except RuntimeError as e: # dask-jobqueue's error has the command, its exit code and output
    raise Exception(f"Failed to submit the dask driver job with `{job.submit_command}`.\n{e}") from e
  try:
    return {"job_id": job._job_id_from_submit_output(out)}
  except ValueError:
    return {}


def start_local_driver(tasks_path: Path, directory: Path) -> dict[str, Any]:
  """A process that keeps running after `qa batch` exits."""
  with (directory / 'driver.log').open('w') as log:
    process = subprocess.Popen(
      [sys.executable, '-W', 'ignore::RuntimeWarning:runpy', '-m', 'qaboard.runners.dask_runner', str(tasks_path)],
      stdin=subprocess.DEVNULL,
      stdout=log,
      stderr=subprocess.STDOUT,
      start_new_session=True, # Ctrl-C on the terminal doesn't stop it
    )
  (directory / 'driver.pid').write_text(f"{process.pid}\n")
  return {"pid": process.pid}


# The extras with the runners that send the driver
runner_extras = {'lsf': 'qaboard', 'kubernetes': 'qaboard[kubernetes]'}


def start_driver(tasks: list[dict[str, Any]], job_options: dict[str, Any]) -> dict[str, Any]:
  """For --no-wait: sends a job that sends the runs, after starting a scheduler and workers unless we use an existing cluster."""
  options = dict_to_DaskOptions(job_options)
  cluster_type = get_cluster_type(options)
  command_id = job_options['command_id']
  Runner = None
  if cluster_type in ('lsf', 'kubernetes'):
    from . import runners
    Runner = runners.get(cluster_type)
    if Runner is None:
      raise Exception(f"Can't send the dask driver: the {cluster_type} runner is not available. Try `pip install \"{runner_extras[cluster_type]}\"`.")
  directory = logs_dir(options, command_id)
  tasks_path = directory / 'tasks.json'
  data: dict[str, Any] = {"tasks": tasks, "job_options": job_options}
  if cluster_type in jobqueue_classes and cluster_type not in ('lsf', 'slurm'): # they send it with the job
    data['env_file'] = str(write_driver_env(command_id, forwarded_env(cluster_type)))
  if cluster_type != 'kubernetes': # pods use the image's paths
    data['paths'] = driver_paths()
  write_tasks(tasks_path, data)
  # The paths the driver sees
  cwd, pod_directory = os.getcwd(), str(directory)
  if cluster_type == 'kubernetes':
    cwd, pod_directory = task_path(cwd, cluster_type), task_path(directory, cluster_type)

  if cluster_type == 'local':
    info = start_local_driver(tasks_path, directory)
    ui.echo(f"Started the dask driver in the background (PID {info['pid']}). Logs: {directory}")
    return info

  # Pods use the image's python
  python = 'python3' if cluster_type == 'kubernetes' else f'"{sys.executable}"'
  # The driver writes its own logs: on LSF the job's output is only written at the end
  # runpy warns that qaboard.runners imported the module already
  command = f'{python} -W ignore::RuntimeWarning:runpy -m qaboard.runners.dask_runner "{pod_directory}/tasks.json" > "{pod_directory}/driver.log" 2>&1'
  script = f'cd "{cwd}" && {command}'
  if Runner is not None and cluster_type == 'lsf':
    name = job_names(cluster_type, command_id)[1]
    info = Runner.submit_detached(script, name, directory / 'driver.lsf.log', {**options.lsf, **options.driver, "command_id": command_id})
  elif Runner is not None:
    # Like the server's driver pods, a DNS-1123 name
    name = f"{kubernetes_name_prefix(command_id)}-dask-driver"
    driver_options = {"type": "kubernetes", **options.kubernetes, **options.driver, "command_id": command_id}
    info = Runner.submit_detached(script, name, Path(pod_directory) / 'driver.k8s.log', driver_options)
  else:
    name = job_names(cluster_type, command_id)[1]
    # `exec`: the driver gets the scheduler's SIGTERM, not the shell that would wait for it, and stops its runs and workers
    try:
      info = submit_jobqueue_driver(options, cluster_type, f'cd "{cwd}" && exec {command}', name, directory)
    except Exception:
      if 'env_file' in data:
        Path(data['env_file']).unlink(missing_ok=True)
      raise
  ui.echo(f"Sent the dask driver to {display_names[cluster_type]} ({name}). Logs: {directory}")
  return info


###
### Stopping
###
def stop_jobqueue_jobs(cluster_type: str, command_id: str, user: str | None = None):
  """Cancels the workers and driver by name (job_names), and by user when we know it."""
  # They are used in shell commands. The server validates them too.
  if not re.match(r'^[A-Za-z0-9][A-Za-z0-9-]{7}', command_id):
    raise ValueError(f"Invalid command id: {command_id!r}")
  if user is not None and not re.match(r'^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$', user):
    raise ValueError(f"Invalid user name: {user!r}")
  workers, driver = job_names(cluster_type, command_id)
  # The driver goes first: else it gives the runs of the workers that end to those that are left, and they start again
  qselect_user = f' -u "{user}"' if user else ''
  pbs = (f'ids=$(qselect -N "{driver}"{qselect_user}) && ids2=$(qselect -N "{workers}"{qselect_user}) '
         '&& if [ -n "$ids$ids2" ]; then qdel $ids $ids2; fi')
  # The names have no SQL LIKE wildcards: we compare them exactly
  oar_user = f" and job_user = '{user}'" if user else ''
  condor_user = f' && Owner =?= "{user}"' if user else ''
  scancel_user = f' --user "{user}"' if user else ''
  qdel_user = f'-u "{user}" ' if user else ''
  # The commands, the tools they need, and what they say when the jobs are already gone
  commands: dict[str, tuple[list[str], list[str], tuple[str, ...]]] = {
    'slurm': ([f'scancel --name "{name}"{scancel_user}' for name in (driver, workers)], ['scancel'], ()),
    'sge': ([f'qdel {qdel_user}"{driver}" "{workers}"'], ['qdel'], ('does not exist',)),
    'pbs': ([pbs], ['qselect', 'qdel'], ('Unknown Job',)),
    'moab': ([pbs], ['qselect', 'qdel'], ('Unknown Job',)),
    'oar': ([f'oardel --sql "job_name = \'{name}\'{oar_user}"' for name in (driver, workers)], ['oardel'], ('No job',)),
    'htcondor': ([f"condor_rm -constraint 'JobBatchName =?= \"{name}\"{condor_user}'" for name in (driver, workers)], ['condor_rm'], ("Couldn't find",)),
  }
  cancel_commands, tools, already_gone = commands[cluster_type]
  missing = [tool for tool in tools if not shutil.which(tool)]
  if missing:
    raise ValueError(f"Can't stop the dask jobs on {display_names[cluster_type]}: `{'`, `'.join(missing)}` not found. It must be on the PATH where the batch is stopped (for the QA-Board server: in its container).")
  for command in cancel_commands:
    ui.echo(command, bold=True)
    out = subprocess.run(command, shell=True, encoding="utf-8", capture_output=True)
    print(out.stdout)
    print(out.stderr)
    output = f"{out.stdout}\n{out.stderr}"
    if out.returncode != 0 and not any(message.lower() in output.lower() for message in already_gone):
      raise ValueError(f"`{command}` failed (exit code {out.returncode}): {output.strip()}")


def kubernetes_api_client(context: str | None):
  """From the kubeconfig (and its context), else, in a pod (e.g. the QA-Board server), the ServiceAccount: like the kubernetes runner."""
  from .kubernetes import Kube
  return Kube(context).api_client


def kubernetes_kube(k8s: dict[str, Any]):
  """The kubernetes runner's API client, for the `kubernetes` job options (context, api_retry_seconds)"""
  from .kubernetes import connect, dict_to_KubernetesOptions
  return connect(dict_to_KubernetesOptions(k8s))


def kubernetes_selector(command_id: str, project: str | None = None) -> str:
  """The batch's objects: its command id, and its project if we know it (the server does)"""
  from .kubernetes import batch_selector
  return batch_selector(label_value(command_id), project)


def kubernetes_namespace(namespace: str | None, context: str | None) -> str:
  """The given namespace, else the kubeconfig context's, else, in a pod, the ServiceAccount's, else "default"."""
  from .kubernetes import batch_target
  return batch_target({"namespace": namespace, "context": context}).get('namespace') or 'default'


def delete_dask_clusters(command_id: str, k8s: dict[str, Any], namespace: str | None = None, kube=None) -> int:
  """
  Deletes the batch's DaskCluster(s), selected by labels (command id, and `project` if in `k8s`, the job options'
  `kubernetes`): the operator deletes their pods. Returns how many.
  """
  from .kubernetes import ApiError
  selector = kubernetes_selector(command_id, k8s.get('project')) # before connecting: it may come from the server
  kube = kube or kubernetes_kube(k8s)
  namespace = kubernetes_namespace(namespace or k8s.get('namespace'), k8s.get('context'))
  try:
    clusters = kube.call('custom', 'list_namespaced_custom_object', DASK_GROUP, DASK_VERSION, namespace, DASK_PLURAL, label_selector=selector)['items']
  except ApiError as e:
    if e.status != 404: # 404: the operator isn't installed, so there is no DaskCluster
      raise
    clusters = []
  for cluster in clusters:
    name = cluster['metadata']['name']
    ui.echo(f"Deleting DaskCluster {name} in namespace {namespace}", bold=True)
    try:
      kube.call('custom', 'delete_namespaced_custom_object', DASK_GROUP, DASK_VERSION, namespace, DASK_PLURAL, name)
    except ApiError as e:
      if e.status != 404:
        raise
  return len(clusters)


def stop_kubernetes(command_id: str, k8s: dict[str, Any], namespace: str | None = None) -> int:
  """
  Deletes the batch's DaskCluster(s) and its Jobs (the --no-wait driver), by labels: the command id, and the project
  if `k8s` (the job options' `kubernetes`: namespace, context, project, api_retry_seconds) has it. Returns how many.
  """
  from .kubernetes import delete_jobs
  selector = kubernetes_selector(command_id, k8s.get('project'))
  kube = kubernetes_kube(k8s)
  deleted = delete_dask_clusters(command_id, k8s, namespace, kube)
  namespace = kubernetes_namespace(namespace or k8s.get('namespace'), k8s.get('context'))
  names = [job['metadata']['name'] for job in kube.call('batch', 'list_namespaced_job', namespace, label_selector=selector)['items']]
  for name in names:
    ui.echo(f"Deleting Job {name} in namespace {namespace}", bold=True)
  delete_jobs(kube, namespace, names)
  return deleted + len(names)


###
### qa doctor
###
def doctor_scheduler(options: DaskOptions, test_job: bool) -> Iterator[Check]:
  from distributed import Client
  address = options.scheduler_address
  name = f"Dask: scheduler {address}"
  try:
    client = Client(address, timeout=10)
  except Exception as e:
    yield Check(name, ERROR, f"Can't connect: {type(e).__name__}: {e}",
                fix="Check that the scheduler runs (`dask scheduler`), and that this host can reach it (address, port 8786, firewall).")
    return
  with client:
    nthreads = client.nthreads()
    if nthreads:
      yield Check(name, OK, f"Reachable, {len(nthreads)} worker(s), {sum(nthreads.values())} thread(s) in all: as many runs at the same time.")
    else:
      yield Check(name, WARNING, "Reachable, but it has no workers: runs will wait for them.",
                  fix=f"Start workers, e.g. `dask worker {address}` sent as jobs to your cluster.")
    if test_job:
      if not nthreads:
        yield Check("Dask: test job", SKIPPED, "No worker to run it.")
      else:
        yield probe_check(client, options)
  if not can_start_driver(options):
    cluster_type = get_cluster_type(options)
    yield Check("Dask: --no-wait driver", WARNING,
                f"Can't send a driver job to {display_names[cluster_type]} from here: with --no-wait, all runs are sent at once and `concurrency` is not enforced.",
                fix=f"Run `qa batch` where `{submit_commands.get(cluster_type, cluster_type)}` works, or set runners.dask.cluster.type to the scheduler you have.")


def probe_check(client, options: DaskOptions, timeout: float = 120) -> Check:
  env = forwarded_env(get_cluster_type(options), options.kubernetes)
  result = client.submit(doctor_probe, os.getcwd(), env, pure=False).result(timeout=timeout)
  message = f"A worker on {result['host']} ran `id; hostname`:\n{result['output']}"
  if not result['sees_cwd']:
    return Check("Dask: test job", ERROR, f"{message}\nbut it doesn't see the project directory {os.getcwd()}: runs would fail.",
                 fix="The workers must see the same files as `qa batch`, at the same paths (shared filesystem, or mounts on Kubernetes).")
  if not result['qa']:
    return Check("Dask: test job", WARNING, f"{message}\nbut `qa` is not on its PATH: runs would fail.",
                 fix="The workers must use a python environment with qaboard installed.")
  return Check("Dask: test job", OK, message)


def doctor_test_job(options: DaskOptions, timeout: float = 300) -> Check:
  """Starts a 1-worker cluster, runs `id; hostname` on it, and closes it."""
  import uuid
  from distributed import Client
  command_id = f"doctor{uuid.uuid4().hex}"
  test_options = replace(options, concurrency=1)
  cluster = make_cluster(test_options, command_id, nb_runs=1, log_directory=logs_dir(test_options, command_id))
  submit_errors: list[str] = getattr(cluster, 'qaboard_submit_errors', [])
  worker_jobs: WorkerJobs | None = getattr(cluster, 'qaboard_worker_jobs', None)
  try:
    with Client(cluster) as client:
      deadline = time.time() + timeout
      while not client.nthreads():
        if submit_errors:
          return Check("Dask: test job", ERROR, f"Could not submit the worker job:\n{submit_errors[-1]}",
                       fix="Check runners.dask.cluster (queue, account, resources...).")
        if worker_jobs:
          worker_jobs.check(runs_left=0) # doesn't start others
          if worker_jobs.ids and not worker_jobs.jobs:
            return Check("Dask: test job", ERROR, f"The worker job ended before its worker started: {worker_jobs.last_why or 'its logs do not say why'}",
                         fix=f"Check runners.dask.cluster (job_script_prologue, resources...), and the job's logs in {logs_dir(test_options, command_id)}.")
        if time.time() > deadline:
          return Check("Dask: test job", WARNING, f"No worker started within {timeout}s: it may still be waiting in the queue.",
                       fix=f"Check the worker job's status and logs in {logs_dir(test_options, command_id)}.")
        time.sleep(1)
      return probe_check(client, options)
  finally:
    close_cluster(cluster)


def doctor_kubernetes(options: DaskOptions) -> Iterator[Check]:
  k8s = options.kubernetes
  if not (options.cluster.get('image') or k8s.get('image')):
    yield Check("Dask: image", ERROR, "No image for the scheduler and worker pods.",
                fix="Set runners.kubernetes.image: an image with qa, distributed and your code's dependencies.")
  try:
    check_kubernetes_context(k8s.get('context'))
  except ValueError as e:
    yield Check("Dask: kubeconfig context", ERROR, str(e))
  from kubernetes import client
  from kubernetes.client.rest import ApiException
  namespace = kubernetes_namespace(options.cluster.get('namespace') or k8s.get('namespace'), k8s.get('context'))
  name = f"Dask: DaskCluster resources in namespace {namespace}"
  try:
    custom = client.CustomObjectsApi(kubernetes_api_client(k8s.get('context')))
    custom.list_namespaced_custom_object(DASK_GROUP, DASK_VERSION, namespace, DASK_PLURAL, limit=1, _request_timeout=10)
  except ApiException as e:
    if e.status == 404:
      yield Check(name, ERROR, "The Dask operator is not installed: there is no daskclusters.kubernetes.dask.org CustomResourceDefinition.", fix=OPERATOR_FIX)
    elif e.status == 403:
      yield Check(name, ERROR, f"Not allowed to list DaskClusters in namespace {namespace}.", fix=f"""Ask the cluster admins for a Role like this one in namespace {namespace}, bound to you:
rules:
- apiGroups: [kubernetes.dask.org]
  resources: [daskclusters, daskworkergroups]
  verbs: [get, list, watch, create, patch, delete]
- apiGroups: [""]
  resources: [pods, services]
  verbs: [get, list, watch]
- apiGroups: [""]
  resources: [pods/portforward]
  verbs: [create]""")
    else:
      yield Check(name, ERROR, f"{e.status} {e.reason}")
    return
  except Exception as e: # no kubeconfig, API unreachable...
    yield Check(name, ERROR, f"Can't reach the Kubernetes API: {type(e).__name__}: {e}",
                fix=f"Check your kubeconfig and credentials, e.g. with `kubectl get pods -n {namespace}`.")
    return
  yield Check(name, OK, "The Dask operator is installed, and you can list DaskClusters.")


def _doctor(job_options: dict[str, Any], test_job: bool) -> Iterator[Check]:
  options = dict_to_DaskOptions(job_options)
  try:
    cluster_type = get_cluster_type(options)
  except ValueError as e:
    yield Check("Dask: cluster type", ERROR, str(e))
    return
  try:
    import distributed
  except ImportError:
    yield Check("Dask: distributed installed", ERROR, "The dask runner needs the `distributed` package.", fix='pip install "qaboard[dask]"')
    return
  yield Check("Dask: distributed installed", OK, f"distributed {distributed.__version__}")

  if options.scheduler_address:
    yield from doctor_scheduler(options, test_job)
    return

  if cluster_type == 'kubernetes':
    try:
      import dask_kubernetes
      yield Check("Dask: dask-kubernetes installed", OK, f"dask-kubernetes {dask_kubernetes.__version__}")
    except ImportError:
      yield Check("Dask: dask-kubernetes installed", ERROR, "Dask clusters on Kubernetes need the `dask-kubernetes` package.", fix='pip install "qaboard[dask-kubernetes]"')
      return
    checks = list(doctor_kubernetes(options))
    yield from checks
    if any(c.failed for c in checks):
      return
  elif cluster_type == 'local':
    yield Check("Dask: local cluster", OK, f"Workers run on this machine ({os.cpu_count()} CPUs).")
  else:
    try:
      dask_jobqueue = import_jobqueue()
      yield Check("Dask: dask-jobqueue installed", OK, f"dask-jobqueue {dask_jobqueue.__version__}")
    except ImportError:
      yield Check("Dask: dask-jobqueue installed", ERROR, f"Dask workers on {display_names[cluster_type]} need the `dask-jobqueue` package.", fix='pip install "qaboard[dask]"')
      return
    submit = submit_commands[cluster_type]
    name = f"Dask: `{submit}` available"
    if shutil.which(submit):
      yield Check(name, OK, shutil.which(submit) or '')
    elif cluster_type == 'lsf' and os.environ.get('QA_RUNNERS_LSF_BRIDGE'):
      yield Check(name, WARNING, "Only via QA_RUNNERS_LSF_BRIDGE: `qa batch --no-wait` works (the driver job starts the workers), but not blocking batches: dask-jobqueue runs bsub itself.",
                  fix="Run blocking batches from a host with `bsub`, or use --no-wait.")
    else:
      yield Check(name, ERROR, f"dask-jobqueue starts the workers with `{submit}`, which is not on the PATH.",
                  fix=f"Run `qa batch` from a host that can submit {display_names[cluster_type]} jobs (e.g. a login node), or set runners.dask.cluster.type.")
      return
    # Builds a worker job script, to check the kwargs
    cluster_class = getattr(dask_jobqueue, jobqueue_classes[cluster_type])
    import tempfile
    with tempfile.TemporaryDirectory() as log_directory:
      # named like a batch's (job_names): the first characters of its command id, here x's
      kwargs = jobqueue_kwargs(options, cluster_type, job_names(cluster_type, job_options.get('command_id') or 'x' * 8)[0], Path(log_directory))
      try:
        job = cluster_class.job_cls(scheduler="tcp://scheduler:8786", name="doctor", **{k: v for k, v in kwargs.items() if k not in _cluster_only_kwargs})
        yield Check("Dask: worker job options", OK, f"Worker jobs will be submitted with:\n{job.job_header or job.job_script()}")
      except Exception as e:
        yield Check("Dask: worker job options", ERROR, f"{type(e).__name__}: {e}",
                    fix=f"Check runners.dask.cluster: besides `type`, they are kwargs of dask_jobqueue.{jobqueue_classes[cluster_type]}, see https://jobqueue.dask.org")
        return
    if cluster_type == 'oar' and 'walltime' not in options.cluster:
      yield Check("Dask: walltime", WARNING, "On OAR, worker jobs get dask-jobqueue's default walltime: 30 minutes, then they are killed. So does the --no-wait driver.",
                  fix="Set runners.dask.cluster.walltime (and runners.dask.driver.walltime for --no-wait), e.g. \"24:00:00\".")

  if test_job:
    try:
      yield doctor_test_job(options)
    except Exception as e:
      yield Check("Dask: test job", ERROR, f"{type(e).__name__}: {e}")


class DaskRunner(BaseRunner):
  """Execute runs on Dask workers, by default started as LSF jobs."""
  type = "dask"
  reports_failures = True
  # Batches with their own share the workers, with their own limit (see start_groups)
  group_options = ('concurrency',)

  def __init__(self, run_context: RunContext):
    self.run_context = run_context

  def start(self, blocking=True):
    raise NotImplementedError("Use start_jobs")

  @staticmethod
  def start_jobs(jobs: list[Job], job_options: dict[str, Any], blocking=True):
    tasks = [job_to_task(job, job_options) for job in jobs]
    try:
      return DaskRunner.start_tasks(tasks, job_options, blocking)
    finally:
      tell_why(jobs, tasks)

  @classmethod
  def start_groups(cls, groups: list[tuple[dict[str, Any], list[Job]]], blocking=True):
    """
    The runs of all groups share the same workers, but each group has at most its own `concurrency` in flight.
    In all, we never have more in flight than the largest concurrency.
    """
    if len(groups) == 1:
      job_options, jobs = groups[0]
      return DaskRunner.start_jobs(jobs, job_options, blocking)
    tasks: list[dict[str, Any]] = []
    limits = []
    for index, (job_options, jobs) in enumerate(groups):
      concurrency = dict_to_DaskOptions(job_options).concurrency
      limits.append(concurrency if concurrency > 0 else len(jobs))
      tasks.extend({**job_to_task(job, job_options), "group": index, "concurrency": concurrency} for job in jobs)
    # Not more than the groups can run, so that we don't start useless workers
    concurrency = min(max(limits), sum(min(limit, len(jobs)) for limit, (_, jobs) in zip(limits, groups)))
    try:
      return DaskRunner.start_tasks(tasks, {**groups[0][0], "concurrency": concurrency}, blocking)
    finally:
      tell_why([job for _, jobs in groups for job in jobs], tasks)

  @staticmethod
  def start_tasks(tasks: list[dict[str, Any]], job_options: dict[str, Any], blocking=True):
    from distributed import Client, fire_and_forget
    options = dict_to_DaskOptions(job_options)
    if blocking:
      return run_tasks(tasks, job_options)
    # The driver sends the runs `concurrency` at a time. With an existing cluster, it connects to it.
    if not options.scheduler_address or can_start_driver(options):
      return start_driver(tasks, job_options)

    cluster_type = get_cluster_type(options)
    ui.warning(f"With --no-wait and a `scheduler_address`, but no {display_names[cluster_type]} to send a driver job, all runs are sent at once, and `concurrency` is not enforced.")
    command_id = job_options['command_id']
    env = forwarded_env(cluster_type, options.kubernetes)
    with Client(options.scheduler_address) as client:
      futures = [
        client.submit(
          run_command,
          task['command'],
          task['cwd'],
          env,
          str(Path(task['output_dir']) / "log.dask.txt") if task['output_dir'] else None,
          command_id,
          key=f"qaboard-{command_id}-{index}",
          pure=False,
        )
        for index, task in enumerate(tasks)
      ]
      fire_and_forget(futures)

  @staticmethod
  def stop_jobs(jobs: list[Job], job_options: dict[str, Any]):
    """
    Also called by the QA-Board server, with few job options: type, command_id, bridge, maybe user,
    scheduler_address (if trusted), cluster_type, and for kubernetes {"kubernetes": {namespace, context, project, api_retry_seconds}}.
    Returns, on Kubernetes, how many DaskClusters and Jobs were deleted.
    """
    options = dict_to_DaskOptions(job_options)
    command_id = job_options['command_id']
    if options.scheduler_address:
      from distributed import Client, Event
      with Client(options.scheduler_address, timeout=30) as client:
        # The `qa batch` process stops sending runs...
        Event(stop_event_name(command_id), client=client).set()
        # ...and we kill those that are running
        client.run(kill_command, command_id)
      return

    cluster_type = get_cluster_type(options)
    if cluster_type == 'lsf':
      # The workers (and --no-wait driver) are LSF jobs with the batch prefix.
      from .lsf import LsfRunner
      lsf_options = {**job_options, 'bridge': job_options.get('bridge') or os.environ.get('QA_RUNNERS_LSF_BRIDGE', '')}
      LsfRunner.stop_jobs(jobs, lsf_options)
    elif cluster_type == 'kubernetes':
      k8s = {**options.kubernetes, **({'api_retry_seconds': job_options['api_retry_seconds']} if job_options.get('api_retry_seconds') is not None and 'api_retry_seconds' not in options.kubernetes else {})}
      return stop_kubernetes(command_id, k8s, options.cluster.get('namespace'))
    elif cluster_type == 'local':
      # Like the local runner, we don't raise: the server then marks the pending runs as stopped.
      ui.warning("Dask local clusters run on the machine that started them: qa can't stop them from here.",
                 hint="Stop `qa batch`, or kill the --no-wait driver (its PID is in driver.pid, in the batch's dask logs)")
    else:
      stop_jobqueue_jobs(cluster_type, command_id, job_options.get('user'))

  @classmethod
  def doctor(cls, job_options: dict[str, Any], test_job: bool = False) -> Iterable[Check]:
    try:
      yield from _doctor(job_options, test_job)
    except Exception as e:
      yield Check("Dask", ERROR, f"Unexpected error: {type(e).__name__}: {e}")


if __name__ == '__main__':
  # The --no-wait driver.
  # We import from the module: functions defined in __main__ would be pickled by value, with their own copy of the globals.
  from qaboard.runners.dask_runner import run_tasks as _run_tasks, report_failed as _report_failed, driver_env as _driver_env  # ty: ignore[missing-module-member]: ty doesn't see a module import itself
  with open(sys.argv[1]) as f:
    data = json.load(f)
  env = {**os.environ, **_driver_env(data)}
  if env != dict(os.environ):
    # qaboard is imported already, with e.g. another QABOARD_URL: we start again with it
    os.execve(sys.executable, [sys.executable, *sys.orig_argv[1:]], env)
  _run_tasks(data['tasks'], data['job_options'], on_failed=lambda tasks: _report_failed(tasks, data.get('failed_report') or {}))
