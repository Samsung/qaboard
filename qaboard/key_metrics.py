"""
The metrics to show where there isn't room for all of them: one order for the web app's pages (webapp/src/metrics/keyMetrics.js),
the server's emails and lists of batches, and `qa mcp`. Tested on the same cases: tests/fixtures/key-metrics.json.
The project's owners choose them on its Quality page (`metrics` in backend/backend/project_settings.py), else the code
marks them (`Metric(..., key=True)`), else the metrics file lists them. `with_key_metrics` applies the first two.
Design: docs/rfcs/metrics.md
"""
import math
import re
from collections.abc import Collection, Mapping
from typing import Any

from .metric_directions import guessed_direction, undeclared_definition

# every run has them: they say nothing about its results
AUTOMATIC_METRICS = ('is_failed', 'compute_time')

UNDECLARED, GROUPED = 4, 5


def _names(value: Any) -> list[str]:
  return [name for name in value if isinstance(name, str) and name and not name.startswith('.')] if isinstance(value, (list, tuple)) else []


def _definitions(metrics: Mapping[str, Any]) -> dict[str, Any]:
  available = metrics.get('available_metrics')
  return {key: definition if isinstance(definition, Mapping) else {} for key, definition in available.items()} if isinstance(available, Mapping) else {}


def _listed(metrics: Mapping[str, Any]) -> list[str]:
  return _names(metrics.get('main_metrics')) or _names(metrics.get('summary_metrics'))


def chosen_metrics(metrics: Mapping[str, Any] | None) -> list[str]:
  """What the project lists: its default metric first, then its main metrics, else those of its summary"""
  metrics = metrics if isinstance(metrics, Mapping) else {}
  listed = _listed(metrics)
  return list(dict.fromkeys([*_names([metrics.get('default_metric')]), *listed])) if listed else []


def _tiers(definitions: Mapping[str, Mapping[str, Any]]) -> dict[str, int]:
  """
  Those a run can miss, those with a goal, those that say which way is better, the other declared ones, and undeclared
  ones. Last, the many that groups have (the benchmarks of `qa upload`): not their totals, nor what these add up.
  """
  totals = {d['part_of'] for d in definitions.values() if d.get('part_of')}
  total_groups = {definitions[key].get('group') for key in totals if key in definitions} - {None, ''}
  tiers = {}
  for key, definition in definitions.items():
    in_total = key in totals or definition.get('part_of') in totals or (definition.get('group') in total_groups and definition.get('aggregation'))
    has_direction = definition.get('smaller_is_better', True) is not None
    target = definition.get('target')
    has_target = isinstance(target, (int, float)) and not isinstance(target, bool) and math.isfinite(target)
    if definition.get('declared') is False:
      tiers[key] = UNDECLARED
    elif definition.get('group') and not in_total:
      tiers[key] = GROUPED
    elif has_target and has_direction:
      tiers[key] = 0 if definition.get('target_passfail') is True else 1
    else:
      tiers[key] = 2 if has_direction else 3
  return tiers


def _interest(key: str) -> int:
  """What trainings log: validation, then training, then the rest, learning rates and the machine's load last"""
  if re.match(r'(val|valid|validation|eval|test)[/_]', key, re.IGNORECASE):
    return 0
  if re.match(r'(train|training)[/_]', key, re.IGNORECASE):
    return 1
  if re.search(r'^(system|sys|gpu|cpu)[/_]|(^|[/_])(lr|learning_rate|step|epoch)$', key, re.IGNORECASE):
    return 3
  return 2


def _order(tiers: Mapping[str, int]):
  # among undeclared ones, those whose name says which way is better: evo's `rmse` before its `max` and `mean`
  unknown = lambda key: tiers.get(key, UNDECLARED) == UNDECLARED and guessed_direction(key) is None  # noqa: E731
  return lambda key: (tiers.get(key, UNDECLARED), unknown(key), _interest(key), key.split('/')[0] if '/' in key else '', key)


# What the project's owners decide about a metric, on its Quality page
OWNERS_FIELDS = ('smaller_is_better', 'tolerance')


def with_owners_definitions(definitions: Mapping[str, Any] | None, settings: Mapping[str, Any] | None) -> dict[str, Any]:
  """The definitions of metrics, with the directions and tolerances the project's owners set (`settings`): they win over the code's"""
  definitions = dict(definitions or {})
  owners = settings.get('definitions') if isinstance(settings, Mapping) else None
  for key, definition in (owners if isinstance(owners, Mapping) else {}).items():
    decided = {field: definition[field] for field in OWNERS_FIELDS if field in definition} if isinstance(definition, Mapping) else {}
    if decided:
      # leaving the direction out would say "smaller is better": a tolerance alone doesn't
      known = undeclared_definition(key) if definitions.get(key) is None else definitions[key]
      if 'smaller_is_better' in decided:
        known = {field: value for field, value in known.items() if field != 'direction_guessed'}
      definitions[key] = {**known, **decided}
  return definitions


def marked_metrics(definitions: Mapping[str, Any]) -> list[str]:
  """
  Those the code marks, `Metric(..., key=True)`. In the automatic order, not the code's: the server keeps definitions
  in JSONB, that loses it. The owners' choice has an order.
  """
  definitions = _definitions({'available_metrics': definitions})
  return sorted(_names([key for key, definition in definitions.items() if definition.get('key') is True]), key=_order(_tiers(definitions)))


def with_key_metrics(metrics: Mapping[str, Any] | None, settings: Mapping[str, Any] | None = None) -> dict[str, Any]:
  """
  The metrics file with those declared in code, as the project's owners set it: the metrics they chose, else those the
  code marks, replace all the file's lists, so that what reads these needs no other rule.
  - settings: {key: [metrics, in order], definitions: {metric: {smaller_is_better, tolerance}}, count_failed_runs: true}, None when they set nothing
  """
  metrics = dict(metrics) if isinstance(metrics, Mapping) else {}
  available = metrics.get('available_metrics')
  metrics['available_metrics'] = with_owners_definitions(available if isinstance(available, Mapping) else {}, settings)
  # only the owners say it: a commit can't change what the gate counts
  metrics.pop('count_failed_runs', None)
  if isinstance(settings, Mapping) and settings.get('count_failed_runs') is True:
    metrics['count_failed_runs'] = True
  keys = _names(settings.get('key')) if isinstance(settings, Mapping) else []
  keys = keys or marked_metrics(metrics['available_metrics'])
  if keys:
    metrics = {name: value for name, value in metrics.items() if name not in ('dashboard_metrics', 'dashboard_evolution_metrics')}
    metrics.update(default_metric=keys[0], main_metrics=keys, summary_metrics=keys)
  return metrics


def key_metrics(metrics: Mapping[str, Any] | None, used: Collection[str] | None = None) -> list[str]:
  """
  The metrics to show, the most important first: take the first ones there is room for.
  - metrics: the metrics file with those declared in code: {default_metric, main_metrics, summary_metrics, available_metrics}
  - used: the metrics the runs have. Without it only declared metrics are known, and the many of groups are left out.
  """
  metrics = metrics if isinstance(metrics, Mapping) else {}
  has = lambda key: used is None or key in used  # noqa: E731
  if any(has(key) for key in _listed(metrics)):
    return [key for key in chosen_metrics(metrics) if has(key)]
  # a default metric alone doesn't say which others matter
  first = [key for key in _names([metrics.get('default_metric')]) if has(key)]
  definitions = _definitions(metrics)
  tiers = _tiers(definitions)
  others = [key for key in _names([*dict.fromkeys([*definitions, *(used or [])])])
            if key not in AUTOMATIC_METRICS and key not in first and has(key) and (used is not None or tiers[key] != GROUPED)]
  others.sort(key=_order(tiers))
  return [*first, *others]
