"""What `qa` does when it's asked to stop"""
from contextlib import contextmanager


@contextmanager
def interrupted_by_sigterm():
  """
  In the block, SIGTERM raises KeyboardInterrupt like SIGINT does, so that `except KeyboardInterrupt` clauses run.
  Once SIGTERM or SIGINT interrupted the block, later SIGTERMs are ignored until it ends: they come in twos, and the
  second would interrupt the `except` clause that saves that the run failed, before it ignores signals itself
  (mark_aborted). LSF sends SIGINT then SIGTERM; in Kubernetes pods, `qa run` gets SIGTERM from the pod's script
  and from `timeout` (runners/kubernetes.py run_script). A second SIGINT (Ctrl+C) still interrupts.
  What was stopped, and when, is in stopped.reason(). Does nothing outside of the main thread, where Python can't handle signals.
  """
  import signal
  from . import stopped
  interrupted = False
  @stopped.interrupts
  def raise_interrupt(signo, _stackframe):
    nonlocal interrupted
    if interrupted:
      return
    interrupted = True
    stopped.note(signo)
    raise KeyboardInterrupt
  try:
    previous = signal.signal(signal.SIGTERM, raise_interrupt)
  except ValueError:
    previous = None
  previous_sigint = None
  if previous is not None:
    # SIGINT keeps its handler (usually Python's, which raises KeyboardInterrupt): we only note that it came
    current_sigint = signal.getsignal(signal.SIGINT)
    if callable(current_sigint):
      def note_interrupt(signo, stackframe):
        nonlocal interrupted
        interrupted = True
        return current_sigint(signo, stackframe)
      previous_sigint = signal.signal(signal.SIGINT, note_interrupt)
  try:
    yield
  finally:
    # not over a handler the block installed for later
    if previous is not None and signal.getsignal(signal.SIGTERM) is raise_interrupt:
      signal.signal(signal.SIGTERM, previous)
    if previous_sigint is not None:
      signal.signal(signal.SIGINT, previous_sigint)


@contextmanager
def ignored_signals():
  """Ignores SIGINT and SIGTERM in the block, e.g. while we save that we were interrupted: LSF sends both."""
  import signal
  try:
    previous = {s: signal.signal(s, signal.SIG_IGN) for s in (signal.SIGINT, signal.SIGTERM)}
  except ValueError: # not in the main thread
    previous = {}
  try:
    yield
  finally:
    for s, handler in previous.items():
      signal.signal(s, handler)
