"""
Compares the runs of two batches with the same numbers as the web app's views:
- **Summary** (`webapp/src/metrics/summary/MetricsSummary.jsx`): each metric's average over the runs (or its `aggregation`), the change vs the
  reference, and the share of runs that meet the metric's target;
- **Metrics diff** (`webapp/src/metrics/tables.jsx`): each run next to its reference run, matched like the web app
  does by default (`matching_output` in `webapp/src/matching/match.js`, without the rules users add in the web app's
  URL, see `webapp/src/matching/rules.js`).
The web app's own helpers are in `webapp/src/utils/compare.js`. Both are tested against the same fixture,
`tests/fixtures/metrics-compare.json`: change one, change the other.

Outputs are dicts like `Output.to_dict()`, the API's representation of runs, without any database access here.
"""
import re
import json
import math
import fnmatch
import statistics
from typing import Any, Dict, List, Optional, Tuple, TypeGuard

from qaboard.matching import INPUT_REGION, area_labels, area_of, area_rank, config_distance, is_redrawn, settings_key, without_region
from qaboard.run_annotations import annotations_change
from qaboard.metric_directions import undeclared_definition
from qaboard.metrics import aggregate, aggregation_of
from qaboard.same_content import same_content
from qaboard.tolerance import tolerance_of, within_tolerance


# ---------------------------------------------------------------------------- matching runs, like the web app

def js_stringify(value) -> str:
  """JSON.stringify(): no spaces, and objects list their integer-like keys first, in ascending order"""
  if isinstance(value, dict):
    integer_like = sorted((k for k in value if re.fullmatch(r'0|[1-9][0-9]*', str(k))), key=int)
    others = [k for k in value if k not in integer_like]
    items = (f'{json.dumps(str(k), ensure_ascii=False)}:{js_stringify(value[k])}' for k in [*integer_like, *others])
    return '{' + ','.join(items) + '}'
  if isinstance(value, (list, tuple)):
    return '[' + ','.join('null' if v is None else js_stringify(v) for v in value) + ']'
  return json.dumps(value, ensure_ascii=False)


def prepare_output(output: Dict) -> Dict:
  """The fields the web app adds to each run when it receives it (`preprocess_output` in `webapp/src/reducers`)"""
  o = dict(output)
  run_params = (o.get('data') or {}).get('params')
  if run_params is not None:
    o['extra_parameters'] = {**(o.get('extra_parameters') or {}), **run_params}
  # JS's replace() with a string only replaces the first occurrence
  o['input_path'] = f"{o.get('test_input_database')}/{o.get('test_input_path')}".replace('//', '/', 1)
  o['configurations_str'] = js_stringify(o.get('configurations'))
  o['extra_parameters_str'] = js_stringify(o.get('extra_parameters'))
  o['test_input_metadata'] = o.get('test_input_metadata') or {}
  o['region_area'] = area_of(o)
  return o


class Distances:
  """
  config_distance(), remembered: a sweep's runs compare the same few configurations on every input. By their text, as
  prepare_output() wrote it. Up to a size: sweeps can also have thousands of values on one input.
  """
  MAX = 200_000

  def __init__(self):
    self.known: Dict[Tuple[str, str], float] = {}

  def between(self, ref: Dict, output: Dict, key: str) -> float:
    pair = (ref[f'{key}_str'], output[f'{key}_str'])
    distance = self.known.get(pair)
    if distance is None:
      distance = config_distance(ref.get(key), output.get(key))
      if len(self.known) < self.MAX:
        self.known[pair] = distance
    return distance


def matching_output(output: Dict, ref_outputs: List[Dict], distances: Optional[Distances] = None) -> Tuple[Optional[Dict], Optional[Dict]]:
  """
  The reference run that matches a run best, and how they differ (None if they're the same test). The same path in two databases is
  two inputs: a run goes with its own database's when the reference has one, whatever its settings. A run about a region of its
  input goes with the same annotation's, redrawn or not (`region` then says it), else the same box's: see area_rank.
  Both must have gone through prepare_output(), and ref_outputs be sorted by id (the web app's order).
  """
  distances = distances or Distances()
  output_id = output['test_input_metadata'].get('id')
  candidates = [
    o for o in ref_outputs
    if not o.get('is_pending') and area_rank(output['region_area'], o['region_area']) is not None and (
      o['input_path'] == output['input_path'] or
      o.get('test_input_path') == output.get('test_input_path') or
      (output_id and o['test_input_metadata'].get('id') and o['test_input_metadata'].get('id') == output_id)
    )
  ]
  def sort_key(o):
    same_input = o['input_path'] == output['input_path'] or o.get('test_input_path') == output.get('test_input_path')
    return (
      area_rank(output['region_area'], o['region_area']),
      0 if same_input else 1,
      1 if same_input and o['input_path'] != output['input_path'] else 0,
      distances.between(o, output, 'configurations'),
      distances.between(o, output, 'extra_parameters'),
      0 if o.get('platform') == output.get('platform') else 1,
      is_redrawn(output['region_area'], o['region_area']),
    )
  candidates.sort(key=sort_key)  # stable: ties keep the order of the ids
  if not candidates:
    return None, None
  ref = candidates[0]
  redrawn = is_redrawn(output['region_area'], ref['region_area'])
  differs = {
    'test_input_path': ref['input_path'] != output['input_path'],
    'configurations': ref['configurations_str'] != output['configurations_str'],
    'platform': ref.get('platform') != output.get('platform'),
    'extra_parameters': ref['extra_parameters_str'] != output['extra_parameters_str'] and (
      output['region_area'] is None or js_stringify(without_region(ref.get('extra_parameters'))) != js_stringify(without_region(output.get('extra_parameters')))),
  }
  if not redrawn and not any(differs.values()):
    return ref, None
  mismatch = {key: (ref.get(key) if is_different else None) for key, is_different in differs.items()}
  # someone moved or resized the box since the reference ran: the numbers are about two areas
  return ref, {**mismatch, 'region': ref['extra_parameters'][INPUT_REGION]} if redrawn else mismatch


class ReferenceRuns:
  """
  The reference's runs by what matching_output() wants in common with a run, so that it only looks at the few that can
  match: comparing each run to each run of the reference takes seconds for batches of thousands of runs.
  """
  def __init__(self, ref_outputs: List[Dict]):
    self.outputs = ref_outputs
    self.by_key: Dict[Tuple, List[int]] = {}
    # metadata is anything people write: an id can be a list or an object. Those are always candidates
    self.unhashable: List[int] = []
    for position, output in enumerate(ref_outputs):
      try:
        for key in self.keys(output):
          self.by_key.setdefault(key, []).append(position)
      except TypeError:
        self.unhashable.append(position)

  @staticmethod
  def keys(output: Dict) -> List[Tuple]:
    keys = [('input_path', output['input_path']), ('test_input_path', output.get('test_input_path'))]
    if id := output['test_input_metadata'].get('id'):
      keys.append(('id', id))
    return keys

  def candidates(self, output: Dict) -> List[Dict]:
    """All the runs that can match, and maybe others, in the order of `ref_outputs` (it decides ties)"""
    positions = set(self.unhashable)
    try:
      for key in self.keys(output):
        positions.update(self.by_key.get(key, ()))
    except TypeError:
      return self.outputs
    return [self.outputs[position] for position in sorted(positions)]


def reference_only_runs(new_outputs: List[Dict], matched: List[Dict], ref_outputs: List[Dict]) -> List[Dict]:
  """
  The tests of the reference that didn't run: its finished runs that worked, that no new run is matched with, and that aren't
  the same test (input, area, configurations, tuning parameters, platform) as a matched one or as a new run. So neither the
  reference's other seeds or reruns of a test, nor tests whose new run failed or is still pending.
  All must have gone through prepare_output(). Tuning iterations are nobody's tests. In the order of `ref_outputs`.
  """
  keys: Dict[str, Tuple] = {}
  def key_of(text: str, value: Any) -> Tuple:
    # most runs share a few configurations: read each once
    if text not in keys:
      keys[text] = settings_key(value)
    return keys[text]
  def test_of(o: Dict) -> Tuple:
    area = o['region_area'] and (o['region_area'].annotation or o['region_area'].box)
    return (o['input_path'], area, key_of(o['configurations_str'], o.get('configurations')), key_of(o['extra_parameters_str'], o.get('extra_parameters')), o.get('platform'))
  ran = {test_of(o) for o in [*new_outputs, *matched]}
  matched_ids = {o['id'] for o in matched}
  return [o for o in finished_outputs(ref_outputs) if not o.get('is_failed') and o['id'] not in matched_ids and test_of(o) not in ran]


# ---------------------------------------------------------------------------- numbers

def is_number(value) -> TypeGuard[float]:
  """Metrics that are numbers. Not booleans like is_failed: failed runs have their own counts."""
  if isinstance(value, bool) or not isinstance(value, (int, float)):
    return False
  try:
    return math.isfinite(value)
  except OverflowError:
    # JSON has integers of any size, and computing with those that no float can be fails
    return False


def finite(value: Optional[float]) -> Optional[float]:
  """JSON has no NaN or Infinity: the web app shows them, the API returns null"""
  if value is None or not math.isfinite(value):
    return None
  return value


def median(values: List[float]) -> Optional[float]:
  return statistics.median(values) if values else None


def pass_rate(values: List[float], metric: Dict) -> Optional[float]:
  """The share of runs that meet the metric's target, like the Summary's success bar"""
  target = metric.get('target')
  if not is_number(target) or not values or metric['smaller_is_better'] is None:
    return None
  if metric['smaller_is_better']:
    return sum(1 for v in values if v <= target) / len(values)
  return sum(1 for v in values if v >= target) / len(values)


def relative_change(new: Optional[float], ref: Optional[float]) -> Optional[float]:
  """(new - ref) / |ref|, None when it's not a number (no values, or a reference of 0 with a change)"""
  if new is None or ref is None:
    return None
  delta = new - ref
  if ref == 0:
    return 0.0 if delta == 0 else None
  return delta / abs(ref)


def diff_cell(new, ref) -> Optional[Dict]:
  """A Metrics diff cell: the change between a run and its reference run"""
  if not is_number(new) or not is_number(ref):
    return None
  delta = new - ref
  return {
    'new': new,
    'ref': ref,
    'delta': delta,
    'delta_relative': finite(relative_change(new, ref)),
  }


def smaller_is_better(definition: Optional[Dict]) -> Optional[bool]:
  """
  Whether smaller values of a metric are better, from its definition (`metrics_fill_defaults` in `webapp/src/metrics/metricDefinitions.js`).
  Definitions without `smaller_is_better` mean True, as metrics files always did. `null` means QA-Board doesn't know:
  code that declares metrics (`qaboard.Metric`, metrics_definitions.json) says null when it doesn't tell.
  """
  definition = definition or {}
  if 'smaller_is_better' not in definition:
    return True
  value = definition['smaller_is_better']
  if value is None:
    return None
  if isinstance(value, str):
    return value.lower() != 'false'
  return bool(value)


def metrics_info(available_metrics: Optional[Dict], keys) -> Dict[str, Dict]:
  """
  The metrics' definitions, with the web app's defaults (`metrics_fill_defaults` in `webapp/src/metrics/metricDefinitions.js`).
  Metrics that were not declared are shown too: `smaller_is_better` is None, QA-Board doesn't know which way is better,
  unless their name says it (qaboard/metric_directions.py): then `direction_guessed` is true.
  """
  available_metrics = available_metrics or {}
  info = {}
  for key in keys:
    declared = key in available_metrics
    m = (available_metrics.get(key) or {}) if declared else undeclared_definition(key)
    label = m.get('label') or key
    info[key] = {
      'label': label,
      'short_label': m.get('short_label') or label,
      # metrics files can have anything: a text can't be multiplied
      'suffix': str(m.get('suffix') or ''),
      'scale': m['scale'] if is_number(m.get('scale')) and m['scale'] else 1.0,
      'smaller_is_better': smaller_is_better(m),
      'direction_guessed': m.get('direction_guessed') is True,
      'target': m.get('target'),
      'tolerance': tolerance_of(m),
      'aggregation': m.get('aggregation'),
      # 'absolute': changes make sense in the metric's unit, not in percent. For the gate and `qa mcp`
      'change': m.get('change'),
      'declared': declared,
    }
  return info


# ---------------------------------------------------------------------------- the comparison

def finished_outputs(outputs: List[Dict]) -> List[Dict]:
  return [o for o in outputs if not o.get('is_pending') and o.get('output_type') != 'optim_iteration']


def summary_outputs(new_outputs: List[Dict], ref_outputs: List[Dict], count_failed: bool = False) -> Tuple[List[Dict], List[Dict]]:
  """
  The runs `median` and `count` are over, for `qa` from before August 2027: finished runs, and all the reference's runs on the same inputs. Not those that
  failed, whose metrics are what they sent before, unless the project counts them.
  """
  counts = lambda o: not o.get('is_pending') and (count_failed or not o.get('is_failed'))  # noqa: E731
  new = [o for o in finished_outputs(new_outputs) if counts(o)]
  new_inputs = {o.get('test_input_path') for o in new}
  ref = [o for o in ref_outputs if counts(o) and o.get('test_input_path') in new_inputs]
  return new, ref


def metrics_with_numbers(outputs: List[Dict]) -> List[str]:
  """The names of the metrics that some of those runs have a number for, in the order they first appear"""
  return list(dict.fromkeys(key for o in outputs for key in numbers_of(o, None)))


def metrics_with_results(outputs: List[Dict]) -> List[str]:
  """...and those that some have a result for: see results_of"""
  return list(dict.fromkeys(key for o in outputs for key in results_of(o, None)))


def diverged_metrics(output: Optional[Dict], metrics: Optional[List[str]] = None) -> Dict[str, int]:
  """
  {metric: since which step} for those whose series ended NaN or infinite (`data.not_finite`, sent by the SDK), among `metrics` if
  given. The run's metric is then the last finite value: it isn't its result (`_not_finite` in qaboard/active_run.py).
  """
  data = (output or {}).get('data')
  if not isinstance(data, dict) or not isinstance(not_finite := data.get('not_finite'), dict):
    return {}
  # a value that a script gave the run since is one
  added = data.get('added_metrics')
  return {key: step for key, step in not_finite.items() if (metrics is None or key in metrics) and not (isinstance(added, dict) and key in added)}


def results_of(output: Dict, metrics: Optional[List[str]]) -> Dict[str, float]:
  """A run's metrics that are its results: numbers, and not the last one before it diverged"""
  diverged = diverged_metrics(output)
  return {key: value for key, value in numbers_of(output, metrics).items() if key not in diverged}


def numbers_of(output: Dict, metrics: Optional[List[str]]) -> Dict[str, float]:
  """A run's metrics that are numbers, among `metrics` if given"""
  values = output.get('metrics') or {}
  return {key: values[key] for key in (values if metrics is None else metrics) if is_number(values.get(key))}


def test_fields(o: Dict) -> Dict[str, Any]:
  """What says which test a run is, in `tests` and `reference_only`: `qa gate` names tests and applies rules' scopes with them"""
  return {
    'test_input_path': o.get('test_input_path'),
    'test_input_database': o.get('test_input_database'),
    'label': o['test_input_metadata'].get('label'),
    'platform': o.get('platform'),
    'configurations': o.get('configurations'),
    'extra_parameters': o.get('extra_parameters'),
    # the batch of qaboard.yaml the run comes from (`qa batch <name>`), for the gate's rules on some batches.
    # Not a number of the views: the web app's helpers (compare.js) have nothing to mirror.
    'batch': o['data'].get('batch') if isinstance(o.get('data'), dict) else None,
    # what to call the region of the input the run is about (qaboard/matching.py area_labels)
    **({'area': o['area']} if o.get('area') else {}),
  }


def number_of(output: Optional[Dict], key: str) -> Optional[float]:
  value = ((output or {}).get('metrics') or {}).get(key)
  return value if is_number(value) else None


def compared_values(new_values: List[float], matched_values: List[float], paired: List[Tuple], aggregation: str) -> Tuple[List[float], List[float]]:
  """
  The values that the Summary's numbers are over (`compared_values` in `webapp/src/utils/compare.js`): input by input, each
  new run and the reference run it's matched with. When a sweep has more runs on some inputs, the reference's count as often:
  if each run equals its reference, nothing changed. New runs without one are left out, unless none has one.
  Totals are over all the runs, each once: counts of tests add up.
  """
  if aggregation == 'sum':
    return new_values, matched_values
  if not paired:
    return new_values, []
  return [new for new, _ in paired], [ref for _, ref in paired]


def compare_outputs(new_outputs: List[Dict], ref_outputs: List[Dict], available_metrics: Optional[Dict] = None, metrics: Optional[List[str]] = None, count_failed: bool = False) -> Dict[str, Any]:
  """
  Per metric, {value, median, count, pass_rate} of the new and reference runs.
  - `value`: the Summary's, by `aggregation`. Each new run counts against the reference run it's matched with (`compared`: how
    many), unless they weren't about the same area or didn't have the same annotations: see compared_values. `pass_rate`: over all the new runs, and the reference runs matched, each once.
  - `median`, `count`, and the medians' `delta` and `delta_relative`: for older `qa gate`, over all the reference's runs on the same
    inputs. The changes leave out the runs that can't be compared (another area, other annotations), and their reference runs.
  Failed runs aren't in those numbers, unless `count_failed` (`count_failed_runs` in the project's settings). They are in `tests`.
  Per run, the Metrics diff's: its reference run, how they differ, and the change of each metric. `lost_metrics`, only when
  there are some: {metric: the reference run's result} when the new run has none (not returned, null, NaN, infinite, text, or its
  series ended NaN), failed runs included. `not_finite`, `reference_not_finite`, only when there are some: the metrics whose series
  ended NaN or infinite, and since which step. The numbers and the cells still have their last finite value, like the web app.
  `metrics` restricts the metrics, by default all those with numbers in the new runs (in the reference's, for `lost_metrics` and
  `reference_only`).

  For the gate, also:
  - `reference_only`: the reference's tests that didn't run, with their numbers. See reference_only_runs.
  - `new_metrics`, `ref_metrics`: the names of the metrics that the runs that count have results for, whatever `metrics` asks.
  """
  new_all = sorted((prepare_output(o) for o in new_outputs), key=lambda o: o['id'])
  ref_all = sorted((prepare_output(o) for o in ref_outputs), key=lambda o: o['id'])
  for some in (new_all, ref_all):
    for o, label in zip(some, area_labels(some)):
      o['area'] = label
  new = finished_outputs(new_all)
  new_counted, ref = summary_outputs(new_all, ref_all, count_failed)
  reference_runs = ReferenceRuns(ref_all)
  # the runs still pending too: they say which tests of the reference are being run
  runs = [o for o in new_all if o.get('output_type') != 'optim_iteration']
  distances = Distances()
  matches_by_id = {o['id']: matching_output(o, reference_runs.candidates(o), distances) for o in runs}
  matches = [matches_by_id[o['id']] for o in new]
  # the runs in the numbers, each with its reference run if that one counts too
  counted_ids = {o['id'] for o in new_counted}
  # and it measured the same: not on an area redrawn since, nor against other annotations (is_comparable in qaboard/matching.py)
  changes = {o['id']: annotations_change(o, output_ref) if output_ref and not (mismatch or {}).get('region') else None for o, (output_ref, mismatch) in zip(new, matches)}
  other_truth = {o['id'] for o, (_, mismatch) in zip(new, matches) if (mismatch or {}).get('region') or changes[o['id']] is not None}
  counted = [(o, output_ref if output_ref and (count_failed or not output_ref.get('is_failed')) and o['id'] not in other_truth else None)
             for o, (output_ref, _) in zip(new, matches) if o['id'] in counted_ids]
  matched = list({output_ref['id']: output_ref for _, output_ref in counted if output_ref}.values())
  # the reference runs that only match runs they can't be compared with
  not_compared_refs = {output_ref['id'] for o, (output_ref, _) in zip(new, matches) if output_ref and o['id'] in other_truth} - {output_ref['id'] for output_ref in matched}

  keys = metrics_with_numbers(new) if metrics is None else list(metrics)
  info = metrics_info(available_metrics, keys)

  summary = {}
  for key in keys:
    m = info[key]
    new_values = [o['metrics'][key] for o in new_counted if is_number((o.get('metrics') or {}).get(key))]
    ref_values = [o['metrics'][key] for o in ref if is_number((o.get('metrics') or {}).get(key))]
    matched_values = [o['metrics'][key] for o in matched if is_number((o.get('metrics') or {}).get(key))]
    new_median, ref_median = median(new_values), median(ref_values)
    new_middle, ref_middle = (new_median, ref_median) if not other_truth else (
      median([value for o in some if o['id'] not in left_out and is_number(value := (o.get('metrics') or {}).get(key))]) for some, left_out in ((new_counted, other_truth), (ref, not_compared_refs)))
    aggregation = aggregation_of(m)
    paired = [pair for pair in ((number_of(o, key), number_of(output_ref, key)) for o, output_ref in counted) if None not in pair]
    # totals: without the runs whose reference run isn't in the other one
    summed = [o['metrics'][key] for o, _ in counted if o['id'] not in other_truth and is_number((o.get('metrics') or {}).get(key))]
    new_compared, ref_compared = compared_values(summed if aggregation == 'sum' and matched_values else new_values, matched_values, paired, aggregation)
    new_value, ref_value = aggregate(new_compared, aggregation), aggregate(ref_compared, aggregation)
    summary[key] = {
      **m,
      'aggregation': aggregation,
      'compared': len(paired),
      'new': {'value': finite(new_value), 'median': new_median, 'count': len(new_values), 'pass_rate': pass_rate(new_values, m)},
      'ref': {'value': finite(ref_value), 'median': ref_median, 'count': len(ref_values), 'pass_rate': pass_rate(matched_values, m)},
      'delta': finite(new_middle - ref_middle) if new_middle is not None and ref_middle is not None else None,
      'delta_relative': finite(relative_change(new_middle, ref_middle)),
      # neither better nor worse: too small to matter to the project. The gate's limits don't depend on it
      'within_tolerance': within_tolerance(new_middle, ref_middle, m),
    }

  tests = []
  for o, (output_ref, mismatch) in zip(new, matches):
    ref_metrics = (output_ref or {}).get('metrics') or {}
    cells = {}
    for key in keys:
      new_value = (o.get('metrics') or {}).get(key)
      cell = diff_cell(new_value, ref_metrics.get(key))
      if cell and o['id'] in other_truth:
        # what each of them has, and no change: the same code would give one
        cells[key] = {**cell, 'delta': None, 'delta_relative': None}
      elif cell:
        # only where there's a tolerance: comparisons can have thousands of cells
        cells[key] = {**cell, 'within_tolerance': within_tolerance(new_value, cell['ref'], info[key])} if info[key]['tolerance'] is not None else cell
      elif is_number(new_value):
        cells[key] = {'new': new_value, 'ref': None, 'delta': None, 'delta_relative': None}
    not_finite, reference_not_finite = diverged_metrics(o, metrics), diverged_metrics(output_ref, metrics)
    annotations_changed = changes[o['id']]
    lost_metrics = {key: value for key, value in results_of(output_ref or {}, metrics).items() if number_of(o, key) is None or key in not_finite}
    tests.append({
      'id': o['id'],
      'reference_id': output_ref['id'] if output_ref else None,
      # what links and clients use (backend/public_ids.py): null for runs from before public ids
      'public_id': o.get('public_id'),
      'reference_public_id': output_ref.get('public_id') if output_ref else None,
      'reference_mismatch': mismatch,
      # they didn't get the same annotations: their numbers aren't compared
      **({'annotations_changed': annotations_changed} if annotations_changed is not None else {}),
      **test_fields(o),
      # only when it's another one: a rule of the gate on some batches checked the reference run there
      **({'reference_batch': test_fields(output_ref)['batch']} if output_ref and test_fields(output_ref)['batch'] != test_fields(o)['batch'] else {}),
      'is_failed': bool(o.get('is_failed')),
      'reference_is_failed': bool(output_ref.get('is_failed')) if output_ref else None,
      # the targets it misses, and its reference run's (backend/missed.py): null for none
      'missed': o.get('missed'),
      'reference_missed': output_ref.get('missed') if output_ref else None,
      'metrics': cells,
      # apart from `metrics`, whose cells always have a `new` number for the clients that read them
      **({'lost_metrics': lost_metrics} if lost_metrics else {}),
      **({'not_finite': not_finite} if not_finite else {}),
      **({'reference_not_finite': reference_not_finite} if reference_not_finite else {}),
      # filled in by compare_bit_accuracy()
      'bit_accurate': None,
    })

  matched_all = [output_ref for output_ref, _ in matches_by_id.values() if output_ref]
  reference_only = [
    {'id': o['id'], 'public_id': o.get('public_id'), **test_fields(o), 'metrics': results_of(o, metrics)}
    for o in reference_only_runs(runs, matched_all, ref_all)
  ]
  counts = lambda o: count_failed or not o.get('is_failed')  # noqa: E731
  return {
    'metrics': summary,
    'tests': tests,
    'reference_only': reference_only,
    'new_metrics': metrics_with_results(new_counted),
    'ref_metrics': metrics_with_results([o for o in finished_outputs(ref_all) if counts(o)]),
  }


def pass_fail_target(definition: Any) -> Optional[Dict]:
  """{target, smaller_is_better} when runs can miss it (`missed_targets` in qaboard/targets.py), else None"""
  if not isinstance(definition, dict) or definition.get('target_passfail') is not True or not is_number(definition.get('target')):
    return None
  direction = definition.get('smaller_is_better', True)
  return {'target': definition['target'], 'smaller_is_better': direction} if isinstance(direction, bool) else None


def target_changes(new_outputs: List[Dict], available_metrics: Optional[Dict], ref_available_metrics: Optional[Dict]) -> List[Dict]:
  """
  The pass/fail targets of the reference that the commit changes or drops, for the metrics its runs return:
  [{metric, label, suffix, scale, reference: {target, smaller_is_better}, commit: the same, or None}]
  """
  returned = {key for o in new_outputs for key, value in (o.get('metrics') or {}).items() if is_number(value)}
  changes = []
  for key, definition in sorted((ref_available_metrics or {}).items()):
    before, now = pass_fail_target(definition), pass_fail_target((available_metrics or {}).get(key))
    if key in returned and before and now != before:
      info = metrics_info(ref_available_metrics, [key])[key]
      changes.append({'metric': key, **{k: info[k] for k in ('label', 'suffix', 'scale')}, 'reference': before, 'commit': now})
  return changes


def run_counts(outputs: List[Dict]) -> Dict[str, int]:
  # missed: among the valid ones, those that miss their targets (backend/missed.py)
  counts = {'total': 0, 'valid': 0, 'failed': 0, 'missed': 0, 'pending': 0, 'running': 0}
  for o in outputs:
    counts['total'] += 1
    if o.get('is_pending'):
      counts['pending'] += 1
      if o.get('is_running'):
        counts['running'] += 1
    elif o.get('is_failed'):
      counts['failed'] += 1
    else:
      counts['valid'] += 1
      counts['missed'] += bool(o.get('missed'))
  return counts


# ---------------------------------------------------------------------------- bit accuracy, like `qa check-bit-accuracy`

# files that change from run to run, always ignored (see `is_bit_accurate` in qaboard/bit_accuracy.py)
IGNORED_FILES = ['manifest.inputs.json', 'manifest.outputs.json', 'run.json', 'log.txt', 'log.lsf.txt', 'log.attempt', 'metrics.json', 'metrics_definitions.json', 'latest_attempt.txt', 'system.series.json', '.system.series.json.', '.nfs000*']


# the logs of the runners (qaboard/attempts.py): a run done elsewhere hasn't the same
RUNNER_LOG = re.compile(r'log\.(lsf|dask|k8s|pending)\.txt')


def _as_list(value: Any) -> List:
  return list(value) if isinstance(value, (list, tuple)) else [value]


def checked_files(manifest: Dict, bit_accuracy_config: Optional[Dict] = None) -> List[str]:
  """The files of a manifest that count for bit accuracy: those that `bit_accuracy.patterns` and `ignore` say, but QA-Board's own"""
  config = bit_accuracy_config or {}
  patterns = [f'*{pattern}' for pattern in _as_list(config.get('patterns') or ['*'])]
  ignored = [f'{i}*' for i in [*_as_list(config.get('ignore') or []), *IGNORED_FILES]]
  return [filename for filename in manifest
          if any(fnmatch.fnmatch(filename, p) for p in patterns) and not any(fnmatch.fnmatch(filename, i) for i in ignored)]


def one_sided_files(manifest_new: Dict, manifest_ref: Dict, bit_accuracy_config: Optional[Dict] = None) -> Tuple[List[str], List[str], bool]:
  """
  The checked files that only the reference run has, those that only the new run has, and whether nothing is left of the
  reference's: no checked file in common. `qa check-bit-accuracy` only fails for one-sided files with --strict.
  """
  new, ref = [{f for f in checked_files(manifest, bit_accuracy_config) if not RUNNER_LOG.fullmatch(f)} for manifest in (manifest_new, manifest_ref)]
  return sorted(ref - new), sorted(new - ref), bool(ref) and not (ref & new)


def compare_manifests(manifest_new: Dict, manifest_ref: Dict, bit_accuracy_config: Optional[Dict] = None) -> Tuple[List[str], List[str]]:
  """
  The files that differ between two output manifests, and those they can't compare: a manifest lists them without a
  hash (e.g. the run was killed), or the reference's lists no file at all. Else files in only one of them are not
  compared: see one_sided_files. Like `qa check-bit-accuracy` (is_bit_accurate, qaboard/bit_accuracy.py).
  """
  mismatch, unknown = set(), set()
  for filename in checked_files(manifest_new, bit_accuracy_config):
    if filename not in manifest_ref:
      if not manifest_ref:
        unknown.add(filename)
      continue
    is_same = same_content(filename, manifest_new[filename], manifest_ref[filename])
    if is_same is None:
      unknown.add(filename)
    elif not is_same:
      mismatch.add(filename)
  return sorted(mismatch), sorted(unknown)
