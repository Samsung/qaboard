"""
Checks the quality gate's rules on the numbers of GET /api/v1/commit/<sha>/compare (backend/backend/compare.py), and says how
the rules differ from the reference's. Each rule gives a check, a dict that gate_report.py shows and `qa gate --json` prints.
See gate.py for the command.
"""
import json
import math
import statistics
from collections.abc import Mapping
from dataclasses import replace
from difflib import get_close_matches
from typing import Any

from .gate_config import ACCEPT, BIT_ACCURACY, CHANGE_KINDS, EPSILON, FLOOR_KINDS, GATE_KEYS, PER_TEST_KINDS, RULE_SCOPES, GateConfig, GateConfigError, Rule, \
  batches_text, is_pattern, matches, names_of_label, parse_config, parse_percentile, \
  runs_text, section_label
from .gate_report import format_percent, format_value, rule_label, rule_limit, rule_settings, scope_text
from .matching import settings_key
from .metric_directions import guessed_direction
from .targets import describe
from .tolerance import in_own_unit, within_tolerance


def knows_batches(tests: list[dict[str, Any]]) -> bool:
  """Whether the server says which batch each run comes from (`tests[].batch`, servers from November 2026)"""
  return any('batch' in test for test in tests)


def knows_lost_values(data: dict[str, Any]) -> bool:
  """Whether the server says which values and tests of the reference are gone (`tests[].lost_metrics`, `reference_only`)"""
  return data.get('reference_only') is not None or any('lost_metrics' in test for test in data.get('tests') or [])


def upgrade_server(what: str) -> str:
  return f"QA-Board's server doesn't say which batch each run comes from: upgrade it to check {what}"


def smaller_is_better(metric: str, local_metrics: dict[str, Any], server_info: dict[str, Any] | None) -> bool | None:
  """
  Whether a smaller value is better. Like the web app, from what the server knows: the commit's metrics file with the
  metrics declared in code, which win. Else from the local metrics file (outputs.metrics in qaboard.yaml). Else what the
  server guesses from its name (`is_guessed`). None if unknown.
  """
  guessed = is_guessed(metric, local_metrics, server_info)
  if server_info and (server_info.get('declared') or guessed) and server_info.get('smaller_is_better') is not None:
    return bool(server_info['smaller_is_better'])
  if metric in local_metrics:
    definition = local_metrics.get(metric) or {}
    # like the web app: metrics files leave it out when smaller is better, null says there is no better direction
    if 'smaller_is_better' not in definition:
      return True
    value = definition['smaller_is_better']
    if value is None:
      return None
    if isinstance(value, str):
      return value.lower() != 'false'
    return bool(value)
  return None


def is_guessed(metric: str, local_metrics: dict[str, Any], server_info: dict[str, Any] | None) -> bool:
  """Whether nobody said which way is better, and the metric's name does (qaboard/metric_directions.py)"""
  return bool(server_info and server_info.get('direction_guessed')) and metric not in local_metrics


def reference_direction(server_info: dict[str, Any] | None) -> bool | None:
  """smaller_is_better as the reference declares it. None if it doesn't, or if the server is too old to say"""
  value = (server_info or {}).get('reference_smaller_is_better')
  return None if value is None else bool(value)


def direction_changes(data: dict[str, Any], gate: GateConfig, local_metrics: dict[str, Any], label: str | None = None) -> list[dict[str, Any]]:
  """
  The metrics with rules on regressions for which the commit and the reference don't agree on which way is better, like
  rules_changes. Saying that worse is better is the cheapest way to pass: the project's rules don't follow (check_rule).
  """
  names = names_of_label(label, (data.get('commit') or {}).get('batch'))
  def metrics_of(rules: list[Rule]) -> list[str]:
    return [r.metric for rule in rules if rule.kind in ('max_regression', 'per_test_max_regression') and rule.applies_to(names)
            for r in expand_rule(rule, data)]
  project_metrics = metrics_of(gate.project.rules) if gate.project else []
  words = {True: 'smaller is better', False: 'larger is better', None: 'not declared which way is better'}
  changes = []
  for metric in dict.fromkeys([*metrics_of(gate.rules), *project_metrics]):
    info = (data.get('metrics') or {}).get(metric)
    # without values the rule fails anyway, and definitions come with values
    if not info or not (info.get('new') or {}).get('count'):
      continue
    before = reference_direction(info)
    # a commit that stops declaring it is said, even when the metric's name says the same
    now = None if is_guessed(metric, local_metrics, info) else smaller_is_better(metric, local_metrics, info)
    if before is None and now is not None and metric in reference_metrics(data):
      # The reference's rules relied on the name. It's what they'd have checked, but the commit's word wins over a guess
      guess = guessed_direction(metric)
      if guess is not None and now != guess:
        changes.append({'text': f"{metric}: {words[guess]}, as its name says → {words[now]}", 'looser': True})
    if before is not None and now != before:
      kept = ", project rules keep the reference's" if metric in project_metrics else ''
      changes.append({'text': f"{metric}: {words[before]} → {words[now]}{kept}", 'looser': True})
  return changes


def with_known_definitions(data: dict[str, Any], gate_data: dict[str, Any]) -> dict[str, Any]:
  """
  The comparison with a rule's own reference, for the project's rules. When that one doesn't declare a metric, e.g. an old release,
  the definition they keep is the one of the gate's reference: else it would be the commit's.
  """
  metrics = dict(data.get('metrics') or {})
  for metric, info in metrics.items():
    known = (gate_data.get('metrics') or {}).get(metric) or {}
    metrics[metric] = {**info, **{key: known[key] for key in ('reference_smaller_is_better', 'reference_unit') if info.get(key) is None and known.get(key) is not None}}
  return {**data, 'metrics': metrics}


def unit_changes(data: dict[str, Any], gate: GateConfig, label: str | None = None) -> list[dict[str, Any]]:
  """
  The metrics whose `scale` makes limits like `1 dB` higher or lower than with the reference's, like rules_changes: the
  rule reads the same, and so do the numbers. The project's rules don't follow (absolute_limit).
  """
  names = names_of_label(label, (data.get('commit') or {}).get('batch'))
  changes: dict[str, dict[str, Any]] = {}
  for rules, kept in ((gate.project.rules if gate.project else [], ", project rules keep the reference's"), (gate.rules, '')):
    for rule in (r for rule in rules if rule.applies_to(names) for r in expand_rule(rule, data)):
      info = (data.get('metrics') or {}).get(rule.metric) or {}
      before, now = reference_limit(rule, info), in_own_unit(rule.limit, rule.unit, info)
      if before and now and not math.isclose(before, now, rel_tol=EPSILON):
        times = max(now / before, before / now)
        changes.setdefault(rule.metric, {
          'text': f"{rule.metric}, scale: {info['reference_unit']['scale']:g} → {info.get('scale') or 1:g}, limits in {rule.unit} are "
                  f"{times:{',.0f' if times >= 100 else '.3g'}} times {'higher' if now > before else 'lower'}{kept}", 'looser': now > before})
  return list(changes.values())


def checked_files_changes(data: dict[str, Any], gate: GateConfig) -> list[dict[str, Any]]:
  """When the commit's `bit_accuracy:` compares other files than the reference's, like rules_changes. Older servers don't say"""
  configs = (data.get('bit_accuracy') or {}).get('checked_files')
  if not gate.needs_bit_accuracy or not configs:
    return []
  def files(side: str, key: str) -> list[str]:
    value = configs[side].get(key) if isinstance(configs[side], dict) else None
    return [str(pattern) for pattern in (value if isinstance(value, list) else [value] if value else [])]
  changes = []
  for key, what, none in (('patterns', 'files compared for bit accuracy', 'all'), ('ignore', 'files that bit accuracy ignores', 'none')):
    before, now = files('reference', key), files('commit', key)
    if set(before) != set(now):
      # comparing all the files, or more of them, isn't looser. Nor is ignoring fewer
      looser = bool(now) and (not before or not set(before) <= set(now)) if key == 'patterns' else not set(now) <= set(before)
      changes.append({'text': f"{what}: {', '.join(before) or none} → {', '.join(now) or none}", 'looser': looser})
  return changes


def target_changes(data: dict[str, Any], gate: GateConfig) -> list[dict[str, Any]]:
  """
  The reference's pass/fail targets that the commit changes, like rules_changes, when a limit on missed targets
  depends on them. The project's limit doesn't follow (check_missed_runs). Older servers don't say.
  """
  if gate.missed_runs_limit[0] is None:
    return []
  kept = ", project rules keep the reference's" if gate.project and gate.project.max_missed_runs is not None else ''
  changes = []
  for change in data.get('target_changes') or []:
    before, now = change['reference'], change.get('commit')
    def text(target: dict[str, Any] | None) -> str:
      return f"{'≤' if target['smaller_is_better'] else '≥'} {format_value(target['target'], change)}" if target else 'none that runs can miss'
    looser = not now or now['smaller_is_better'] != before['smaller_is_better'] or \
             (now['target'] > before['target'] if before['smaller_is_better'] else now['target'] < before['target'])
    changes.append({'text': f"{change['metric']}, target: {text(before)} → {text(now)}{kept if looser else ''}", 'looser': looser})
  return changes


def is_absolute(rule: Rule) -> bool:
  """Whether the rule limits the change in the metric's unit, `1 dB` or 0.05, rather than relative to the reference: `5%`"""
  return rule.unit != '%'


def plain_limits_warning(gate: GateConfig, data: dict[str, Any], definitions: dict[str, Any]) -> str | None:
  """
  Plain numbers used to be fractions, 0.05 for 5%, except for metrics with `change: absolute`. Limits that people may
  have written then don't mean the same now: we say it, for those below 1. To remove, see docs/todo/cli-sdk.md
  """
  def changes_in_its_unit(rule: Rule) -> bool:
    sources = [source for r in expand_rule(rule, data) for source in ((data.get('metrics') or {}).get(r.metric), definitions.get(r.metric))]
    return any((source or {}).get('change') == 'absolute' for source in sources)
  rules = [r for r in gate.all_rules if r.needs_reference and not r.unit and 0 < r.limit < 1 and not changes_in_its_unit(r)]
  if not rules:
    return None
  examples = ', '.join(dict.fromkeys(f"{r.metric}, {r.kind}: {r.limit:g}" for r in rules))
  return (f"gate: plain numbers are now in the metric's unit, they were fractions before ({examples}). "
          f"If you meant a percentage, write it: {rules[0].kind}: {format_percent(rules[0].limit)}")


def reference_limit(rule: Rule, info: dict[str, Any]) -> float | None:
  """`1 dB` as runs return the metric, with the unit and the scale the reference declares. None if it doesn't, or if the server is too old to say"""
  unit = info.get('reference_unit')
  return in_own_unit(rule.limit, rule.unit, unit) if unit and rule.unit not in ('', '%') else None


def absolute_limit(rule: Rule, info: dict[str, Any], from_project: bool = False) -> float:
  """
  The limit as runs return the metric: plain numbers are, like `min`, numbers with a unit are as QA-Board shows them.
  `from_project`: the project's rules keep the reference's unit, like its direction
  """
  limit = reference_limit(rule, info) if from_project else None
  if limit is None:
    limit = in_own_unit(rule.limit, rule.unit, info)
  if limit is None:
    unit = (info.get('suffix') or '').strip()
    expected = f"its unit is {'pts' if unit == '%' else unit}" if unit else 'it has no unit: declare its `suffix`'
    raise GateConfigError(f"gate: {rule.kind}: {rule.limit:g} {rule.unit} for {rule.metric}, but {expected}")
  return limit


def regression_of(change: float | None, delta: float | None, is_smaller_better: bool, absolute: bool = False) -> float | None:
  """
  How much worse, as a fraction of the reference, infinite when it's 0, or in the metric's unit (absolute).
  Negative: better.
  """
  sign = 1 if is_smaller_better else -1
  if absolute:
    return sign * delta if delta is not None else None
  if change is not None:
    return sign * change
  if delta is None:
    return None
  if delta == 0:
    return 0.0
  return math.copysign(math.inf, sign * delta)


def size_of_change(change: float | None, delta: float | None, absolute: bool = False) -> float | None:
  """How much it moved, whatever the direction: like regression_of"""
  moved = regression_of(change, delta, True, absolute)
  return None if moved is None else abs(moved)


def relative_change(new: float, ref: float) -> float | None:
  """(new - ref) / |ref|, like the server's for medians. None for a reference of 0 with a change: see regression_of"""
  if ref == 0:
    return 0.0 if new == ref else None
  return (new - ref) / abs(ref)


def aggregate_of(values: list[float], how: str) -> float | None:
  """None when it can't be computed: the geometric mean of values that aren't all above 0"""
  if how == 'geomean':
    return math.exp(statistics.fmean(math.log(v) for v in values)) if min(values) > 0 else None
  percentile = parse_percentile(how)
  if percentile is not None:
    # between the two closest values, like numpy.percentile's default
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile / 100
    low, high = ordered[math.floor(position)], ordered[math.ceil(position)]
    return low + (high - low) * (position - math.floor(position))
  if how == 'mean':
    return sum(values) / len(values)
  if how == 'sum':
    return math.fsum(values)
  if how == 'min':
    return min(values)
  if how == 'max':
    return max(values)
  return statistics.median(values)


def counts_failed_runs(data: dict[str, Any]) -> bool:
  """
  Whether the numbers over all the runs count those that failed, with what they returned before: when the project's owners
  ask for it, and with servers from before August 2027, whose medians always do.
  """
  return data.get('count_failed_runs') is not False


def counted_tests(tests: list[dict[str, Any]], metric: str, data: dict[str, Any]) -> list[dict[str, Any]]:
  """The tests whose value counts in the rules on all the runs: without failed runs, nor the values of failed reference runs"""
  if counts_failed_runs(data):
    return tests
  counted = []
  for test in tests:
    if test.get('is_failed'):
      continue
    cell = (test.get('metrics') or {}).get(metric)
    if test.get('reference_is_failed') and cell:
      test = {**test, 'metrics': {metric: {**cell, 'ref': None, 'delta': None, 'delta_relative': None}}}
    counted.append(test)
  return counted


def pairs_of(tests: list[dict[str, Any]], metric: str) -> list[dict[str, Any]]:
  """
  The runs that can be compared: they return the metric, and so does the reference run they're matched with. What limits on
  changes are over: tests that a commit adds or removes don't move them. A reference run matched with several runs counts
  as often, like in the Summary.
  """
  def is_pair(test: dict[str, Any]) -> bool:
    cell = (test.get('metrics') or {}).get(metric) or {}
    return cell.get('new') is not None and cell.get('ref') is not None
  return [test for test in tests if is_pair(test)]


def without_diverged_values(data: dict[str, Any]) -> dict[str, Any]:
  """
  The comparison without the values that aren't results: when a run's series ends NaN or infinite, its metric is the last finite
  value, and the server says so (`not_finite`, `reference_not_finite`: {metric: since which step}). The rules don't see them.
  """
  if not any(test.get('not_finite') or test.get('reference_not_finite') for test in data.get('tests') or []):
    return data
  def clean(test: dict[str, Any]) -> dict[str, Any]:
    new, ref = test.get('not_finite') or {}, test.get('reference_not_finite') or {}
    cells = {metric: {**cell, 'ref': None, 'delta': None, 'delta_relative': None} if metric in ref else cell
             for metric, cell in (test.get('metrics') or {}).items() if metric not in new}
    return {**test, 'metrics': cells}
  return {**data, 'tests': [clean(test) for test in data['tests']]}


def is_same_test(test: dict[str, Any]) -> bool:
  """Whether the reference run a run is matched with is the same test: the same input and platform, and the same settings"""
  differs = {key: value for key, value in (test.get('reference_mismatch') or {}).items() if value is not None}
  # what viewers read in configurations isn't a setting
  return test.get('reference_id') is not None and all(key in ('configurations', 'extra_parameters') and settings_key(value) == settings_key(test.get(key)) for key, value in differs.items())


def with_new_tests(data: dict[str, Any]) -> dict[str, Any]:
  """
  Marks the runs that are new tests, though the server matches them with the closest run of the reference: another run of the commit
  is the same test as that one. Comparing a new configuration with an old one says nothing of what the commit changed.

  It must not be a way out of the gate: a run that's worse, under another name. So on that input, every test of the reference has its
  own run, that worked. Else the run may be one of them, renamed, and it's compared like before.
  `new_test`: the metrics for which it still is, as those runs lost them. See as_compared.
  """
  tests, not_run = data.get('tests') or [], data.get('reference_only')
  if not_run is None:
    # an older server doesn't say which tests are missing
    return data
  own_runs = [test for test in tests if is_same_test(test) and not test.get('is_failed')]
  ran = {test['reference_id'] for test in own_runs}
  def reference_input(test: dict[str, Any]) -> str | None:
    return (test.get('reference_mismatch') or {}).get('test_input_path') or test.get('test_input_path')
  # by path, whatever the database: a test can move to another one
  maybe_renamed = {test.get('test_input_path') for test in not_run} | {reference_input(test) for test in tests if test.get('reference_id') is not None and test['reference_id'] not in ran}
  lost: dict[str | None, set[str]] = {}
  for test in own_runs:
    lost.setdefault(test.get('test_input_path'), set()).update(test.get('lost_metrics') or {})
  def is_new(test: dict[str, Any]) -> bool:
    if test.get('reference_id') not in ran or is_same_test(test):
      return False
    # matched by the input's metadata.id: it can be any input with this id that was renamed
    return reference_input(test) not in maybe_renamed if reference_input(test) == test.get('test_input_path') else not maybe_renamed
  return {**data, 'tests': [{**test, 'new_test': lost.get(reference_input(test), set())} if is_new(test) else test for test in tests]}


def is_new_test(test: dict[str, Any], metric: str) -> bool:
  return 'new_test' in test and metric not in test['new_test']


def as_compared(tests: list[dict[str, Any]], metric: str) -> list[dict[str, Any]]:
  """The runs as the rules on a metric see them: new tests have no reference run"""
  def alone(test: dict[str, Any]) -> dict[str, Any]:
    cell = (test.get('metrics') or {}).get(metric)
    return {**{key: value for key, value in test.items() if key != 'lost_metrics'}, 'reference_id': None, 'reference_mismatch': None, 'reference_is_failed': None,
            'metrics': {metric: {**cell, 'ref': None, 'delta': None, 'delta_relative': None}} if cell else {}}
  return [alone(test) if is_new_test(test, metric) else test for test in tests]


def diverged_tests(rule: Rule, tests: list[dict[str, Any]]) -> list[dict[str, Any]]:
  """The runs that worked and whose metric ended NaN or infinite, whatever their reference run has"""
  return [t for t in tests if not t.get('is_failed') and rule.metric in (t.get('not_finite') or {})]


def ended_not_finite(rule: Rule, diverged: list[dict[str, Any]], all_tests: list[dict[str, Any]]) -> str:
  names = [name_of_test(t, all_tests) for t in diverged[:3]]
  return f"{rule.metric} ended NaN or infinite in {len(diverged)} run{'s' if len(diverged) > 1 else ''}: {names_text(names, len(diverged))}"


def lost_tests(rule: Rule, tests: list[dict[str, Any]], data: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
  """
  The runs that worked and have no number for the metric (not returned, NaN, infinite), while their reference run has one: a
  result that got too bad to be measured, or that a commit hides. And how many may be, when the server is too old to say.
  """
  def reference_counts(test: dict[str, Any]) -> bool:
    return rule.kind in PER_TEST_KINDS or counts_failed_runs(data) or not test.get('reference_is_failed')
  worked = [t for t in tests if not t.get('is_failed') and reference_counts(t)]
  if knows_lost_values(data):
    return [t for t in worked if rule.metric in (t.get('lost_metrics') or {})], 0
  without = [t for t in worked if t.get('reference_id') and not (t.get('metrics') or {}).get(rule.metric)]
  count = (((data.get('metrics') or {}).get(rule.metric) or {}).get('ref') or {}).get('count') or 0
  runs = (data.get('reference') or {}).get('runs') or {}
  if count and count >= (runs.get('valid') or 0) + ((runs.get('failed') or 0) if counts_failed_runs(data) else 0):
    # every run of the reference has the metric: those too
    return without, 0
  seen = {t.get('reference_id') for t in data.get('tests') or [] if ((t.get('metrics') or {}).get(rule.metric) or {}).get('ref') is not None}
  return [], min(len(without), max(0, count - len(seen)))


def compared_with_others(pairs: list[dict[str, Any]]) -> str:
  """
  What to say of the pairs that aren't the same test: `3 of 40 runs are compared with other settings`. A commit that changes its
  configurations is compared with the old ones
  """
  counts = {'other settings': 0, 'an input of another name': 0, 'the input of another database': 0}
  for test in pairs:
    mismatch = test.get('reference_mismatch') or {}
    if any(mismatch.get(key) is not None for key in ('configurations', 'extra_parameters', 'platform')):
      counts['other settings'] += 1
    elif mismatch.get('test_input_path') is not None:
      # the server compares the database and the path: the same path is in another database
      same_path = mismatch['test_input_path'] == test.get('test_input_path')
      counts['the input of another database' if same_path else 'an input of another name'] += 1
  parts = [f"{count} with {what}" for what, count in counts.items() if count]
  first = next((count for count in counts.values() if count), 0)
  return f"{first} of {len(pairs)} runs {'are' if first > 1 else 'is'} compared {', '.join(parts).split(' ', 1)[1]}" if parts else ''


def named(tests: list[dict[str, Any]], all_tests: list[dict[str, Any]], **values: Any) -> list[dict[str, Any]]:
  """The tests we list in a check: their name for people, their ids for scripts. `values`: functions of the test"""
  return [{'test': name_of_test(t, all_tests), 'id': t.get('id'), 'public_id': t.get('public_id'), **{key: value(t) for key, value in values.items()}}
          for t in tests[:MAX_LISTED]]


def names_text(names: list[str], total: int | None = None, shown: int = 3) -> str:
  """`a, b, c and 4 more`"""
  more = (len(names) if total is None else total) - len(names[:shown])
  return ', '.join(names[:shown]) + (f" and {more} more" if more > 0 else '')


def no_values(rule: Rule, where: str, tests: list[dict[str, Any]], counted: list[dict[str, Any]], data: dict[str, Any]) -> str:
  """Why there's nothing to check, and what to do: it fails, as a typo or a metric that's gone would switch the rule off"""
  metric, text = rule.metric, f"no values of {rule.metric} in {where}"
  if len(counted) < len(tests) and tests_values(tests, metric)[0]:
    return f"{text}, but those of failed runs, that don't count"
  if diverged := diverged_tests(rule, tests):
    return f"{text}: {ended_not_finite(rule, diverged, data.get('tests') or [])}"
  if lost := [t for t in tests if metric in (t.get('lost_metrics') or {})]:
    names = [name_of_test(t, data.get('tests') or []) for t in lost[:3]]
    return f"{text}. The reference has some, e.g. on {names_text(names, len(lost))}"
  if any(metric in (t.get('metrics') or {}) for t in data.get('reference_only') or [] if rule.checks_run(t)):
    return f"{text}: only tests that didn't run return it"
  if metric in reference_metrics(data):
    return f"{text}. The reference has some"
  returned = commit_metrics(data)
  # other runs return it: not a typo
  close = get_close_matches(metric, returned, n=1) if metric not in returned else []
  return f"{text}. Did you mean {close[0]}?" if close else text


def commit_metrics(data: dict[str, Any]) -> list[str]:
  """The metrics the commit's runs return, whatever we asked. Older servers only say those we asked for"""
  names = (data.get('commit') or {}).get('metrics')
  return names if names is not None else [m for m, info in (data.get('metrics') or {}).items() if (info.get('new') or {}).get('count')]


def reference_metrics(data: dict[str, Any]) -> list[str]:
  """...and the reference's. [] for older servers, that don't say"""
  return (data.get('reference') or {}).get('metrics') or []


def tests_values(tests: list[dict[str, Any]], metric: str) -> tuple[list[float], list[float]]:
  """
  The metric's values in each new run, and in the reference runs they're compared with (the Metrics diff's), each once.
  The server lists the new runs: reference runs that match none of them, or whose new run has no value, are left out.
  """
  new_values: list[float] = []
  ref_values: dict[Any, float] = {}
  for test in tests:
    cell = (test.get('metrics') or {}).get(metric)
    if not cell or cell.get('new') is None:
      continue
    new_values.append(cell['new'])
    if cell.get('ref') is not None:
      ref_values[test.get('reference_id') or ('test', test.get('id'))] = cell['ref']
  return new_values, list(ref_values.values())


def runs_counts_differ(rule: Rule, data: dict[str, Any], info: dict[str, Any], new_values: list[float], ref_values: list[float]) -> str:
  """
  For sums: they compare different things when a commit has more runs than the other, e.g. a new test, or a run that
  crashed before it returned the metric. '' when the counts are the same, or without runs to compare with.
  """
  counts = [(len(new_values), len(ref_values))]
  if not rule.only_some_runs and info:
    # the reference runs without a new value aren't in `ref_values` (tests_values)
    counts += [(info['new']['count'], info['ref']['count']), (run_total(data, 'commit'), run_total(data, 'reference'))]
  for new, ref in counts:
    if ref and new != ref:
      return f"sum over {new} run{'s' if new > 1 else ''}, {ref} in the reference"
  return ''


def run_with_value(tests: list[dict[str, Any]], metric: str, value: float, all_tests: list[dict[str, Any]]) -> dict[str, Any] | None:
  """The run a minimum or a maximum comes from: its test, and how many `others` have the same value (e.g. 0/1 metrics)"""
  same = [t for t in tests if ((t.get('metrics') or {}).get(metric) or {}).get('new') == value]
  if not same:
    return None
  return {'id': same[0].get('id'), 'reference_id': same[0].get('reference_id'), 'test': name_of_test(same[0], all_tests), 'others': len(same) - 1}


def no_geomean(metric: str, tests: list[dict[str, Any]], side: str, all_tests: list[dict[str, Any]]) -> str:
  """Why there is no geometric mean, on a side: `new` or `ref`"""
  cells = [((t.get('metrics') or {}).get(metric) or {}, t) for t in tests]
  # reference runs without a new value aren't compared (tests_values)
  bad = [(cell[side], t) for cell, t in cells if cell.get('new') is not None and cell.get(side) is not None and cell[side] <= 0]
  value, test = bad[0]
  others = f", and {len(bad) - 1} more" if len(bad) > 1 else ''
  return (f"the geometric mean needs values above 0: {metric} is {value:g} on {name_of_test(test, all_tests)}"
          f"{' in the reference' if side == 'ref' else ''}{others}. Use another aggregate, like median or mean")


def runs_over_limit(rule: Rule, tests: list[dict[str, Any]], all_tests: list[dict[str, Any]]) -> dict[str, Any]:
  """For limits on values: how many runs break the rule, and which, the worst first"""
  def value_of(test: dict[str, Any]) -> float | None:
    return ((test.get('metrics') or {}).get(rule.metric) or {}).get('new')
  over = [(value, test) for test in tests if (value := value_of(test)) is not None and not within_limit(rule, value)]
  over.sort(key=lambda o: o[0], reverse=rule.kind not in FLOOR_KINDS)
  return {'over_limit': len(over), 'over_limit_tests': named([test for _, test in over], all_tests, value=value_of)}


def over_limit_note(rule: Rule, over: dict[str, Any], check: dict[str, Any]) -> str:
  """For a `max` or `min` rule that passes on the median: `1 run is over: scratch-3, 4. Use `per_test_max: 3`...`"""
  count, tests = over['over_limit'], over['over_limit_tests'][:3]
  runs = '; '.join(f"{test['test']}, {format_value(test['value'], check)}" for test in tests)
  more = f"; and {count - len(tests)} more" if count > len(tests) else ''
  return (f"{rule.metric}: the median passes, but {count} run{'s are' if count > 1 else ' is'} {'over' if rule.kind == 'max' else 'under'} the limit: "
          f"{runs}{more}. Use `per_test_{rule.kind}: {rule.limit:g}` to check each run.")


def within_limit(rule: Rule, value: float) -> bool:
  """Whether a value respects a limit on values: `min`, `max`, `per_test_min` or `per_test_max`"""
  tolerance = EPSILON * abs(rule.limit)
  return value >= rule.limit - tolerance if rule.kind in FLOOR_KINDS else value <= rule.limit + tolerance


def name_of_test(test: dict[str, Any], tests: list[dict[str, Any]]) -> str:
  name = test.get('label') or test.get('test_input_path') or str(test.get('id'))
  own = test.get('label') or test.get('test_input_path')
  # stops at the second one: called for each test we name, for each check
  same_name = (t for t in tests if (t.get('label') or t.get('test_input_path')) == own)
  if next(same_name, None) is not None and next(same_name, None) is not None:
    details = [str(test.get('platform'))] + [json.dumps(c) if not isinstance(c, str) else c for c in test.get('configurations') or []]
    name = f"{name} ({', '.join(details)})"
  return name


def only_reference_missing(data: dict[str, Any]) -> bool:
  """The commit's runs are done and there's no reference to compare them with, e.g. a project's first pull request"""
  runs, reference = (data.get('commit') or {}).get('runs') or {}, data.get('reference') or {}
  if data.get('status') != 'missing' or not runs.get('total') or runs.get('pending'):
    return False
  ref_runs = reference.get('runs') or {}
  return not reference.get('id') or not ref_runs.get('total') or ref_runs.get('failed') == ref_runs['total']


NO_REFERENCE = 'no reference to compare with'
# A rule's own reference: its comparison, or why we don't have it
Comparison = tuple[dict[str, Any] | None, str | None]


def reference_problem(name: str, comparison: Comparison | None) -> str | None:
  """Why a rule can't be checked against its own reference yet, None if it can"""
  data, error = comparison or (None, 'it was not asked')
  if data is None:
    return f"the reference {name}: {error}"
  if data.get('status') == 'complete':
    return None
  why = (data.get('messages') or ['its runs are missing or still running'])[0]
  return why if name in why else f"the reference {name}: {why}"


def expand_rule(rule: Rule, data: dict[str, Any]) -> list[Rule]:
  """
  The rules of a pattern (`latency_*`), one per metric it matches among those of the runs it checks and of their reference's,
  so that a metric that's gone isn't forgotten. [] when it matches nothing. Other rules are as they are.
  """
  if not is_pattern(rule.metric):
    return [rule]
  tests = [t for t in data.get('tests') or [] if rule.checks_run(t)]
  returned = {metric for t in tests for metrics in (t.get('metrics'), t.get('lost_metrics'), t.get('not_finite')) for metric in metrics or {}}
  returned.update(metric for t in data.get('reference_only') or [] if rule.checks_run(t) for metric in t.get('metrics') or {})
  if not rule.only_some_runs:
    returned.update(reference_metrics(data))
  # in the server's order: the runs'
  known = dict.fromkeys([*(metric for metric in data.get('metrics') or {} if metric in returned), *sorted(returned)])
  matching = [metric for metric in known if matches(metric, [rule.metric])]
  # A name that looks like a pattern, `mAP@[.5:.95]`. When it's new and the pattern matches others, it's still a pattern: a commit
  # that returns a metric named `latency_*` doesn't switch the rule off for the others
  if rule.metric in returned and (matching == [rule.metric] or rule.metric in reference_metrics(data)):
    return [rule]
  return [replace(rule, metric=metric, pattern=rule.metric) for metric in matching]


def check_rules(rule: Rule, data: dict[str, Any], local_metrics: dict[str, Any], from_project: bool = False) -> list[dict[str, Any]]:
  """The checks of a rule: one per metric when it's a pattern"""
  expanded = expand_rule(rule, data)
  # without runs in its scope, check_rule says so
  if not expanded and any(rule.checks_run(t) for t in data.get('tests') or []):
    returned = commit_metrics(data)
    message = f"no metric matches `{rule.metric}`" + (f": the new runs return {names_text(returned, shown=5)}" if returned else '')
    checks = [{**new_check(rule, data), 'status': 'fail', 'message': message}]
  else:
    # the same runs for each metric of a pattern
    tests = [t for t in data.get('tests') or [] if rule.checks_run(t)] if rule.only_some_runs else None
    checks = [check_rule(r, data, local_metrics, from_project, tests) for r in expanded or [rule]]
  # a rule that's being tried doesn't block: we say what it found
  return [{**c, 'status': 'warn'} if c['status'] == 'fail' and rule.on_fail == 'warn' else c for c in checks]


def new_check(rule: Rule, data: dict[str, Any]) -> dict[str, Any]:
  # `label` is the metric's name for people: the rule's labels are `scope_label`
  check: dict[str, Any] = {**{k: v for k, v in rule.to_dict().items() if k != 'label'}, 'status': 'pass', 'message': ''}
  if rule.label is not None:
    check['scope_label'] = rule.label
  info = (data.get('metrics') or {}).get(rule.metric)
  if info:
    check.update(label=info.get('label') or rule.metric, scale=info.get('scale') or 1, suffix=info.get('suffix') or '')
    if info.get('tolerance') is not None:
      check['tolerance'] = info['tolerance']
  return check


def add_note(check: dict[str, Any], text: str) -> None:
  """What readers should know of a check, whatever its status"""
  if text:
    check['note'] = f"{check['note']}; {text}" if check.get('note') else text


def moved_tests(rule: Rule, tests: list[dict[str, Any]], data: dict[str, Any]) -> list[dict[str, Any]]:
  """
  The runs that aren't in the rule's scope, while the reference run they're matched with is, and returns the metric: their
  configuration, platform, batch or input was renamed. The rule doesn't check them anymore, and they aren't missing tests.
  `tests`: those in its scope. A reference run that one of them is matched with is checked.
  """
  checked = {test.get('reference_id') for test in tests}
  def moved(test: dict[str, Any]) -> bool:
    mismatch = {key: value for key, value in (test.get('reference_mismatch') or {}).items() if value is not None}
    if 'new_test' in test or not (mismatch or 'reference_batch' in test) or test.get('reference_id') in checked or rule.checks_run(test):
      return False
    if rule.metric not in (test.get('lost_metrics') or {}) and ((test.get('metrics') or {}).get(rule.metric) or {}).get('ref') is None:
      return False
    return rule.checks_run({**test, **mismatch, 'batch': test.get('reference_batch', test.get('batch'))})
  return [test for test in data.get('tests') or [] if moved(test)]


def check_rule(rule: Rule, data: dict[str, Any], local_metrics: dict[str, Any], from_project: bool = False, scoped: list[dict[str, Any]] | None = None) -> dict[str, Any]:
  """
  `data`: the comparison with the rule's reference. `scoped`: the runs in the rule's scope, when it's only some.
  `from_project`: a rule of the project's owners. No commit changes it, nor which way is better: the reference says it
  """
  check = new_check(rule, data)
  all_tests = data.get('tests') or []
  tests = as_compared(all_tests, rule.metric)
  if rule.only_some_runs:
    # Only the runs of some `qa batch`, or on some inputs: until they're there, the gate can't decide
    if rule.batch is not None and all_tests and not knows_batches(all_tests):
      return {**check, 'status': 'unknown', 'message': upgrade_server(f"rules for {batches_text(rule.batch)}")}
    tests = as_compared([t for t in all_tests if rule.checks_run(t)] if scoped is None else scoped, rule.metric)
    check['tests_matched'] = len(tests)
    if moved := moved_tests(rule, tests, data):
      check['moved_tests'] = {'count': len(moved), 'tests': named(moved, all_tests)}
      add_note(check, f"{len(moved)} run{'s are' if len(moved) > 1 else ' is'}n't checked anymore, {'their' if len(moved) > 1 else 'its'} reference run{'s are' if len(moved) > 1 else ' is'} "
                      f"{runs_text(rule)}: {names_text([name_of_test(t, all_tests) for t in moved[:3]], len(moved))}")
    if not tests:
      return {**check, 'status': 'unknown', 'message': f"no runs {runs_text(rule)} yet"}
  if rule.needs_reference and only_reference_missing(data):
    return {**check, 'status': 'unknown', 'message': NO_REFERENCE}

  where = f"the runs {runs_text(rule)}" if rule.only_some_runs else "the new runs"
  # the rules on each test check failed runs too: what they returned can already be too bad
  counted = counted_tests(tests, rule.metric, data) if rule.kind not in PER_TEST_KINDS else tests
  if not tests_values(counted, rule.metric)[0]:
    return {**check, 'status': 'fail', 'message': no_values(rule, where, tests, counted, data)}
  lost, maybe_lost = lost_tests(rule, tests, data) if rule.missing_values == 'fail' else ([], 0)
  # limits on values are about the commit alone: a run that diverged breaks them, whether its reference run did or not
  diverged = diverged_tests(rule, tests) if rule.missing_values == 'fail' and not rule.needs_reference else []
  if diverged:
    lost = [t for t in lost if rule.metric not in (t.get('not_finite') or {})]
  if lost:
    reference_value = lambda t: (t.get('lost_metrics') or {}).get(rule.metric)
    check['lost_values'] = {'count': len(lost), 'tests': named(lost, all_tests, ref=reference_value)}
    if ended := diverged_tests(rule, lost):
      check['lost_values']['diverged'] = len(ended)
  if rule.missing_values == 'ignore' and rule.needs_reference and (ignored := lost_tests(rule, tests, data)[0]):
    add_note(check, f"{len(ignored)} run{'s' if len(ignored) > 1 else ''} lost {'their' if len(ignored) > 1 else 'its'} value, ignored by the rule: "
                    f"{names_text([name_of_test(t, all_tests) for t in ignored[:3]], len(ignored))}")
  if not rule.needs_reference:
    check = check_values(rule, check, counted, data, all_tests)
    if diverged:
      check['diverged'] = {'count': len(diverged), 'tests': named(diverged, all_tests, step=lambda t: t['not_finite'][rule.metric])}
      text = ended_not_finite(rule, diverged, all_tests)
      if check['status'] == 'fail':
        add_note(check, text)
      else:
        check.update(limit_exceeded=False, status='fail', message=text)
    return check

  check = check_changes(rule, check, counted, tests, data, local_metrics, from_project)
  if maybe_lost:
    add_note(check, f"{maybe_lost} run{'s' if maybe_lost > 1 else ''} may have lost {'their' if maybe_lost > 1 else 'its'} value: {upgrade_server_short('it is gone')}")
  if rule.only_some_runs:
    missing = [t for t in data.get('reference_only') or [] if rule.checks_run(t) and rule.metric in (t.get('metrics') or {})]
    if missing:
      check['missing_tests'] = len(missing)
      add_note(check, f"{len(missing)} test{'s' if len(missing) > 1 else ''} of the reference {runs_text(rule)} didn't run")
  if lost:
    # unknown: nobody can accept the lost values as if the rest was fine
    check.update(limit_exceeded=check['status'] in ('fail', 'unknown'), status='fail')
  return check


def upgrade_server_short(what: str) -> str:
  return f"QA-Board's server is too old to say if {what}, upgrade it"


def check_values(rule: Rule, check: dict[str, Any], counted: list[dict[str, Any]], data: dict[str, Any], all_tests: list[dict[str, Any]]) -> dict[str, Any]:
  """
  `min`, `max`, `per_test_min` and `per_test_max`: they're about the commit alone, and don't fail for its lost values, but for the
  runs that diverged (check_rule)
  """
  new_values, ref_values = tests_values(counted, rule.metric)
  if rule.kind in PER_TEST_KINDS:
    over = runs_over_limit(rule, counted, all_tests)
    value_of = lambda t: ((t.get('metrics') or {}).get(rule.metric) or {}).get('new')
    extreme = min(new_values) if rule.kind in FLOOR_KINDS else max(new_values)
    worst = next(t for t in counted if value_of(t) == extreme)
    check.update(new=extreme, tests_compared=len(new_values), **over)
    # when it passes with the same value everywhere, e.g. 0, no test is the worst
    if over['over_limit'] or len(new_values) == 1 or any(value != extreme for value in new_values):
      check['worst'] = {'id': worst.get('id'), 'reference_id': worst.get('reference_id'), 'test': name_of_test(worst, all_tests)}
    return with_allowed_tests(rule, check)

  aggregate = rule.aggregate or 'median'
  check['new'] = aggregate_of(new_values, aggregate)
  check['ref'] = aggregate_of(ref_values, aggregate) if ref_values else None
  if check['new'] is None:
    return {**check, 'status': 'fail', 'message': no_geomean(rule.metric, counted, 'new', all_tests)}
  if aggregate in ('min', 'max'):
    check['new_run'] = run_with_value(counted, rule.metric, check['new'], all_tests)
  if aggregate == 'sum':
    add_note(check, runs_counts_differ(rule, data, (data.get('metrics') or {}).get(rule.metric) or {}, new_values, ref_values))
  over = runs_over_limit(rule, counted, all_tests)
  if within_limit(rule, check['new']):
    # a trap: the median, the default, says nothing of the runs over the limit. Those who choose a mean or a percentile
    # accept some.
    if aggregate == 'median' and over['over_limit']:
      check.update(over)
      add_note(check, over_limit_note(rule, over, check))
    return {**check, 'status': 'pass'}
  if aggregate == rule.kind:
    check.update(over)
  elif aggregate != 'sum':
    # which runs to open first
    check['worst_tests'] = over['over_limit_tests'][:MAX_WORST]
  return {**check, 'status': 'fail'}


def with_allowed_tests(rule: Rule, check: dict[str, Any]) -> dict[str, Any]:
  """The status of a limit on each test: how many may be over (`allowed_tests`)"""
  over, allowed = check['over_limit'], rule.allowed_count(check['tests_compared'])
  if rule.allowed_tests is not None:
    check['allowed_count'] = allowed
  if over and over <= allowed:
    add_note(check, f"{over} of {check['tests_compared']} tests {'are' if over > 1 else 'is'} over the limit, {allowed} may be")
  return {**check, 'status': 'fail' if over > allowed else 'pass'}


def nothing_to_compare(rule: Rule, check: dict[str, Any], tests: list[dict[str, Any]], data: dict[str, Any]) -> dict[str, Any]:
  """
  No run has a value and a reference run with one. A metric that's new has nothing to regress from: skipped. When the
  reference has it, e.g. on inputs that were renamed, we can't tell if it regressed.
  """
  metric = rule.metric
  def reference_has(test: dict[str, Any]) -> bool:
    if test.get('reference_is_failed') and not (rule.kind in PER_TEST_KINDS or counts_failed_runs(data)):
      return False
    return metric in (test.get('lost_metrics') or {}) or ((test.get('metrics') or {}).get(metric) or {}).get('ref') is not None
  # values of failed reference runs, that don't count
  only_failed = any(((t.get('metrics') or {}).get(metric) or {}).get('ref') is not None for t in tests)
  not_run = [t for t in data.get('reference_only') or [] if rule.checks_run(t) and metric in (t.get('metrics') or {})]
  runs = (data.get('reference') or {}).get('runs') or {}
  if any(reference_has(t) for t in tests) or not_run:
    has_values = True
  elif only_failed:
    has_values = False
  elif check.get('moved_tests'):
    # new tests took the place of those that left the rule's scope
    has_values = True
  elif knows_lost_values(data):
    # for some runs only, the reference's metrics may be other tests'
    has_values = not rule.only_some_runs and metric in reference_metrics(data)
  elif not rule.only_some_runs and (((data.get('metrics') or {}).get(metric) or {}).get('ref') or {}).get('count'):
    has_values = True
  else:
    # An older server: it only says what the reference has on the inputs of the new runs. When some are matched with a run of
    # the reference, that one has no value. When none is, they may be the reference's tests with other names.
    returned = [t for t in tests if (t.get('metrics') or {}).get(metric)]
    has_values = bool(runs.get('valid') or runs.get('total')) and not any(t.get('reference_id') for t in returned)
  if has_values and rule.missing_values == 'ignore' and not not_run:
    return {**check, 'status': 'unknown', 'message': f"no run returns {metric} where the reference does"}
  if has_values:
    # for all the runs, the report lists the tests that didn't run
    names = [name_of_test(t, [*tests, *not_run]) for t in not_run[:3]] if rule.only_some_runs else []
    didnt_run = f" {runs_text(rule)}. Its tests there didn't run: {names_text(names, len(not_run))}" if names else ''
    return {**check, 'status': 'unknown', 'message': f"no test in common with the reference{didnt_run}"}
  why = f"the reference's runs that return {metric} failed" if only_failed else \
    f"the reference has no values of {metric}{f' in the runs {runs_text(rule)}' if rule.only_some_runs else ''}"
  return {**check, 'status': 'skip', 'message': why}


def check_changes(rule: Rule, check: dict[str, Any], counted: list[dict[str, Any]], tests: list[dict[str, Any]], data: dict[str, Any],
                  local_metrics: dict[str, Any], from_project: bool) -> dict[str, Any]:
  """
  Limits on changes, over the pairs of runs that both have the metric (pairs_of).
  When nothing says which way is better for a metric, or its unit isn't the limit's, a rule that names it is an error. A pattern
  matches metrics that nobody thought of: then only this metric's check says that it can't tell, unless it moved less than the limit.
  `counted`: the runs in the rule's scope whose values count, among `tests`
  """
  info = (data.get('metrics') or {}).get(rule.metric) or {}
  all_tests = data.get('tests') or []
  both_ways = rule.kind in CHANGE_KINDS
  # the project's rules keep the reference's direction: a commit could say that worse is better
  is_smaller_better = reference_direction(info) if from_project and not both_ways else None
  if is_smaller_better is None and not both_ways:
    is_smaller_better = smaller_is_better(rule.metric, local_metrics, info)
  # how much it moved, whichever way
  either_way = is_smaller_better is None
  declare = f"qaboard.Metric(value, smaller_is_better=...) where your code computes it, or `smaller_is_better` in your metrics file"
  if either_way and not both_ways and not rule.pattern:
    raise GateConfigError(
      f"gate: declare whether smaller values of {rule.metric} are better, so that the gate knows what a regression is: "
      f"{declare}. If it shouldn't move either way, use {'per_test_max_change' if rule.kind in PER_TEST_KINDS else 'max_change'}"
    )
  if is_smaller_better is not None:
    check['smaller_is_better'] = is_smaller_better
    # without a direction, this rule was an error: the report says that it relies on a guess
    if reference_direction(info) is None and is_guessed(rule.metric, local_metrics, info):
      check['direction_guessed'] = True
  absolute = is_absolute(rule)
  limit, tolerance, no_limit = rule.limit, EPSILON, ''
  if absolute:
    try:
      limit = absolute_limit(rule, info, from_project)
      check.update(limit=limit, absolute=True)
    except GateConfigError as e:
      if not rule.pattern:
        raise
      no_limit = str(e).removeprefix('gate: ')
  if absolute or either_way:
    # they can be tiny
    tolerance = EPSILON * limit

  pairs = pairs_of(counted, rule.metric)
  if not pairs:
    if check.get('lost_values'):
      # the values are gone wherever the reference has some: check_rule says it, and fails
      return check
    return nothing_to_compare(rule, check, tests, data)
  if no_limit:
    return {**check, 'status': 'unknown', 'message': no_limit}
  if either_way and not both_ways:
    check['direction_unknown'] = True
  check['tests_compared'] = len(pairs)
  if others := compared_with_others(pairs):
    check['compared_with_others'] = others

  # each test: how much worse it is, or with limits both ways how much it moved
  def moved_by(new: float, ref: float) -> tuple[float | None, dict[str, Any]]:
    # not the server's delta_relative: older ones divide by |ref| + 0.00001, and hide what happens to tiny metrics
    change, delta = relative_change(new, ref), new - ref
    if is_smaller_better is None:
      return size_of_change(change, delta, absolute), {'change': change, **({'delta': delta} if absolute else {})}
    regression = regression_of(change, delta, is_smaller_better, absolute)
    return regression, {'change': change, 'regression': regression}
  regressions = []
  for test in pairs:
    cell = test['metrics'][rule.metric]
    moved, how_much = moved_by(cell['new'], cell['ref'])
    if moved is not None:
      regressions.append((moved, how_much, test, cell))
  regressions.sort(key=lambda r: r[0], reverse=True)

  def listed(some: list[Any]) -> list[dict[str, Any]]:
    return [{'test': name_of_test(t, all_tests), 'id': t.get('id'), 'public_id': t.get('public_id'), **{k: v for k, v in how.items() if either_way or k != 'change'}, 'new': cell['new'], 'ref': cell['ref']}
            for _, how, t, cell in some]

  if rule.kind not in PER_TEST_KINDS:
    aggregate = rule.aggregate or 'median'
    new_values = [test['metrics'][rule.metric]['new'] for test in pairs]
    ref_values = [test['metrics'][rule.metric]['ref'] for test in pairs]
    check['new'], check['ref'] = aggregate_of(new_values, aggregate), aggregate_of(ref_values, aggregate)
    if check['new'] is None:
      return {**check, 'status': 'fail', 'message': no_geomean(rule.metric, pairs, 'new', all_tests)}
    if check['ref'] is None:
      # skipped, not failed: the commit that removes the zeros must be able to pass
      return {**check, 'status': 'skip', 'message': no_geomean(rule.metric, pairs, 'ref', all_tests)}
    if aggregate in ('min', 'max'):
      check['new_run'] = run_with_value(pairs, rule.metric, check['new'], all_tests)
    moved, how_much = moved_by(check['new'], check['ref'])
    # said in the table, and that's all: a commit could raise its tolerance, only the limit decides
    check.update(how_much, within_tolerance=within_tolerance(check['new'], check['ref'], info))
    ok = moved is not None and moved <= limit + tolerance
    if not ok:
      # which runs to open first
      check['worst_tests'] = listed([r for r in regressions if r[0] > 0][:MAX_WORST])
    return known_direction({**check, 'status': 'pass' if ok else 'fail'}, declare)

  _, how_much, worst, cell = regressions[0]
  over = [r for r in regressions if r[0] > limit + tolerance]
  check.update(
    how_much, new=cell['new'], ref=cell['ref'],
    within_tolerance=within_tolerance(cell['new'], cell['ref'], info),
    over_limit=len(over), over_limit_tests=listed(over[:MAX_LISTED]),
  )
  # when it passes and all the tests changed as much, e.g. not at all, none is the worst
  if over or len(regressions) == 1 or regressions[0][0] != regressions[-1][0]:
    check['worst'] = {'id': worst.get('id'), 'reference_id': worst.get('reference_id'), 'test': name_of_test(worst, all_tests)}
  if from_zero := [r for r in over if math.isinf(r[0])]:
    # no percentage says how much they moved: what a person who accepts it must know (limit_needed, gate_accept.py)
    check['from_zero'] = {'delta': max(abs(cell['new'] - cell['ref']) for _, _, _, cell in from_zero),
                          'others': next((moved for moved, *_ in over if not math.isinf(moved)), None)}
  if both_ways:
    # for the same reason: who accepts lower values doesn't accept higher ones
    check['over_limit_ways'] = {way: over_limit_way(some, absolute) for way, sign in (('lower', -1), ('higher', 1)) if (some := [r for r in over if (r[3]['new'] - r[3]['ref']) * sign > 0])}
  return known_direction(with_allowed_tests(rule, check), declare)


def over_limit_way(over: list[Any], absolute: bool) -> dict[str, Any]:
  """The tests over a limit both ways that moved one way: how many, how much the worst did, and those that moved from 0"""
  finite = [moved for moved, *_ in over if not math.isinf(moved)]
  from_zero = [abs(cell['new'] - cell['ref']) for moved, _, _, cell in over if math.isinf(moved)]
  return {'count': len(over), **({'delta' if absolute else 'change': max(finite)} if finite else {}), **({'from_zero': max(from_zero)} if from_zero else {})}


def known_direction(check: dict[str, Any], declare: str) -> dict[str, Any]:
  """Without a direction, a metric that moved more than the limit may have regressed or improved"""
  if not check.get('direction_unknown') or check.get('message'):
    return check
  if check['status'] == 'fail':
    return {**check, 'status': 'unknown', 'message': f"it moved more than the limit, and nothing says whether smaller values of {check['metric']} are better: declare it, {declare}"}
  add_note(check, "nothing says which way is better: it moved less than the limit")
  return check


def check_expected_batches(expected: list[str], tests: list[dict[str, Any]]) -> dict[str, Any]:
  """`expect_batches`: each must have at least one run, else the results aren't complete yet"""
  check: dict[str, Any] = {'kind': 'expect_batches', 'metric': None, 'limit': expected, 'message': ''}
  if tests and not knows_batches(tests):
    return {**check, 'status': 'unknown', 'message': upgrade_server(f"that {batches_text(expected)} have runs")}
  batches = {t.get('batch') for t in tests}
  missing = [pattern for pattern in expected if not any(matches(batch, [pattern]) for batch in batches)]
  check.update(new=len(expected) - len(missing), missing=missing)
  if missing:
    return {**check, 'status': 'unknown', 'message': f"no runs from {batches_text(missing)} yet"}
  return {**check, 'status': 'pass'}


def missing_tests_summary(data: dict[str, Any]) -> dict[str, Any] | None:
  """
  The tests of the reference that the commit didn't run. None when we can't tell: older servers, no reference, and runs that
  are still to come.
  """
  tests = data.get('reference_only')
  if tests is None or data.get('status') != 'complete':
    return None
  return {'count': len(tests), 'tests': named(tests, [*tests, *(data.get('tests') or [])])}


def new_tests_summary(data: dict[str, Any]) -> dict[str, Any] | None:
  """The runs that aren't the reference's tests (with_new_tests), nor matched with one: limits on changes don't see them. None when we can't tell"""
  if data.get('status') != 'complete':
    return None
  tests = [t for t in with_new_tests(data).get('tests') or [] if not t.get('reference_id') or 'new_test' in t]
  return {'count': len(tests), 'tests': named(tests, data.get('tests') or [])}


def check_missing_tests(limit: int, data: dict[str, Any]) -> dict[str, Any]:
  """`max_missing_tests`: how many of the reference's tests the commit may leave out"""
  tests = data.get('reference_only')
  check: dict[str, Any] = {'kind': 'max_missing_tests', 'metric': None, 'limit': limit, 'new': None, 'message': ''}
  if only_reference_missing(data):
    return {**check, 'status': 'unknown', 'message': NO_REFERENCE}
  if tests is None:
    return {**check, 'status': 'unknown', 'message': "QA-Board's server doesn't say which tests of the reference didn't run: upgrade it to check max_missing_tests"}
  if data.get('status') != 'complete':
    return {**check, 'status': 'unknown', 'message': "some runs may still be to come: we don't know yet which tests of the reference didn't run"}
  return {**check, 'new': len(tests), 'status': 'pass' if len(tests) <= limit else 'fail'}


def missed_by_reference_only(test: dict[str, Any]) -> list[dict[str, Any]]:
  """The targets of the reference that a run misses, for metrics whose target it meets in this commit"""
  own = {miss.get('metric') for miss in test.get('missed') or []}
  return [miss for miss in test.get('missed_by_reference') or [] if miss['metric'] not in own]


def check_missed_runs(limit: int, data: dict[str, Any], definitions: dict[str, Any], from_project: bool = False) -> dict[str, Any]:
  """
  `max_missed_runs`: the runs that worked and miss their targets. Failed runs are max_failed_runs' only.
  `from_project`: the owners' limit also counts those that miss the reference's targets: the commit can lower its own.
  """
  missed = ((data.get('commit') or {}).get('runs') or {}).get('missed')
  check: dict[str, Any] = {'kind': 'max_missed_runs', 'metric': None, 'limit': limit, 'new': missed,
                           'ref': ((data.get('reference') or {}).get('runs') or {}).get('missed'), 'message': ''}
  if missed is None:
    return {**check, 'status': 'unknown', 'message': "QA-Board's server doesn't say which runs miss their targets: upgrade it to check max_missed_runs"}
  tests = data.get('tests') or []
  valid = [t for t in tests if not t.get('is_failed')]
  not_returned = lambda t: [metric for metric in t.get('targets_not_returned') or [] if not is_new_test(t, metric)]
  if gone := [t for t in valid if not_returned(t)]:
    # they can't miss it: a result that got too bad to be measured, or that a commit hides
    metrics = list(dict.fromkeys(metric for t in gone for metric in not_returned(t)))
    add_note(check, f"{len(gone)} run{'s' if len(gone) > 1 else ''} can't miss the target of {names_text(metrics)}: {'their' if len(gone) > 1 else 'its'} reference run{'s return' if len(gone) > 1 else ' returns'} "
                    f"it, {'they don' if len(gone) > 1 else 'it doesn'}'t ({names_text([name_of_test(t, tests) for t in gone[:3]], len(gone))})")
  if from_project:
    # `missed` counts the runs with misses of their own
    by_reference = sum(1 for t in valid if not t.get('missed') and missed_by_reference_only(t))
    if by_reference:
      missed += by_reference
      check.update(new=missed, by_reference=by_reference)
  if missed <= limit:
    return {**check, 'status': 'pass'}
  missed_tests = []
  for test in valid:
    own, theirs = test.get('missed') or [], missed_by_reference_only(test) if from_project else []
    if own or theirs:
      reasons = [*([describe(own, definitions)] if own else []), *([f"by the reference's targets: {describe(theirs, definitions)}"] if theirs else [])]
      missed_tests.append({**named([test], tests)[0], 'missed': own, 'reason': ', '.join(reasons), **({'missed_by_reference': theirs} if theirs else {})})
  return {**check, 'status': 'fail', 'missed_tests': missed_tests[:MAX_LISTED]}


def check_bit_accuracy(data: dict[str, Any], required: bool | str, source: str | None) -> dict[str, Any]:
  """
  Whether the runs write the same files as their reference run. Files that only one of them has don't fail the check, they're
  noted: with `strict`, those that the reference's run has and ours doesn't do. New files never do: `qa check-bit-accuracy --strict`,
  that people run on their own changes, is stricter.
  """
  strict, counts, tests = required == 'strict', data.get('bit_accuracy') or {}, data.get('tests') or []
  if new_tests := [t for t in tests if 'new_test' in t]:
    # the server compared their files with another test's
    tests = [t for t in tests if 'new_test' not in t]
    of_new_tests = {'checked': lambda t: t.get('bit_accurate') is not None, 'mismatched': lambda t: t.get('bit_accurate') is False, 'unavailable': lambda t: t.get('bit_accurate') is None,
                    'missing_files': lambda t: t.get('bit_accuracy_missing'), 'added_files': lambda t: t.get('bit_accuracy_added')}
    counts = {key: value - sum(1 for t in new_tests if of_new_tests[key](t)) if key in of_new_tests else value for key, value in counts.items()}
  check: dict[str, Any] = {'kind': 'require_bit_accuracy', 'metric': None, 'limit': None, **{k: v for k, v in counts.items() if k != 'checked_files'}, 'message': '',
                           **({'strict': True} if strict else {}), **({'source': source} if source else {})}
  if only_reference_missing(data):
    return {**check, 'status': 'unknown', 'message': NO_REFERENCE}
  missing = [t for t in tests if t.get('bit_accuracy_missing')]
  # (false too when none of the reference's files is left)
  differ = [t for t in tests if t.get('bit_accurate') is False or (strict and t.get('bit_accuracy_missing'))]
  if differ:
    def files(test: dict[str, Any]) -> list[str]:
      changed, gone = test.get('bit_accuracy_mismatch') or [], [f"{name} (missing)" for name in test.get('bit_accuracy_missing') or []]
      return [*changed, *gone] if strict or not changed else changed
    check.update(status='fail', differing=len(differ), differing_tests=named(differ, tests, files=files))
  elif counts.get('mismatched'):
    # a server that doesn't say which
    check['status'] = 'fail'
  elif counts.get('unavailable') or not counts:
    check.update(status='unknown', message="some runs have no manifest.outputs.json to compare, or it has no hashes for some files (e.g. the run was killed)")
  elif not counts.get('checked'):
    # e.g. every input was renamed: nothing differs, as nothing was compared
    check.update(status='unknown', message="no test in common with the reference")
  elif strict and 'missing_files' not in counts:
    check.update(status='unknown', message=upgrade_server_short("some files are missing"))
  else:
    check['status'] = 'pass'

  def runs_text(only: list[dict[str, Any]], key: str) -> str:
    # the server gives 20 files at most, and one is enough to know what it's about
    names = [f"{name_of_test(t, tests)}: {t[key][0]}{f' and {len(t[key]) - 1} more' if len(t[key]) > 1 else ''}" for t in only[:MAX_WORST]]
    return f"{', '.join(names)}{f', and {len(only) - MAX_WORST} more runs' if len(only) > MAX_WORST else ''}"
  runs = lambda only, one, several: f"1 run {one}" if len(only) == 1 else f"{len(only)} runs {several}"
  if not strict and (unseen := [t for t in missing if t not in differ]):
    add_note(check, f"{runs(unseen, 'does', 'do')}n't write files that {'its' if len(unseen) == 1 else 'their'} reference run has ({runs_text(unseen, 'bit_accuracy_missing')}). "
                    "`require_bit_accuracy: strict` fails for them")
  if added := [t for t in tests if t.get('bit_accuracy_added')]:
    add_note(check, f"{runs(added, 'writes', 'write')} files that {'its' if len(added) == 1 else 'their'} reference run doesn't have ({runs_text(added, 'bit_accuracy_added')})")
  return check


def evaluate_batch(data: dict[str, Any], gate: GateConfig, local_metrics: dict[str, Any], changes: list[dict[str, Any]] | None = None,
                   label: str | None = None, definition_changes: list[dict[str, Any]] | None = None,
                   references: Mapping[str, Comparison] | None = None) -> dict[str, Any]:
  """
  The checks of one label's results, and their verdict: pass, fail or undecidable.
  `changes`: how our rules differ from the reference's (rules_changes), None when we can't tell.
  `definition_changes`: the metrics whose direction or target isn't the reference's (direction_changes, target_changes),
  known even when `changes` isn't.
  `label`: the label as the gate was asked to check it. Rules for other labels are left out.
  `references`: the comparisons with the references that some rules have of their own, by name.
  """
  data = with_new_tests(without_diverged_values(data))
  names = names_of_label(label, (data.get('commit') or {}).get('batch'))
  def checks_of(rules: list[Rule], from_project: bool = False) -> list[dict[str, Any]]:
    checks = []
    for rule in rules:
      if not rule.applies_to(names):
        continue
      compared = data
      if rule.reference is not None and rule.reference != gate.reference:
        comparison = (references or {}).get(rule.reference)
        problem = reference_problem(rule.reference, comparison)
        if problem or comparison is None or comparison[0] is None:
          checks.append({**new_check(rule, data), 'status': 'unknown', 'message': problem})
          continue
        compared = with_new_tests(without_diverged_values(comparison[0]))
        if from_project:
          compared = with_known_definitions(compared, data)
      checks += check_rules(rule, compared, local_metrics, from_project)
    return checks
  checks = checks_of(gate.rules)
  # the project's rules, set by its owners in the web app: checked like ours, whatever ours say
  if gate.project:
    checks += [{**check, 'source': 'project'} for check in checks_of(gate.project.rules, from_project=True)]
  expected, only_project = gate.expected_batches(names)
  if expected:
    checks.append({**check_expected_batches(expected, data.get('tests') or []), **({'source': 'project'} if only_project else {})})
  runs = (data.get('commit') or {}).get('runs') or {}
  max_failed_runs, max_failed_runs_source = gate.failed_runs_limit
  if max_failed_runs is not None:
    failed = runs.get('failed', 0)
    checks.append({
      'kind': 'max_failed_runs', 'metric': None, 'limit': max_failed_runs, 'new': failed,
      'ref': ((data.get('reference') or {}).get('runs') or {}).get('failed'),
      'status': 'pass' if failed <= max_failed_runs else 'fail', 'message': '',
      **({'source': max_failed_runs_source} if max_failed_runs_source else {}),
      **({'failed_tests': named([t for t in data.get('tests') or [] if t.get('is_failed')], data.get('tests') or [])} if failed > max_failed_runs else {}),
    })
  max_missing_tests, max_missing_tests_source = gate.missing_tests_limit
  if max_missing_tests is not None:
    checks.append({**check_missing_tests(max_missing_tests, data), **({'source': max_missing_tests_source} if max_missing_tests_source else {})})
  max_missed_runs, max_missed_runs_source = gate.missed_runs_limit
  definitions = {**local_metrics, **(data.get('metrics') or {})}
  if max_missed_runs is not None and not max_missed_runs_source:
    checks.append(check_missed_runs(max_missed_runs, data, definitions))
  if gate.project and gate.project.max_missed_runs is not None:
    check = check_missed_runs(gate.project.max_missed_runs, data, definitions, from_project=True)
    # when ours is stricter, the project's only says more if it counts more runs
    if max_missed_runs_source or check.get('by_reference'):
      checks.append({**check, 'source': 'project'})
  if gate.on_looser_rules == 'fail':
    # the project doesn't let a commit loosen its own rules: its owners change the reference's
    looser = [change['text'] for change in [*(changes or []), *(definition_changes or [])] if change.get('looser')]
    check: dict[str, Any] = {'kind': 'rules', 'metric': None, 'limit': None, 'looser': looser, 'source': 'project', 'message': ''}
    if changes is None and not looser:
      check.update(status='unknown', message="QA-Board doesn't have the reference's qaboard.yaml to compare the rules with")
    else:
      check['status'] = 'fail' if looser else 'pass'
    checks.append(check)
  if gate.needs_bit_accuracy:
    checks.append(check_bit_accuracy(data, *gate.bit_accuracy))

  is_done = data.get('status') == 'complete' or only_reference_missing(data)
  return {'verdict': verdict_of(checks) if is_done else 'undecidable', 'checks': checks}


def verdict_of(checks: list[dict[str, Any]]) -> str:
  """The verdict of a label's checks, once all its runs are there"""
  if any(c['status'] == 'fail' for c in checks):
    return 'fail'
  # a rule that only warns doesn't block when it can't be checked either
  if any(c['status'] == 'unknown' and c.get('on_fail') != 'warn' for c in checks):
    return 'undecidable'
  return 'pass'


# How many runs we name when we list them
MAX_LISTED = 10
# ...and when a limit on all of them is broken, which to open first
MAX_WORST = 3


def reruns_summary(data: dict[str, Any]) -> dict[str, Any] | None:
  """
  The runs of the batch that were done again, as the server knows them (older servers don't say). It doesn't change
  the verdict: it's for whoever reads it, e.g. when runs only passed after a failed attempt.
  """
  counts = (data.get('commit') or {}).get('reruns') or {}
  if not counts.get('runs'):
    return None
  tests = data.get('tests') or []
  done_again = [t for t in tests if t.get('attempts')]
  # those that ended well after an attempt that didn't come first
  done_again.sort(key=lambda t: (bool(t.get('is_failed')), 'failed' not in t['attempts'].get('previous', []), 'unfinished' not in t['attempts'].get('previous', [])))
  return {
    'runs': counts['runs'],
    'after_failure': counts.get('after_failure', 0),
    'after_unfinished': counts.get('after_unfinished', 0),
    'tests': [{'test': name_of_test(t, tests), 'is_failed': bool(t.get('is_failed')), **t['attempts']} for t in done_again[:MAX_LISTED]],
  }


def same_limit(old: Rule, new: Rule) -> bool:
  # Limits can be tiny, like 1e-11
  return math.isclose(old.limit, new.limit, rel_tol=EPSILON) and old.unit == new.unit


def limit_looser(old: Rule, new: Rule) -> bool:
  # from 5% to 1 dB: we can't tell, reviewers should look
  if old.unit != new.unit:
    return True
  # a floor is looser when it goes down, the other limits when they go up
  return not same_limit(old, new) and (new.limit < old.limit if new.kind in FLOOR_KINDS else new.limit > old.limit)


def allowed_looser(old: Rule, new: Rule) -> bool:
  before, now = old.allowed_tests or 0, new.allowed_tests or 0
  if isinstance(before, str) != isinstance(now, str):
    # 2 tests, then 5% of them: it depends on how many there are. Unless it was, or is, none
    return new.allowed_count(10**9) > 0
  return new.allowed_count(10**9) > old.allowed_count(10**9)


def settings_changes(old: Rule, new: Rule) -> tuple[list[str], bool]:
  """How a rule that checks the same thing changed, and whether it's looser"""
  texts, looser = [], False
  if not same_limit(old, new):
    texts.append(f"{rule_limit(old)} → {rule_limit(new)}")
    looser |= limit_looser(old, new)
  if (old.allowed_tests or 0) != (new.allowed_tests or 0):
    texts.append(f"tests allowed over the limit: {old.allowed_tests or 0} → {new.allowed_tests or 0}")
    looser |= allowed_looser(old, new)
  if old.missing_values != new.missing_values:
    texts.append(f"missing values: {old.missing_values} → {new.missing_values}")
    looser |= new.missing_values == 'ignore'
  if old.on_fail != new.on_fail:
    texts.append(f"on fail: {old.on_fail} → {new.on_fail}")
    looser |= new.on_fail == 'warn'
  return texts, looser


def match_rules(old_rules: list[Rule], new_rules: list[Rule]) -> tuple[list[Rule], list[tuple[Rule, Rule]], list[Rule]]:
  """
  Which rule became which: (removed, [(before, now)], added). A file can have several on the same thing, e.g. one that warns at
  1% and one that fails at 5%: those that didn't change go together first, then those that do the same when they're broken.
  """
  removed, added = list(old_rules), list(new_rules)
  pairs: list[tuple[Rule, Rule]] = []
  same_thing = lambda old, new: old.identity == new.identity
  for alike in (lambda old, new: same_thing(old, new) and not settings_changes(old, new)[0],
                lambda old, new: same_thing(old, new) and old.on_fail == new.on_fail,
                same_thing):
    for old in list(removed):
      new = next((new for new in added if alike(old, new)), None)
      if new is not None:
        pairs.append((old, new))
        removed.remove(old)
        added.remove(new)
  return removed, pairs, added


def now_in_a_pattern(old: Rule, new_rules: list[Rule]) -> Rule | None:
  """The rule on a pattern that checks what a removed rule did, as strictly: `psnr` became `psnr_*`"""
  return next((new for new in new_rules if is_pattern(new.metric) and matches(old.metric, [new.metric])
               and replace(new, metric=old.metric).identity == old.identity and not settings_changes(old, new)[1]), None)


def branch_name(name: str) -> str:
  return name.removeprefix('refs/heads/').removeprefix('origin/')


def chosen_reference(data: dict[str, Any], gate: GateConfig) -> str | None:
  """
  What the commit's qaboard.yaml says to compare with, when it isn't the project's reference branch. Nor what the CI's job says
  (`qa gate --reference`), that the commit doesn't choose. None when we can't tell: older servers.
  """
  written, project_branch = gate.yaml_reference or gate.yaml_reference_branch, (data.get('reference') or {}).get('project_reference_branch')
  if not written or not project_branch or gate.reference != written or branch_name(written) == branch_name(str(project_branch)):
    return None
  return branch_name(written)


def own_branch(data: dict[str, Any]) -> dict[str, str] | None:
  """
  {branch, reference_branch} when the commit is compared with earlier ones of its own branch, which isn't the project's reference
  branch. rules_changes says when a commit starts to, not for the next ones, whose reference does the same. Develop branches do it on
  purpose, but each commit can be a little worse than the one before. None when we can't tell: older servers.
  """
  branch, reference = (data.get('commit') or {}).get('branch'), data.get('reference') or {}
  project_branch, requested = reference.get('project_reference_branch'), reference.get('requested')
  if not branch or not project_branch or not requested or reference.get('type') != 'branch':
    return None
  branch, project_branch = branch_name(str(branch)), branch_name(str(project_branch))
  if branch != branch_name(str(requested)) or branch == project_branch:
    return None
  return {'branch': branch, 'reference_branch': project_branch}


def reference_change(before: GateConfig, gate: GateConfig, branches: Mapping[str, Any]) -> tuple[str, str] | None:
  """
  What the commit is compared with, before and now, when its qaboard.yaml changes it: `gate.reference`, else
  `project.reference_branch`, else the repository's default branch. `before`: the gate at the reference.
  `branches`: what the server knows (backend/api/compare.py, reference_branches): None, or missing, is unknown.
  No change is reported without being sure: e.g. writing down the branch that was used anyway, or a CI's clone that doesn't say
  which branch is the default one.
  """
  ours, theirs, project = gate.yaml_reference_branch, branches.get('reference_branch'), branches.get('project_reference_branch')
  # what applies when nothing is written. Without `project.reference_branch`, `default_reference` is what git says
  defaults = [name for name in (branches.get('default_branch'), gate.default_reference if ours is None else None) if name]
  written_before, written = before.yaml_reference or theirs, gate.yaml_reference or ours
  # (the project's is the latest the server knows: before, never now)
  was = [written_before] if written_before else [name for name in (*defaults, project) if name] or [ours or 'main']
  now = [written] if written else defaults or ['main']
  if (written or written_before) and not {branch_name(name) for name in was} & {branch_name(name) for name in now}:
    return was[0], now[0]
  # A commit that points at its own branch is compared with a qaboard.yaml that says the same
  if ours and project and not gate.yaml_reference and not before.yaml_reference and branch_name(ours) != branch_name(project):
    return project, ours
  return None


def rules_changes(gate: GateConfig, reference_gate: dict[str, Any] | None, branches: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
  """
  How the gate's rules differ from those of the reference's qaboard.yaml: [{'text', 'looser'}].
  Loosening a rule is a legitimate change, and the cheapest way to turn a red gate green: reviewers should see it.
  [] when the server doesn't have the reference's configuration, or can't be read as rules: see reference_rules_known.
  `branches`: the comparison's `reference`, that says which branches are the project's (reference_change).
  """
  if not reference_rules_known(reference_gate):
    return []
  assert isinstance(reference_gate, dict)
  before = parse_config({'gate': {k: v for k, v in reference_gate.items() if k in GATE_KEYS}})
  # Which runs a rule checks is part of what it is: the same metric and limit for `qa batch perf` is another rule
  removed, same, added = match_rules(before.rules, gate.rules)
  # ...but a rule whose scope or reference changed, and nothing else like it did, reads better as one change
  def unscoped(rule: Rule) -> tuple[str, str, str | None]:
    return (rule.metric, rule.kind, rule.aggregate)
  rescoped: list[tuple[Rule, Rule]] = []
  for old in list(removed):
    same_old = [r for r in removed if unscoped(r) == unscoped(old)]
    same_new = [r for r in added if unscoped(r) == unscoped(old)]
    if len(same_old) == 1 and len(same_new) == 1:
      rescoped.append((old, same_new[0]))
      removed.remove(old)
      added.remove(same_new[0])

  changes: list[dict[str, Any]] = []
  # A gate that starts has nothing to loosen
  # (nor does it have a reference to change, but the project's rules did)
  compared_before = bool(reference_gate) or (branches is not None and not gate.yaml_reference)
  if moved := reference_change(before, gate, branches or {}) if compared_before else None:
    # A worse commit is easy to beat: reviewers should look
    changes.append({'text': f"compared with: {moved[0]} → {moved[1]}", 'looser': True})
  if reference_gate:
    old_labels, new_labels = [list(dict.fromkeys(section_label(label) for label in labels)) for labels in (before.yaml_labels, gate.yaml_labels)]
    if set(old_labels) != set(new_labels):
      changes.append({'text': f"labels checked: {', '.join(old_labels)} → {', '.join(new_labels)}", 'looser': not set(old_labels) <= set(new_labels)})
  for rule in removed:
    pattern = now_in_a_pattern(rule, added)
    if pattern is not None:
      changes.append({'text': f"{rule_label(rule)}: now checked by the rule on {pattern.metric}", 'looser': False})
    else:
      changes.append({'text': f"{rule_label(rule)}: removed (was {rule_settings(rule)})", 'looser': True})
  # in the order of our file
  for old, rule in sorted(same, key=lambda pair: next(i for i, r in enumerate(gate.rules) if r is pair[1])):
    texts, looser = settings_changes(old, rule)
    if texts:
      changes.append({'text': f"{rule_label(rule)}: {', '.join(texts)}", 'looser': looser})
  for old, rule in rescoped:
    # checking fewer runs, labels or inputs is looser, checking more isn't
    def narrower(old_scope: list[str] | None, new_scope: list[str] | None) -> bool:
      return new_scope is not None and (old_scope is None or not set(old_scope) <= set(new_scope))
    texts, looser = settings_changes(old, rule)
    if scope_text(old) != scope_text(rule):
      texts.insert(0, f"{scope_text(old)} → {scope_text(rule)}")
    if old.reference != rule.reference:
      texts.append(f"compared with: {old.reference or 'the reference of the gate'} → {rule.reference or 'the reference of the gate'}")
    changes.append({'text': f"{rule_label(rule, with_scope=False)}: {', '.join(texts)}",
                    'looser': looser or any(narrower(getattr(old, scope), getattr(rule, scope)) for scope in RULE_SCOPES)})
  for rule in added:
    changes.append({'text': f"{rule_label(rule)}: new ({rule_settings(rule)})", 'looser': False})
  for label in dict.fromkeys([*before.expect_batches, *gate.expect_batches]):
    old_batches, new_batches = before.expect_batches.get(label, []), gate.expect_batches.get(label, [])
    if old_batches != new_batches:
      where = '' if label == '*' else f" (label {label})"
      show = lambda batches: ', '.join(batches) or 'none'
      changes.append({'text': f"batches the gate waits for{where}: {show(old_batches)} → {show(new_batches)}",
                      'looser': not set(old_batches) <= set(new_batches)})
  for what, old_limit, new_limit in (('failed runs allowed', before.max_failed_runs, gate.max_failed_runs),
                                     ('tests of the reference that may not run', before.max_missing_tests, gate.max_missing_tests),
                                     ('runs that may miss their targets', before.max_missed_runs, gate.max_missed_runs)):
    if old_limit != new_limit:
      show = lambda value: 'any number' if value is None else str(value)
      changes.append({'text': f"{what}: {show(old_limit)} → {show(new_limit)}",
                      'looser': new_limit is None or (old_limit is not None and new_limit > old_limit)})
  if before.require_bit_accuracy != gate.require_bit_accuracy:
    show = lambda value: {True: 'yes', False: 'no'}.get(value, str(value))
    changes.append({'text': f"bit accuracy required: {show(before.require_bit_accuracy)} → {show(gate.require_bit_accuracy)}",
                    'looser': BIT_ACCURACY.index(gate.require_bit_accuracy) < BIT_ACCURACY.index(before.require_bit_accuracy)})
  could, can = before.accept or ACCEPT[0], gate.accept or ACCEPT[0]
  if could != can:
    words = {'write': 'people who can write', 'others': "people who can write, but not the pull request's author", 'never': 'nobody'}
    changes.append({'text': f"who may accept a regression: {words[could]} → {words[can]}", 'looser': ACCEPT.index(can) < ACCEPT.index(could)})
  return changes


def reference_rules_known(reference_gate: dict[str, Any] | None) -> bool:
  """Whether the server gave the gate of the reference's qaboard.yaml, in a form we can read"""
  if not isinstance(reference_gate, dict):
    return False
  try:
    parse_config({'gate': {k: v for k, v in reference_gate.items() if k in GATE_KEYS}})
  except GateConfigError:
    return False
  return True


def overall_verdict(verdicts: list[str]) -> str:
  if 'fail' in verdicts:
    return 'fail'
  if 'undecidable' in verdicts or not verdicts:
    return 'undecidable'
  return 'pass'


def run_total(data: dict[str, Any] | None, side: str) -> int:
  """How many runs the comparison found on a side: `commit` or `reference`"""
  return int((((data or {}).get(side) or {}).get('runs') or {}).get('total') or 0)
