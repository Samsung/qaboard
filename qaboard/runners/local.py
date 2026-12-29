import os
import sys
import time
import shlex
import shutil
import signal
import threading
import subprocess
from pathlib import Path
from typing import Any
from collections.abc import Iterable

from .base import BaseRunner
from .job import Job
from .. import stopped
from ..run import RunContext
from ..signals import interrupted_by_sigterm
from ..checks import Check


def env_with_this_qa(environ=os.environ) -> dict[str, str] | None:
  """
  The runs' environment: `qa run` starts from the same environment as the `qa batch` that started it, e.g. a venv's
  `.venv/bin/qa` or `uv run qa`, whose folder isn't always on the PATH. None when nothing needs to change.
  """
  here = Path(sys.executable).parent
  if not (here / ('qa.exe' if os.name == 'nt' else 'qa')).exists():
    return None
  path = environ.get('PATH', '')
  if path.split(os.pathsep)[:1] == [str(here)]:
    return None
  return {**environ, 'PATH': os.pathsep.join([str(here), *([path] if path else [])])}


def runs_environment(environ=os.environ) -> dict[str, str] | None:
  """The runs' environment: this qa's, and no colors where `qa batch` writes none (terminal.PLAIN_OUTPUT). None when nothing changes."""
  from ..terminal import PLAIN_OUTPUT, colors
  env = env_with_this_qa(environ)
  # wherever the output goes: with $FORCE_COLOR, in CI... The runs check which of their streams are terminals
  if colors(None, environ):
    return env
  return {**(environ if env is None else env), PLAIN_OUTPUT: '1'}


# Schedulers kill what remains some time after SIGTERM: 30 s by default with Slurm
STOP_GRACE = 20.0


def ask_to_stop(processes: list[subprocess.Popen]) -> None:
  """
  `qa batch` got SIGTERM: its runs get it too, and have some time to save why they stop. Schedulers often signal every
  process, `qa run` then ignores the second signal. Not what the runs started: they stop it.
  """
  import psutil
  asked = []
  for process in processes:
    try:
      command = psutil.Process(process.pid)
      # the shell that waits for `qa run` doesn't forward signals. Some replace themselves by it
      in_shell = command.children() if command.name() in ('sh', 'dash', 'bash', 'zsh') else []
      asked += [*in_shell, command]
    except psutil.Error:
      continue
  for process in asked:
    try:
      process.terminate()
    except psutil.Error:
      pass
  psutil.wait_procs(asked, timeout=STOP_GRACE)


class LocalRunner(BaseRunner):
  type = "local"
  # Batches with their own run one after the other (BaseRunner.start_groups)
  group_options = ('concurrency', 'timeout')

  def __init__(self, run_context : RunContext):
    self.run_context = run_context


  def start(self, blocking=True, cwd=None, timeout=None, on_start=None):
    # With a timeout, the run gets its own process group, so that we can kill the shell and what it started
    own_group = bool(timeout) and os.name != 'nt'
    process = subprocess.Popen(  # ty: ignore[no-matching-overload]: jobs have a command
      self.run_context.command, shell=True,
      encoding='utf-8',
      # Avoid issues with code outputting malformed unicode
      # https://docs.python.org/3/library/codecs.html#error-handlers
      errors='surrogateescape',
      cwd=cwd if cwd else self.run_context.job_options['cwd'],
      start_new_session=own_group,
      env=runs_environment(),
    )
    if on_start:
      on_start(process)
    try:
      return process.wait(timeout=timeout or None)
    except subprocess.TimeoutExpired:
      # The run is still pending: JobGroup.start marks it as failed
      from ..ui import error
      error(f'{self.run_context.rel_input_path}: killed after its timeout of {timeout}s', hint='Give more time with --local-timeout.')
      if own_group:
        os.killpg(process.pid, signal.SIGKILL)
      else:
        process.kill()
      return process.wait()

  @staticmethod
  def start_jobs(jobs: list[Job], job_options: dict[str, Any], blocking=True):
      if not blocking:
        from ..ui import warning
        warning("The local runner doesn't support --no-wait: qa waits for the runs.")

      from joblib import Parallel, delayed
      # multiprocessing will try to reimport qaboard, which relies on the CWD
      cwd = os.getcwd()
      if 'cwd' in job_options:
        os.chdir(job_options['cwd'])
      # Jobs only wait on a subprocess, so threads are enough. Process-based workers
      # also linger after the batch, and blocked the exit of `qa` when it was itself a subprocess.
      # Each run has its own timeout (0/None: none): joblib's would fail the batch and leave the run pending
      timeout = job_options.get('timeout') or None
      processes: list[subprocess.Popen] = []
      stopping = threading.Event()
      def run(job):
        if stopping.is_set():
          return
        job.returncode = job.start(cwd=cwd, timeout=timeout, on_start=processes.append)
      with interrupted_by_sigterm():
        try:
          Parallel(
            prefer="threads",
            n_jobs=job_options.get('concurrency'),
            verbose=int(os.environ.get('QA_BATCH_VERBOSE', 0)),
          )(delayed(run)(j) for j in jobs)
        except KeyboardInterrupt:
          # JobGroup.start then says that the runs which didn't start failed
          stopping.set()
          if stopped.was():
            ask_to_stop([process for process in processes if process.poll() is None])
          raise
      os.chdir(cwd)


  @staticmethod
  def stop_jobs(jobs: list[Job], job_options: dict[str, Any]):
    # Local runs happen on the machine that started them, the server can't stop them.
    # We don't raise: when users stop a batch in the web app, the server then marks its pending runs as stopped.
    return None


  @classmethod
  def doctor(cls, job_options: dict[str, Any], test_job: bool = False) -> Iterable[Check]:
    from ..checks import OK, WARNING, ERROR
    from ..doctor import docs, run_command, tail
    page = docs('local-multiprocessing')
    cpus = os.cpu_count() or 1
    snippet = "runners:\n  local:\n    concurrency: -1   # 1=one at a time, 4=four at a time, -1=one per CPU, -2=all CPUs but one"
    name = "Local runs at the same time"
    concurrency = job_options.get('concurrency')
    try:
      concurrency = int(concurrency) if concurrency is not None else None
      # like joblib's n_jobs: only 0 is invalid, negative values count from the number of CPUs, at least 1
      if concurrency == 0:
        raise ValueError
    except (TypeError, ValueError):
      yield Check(name, ERROR, f"concurrency: {concurrency!r} isn't valid.", fix=f"In qaboard.yaml (or QA_BATCH_CONCURRENCY, or qa batch --local-concurrency):\n{snippet}\nDocs: {page}")
    else:
      if concurrency is None or concurrency == 1:
        yield Check(name, OK, f"one run at a time, on {cpus} CPUs here. To run more at once: qa batch --local-concurrency -1 (one per CPU)")
      elif concurrency > cpus:
        yield Check(name, WARNING, f"{concurrency} at the same time, but there are {cpus} CPUs here: the runs compete for them.", fix=f"Use -1 for one run per CPU:\n{snippet}")
      else:
        runs = concurrency if concurrency > 0 else max(1, cpus + 1 + concurrency)
        detail = f" ({concurrency}: all {cpus} CPUs here{f' but {-concurrency - 1}' if concurrency < -1 else ''}, at least 1)" if concurrency < 0 else f", on {cpus} CPUs here"
        yield Check(name, OK, f"{runs} at the same time{detail}")

    timeout = job_options.get('timeout')
    try:
      timeout = float(timeout or 0)
      if timeout < 0:
        raise ValueError
    except (TypeError, ValueError):
      yield Check("Local runs timeout", ERROR, f"timeout: {timeout!r} isn't valid: use seconds, or 0 for no timeout.",
                  fix=f"In qaboard.yaml (or QA_BATCH_TIMEOUT, or qa batch --local-timeout):\nrunners:\n  local:\n    timeout: 3600   # seconds\nDocs: {page}")
    else:
      if timeout:
        yield Check("Local runs timeout", OK, f"runs are stopped after {timeout:g}s")

    # `qa batch` starts each run with `qa run ...` in a shell (python -m qaboard in our tests)
    testing = 'QA_TESTING' in os.environ
    # the runs use this environment's qa first (env_with_this_qa)
    here = Path(sys.executable).parent
    qa_path = str(here / 'qa') if (here / 'qa').exists() else shutil.which('qa')
    if not qa_path and not testing:
      yield Check("qa command", ERROR, "`qa` isn't on the PATH: `qa batch` starts each run with a `qa run` command.",
                  fix=f"Activate the environment where qaboard is installed (e.g. . .venv/bin/activate), or install it:\n  pip install qaboard\nDocs: {docs('installation')}")
      return
    if qa_path:
      yield Check("qa command", OK, qa_path)

    if test_job:
      cwd = job_options.get('cwd') or os.getcwd()
      command = f"{shlex.quote(sys.executable)} -m qaboard --help" if testing else f"{shlex.quote(qa_path or 'qa')} --help"
      start = time.time()
      returncode, output = run_command(command, timeout=120, cwd=cwd)
      elapsed = time.time() - start
      if returncode is None:
        yield Check("Test job", ERROR, f"`{command}` didn't end in 2 minutes, in {cwd}.", fix=f"Run it yourself to see where it hangs:\n  cd {shlex.quote(cwd)} && {command}")
      elif returncode != 0 or 'Usage:' not in output:
        yield Check("Test job", ERROR, f"`{command}` failed in {cwd} (exit code {returncode}):\n{tail(output)}", fix=f"Run it yourself:\n  cd {shlex.quote(cwd)} && {command}")
      else:
        yield Check("Test job", OK, f"`{command}` ran in {cwd}, in {elapsed:.1f}s")