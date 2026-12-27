"""
`qa gate --init`: a `gate:` section to start from, written from a commit's results, for `qa gate --init >> qaboard.yaml`.

- Which metrics: the project's key metrics (key_metrics.py), that its owners, its code or its metrics file choose, else the first
  ones in the same order.
- Which rule: from their values. What's 0 everywhere and should stay so gets a limit on each test, 0/1 metrics their mean, counts
  their sum, and the others their median with a wider limit on each test: a median alone hides a test that breaks.
- Which limit: above what the rule measured on the reference branch's last commits, each against the one before, like `--backtest`
  shows it (suggest_limit, gate_backtest.py). Without enough of them, wider ones: from what the server says the metric usually moves by
  (backend/backend/metrics_recap.py), and what this commit changes.
- Leaving tests out hides those that got worse: no test may be missing, when none was in those commits.
The section is checked on the results it comes from: what they'd fail is said, not hidden in a wider limit.
Only YAML goes to stdout. Names come from the server, and are anyone's: they're quoted, and comments are one line.
Design: docs/rfcs/gate-like-with-like.md
"""
import json
import math
import re
import statistics
import textwrap
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import yaml

from .gate_backtest import MARGIN, MIN_HISTORY, WIDEN, few_of, is_timing, limit_floor, measured, replay, round_up, suggest_limit
from .gate_checks import commit_metrics, evaluate_batch, is_guessed, missing_tests_summary, only_reference_missing, counted_tests, smaller_is_better, tests_values
from .gate_config import GateConfig, GateConfigError, parse_config
from .gate_report import describe_check
from .gate_results import one_line
from .key_metrics import key_metrics
from .metrics import aggregation_of

# Those the project chose, and those nobody chose: more rules than people read are not kept
MAX_CHOSEN, MAX_AUTOMATIC = 8, 4
# ...and other metrics that are perfect on every test: cheap to keep that way
MAX_GUARDS = 3
# The metrics without a rule that we name
MAX_OTHERS = 6
# A rule that fails more of the past commits than this doesn't tell which ones are worse
TOO_OFTEN = 0.25
# How many commits we read
HISTORY = 12


@dataclass
class Proposed:
  """An item of `rules:`, and why"""
  metric: str
  rule: dict[str, Any]
  why: str
  # said after `why` once it's checked on the commit
  on_this_commit: list[str] = field(default_factory=list)


@dataclass
class Unit:
  """How a metric's limits on changes are written: `5%` of the reference, or in the metric's unit, `1 dB`, `2 pts`, 0.05"""
  name: str = '%'
  scale: float = 1.

  def text(self, value: float) -> str | float:
    name = 'pt' if self.name == 'pts' and value == 1 else self.name
    return f"{value:g}%" if name == '%' else f"{value:g} {name}" if name else value

  def shown(self, value: float) -> str:
    """How much something moved"""
    rounded = f"{float(f'{value:.2g}'):g}"
    return f"{rounded}%" if self.name == '%' else f"{rounded} {self.name}".strip()


def unit_of(info: Mapping[str, Any], values: list[float]) -> Unit:
  """Percentages change by points: 5% of a pass rate of 80% is 4 points, which nobody reads. A value around 0 has no percentage"""
  suffix, scale = str(info.get('suffix') or '').strip(), abs(info.get('scale') or 1)
  if suffix == '%':
    return Unit('pts', scale)
  if info.get('change') == 'absolute' or (suffix and min(values) < 0 < max(values)):
    return Unit(suffix, scale if suffix else 1.)
  return Unit()


def moved(usual: Mapping[str, Any] | None, unit: Unit) -> float | None:
  """How much the metric usually moves between commits, in the limits' unit"""
  value = (usual or {}).get('relative' if unit.name == '%' else 'absolute')
  return value * (100 if unit.name == '%' else unit.scale) if isinstance(value, (int, float)) else None


def direction_words(is_smaller_better: bool | None, guessed: bool) -> str:
  if is_smaller_better is None:
    return "nothing says which way is better, so it's limited both ways. Declare `smaller_is_better` to use max_regression"
  return f"{'lower' if is_smaller_better else 'higher'} is better{' (a guess from its name: declare it)' if guessed else ''}"


def past_checks(rule: dict[str, Any], history: list[dict[str, Any]], local_metrics: dict[str, Any]) -> list[dict[str, Any]]:
  """The rule's check on each of the past commits it can be checked on"""
  config = parse_config({'gate': {'rules': [rule], 'max_failed_runs': None}})
  checks = []
  for data in history:
    if rule['metric'] not in commit_metrics(data):
      # added since
      continue
    try:
      checks += evaluate_batch(data, config, local_metrics)['checks'][:1]
    except GateConfigError:
      # e.g. nothing said which way is better then
      continue
  return [check for check in checks if check['status'] not in ('skip', 'unknown')]


def past_changes(rule: dict[str, Any], unit: Unit, history: list[dict[str, Any]], local_metrics: dict[str, Any]) -> list[float]:
  """
  What the rule measured on past commits, in the limits' unit: how much worse each was than the one before, negative when it was
  better. [] when there are too few to know, or they changed from 0. `rule`: its limit is ignored.
  """
  values = [measured(check) for check in past_checks(rule, history, local_metrics)]
  changes = [value * (100 if unit.name == '%' else unit.scale) for value in values if value is not None]
  finite = [value for value in changes if math.isfinite(value)]
  return finite if len(finite) >= MIN_HISTORY and len(changes) - len(finite) <= few_of(len(changes)) else []


def propose_rule(metric: str, data: dict[str, Any], local_metrics: dict[str, Any], definition: Mapping[str, Any], usual: Mapping[str, Any] | None,
                 branch: str, history: list[dict[str, Any]] | None = None) -> list[Proposed]:
  """
  The rules of a metric. [] when no run that counts returns it. `definition`: as it's declared, for its `aggregation`.
  `history`: the comparisons of past commits, each with the one before
  """
  history = history or []
  info = (data.get('metrics') or {}).get(metric) or {}
  tests = counted_tests(data.get('tests') or [], metric, data)
  new, ref = tests_values(tests, metric)
  if not new:
    return []
  better = smaller_is_better(metric, local_metrics, info)
  label = one_line(info.get('label'))
  name = f"{label}: " if label and label != metric else ''
  words = direction_words(better, is_guessed(metric, local_metrics, info))
  values, changes = [*new, *ref], 'max_regression' if better is not None else 'max_change'
  aggregation = aggregation_of(definition) if definition.get('aggregation') else None

  best = {True: 0, False: 1, None: None}[better]
  is_binary = is_pass_fail(values) and aggregation != 'sum'
  # perfect in the reference: if this commit isn't, it broke it
  if best is not None and all(value == best for value in ref or new) and (better or set(values) <= {0, 1}):
    where = 'every test' if all(value == best for value in values) else 'every test of the reference'
    guard = {'metric': metric, 'per_test_max' if better else 'per_test_min': best}
    checks = past_checks(guard, history, local_metrics)
    failed = sum(check['status'] == 'fail' for check in checks)
    if failed <= TOO_OFTEN * len(checks):
      return [Proposed(metric, guard, f"{name}{words}, and it's {best} on {where}")]
    # e.g. flaky tests
    return [Proposed(metric, {**guard, 'on_fail': 'warn'}, f"{name}{words}. It's {best} on {where}, but wasn't in {failed} of the last {len(checks)} commits: it only warns")]

  unit = unit_of(info, values)
  timing = is_timing(metric, info)
  aggregate = {'sum': 'sum', 'geomean': 'geomean', 'average': 'mean'}.get(aggregation or '')
  if is_binary or (aggregate == 'geomean' and min(values) <= 0):
    aggregate = 'mean'
  if unit.name == '%' and aggregate is None and 0 in (statistics.median(new), statistics.median(ref or new)):
    # nothing is a percentage of a median of 0
    aggregate = 'mean'
  rule: dict[str, Any] = {'metric': metric, changes: '1%', **({'aggregate': aggregate} if aggregate else {})}
  # in %, or in the metric's unit
  level = 100. if unit.name == '%' else abs(statistics.median(values) or statistics.fmean(values)) * unit.scale
  floor, floor_each = [limit_floor(unit.name == '%', unit.name == 'pts', level, each, timing) or 1. for each in (False, True)]
  past = past_changes({**rule, changes: unit.text(floor)}, unit, history, local_metrics)
  if past:
    usually = statistics.median(abs(value) for value in past)
    limit, _ = suggest_limit(past, floor, each=False)
  else:
    usually = moved(usual, unit)
    if usually is None and unit.name != 'pts':
      # guesses: timings move with the machine, and one test that passes or not is a lot
      floor = max(floor, (0.1 if timing else 0.05 if is_binary else 0) * level)
    limit = round_up(max(floor, MARGIN * (usually or 0)))
  if usually is None:
    moves = "timings move with the machine" if timing else ''
  elif usually < level * 1e-4:
    moves = f"stable on {branch}"
  else:
    moves = f"usually moves by {unit.shown(usually)} between commits of {branch}"
  sentence = ', '.join(part for part in (f"{name}{words}", moves) if part)
  rule[changes] = unit.text(limit)
  if is_binary:
    share = f"{statistics.fmean(new):.0%} of the tests now, one test is {100 / len(new):.2g}%"
    return [Proposed(metric, rule, f"{sentence}. 0 or 1, so its mean: {share}")]
  if aggregate == 'sum':
    return [Proposed(metric, rule, f"{sentence}. Its sum over the runs")]

  proposed = [Proposed(metric, rule, sentence)]
  if len(new) < 2 or (unit.name == '%' and 0 in ref):
    return proposed
  each_kind = f"per_test_{changes}"
  past_each = past_changes({'metric': metric, each_kind: unit.text(floor_each)}, unit, history, local_metrics)
  if past_each:
    each, over = suggest_limit(past_each, floor_each, each=True)
    each = max(each, round_up(2 * limit))
    if over > (few_of(len(past_each)) if timing else TOO_OFTEN * len(past_each)):
      # noise, more likely than tests that got worse, most of all for timings: a gate that fails on it isn't trusted
      proposed[0].on_this_commit.append(f"No limit on each test, one moved by more than {unit.shown(each)} in {over} of the last {len(past_each)} commits")
      return proposed
  else:
    each = round_up(limit * (3 if timing else 5))
  # a test can lose 100% at most when higher is better, and a limit close to it catches little
  if unit.name == '%' and each > 60:
    return proposed
  if aggregate:
    # `aggregate` isn't for limits on each test: they need their own rule
    proposed.append(Proposed(metric, {'metric': metric, each_kind: unit.text(each)}, "...and no test much worse" if better is not None else "...and no test that moves much"))
  else:
    rule[each_kind] = unit.text(each)
  return proposed


def is_pass_fail(values: list[Any]) -> bool:
  """Whether a metric says yes or no. 0 everywhere can be anything, e.g. the share of dropped requests"""
  return all(isinstance(value, bool) for value in values) or set(values) == {0, 1}


def is_perfect(metric: str, data: dict[str, Any], local_metrics: dict[str, Any]) -> bool:
  """Whether every test, the reference's too, has the best value there is: 0 collisions, a round trip that's always exact"""
  info = (data.get('metrics') or {}).get(metric) or {}
  new, ref = tests_values(counted_tests(data.get('tests') or [], metric, data), metric)
  better = smaller_is_better(metric, local_metrics, info)
  return len(new) > 1 and better is not None and not is_guessed(metric, local_metrics, info) and {*new, *ref} == {0 if better else 1}


def widen(proposed: list[Proposed], data: dict[str, Any], local_metrics: dict[str, Any]) -> None:
  """Limits on each test that the commit is over by a little are wider, and timings lose theirs: this change says how much they can move"""
  for item in list(proposed):
    kind = next((k for k in item.rule if k.startswith('per_test_max_')), None)
    if kind is None:
      continue
    config = parse_config({'gate': {'rules': [{'metric': item.metric, kind: item.rule[kind]}], 'max_failed_runs': None}})
    check = evaluate_batch(data, config, local_metrics)['checks'][0]
    worst = check.get('regression') if kind.endswith('regression') else abs(check.get('delta') or check.get('change') or 0)
    if check['status'] != 'fail' or not isinstance(worst, (int, float)) or not math.isfinite(worst) or not check.get('over_limit'):
      continue
    info = (data.get('metrics') or {}).get(item.metric) or {}
    unit = Unit() if not check.get('absolute') else unit_of(info, [1.])
    size, limit = worst * (100 if unit.name == '%' else unit.scale), float(str(item.rule[kind]).split(' ')[0].rstrip('%'))
    if is_timing(item.metric, info):
      # the machine's noise, more likely than a slower test: a gate that fails on it isn't trusted. The comment says what we saw
      del item.rule[kind]
      over = check['over_limit']
      if len(item.rule) == 1:
        proposed.remove(item)
        item = next(other for other in proposed if other.metric == item.metric)
      item.on_this_commit.append(f"No limit on each test, {over} moved by more than {unit.shown(limit)} here, up to {unit.shown(size)}")
      continue
    if size <= WIDEN * limit and not (unit.name == '%' and size > 80):
      item.rule[kind] = unit.text(round_up(size * 1.1))
      item.on_this_commit.append(f"{one_line(check['worst']['test'])} moved by {unit.shown(size)} here")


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


def metrics_to_check(data: dict[str, Any], local_file: Mapping[str, Any], recap: Mapping[str, Any], settings: Mapping[str, Any]) -> tuple[list[str], int]:
  """The metrics the commit returns, the most important first, and how many deserve a rule"""
  returned = [m for m, info in (data.get('metrics') or {}).items() if ((info.get('new') or {}).get('count'))]
  owners, default = settings.get('metrics') or {}, recap.get('default_key') or {}
  listed = next((keys for keys in (owners.get('key'), default.get('metrics') if default.get('source') in ('code', 'file') else None) if keys), None)
  if listed is None:
    definitions = {metric['metric']: metric['definition'] for metric in recap.get('metrics') or [] if metric.get('definition')}
    declared = {m: info for m, info in (data.get('metrics') or {}).items() if info.get('declared')}
    file = {**local_file, 'available_metrics': {**declared, **definitions, **(local_file.get('available_metrics') or {})}}
    ordered = key_metrics(file, returned)
    if not (local_file.get('main_metrics') or local_file.get('summary_metrics')):
      return ordered, MAX_AUTOMATIC
    listed = ordered
  chosen = [metric for metric in listed if metric in returned]
  return [*chosen, *[metric for metric in key_metrics({}, returned) if metric not in chosen]], min(MAX_CHOSEN, len(chosen)) or MAX_AUTOMATIC


def propose(data: dict[str, Any], label: str, labels: list[str], reference: str, local_metrics: dict[str, Any], local_file: Mapping[str, Any],
            recap: Mapping[str, Any], settings: Mapping[str, Any], usual: Mapping[str, Mapping[str, Any]],
            history: list[dict[str, Any]] | None = None) -> Proposal:
  """The gate for these results, checked on them. `history`: the comparisons of the last commits of the reference branch, each with the one before"""
  # numbers of runs that go on will change
  history = [past for past in history or [] if past.get('status') == 'complete']
  ordered, count = metrics_to_check(data, local_file, recap, settings)
  definitions = {**{m['metric']: m.get('definition') or {} for m in recap.get('metrics') or []}, **{m: d or {} for m, d in local_metrics.items()}}
  rules: list[Proposed] = []
  for metric in ordered[:count]:
    rules += propose_rule(metric, data, local_metrics, definitions.get(metric) or {}, usual.get(metric), one_line(recap.get('branch') or reference), history)
  widen(rules, data, local_metrics)
  others = ordered[count:]
  # those that were too often under it aren't worth a rule nobody asked for
  proposed = [guard for metric in others if is_perfect(metric, data, local_metrics)
              for guard in propose_rule(metric, data, local_metrics, {}, None, '', history) if 'on_fail' not in guard.rule][:MAX_GUARDS]
  guards = [guard.metric for guard in proposed]
  rules += proposed

  runs = (data.get('commit') or {}).get('runs') or {}
  ref_runs = (data.get('reference') or {}).get('runs') or {}
  def allowed(which: str) -> int:
    count = runs.get(which) or 0
    return min(count, ref_runs.get(which) or 0) if ref_runs.get('total') else count
  has_targets = bool(runs.get('missed') or ref_runs.get('missed')) or any(
    d.get('target_passfail') is True and d.get('target') is not None for metric, d in definitions.items() if metric in (data.get('metrics') or {}))
  proposal = Proposal(
    rules=rules, max_failed_runs=allowed('failed'), max_missed_runs=allowed('missed') if has_targets and runs.get('missed') is not None else None,
    why_tests_can_miss=why_tests_can_miss(data, history), others=[metric for metric in others if metric not in guards], reference=reference, labels=labels)
  config = as_config(proposal)
  proposal.history = [replay({'id': (past.get('commit') or {}).get('id')}, '', config, (past, None), local_metrics, label).verdict for past in history]
  evaluation = evaluate_batch(data, config, local_metrics, label=label)
  proposal.verdict = evaluation['verdict']
  proposal.problems = [describe_check(check) for check in evaluation['checks'] if check['status'] == 'fail']
  return proposal


# ---------------------------------------------------------------------------- as YAML

def plain(value: Any) -> str:
  """A name or a limit in YAML's flow style, quoted when YAML would read something else"""
  if isinstance(value, list):
    return f"[{', '.join(plain(v) for v in value)}]"
  if not isinstance(value, str):
    return f"{value:.10g}" if isinstance(value, float) else str(value)
  if re.fullmatch(r'[^\W\d][\w./-]*|\d[\d.]*(%| [^\W\d][\w/]*)', value):
    try:
      if yaml.safe_load(value) == value:
        return value
    except yaml.YAMLError:
      pass
  # JSON's strings are YAML's, but for the characters it doesn't print
  return ''.join(c if c.isprintable() else f"\\U{ord(c):08x}" for c in json.dumps(value, ensure_ascii=False))


def comment_lines(text: str, indent: str) -> list[str]:
  return textwrap.wrap(text, width=110, initial_indent=f"{indent}# ", subsequent_indent=f"{indent}# ", break_long_words=False, break_on_hyphens=False)


def as_yaml(proposal: Proposal) -> str:
  """The section, as people would write it. It starts with an empty line: qaboard.yaml may not end with a line's end"""
  lines = ['', "# The quality gate, checked by `qa gate`: https://samsung.github.io/qaboard/docs/quality-gate",
           "# `qa gate --explain` says what each rule does, `qa gate --backtest 20` which commits they'd have failed", 'gate:']
  lines.append(f"  reference: {plain(proposal.reference)}")
  if proposal.labels != ['default']:
    lines.append(f"  labels: {plain(proposal.labels)}")
  if proposal.rules:
    lines.append('  rules:')
    for item in proposal.rules:
      lines += comment_lines('. '.join([item.why, *item.on_this_commit]), '    ')
      lines.append(f"    - {{{', '.join(f'{key}: {plain(value)}' for key, value in item.rule.items())}}}")
  else:
    lines.append("  rules: []  # no run returns numbers yet, e.g. {metric: psnr, max_regression: 1%}")
  if proposal.others:
    more = f" and {len(proposal.others) - MAX_OTHERS} more" if len(proposal.others) > MAX_OTHERS else ''
    lines += comment_lines(f"Without a rule: {', '.join(one_line(name) for name in proposal.others[:MAX_OTHERS])}{more}", '    ')
  failed = proposal.max_failed_runs
  lines.append(f"  max_failed_runs: {failed}" + (f"  # {failed} fail{'s' if failed == 1 else ''} now: lower it once {'it works' if failed == 1 else 'they work'}" if failed else ''))
  if proposal.max_missed_runs is not None:
    missed = proposal.max_missed_runs
    lines.append(f"  max_missed_runs: {missed}  # runs that miss their metrics' targets{f', {missed} now' if missed else ''}")
  if proposal.why_tests_can_miss is None:
    lines.append("  max_missing_tests: 0  # leaving a test out would hide that it got worse")
  else:
    lines.append(f"  # max_missing_tests: 0  # fails when tests of the reference didn't run. Not set: {proposal.why_tests_can_miss}")
  return '\n'.join(lines) + '\n'


def as_config(proposal: Proposal) -> GateConfig:
  """The section as `qa gate` will read it: what we print is what we check"""
  config = yaml.safe_load(as_yaml(proposal))
  parsed = parse_config(config)
  if [item.rule['metric'] for item in proposal.rules] != [rule['metric'] for rule in config['gate']['rules']]:
    raise GateConfigError("this is a bug: qa gate --init wrote other metrics' names")
  return parsed


def verdict_lines(proposal: Proposal, data: dict[str, Any]) -> list[str]:
  """What to say of the section on stderr: whether the results it comes from pass"""
  if only_reference_missing(data):
    return ["There's no reference to compare these results with yet: limits on changes start with the next commits."]
  if data.get('status') == 'running':
    return ["Some of these runs aren't finished: run it again once they are, for better limits."]
  if proposal.verdict == 'pass':
    return [f"These results pass it, compared with {str((data.get('reference') or {}).get('id') or '')[:8] or 'the reference'}."]
  if proposal.problems:
    return ["These results fail it. If that's expected, raise the limit, or add `on_fail: warn` to only be told:", *[f"  {problem}" for problem in proposal.problems]]
  return ["These results can't tell whether they pass it."]
