"""
Why the process ends, for the runs that nobody finished when it does: Python tells its atexit hooks neither the
exception that ends the program nor its exit code.

`watch()` once, then in an atexit hook `error()` is what the program died from, or None when it ended well.
"""
import sys
import threading
from typing import Any, NoReturn


# process-wide: reset for tests by qaboard/_testing.py reset_process_state()
_error: BaseException | None = None
_watching = False


def error() -> BaseException | None:
  """The exception that ends the program: an error, or the SystemExit of an exit with an error code"""
  return _error


def is_failure(exc: BaseException | None) -> bool:
  """Whether a program (or a `with` block) that ends with this exception failed: `sys.exit()` and `sys.exit(0)` didn't"""
  return exc is not None and not (isinstance(exc, SystemExit) and exc.code in (None, 0))


def _ends_with(exc: BaseException) -> None:
  global _error
  _error = exc if is_failure(exc) else None


def watch() -> None:
  """Remembers what ends the program, from now on"""
  global _watching
  if _watching:
    return
  _watching = True
  _watch_errors()
  if not _watch_exits():
    _watch_calls_to_exit()


def _watch_errors() -> None:
  previous = sys.excepthook

  def hook(exc_type: Any, exc: Any, tb: Any) -> None:
    _ends_with(exc)
    previous(exc_type, exc, tb)

  sys.excepthook = hook


def _watch_exits() -> bool:
  """
  Python gives no SystemExit to sys.excepthook. We watch the exceptions that leave the program's outermost frame:
  `sys.exit(1)`, `raise SystemExit(1)` and `exit(1)` alike, but not those the program catches. It costs nothing until
  an exception is raised, then ~50ns per frame it leaves. False when we can't: before Python 3.12, or when other
  tools use all the ids we may take.
  """
  monitoring = getattr(sys, 'monitoring', None)
  frame = sys._current_frames().get(threading.main_thread().ident or 0)
  if monitoring is None or frame is None:
    return False
  while frame.f_back is not None:
    frame = frame.f_back
  program = frame.f_code

  def on_unwind(code: Any, offset: int, exc: BaseException) -> None:
    if code is program and isinstance(exc, SystemExit):
      _ends_with(exc)

  for tool in (4, 3):  # the ids that Python doesn't suggest for debuggers, coverage, profilers and optimizers
    try:
      monitoring.use_tool_id(tool, 'qaboard')
    except ValueError:  # taken
      continue
    monitoring.register_callback(tool, monitoring.events.PY_UNWIND, on_unwind)
    monitoring.set_events(tool, monitoring.events.PY_UNWIND)
    return True
  return False


def _watch_calls_to_exit() -> None:
  """
  The next best thing: the last call to `sys.exit()` from the main thread. It misses `raise SystemExit(1)`, and takes
  a `sys.exit(1)` that the program catches for its end: better a run wrongly failed than wrongly succeeded.
  """
  previous = sys.exit

  def exit(status: str | int | None = None, /) -> NoReturn:
    if threading.current_thread() is threading.main_thread():
      _ends_with(SystemExit(status))
    previous(status)

  sys.exit = exit  # ty: ignore[invalid-assignment]
