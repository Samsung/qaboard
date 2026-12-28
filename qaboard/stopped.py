"""
Why a run ended when it was killed politely: a scheduler's time limit, `scancel`, a preempted node or `kill` send
SIGTERM, some seconds before SIGKILL. The run then fails, and says "stopped by SIGTERM after 3 min 5 s (Slurm job 1234)"
to the server (`data.stopped`), that its card shows instead of sending people to the logs.

Handlers call `note()` when SIGTERM comes; what ends the run asks `reason()`. Used by `qa run` (utils.interrupted_by_sigterm),
start_run() (active_run.py) and `qa batch` (runners/), whose runs that never started are failed with it.
"""
import os
import time
import signal
from typing import Any
from collections.abc import Mapping


# when SIGTERM came, time.time(). Process-wide: reset for tests by qaboard/_testing.py reset_process_state()
_sigterm_at: float | None = None


def note(signo: int | None) -> None:
  """A handler got this signal. Only the first SIGTERM counts: they can come in twos"""
  global _sigterm_at
  if signo == signal.SIGTERM and _sigterm_at is None:
    _sigterm_at = time.time()


def was() -> bool:
  """Whether SIGTERM came"""
  return _sigterm_at is not None


def reason(started_at: float | None) -> str | None:
  """Why what started then was stopped, None if SIGTERM didn't come since"""
  if _sigterm_at is None or started_at is None or _sigterm_at < started_at:
    return None
  job = scheduler_job()
  return f"stopped by SIGTERM after {duration(_sigterm_at - started_at)}" + (f" ({job})" if job else '')


def killed_by(returncode: int | None) -> str | None:
  """Which signal ended a program: subprocess's negative return codes, or 128 + the signal when a shell ran it"""
  if returncode is None or returncode == 0:
    return None
  number = -returncode if returncode < 0 else returncode - 128
  try:
    name = signal.Signals(number).name
  except ValueError:
    return None
  return f"killed by {name}" + {'SIGKILL': ", often for using too much memory", 'SIGSEGV': " (segmentation fault)"}.get(name, '')


def scheduler_job(environ: Mapping[str, str] = os.environ) -> str | None:
  """The Slurm job we are in, by the name `sacct -j` takes: `1234`, or `1234_7` for the task 7 of an array"""
  array_job, task = environ.get('SLURM_ARRAY_JOB_ID'), environ.get('SLURM_ARRAY_TASK_ID')
  if array_job and task:
    return f"Slurm job {array_job}_{task}"
  job = environ.get('SLURM_JOB_ID')
  return f"Slurm job {job}" if job else None


def duration(seconds: float) -> str:
  """45 s, 3 min 5 s, 2 h 10 min"""
  total = max(0, round(seconds))
  hours, minutes, left = total // 3600, total % 3600 // 60, total % 60
  if hours:
    return f"{hours} h {minutes} min" if minutes else f"{hours} h"
  if minutes:
    return f"{minutes} min {left} s" if left else f"{minutes} min"
  return f"{left} s"


def interrupts(handler: Any) -> Any:
  """Marks a handler as ours, that raises KeyboardInterrupt: another of ours can replace it"""
  handler.qaboard_interrupts = True
  return handler


def left_to_users_handler() -> bool:
  """
  Whether the program handles SIGTERM itself, e.g. to save a checkpoint: its handler stays the one that decides what
  happens, and we only note when the signal comes. False when nobody does, or only us. From the main thread.
  """
  handler = signal.getsignal(signal.SIGTERM)
  if handler is signal.SIG_DFL or getattr(handler, 'qaboard_interrupts', False):
    return False
  # None: a handler that isn't Python's
  if handler is None or handler is signal.SIG_IGN or getattr(handler, 'qaboard_notes', False):
    return True

  def noting(signo: int, frame: Any) -> Any:
    note(signo)
    return handler(signo, frame)  # ty: ignore[not-callable]

  noting.qaboard_notes = True  # ty: ignore[missing-attribute]
  signal.signal(signal.SIGTERM, noting)
  return True
