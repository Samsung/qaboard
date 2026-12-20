"""
Work a request starts and doesn't wait for: what it would otherwise make its user wait for, to be ready for the next
request (the Inputs page's metadata store, its list of hidden inputs: backend/input_catalog.py).

    background.submit(('metadata-store', scope), lambda: build(scope))

One thread per process, started with the first work: they run one after the other, with one database connection of
the sessions' pool at most (it has one more than uwsgi's threads: backend/database.py). Work with a key that's
already waiting or running isn't added again. Nothing runs when no request asks: this isn't a scheduler (jobs/ is).
Failures are logged, never raised: the next request that needs the work submits it again.

QABOARD_BACKGROUND=inline runs the work in the caller, before submit() returns: tests that check what it changes.
"""
import logging
import os
import queue
import threading
from typing import Callable, Hashable

logger = logging.getLogger(__name__)

INLINE = os.environ.get('QABOARD_BACKGROUND', '') == 'inline'
# work waiting: past it, submit() refuses (requests ask again later)
MAX_WAITING = 100

_lock = threading.Lock()
_state: dict = {"thread": None, "queue": None, "pid": None}
_pending: set = set()


def run(key: Hashable, work: Callable[[], object]):
  try:
    work()
  except Exception:
    logger.exception("background work failed", extra={"work": str(key)[:200]})
  finally:
    try:
      # its session's connection goes back to the pool
      from .database import db_session
      db_session.remove()
    except Exception:
      pass


def loop(waiting: queue.Queue):
  while True:
    key, work = waiting.get()
    try:
      run(key, work)
    finally:
      with _lock:
        _pending.discard(key)
      waiting.task_done()


def submit(key: Hashable, work: Callable[[], object]) -> bool:
  """Runs `work()` in the background, unless work with this key waits or runs already: whether it was added"""
  if INLINE:
    work()
    return True
  with _lock:
    if key in _pending or len(_pending) >= MAX_WAITING:
      return False
    # after a fork (uwsgi's workers), the parent's thread isn't ours
    if _state["thread"] is None or _state["pid"] != os.getpid() or not _state["thread"].is_alive():
      _state["queue"] = queue.Queue()
      _state["thread"] = threading.Thread(target=loop, args=(_state["queue"],), name="background", daemon=True)
      _state["pid"] = os.getpid()
      _pending.clear()
      _state["thread"].start()
    _pending.add(key)
    _state["queue"].put((key, work))
  return True


def wait():
  """Until the work submitted so far is done (tests)"""
  waiting = _state["queue"]
  if waiting is not None:
    waiting.join()
