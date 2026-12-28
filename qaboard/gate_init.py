"""
`qa gate --init`: a `gate:` section to start from, written from a commit's results, for `qa gate --init >> qaboard.yaml`.

- Which metrics: the project's key metrics (key_metrics.py), that its owners, its code or its metrics file choose, else the first
  ones in the same order.
- Which rule: from their values. What's 0 everywhere and should stay so gets a limit on each test, 0/1 metrics their mean, counts
  their sum, and the others their median with a wider limit on each test: a median alone hides a test that breaks.
- Which limit: above what the rule measured on the reference branch's last commits, each against the one before, like `--backtest`
  shows it (suggest_limit, gate_backtest.py). Without enough of them, a guess.
- Leaving tests out hides those that got worse: no test may be missing, when none was in those commits.
The section is checked on the results it comes from: what they'd fail is said, not hidden in a wider limit.
Only YAML goes to stdout. Names come from the server, and are anyone's: they're quoted, and comments are one line.
Design: docs/rfcs/gate-like-with-like.md
"""
import math
import re
import statistics
import textwrap
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import yaml

from .gate_backtest import MIN_HISTORY, count_over, lowest_limit, measured, replay, round_up, suggest_limit
from .gate_checks import counted_tests, evaluate_batch, is_guessed, missing_tests_summary, only_reference_missing, smaller_is_better, \
  tests_values
from .gate_config import GateConfig, parse_config
from .gate_report import describe_check
from .gate_results import one_line
from .key_metrics import chosen_metrics, key_metrics, with_key_metrics
from .metrics import aggregation_of

# Those the project chose, and those nobody chose: more rules than people read are not kept
MAX_CHOSEN, MAX_AUTOMATIC = 8, 4
# ...and other metrics that are perfect on every test: cheap to keep that way
MAX_GUARDS = 3
# The metrics without a rule that we name
MAX_OTHERS = 6
# A rule that fails more of the past commits than this, and than one, doesn't tell which ones are worse
TOO_OFTEN = 0.2
# How many commits we read
HISTORY = 12
# A metric's `aggregation`, as the gate calls it
AGGREGATES = {'sum': 'sum', 'geomean': 'geomean', 'average': 'mean'}
TIME_UNITS = re.compile(r'(n|u|µ|μ|m)?s|min|h|(k|m|g|t)?hz|fps|.*/\s*(n|u|µ|μ|m)?s(ec)?', re.IGNORECASE)
TIME_WORDS = re.compile(r'(^|[^a-z])(time|runtime|duration|latency|elapsed|fps|throughput|speed)([^a-z]|$)', re.IGNORECASE)


def is_timing(metric: str, info: Mapping[str, Any]) -> bool:
  """Whether it depends on the machine: it moves without any change"""
  unit = str(info.get('suffix') or '').strip()
  return bool(TIME_UNITS.fullmatch(unit) if unit else TIME_WORDS.search(metric))


def is_pass_fail(values: list[Any]) -> bool:
  """Whether a metric says yes or no. 0 everywhere can be anything, e.g. the share of dropped requests"""
  return all(isinstance(value, bool) for value in values) or set(values) == {0, 1}


def is_too_often(failed: int, commits: int) -> bool:
  return failed > max(1, TOO_OFTEN * commits)


@dataclass
class Results:
  """What rules are written from"""
  # the comparison they're about
  data: dict[str, Any]
  local_metrics: dict[str, Any]
  # the metrics as they're declared: their aggregation, their targets
  definitions: dict[str, dict[str, Any]]
  # the comparisons of the last commits of `branch`, each with the one before
  history: list[dict[str, Any]]
  branch: str

  def info(self, metric: str) -> dict[str, Any]:
    return (self.data.get('metrics') or {}).get(metric) or {}

  def better(self, metric: str) -> bool | None:
    """Whether smaller is better, None when nothing says it"""
    return smaller_is_better(metric, self.local_metrics, self.info(metric))

  def values(self, metric: str) -> tuple[list[float], list[float]]:
    """The commit's, and the reference's"""
    return tests_values(counted_tests(self.data.get('tests') or [], metric, self.data), metric)

  def aggregate(self, metric: str) -> str | None:
    """How the metric's definition makes one number of the runs, None when it doesn't say"""
    definition = self.definitions.get(metric) or {}
    return AGGREGATES.get(aggregation_of(definition)) if definition.get('aggregation') else None

  def past_checks(self, rule: dict[str, Any]) -> list[dict[str, Any]]:
    """The rule's check on each of the past commits it can be checked on"""
    gate = parse_config({'gate': {'rules': [rule], 'max_failed_runs': None}})
    checks = [check for data in self.history for check in replay({}, '', gate, (data, None), self.local_metrics, 'default').checks]
    return [check for check in checks if check['status'] not in ('skip', 'unknown')]


@dataclass
class Proposed:
  """An item of `rules:`, and why"""
  rule: dict[str, Any]
  why: str


@dataclass
class Unit:
  """How a metric's limits on changes are written: `5%` of the reference, or in the metric's unit, `1 dB`, `2 pts`, 0.05"""
  name: str = '%'
  scale: float = 100.

  def text(self, value: float) -> str | float:
    if self.name in ('', '%'):
      return f"{value:g}%" if self.name else value
    return f"{value:g} {'pt' if self.name == 'pts' and value == 1 else self.name}"

  def shown(self, value: float) -> str:
    """How much something moved"""
    return str(self.text(float(f'{value:.2g}')))


def unit_of(info: Mapping[str, Any], values: list[float]) -> Unit:
  """Percentages change by points: 5% of a pass rate of 80% is 4 points, which nobody reads. A value around 0 has no percentage"""
  suffix, scale = str(info.get('suffix') or '').strip(), abs(info.get('scale') or 1)
  if suffix == '%':
    return Unit('pts', scale)
  if info.get('change') == 'absolute' or (suffix and min(values) < 0 < max(values)):
    return Unit(suffix, scale if suffix else 1.)
  return Unit()


# ---------------------------------------------------------------------------- the rules of a metric

def describe_metric(metric: str, results: Results) -> str:
  """`Latency p99: lower is better`"""
  info, better = results.info(metric), results.better(metric)
  label = one_line(info.get('label'))
  name = f"{label}: " if label and label != metric else ''
  if better is None:
    return f"{name}nothing says which way is better, so it's limited both ways. Declare `smaller_is_better` to use max_regression"
  guess = ' (a guess from its name: declare it)' if is_guessed(metric, results.local_metrics, info) else ''
  return f"{name}{'lower' if better else 'higher'} is better{guess}"


def guard(metric: str, results: Results) -> Proposed | None:
  """The rule of a metric that is perfect on every test of the reference: 0 collisions, a round trip that's always exact. None for others"""
  (new, ref), better = results.values(metric), results.better(metric)
  if better is None or not new:
    return None
  best = 0 if better else 1
  # if this commit isn't, it broke it
  if any(value != best for value in ref or new):
    return None
  where = 'every test of the reference' if any(value != best for value in new) else 'every test'
  rule = {'metric': metric, 'per_test_max' if better else 'per_test_min': best}
  words, checks = describe_metric(metric, results), results.past_checks(rule)
  failed = sum(check['status'] == 'fail' for check in checks)
  if is_too_often(failed, len(checks)):
    # e.g. flaky tests
    often = f"wasn't in {failed} of the last {len(checks)} commits: it only warns"
    return Proposed({**rule, 'on_fail': 'warn'}, f"{words}. It's {best} on {where}, but {often}")
  return Proposed(rule, f"{words}, and it's {best} on {where}")


def limits_on_changes(metric: str, results: Results) -> list[Proposed]:
  """How much a metric may change, over all the tests and on each. [] when no run that counts returns it"""
  info = results.info(metric)
  new, ref = results.values(metric)
  if not new:
    return []
  values = [*new, *ref]
  unit, timing = unit_of(info, values), is_timing(metric, info)
  aggregate = results.aggregate(metric)
  pass_fail = is_pass_fail(values) and aggregate != 'sum'
  # nothing is a percentage of a median of 0
  median_is_0 = aggregate is None and unit.name == '%' and 0 in (statistics.median(new), statistics.median(ref or new))
  if pass_fail or median_is_0 or (aggregate == 'geomean' and min(values) <= 0):
    aggregate = 'mean'
  # about how much the metric is, in the limits' unit
  level = 100. if unit.name == '%' else abs(statistics.median(values) or statistics.fmean(values)) * unit.scale
  kind = 'max_change' if results.better(metric) is None else 'max_regression'

  def past_changes(rule: dict[str, Any], kind: str) -> list[float]:
    """How much worse each past commit was, in the limits' unit. [] when there are too few to know. The limit isn't used"""
    checked = [measured(check) for check in results.past_checks({**rule, kind: unit.text(1)})]
    changes = [value * unit.scale for value in checked if value is not None and math.isfinite(value)]
    return changes if len(changes) >= MIN_HISTORY else []

  rule: dict[str, Any] = {'metric': metric, **({'aggregate': aggregate} if aggregate else {})}
  lowest, lowest_each = [lowest_limit(level, unit.name == 'pts', each) or 1. for each in (False, True)]
  changes, moves = past_changes(rule, kind), ''
  if changes:
    limit, usually = suggest_limit(changes, lowest), statistics.median(abs(value) for value in changes)
    is_stable = usually < level * 1e-4
    moves = f", stable on {results.branch}" if is_stable else f", usually moves by {unit.shown(usually)} between commits of {results.branch}"
  else:
    # guesses: timings move with the machine, and one test that passes or not is a lot
    limit = round_up(max(lowest, level * (0.1 if timing else 0.05 if pass_fail else 0)))
    if timing:
      moves = ", timings move with the machine: this limit is a guess, and there's none on each test"
  rule = {'metric': metric, kind: unit.text(limit), **rule}
  why = describe_metric(metric, results) + moves
  if pass_fail:
    return [Proposed(rule, f"{why}. 0 or 1, so its mean: {statistics.fmean(new):.0%} of the tests now, one test is {100 / len(new):.3g}%")]
  if aggregate == 'sum':
    return [Proposed(rule, f"{why}. Its sum over the runs")]
  if len(new) < 2 or (unit.name == '%' and 0 in ref):
    return [Proposed(rule, why)]

  kind_each = f"per_test_{kind}"
  if changes := past_changes({'metric': metric}, kind_each):
    # one test moves more than all of them together
    each = suggest_limit(changes, max(lowest_each, 2 * limit))
    if is_too_often(over := count_over(changes, each), len(changes)):
      why += f". No limit on each test, one moved by more than {unit.shown(each)} in {over} of the last {len(changes)} commits"
      return [Proposed(rule, why)]
  elif timing:
    return [Proposed(rule, why)]
  else:
    each = round_up(5 * limit)
  if unit.name == '%' and each > 60:
    # a test can lose 100% at most when higher is better, and a limit close to it catches little
    return [Proposed(rule, why)]
  if aggregate:
    # `aggregate` isn't for limits on each test: they need their own rule
    return [Proposed(rule, why), Proposed({'metric': metric, kind_each: unit.text(each)}, "...and on each test")]
  return [Proposed({**rule, kind_each: unit.text(each)}, why)]


# ---------------------------------------------------------------------------- the section

@dataclass
class Proposal:
  rules: list[Proposed]
  max_failed_runs: int
  # None: the project has no pass/fail target
  max_missed_runs: int | None
  # None when no test may be missing, else why we don't ask for it
  why_tests_can_miss: str | None
  # key metrics, or those the runs return, without a rule
  others: list[str]
  reference: str
  labels: list[str]
  # `pass`, `fail` or `undecidable` on the commit, and why not
  verdict: str = 'pass'
  problems: list[str] = field(default_factory=list)
  # its verdicts on the past commits
  history: list[str] = field(default_factory=list)


def why_tests_can_miss(data: dict[str, Any], history: list[dict[str, Any]]) -> str | None:
  """Why `max_missing_tests: 0` isn't safe yet, None when it is: past commits, and this one, ran all the tests of the one before"""
  left_out = lambda comparison: (missing_tests_summary(comparison) or {}).get('count')
  if here := left_out(data):
    return f"{here} test{'s' if here > 1 else ''} of the reference didn't run here"
  if data.get('reference_only') is None and (data.get('reference') or {}).get('id'):
    return "QA-Board's server doesn't say which ones, upgrade it"
  known = [count for count in map(left_out, history) if count is not None]
  if len(known) < MIN_HISTORY:
    return "once there are more commits to see that they all run the same tests"
  if some := sum(count > 0 for count in known):
    return f"{some} of the last {len(known)} commits left tests out"
  return None


def metrics_to_check(results: Results, local_file: Mapping[str, Any], settings: Mapping[str, Any]) -> tuple[list[str], int]:
  """The metrics the commit returns, the most important first, and how many deserve a rule"""
  infos = results.data.get('metrics') or {}
  returned = [metric for metric, info in infos.items() if (info.get('new') or {}).get('count')]
  declared = {metric: info for metric, info in infos.items() if info.get('declared')}
  file = with_key_metrics({**local_file, 'available_metrics': {**declared, **results.definitions}}, settings.get('metrics'))
  chosen = [metric for metric in chosen_metrics(file) if metric in returned]
  ordered = dict.fromkeys([*key_metrics(file, returned), *key_metrics({}, returned)])
  return list(ordered), min(MAX_CHOSEN, len(chosen)) or MAX_AUTOMATIC


def runs_allowed(which: str, data: dict[str, Any]) -> int:
  """How many runs may be `failed` or `missed`: as many as now, unless it's new"""
  runs, before = [(data.get(side) or {}).get('runs') or {} for side in ('commit', 'reference')]
  now = runs.get(which) or 0
  return min(now, before.get(which) or 0) if before.get('total') else now


def propose(data: dict[str, Any], label: str, labels: list[str], reference: str, local_metrics: dict[str, Any],
            local_file: Mapping[str, Any], recap: Mapping[str, Any], settings: Mapping[str, Any], history: list[dict[str, Any]]) -> Proposal:
  """
  The gate for these results, checked on them. `history`: the comparisons of the last commits of the reference branch, each with the
  one before. `recap`, `settings`: what the server says of the project (gate_results.py)
  """
  # numbers of runs that go on will change
  history = [past for past in history if past.get('status') == 'complete']
  known = {metric['metric']: metric['definition'] for metric in recap.get('metrics') or [] if metric.get('definition')}
  results = Results(data, local_metrics, {**local_metrics, **known}, history, one_line(recap.get('branch') or reference))
  ordered, count = metrics_to_check(results, local_file, settings)
  rules: list[Proposed] = []
  for metric in ordered[:count]:
    rules += [perfect] if (perfect := guard(metric, results)) else limits_on_changes(metric, results)
  # those that were too often under it aren't worth a rule nobody asked for
  guards = [perfect for metric in ordered[count:] if (perfect := guard(metric, results)) and 'on_fail' not in perfect.rule][:MAX_GUARDS]
  guarded = [item.rule['metric'] for item in guards]

  in_use = [results.definitions.get(metric) or {} for metric in data.get('metrics') or {}]
  has_targets = any(definition.get('target_passfail') is True and definition.get('target') is not None for definition in in_use)
  knows_missed = ((data.get('commit') or {}).get('runs') or {}).get('missed') is not None
  proposal = Proposal(
    rules=[*rules, *guards], others=[metric for metric in ordered[count:] if metric not in guarded], reference=reference, labels=labels,
    max_failed_runs=runs_allowed('failed', data), max_missed_runs=runs_allowed('missed', data) if has_targets and knows_missed else None,
    why_tests_can_miss=why_tests_can_miss(data, history))
  gate = as_config(proposal)
  proposal.history = [replay({}, '', gate, (past, None), local_metrics, label).verdict for past in history]
  evaluation = evaluate_batch(data, gate, local_metrics, label=label)
  proposal.verdict = evaluation['verdict']
  proposal.problems = [describe_check(check) for check in evaluation['checks'] if check['status'] == 'fail']
  return proposal


# ---------------------------------------------------------------------------- as YAML

def in_yaml(value: Any) -> str:
  """A name, a list or an item of `rules:` on one line, quoted when YAML would read something else"""
  return yaml.safe_dump(value, default_flow_style=True, sort_keys=False, allow_unicode=True, width=math.inf).removesuffix('...\n').strip()


def comment_lines(text: str) -> list[str]:
  return textwrap.wrap(text, width=110, initial_indent='    # ', subsequent_indent='    # ', break_long_words=False, break_on_hyphens=False)


def as_yaml(proposal: Proposal) -> str:
  """The section, as people would write it. It starts with an empty line: qaboard.yaml may not end with a line's end"""
  lines = ['', "# The quality gate, checked by `qa gate`: https://samsung.github.io/qaboard/docs/quality-gate",
           "# `qa gate --explain` says what each rule does, `qa gate --backtest 20` which commits they'd have failed", 'gate:']
  lines.append(f"  reference: {in_yaml(proposal.reference)}")
  if proposal.labels != ['default']:
    lines.append(f"  labels: {in_yaml(proposal.labels)}")
  lines.append("  rules:" if proposal.rules else "  rules: []  # no run returns numbers yet, e.g. {metric: psnr, max_regression: 1%}")
  for item in proposal.rules:
    lines += [*comment_lines(item.why), f"    - {in_yaml(item.rule)}"]
  if proposal.others:
    more = f" and {len(proposal.others) - MAX_OTHERS} more" if len(proposal.others) > MAX_OTHERS else ''
    lines += comment_lines(f"Without a rule: {', '.join(one_line(name) for name in proposal.others[:MAX_OTHERS])}{more}")
  failed, missed = proposal.max_failed_runs, proposal.max_missed_runs
  now = f"  # {failed} fail{'s' if failed == 1 else ''} now: lower it once {'it works' if failed == 1 else 'they work'}" if failed else ''
  lines.append(f"  max_failed_runs: {failed}{now}")
  if missed is not None:
    lines.append(f"  max_missed_runs: {missed}  # runs that miss their metrics' targets{f', {missed} now' if missed else ''}")
  if proposal.why_tests_can_miss is None:
    lines.append("  max_missing_tests: 0  # leaving a test out would hide that it got worse")
  else:
    lines.append(f"  # max_missing_tests: 0  # fails when tests of the reference didn't run. Not set: {proposal.why_tests_can_miss}")
  return '\n'.join(lines) + '\n'


def as_config(proposal: Proposal) -> GateConfig:
  """The section as `qa gate` will read it: what we print is what we check"""
  return parse_config(yaml.safe_load(as_yaml(proposal)))


def verdict_lines(proposal: Proposal, data: dict[str, Any]) -> list[str]:
  """What to say of the section on stderr: whether the results it comes from pass"""
  if only_reference_missing(data):
    return ["There's no reference to compare these results with yet: limits on changes start with the next commits."]
  if data.get('status') == 'running':
    return ["Some of these runs aren't finished: run it again once they are, for better limits."]
  if proposal.verdict == 'pass':
    return [f"These results pass it, compared with {str((data.get('reference') or {}).get('id') or '')[:8] or 'the reference'}."]
  if proposal.problems:
    return ["These results fail it. If that's expected, raise the limit, or add `on_fail: warn` to only be told:",
            *[f"  {problem}" for problem in proposal.problems]]
  return ["These results can't tell whether they pass it."]
