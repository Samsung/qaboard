"""
Runs that were done again: a ledger of their attempts. A run keeps one row, with its latest attempt's results.

`qa` saves each attempt of a shared run in its own directory (qaboard/attempts.py, docs/rfcs/rerun-directories.md),
and tells us where the run is. Some runs are still done again in place: local ones, projects that opt out, older `qa`.

We keep in the run's data:
- `attempt`: the number of the attempt whose results we have, when it's over 1;
- `previous_attempts`: what we knew of the attempts it replaced, the last MAX_PREVIOUS_ATTEMPTS: how they ended,
  when, who ran them, their metrics, and the peaks of what they used of their machine (`resources`). `in_place` marks those whose files were replaced where they were: what
  viewers show from that directory may come from a cache.
The earlier attempts' metrics are a record, not samples: people run again after they changed their code or fixed a
machine, an earlier attempt often measured something else.
"""
import datetime
from typing import Any, Dict, Optional

from qaboard.attempts import attempt_of, forget

MAX_PREVIOUS_ATTEMPTS = 10
# What we keep of an earlier attempt's metrics: plain values, not too many
MAX_METRICS = 300
MAX_TEXT = 200


def iso_utc(date) -> Optional[str]:
  return f"{date.isoformat()}Z" if date else None


def kept_metrics(metrics) -> Dict[str, Any]:
  if not isinstance(metrics, dict):
    return {}
  kept = {}
  for key, value in metrics.items():
    if isinstance(value, (bool, int, float)) or value is None or (isinstance(value, str) and len(value) <= MAX_TEXT):
      kept[key] = value
    if len(kept) >= MAX_METRICS:
      break
  return kept


def is_number(value) -> bool:
  return isinstance(value, (int, float)) and not isinstance(value, bool)


def kept_resources(resources) -> Optional[Dict[str, Any]]:
  """What we keep of what an earlier attempt used of its machine: its peaks"""
  if not isinstance(resources, dict):
    return None
  memory = resources.get('memory') if isinstance(resources.get('memory'), dict) else {}
  kept = {key: memory[key] for key in ('peak_mb', 'max_process_mb', 'cgroup_peak_mb', 'cgroup_working_set_peak_mb', 'cgroup_limit_mb', 'oom_kills')
          if is_number(memory.get(key))}
  gpus = [gpu for gpu in resources.get('gpus') or [] if isinstance(gpu, dict)] if isinstance(resources.get('gpus'), list) else []
  # the memory of the run's own processes on its GPUs. Else, e.g. in a container where we don't see their pids, the
  # GPU's: in a container, the run's GPUs are its own
  gpu_memory = [gpu.get('run_memory_peak_mb') or gpu.get('memory_peak_mb') for gpu in gpus]
  gpu_memory = [value for value in gpu_memory if is_number(value)]
  if gpu_memory:
    kept['gpu_memory_peak_mb'] = max(gpu_memory)
  for key in ('updated_at', 'host'):
    value = resources.get(key)
    if key == 'host' and isinstance(value, dict):
      value = value.get('name')
    if isinstance(value, str):
      kept[key] = value[:MAX_TEXT]
  return kept or None


def attempt_summary(output) -> Dict[str, Any]:
  """What the row says of the attempt it holds, before a new attempt replaces it."""
  if getattr(output, 'is_pending', False):
    status = 'unfinished'  # still queued or running, or it was killed before it said how it ended
  else:
    status = 'failed' if getattr(output, 'is_failed', False) else 'success'
  data = getattr(output, 'data', None) or {}
  started_at = getattr(output, 'started_at', None) or getattr(output, 'queued_at', None) or getattr(output, 'created_date', None)
  summary = {
    "attempt": attempt_of(output.output_dir_override) if getattr(output, 'output_dir_override', None) else 1,
    "status": status,
    "started_at": iso_utc(started_at),
    "finished_at": iso_utc(getattr(output, 'finished_at', None)) if status != 'unfinished' else None,
    "user": data.get('user'),
    # a run that didn't finish has the metrics of the attempt before it, if any: they're not its own
    "metrics": (kept_metrics(getattr(output, 'metrics', None)) or None) if status != 'unfinished' else None,
    # what it used of its machine (qaboard/system_metrics.py), until it ended or its last heartbeat: e.g. its job was
    # killed because it used too much memory
    "resources": kept_resources(data.get('resources')),
  }
  return {k: v for k, v in summary.items() if v is not None}


def record_attempt(output, output_directory: Optional[str], is_pending: bool = False, same_attempt: bool = False) -> None:
  """
  Call it when a run reports its status, before anything else of the row changes.
  A run starts a new attempt when it moves to another directory, or when it starts again where it was after it
  ended (`is_pending`: the status it reports): we keep a summary of the attempt it replaces.
  `same_attempt`: it's the attempt we have, sent again (see is_same_attempt): it replaces nothing.
  """
  data = dict(getattr(output, 'data', None) or {})
  previous_directory = getattr(output, 'output_dir_override', None)
  is_saved = getattr(output, 'id', None) is not None
  moved = bool(is_saved and output_directory and previous_directory and str(previous_directory) != str(output_directory))
  # `qa batch` says a run is pending, then its `qa run` that it's running: one attempt
  restarted_in_place = bool(is_saved and not moved and is_pending and not getattr(output, 'is_pending', False))
  if (moved or restarted_in_place) and not same_attempt:
    previous_attempts = [a for a in data.get('previous_attempts') or [] if isinstance(a, dict)]
    summary = attempt_summary(output)
    if restarted_in_place:
      summary['in_place'] = True
    data['previous_attempts'] = [*previous_attempts, summary][-MAX_PREVIOUS_ATTEMPTS:]
    # what the attempt used of its machine is its own (summary['resources'] keeps its peaks)
    data.pop('resources', None)
  if output_directory:
    attempt = attempt_of(output_directory)
    if attempt > 1:
      data['attempt'] = attempt
    else:
      data.pop('attempt', None)
  output.data = data


def _utc(value) -> Optional[datetime.datetime]:
  """A date of ours, or an ISO 8601 one from a client, as we save them: UTC, without a timezone. None if it isn't one"""
  try:
    if isinstance(value, str):
      value = datetime.datetime.fromisoformat(value)
    if not isinstance(value, datetime.datetime):
      return None
    return value.astimezone(datetime.UTC).replace(tzinfo=None) if value.tzinfo else value
  except (ValueError, OverflowError):
    return None


# In the data of a run `qa sync` sent later: when it really started, by its machine's clock: {"started_at"}. Our own
# started_at says when it was sent. Output.set_status forgets it when a new attempt starts.
SENT_LATER = 'sent_later'


def sent_later_of(sent) -> Optional[Dict[str, str]]:
  """What to save (SENT_LATER) of the `sent_later` of a request, None when it isn't from `qa sync`"""
  if not isinstance(sent, dict):
    return None
  started_at = _utc(sent.get('started_at')) or _utc(sent.get('ended_at'))
  return {"started_at": f"{started_at.isoformat()}Z"} if started_at else None


def newer_attempt(output, sent, public_id: Optional[str] = None) -> Optional[datetime.datetime]:
  """
  `qa sync` sends a run that ended a while ago (qaboard/unsent.py): when the attempt we have started, if it's another
  one that started after it. We then keep ours. None: the run can be saved.
  `sent`: {started_at, ended_at} by the clock of the run's machine, and `known_started_at`, the start we had answered
  if we knew the run: by our own clock, so it's the one we trust. `public_id`: the one the run chose.
  """
  later = sent_later_of(sent)
  if later is None or getattr(output, 'id', None) is None or getattr(output, 'deleted', False):
    return None
  ours = (getattr(output, 'data', None) or {}).get(SENT_LATER)
  if ours == later:
    return None  # the same run, sent again: e.g. some of its files were missing
  started_at = _utc((ours or {}).get('started_at')) or _utc(output.started_at) or _utc(output.queued_at) or _utc(output.created_date)
  since = _utc(sent.get('known_started_at'))
  if since is None and public_id is not None and output.public_id == public_id:
    # we made this row for that run, which didn't get our answer: we heard of it after it started, before it ended
    since = _utc(sent.get('ended_at'))
  since = since or _utc(later['started_at'])
  return started_at if started_at and since and started_at > since else None


def is_same_attempt(output, sent, public_id: Optional[str] = None) -> bool:
  """
  Whether the attempt we have is the one `qa sync` sends (`sent`, `public_id`: see newer_attempt, which comes first). E.g.
  we saw it start, then failed it when it went silent: to take its files, it says that it runs again.
  """
  later = sent_later_of(sent)
  if later is None or getattr(output, 'id', None) is None:
    return False
  ours = (getattr(output, 'data', None) or {}).get(SENT_LATER)
  if ours is not None:
    return ours == later
  known_started_at = _utc(sent.get('known_started_at'))
  if known_started_at is not None:
    return _utc(output.started_at) == known_started_at
  # we made this row for that run, which didn't get our answer
  return public_id is not None and output.public_id == public_id


def reruns_of(output: Dict[str, Any]) -> Optional[Dict[str, Any]]:
  """
  For comparisons and the gate: how many times a run (as the API describes it, Output.to_dict) was done, and how its
  earlier attempts ended. None for runs done once.
  """
  data = output.get('data') or {}
  previous = [a for a in data.get('previous_attempts') or [] if isinstance(a, dict)]
  attempt = data.get('attempt') if isinstance(data.get('attempt'), int) else 1
  if attempt <= 1 and not previous:
    return None
  return {
    "attempt": max(attempt, 1),
    "previous": [a.get('status') or 'unknown' for a in previous],
    "in_place": any(a.get('in_place') for a in previous),
  }


def rerun_counts(outputs) -> Dict[str, int]:
  """
  Among runs (as the API describes them): how many were done again, and how many of those succeeded after an attempt
  that failed, or that never said how it ended. Reviewers want to know when green took several tries.
  """
  counts = {"runs": 0, "after_failure": 0, "after_unfinished": 0}
  for output in outputs:
    reruns = reruns_of(output)
    if not reruns:
      continue
    counts["runs"] += 1
    succeeded = not output.get('is_pending') and not output.get('is_failed')
    if succeeded and 'failed' in reruns['previous']:
      counts["after_failure"] += 1
    elif succeeded and 'unfinished' in reruns['previous']:
      counts["after_unfinished"] += 1
  return counts


def forget_attempts(output_dir) -> None:
  """After a run's folder was removed for good: the first attempt's folder goes too, if only latest_attempt.txt is left in it."""
  from .fs_utils import rm_empty_parents
  first_dir = forget(output_dir)
  if first_dir is not None:
    rm_empty_parents(first_dir)
