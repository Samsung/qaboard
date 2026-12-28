"""
`qa gate --backtest 20`: today's rules on the last commits of the reference branch, each compared with the one before. Which
commits the gate would have failed, on what, and for each rule how close it came: how to choose limits.

`suggest_limit` turns what a rule measured on them into a limit: what `--init` writes, and what the advice here compares with.

The rules are those of this checkout, and of the project if its owners set some, not what each commit's qaboard.yaml had. One request
per commit, a few at a time. Commits that can't be compared are said, and the others go on.
Design: docs/rfcs/gate-like-with-like.md
"""
import math
import statistics
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Any

from .gate_checks import Comparison, commit_metrics, evaluate_batch, reference_metrics
from .gate_config import ABSOLUTE_KINDS, CHANGE_KINDS, FLOOR_KINDS, GateConfig, GateConfigError, Rule, apply_project_gate, matches
from .gate_report import by_status, check_label, describe_check, format_in_unit, format_percent, format_regression, format_value, \
  limit_text, scope_marker, undecidable_reasons
from .gate_results import one_line

PARALLEL = 4
# A limit is this many times how much its number usually moves
MARGIN = 2
# How far above it a limit can go so that past commits pass: further, they really were worse
WIDEN = 3
# A limit this many times the one we'd suggest catches little
LOOSE = 3
# Before that many commits, their changes say little of the usual ones
MIN_HISTORY = 3
MESSAGE_LENGTH = 40
# How many limits that could be lower we name
MAX_LOWER = 4
REGRESSION_KINDS = ('max_regression', 'per_test_max_regression')
# Each verdict, in the table and in the total
VERDICTS = {
  'pass': ('pass', 'pass'), 'fail': ('FAIL', 'fail'),
  'undecidable': ('undecidable', "can't be decided"), 'error': ('not compared', "can't be compared"),
}
# A commit, and the one it's compared with
Pair = tuple[dict[str, Any], str]
Progress = Callable[[int, int], None]


# ---------------------------------------------------------------------------- which limit

def round_up(value: float) -> float:
  """To a number people would write: 1, 1.5, 2, 3, 4, 5, 8, 10, 15..."""
  if value <= 0:
    return 0.
  power = 10. ** math.floor(math.log10(value))
  return next(float(f"{step * power:.6g}") for step in (1, 1.5, 2, 3, 4, 5, 8, 10) if step * power >= value * (1 - 1e-9))


def few_of(count: int) -> int:
  """How many of the past commits can fail a rule without it being too strict"""
  return max(1, count // 10)


def count_over(values: list[float], limit: float) -> int:
  return sum(value > limit * (1 + 1e-9) for value in values)


def lowest_limit(level: float, points: bool, each: bool) -> float:
  """
  The lowest limit people would set on changes: 1% of `level`, about how much the metric is, and 5 times that on each test.
  `points`: for percentages, 5% of the level, from 0.1 to 1 point: less would be noise on a small one, like 0.6% of errors.
  """
  lowest = min(1., max(.1, level / 20)) if points else level / 100
  return round_up(lowest * (5 if each else 1))


def suggest_limit(values: list[float], lowest: float) -> float:
  """
  A limit on changes. `values`: how much worse each past commit was than the one before, as the rule measures it (negative: better).
  Above what's usual, and far enough for all but a few of them to pass, unless they were much worse than usual: those are what
  the rule is for.
  """
  limit = round_up(max(lowest, MARGIN * statistics.median(abs(value) for value in values)))
  worst, few = sorted(values, reverse=True), few_of(len(values))
  if len(values) > few and limit < worst[few] <= limit * WIDEN:
    return round_up(worst[few] * 1.05)
  return limit


# ---------------------------------------------------------------------------- the rules, on each commit

@dataclass
class Replayed:
  """A commit and what the gate says of it"""
  commit: dict[str, Any]
  reference: str
  verdict: str = 'error'
  checks: list[dict[str, Any]] = field(default_factory=list)
  # why it isn't a pass, the first reason first
  reasons: list[str] = field(default_factory=list)
  # the rules' metrics that neither this commit nor the one before return: they were added since
  not_measured: list[str] = field(default_factory=list)


def compare_all(commits: list[Pair], compare: Callable[[str, str], Comparison], progress: Progress) -> list[Comparison]:
  """Each commit with its reference, a few requests at a time. `progress(done, total)`"""
  comparisons = []
  with ThreadPoolExecutor(PARALLEL) as pool:
    for comparison in pool.map(lambda pair: compare(pair[0]['id'], pair[1]), commits):
      comparisons.append(comparison)
      progress(len(comparisons), len(commits))
  return comparisons


def pairs(commits: list[dict[str, Any]], count: int, label: str) -> list[Pair]:
  """Each commit and the one before that has runs to compare with, the newest first"""
  worked = lambda commit: ((commit.get('batches') or {}).get(label) or {}).get('valid_outputs')
  found = []
  for index, commit in enumerate(commits):
    before = next((c for c in commits[index + 1:] if worked(c)), None)
    if before is not None:
      found.append((commit, before['id']))
  return found[:count]


def only_rules(gate: GateConfig, keep: Callable[[Rule], bool]) -> GateConfig:
  """The gate with some of its rules, and of the project's"""
  project = only_rules(gate.project, keep) if gate.project is not None else None
  return replace(gate, rules=[rule for rule in gate.rules if keep(rule)], project=project)


def replay(commit: dict[str, Any], reference: str, gate: GateConfig, comparison: Comparison, local_metrics: dict[str, Any],
           label: str) -> Replayed:
  data, error = comparison
  replayed = Replayed(commit, reference)
  if data is None:
    replayed.reasons = [error or 'no answer']
    return replayed
  # today's rules, on commits from before some metrics: nothing got worse, there's nothing to check
  returned = {*commit_metrics(data), *reference_metrics(data)}
  if returned:
    known = lambda rule: any(matches(name, [rule.metric]) for name in returned)
    replayed.not_measured = list(dict.fromkeys(rule.metric for rule in gate.all_rules if not known(rule)))
    gate = only_rules(gate, known)
  try:
    evaluation = evaluate_batch(data, gate, local_metrics, label=label)
  except GateConfigError as e:
    # e.g. nothing said which way is better then
    replayed.reasons = [str(e)]
    return replayed
  replayed.verdict, replayed.checks = evaluation['verdict'], evaluation['checks']
  if replayed.verdict == 'fail':
    replayed.reasons = [describe_check(check) for check in by_status(replayed.checks) if check['status'] == 'fail']
  elif replayed.verdict == 'undecidable':
    replayed.reasons = undecidable_reasons({'checks': replayed.checks, 'messages': data.get('messages')})
  return replayed


def backtest(gate: GateConfig, commits: list[Pair], label: str, compare: Callable[[str, str], Comparison],
             local_metrics: dict[str, Any], progress: Progress = lambda done, total: None) -> tuple[list[Replayed], list[str]]:
  """
  What the gate says of each commit, and what readers should know. Raises GateConfigError when we can't read the project's rules.
  `compare(commit, reference)`: asks for what `gate` needs at that time
  """
  comparisons = compare_all(commits, compare, progress)
  # the project's rules come with the answers
  project_gate = next((data.get('project_gate') for data, _ in comparisons if data is not None), None)
  if apply_project_gate(gate, project_gate):
    # they're about other metrics than ours
    comparisons = compare_all(commits, compare, progress)
  others = list(dict.fromkeys(rule.reference for rule in gate.all_rules if rule.reference is not None))
  past = only_rules(gate, lambda rule: rule.reference is None)
  # the commits' own rules don't matter: today's are used
  past.on_looser_rules = 'warn'
  results = [replay(commit, reference, past, comparison, local_metrics, label)
             for (commit, reference), comparison in zip(commits, comparisons)]
  return results, [f"Left out: the rules compared with {' or '.join(others)}."] if others else []


# ---------------------------------------------------------------------------- how close each rule came

def measured(check: dict[str, Any]) -> float | None:
  """What the check's limit is about: how much worse, how much it moved, a value, a count"""
  kind = check['kind']
  if kind in REGRESSION_KINDS:
    return check.get('regression')
  if kind in CHANGE_KINDS:
    moved = check.get('delta') if check.get('absolute') else check.get('change')
    return abs(moved) if moved is not None else math.inf if 'change' in check else None
  return check.get('mismatched') if kind == 'require_bit_accuracy' else check.get('new')


def rule_key(check: dict[str, Any]) -> tuple[Any, ...]:
  # what the limit of `expect_batches` and others is can be a list
  return (check.get('source'), check['metric'], check['kind'], check.get('aggregate'), str(check.get('limit')), check.get('on_fail'),
          str(check.get('allowed_tests')), scope_marker(check))


def change_text(value: float, check: dict[str, Any]) -> str:
  """How much it moved: `1.2%`, `0.3 dB`"""
  if math.isinf(value):
    return 'from 0'
  if value <= (check.get('limit') or 0) * 1e-3:
    # or floating point noise
    return '0'
  value = float(f"{abs(value):.2g}")
  return format_in_unit(value, check) if check.get('absolute') else format_percent(value)


def rules_history(results: list[Replayed]) -> list[dict[str, Any]]:
  """Per rule, in the gate's order: describe_rule on the commits it was checked on"""
  history: dict[tuple[Any, ...], list[tuple[str, dict[str, Any]]]] = {}
  for replayed in results:
    # e.g. runs are still going: their numbers will change
    for check in replayed.checks if replayed.verdict != 'undecidable' else []:
      if check['kind'] != 'expect_batches':
        history.setdefault(rule_key(check), []).append((replayed.commit['id'], check))
  return [describe_rule(checks) for checks in history.values()]


def describe_rule(checks: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
  """
  What a rule did, from its check on each commit: how many it could check and would have failed, the worst change (or value), with its
  commit when others were better, and the median one, whatever the direction.
  """
  decided = [(commit, check) for commit, check in checks if check['status'] not in ('skip', 'unknown')]
  failed = [commit for commit, check in decided if check['status'] in ('fail', 'warn')]
  values = [(value, commit) for commit, check in decided if (value := measured(check)) is not None]
  # one with numbers knows the metric's unit. Which test was the worst is only about its commit
  check = next((check for _, check in decided if not check.get('message')), checks[0][1])
  check = {key: value for key, value in check.items() if key not in ('worst', 'direction_guessed')}
  kind, allowed = check['kind'], check.get('allowed_tests')
  described = {
    'rule': check_label(check),
    'limit': limit_text(check) + (f", {allowed} test{'' if allowed == 1 else 's'} may be over" if allowed else ''),
    **{key: check[key] for key in ('metric', 'kind', 'source', 'on_fail') if check.get(key) is not None},
    'checked': len(decided), 'failed': len(failed), 'failed_commits': failed, 'worst': None, 'usual': None,
  }
  if not values:
    return described
  worst, commit = (min if kind in FLOOR_KINDS else max)(values, key=lambda v: v[0])
  if kind in REGRESSION_KINDS or kind in CHANGE_KINDS:
    usual = statistics.median(abs(value) for value, _ in values)
    usual_text = change_text(usual, check)
    worst_text = format_regression(worst, {**check, 'limit': None}) if kind in REGRESSION_KINDS else change_text(worst, check)
    described.update(limit_advice(check, len(failed), [value for value, _ in values]))
  else:
    usual, worst_text = statistics.median(value for value, _ in values), format_value(worst, check)
    # a median of counts can be 0.5
    usual_text = format_value(usual, check) if kind in ABSOLUTE_KINDS else f"{usual:g}"
  # the same everywhere, or nothing: no commit is the worst
  is_worst = worst_text not in ('0', 'no change') and any(value != worst for value, _ in values)
  described['worst'] = {'value': worst, 'text': worst_text, 'commit': commit if is_worst else None}
  described['usual'] = {'value': usual, 'text': usual_text}
  return described


def limit_advice(check: dict[str, Any], failed: int, changes: list[float]) -> dict[str, str]:
  """
  What the history says of a limit on changes. `advice`: it often fails. `could_be`: the limit `--init` would write, when it's
  much lower
  """
  if check.get('allowed_tests') or len(changes) < MIN_HISTORY or not all(math.isfinite(change) for change in changes):
    return {}
  # limits are round numbers as people read them: in %, or with the metric's scale
  scale = (check.get('scale') or 1) if check.get('absolute') else 100
  text = lambda value: change_text(value / scale, check)
  changes = [change * scale for change in changes]
  if failed > few_of(len(changes)):
    wider = round_up(sorted(changes, reverse=True)[few_of(len(changes))])
    return {'advice': f"failed {failed} of {len(changes)}. If those changes were fine, with {text(wider)} it would have failed "
                      f"{count_over(changes, wider) or 'none'}"}
  level = abs(check.get('ref') or check.get('new') or 0) * scale if check.get('absolute') else 100
  points = bool(check.get('absolute')) and (check.get('suffix') or '').strip() == '%'
  suggested = suggest_limit(changes, lowest_limit(level, points, each=check['kind'].startswith('per_test_')))
  if not failed and not count_over(changes, suggested) and 0 < suggested * LOOSE < check['limit'] * scale:
    return {'could_be': text(suggested)}
  return {}


# ---------------------------------------------------------------------------- what people read

def describe(results: list[Replayed], notes: list[str], branch: str, label: str, gate: GateConfig,
             url_of: Callable[[str, str], str]) -> dict[str, Any]:
  """What `qa gate --backtest --json` prints"""
  not_measured = Counter(metric for replayed in results for metric in replayed.not_measured)
  for count in sorted(set(not_measured.values())):
    names = [metric for metric, times in not_measured.items() if times == count]
    them = 'it' if len(names) == 1 else 'them'
    notes = [*notes, f"{', '.join(names)}: not checked on {count} of these commits, that didn't return {them}."]
  counts = Counter(replayed.verdict for replayed in results)
  def describe_commit(replayed: Replayed) -> dict[str, Any]:
    commit, reference = replayed.commit, replayed.reference
    return {
      'commit': commit['id'], 'reference': reference, 'date': commit.get('authored_datetime'),
      'message': one_line(str(commit.get('message') or '').strip().split('\n')[0]),
      'verdict': replayed.verdict, 'reasons': replayed.reasons, 'url': url_of(commit['id'], reference),
    }
  return {
    'branch': branch, 'label': label, 'project_rules': gate.project is not None, 'notes': notes,
    'counts': {verdict: counts[verdict] for verdict in VERDICTS},
    'commits': [describe_commit(replayed) for replayed in results], 'rules': rules_history(results),
  }


def table(header: list[str], rows: list[list[str]], style: Callable[[str, str], str], column: int, styles: list[str]) -> list[str]:
  """Aligned columns. `styles`: how to color each row's `column`"""
  widths = [max(len(row[i]) for row in [header, *rows]) for i in range(len(header))]
  align = lambda row: [cell.ljust(width) for cell, width in zip(row, widths)]
  lines = [style('  '.join(align(header)).rstrip(), 'title')]
  for row, how in zip(rows, styles):
    cells = align(row)
    cells[column] = style(cells[column], how)
    lines.append('  '.join(cells).rstrip())
  return lines


def commit_row(commit: dict[str, Any]) -> list[str]:
  why = one_line(commit['reasons'][0]) if commit['reasons'] else ''
  if commit['verdict'] == 'fail' and len(commit['reasons']) > 1:
    why += f" (and {len(commit['reasons']) - 1} more)"
  verdict, _ = VERDICTS[commit['verdict']]
  return [commit['commit'][:8], str(commit['date'] or '')[:10], one_line(commit['message'], MESSAGE_LENGTH), verdict, why]


def rule_row(rule: dict[str, Any]) -> list[str]:
  worst, usual = rule['worst'], rule['usual']
  failed = f"{rule['failed']} of {rule['checked']}" if rule['checked'] else 'never checked'
  if not worst:
    return [rule['rule'], rule['limit'], failed, '', '']
  return [rule['rule'], rule['limit'], failed, worst['text'] + (f" ({worst['commit'][:8]})" if worst['commit'] else ''), usual['text']]


def render_backtest(described: dict[str, Any], style: Callable[[str, str], str] = lambda text, _: text) -> str:
  """For people. `style(text, 'pass'|'fail'|'undecidable'|'error'|'title')` colors it"""
  commits, rules, counts = described['commits'], described['rules'], described['counts']
  verdicts = [commit['verdict'] for commit in commits]
  lines = table(['Commit', 'Date', 'Message', 'Verdict', 'Why'], [commit_row(commit) for commit in commits], style, 3, verdicts)
  total = ', '.join(f"{counts[verdict]} {words}" for verdict, (_, words) in VERDICTS.items() if counts[verdict])
  lines += ['', f"With these rules, of {len(commits)} commit{'s' if len(commits) > 1 else ''}: {total}.", *described['notes']]
  if not rules:
    return '\n'.join(lines)
  styles = ['fail' if rule['failed'] else 'pass' for rule in rules]
  lines += ['', *table(['Rule', 'Limit', 'Failed', 'Worst', 'Median change'], [rule_row(rule) for rule in rules], style, 2, styles)]
  advice = [f"{rule['rule']} ({rule['limit']}) {rule['advice']}" for rule in rules if rule.get('advice')]
  if lower := [f"{rule['rule']} ({rule['could_be']} instead of {rule['limit'].removesuffix(' worse')})"
               for rule in rules if rule.get('could_be')]:
    more = f", and {len(lower) - MAX_LOWER} more" if len(lower) > MAX_LOWER else ''
    advice.append(f"These limits are far above what changes: lower ones would catch more. {', '.join(lower[:MAX_LOWER])}{more}")
  return '\n'.join([*lines, *(['', *advice] if advice else [])])
