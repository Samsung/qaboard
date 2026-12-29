"""
Changes in a metric's unit, and its tolerance: how much it may change before anyone cares. Smaller changes are neither
better nor worse.

How much a metric may change is written the same way for tolerances and for the quality gate's limits (gate/command.py):
- "2%": relative to the reference's value
- "0.1 dB": in the unit QA-Board shows, `suffix`, after `scale`. "2 pts" for a metric in %, since 2% is relative
- 0.05: in the metric's own unit, a value like those runs return (before `scale`), like `target`. Never a percentage

A tolerance is a decision people make, not the metric's noise: `Metric(value, tolerance="2%")` in code, or the project's
owners in the web app, who win. It says which changes to look at. It never makes the quality gate pass: a commit could
raise it, only limits block.
The web app has the same rule, webapp/src/utils/tolerance.js, tested on tests/fixtures/tolerance.json.
Design: "Tolerance, not noise" in docs/rfcs/metrics.md
"""
import math
import re
from typing import Any, Mapping

# 1.1 is within 10% of 1, though 1.1 - 1 is 0.10000000000000009
ROUNDING = 1e-9
# Percentages change by points
POINTS = ('pts', 'pt', 'points', 'point')


def _is_number(value: Any) -> bool:
  return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def split_unit(text: str) -> tuple[float, str]:
  """`5%` is (5, '%'), `1 dB` is (1, 'dB'), `0.05` is (0.05, '')"""
  match = re.fullmatch(r'\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*(\D.*?)?\s*', text)
  if not match:
    raise ValueError(text)
  return float(match[1]), match[2] or ''


def in_own_unit(number: float, unit: str, definition: Mapping[str, Any] | None) -> float | None:
  """`1 dB` as runs return the metric. None when it's not the metric's unit. Without a unit, it already is"""
  if not unit:
    return number
  suffix = str((definition or {}).get('suffix') or '').strip()
  if unit != suffix and not (suffix == '%' and unit in POINTS):
    return None
  return number / abs((definition or {}).get('scale') or 1)


def clean_tolerance(value: Any) -> float | str | None:
  """"2%", "1 dB" or 0.05 as we keep them, None when it isn't a tolerance. Numbers as texts are read as numbers."""
  if isinstance(value, str):
    try:
      number, unit = split_unit(value)
    except ValueError:
      return None
    if not math.isfinite(number) or number < 0 or ('%' in unit and unit != '%'):
      return None
    # '2 %' and '2.0%' are 2%
    return number if not unit else f"{number:g}{unit if unit == '%' else f' {unit}'}"
  return value if _is_number(value) and value >= 0 else None


def tolerance_of(definition: Mapping[str, Any] | None) -> float | str | None:
  return clean_tolerance((definition or {}).get('tolerance'))


def has_unit_of(tolerance: Any, definition: Mapping[str, Any]) -> bool:
  """False for "1 dB" of a metric in ms: it can't be used"""
  tolerance = clean_tolerance(tolerance)
  if not isinstance(tolerance, str) or tolerance.endswith('%'):
    return True
  return in_own_unit(*split_unit(tolerance), definition) is not None


def allowed_change(definition: Mapping[str, Any] | None, ref: float) -> float | None:
  """The largest change from `ref` that is within the metric's tolerance, None without one, or in another unit"""
  tolerance = tolerance_of(definition)
  if not isinstance(tolerance, str):
    return tolerance
  number, unit = split_unit(tolerance)
  return number / 100 * abs(ref) if unit == '%' else in_own_unit(number, unit, definition)


def within_tolerance(new: Any, ref: Any, definition: Mapping[str, Any] | None) -> bool:
  """Whether the change is too small to matter. False without a tolerance, whatever the change."""
  if not _is_number(new) or not _is_number(ref):
    return False
  allowed = allowed_change(definition, ref)
  return allowed is not None and abs(new - ref) <= allowed + ROUNDING * max(abs(new), abs(ref))
