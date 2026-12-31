"""
How QA-Board shows a run's metrics (label, unit, target, which way is better), declared in code.

For the metrics a run returns, in Python:
    from qaboard import Metric, define_metric
    return {"latency": Metric(12.3, suffix=" ms", smaller_is_better=True)}   # with the value
    define_metric("psnr", label="PSNR", suffix=" dB", smaller_is_better=False)  # once, e.g. at a module's top
    define_metric("ap/*", suffix="%", scale=100)                             # every metric named ap/...
Or in files that a program in any language writes in the run's folder:
    metrics.json: {"latency": {"value": 12.3, "suffix": " ms", "smaller_is_better": true}, "frames": 240}
    metrics_definitions.json: {"latency": {"suffix": " ms"}, "ap/*": {"suffix": "%"}}

When things happen:
1. `define_metric` only records, in memory, how to show a metric *if a run returns it*. It writes and sends nothing:
   a metric that no run returns has no definition anywhere, so declaring more than a run returns is harmless.
2. run() and postprocess() return values, plain or as `Metric`.
3. At the end of the run, `qa` keeps the metrics the run returned and their definitions, field by field:
   metrics_definitions.json < metrics.json < define_metric < Metric (run()'s values override metrics.json's: code wins).
   In each, a metric's name wins over the patterns that match it. The server doesn't know about patterns.
   It writes the values in metrics.json and the definitions in metrics_definitions.json, and sends both to QA-Board.

The run's folder then says how to show its metrics, even those declared with `Metric`: `qa sync`, and `qa postprocess`
which doesn't call run(), read the definitions from it.

What a metric's value can be is the same however it comes in (run(), run.log(), log_metrics(), metrics.json, `qa upload`):
see `normalize`.
The fields are those of the metrics file (qaboard/schemas/metrics.schema.json), checked by `clean_definition`, which
the server uses too. Besides how to show a value, `group`, `aggregation`, `part_of` and `intent` say how to chart
metrics over commits without configuration, e.g. a test report's counts (qaboard/junit.py):
    Metric(12, group="Tests", aggregation="sum", part_of="tests", intent="danger")
`key` marks the metrics to show first (qaboard/key_metrics.py): the project's owners can choose others in the web app.
Docs: /docs/computing-quantitative-metrics
"""
import decimal
import json
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Literal, get_args

from .tolerance import clean_tolerance, has_unit_of

METRICS_FILE = 'metrics.json'
DEFINITIONS_FILE = 'metrics_definitions.json'

FIELDS = (
  'label', 'short_label', 'description', 'smaller_is_better', 'target', 'target_passfail',
  'tolerance', 'scale', 'suffix', 'precision', 'plot_scale', 'change',
  'group', 'aggregation', 'part_of', 'intent',
  'key',
)
Aggregation = Literal['sum', 'average', 'median', 'geomean']
Change = Literal['relative', 'absolute']
Intent = Literal['success', 'warning', 'danger', 'none']
AGGREGATIONS = get_args(Aggregation)
# In the web app: summary_aggregation in webapp/src/utils/compare.js, and src/trends/model.js. Not the quality gate's
# default, the median (gate/command.py): its rules have their own `aggregate`.
DEFAULT_AGGREGATION = 'average'
CHANGES = get_args(Change)
INTENTS = get_args(Intent)


# Definitions are small: longer texts are likely mistakes
MAX_TEXT_LENGTH = 200
MAX_DESCRIPTION_LENGTH = 2000
# A metric's value, when it's a text: like the server's MAX_ADDED_TEXT
MAX_TEXT_VALUE_LENGTH = 500
# What a run returns with its metrics that isn't one: `params` (its parameters), `missed` (qaboard/targets.py)
NOT_METRICS = ('params', 'missed')


def aggregation_of(definition: Mapping[str, Any] | None) -> str:
  """How the values of a metric over some runs make one number: its definition's `aggregation`, else the average"""
  aggregation = definition.get('aggregation') if isinstance(definition, Mapping) else None
  return aggregation if isinstance(aggregation, str) and aggregation in AGGREGATIONS else DEFAULT_AGGREGATION


def aggregate(values: Sequence[float], aggregation: str = DEFAULT_AGGREGATION) -> float | None:
  """
  The numbers as one. None without any, and for the geometric mean of values that aren't all above 0: it has no meaning.
  Like `aggregations` in webapp/src/utils/compare.js, and the SQL of backend/backend/models/Batch.py.
  """
  if not values:
    return None
  if aggregation == 'geomean':
    return math.exp(math.fsum(math.log(value) for value in values) / len(values)) if min(values) > 0 else None
  if aggregation == 'median':
    from statistics import median
    return median(values)
  total = sum(values)
  return total if aggregation == 'sum' else total / len(values)


def _plain(value: Any) -> Any:
  """numpy scalars (and arrays of one number) as Python numbers, decimals too"""
  if isinstance(value, decimal.Decimal):
    return float(value)
  if not isinstance(value, (str, bytes, bool, int, float)) and hasattr(value, 'item'):
    try:
      return value.item()
    except Exception:
      return value
  return value


def is_number(value: Any) -> bool:
  return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _clean_group(value: Any) -> tuple[bool, Any]:
  """"Benchmarks / codec" is kept as "Benchmarks/codec": the web app splits groups on "/" into levels"""
  if not isinstance(value, str):
    return False, None
  segments = [segment.strip() for segment in value.split('/')]
  group = '/'.join(segments)
  if not all(segments) or len(group) > MAX_TEXT_LENGTH:
    return False, None
  return True, group


def _clean_field(field: str, value: Any) -> tuple[bool, Any]:
  """(is the value valid, the value to keep)"""
  value = _plain(value)
  if field == 'smaller_is_better':
    if value is None or isinstance(value, bool):
      return True, value
    if isinstance(value, str) and value.lower() in ('true', 'false'):
      return True, value.lower() == 'true'
    return False, None
  if field in ('target', 'scale'):
    return is_number(value), value
  if field == 'tolerance':
    tolerance = clean_tolerance(value)
    return tolerance is not None, tolerance
  if field == 'precision':
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 20, value
  if field in ('target_passfail', 'key'):
    return isinstance(value, bool), value
  if field == 'plot_scale':
    return value in ('log', 'linear'), value
  if field == 'group':
    return _clean_group(value)
  if field == 'change':
    return value in CHANGES, value
  if field == 'aggregation':
    return value in AGGREGATIONS, value
  if field == 'intent':
    return value in INTENTS, value
  if field == 'part_of':
    # a metric's key, as it is
    return isinstance(value, str) and 0 < len(value.strip()) and len(value) <= MAX_TEXT_LENGTH, value
  if field == 'description':
    return isinstance(value, str) and len(value) <= MAX_DESCRIPTION_LENGTH, value
  if field in ('label', 'short_label', 'suffix'):
    return isinstance(value, str) and len(value) <= MAX_TEXT_LENGTH, value
  return False, None


def clean_definition(definition: Any) -> tuple[dict[str, Any], list[str]]:
  """The valid fields of a metric's definition, with normalized values, and the names of the invalid fields"""
  if not isinstance(definition, dict):
    return {}, ['(not an object)']
  cleaned, invalid = {}, []
  for field, value in definition.items():
    ok, value = _clean_field(str(field), value)
    if ok:
      cleaned[str(field)] = value
    else:
      invalid.append(str(field))
  # "1 dB" of a metric in ms
  if 'suffix' in cleaned and not has_unit_of(cleaned.get('tolerance'), cleaned):
    del cleaned['tolerance']
    invalid.append('tolerance')
  return cleaned, invalid


class _Unset:
  def __repr__(self):
    return 'unset'
UNSET: Any = _Unset()


def _definition(**fields) -> dict[str, Any]:
  """The fields that were given: smaller_is_better=None is given, and says there is no better direction"""
  return {k: v for k, v in fields.items() if v is not UNSET}


# process-wide: reset for tests by qaboard/_testing.py reset_process_state()
_declared: dict[str, dict[str, Any]] = {}


def define_metric(name: str = UNSET, /, *, label: str = UNSET, short_label: str = UNSET, description: str = UNSET,
                  smaller_is_better: bool | None = UNSET, target: float = UNSET, target_passfail: bool = UNSET,
                  tolerance: float | str = UNSET, scale: float = UNSET, suffix: str = UNSET, precision: int = UNSET, plot_scale: str = UNSET,
                  change: Change = UNSET, group: str = UNSET, aggregation: Aggregation = UNSET, part_of: str = UNSET, intent: Intent = UNSET,
                  key: bool = UNSET) -> None:
  """
  Says how QA-Board shows a metric, for the runs that return it. Call it anywhere before the run ends, usually at the
  top of the module that computes the metric. It only records the definition: nothing is written or sent for metrics
  a run doesn't return.
  - name: the metric's, or a pattern: "ap/*" is for all those that start with "ap/". A metric's own name wins over
    patterns, and later patterns over earlier ones, field by field.
  - smaller_is_better: which way is better (True, False). Leave it out, or None, when neither is.
  - target: the value to reach. Results are colored by how they compare to it.
  - tolerance: how much it may change before it matters: "2%" of the reference's value, "0.1 dB" as the metric is shown,
    or 0.05, a value like those you return.
    Smaller changes are neither better nor worse. It never makes the quality gate pass.
  - suffix, scale, precision: how values are shown, e.g. suffix="%", scale=100.
  - key: True for the few metrics to look at first. Pages show them first, and they decide whether a run regressed.
  - change: "absolute" when percentages of the value say nothing (dB, temperatures, energies): changes are then shown
    in the metric's unit, "+4.7 dB". Default: "relative", "+12%".
  How the web app charts the metric over commits, without configuration:
  - group: metrics shown together, a path of levels separated by "/", e.g. "Tests" or "Benchmarks/codec/encode".
  - aggregation: how a commit's value comes from its runs' values: "sum" (counts, e.g. tests), "average" or
    "median". Default: "average".
  - part_of: the key of the metric this one is a part of, e.g. "passed" is part of "tests": parts are stacked.
  - intent: the color of a part in those stacks: "success", "warning", "danger" or "none".
  """
  if name is UNSET:
    # until June 2027 the metric's name was the argument `key`
    if not isinstance(key, str):
      raise TypeError("define_metric() needs the metric's name first, e.g. define_metric(\"psnr\", key=True)")
    name, key = key, UNSET
  _declared[name] = {**_declared.get(name, {}), **_definition(
    label=label, short_label=short_label, description=description, smaller_is_better=smaller_is_better,
    target=target, target_passfail=target_passfail, tolerance=tolerance, scale=scale, suffix=suffix, precision=precision, plot_scale=plot_scale,
    change=change, group=group, aggregation=aggregation, part_of=part_of, intent=intent, key=key,
  )}


def declared_metrics() -> dict[str, dict[str, Any]]:
  """The metrics declared with define_metric"""
  return {k: dict(v) for k, v in _declared.items()}


class Metric(float):
  """
  A metric's value, with how QA-Board shows it. It behaves like a float: e.g. arithmetic gives floats.
      return {"latency": Metric(12.3, suffix=" ms", smaller_is_better=True)}
      return {"failed": Metric(3, group="Tests", aggregation="sum", part_of="tests", intent="danger")}
  The arguments are those of define_metric.
  """
  definition: dict[str, Any]

  def __new__(cls, value: float, *, label: str = UNSET, short_label: str = UNSET, description: str = UNSET,
              smaller_is_better: bool | None = UNSET, target: float = UNSET, target_passfail: bool = UNSET,
              tolerance: float | str = UNSET, scale: float = UNSET, suffix: str = UNSET, precision: int = UNSET, plot_scale: str = UNSET,
              change: Change = UNSET, group: str = UNSET, aggregation: Aggregation = UNSET, part_of: str = UNSET, intent: Intent = UNSET,
              key: bool = UNSET):
    metric = super().__new__(cls, value)
    metric.definition = _definition(
      label=label, short_label=short_label, description=description, smaller_is_better=smaller_is_better,
      target=target, target_passfail=target_passfail, tolerance=tolerance, scale=scale, suffix=suffix, precision=precision, plot_scale=plot_scale,
      change=change, group=group, aggregation=aggregation, part_of=part_of, intent=intent, key=key,
    )
    return metric

  def __repr__(self):
    fields = ''.join(f', {k}={v!r}' for k, v in self.definition.items())
    return f'Metric({float(self)!r}{fields})'

  # pickling, e.g. with multiprocessing
  def __reduce__(self):
    return (_metric, (float(self), self.definition))


def _metric(value, definition):
  return Metric(value, **definition)


def _with_fields(value: Mapping) -> bool:
  """
  Whether it's a metric with its fields, {"value": 31.2, "suffix": " dB"}, as in metrics.json: keys that aren't fields
  are left out, with a warning, like in any definition. When none is, {"value": 3, "std": 1}, it's a dict of metrics
  like any other: nothing is lost.
  """
  if 'value' not in value or isinstance(value['value'], Mapping):
    return False
  return len(value) == 1 or any(field in value for field in FIELDS)


def is_badge(value: Any) -> bool:
  """A text shown as a tag, with a link, an icon or a color: {"text": "unstable", "icon": "warning-sign"}"""
  return isinstance(value, Mapping) and isinstance(value.get('text'), str)


def _warn(message: str) -> None:
  from .ui import warning
  warning(message)


def normalize(metrics: Mapping[str, Any], warn: Callable[[str], None] = _warn, *, series: bool = False) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
  """
  The metrics as they are saved, and the definitions that came with their values. The same rules for every way in,
  told in the docs (/docs/computing-quantitative-metrics#values):
  - Metric(12, suffix=" ms") and {"value": 12, "suffix": " ms"} are 12, and a definition
  - dicts are metrics named with "/": {"latency": {"p99": 12}} is latency/p99. Not badges ({"text": ...})
  - numpy's and PyTorch's numbers are numbers. NaN and infinity are null: JSON doesn't have them
  - texts are cut to 500 characters, with a warning: long ones belong in files
  Lists and other objects stay as they are: callers decide. `params` and `missed` aren't metrics, and stay too.
  `series`: for a point of run.log(). NaN stays, plots show gaps; every name is a series' (e.g. the mean of the "params").
  """
  values: dict[str, Any] = {}
  definitions: dict[str, dict[str, Any]] = {}

  def add(name: str, value: Any, definition: Mapping[str, Any] | None = None) -> None:
    if isinstance(value, Metric):
      definition = {**(definition or {}), **value.definition}
      value = float(value)
    value = _plain(value)
    if isinstance(value, float) and not math.isfinite(value) and not series:
      value = None
    if isinstance(value, str) and len(value) > MAX_TEXT_VALUE_LENGTH:
      warn(f"The metric {name} is cut to {MAX_TEXT_VALUE_LENGTH} characters, of {len(value)}: save long texts as files in the run's folder.")
      value = value[:MAX_TEXT_VALUE_LENGTH]
    values[name] = value
    # the last value of a name wins, with its own definition
    definitions.pop(name, None)
    if definition:
      definitions[name] = dict(definition)

  def walk(items: Mapping[str, Any], prefix: str) -> None:
    for key, value in items.items():
      name = f'{prefix}{key}'
      if name in NOT_METRICS and not prefix and not series and isinstance(value, (Mapping, str, list, tuple)):
        values[name] = value
      elif not isinstance(value, Mapping):
        add(name, value)
      elif _with_fields(value):
        add(name, value['value'], {field: v for field, v in value.items() if field != 'value'})
      elif is_badge(value):
        values[name] = dict(value)
      else:
        walk(value, f'{name}/')

  walk(metrics, '')
  return values, definitions


def read_definitions_file(output_dir: Path) -> dict[str, dict[str, Any]]:
  """The definitions in the run's metrics_definitions.json, written by its code or by `qa` at the end of the run"""
  path = Path(output_dir) / DEFINITIONS_FILE
  if not path.exists():
    return {}
  try:
    definitions = json.loads(path.read_text(encoding='utf-8'))
  except Exception as e:
    from .ui import warning
    warning(f"Could not read {path}: {e}")
    return {}
  if not isinstance(definitions, dict):
    return {}
  return {str(k): v for k, v in definitions.items() if isinstance(v, dict)}


def _is_pattern(name: str) -> bool:
  return '*' in name


def _matches(name: str, pattern: str) -> bool:
  """Only * is special: benchmarks are named like BM_sort[8]"""
  return fnmatchcase(name, pattern.replace('[', '[[]').replace('?', '[?]'))


def definitions_for(names: Iterable[str], definitions: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
  """The definitions of these metrics, field by field: patterns' ("ap/*"), the latest first, then the metric's own"""
  names = list(names)
  # a metric can have a * in its name, like the benchmark BM_deref<int*>: it's not a pattern
  returned = set(names)
  patterns = {pattern: definition for pattern, definition in definitions.items() if _is_pattern(pattern) and pattern not in returned}
  found = {}
  for name in names:
    definition: dict[str, Any] = {}
    for pattern, fields in patterns.items():
      if _matches(name, pattern):
        definition.update(fields)
    definition.update(definitions.get(name) or {})
    if definition:
      found[name] = definition
  return found


def merge_definitions(names: Iterable[str], *sources: Mapping[str, Mapping[str, Any]], warn: Callable[[str], None] = _warn) -> dict[str, dict[str, Any]]:
  """
  The definitions of these metrics, field by field, the last sources win. Metrics that aren't in `names` are left out,
  whoever declared them. Invalid fields too, with a warning.
  """
  names = list(names)
  resolved = [definitions_for(names, source) for source in sources]
  definitions = {}
  for name in names:
    definition, invalid = clean_definition({field: value for source in resolved for field, value in source.get(name, {}).items()})
    if invalid:
      warn(f'Invalid or unknown fields in the definition of the metric {name}, ignored: {", ".join(sorted(invalid))}')
    if definition:
      definitions[name] = definition
  return definitions


def resolve_definitions(metrics: Mapping[str, Any], inline: Mapping[str, dict[str, Any]], output_dir: Path, in_metrics_file: Mapping[str, dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
  """
  The definitions of the metrics a run returned, field by field: metrics_definitions.json < metrics.json
  (`in_metrics_file`) < define_metric < Metric (`inline`).
  """
  return merge_definitions(metrics, read_definitions_file(output_dir), in_metrics_file or {}, _declared, inline)


def read_metrics_file(path: Path, warn: Callable[[str], None] = _warn) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
  """The metrics in a metrics.json, and their definitions. Raises OSError and ValueError when it can't be read."""
  content = json.loads(Path(path).read_text(encoding='utf-8'))
  if not isinstance(content, dict):
    raise ValueError('expected a JSON object, like {"accuracy": 0.93}')
  return normalize(content, warn)


def write_definitions_file(output_dir: Path, definitions: dict[str, dict[str, Any]]) -> None:
  """
  Saves the run's definitions next to its metrics.json, so that the run's folder says how to show its metrics.
  Runs that declare nothing get no file.
  """
  path = Path(output_dir) / DEFINITIONS_FILE
  if definitions or path.exists():
    path.write_text(json.dumps(definitions, sort_keys=True, indent=2, separators=(',', ': ')), encoding='utf-8')


def with_default_direction(definitions: dict[str, dict[str, Any]], metrics_file: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
  """
  The definitions to send to QA-Board. Those of metrics that are not in the metrics file (`metrics_file`, its
  available_metrics) and don't say which way is better get smaller_is_better: null, because in metrics files, leaving
  it out means "smaller is better". It's not written in metrics_definitions.json: the metrics file can change.
  """
  metrics_file = metrics_file or {}
  return {
    key: {**definition, 'smaller_is_better': None} if key not in metrics_file and 'smaller_is_better' not in definition else dict(definition)
    for key, definition in definitions.items()
  }
