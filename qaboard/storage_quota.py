"""
What is left of the storage quotas once files were sent: one warning per command, when a limit is nearly full. The server
decides which limit, from how full (its storage.quota_warn_at) and what to do about it (backend/backend/quotas.py `left`):
we show its `message`. Refusals, once a limit is full, are the uploader's (qaboard/upload.py).

- `qa run`, `qa upload` and `start_run()`: in `storage_quota` of the server's answer to the run's end, no request more.
- `qa batch`: its runs are other processes, maybe on other machines. They say nothing (QA_BATCH), and `qa batch` asks
  once they ended: GET /api/v1/output/<id>?storage_quota=1, about the batch's files.

Servers from before it don't answer the field: nothing is said. Asking never fails a command, and is given up quickly.
"""
import logging
import os
from typing import Any

logger = logging.getLogger(__name__)

# (connect, read) timeouts: only words
TIMEOUT = (3.0, 5.0)
# start_run() says it once per process, whatever the number of runs
# process-wide: reset for tests by qaboard/_testing.py reset_process_state()
_said = False


def quota_in(answer: Any) -> dict[str, Any] | None:
  """The nearly full limit of a server's answer about a run: {"scope", "id", "place", "limit", "used", "left", "state", "mode", "message"}"""
  quota = answer.get('storage_quota') if isinstance(answer, dict) else None
  return quota if isinstance(quota, dict) and isinstance(quota.get('message'), str) and quota['message'] else None


def ask(server: str, run_id: int | str) -> dict[str, Any] | None:
  """What is left after the files of the batch of this run. None when nothing is nearly full, or the server doesn't say"""
  from .http_client import request_json
  try:
    return quota_in(request_json(server, f"output/{run_id}", params={'storage_quota': 1}, timeout=TIMEOUT))
  except Exception as e:
    logger.debug("could not ask what is left of the storage quotas: %s", e)
    return None


def message_once(quota: dict[str, Any] | None) -> str | None:
  """What to print about it, the first time. Nothing in the runs of a batch: `qa batch` says it, once for all of them"""
  global _said
  if quota is None or _said or os.environ.get('QA_BATCH'):
    return None
  _said = True
  return quota['message']


def warn(quota: dict[str, Any] | None) -> None:
  message = message_once(quota)
  if message:
    from .ui import warning
    warning(message)
