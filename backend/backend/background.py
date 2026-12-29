"""
Work a request starts and doesn't wait for: what it would otherwise make its user wait for, to be ready for the next
request (the Inputs page's metadata store, its list of hidden inputs: backend/inputs/catalog.py).

    background.submit(('metadata-store', scope), lambda: build(scope))

One thread per process, started with the first work: they run one after the other, with one database connection of
the sessions' pool at most (it has one more than uwsgi's threads: backend/database.py). Work that looks at folders which
may not answer (an automounter, a share that is down: each `stat` can wait for seconds, or forever) goes in a thread of
its own, `submit(..., lane='disk')`, so the rest doesn't wait for it: it opens no transaction before it's done with them.
Work with a key that's already waiting or running isn't added again. Nothing runs when no request asks: this isn't a scheduler (jobs/ is).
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

LANES = ('main', 'disk')

_lock = threading.Lock()
_lanes: dict = {lane: {"thread": None, "queue": None, "pid": None, "pending": set()} for lane in LANES}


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


def loop(waiting: queue.Queue, pending: set):
  while True:
    key, work = waiting.get()
    try:
      run(key, work)
    finally:
      with _lock:
        pending.discard(key)
      waiting.task_done()


def submit(key: Hashable, work: Callable[[], object], lane: str = 'main') -> bool:
  """Runs `work()` in the background, unless work with this key waits or runs already: whether it was added"""
  state = _lanes[lane]
  if INLINE:
    work()
    return True
  with _lock:
    if key in state["pending"] or len(state["pending"]) >= MAX_WAITING:
      return False
    # after a fork (uwsgi's workers), the parent's thread isn't ours
    if state["thread"] is None or state["pid"] != os.getpid() or not state["thread"].is_alive():
      state["queue"], state["pending"] = queue.Queue(), set()
      state["thread"] = threading.Thread(target=loop, args=(state["queue"], state["pending"]), name=f"background-{lane}", daemon=True)
      state["pid"] = os.getpid()
      state["thread"].start()
    state["pending"].add(key)
    state["queue"].put((key, work))
  return True


def wait():
  """Until the work submitted so far is done (tests)"""
  for state in _lanes.values():
    if state["queue"] is not None:
      state["queue"].join()
