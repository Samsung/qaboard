"""
What projects' `params(context)` describe for the tuning form (`qa batch --params`), kept in Redis for every worker.

Asking runs the project's own code, which takes minutes where it builds something first. So an answer is kept under
everything it depends on (api/tuning_params.py `question_of`): when any of it changes it's another question, and
nothing has to be invalidated here. Failures are kept too, for a moment: whoever waits for the same answer gets it.

One request at a time computes an answer (`computing`), and agents compute those of their projects (params_agents.py):
the others are told it's `pending`, and the form asks again. Nobody waits in a request.

Redis is only a cache, like in hybrid_cache.py: when it's down, the server asks the project each time.
Values are signed (cache_values.py): what else writes in Redis isn't read.
"""
import contextlib
import gzip
import hashlib
import json
import logging
import threading
from typing import Optional

import redis

from qaboard.params_contract import MAX_ANSWER_BYTES

from . import cache_values, hybrid_cache

logger = logging.getLogger(__name__)

ANSWER, LOCK, NO_HOOK = 'params:answer:{}', 'params:lock:{}', 'params:no-hook:{}:{}'
# what an answer depends on is in its key: this only bounds how long those nobody asks for stay
KEEP_SECONDS = 7 * 24 * 3600
# failures, and answers that may change soon (`is_final`): long enough for those who wait for them to read them
KEEP_BRIEFLY_SECONDS = 30
# How long a request may take: uWSGI kills it after 300 s (uwsgi.ini `harakiri`), and nginx gives up then too. The
# project's code is stopped before that: it would outlive the request
COMPUTE_SECONDS = 260
# How many answers one worker's process computes at once: its few threads serve everything else too
MAX_COMPUTING = 2
_slots = threading.BoundedSemaphore(MAX_COMPUTING)


def in_redis(ask, default=None):
  """`ask(the redis client)`, or `default` when Redis is down"""
  if not hybrid_cache.redis_available():
    return default
  try:
    return ask(hybrid_cache.redis_client)
  except redis.RedisError as e:
    logger.warning("The parameters projects describe aren't cached: %s: %s", type(e).__name__, e)
    hybrid_cache.redis_failed()
    return default


def save(key: str, value, seconds: int, only_new: bool = False) -> bool:
  """Saves what JSON describes, compressed and signed (a real project's answer is 3 MB of JSON, 130 KB compressed)"""
  data = cache_values.dumps(key, gzip.compress(json.dumps(value).encode(), compresslevel=6))
  return bool(in_redis(lambda client: client.set(key, data, ex=seconds, nx=only_new)))


def load(key: str):
  """What `save` saved there, or None"""
  found, data = cache_values.loads(key, in_redis(lambda client: client.get(key)))
  return json.loads(gzip.decompress(data)) if found else None


def key_of(question: dict) -> Optional[str]:
  """The digest of a question: the same content is the same key. None if JSON can't say it (a YAML file that refers to itself)"""
  try:
    # (what JSON doesn't know, by its type and text: a date isn't the text that looks like it)
    text = json.dumps(question, sort_keys=True, default=lambda o: [type(o).__name__, str(o)])
  except (TypeError, ValueError, RecursionError):
    return None
  return hashlib.sha256(text.encode()).hexdigest()


def is_final(answer: dict) -> bool:
  """
  Whether an answer stays true. Not when a batch lists no test (its inputs aren't there yet) or the hook raised: kept
  for a week, "this batch has no tests" would outlive its reason.
  """
  if not answer["available"]:
    return True
  return bool(answer["configurations"]) and all(c["tests"] and not c.get("error") for c in answer["configurations"])


def keep(key: Optional[str], answer: dict, computed_at: str) -> None:
  if key is None or len(json.dumps(answer)) > MAX_ANSWER_BYTES:
    return
  save(ANSWER.format(key), {"answer": answer, "computed_at": computed_at}, KEEP_SECONDS if is_final(answer) else KEEP_BRIEFLY_SECONDS)


def keep_failure(key: Optional[str], error: str, status: int) -> None:
  if key is not None:
    save(ANSWER.format(key), {"error": error, "status": status}, KEEP_BRIEFLY_SECONDS)


def kept(key: Optional[str]) -> Optional[dict]:
  """{"answer", "computed_at"}, {"error", "status"} for a recent failure, or None"""
  return load(ANSWER.format(key)) if key is not None else None


# On an agent's machine only: here, reading the entrypoint says it (params_contract.has_params_hook)
def remember_no_hook(project_id: str, hexsha: str) -> None:
  """The commit describes no parameters: its other batches don't need to ask an agent"""
  save(NO_HOOK.format(project_id, hexsha), True, KEEP_SECONDS)


def has_no_hook(project_id: str, hexsha: str) -> bool:
  return load(NO_HOOK.format(project_id, hexsha)) is True


@contextlib.contextmanager
def computing(key: Optional[str]):
  """
  Whether to compute this answer now: False when another request does, in any worker, or when this process computes
  MAX_COMPUTING already. The lock ends by itself if the worker is killed.
  """
  if not _slots.acquire(blocking=False):
    yield False
    return
  lock = None
  try:
    if key is not None:
      lock = in_redis(lambda client: client.lock(LOCK.format(key), timeout=COMPUTE_SECONDS + 30, thread_local=False))
      # (None: Redis is down, everyone computes)
      acquire = lock.acquire if lock is not None else None
      if acquire is not None and in_redis(lambda _: acquire(blocking=False), default=None) is False:
        lock = None
        yield False
        return
    yield True
  finally:
    if lock is not None:
      with contextlib.suppress(redis.RedisError):  # it expired, or Redis went down
        lock.release()
    _slots.release()
