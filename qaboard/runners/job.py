# https://stackoverflow.com/a/33533514/5993501
from __future__ import annotations

import sys
import json
import time
import logging
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any


from .. import region_use, stopped
from ..matching import INPUT_REGION
from ..run import RunContext 
from ..signals import ignored_signals
from ..api import url_to_dir, get_outputs, get_output, notify_qa_database
from ..targets import misses

logger = logging.getLogger(__name__)

# TODO: We could make start_jobs belong to JobGroup as simply "start" 
#       It would be a bit simpler, but then we'd need new runners to implement two classes?

class Job:
    """Describes a task that will be sent to an async task queue"""
    def __init__(self, run_context: RunContext):
      # We reserve members that correspond to matching data in in the QA-Board database
      self.id: str | None = None
      self.qaboard_output: dict[str, Any] | None = None # as returned by the API 
      # what its `qa run` exited with, when this process started it (the local runner)
      self.returncode: int | None = None
      # why it failed, when its runner knows and the run couldn't say it: it was killed, or never started
      self.why_failed: str | None = None
      # why_failed is why its scheduler killed it: it says more than what the run could say, "stopped by SIGTERM"
      self.killed_by_scheduler = False
      # with --no-wait, what a runner's driver sends QA-Board if that happens (Runner.reports_failures)
      self.failed_report: dict[str, Any] | None = None

      self.run_context = deepcopy(run_context)
      from . import runner_class
      Runner = runner_class(run_context.job_options['type'])
      self.runner = Runner(self.run_context)

    def start(self, blocking=True, **kwargs):
        return self.runner.start(blocking, **kwargs)

    def is_failed(self, verbose=False):
      if self.id:
        output_db = get_output(self.id)
        failed = not output_db or output_db["is_failed"]
        if failed and verbose:
          from ..ui import error
          error(f'The run failed. Its log is in QA-Board, and in {self.run_context.output_dir}')
        return failed
      else:
        return self.run_context.is_failed(verbose)

    def metrics_definitions(self) -> dict[str, Any]:
      """How the run's metrics are defined: the metrics file, and over it what its code declared, when its folder is here"""
      from ..config import available_metrics
      from ..metrics import read_definitions_file, with_default_direction
      known = {**(available_metrics or {})}
      for key, definition in with_default_direction(read_definitions_file(self.run_context.output_dir), known).items():
        known[key] = {**(known.get(key) or {}), **definition}
      return known

    def missed(self) -> list[dict[str, Any]]:
      """
      The targets the run misses, once it ended (qaboard/targets.py). What the server saved with it; else, offline or
      with a server from before it said so, what its folder says, if it is here. Not for failed runs: ask first.
      """
      output = self.qaboard_output
      if output and 'missed' in output and not output.get('is_pending'):
        return output['missed'] or []
      return misses(saved_metrics(self.run_context), self.metrics_definitions())

    def region_not_read(self) -> bool:
      """Whether the run is about a region of its input that its code never read (qaboard/region_use.py), once it ended"""
      if INPUT_REGION not in self.run_context.extra_parameters:
        return False
      output = self.qaboard_output
      if output and not output.get('is_pending'):
        return bool((output.get('data') or {}).get('region_not_read'))
      return region_use.noted(self.run_context.output_dir)



def output_finder(outputs: dict[Any, Any]):
  """
  Finds a job's run among those QA-Board knows (as the API returns them): by its id, else by its directory.
  The id comes first: a run that is done again gets a new directory (qaboard/attempts.py), that `qa batch` reserves,
  but its `qa run` may have used another, e.g. it runs with another version of qaboard, or LSF started the job twice.
  """
  by_id = {str(o['id']): o for o in outputs.values() if o.get('id') is not None}
  by_dir = {url_to_dir(o['output_dir_url']): o for o in outputs.values()}
  def find(job: Job) -> dict[str, Any] | None:
    output = by_id.get(str(job.id)) if job.id is not None else None
    return output or by_dir.get(job.run_context.output_dir)
  return find


def saved_metrics(run_context) -> dict:
  """The metrics a run saved in its metrics.json, if it could"""
  try:
    with (run_context.output_dir / 'metrics.json').open() as f:
      metrics = json.load(f)
  except (OSError, ValueError):
    return {}
  return metrics if isinstance(metrics, dict) else {}


@dataclass
class JobGroup:
  jobs: list[Job] = field(default_factory=list)
  job_options: dict[str, Any] = field(default_factory=dict)
  # Batches can set options for the jobs started together, like their concurrency (Runner.group_options):
  # we start the jobs by groups with the same. Otherwise, e.g. when QA-Board redoes runs, all start with job_options.
  split_by_job_options: bool = True
  # once start() waited for them: the jobs that failed, for `qa batch`'s summary. None until then
  failed_jobs: list[Job] | None = field(default=None, init=False, repr=False)
  # those of them that said already why they failed, and where their log is
  explained_jobs: list[Job] = field(default_factory=list, init=False, repr=False)

  # when start() started them, for stopped.reason()
  started_at: float | None = field(default=None, init=False, repr=False)

  # once start() waited for them, for runs that send their files to the server: those it doesn't have entirely, and what is missing
  unsent_jobs: list[tuple[Job, str]] = field(default_factory=list, init=False, repr=False)

  # https://docs.python.org/3/library/dataclasses.html
  def __post_init__(self):
    from . import runner_class
    self.Runner = runner_class(self.job_options['type'])

  def __len__(self):
    return len(self.jobs)

  def __iter__(self):
    return iter(self.jobs)

  def __getitem__(self, key):
    return self.jobs[key]

  def append(self, job : Job):
    self.jobs.append(job)

  def groups(self) -> list[tuple[dict[str, Any], list[Job]]]:
    """The jobs, by groups with the same Runner.group_options, and the job options each group starts with."""
    assert self.job_options is not None
    if not self.split_by_job_options:
      return [(self.job_options, self.jobs)] if self.jobs else []
    groups: dict[str, tuple[dict[str, Any], list[Job]]] = {}
    for job in self.jobs:
      own_options = {k: v for k, v in job.run_context.job_options.items() if k in self.Runner.group_options}
      key = json.dumps(own_options, sort_keys=True, default=str)
      groups.setdefault(key, ({**self.job_options, **own_options}, []))[1].append(job)
    return list(groups.values())


  def start(self, blocking=True, qa_context: dict[str, Any] | None = None) -> bool:
    """
    Starts the jobs, and returns whether at least one failed. In CI, also when the server doesn't have everything a
    run should have sent it (`unsent_jobs`): what it doesn't have is lost with the CI's machine.
    """
    if not self.jobs:
      return False
    groups = self.groups()
    logger.info("runner %s: starting %d runs in %d groups%s", self.Runner.type, len(self.jobs), len(groups), '' if blocking else ', not waiting for them')
    for options, jobs in groups:
      logger.debug("runner %s: %d runs with %s", self.Runner.type, len(jobs), options)
    if not blocking and self.Runner.reports_failures:
      for job in self.jobs:
        job.failed_report = self.failed_report(job, qa_context)
    started, self.started_at = time.monotonic(), time.time()
    try:
      self.Runner.start_groups(groups, blocking)
    except BaseException as e:
      # The runners stop the jobs when `qa batch` is stopped (SIGINT/SIGTERM), then exit. When waiting for them failed
      # (Celery lost a worker, LSF's bwait gave up...), what they didn't report stays pending forever: they're failed,
      # until they report themselves
      if blocking:
        # Ctrl-C, or the runner said why and exited
        interrupted = isinstance(e, (KeyboardInterrupt, SystemExit))
        self.settle_pending_runs(qa_context, stopped.reason(self.started_at) or ('stopped' if interrupted else None))
      raise
    if not blocking:
      return True
    logger.info("runner %s: the runs ended in %.1fs", self.Runner.type, time.monotonic() - started)

    # Note: we used to always do as below, it's OK but makes many network requests
    # return any(job.is_failed(verbose=True) for job in self.jobs)

    # Note: We get all outputs in the batch, some not started in this command...
    finished_outputs = get_outputs(qa_context, ignore_errors=False)
    from ..config import is_ci
    sends_files = self.sends_files(qa_context)
    if sends_files and is_ci and self.Runner.type != 'local':
      # only the server knows how they went: their folders are on other machines
      from ..http_client import FINAL_RETRY_DELAYS
      for delay in FINAL_RETRY_DELAYS:
        if finished_outputs:
          break
        time.sleep(delay)
        finished_outputs = get_outputs(qa_context, ignore_errors=False)
    if not finished_outputs:
      is_offline = '--offline' in sys.argv or (qa_context or {}).get('offline')
      # local runs write on the local filesystem, no need to wait for a sync
      if not is_offline and self.Runner.type != 'local':
        sync_time = 30
        from ..ui import warning
        warning(f"QA-Board didn't say how the runs went: qa reads their folders instead, in {sync_time}s (the storage may take time to sync).")
        time.sleep(sync_time)
      # If we don't have jobs, either we were offline or something awful happened
      # (all of them: each failed run says where its log is)
      self.failed_jobs = [job for job in self.jobs if job.run_context.is_failed(verbose=True)]
      self.explained_jobs = list(self.failed_jobs)
      if sends_files:
        self.unsent_jobs = self.find_unsent_jobs()
      return bool(self.failed_jobs) or (is_ci and bool(self.unsent_jobs))

    # Here we add the matching outputs as job.qaboard_output
    find_output = output_finder(finished_outputs)

    failed: list[Job] = []
    # If runs are SIGKILL'ed, they never get a chance to update that they are done
    # it happens often when users use a lot of memory and some task queue manager gets angry
    jobs_with_pending_outputs = []
    for job in self.jobs:
      output = find_output(job)
      # we still fallback to the server-less check, in case the server was down during part of the runs...
      if not output:
        if job.run_context.is_failed(verbose=True):
          failed.append(job)
          self.explained_jobs.append(job)
      else:
        job.qaboard_output = output
        assert job.qaboard_output
        if job.qaboard_output["is_failed"]:
          failed.append(job)
        if job.qaboard_output['is_pending']:
          jobs_with_pending_outputs.append(job)
        elif job.killed_by_scheduler and job.qaboard_output["is_failed"]:
          self.settle_pending_run(job, qa_context)

    for job in jobs_with_pending_outputs:
      if self.settle_pending_run(job, qa_context) and job not in failed:
        failed.append(job)
    self.failed_jobs = failed
    if sends_files:
      self.unsent_jobs = self.find_unsent_jobs()
    return bool(failed) or (is_ci and bool(self.unsent_jobs))

  @staticmethod
  def failed_report(job: Job, qa_context: dict[str, Any] | None) -> dict[str, Any] | None:
    """What tells QA-Board that a run failed, as JSON data. None when it doesn't know the run"""
    if job.id is None:
      return None
    from ..api import as_json, data_to_send
    return json.loads(as_json(data_to_send({**(qa_context or {}), **job.run_context.obj, "is_pending": False, "is_failed": True})))

  @staticmethod
  def sends_files(qa_context: dict[str, Any] | None) -> bool:
    """Whether the batch's runs send their files to the server"""
    from ..config import is_ci, uploads_files
    context = qa_context or {}
    return bool(uploads_files and (is_ci or context.get('share')) and not context.get('offline') and not context.get('dryrun'))

  def find_unsent_jobs(self) -> list[tuple[Job, str]]:
    """
    Once the jobs ended: those the server doesn't have entirely, and what is missing. The server says it
    (`data.files_missing`, sent with a run's end). When it doesn't know a run, or doesn't answer, the exit code of its
    `qa run` does: in CI, 1 when something wasn't sent. Without one either, we can't tell that it was sent.
    """
    from ..config import is_ci
    unsent = []
    for job in self.jobs:
      output = job.qaboard_output
      missing = ((output or {}).get('data') or {}).get('files_missing')
      if missing:
        unsent.append((job, f"{missing} file{'s' if missing != 1 else ''} missing"))
      elif job in (self.failed_jobs or []):
        pass  # reported already
      elif not output and (job.returncode or (job.returncode is None and is_ci)):
        unsent.append((job, "QA-Board didn't confirm that it has its results"))
    return unsent

  @staticmethod
  def settle_pending_run(job: Job, qa_context: dict[str, Any] | None, stopped_batch: str | None = None) -> bool:
    """
    Tells QA-Board that a run QA-Board shows as pending ended, failed unless it saved successful metrics. Returns whether it failed.
    `stopped_batch`: why the batch was stopped. The run's card says why, when we know it: this, or job.why_failed.
    """
    why = job.why_failed or stopped.killed_by(job.returncode) or (f"its batch was {stopped_batch}" if stopped_batch else None)
    # where the run said it was, if we found it by its id. Runs that send their files to the server (qaboard/upload.py)
    # are in this computer's output/ folder: the server's folder isn't ours
    from ..config import uploads_files
    if job.qaboard_output and job.qaboard_output.get('output_dir_url') and not uploads_files:
      job.run_context.output_dir = url_to_dir(job.qaboard_output['output_dir_url'])
    if uploads_files:
      # metrics.json is written before the files are sent: the run may have been killed while it sent them
      from ..ui import error
      # (its runner already said why it failed)
      if not stopped_batch and not job.why_failed:
        error(f"The run of {job.run_context.rel_input_path} never told QA-Board it ended{f' ({why})' if why else ''}, it may not have all its files: marked as failed.")
      job_is_failed = True
    else:
      job_is_failed = job.run_context.is_failed(verbose=not stopped_batch)
    if not job_is_failed:
      logger.info("Job status was 'pending': %s %s", job.run_context, job.qaboard_output)
    notify_qa_database(**{
      **(qa_context if qa_context else {}),
      **job.run_context.obj, # for now we don't want to worry about backward compatibility, and input_path being abs vs relative...
      "is_pending": False,
      "is_failed": job_is_failed,
      # else the server saves no metrics: those the run saved would be lost
      **({"metrics": metrics} if (metrics := saved_metrics(job.run_context)) else {}),
      **({"data": {"stopped": why}} if job_is_failed and why else {}),
    })
    return job_is_failed

  def settle_pending_runs(self, qa_context: dict[str, Any] | None, stopped_batch: str | None = None):
    """
    When `qa batch` is stopped, the runs it stopped that QA-Board still shows as pending are marked as failed.
    Their `qa run` usually says so, but not if it was killed with SIGKILL, or never started.
    """
    with ignored_signals():
      try:
        outputs = get_outputs(qa_context, ignore_errors=True)
      except Exception:
        return
      find_output = output_finder(outputs)
      failed = 0
      for job in self.jobs:
        output = find_output(job)
        if output and output['is_pending']:
          job.qaboard_output = output
          failed += self.settle_pending_run(job, qa_context, stopped_batch=stopped_batch)
      if failed and stopped_batch:
        from ..ui import error
        error(f"The batch was {stopped_batch}: {failed} run{'s' if failed != 1 else ''} that hadn't ended marked as failed.")

  # Currently called onlt by the backend when it tries to stop a `qa batch` command
  # Sadly it only knows about the command_id, not jobs....
  # TODO: make it stop_command to make usage clearer..
  def stop(self):
    """Returns what the runner's stop_jobs returns, e.g. how many Kubernetes Jobs were deleted (None if it doesn't know)"""
    return self.Runner.stop_jobs(self.jobs, self.job_options)
