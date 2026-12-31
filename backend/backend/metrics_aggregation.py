"""
Which metrics to aggregate per batch, e.g. for the chart above a branch's commits and the tuning views: the web app asks
for some (the `metrics` query parameter, {metric: target}), and gets for each batch `{metric}_median`, `{metric}_average`...
PostgreSQL computes them: _aggregate in models/Batch.py.
"""
import json
from typing import List


def parse_metrics_arg(value):
  """The `metrics` query parameter, JSON. Raises ValueError if it isn't."""
  if not value:
    return {}
  try:
    return json.loads(value)
  except ValueError as e:
    raise ValueError(f"`metrics` must be JSON, e.g. {{\"psnr\": 30}}: {e}")


def metric_names(metrics) -> List[str]:
  """The metrics asked for: the keys of {metric: target} (or a list of names), strings only, without duplicates"""
  if isinstance(metrics, dict):
    names = metrics.keys()
  elif isinstance(metrics, (list, tuple)):
    names = metrics
  else:
    return []
  return list(dict.fromkeys(m for m in names if isinstance(m, str) and m))
