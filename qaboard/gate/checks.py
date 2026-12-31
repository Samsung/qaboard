"""
Checks the quality gate's rules on the numbers of GET /api/v1/commit/<sha>/compare (backend/backend/compare.py), and says how
the rules differ from the reference's. Each rule gives a check, a dict that gate/report.py shows and `qa gate --json` prints.
See gate/command.py for the command.
"""
import json
import math
import statistics
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from difflib import get_close_matches
from typing import Any

from .config import (
  ACCEPT, BIT_ACCURACY, CHANGE_KINDS, EPSILON, FLOOR_KINDS, GATE_KEYS, PER_TEST_KINDS, RULE_SCOPES, GateConfig, GateConfigError, Rule, batches_text,
  is_pattern, matches, names_of_label, parse_config, parse_percentile, runs_text, section_label
)
from .report import format_percent, format_value, names_text, rule_label, rule_limit, rule_settings, runs_that, scope_text
from ..matching import is_comparable, settings_key, with_area
from ..metric_directions import guessed_direction
from ..run_annotations import NOT_COMPARED, kind_of_change
from ..targets import describe
from ..tolerance import in_own_unit, within_tolerance
from ..words import plural

# The server's comparison, one of its `tests` (a run of the commit and its reference run), what we say of a rule, and
# {'text', 'looser'}: how the gate differs from the reference's
Data = dict[str, Any]
Test = dict[str, Any]
Check = dict[str, Any]
Change = dict[str, Any]


# ---------------------------------------------------------------------------- the server's answer

def knows_batches(tests: list[Test]) -> bool:
  """Whether the server says which batch each run comes from (`tests[].batch`, servers from November 2026)"""
  return any('batch' in test for test in tests)


def knows_lost_values(data: Data) -> bool:
  """Whether the server says which values and tests of the reference are gone (`tests[].lost_metrics`, `reference_only`)"""
  return data.get('reference_only') is not None or any('lost_metrics' in test for test in data.get('tests') or [])


def info_of(data: Data, metric: str) -> dict[str, Any]:
  """A metric's definition and its numbers over all the runs"""
  return (data.get('metrics') or {}).get(metric) or {}


def run_counts(data: Data | None, side: str) -> dict[str, Any]:
  """How many runs the comparison found on a side, `commit` or `reference`: {total, valid, failed, missed, pending}"""
  return ((data or {}).get(side) or {}).get('runs') or {}


def run_total(data: Data | None, side: str) -> int:
  return int(run_counts(data, side).get('total') or 0)


def mismatch_of(test: Test) -> dict[str, Any]:
  """How a run's reference run differs from it: {configurations, platform, test_input_path...: the reference run's}"""
  return {key: value for key, value in (test.get('reference_mismatch') or {}).items() if value is not None}


def upgrade_server(unsaid: str, what: str) -> str:
  return f"QA-Board's server doesn't say {unsaid}: upgrade it to check {what}"


def server_too_old(what: str) -> str:
  return f"QA-Board's server is too old to say if {what}, upgrade it"


# Servers from before `tests[].batch` (knows_batches)
RUNS_BATCHES = 'which batch each run comes from'


# ---------------------------------------------------------------------------- metrics' definitions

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


# What the project's rules do of a commit's changes in metrics' definitions
KEPT = ", project rules keep the reference's"


def reference_direction(server_info: dict[str, Any] | None) -> bool | None:
  """smaller_is_better as the reference declares it. None if it doesn't, or if the server is too old to say"""
  value = (server_info or {}).get('reference_smaller_is_better')
  return None if value is None else bool(value)


def as_the_project_sees(data: Data, gate_data: Data) -> Data:
  """
  The comparison for the project's rules: a commit can't say that worse is better, or that `1 dB` is another value. They keep the
  reference's definitions. When a rule has its own reference, e.g. an old release, that doesn't declare a metric, those of the
  gate's reference (`gate_data`): else it would be the commit's.
  """
  def seen(metric: str, info: dict[str, Any]) -> dict[str, Any]:
    known = {key: next((i[key] for i in (info, info_of(gate_data, metric)) if i.get(key) is not None), None)
             for key in ('reference_smaller_is_better', 'reference_unit')}
    direction = known['reference_smaller_is_better']
    better = {'declared': True, 'smaller_is_better': direction} if direction is not None else {}
    return {**info, **known, **better, 'limits_unit': known['reference_unit']}
  return {**data, 'metrics': {metric: seen(metric, info) for metric, info in (data.get('metrics') or {}).items()}}


def plain_limits_warning(gate: GateConfig, data: Data, definitions: dict[str, Any]) -> str | None:
  """
  Plain numbers used to be fractions, 0.05 for 5%, except for metrics with `change: absolute`. Limits that people may
  have written then don't mean the same now: we say it, for those below 1. To remove, see docs/todo/cli-sdk.md
  """
  def changes_in_its_unit(rule: Rule) -> bool:
    sources = [source for r in expand_rule(rule, data) for source in (info_of(data, r.metric), definitions.get(r.metric))]
    return any((source or {}).get('change') == 'absolute' for source in sources)
  rules = [r for r in gate.all_rules if r.needs_reference and not r.unit and 0 < r.limit < 1 and not changes_in_its_unit(r)]
  if not rules:
    return None
  examples = ', '.join(dict.fromkeys(f"{r.metric}, {r.kind}: {r.limit:g}" for r in rules))
  return (f"gate: plain numbers are now in the metric's unit, they were fractions before ({examples}). "
          f"If you meant a percentage, write it: {rules[0].kind}: {format_percent(rules[0].limit)}")


def is_absolute(rule: Rule) -> bool:
  """Whether the rule limits the change in the metric's unit, `1 dB` or 0.05, rather than relative to the reference: `5%`"""
  return rule.unit != '%'


def absolute_limit(rule: Rule, info: dict[str, Any]) -> float:
  """
  The limit as runs return the metric: plain numbers are, like `min`, numbers with a unit are as QA-Board shows them. `limits_unit`: the
  reference's unit, for the project's rules (as_the_project_sees)
  """
  limit = in_own_unit(rule.limit, rule.unit, info['limits_unit']) if info.get('limits_unit') else None
  if limit is None:
    limit = in_own_unit(rule.limit, rule.unit, info)
  if limit is None:
    unit = (info.get('suffix') or '').strip()
    expected = f"its unit is {'pts' if unit == '%' else unit}" if unit else 'it has no unit: declare its `suffix`'
    raise GateConfigError(f"gate: {rule.kind}: {rule.limit:g} {rule.unit} for {rule.metric}, but {expected}")
  return limit


# ---------------------------------------------------------------------------- the runs' values

def relative_change(new: float, ref: float) -> float | None:
  """(new - ref) / |ref|, like the server's for medians. None for a reference of 0 with a change"""
  if ref == 0:
    return 0.0 if new == ref else None
  return (new - ref) / abs(ref)


AGGREGATE_FUNCTIONS: dict[str, Callable[[list[float]], float]] = {
  'median': statistics.median, 'mean': lambda values: sum(values) / len(values), 'sum': math.fsum, 'min': min, 'max': max,
  'geomean': lambda values: math.exp(statistics.fmean(math.log(value) for value in values)),
}


def aggregate_of(values: list[float], how: str) -> float | None:
  """None when it can't be computed: the geometric mean of values that aren't all above 0"""
  if how == 'geomean' and min(values) <= 0:
    return None
  percentile = parse_percentile(how)
  if percentile is None:
    return AGGREGATE_FUNCTIONS[how](values)
  # between the two closest values, like numpy.percentile's default
  ordered = sorted(values)
  position = (len(ordered) - 1) * percentile / 100
  low, high = ordered[math.floor(position)], ordered[math.ceil(position)]
  return low + (high - low) * (position - math.floor(position))


def counts_failed_runs(data: Data, rule: Rule | None = None) -> bool:
  """
  Whether the numbers over all the runs count those that failed, with what they returned before: when the project's owners
  ask for it, and with servers from before August 2027, whose medians always do.
  `rule`: those on each test always check them, what they returned can already be too bad.
  """
  return data.get('count_failed_runs') is not False or (rule is not None and rule.kind in PER_TEST_KINDS)


def value_of(test: Test, metric: str, side: str = 'new') -> float | None:
  """What a run returned for a metric, or what its reference run did: `ref`"""
  cell = (test.get('metrics') or {}).get(metric)
  return cell.get(side) if cell else None


def without_ref(test: Test, metric: str) -> Test:
  """The run, when its reference run's value isn't one to compare with"""
  return {**test, 'metrics': {metric: {'new': value_of(test, metric), 'ref': None}}}


def counted_tests(tests: list[Test], metric: str, data: Data) -> list[Test]:
  """The tests whose value counts in the rules on all the runs: without failed runs, nor the values of failed reference runs"""
  if counts_failed_runs(data):
    return tests
  return [without_ref(test, metric) if test.get('reference_is_failed') else test for test in tests if not test.get('is_failed')]


def with_names(tests: list[Test], among: list[Test] | None = None) -> list[Test]:
  """The runs with their `name`, for people: the input's, and the settings when several runs have it, in `tests` or else `among` those"""
  def input_name(test: Test) -> str:
    return with_area(str(test.get('label') or test.get('test_input_path') or ''), test)
  same_input = Counter(input_name(test) for test in (tests if among is None else among))
  def name_of(test: Test) -> str:
    name = input_name(test) or str(test.get('id'))
    if same_input[input_name(test)] < 2:
      return name
    configurations = [c if isinstance(c, str) else json.dumps(c) for c in test.get('configurations') or []]
    return f"{name} ({', '.join([str(test.get('platform')), *configurations])})"
  return [{**test, 'name': name_of(test)} for test in tests]


def as_checked(data: Data) -> Data:
  """The comparison as the checks need it: its runs have names, and we know which are new tests"""
  return with_new_tests({**data, 'tests': with_names(data.get('tests') or [])})


def is_same_test(test: Test) -> bool:
  """Whether the reference run a run is matched with is the same test: the same input and platform, and the same settings"""
  def same_settings(key: str, value: Any) -> bool:
    # what viewers read in configurations isn't a setting
    return key in ('configurations', 'extra_parameters') and settings_key(value) == settings_key(test.get(key))
  return test.get('reference_id') is not None and all(same_settings(key, value) for key, value in mismatch_of(test).items())


def with_new_tests(data: Data) -> Data:
  """
  Marks the runs that are new tests, though the server matches them with the closest run of the reference: another run of the commit
  is the same test as that one. Comparing a new configuration with an old one says nothing of what the commit changed.

  It must not be a way out of the gate: a run that's worse, under another name. So on that input, every test of the reference has its
  own run, that worked. Else the run may be one of them, renamed, and it's compared like before.
  `new_test`: the metrics for which it still is, as those runs lost them. See as_compared.
  """
  tests, not_run = data['tests'], data.get('reference_only')
  if not_run is None:
    # an older server doesn't say which tests are missing
    return data
  own_runs = [test for test in tests if is_same_test(test) and not test.get('is_failed')]
  ran = {test['reference_id'] for test in own_runs}
  def reference_input(test: Test) -> str | None:
    return mismatch_of(test).get('test_input_path') or test.get('test_input_path')
  # by path, whatever the database: a test can move to another one
  maybe_renamed = {test.get('test_input_path') for test in not_run}
  maybe_renamed |= {reference_input(test) for test in tests if test.get('reference_id') is not None and test['reference_id'] not in ran}
  lost: dict[str | None, set[str]] = {}
  for test in own_runs:
    lost.setdefault(test.get('test_input_path'), set()).update(test.get('lost_metrics') or {})
  def is_new(test: Test) -> bool:
    if test.get('reference_id') not in ran or is_same_test(test):
      return False
    # matched by the input's metadata.id: it can be any input with this id that was renamed
    return reference_input(test) not in maybe_renamed if reference_input(test) == test.get('test_input_path') else not maybe_renamed
  return {**data, 'tests': [{**test, 'new_test': lost.get(reference_input(test), set())} if is_new(test) else test for test in tests]}


def is_new_test(test: Test, metric: str) -> bool:
  return 'new_test' in test and metric not in test['new_test']


def as_compared(tests: list[Test], metric: str) -> list[Test]:
  """
  The runs as the rules on a metric see them, with only what is a result to compare:
  - when a run's series ends NaN or infinite, its metric is the last finite value, that isn't its result. The server says which
    (`not_finite`, `reference_not_finite`: {metric: since which step})
  - new tests have no reference run
  - runs whose annotations people changed since the reference's, or redrew, didn't measure the same thing (is_comparable). They still count in limits on
    the values themselves
  """
  def seen(test: Test) -> Test:
    if not is_comparable(test):
      # nor what they lost: without anything left to find, there's no recall
      test = {**without_ref(test, metric), 'lost_metrics': None}
    if not (test.get('not_finite') or test.get('reference_not_finite') or 'new_test' in test):
      return test
    if metric in (test.get('not_finite') or {}):
      test = {**test, 'metrics': {}}
    elif metric in (test.get('reference_not_finite') or {}):
      test = without_ref(test, metric)
    if is_new_test(test, metric):
      of_the_reference = ('lost_metrics', 'reference_id', 'reference_mismatch', 'reference_is_failed')
      test = {**without_ref(test, metric), **dict.fromkeys(of_the_reference)}
    return test
  return [seen(test) for test in tests]


def by_kind_of_change(tests: list[Test]) -> list[tuple[str, list[Test]]]:
  """The runs that aren't comparable, by why (NOT_COMPARED)"""
  kinds = [kind_of_change(t.get('annotations_changed')) for t in tests]
  return [(kind, [t for t, its in zip(tests, kinds, strict=True) if its == kind]) for kind in NOT_COMPARED if kind in kinds]


def note_other_annotations(check: Check, tests: list[Test], what: str) -> None:
  """For what counts whatever the annotations: that they, and not the commit, can be why. `what`: "can miss their targets for that"..."""
  for kind, some in by_kind_of_change([t for t in tests if not is_comparable(t)]):
    one, several, _ = NOT_COMPARED[kind]
    add_note(check, f"{plural(len(some), 'run')} may {what} because {one if len(some) == 1 else several}, not because of the code: {first_names(some)}")


def diverged_tests(rule: Rule, tests: list[Test]) -> list[Test]:
  """The runs that worked and whose metric ended NaN or infinite, whatever their reference run has"""
  return [t for t in tests if not t.get('is_failed') and rule.metric in (t.get('not_finite') or {})]


def ended_not_finite(rule: Rule, diverged: list[Test]) -> str:
  return f"{rule.metric} ended NaN or infinite in {plural(len(diverged), 'run')}: {first_names(diverged)}"


def lost_tests(rule: Rule, tests: list[Test], data: Data) -> tuple[list[Test], int]:
  """
  The runs that worked and have no number for the metric (not returned, NaN, infinite), while their reference run has one: a
  result that got too bad to be measured, or that a commit hides. And how many may be, when the server is too old to say.
  """
  worked = [t for t in tests if not t.get('is_failed') and (counts_failed_runs(data, rule) or not t.get('reference_is_failed'))]
  if knows_lost_values(data):
    return [t for t in worked if rule.metric in (t.get('lost_metrics') or {})], 0
  without = [t for t in worked if t.get('reference_id') and value_of(t, rule.metric) is None]
  count = (info_of(data, rule.metric).get('ref') or {}).get('count') or 0
  runs = run_counts(data, 'reference')
  if count and count >= (runs.get('valid') or 0) + ((runs.get('failed') or 0) if counts_failed_runs(data) else 0):
    # every run of the reference has the metric: those too
    return without, 0
  seen = {t.get('reference_id') for t in data['tests'] if value_of(t, rule.metric, 'ref') is not None}
  return [], min(len(without), max(0, count - len(seen)))


def compared_with_others(pairs: list[Test]) -> str:
  """
  What to say of the pairs that aren't the same test: `3 of 40 runs are compared with other settings`. A commit that changes its
  configurations is compared with the old ones
  """
  counts = {'other settings': 0, 'an input of another name': 0, 'the input of another database': 0}
  for test in pairs:
    mismatch = mismatch_of(test)
    if any(key in mismatch for key in ('configurations', 'extra_parameters', 'platform')):
      counts['other settings'] += 1
    elif 'test_input_path' in mismatch:
      # the server compares the database and the path: the same path is in another database
      same_path = mismatch['test_input_path'] == test.get('test_input_path')
      counts['the input of another database' if same_path else 'an input of another name'] += 1
  differ = [(count, what) for what, count in counts.items() if count]
  if not differ:
    return ''
  (first, what), *others = differ
  text = f"{first} of {len(pairs)} runs {'are' if first > 1 else 'is'} compared with {what}"
  return text + ''.join(f", {count} with {what}" for count, what in others)


# ---------------------------------------------------------------------------- what we say of runs

# How many runs we name when we list them
MAX_LISTED = 10
# ...and when a limit on all of them is broken, which to open first
MAX_WORST = 3


def named(tests: list[Test], **values: Any) -> list[dict[str, Any]]:
  """The tests we list in a check: their name for people, their ids for scripts. `values`: functions of the test"""
  return [{'test': t['name'], 'id': t.get('id'), 'public_id': t.get('public_id'), **{key: value(t) for key, value in values.items()}}
          for t in tests[:MAX_LISTED]]


def counted_list(tests: list[Test], **values: Any) -> dict[str, Any]:
  """...with how many there are"""
  return {'count': len(tests), 'tests': named(tests, **values)}


def first_names(tests: list[Test]) -> str:
  """`a, b, c and 4 more`"""
  return names_text([t['name'] for t in tests[:3]], len(tests))


def tests_not_run(rule: Rule, data: Data) -> list[Test]:
  """The tests of the reference that return the metric, that the rule would check, and that didn't run"""
  return [t for t in data.get('reference_only') or [] if rule.checks_run(t) and rule.metric in (t.get('metrics') or {})]


def no_values(rule: Rule, where: str, tests: list[Test], counted: list[Test], data: Data) -> str:
  """Why there's nothing to check, and what to do: it fails, as a typo or a metric that's gone would switch the rule off"""
  metric, text = rule.metric, f"no values of {rule.metric} in {where}"
  if len(counted) < len(tests) and tests_values(tests, metric)[0]:
    return f"{text}, but those of failed runs, that don't count"
  if diverged := diverged_tests(rule, tests):
    return f"{text}: {ended_not_finite(rule, diverged)}"
  if lost := [t for t in tests if metric in (t.get('lost_metrics') or {})]:
    return f"{text}. The reference has some, e.g. on {first_names(lost)}"
  if tests_not_run(rule, data):
    return f"{text}: only tests that didn't run return it"
  if metric in reference_metrics(data):
    return f"{text}. The reference has some"
  returned = commit_metrics(data)
  # other runs return it: not a typo
  close = get_close_matches(metric, returned, n=1) if metric not in returned else []
  return f"{text}. Did you mean {close[0]}?" if close else text


def commit_metrics(data: Data) -> list[str]:
  """The metrics the commit's runs return, whatever we asked. Older servers only say those we asked for"""
  names = (data.get('commit') or {}).get('metrics')
  return names if names is not None else [m for m, info in (data.get('metrics') or {}).items() if (info.get('new') or {}).get('count')]


def reference_metrics(data: Data) -> list[str]:
  """...and the reference's. [] for older servers, that don't say"""
  return (data.get('reference') or {}).get('metrics') or []


def tests_values(tests: list[Test], metric: str) -> tuple[list[float], list[float]]:
  """
  The metric's values in each new run, and in the reference runs they're compared with (the Metrics diff's), each once.
  The server lists the new runs: reference runs that match none of them, or whose new run has no value, are left out.
  """
  new_values: list[float] = []
  ref_values: dict[Any, float] = {}
  for test in tests:
    new, ref = value_of(test, metric), value_of(test, metric, 'ref')
    if new is None:
      continue
    new_values.append(new)
    if ref is not None:
      ref_values[test.get('reference_id') or ('test', test.get('id'))] = ref
  return new_values, list(ref_values.values())


def runs_counts_differ(rule: Rule, data: Data, info: dict[str, Any], new_values: list[float], ref_values: list[float]) -> str:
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
      return f"sum over {plural(new, 'run')}, {ref} in the reference"
  return ''


def run_named(test: Test) -> dict[str, Any]:
  """The run that a check's value comes from"""
  return {'id': test.get('id'), 'reference_id': test.get('reference_id'), 'test': test['name']}


def run_with_value(tests: list[Test], metric: str, value: float) -> dict[str, Any]:
  """The run a minimum or a maximum comes from, and how many `others` have the same value (e.g. 0/1 metrics)"""
  same = [t for t in tests if value_of(t, metric) == value]
  return {**run_named(same[0]), 'others': len(same) - 1}


def no_geomean(metric: str, tests: list[Test], side: str) -> str:
  """Why there is no geometric mean, on a side: `new` or `ref`"""
  # reference runs without a new value aren't compared (tests_values)
  values = [(value_of(t, metric, side), t['name']) for t in tests if value_of(t, metric) is not None]
  bad = [(value, name) for value, name in values if value is not None and value <= 0]
  value, name = bad[0]
  others = f", and {len(bad) - 1} more" if len(bad) > 1 else ''
  return (f"the geometric mean needs values above 0: {metric} is {value:g} on {name}"
          f"{' in the reference' if side == 'ref' else ''}{others}. Use another aggregate, like median or mean")


def runs_over_limit(rule: Rule, tests: list[Test]) -> dict[str, Any]:
  """For limits on values: how many runs break the rule, and which, the worst first"""
  over = [(value, test) for test in tests if (value := value_of(test, rule.metric)) is not None and not within_limit(rule, value)]
  over.sort(key=lambda o: o[0], reverse=rule.kind not in FLOOR_KINDS)
  return {'over_limit': len(over), 'over_limit_tests': named([test for _, test in over], value=lambda test: value_of(test, rule.metric))}


def over_limit_note(rule: Rule, over: dict[str, Any], check: Check) -> str:
  """For a `max` or `min` rule that passes on the median: `1 run is over: scratch-3, 4. Use `per_test_max: 3`...`"""
  count, tests = over['over_limit'], over['over_limit_tests'][:3]
  runs = '; '.join(f"{test['test']}, {format_value(test['value'], check)}" for test in tests)
  more = f"; and {count - len(tests)} more" if count > len(tests) else ''
  over_or_under = 'over' if rule.kind == 'max' else 'under'
  return (f"{rule.metric}: the median passes, but {runs_that(count, 'is', 'are')} {over_or_under} the limit: "
          f"{runs}{more}. Use `per_test_{rule.kind}: {rule.limit:g}` to check each run.")


def within_limit(rule: Rule, value: float) -> bool:
  """Whether a value respects a limit on values: `min`, `max`, `per_test_min` or `per_test_max`"""
  tolerance = EPSILON * abs(rule.limit)
  return value >= rule.limit - tolerance if rule.kind in FLOOR_KINDS else value <= rule.limit + tolerance


def only_reference_missing(data: Data) -> bool:
  """The commit's runs are done and there's no reference to compare them with, e.g. a project's first pull request"""
  runs, ref_runs = run_counts(data, 'commit'), run_counts(data, 'reference')
  if data.get('status') != 'missing' or not runs.get('total') or runs.get('pending'):
    return False
  return not (data.get('reference') or {}).get('id') or not ref_runs.get('total') or ref_runs.get('failed') == ref_runs['total']


NO_REFERENCE = 'no reference to compare with'
DECLARE = "qaboard.Metric(value, smaller_is_better=...) where your code computes it, or `smaller_is_better` in your metrics file"
# A rule's own reference: its comparison, or why we don't have it
Comparison = tuple[Data | None, str | None]


def reference_problem(name: str, data: Data | None, error: str | None) -> str | None:
  """Why a rule can't be checked against its own reference yet, None if it can"""
  if data is None:
    return f"the reference {name}: {error}"
  if data.get('status') == 'complete':
    return None
  why = (data.get('messages') or ['its runs are missing or still running'])[0]
  return why if name in why else f"the reference {name}: {why}"


# ---------------------------------------------------------------------------- a rule on a metric

def expand_rule(rule: Rule, data: Data) -> list[Rule]:
  """
  The rules of a pattern (`latency_*`), one per metric it matches among those of the runs it checks and of their reference's,
  so that a metric that's gone isn't forgotten. [] when it matches nothing. Other rules are as they are.
  """
  if not is_pattern(rule.metric):
    return [rule]
  tests = [t for t in data.get('tests') or [] if rule.checks_run(t)]
  returned = {metric for t in tests for key in ('metrics', 'lost_metrics', 'not_finite') for metric in t.get(key) or {}}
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


def check_rules(rule: Rule, data: Data, local_metrics: dict[str, Any]) -> list[Check]:
  """The checks of a rule: one per metric when it's a pattern"""
  expanded, tests = expand_rule(rule, data), [t for t in data['tests'] if rule.checks_run(t)]
  # without runs in its scope, check_rule says so
  if not expanded and tests:
    returned = commit_metrics(data)
    message = f"no metric matches `{rule.metric}`"
    if returned:
      message += f": the new runs return {names_text(returned[:5], len(returned))}"
    checks = [{**new_check(rule, data), 'status': 'fail', 'message': message}]
  else:
    checks = [check_rule(r, data, tests, local_metrics) for r in expanded or [rule]]
  # a rule that's being tried doesn't block: we say what it found
  return [{**c, 'status': 'warn'} if c['status'] == 'fail' and rule.on_fail == 'warn' else c for c in checks]


def new_check(rule: Rule, data: Data) -> Check:
  # `label` is the metric's name for people: the rule's labels are `scope_label`
  check: Check = {**{k: v for k, v in rule.to_dict().items() if k != 'label'}, 'status': 'pass', 'message': ''}
  if rule.label is not None:
    check['scope_label'] = rule.label
  if info := info_of(data, rule.metric):
    check.update(label=info.get('label') or rule.metric, scale=info.get('scale') or 1, suffix=info.get('suffix') or '')
    if check['scale'] != ((info.get('reference_unit') or {}).get('scale') or 1):
      # or the reference doesn't say. What a person accepts in the metric's unit would mean something else (limit_needed, gate/accept.py)
      check['scale_changed'] = True
    if info.get('tolerance') is not None:
      check['tolerance'] = info['tolerance']
  return check


def add_note(check: Check, text: str) -> None:
  """What readers should know of a check, whatever its status"""
  if text:
    check['note'] = f"{check['note']}; {text}" if check.get('note') else text


def moved_tests(rule: Rule, tests: list[Test], data: Data) -> list[Test]:
  """
  The runs that aren't in the rule's scope, while the reference run they're matched with is, and returns the metric: their
  configuration, platform, batch or input was renamed. The rule doesn't check them anymore, and they aren't missing tests.
  `tests`: those in its scope. A reference run that one of them is matched with is checked.
  """
  checked = {test.get('reference_id') for test in tests}
  def moved(test: Test) -> bool:
    mismatch = mismatch_of(test)
    if 'new_test' in test or not (mismatch or 'reference_batch' in test) or test.get('reference_id') in checked or rule.checks_run(test):
      return False
    if rule.metric not in (test.get('lost_metrics') or {}) and value_of(test, rule.metric, 'ref') is None:
      return False
    return rule.checks_run({**test, **mismatch, 'batch': test.get('reference_batch', test.get('batch'))})
  return [test for test in as_compared(data['tests'], rule.metric) if moved(test)]


def check_rule(rule: Rule, data: Data, tests: list[Test], local_metrics: dict[str, Any]) -> Check:
  """`data`: the comparison with the rule's reference. `tests`: its runs in the rule's scope"""
  check = new_check(rule, data)
  tests = as_compared(tests, rule.metric)
  if rule.only_some_runs:
    # Only the runs of some `qa batch`, or on some inputs: until they're there, the gate can't decide
    if rule.batch is not None and data['tests'] and not knows_batches(data['tests']):
      return {**check, 'status': 'unknown', 'message': upgrade_server(RUNS_BATCHES, f"rules for {batches_text(rule.batch)}")}
    check['tests_matched'] = len(tests)
    if moved := moved_tests(rule, tests, data):
      check['moved_tests'] = counted_list(moved)
      moved_text = runs_that(len(moved), "isn't checked anymore, its reference run is", "aren't checked anymore, their reference runs are")
      add_note(check, f"{moved_text} {runs_text(rule)}: {first_names(moved)}")
    if not tests:
      return {**check, 'status': 'unknown', 'message': f"no runs {runs_text(rule)} yet"}
  if rule.needs_reference and only_reference_missing(data):
    return {**check, 'status': 'unknown', 'message': NO_REFERENCE}

  if rule.needs_reference and (others := [t for t in tests if not is_comparable(t)]):
    check['not_comparable'] = counted_list(others)
    for kind, some in by_kind_of_change(others):
      one, several, advice = NOT_COMPARED[kind]
      why = runs_that(len(some), f"isn't compared, {one}", f"aren't compared, {several}")
      add_note(check, f"{why}: {first_names(some)}. {advice}")

  counted = tests if counts_failed_runs(data, rule) else counted_tests(tests, rule.metric, data)
  if not tests_values(counted, rule.metric)[0]:
    where = f"the runs {runs_text(rule)}" if rule.only_some_runs else "the new runs"
    return {**check, 'status': 'fail', 'message': no_values(rule, where, tests, counted, data)}

  lost, maybe_lost = lost_tests(rule, tests, data)
  if rule.missing_values == 'ignore':
    if lost and rule.needs_reference:
      add_note(check, f"{runs_that(len(lost), 'lost its value', 'lost their value')}, ignored by the rule: {first_names(lost)}")
    lost, maybe_lost = [], 0
  if not rule.needs_reference:
    return check_values(rule, check, counted, tests, lost, data)

  if lost:
    check['lost_values'] = lost_values(rule, lost)
  check = check_changes(rule, check, counted, tests, data, local_metrics)
  if maybe_lost:
    lost_text = runs_that(maybe_lost, 'may have lost its value', 'may have lost their value')
    add_note(check, f"{lost_text}: {server_too_old('it is gone')}")
  if rule.only_some_runs and (not_run := tests_not_run(rule, data)):
    add_note(check, f"{plural(len(not_run), 'test')} of the reference {runs_text(rule)} didn't run")
  if lost:
    # unknown: nobody can accept the lost values as if the rest was fine
    check.update(limit_exceeded=check['status'] in ('fail', 'unknown'), status='fail')
  return check


def lost_values(rule: Rule, lost: list[Test]) -> dict[str, Any]:
  """The runs that lost their value, what it was, and how many of them ended NaN or infinite"""
  diverged = len(diverged_tests(rule, lost))
  found = counted_list(lost, ref=lambda t: (t.get('lost_metrics') or {}).get(rule.metric))
  return {**found, 'diverged': diverged} if diverged else found


# ---------------------------------------------------------------------------- limits on values

def check_values(rule: Rule, check: Check, counted: list[Test], tests: list[Test],
                 lost: list[Test], data: Data) -> Check:
  """
  `min`, `max`, `per_test_min` and `per_test_max`: they're about the commit alone. They don't fail for its lost values, but do for the
  runs that diverged, whether their reference run did or not. `counted`: the runs in the rule's scope whose values count, among `tests`
  """
  if lost := [t for t in lost if rule.metric not in (t.get('not_finite') or {})]:
    check['lost_values'] = lost_values(rule, lost)
  check = check_each_value(rule, check, counted) if rule.kind in PER_TEST_KINDS else check_aggregate(rule, check, counted, data)
  if rule.missing_values == 'fail' and (diverged := diverged_tests(rule, tests)):
    check['diverged'] = counted_list(diverged, step=lambda t: t['not_finite'][rule.metric])
    if check['status'] == 'fail':
      add_note(check, ended_not_finite(rule, diverged))
    else:
      check.update(limit_exceeded=False, status='fail', message=ended_not_finite(rule, diverged))
  return check


def check_each_value(rule: Rule, check: Check, counted: list[Test]) -> Check:
  values = tests_values(counted, rule.metric)[0]
  worst = min(values) if rule.kind in FLOOR_KINDS else max(values)
  check.update(new=worst, tests_compared=len(values), **runs_over_limit(rule, counted))
  # when it passes with the same value everywhere, e.g. 0, no test is the worst
  if check['over_limit'] or len(values) == 1 or any(value != worst for value in values):
    check['worst'] = run_named(next(t for t in counted if value_of(t, rule.metric) == worst))
  return with_allowed_tests(rule, check)


def check_aggregate(rule: Rule, check: Check, counted: list[Test], data: Data) -> Check:
  new_values, ref_values = tests_values(counted, rule.metric)
  aggregate = rule.aggregate or 'median'
  check['new'] = aggregate_of(new_values, aggregate)
  check['ref'] = aggregate_of(ref_values, aggregate) if ref_values else None
  if check['new'] is None:
    return {**check, 'status': 'fail', 'message': no_geomean(rule.metric, counted, 'new')}
  if aggregate in ('min', 'max'):
    check['new_run'] = run_with_value(counted, rule.metric, check['new'])
  if aggregate == 'sum':
    add_note(check, runs_counts_differ(rule, data, info_of(data, rule.metric), new_values, ref_values))
  over = runs_over_limit(rule, counted)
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


def with_allowed_tests(rule: Rule, check: Check) -> Check:
  """The status of a limit on each test: how many may be over (`allowed_tests`)"""
  over, allowed = check['over_limit'], rule.allowed_count(check['tests_compared'])
  if rule.allowed_tests is not None:
    check['allowed_count'] = allowed
  if over and over <= allowed:
    add_note(check, f"{over} of {check['tests_compared']} tests {'are' if over > 1 else 'is'} over the limit, {allowed} may be")
  return {**check, 'status': 'fail' if over > allowed else 'pass'}


# ---------------------------------------------------------------------------- limits on changes

def nothing_to_compare(rule: Rule, check: Check, tests: list[Test], data: Data) -> Check:
  """
  No run has a value and a reference run with one. A metric that's new has nothing to regress from: skipped. When the
  reference has it, e.g. on inputs that were renamed, we can't tell if it regressed.
  """
  metric, not_run = rule.metric, tests_not_run(rule, data)
  with_ref = [t for t in tests if value_of(t, metric, 'ref') is not None]
  lost = [t for t in tests if metric in (t.get('lost_metrics') or {})]
  # values of failed reference runs, that don't count
  only_failed = False
  if not_run or any(counts_failed_runs(data, rule) or not t.get('reference_is_failed') for t in [*with_ref, *lost]):
    has_values = True
  elif with_ref:
    has_values, only_failed = False, True
  elif check.get('moved_tests'):
    # new tests took the place of those that left the rule's scope
    has_values = True
  elif knows_lost_values(data):
    # for some runs only, the reference's metrics may be other tests'
    has_values = not rule.only_some_runs and metric in reference_metrics(data)
  else:
    # An older server: it only says what the reference has on the inputs of the new runs. When some are matched with a run of
    # the reference, that one has no value. When none is, they may be the reference's tests with other names.
    on_the_inputs = 0 if rule.only_some_runs else (info_of(data, metric).get('ref') or {}).get('count')
    matched = any(t.get('reference_id') for t in tests if value_of(t, metric) is not None)
    has_values = bool(on_the_inputs) or (run_total(data, 'reference') > 0 and not matched)
  if has_values and rule.missing_values == 'ignore' and not not_run:
    return {**check, 'status': 'unknown', 'message': f"no run returns {metric} where the reference does"}
  if has_values:
    # for all the runs, the report lists the tests that didn't run
    names = with_names(not_run, [*tests, *not_run]) if rule.only_some_runs else []
    didnt_run = f" {runs_text(rule)}. Its tests there didn't run: {first_names(names)}" if names else ''
    return {**check, 'status': 'unknown', 'message': f"no test in common with the reference{didnt_run}"}
  why = f"the reference's runs that return {metric} failed" if only_failed else \
    f"the reference has no values of {metric}{f' in the runs {runs_text(rule)}' if rule.only_some_runs else ''}"
  return {**check, 'status': 'skip', 'message': why}


@dataclass
class Moved:
  """How much a metric changed from the reference's value, in a run (`test`) or over all of them"""
  new: float
  ref: float
  # What the limit is about: how much worse, negative when it's better. When it's how much it moved, whichever way, always
  # positive. A fraction, infinite when the reference is 0, or in the metric's unit
  by: float
  # ...as checks say it, and as a fraction, signed: None when the reference is 0
  said: dict[str, Any]
  change: float | None
  test: Test | None = None


def check_changes(rule: Rule, check: Check, counted: list[Test], tests: list[Test], data: Data,
                  local_metrics: dict[str, Any]) -> Check:
  """
  Limits on changes, over the pairs of runs that both have the metric: tests that a commit adds or removes don't move them. A
  reference run matched with several runs counts as often, like in the Summary.
  When nothing says which way is better for a metric, or its unit isn't the limit's, a rule that names it is an error. A pattern
  matches metrics that nobody thought of: then only this metric's check says that it can't tell, unless it moved less than the limit.
  `counted`: the runs in the rule's scope whose values count, among `tests`
  """
  info = info_of(data, rule.metric)
  both_ways = rule.kind in CHANGE_KINDS
  is_smaller_better = None if both_ways else smaller_is_better(rule.metric, local_metrics, info)
  # how much it moved, whichever way
  either_way = is_smaller_better is None
  if either_way and not both_ways and not rule.pattern:
    raise GateConfigError(
      f"gate: declare whether smaller values of {rule.metric} are better, so that the gate knows what a regression is: {DECLARE}. "
      f"If it shouldn't move either way, use {'per_test_max_change' if rule.kind in PER_TEST_KINDS else 'max_change'}"
    )
  if is_smaller_better is not None:
    check['smaller_is_better'] = is_smaller_better
    # without a direction, this rule was an error: the report says that it relies on a guess
    if reference_direction(info) is None and is_guessed(rule.metric, local_metrics, info):
      check['direction_guessed'] = True
  absolute, limit, no_limit = is_absolute(rule), rule.limit, ''
  if absolute:
    try:
      limit = absolute_limit(rule, info)
      check.update(limit=limit, absolute=True)
    except GateConfigError as e:
      if not rule.pattern:
        raise
      no_limit = str(e).removeprefix('gate: ')

  values = [(value_of(test, rule.metric), value_of(test, rule.metric, 'ref'), test) for test in counted]
  pairs = [(new, ref, test) for new, ref, test in values if new is not None and ref is not None]
  if not pairs:
    # the values are gone wherever the reference has some: check_rule says it, and fails
    if check.get('lost_values'):
      return check
    if check.get('not_comparable'):
      # the notes say why, for each
      return {**check, 'status': 'unknown', 'message': "no run can be compared, they didn't get the same annotations as the reference's"}
    return nothing_to_compare(rule, check, tests, data)
  if no_limit:
    return {**check, 'status': 'unknown', 'message': no_limit}
  if either_way and not both_ways:
    check['direction_unknown'] = True
  check['tests_compared'] = len(pairs)
  if others := compared_with_others([test for _, _, test in pairs]):
    check['compared_with_others'] = others

  def moved(new: float, ref: float, test: Test | None = None) -> Moved:
    # not the server's delta_relative: older ones divide by |ref| + 0.00001, and hide what happens to tiny metrics
    change, delta = relative_change(new, ref), new - ref
    size = delta if absolute else change if change is not None else math.copysign(math.inf, delta)
    if either_way:
      return Moved(new, ref, abs(size), {'change': change, **({'delta': delta} if absolute else {})}, change, test)
    worse = size if is_smaller_better else -size
    return Moved(new, ref, worse, {'regression': worse}, change, test)
  # limits in the metric's unit, and on results that shouldn't move, can be tiny
  highest = limit + EPSILON * (limit if absolute or either_way else 1)
  def listed(some: list[Moved]) -> list[dict[str, Any]]:
    return [{**named([each.test])[0], **each.said, 'new': each.new, 'ref': each.ref} for each in some if each.test]
  # each test, those that got the worst first
  changes = sorted((moved(*pair) for pair in pairs), key=lambda each: each.by, reverse=True)

  if rule.kind not in PER_TEST_KINDS:
    aggregate = rule.aggregate or 'median'
    check['new'] = new = aggregate_of([new for new, _, _ in pairs], aggregate)
    check['ref'] = ref = aggregate_of([ref for _, ref, _ in pairs], aggregate)
    if new is None or ref is None:
      # skipped when it's the reference's, not failed: the commit that removes the zeros must be able to pass
      side, status = ('new', 'fail') if new is None else ('ref', 'skip')
      return {**check, 'status': status, 'message': no_geomean(rule.metric, [test for _, _, test in pairs], side)}
    if aggregate in ('min', 'max'):
      check['new_run'] = run_with_value([test for _, _, test in pairs], rule.metric, new)
    total = moved(new, ref)
    # said in the table, and that's all: a commit could raise its tolerance, only the limit decides
    check.update({'change': total.change, **total.said}, within_tolerance=within_tolerance(new, ref, info))
    if total.by > highest:
      # which runs to open first
      check['worst_tests'] = listed([each for each in changes if each.by > 0][:MAX_WORST])
    return known_direction({**check, 'status': 'fail' if total.by > highest else 'pass'})

  worst, over = changes[0], [each for each in changes if each.by > highest]
  check.update(
    {'change': worst.change, **worst.said}, new=worst.new, ref=worst.ref, within_tolerance=within_tolerance(worst.new, worst.ref, info),
    over_limit=len(over), over_limit_tests=listed(over[:MAX_LISTED]),
  )
  # when it passes and all the tests changed as much, e.g. not at all, none is the worst
  if worst.test and (over or len(changes) == 1 or worst.by != changes[-1].by):
    check['worst'] = run_named(worst.test)
  if both_ways:
    # who accepts lower values doesn't accept higher ones (limit_needed, gate/accept.py)
    check['over_limit_ways'] = sorted({'lower' if each.new < each.ref else 'higher' for each in over})
  return known_direction(with_allowed_tests(rule, check))


def known_direction(check: Check) -> Check:
  """Without a direction, a metric that moved more than the limit may have regressed or improved"""
  if not check.get('direction_unknown'):
    return check
  if check['status'] == 'fail':
    why = f"it moved more than the limit, and nothing says whether smaller values of {check['metric']} are better: declare it, {DECLARE}"
    return {**check, 'status': 'unknown', 'message': why}
  add_note(check, "nothing says which way is better: it moved less than the limit")
  return check


# ---------------------------------------------------------------------------- checks of the whole commit

def check_expected_batches(expected: list[str], tests: list[Test]) -> Check:
  """`expect_batches`: each must have at least one run, else the results aren't complete yet"""
  check: Check = {'kind': 'expect_batches', 'metric': None, 'limit': expected, 'message': ''}
  if tests and not knows_batches(tests):
    return {**check, 'status': 'unknown', 'message': upgrade_server(RUNS_BATCHES, f"that {batches_text(expected)} have runs")}
  batches = {t.get('batch') for t in tests}
  missing = [pattern for pattern in expected if not any(matches(batch, [pattern]) for batch in batches)]
  check.update(new=len(expected) - len(missing), missing=missing)
  if missing:
    return {**check, 'status': 'unknown', 'message': f"no runs from {batches_text(missing)} yet"}
  return {**check, 'status': 'pass'}


def missing_tests_summary(data: Data) -> dict[str, Any] | None:
  """
  The tests of the reference that the commit didn't run. None when we can't tell: older servers, no reference, and runs that
  are still to come.
  """
  tests = data.get('reference_only')
  if tests is None or data.get('status') != 'complete':
    return None
  return counted_list(with_names(tests, [*tests, *(data.get('tests') or [])]))


def new_tests_summary(data: Data) -> dict[str, Any] | None:
  """
  The runs that aren't the reference's tests (with_new_tests), nor matched with one: limits on changes don't see them. None when we
  can't tell
  """
  if data.get('status') != 'complete':
    return None
  return counted_list([t for t in as_checked(data)['tests'] if not t.get('reference_id') or 'new_test' in t])


def check_missing_tests(limit: int, data: Data) -> Check:
  """`max_missing_tests`: how many of the reference's tests the commit may leave out"""
  tests = data.get('reference_only')
  check: Check = {'kind': 'max_missing_tests', 'metric': None, 'limit': limit, 'new': None, 'message': ''}
  if only_reference_missing(data):
    return {**check, 'status': 'unknown', 'message': NO_REFERENCE}
  if tests is None:
    return {**check, 'status': 'unknown', 'message': upgrade_server("which tests of the reference didn't run", 'max_missing_tests')}
  if data.get('status') != 'complete':
    why = "some runs may still be to come: we don't know yet which tests of the reference didn't run"
    return {**check, 'status': 'unknown', 'message': why}
  return {**check, 'new': len(tests), 'status': 'pass' if len(tests) <= limit else 'fail'}


def missed_by_reference_only(test: Test) -> list[dict[str, Any]]:
  """The targets of the reference that a run misses, for metrics whose target it meets in this commit"""
  own = {miss.get('metric') for miss in test.get('missed') or []}
  return [miss for miss in test.get('missed_by_reference') or [] if miss['metric'] not in own]


def check_missed_runs(limit: int, data: Data, definitions: dict[str, Any], from_project: bool = False) -> Check:
  """
  `max_missed_runs`: the runs that worked and miss their targets. Failed runs are max_failed_runs' only.
  `from_project`: the owners' limit also counts those that miss the reference's targets: the commit can lower its own.
  """
  missed = run_counts(data, 'commit').get('missed')
  check: Check = {'kind': 'max_missed_runs', 'metric': None, 'limit': limit, 'new': missed,
                           'ref': run_counts(data, 'reference').get('missed'), 'message': ''}
  if missed is None:
    return {**check, 'status': 'unknown', 'message': upgrade_server('which runs miss their targets', 'max_missed_runs')}
  valid = [t for t in data['tests'] if not t.get('is_failed')]
  not_returned = lambda t: [metric for metric in t.get('targets_not_returned') or [] if not is_new_test(t, metric)]
  if gone := [t for t in valid if not_returned(t)]:
    # they can't miss it: a result that got too bad to be measured, or that a commit hides
    names = list(dict.fromkeys(metric for t in gone for metric in not_returned(t)))
    metrics = names_text(names[:3], len(names))
    cant_miss = runs_that(len(gone), f"can't miss the target of {metrics}: its reference run returns it, it doesn't",
                          f"can't miss the target of {metrics}: their reference runs return it, they don't")
    add_note(check, f"{cant_miss} ({first_names(gone)})")
  if from_project:
    # `missed` counts the runs with misses of their own
    by_reference = sum(1 for t in valid if not t.get('missed') and missed_by_reference_only(t))
    if by_reference:
      missed += by_reference
      check.update(new=missed, by_reference=by_reference)
  if missed <= limit:
    return {**check, 'status': 'pass'}
  note_other_annotations(check, [t for t in valid if t.get('missed') or (from_project and missed_by_reference_only(t))], "miss their targets")
  missed_tests = []
  for test in valid:
    own, theirs = test.get('missed') or [], missed_by_reference_only(test) if from_project else []
    reasons = [describe(own, definitions)] if own else []
    reasons += [f"by the reference's targets: {describe(theirs, definitions)}"] if theirs else []
    if reasons:
      missed_tests.append({**named([test])[0], 'missed': own, 'reason': ', '.join(reasons)})
      if theirs:
        missed_tests[-1]['missed_by_reference'] = theirs
  return {**check, 'status': 'fail', 'missed_tests': missed_tests[:MAX_LISTED]}


def check_bit_accuracy(data: Data, required: bool | str, source: str | None) -> Check:
  """
  Whether the runs write the same files as their reference run. Files that only one of them has don't fail the check, they're
  noted: with `strict`, those that the reference's run has and ours doesn't do. New files never do: `qa check-bit-accuracy --strict`,
  that people run on their own changes, is stricter.
  """
  strict, tests = required == 'strict', data['tests']
  counts = {key: count for key, count in (data.get('bit_accuracy') or {}).items() if key != 'checked_files'}
  if new_tests := [t for t in tests if 'new_test' in t]:
    # the server compared their files with another test's
    tests = with_names([t for t in tests if 'new_test' not in t])
    for test in new_tests:
      same = test.get('bit_accurate')
      counted = {'checked': same is not None, 'mismatched': same is False, 'unavailable': same is None,
                 'missing_files': bool(test.get('bit_accuracy_missing')), 'added_files': bool(test.get('bit_accuracy_added'))}
      counts = {key: count - counted[key] for key, count in counts.items()}
  check: Check = with_source({'kind': 'require_bit_accuracy', 'metric': None, 'limit': None, **counts, 'message': '',
                                       **({'strict': True} if strict else {})}, source)
  if only_reference_missing(data):
    return {**check, 'status': 'unknown', 'message': NO_REFERENCE}
  missing = [t for t in tests if t.get('bit_accuracy_missing')]
  # (false too when none of the reference's files is left)
  differ = [t for t in tests if t.get('bit_accurate') is False or (strict and t.get('bit_accuracy_missing'))]
  if differ:
    def files(test: Test) -> list[str]:
      changed = test.get('bit_accuracy_mismatch') or []
      gone = [f"{name} (missing)" for name in test.get('bit_accuracy_missing') or []]
      return [*changed, *gone] if strict or not changed else changed
    check.update(status='fail', differing=len(differ), differing_tests=named(differ, files=files))
    note_other_annotations(check, differ, "write other files")
  elif counts.get('mismatched'):
    # a server that doesn't say which
    check['status'] = 'fail'
  elif counts.get('unavailable') or not counts:
    check.update(status='unknown', message="some runs have no manifest.outputs.json to compare, or it has no hashes for some files "
                                           "(e.g. the run was killed), or the reference's lists no file")
  elif not counts.get('checked'):
    # e.g. every input was renamed: nothing differs, as nothing was compared
    check.update(status='unknown', message="no test in common with the reference")
  elif strict and 'missing_files' not in counts:
    check.update(status='unknown', message=server_too_old("some files are missing"))
  else:
    check['status'] = 'pass'

  def examples(only: list[Test], key: str) -> str:
    # the server gives 20 files at most, and one is enough to know what it's about
    names = [f"{t['name']}: {names_text(t[key][:1], len(t[key]))}" for t in only[:MAX_WORST]]
    return f"{', '.join(names)}{f', and {len(only) - MAX_WORST} more runs' if len(only) > MAX_WORST else ''}"
  if not strict and (unseen := [t for t in missing if t not in differ]):
    lacks = runs_that(len(unseen), "doesn't write files that its reference run has", "don't write files that their reference run has")
    add_note(check, f"{lacks} ({examples(unseen, 'bit_accuracy_missing')}). `require_bit_accuracy: strict` fails for them")
  if added := [t for t in tests if t.get('bit_accuracy_added')]:
    adds = runs_that(len(added), "writes files that its reference run doesn't have", "write files that their reference run doesn't have")
    add_note(check, f"{adds} ({examples(added, 'bit_accuracy_added')})")
  return check


def check_failed_runs(limit: int, data: Data, source: str | None = None) -> Check:
  failed = run_counts(data, 'commit').get('failed', 0)
  check = with_source({
    'kind': 'max_failed_runs', 'metric': None, 'limit': limit, 'new': failed,
    'ref': run_counts(data, 'reference').get('failed'),
    'status': 'pass' if failed <= limit else 'fail', 'message': '',
  }, source)
  return check if failed <= limit else {**check, 'failed_tests': named([t for t in data['tests'] if t.get('is_failed')])}


def check_looser_rules(changes: list[Change], data: Data) -> Check:
  """When the project doesn't let a commit loosen its own rules: its owners change the reference's"""
  looser = [change['text'] for change in changes if change['looser']]
  check: Check = {'kind': 'rules', 'metric': None, 'limit': None, 'looser': looser, 'source': 'project', 'message': ''}
  if not looser and reference_config((data.get('reference') or {}).get('gate')) is None:
    return {**check, 'status': 'unknown', 'message': "QA-Board doesn't have the reference's qaboard.yaml to compare the rules with"}
  return {**check, 'status': 'fail' if looser else 'pass'}


def with_source(check: Check, source: str | None) -> Check:
  """`source`: 'project' for what the project's owners set"""
  return {**check, 'source': source} if source else check


# ---------------------------------------------------------------------------- all of them

def evaluate_batch(data: Data, gate: GateConfig, local_metrics: dict[str, Any], changes: list[Change] | None = None,
                   label: str | None = None, references: Mapping[str, Comparison] | None = None) -> dict[str, Any]:
  """
  The checks of one label's results, and their verdict: pass, fail or undecidable.
  `changes`: how the gate differs from the reference's (gate_changes).
  `label`: the label as the gate was asked to check it. Rules for other labels are left out.
  `references`: the comparisons with the references that some rules have of their own, by name.
  """
  data = as_checked(data)
  names = names_of_label(label, (data.get('commit') or {}).get('batch'))
  def checks_of(rules: list[Rule], from_project: bool = False) -> list[Check]:
    checks = []
    for rule in rules:
      if not rule.applies_to(names):
        continue
      compared = data
      if rule.reference is not None and rule.reference != gate.reference:
        own_data, error = (references or {}).get(rule.reference) or (None, 'it was not asked')
        problem = reference_problem(rule.reference, own_data, error)
        if own_data is None or problem:
          checks.append({**new_check(rule, data), 'status': 'unknown', 'message': problem})
          continue
        compared = as_checked(own_data)
      checks += check_rules(rule, as_the_project_sees(compared, data) if from_project else compared, local_metrics)
    return checks
  checks = checks_of(gate.rules)
  # the project's rules, set by its owners in the web app: checked like ours, whatever ours say
  if gate.project:
    checks += [with_source(check, 'project') for check in checks_of(gate.project.rules, from_project=True)]
  expected, source = gate.expected_batches(names)
  if expected:
    checks.append(with_source(check_expected_batches(expected, data['tests']), source))
  limit, source = gate.limit('max_failed_runs')
  if limit is not None:
    checks.append(check_failed_runs(limit, data, source))
  limit, source = gate.limit('max_missing_tests')
  if limit is not None:
    checks.append(with_source(check_missing_tests(limit, data), source))
  limit, source = gate.limit('max_missed_runs')
  definitions = {**local_metrics, **(data.get('metrics') or {})}
  if limit is not None and not source:
    checks.append(check_missed_runs(limit, data, definitions))
  if gate.project and gate.project.max_missed_runs is not None:
    check = check_missed_runs(gate.project.max_missed_runs, data, definitions, from_project=True)
    # when ours is stricter, the project's only says more if it counts more runs
    if source or check.get('by_reference'):
      checks.append(with_source(check, 'project'))
  if gate.on_looser_rules == 'fail':
    checks.append(check_looser_rules(changes or [], data))
  if gate.needs_bit_accuracy:
    checks.append(check_bit_accuracy(data, *gate.bit_accuracy))

  is_done = data.get('status') == 'complete' or only_reference_missing(data)
  return {'verdict': verdict_of(checks) if is_done else 'undecidable', 'checks': checks}


def verdict_of(checks: list[Check]) -> str:
  """The verdict of a label's checks, once all its runs are there"""
  if any(c['status'] == 'fail' for c in checks):
    return 'fail'
  # a rule that only warns doesn't block when it can't be checked either
  if any(c['status'] == 'unknown' and c.get('on_fail') != 'warn' for c in checks):
    return 'undecidable'
  return 'pass'


def overall_verdict(verdicts: list[str]) -> str:
  if 'fail' in verdicts:
    return 'fail'
  if 'undecidable' in verdicts or not verdicts:
    return 'undecidable'
  return 'pass'



def reruns_summary(data: Data) -> dict[str, Any] | None:
  """
  The runs of the batch that were done again, as the server knows them (older servers don't say). It doesn't change
  the verdict: it's for whoever reads it, e.g. when runs only passed after a failed attempt.
  """
  counts = (data.get('commit') or {}).get('reruns') or {}
  if not counts.get('runs'):
    return None
  done_again = [t for t in with_names(data.get('tests') or []) if t.get('attempts')]
  # first those that ended well after an attempt that didn't
  def order(test: Test) -> tuple[bool, ...]:
    previous = test['attempts'].get('previous', [])
    return bool(test.get('is_failed')), 'failed' not in previous, 'unfinished' not in previous
  done_again.sort(key=order)
  return {
    'runs': counts['runs'],
    'after_failure': counts.get('after_failure', 0),
    'after_unfinished': counts.get('after_unfinished', 0),
    'tests': [{'test': t['name'], 'is_failed': bool(t.get('is_failed')), **t['attempts']} for t in done_again[:MAX_LISTED]],
  }


# ---------------------------------------------------------------------------- how the gate differs from the reference's

def gate_changes(data: Data, gate: GateConfig, local_metrics: dict[str, Any], label: str | None = None) -> list[Change]:
  """
  How the gate differs from what it was at the reference: [{'text', 'looser'}], for its rules and what they rely on.
  Loosening a rule is a legitimate change, and the cheapest way to turn a red gate green: reviewers should see it.
  """
  reference = data.get('reference') or {}
  return [*rules_changes(gate, reference.get('gate'), reference), *direction_changes(data, gate, local_metrics, label),
          *unit_changes(data, gate, label), *checked_files_changes(data, gate), *target_changes(data, gate)]


def changed(what: str, before: Any, now: Any, looser: bool, show: Callable[[Any], Any] = str) -> list[Change]:
  """`what: before → now`, and whether it's looser. [] when nothing changed"""
  return [{'text': f"{what}: {show(before)} → {show(now)}", 'looser': looser}] if before != now else []


def changed_names(what: str, before: list[str], now: list[str], looser: bool, none: str = 'none') -> list[Change]:
  """...for lists of names, in any order"""
  return changed(what, before, now, looser, lambda names: ', '.join(names) or none) if set(before) != set(now) else []


def limit_changes(old: Rule, new: Rule) -> list[Change]:
  """How the limit of a rule that checks the same thing changed, and the options that decide if it's broken"""
  changes = []
  # limits can be tiny, like 1e-11
  if old.unit != new.unit or not math.isclose(old.limit, new.limit, rel_tol=EPSILON):
    # from 5% to 1 dB: we can't tell, reviewers should look. A floor is looser when it goes down, the other limits when they go up
    looser = old.unit != new.unit or (new.limit < old.limit if new.kind in FLOOR_KINDS else new.limit > old.limit)
    changes.append({'text': f"{rule_limit(old)} → {rule_limit(new)}", 'looser': looser})
  before, now = old.allowed_tests or 0, new.allowed_tests or 0
  # 2 tests, then 5% of them: which is more depends on how many there are. It's looser, unless it's none
  most_before = old.allowed_count(10**9) if isinstance(before, str) == isinstance(now, str) else 0
  return [*changes, *changed('tests allowed over the limit', before, now, looser=new.allowed_count(10**9) > most_before),
          *changed('missing values', old.missing_values, new.missing_values, looser=new.missing_values == 'ignore'),
          *changed('on fail', old.on_fail, new.on_fail, looser=new.on_fail == 'warn')]


def is_looser(changes: list[Change]) -> bool:
  return any(change['looser'] for change in changes)


def rule_changes(old: Rule, new: Rule) -> list[Change]:
  """How a rule changed, in one line"""
  changes = limit_changes(old, new)
  if scope_text(old) != scope_text(new):
    # checking fewer runs, labels or inputs is looser, checking more isn't
    scopes = [(getattr(old, scope), getattr(new, scope)) for scope in RULE_SCOPES]
    looser = any(now is not None and (before is None or not set(before) <= set(now)) for before, now in scopes)
    changes.insert(0, {'text': f"{scope_text(old)} → {scope_text(new)}", 'looser': looser})
  changes += changed('compared with', old.reference, new.reference, looser=False, show=lambda name: name or 'the reference of the gate')
  if not changes:
    return []
  label = rule_label(new, with_scope=old.identity == new.identity)
  return [{'text': f"{label}: {', '.join(change['text'] for change in changes)}", 'looser': is_looser(changes)}]


def match_rules(old_rules: list[Rule], new_rules: list[Rule]) -> tuple[list[Rule], list[tuple[Rule, Rule]], list[Rule]]:
  """
  Which rule became which: (removed, [(before, now)], added). A file can have several on the same thing, e.g. one that warns at
  1% and one that fails at 5%: those that didn't change go together first, then those that do the same when they're broken.
  Which runs a rule checks is part of what it is: the same metric and limit for `qa batch perf` is another rule. But one whose scope
  or reference changed, and nothing else like it did, reads better as one change.
  """
  removed, added = list(old_rules), list(new_rules)
  pairs: list[tuple[Rule, Rule]] = []
  def same(old: Rule, new: Rule) -> bool:
    return old.identity == new.identity
  def only_rescoped(old: Rule, new: Rule) -> bool:
    limits = lambda rules: [(rule.metric, rule.kind, rule.aggregate) for rule in rules]
    [this], [that] = limits([old]), limits([new])
    return this == that and limits(removed).count(this) == limits(added).count(this) == 1
  for alike in (lambda old, new: same(old, new) and not limit_changes(old, new),
                lambda old, new: same(old, new) and old.on_fail == new.on_fail,
                same, only_rescoped):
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
               and replace(new, metric=old.metric).identity == old.identity and not is_looser(limit_changes(old, new))), None)


def branch_name(name: str) -> str:
  return name.removeprefix('refs/heads/').removeprefix('origin/')


def chosen_reference(data: Data, gate: GateConfig) -> str | None:
  """
  What the commit's qaboard.yaml says to compare with, when it isn't the project's reference branch. Nor what the CI's job says
  (`qa gate --reference`), that the commit doesn't choose. None when we can't tell: older servers.
  """
  written, project_branch = gate.yaml_reference or gate.yaml_reference_branch, (data.get('reference') or {}).get('project_reference_branch')
  if not written or not project_branch or gate.reference != written or branch_name(written) == branch_name(str(project_branch)):
    return None
  return branch_name(written)


def own_branch(data: Data) -> dict[str, str] | None:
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


def reference_config(reference_gate: dict[str, Any] | None) -> GateConfig | None:
  """The gate of the reference's qaboard.yaml. None when the server doesn't have it, or it can't be read as rules"""
  if not isinstance(reference_gate, dict):
    return None
  try:
    return parse_config({'gate': {k: v for k, v in reference_gate.items() if k in GATE_KEYS}})
  except GateConfigError:
    return None


# What rules_changes calls the limits of `gate:`
LIMITS_WORDS = {
  'max_failed_runs': 'failed runs allowed',
  'max_missing_tests': 'tests of the reference that may not run',
  'max_missed_runs': 'runs that may miss their targets',
}
ACCEPT_WORDS = {'write': 'people who can write', 'others': "people who can write, but not the pull request's author", 'never': 'nobody'}


def rules_changes(gate: GateConfig, reference_gate: dict[str, Any] | None, branches: Mapping[str, Any] | None = None) -> list[Change]:
  """
  How the gate's rules differ from those of the reference's qaboard.yaml. [] when we can't tell (reference_config).
  `branches`: the comparison's `reference`, that says which branches are the project's (reference_change).
  """
  before = reference_config(reference_gate)
  if before is None:
    return []
  changes: list[Change] = []
  # A gate that starts has nothing to loosen
  # (nor does it have a reference to change, but the project's rules did)
  compared_before = bool(reference_gate) or (branches is not None and not gate.yaml_reference)
  if moved := reference_change(before, gate, branches or {}) if compared_before else None:
    # A worse commit is easy to beat: reviewers should look
    changes += changed('compared with', *moved, looser=True)
  if reference_gate:
    old_labels, new_labels = [list(dict.fromkeys(map(section_label, config.yaml_labels))) for config in (before, gate)]
    changes += changed_names('labels checked', old_labels, new_labels, looser=not set(old_labels) <= set(new_labels))
  removed, pairs, added = match_rules(before.rules, gate.rules)
  for rule in removed:
    if pattern := now_in_a_pattern(rule, added):
      changes.append({'text': f"{rule_label(rule)}: now checked by the rule on {pattern.metric}", 'looser': False})
    else:
      changes.append({'text': f"{rule_label(rule)}: removed (was {rule_settings(rule)})", 'looser': True})
  # in the order of our file, then those that check other runs than before
  pairs.sort(key=lambda pair: gate.rules.index(pair[1]) if pair[0].identity == pair[1].identity else len(gate.rules))
  changes += [change for old, rule in pairs for change in rule_changes(old, rule)]
  changes += [{'text': f"{rule_label(rule)}: new ({rule_settings(rule)})", 'looser': False} for rule in added]
  for label in dict.fromkeys([*before.expect_batches, *gate.expect_batches]):
    old_batches, new_batches = before.expect_batches.get(label, []), gate.expect_batches.get(label, [])
    changes += changed(f"batches the gate waits for{'' if label == '*' else f' (label {label})'}", old_batches, new_batches,
                       looser=not set(old_batches) <= set(new_batches), show=lambda batches: ', '.join(batches) or 'none')
  for key, what in LIMITS_WORDS.items():
    old_limit, new_limit = getattr(before, key), getattr(gate, key)
    changes += changed(what, old_limit, new_limit, looser=new_limit is None or (old_limit is not None and new_limit > old_limit),
                       show=lambda limit: 'any number' if limit is None else limit)
  changes += changed('bit accuracy required', before.require_bit_accuracy, gate.require_bit_accuracy,
                     looser=BIT_ACCURACY.index(gate.require_bit_accuracy) < BIT_ACCURACY.index(before.require_bit_accuracy),
                     show=lambda required: {True: 'yes', False: 'no'}.get(required, required))
  could, can = before.accept or ACCEPT[0], gate.accept or ACCEPT[0]
  changes += changed('who may accept a regression', could, can, looser=ACCEPT.index(can) < ACCEPT.index(could), show=ACCEPT_WORDS.get)
  return changes


def rules_for_label(gate: GateConfig | None, data: Data, label: str | None) -> list[Rule]:
  """The rules that check this label's results, one per metric"""
  names = names_of_label(label, (data.get('commit') or {}).get('batch'))
  return [each for rule in (gate.rules if gate else []) if rule.applies_to(names) for each in expand_rule(rule, data)]


def direction_changes(data: Data, gate: GateConfig, local_metrics: dict[str, Any], label: str | None = None) -> list[Change]:
  """
  The metrics with rules on regressions for which the commit and the reference don't agree on which way is better, like
  rules_changes. Saying that worse is better is the cheapest way to pass: the project's rules don't follow (as_the_project_sees).
  """
  def metrics_of(config: GateConfig | None) -> list[str]:
    return [rule.metric for rule in rules_for_label(config, data, label) if rule.kind in ('max_regression', 'per_test_max_regression')]
  project_metrics = metrics_of(gate.project)
  words = {True: 'smaller is better', False: 'larger is better', None: 'not declared which way is better'}
  changes = []
  for metric in dict.fromkeys([*metrics_of(gate), *project_metrics]):
    info = info_of(data, metric)
    # without values the rule fails anyway, and definitions come with values
    if not (info.get('new') or {}).get('count'):
      continue
    # a commit that stops declaring it is said, even when the metric's name says the same
    now = None if is_guessed(metric, local_metrics, info) else smaller_is_better(metric, local_metrics, info)
    before, why = reference_direction(info), ''
    kept = KEPT if before is not None and metric in project_metrics else ''
    if before is None and now is not None and metric in reference_metrics(data):
      # The reference's rules relied on the name. It's what they'd have checked, but the commit's word wins over a guess
      before, why = guessed_direction(metric), ', as its name says'
    if before is not None and now != before:
      changes.append({'text': f"{metric}: {words[before]}{why} → {words[now]}{kept}", 'looser': True})
  return changes


def unit_changes(data: Data, gate: GateConfig, label: str | None = None) -> list[Change]:
  """
  The metrics whose `scale` makes limits like `1 dB` higher or lower than with the reference's, like rules_changes: the
  rule reads the same, and so do the numbers. The project's rules don't follow (as_the_project_sees).
  """
  changes: dict[str, Change] = {}
  for config, kept in ((gate.project, KEPT), (gate, '')):
    for rule in rules_for_label(config, data, label):
      info = info_of(data, rule.metric)
      # both None for limits without a unit, and `before` when the reference doesn't declare one, or the server is too old to say
      unit = rule.unit if rule.unit != '%' else ''
      before, now = [in_own_unit(rule.limit, unit, of) if unit and of else None for of in (info.get('reference_unit'), info)]
      if before and now and not math.isclose(before, now, rel_tol=EPSILON):
        times = max(now / before, before / now)
        size = f"{times:{',.0f' if times >= 100 else '.3g'}} times {'higher' if now > before else 'lower'}"
        scales = f"{info['reference_unit']['scale']:g} → {info.get('scale') or 1:g}"
        text = f"{rule.metric}, scale: {scales}, limits in {rule.unit} are {size}{kept}"
        changes.setdefault(rule.metric, {'text': text, 'looser': now > before})
  return list(changes.values())


def checked_files_changes(data: Data, gate: GateConfig) -> list[Change]:
  """When the commit's `bit_accuracy:` compares other files than the reference's, like rules_changes. Older servers don't say"""
  configs = (data.get('bit_accuracy') or {}).get('checked_files')
  if not gate.needs_bit_accuracy or not configs:
    return []
  def files(side: str, key: str) -> list[str]:
    value = configs[side].get(key) if isinstance(configs[side], dict) else None
    return [str(pattern) for pattern in (value if isinstance(value, list) else [value] if value else [])]
  before, now = files('reference', 'patterns'), files('commit', 'patterns')
  ignored, ignores = files('reference', 'ignore'), files('commit', 'ignore')
  # comparing all the files, or more of them, isn't looser. Nor is ignoring fewer
  fewer = bool(now) and (not before or not set(before) <= set(now))
  return [*changed_names('files compared for bit accuracy', before, now, looser=fewer, none='all'),
          *changed_names('files that bit accuracy ignores', ignored, ignores, looser=not set(ignores) <= set(ignored))]


def target_changes(data: Data, gate: GateConfig) -> list[Change]:
  """
  The reference's pass/fail targets that the commit changes, like rules_changes, when a limit on missed targets
  depends on them. The project's limit doesn't follow (check_missed_runs). Older servers don't say.
  """
  if gate.limit('max_missed_runs')[0] is None:
    return []
  kept = KEPT if gate.project and gate.project.max_missed_runs is not None else ''
  changes = []
  for change in data.get('target_changes') or []:
    before, now = change['reference'], change.get('commit')
    def text(target: dict[str, Any] | None) -> str:
      if not target:
        return 'none that runs can miss'
      return f"{'≤' if target['smaller_is_better'] else '≥'} {format_value(target['target'], change)}"
    looser = not now or now['smaller_is_better'] != before['smaller_is_better'] or \
             (now['target'] > before['target'] if before['smaller_is_better'] else now['target'] < before['target'])
    changes.append({'text': f"{change['metric']}, target: {text(before)} → {text(now)}{kept if looser else ''}", 'looser': looser})
  return changes
