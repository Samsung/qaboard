"""
Whether a run misses its targets: it worked, and its result isn't good enough. Not a failure (`is_failed`).

Two ways to say it:
- a threshold: metrics with a `target` and `target_passfail` (qaboard/metrics.py)
- anything else: `missed`, among the metrics run() returns, or run.missed() of runs started from code: the reason, or
  several. A number is a metric like any other, e.g. how many detections were missed.

`qa` uses it to say it in the terminal, and the server to save it with the run (backend/backend/missed.py): the same rules.
Design: docs/rfcs/missed-targets.md
"""
import math
from collections.abc import Iterable, Mapping
from typing import Any

KEY = 'missed'
# they're shown in a few words, next to the run
MAX_REASONS = 20
MAX_REASON_LENGTH = 300


def _is_number(value: Any) -> bool:
  try:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
  except OverflowError:  # an integer that no float can be
    return False


def as_reasons(value: Any) -> list[str] | None:
  """The reasons in a `missed`: a text, or a list of texts. None when it's something else, e.g. a metric's number"""
  if isinstance(value, str):
    value = [value]
  if not isinstance(value, (list, tuple)) or not all(isinstance(reason, str) for reason in value):
    return None
  # on one line, each once, in their order
  reasons = dict.fromkeys(' '.join(reason.split())[:MAX_REASON_LENGTH] for reason in value)
  return [reason for reason in reasons if reason][:MAX_REASONS]


def split_reasons(metrics: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
  """The metrics without the reasons, and the reasons"""
  reasons = as_reasons(metrics.get(KEY))
  if reasons is None:
    return dict(metrics), []
  return {key: value for key, value in metrics.items() if key != KEY}, reasons


def missed_targets(metrics: Mapping[str, Any], definitions: Mapping[str, Any] | None) -> list[dict[str, Any]]:
  """
  The pass/fail targets that these metrics miss: [{metric, value, target, smaller_is_better}].
  `definitions`: the metrics file's available_metrics with those from code. Leaving smaller_is_better out means True,
  as everywhere in them; with null neither is better, and nothing can be missed.
  """
  missed = []
  for key, definition in (definitions or {}).items():
    if not isinstance(definition, Mapping) or definition.get('target_passfail') is not True:
      continue
    value, target, smaller_is_better = metrics.get(key), definition.get('target'), definition.get('smaller_is_better', True)
    if not _is_number(value) or not _is_number(target) or not isinstance(smaller_is_better, bool):
      continue
    if value > target if smaller_is_better else value < target:
      missed.append({'metric': key, 'value': value, 'target': target, 'smaller_is_better': smaller_is_better})
  return missed


def misses(metrics: Mapping[str, Any], definitions: Mapping[str, Any] | None) -> list[dict[str, Any]]:
  """
  What a run that returned these metrics misses, reasons first: what the server saves with it (backend/backend/missed.py)
  and what its API calls `missed`. A run that failed can have some: say only that it failed.
  """
  values, reasons = split_reasons(metrics)
  return [*({'reason': reason} for reason in reasons), *missed_targets(values, definitions)]


def count_text(runs: int) -> str:
  """After a number of runs: "3 failed, 1 misses its targets" """
  return f"{runs:,} {'misses its targets' if runs == 1 else 'miss their targets'}"


def describe(missed: Iterable[Mapping[str, Any]], definitions: Mapping[str, Any] | None = None) -> str:
  """In a line: "no face found, PSNR 28.1 dB (target ≥ 30 dB)" """
  texts = []
  for miss in missed:
    if 'reason' in miss:
      texts.append(str(miss['reason']))
      continue
    definition = (definitions or {}).get(miss['metric'])
    definition = definition if isinstance(definition, Mapping) else {}
    scale, suffix = definition.get('scale'), definition.get('suffix') or ''
    show = lambda value: f"{value * (scale if _is_number(scale) else 1):.4g}{suffix}"  # noqa: E731
    name = definition.get('short_label') or definition.get('label') or miss['metric']
    # "Failed 3 (target 0)": nothing is under it
    sign = '' if miss['smaller_is_better'] and miss['target'] == 0 else '≤ ' if miss['smaller_is_better'] else '≥ '
    texts.append(f"{name} {show(miss['value'])} (target {sign}{show(miss['target'])})")
  return ', '.join(texts)
