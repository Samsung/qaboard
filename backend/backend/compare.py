"""
Compares the runs of two batches with the same numbers as the web app's views:
- **Summary** (`webapp/src/components/metrics.jsx`): the median of each metric over the runs, the change vs the
  reference, and the share of runs that meet the metric's target;
- **Metrics diff** (`webapp/src/components/tables.jsx`): each run next to its reference run, matched like the web app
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
from typing import Any, Dict, List, Optional, Tuple

from qaboard.matching import config_distance
from qaboard.same_content import same_content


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
  return o


def matching_output(output: Dict, ref_outputs: List[Dict]) -> Tuple[Optional[Dict], Optional[Dict]]:
  """
  The reference run that matches a run best, and how they differ (None if they're the same test).
  Both must have gone through prepare_output(), and ref_outputs be sorted by id (the web app's order).
  """
  output_id = output['test_input_metadata'].get('id')
  candidates = [
    o for o in ref_outputs
    if not o.get('is_pending') and (
      o['input_path'] == output['input_path'] or
      o.get('test_input_path') == output.get('test_input_path') or
      (output_id and o['test_input_metadata'].get('id') and o['test_input_metadata'].get('id') == output_id)
    )
  ]
  def sort_key(o):
    same_input = o['input_path'] == output['input_path'] or o.get('test_input_path') == output.get('test_input_path')
    return (
      0 if same_input else 1,
      config_distance(o.get('configurations'), output.get('configurations')),
      config_distance(o.get('extra_parameters'), output.get('extra_parameters')),
      0 if o.get('platform') == output.get('platform') else 1,
    )
  candidates.sort(key=sort_key)  # stable: ties keep the order of the ids
  if not candidates:
    return None, None
  ref = candidates[0]
  differs = {
    'test_input_path': ref['input_path'] != output['input_path'],
    'configurations': ref['configurations_str'] != output['configurations_str'],
    'platform': ref.get('platform') != output.get('platform'),
    'extra_parameters': ref['extra_parameters_str'] != output['extra_parameters_str'],
  }
  if not any(differs.values()):
    return ref, None
  return ref, {key: (ref.get(key) if is_different else None) for key, is_different in differs.items()}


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


# ---------------------------------------------------------------------------- numbers

def is_number(value) -> bool:
  """Metrics that are numbers. Not booleans like is_failed: failed runs have their own counts."""
  if isinstance(value, bool) or not isinstance(value, (int, float)):
    return False
  return math.isfinite(value)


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
    # the web app divides by |ref| + 0.00001
    'delta_relative': delta / (abs(ref) + 0.00001),
  }


def smaller_is_better(definition: Optional[Dict]) -> Optional[bool]:
  """
  Whether smaller values of a metric are better, from its definition (`metrics_fill_defaults` in `webapp/src/utils.js`).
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
  The metrics' definitions, with the web app's defaults (`metrics_fill_defaults` in `webapp/src/utils.js`).
  Metrics that were not declared are shown too: `smaller_is_better` is None, QA-Board doesn't know which way is better.
  """
  available_metrics = available_metrics or {}
  info = {}
  for key in keys:
    declared = key in available_metrics
    m = available_metrics.get(key) or {}
    label = m.get('label') or key
    info[key] = {
      'label': label,
      'short_label': m.get('short_label') or label,
      'suffix': m.get('suffix') or '',
      'scale': m.get('scale') or 1.0,
      'smaller_is_better': smaller_is_better(m) if declared else None,
      'target': m.get('target'),
      'declared': declared,
    }
  return info


# ---------------------------------------------------------------------------- the comparison

def summary_outputs(new_outputs: List[Dict], ref_outputs: List[Dict]) -> Tuple[List[Dict], List[Dict]]:
  """The runs the Summary aggregates: finished runs, and the reference's runs on the same inputs"""
  new = [o for o in new_outputs if not o.get('is_pending') and o.get('output_type') != 'optim_iteration']
  new_inputs = {o.get('test_input_path') for o in new}
  ref = [o for o in ref_outputs if not o.get('is_pending') and o.get('test_input_path') in new_inputs]
  return new, ref


def compare_outputs(new_outputs: List[Dict], ref_outputs: List[Dict], available_metrics: Optional[Dict] = None, metrics: Optional[List[str]] = None) -> Dict[str, Any]:
  """
  Per metric, the Summary's numbers: {median, count, pass_rate} of the new and reference runs, and the change.
  Per run, the Metrics diff's: its reference run, how they differ, and the change of each metric.
  `metrics` restricts the metrics, by default all those with numbers in the new runs.
  """
  new_all = sorted((prepare_output(o) for o in new_outputs), key=lambda o: o['id'])
  ref_all = sorted((prepare_output(o) for o in ref_outputs), key=lambda o: o['id'])
  new, ref = summary_outputs(new_all, ref_all)

  if metrics is None:
    keys = []
    for o in new:
      keys.extend(k for k, v in (o.get('metrics') or {}).items() if is_number(v) and k not in keys)
  else:
    keys = list(metrics)
  info = metrics_info(available_metrics, keys)

  summary = {}
  for key in keys:
    m = info[key]
    new_values = [o['metrics'][key] for o in new if is_number((o.get('metrics') or {}).get(key))]
    ref_values = [o['metrics'][key] for o in ref if is_number((o.get('metrics') or {}).get(key))]
    new_median, ref_median = median(new_values), median(ref_values)
    summary[key] = {
      **m,
      'new': {'median': new_median, 'count': len(new_values), 'pass_rate': pass_rate(new_values, m)},
      'ref': {'median': ref_median, 'count': len(ref_values), 'pass_rate': pass_rate(ref_values, m)},
      'delta': finite(new_median - ref_median) if new_median is not None and ref_median is not None else None,
      'delta_relative': finite(relative_change(new_median, ref_median)),
    }

  tests = []
  reference_runs = ReferenceRuns(ref_all)
  for o in new:
    output_ref, mismatch = matching_output(o, reference_runs.candidates(o))
    ref_metrics = (output_ref or {}).get('metrics') or {}
    cells = {}
    for key in keys:
      new_value = (o.get('metrics') or {}).get(key)
      cell = diff_cell(new_value, ref_metrics.get(key))
      if cell:
        cells[key] = cell
      elif is_number(new_value):
        cells[key] = {'new': new_value, 'ref': None, 'delta': None, 'delta_relative': None}
    tests.append({
      'id': o['id'],
      'reference_id': output_ref['id'] if output_ref else None,
      # what links and clients use (backend/public_ids.py): null for runs from before public ids
      'public_id': o.get('public_id'),
      'reference_public_id': output_ref.get('public_id') if output_ref else None,
      'reference_mismatch': mismatch,
      'test_input_path': o.get('test_input_path'),
      'test_input_database': o.get('test_input_database'),
      'label': o['test_input_metadata'].get('label'),
      'platform': o.get('platform'),
      'configurations': o.get('configurations'),
      'extra_parameters': o.get('extra_parameters'),
      'is_failed': bool(o.get('is_failed')),
      # the targets it misses, and its reference run's (backend/missed.py): null for none
      'missed': o.get('missed'),
      'reference_missed': output_ref.get('missed') if output_ref else None,
      # the batch of qaboard.yaml the run comes from (`qa batch <name>`), for the gate's rules on some batches.
      # Not a number of the views: the web app's helpers (compare.js) have nothing to mirror.
      'batch': o['data'].get('batch') if isinstance(o.get('data'), dict) else None,
      'metrics': cells,
      # filled in by compare_bit_accuracy()
      'bit_accurate': None,
    })
  return {'metrics': summary, 'tests': tests}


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


def compare_manifests(manifest_new: Dict, manifest_ref: Dict, bit_accuracy_config: Optional[Dict] = None) -> Tuple[List[str], List[str]]:
  """
  The files that differ between two output manifests, and those they can't compare: a manifest lists them without a
  hash (e.g. the run was killed). Files in only one of them are not compared.
  """
  config = bit_accuracy_config or {}
  patterns = config.get('patterns') or ['*']
  patterns = patterns if isinstance(patterns, (list, tuple)) else [patterns]
  ignore = config.get('ignore') or []
  ignore = [*(ignore if isinstance(ignore, (list, tuple)) else [ignore]), *IGNORED_FILES]
  mismatch, unknown = set(), set()
  for pattern in patterns:
    for filename, meta in manifest_new.items():
      if not fnmatch.fnmatch(filename, f'*{pattern}') or any(fnmatch.fnmatch(filename, f'{i}*') for i in ignore):
        continue
      if filename not in manifest_ref:
        continue
      is_same = same_content(filename, meta, manifest_ref[filename])
      if is_same is None:
        unknown.add(filename)
      elif not is_same:
        mismatch.add(filename)
  return sorted(mismatch), sorted(unknown)
