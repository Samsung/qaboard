"""
`qa gate --backtest 20`: today's rules on the last commits of the reference branch, each compared with the one before. Which
commits the gate would have failed, on what, and for each rule how close it came: how to choose limits.

The rules are those of this checkout, and of the project if its owners set some, not what each commit's qaboard.yaml had. One request
per commit, a few at a time. Commits that can't be compared are said, and the others go on.
Design: docs/rfcs/gate-like-with-like.md
"""
import math
import statistics
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Any

from .gate_checks import Comparison, commit_metrics, evaluate_batch, reference_metrics
from .gate_config import ABSOLUTE_KINDS, CHANGE_KINDS, FLOOR_KINDS, GateConfig, GateConfigError, apply_project_gate, is_pattern, matches
from .gate_init import round_up
from .gate_report import by_status, check_label, describe_check, format_in_unit, format_percent, format_regression, format_value, limit_text, \
  scope_marker, undecidable_reasons
from .gate_results import one_line

PARALLEL = 4
MESSAGE_LENGTH = 40
COUNT_KINDS = ('max_failed_runs', 'max_missed_runs', 'max_missing_tests')
REGRESSION_KINDS = ('max_regression', 'per_test_max_regression')


@dataclass
class Replayed:
  """A commit and what the gate says of it"""
  commit: dict[str, Any]
  reference: str
  verdict: str = 'error'
  checks: list[dict[str, Any]] = field(default_factory=list)
  # why it isn't a pass, the first reason first
  reasons: list[str] = field(default_factory=list)
  config_error: bool = False
  # the rules' metrics that neither this commit nor the one before return: they were added since
  not_measured: list[str] = field(default_factory=list)

  @property
  def id(self) -> str:
    return self.commit['id']


def pairs(commits: list[dict[str, Any]], count: int, label: str) -> list[tuple[dict[str, Any], str]]:
  """Each commit and the one before that has runs to compare with, the newest first"""
  worked = lambda commit: ((commit.get('batches') or {}).get(label) or {}).get('valid_outputs')
  found = []
  for index, commit in enumerate(commits):
    before = next((c for c in commits[index + 1:] if worked(c)), None)
    if before is not None and len(found) < count:
      found.append((commit, before['id']))
  return found


def for_the_past(gate: GateConfig) -> tuple[GateConfig, list[str]]:
  """The gate as it can be checked on earlier commits, and what is left out"""
  others = list(dict.fromkeys(rule.reference for rule in gate.all_rules if rule.reference is not None))
  same = lambda config: replace(config, rules=[rule for rule in config.rules if rule.reference is None])
  gate = same(gate)
  if gate.project is not None:
    gate.project = same(gate.project)
  # their own rules don't matter: today's are used
  gate.on_looser_rules = 'warn'
  return gate, [f"Left out: the rules compared with {' or '.join(others)}."] if others else []


def replay(commit: dict[str, Any], reference: str, gate: GateConfig, comparison: Comparison, local_metrics: dict[str, Any], label: str) -> Replayed:
  data, error = comparison
  replayed = Replayed(commit, reference)
  if data is None:
    replayed.reasons = [error or 'no answer']
    return replayed
  # today's rules, on commits from before some metrics: nothing got worse, there's nothing to check
  returned = {*commit_metrics(data), *reference_metrics(data)}
  known = lambda metric: any(matches(name, [metric]) for name in returned) if is_pattern(metric) else metric in returned
  if returned:
    replayed.not_measured = list(dict.fromkeys(rule.metric for rule in gate.all_rules if not known(rule.metric)))
    measured_then = lambda config: replace(config, rules=[rule for rule in config.rules if known(rule.metric)])
    gate = replace(measured_then(gate), project=measured_then(gate.project) if gate.project is not None else None)
  try:
    evaluation = evaluate_batch(data, gate, local_metrics, label=label)
  except GateConfigError as e:
    # e.g. nothing said which way is better then
    replayed.reasons, replayed.config_error = [str(e)], True
    return replayed
  replayed.verdict, replayed.checks = evaluation['verdict'], evaluation['checks']
  if replayed.verdict == 'fail':
    replayed.reasons = [describe_check(check) for check in by_status(replayed.checks) if check['status'] == 'fail']
  elif replayed.verdict == 'undecidable':
    replayed.reasons = undecidable_reasons({'checks': replayed.checks, 'messages': data.get('messages')})
  return replayed


def backtest(gate: GateConfig, commits: list[tuple[dict[str, Any], str]], label: str, compare: Callable[[str, str], Comparison], local_metrics: dict[str, Any],
             progress: Callable[[int, int], None] = lambda done, total: None) -> tuple[list[Replayed], list[str]]:
  """
  What the gate says of each commit, and what readers should know. Raises GateConfigError when we can't read the project's rules.
  `compare(commit, reference)`: asks for what `gate` needs at that time
  """
  results: list[Replayed] = []
  notes: list[str] = []
  past, learned = gate, False
  remaining = list(commits)
  # The project's rules come with the first answer: the others are asked for what they need too
  while remaining and not learned:
    commit, reference = remaining.pop(0)
    comparison = compare(commit['id'], reference)
    if comparison[0] is not None:
      learned = True
      if apply_project_gate(gate, comparison[0].get('project_gate')):
        comparison = compare(commit['id'], reference)
      past, notes = for_the_past(gate)
      results.append(replay(commit, reference, past, comparison, local_metrics, label))
    else:
      results.append(replay(commit, reference, gate, comparison, local_metrics, label))
    progress(len(results), len(commits))
  if remaining:
    with ThreadPoolExecutor(PARALLEL) as pool:
      for (commit, reference), comparison in zip(remaining, pool.map(lambda pair: compare(pair[0]['id'], pair[1]), remaining)):
        results.append(replay(commit, reference, past, comparison, local_metrics, label))
        progress(len(results), len(commits))
  return results, notes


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
  return (check.get('source'), check['metric'], check['kind'], check.get('aggregate'), check.get('limit') if not isinstance(check.get('limit'), list) else None,
          check.get('on_fail'), str(check.get('allowed_tests')), scope_marker(check))


def change_text(value: float, check: dict[str, Any]) -> str:
  """How much it moved: `1.2%`, `0.3 dB`"""
  if math.isinf(value):
    return 'from 0'
  if value == 0:
    return '0'
  return format_in_unit(value, check) if check.get('absolute') else format_percent(float(f"{abs(value):.2g}"))


def rules_history(results: list[Replayed]) -> list[dict[str, Any]]:
  """
  Per rule, in the gate's order: how many commits it would have failed among those it could check, the worst change (or value) and
  its commit, and the median one: `usual`, whatever the direction
  """
  history: dict[tuple[Any, ...], dict[str, Any]] = {}
  for replayed in results:
    # e.g. runs are still going: their numbers will change
    for check in replayed.checks if replayed.verdict != 'undecidable' else []:
      if check['kind'] == 'expect_batches':
        continue
      shown = {k: v for k, v in check.items() if k not in ('worst', 'direction_guessed')}
      rule = history.setdefault(rule_key(check), {'check': shown, 'failed': [], 'decided': 0, 'values': []})
      if check['status'] in ('skip', 'unknown'):
        continue
      if not check.get('message'):
        rule['check'] = shown
      rule['decided'] += 1
      if check['status'] in ('fail', 'warn'):
        rule['failed'].append(replayed.id)
      value = measured(check)
      if value is not None:
        rule['values'].append((value, replayed.id))
  described = []
  for rule in history.values():
    check, values = rule['check'], rule['values']
    kind = check['kind']
    entry: dict[str, Any] = {
      'rule': check_label(check), 'limit': limit_text(check), **{key: check.get(key) for key in ('metric', 'kind', 'aggregate', 'source', 'allowed_tests', 'on_fail') if check.get(key) is not None},
      # in the numbers' unit: 0.05 for 5%
      'limit_value': check['limit'] if isinstance(check.get('limit'), (int, float)) else None, 'checked': rule['decided'], 'failed': len(rule['failed']), 'failed_commits': rule['failed'], 'worst': None, 'usual': None,
      'values': [{'commit': commit, 'value': value} for value, commit in values],
    }
    if check.get('allowed_tests'):
      entry['limit'] += f", {check['allowed_tests']} test{'' if check['allowed_tests'] == 1 else 's'} may be over"
    if values:
      worst, commit = (min if kind in FLOOR_KINDS else max)(values, key=lambda v: v[0])
      if kind in (*REGRESSION_KINDS, *CHANGE_KINDS):
        usual = statistics.median(abs(value) for value, _ in values)
        text = format_regression(worst, {**check, 'limit': None}) if kind in REGRESSION_KINDS else change_text(worst, check)
        limit = check.get('limit')
        # floating point noise, next to the limit
        is_nothing = isinstance(limit, (int, float)) and usual < limit * 1e-3
        entry['usual'] = {'value': usual, 'text': '0' if is_nothing else change_text(usual, check)}
      else:
        usual = statistics.median(value for value, _ in values)
        # a median of counts can be 0.5
        text = format_value(worst, check)
        entry['usual'] = {'value': usual, 'text': f"{usual:g}" if kind not in ABSOLUTE_KINDS else format_value(usual, check)}
      entry['worst'] = {'value': worst, 'text': text, 'commit': commit}
      if advice := limit_advice(entry, check, [value for value, _ in values]):
        entry['advice'] = advice
    described.append(entry)
  return described


def limit_advice(entry: dict[str, Any], check: dict[str, Any], values: list[float]) -> str | None:
  """What to do of a limit on changes that often fails"""
  limit = check.get('limit')
  if check['kind'] not in (*REGRESSION_KINDS, *CHANGE_KINDS) or check.get('allowed_tests') or not isinstance(limit, (int, float)) or len(values) < 5:
    return None
  scale = (check.get('scale') or 1) if check.get('absolute') else 100
  text = lambda value: change_text(value / scale, check)
  worst = sorted(values, reverse=True)
  few = len(values) // 10
  if entry['failed'] > max(1, few) and math.isfinite(worst[few]):
    wider = round_up(worst[few] * scale)
    fails = sum(value * scale > wider * (1 + 1e-9) for value in values)
    return f"failed {entry['failed']} of {entry['checked']}. If those changes were fine, with {text(wider)} it would have failed {fails or 'none'}"
  return None


def never_close(entry: dict[str, Any]) -> bool:
  """Whether a limit on changes is far above the worst change seen"""
  limit, worst = entry.get('limit_value'), entry['worst']
  return entry['kind'] in (*REGRESSION_KINDS, *CHANGE_KINDS) and not entry['failed'] and entry['checked'] >= 10 and bool(worst) \
    and isinstance(limit, (int, float)) and 0 < worst['value'] * 10 < limit


def describe(results: list[Replayed], notes: list[str], branch: str, label: str, gate: GateConfig, url_of: Callable[[str, str], str]) -> dict[str, Any]:
  """What `qa gate --backtest --json` prints"""
  not_measured: dict[str, int] = {}
  for metric in (metric for replayed in results for metric in replayed.not_measured):
    not_measured[metric] = not_measured.get(metric, 0) + 1
  for count in sorted(set(not_measured.values())):
    names = ', '.join(metric for metric, times in not_measured.items() if times == count)
    notes = [*notes, f"{names}: not checked on {count} of these commits, that didn't return {'it' if ',' not in names else 'them'}."]
  counts = {verdict: sum(replayed.verdict == verdict for replayed in results) for verdict in ('pass', 'fail', 'undecidable', 'error')}
  return {
    'branch': branch, 'label': label, 'project_rules': gate.project is not None, 'counts': counts, 'notes': notes,
    'commits': [{'commit': r.id, 'reference': r.reference, 'date': r.commit.get('authored_datetime'), 'message': one_line(str(r.commit.get('message') or '').strip().split('\n')[0]),
                 'verdict': r.verdict, 'reasons': r.reasons, 'url': url_of(r.id, r.reference)} for r in results],
    'rules': rules_history(results),
  }


def table(header: list[str], rows: list[list[str]], style: Callable[[str, str], str], styles: list[str] | None = None, column: int = 0) -> list[str]:
  """Aligned columns. `styles`: how to color each row's `column`"""
  widths = [max(len(row[i]) for row in [header, *rows]) for i in range(len(header))]
  lines = [style('  '.join(cell.ljust(width) for cell, width in zip(header, widths)).rstrip(), 'title')]
  for index, row in enumerate(rows):
    cells = [cell.ljust(width) for cell, width in zip(row, widths)]
    if styles:
      cells[column] = style(cells[column], styles[index])
    lines.append('  '.join(cells).rstrip())
  return lines


VERDICTS = {'pass': 'pass', 'fail': 'FAIL', 'undecidable': 'undecidable', 'error': 'not compared'}


def render_backtest(described: dict[str, Any], style: Callable[[str, str], str] = lambda text, _: text) -> str:
  """For people. `style(text, 'pass'|'fail'|'undecidable'|'error'|'title')` colors it"""
  commits, rules = described['commits'], described['rules']
  rows = []
  for commit in commits:
    reason = one_line(commit['reasons'][0]) if commit['reasons'] else ''
    more = len(commit['reasons']) - 1
    rows.append([commit['commit'][:8], str(commit['date'] or '')[:10], one_line(commit['message'], MESSAGE_LENGTH), VERDICTS[commit['verdict']],
                 f"{reason} (and {more} more)" if more > 0 and commit['verdict'] == 'fail' else reason])
  lines = table(['Commit', 'Date', 'Message', 'Verdict', 'Why'], rows, style, [commit['verdict'] for commit in commits], column=3)
  counts = described['counts']
  words = {'pass': 'pass', 'fail': 'fail', 'undecidable': "can't be decided", 'error': "can't be compared"}
  total = f"With these rules, of {len(commits)} commit{'s' if len(commits) > 1 else ''}: " + ', '.join(f"{counts[key]} {text}" for key, text in words.items() if counts[key]) + '.'
  lines += ['', total, *described['notes']]
  if rules:
    rows = [[rule['rule'], rule['limit'], f"{rule['failed']} of {rule['checked']}" if rule['checked'] else 'never checked',
             f"{rule['worst']['text']} ({rule['worst']['commit'][:8]})" if rule['worst'] and rule['worst']['value'] and rule['worst']['text'] != 'no change' else rule['worst']['text'] if rule['worst'] else '',
             rule['usual']['text'] if rule['usual'] else ''] for rule in rules]
    lines += ['', *table(['Rule', 'Limit', 'Failed', 'Worst', 'Median change'], rows, style, ['fail' if rule['failed'] else 'pass' for rule in rules], column=2)]
    advice = [f"{rule['rule']} ({rule['limit']}) {rule['advice']}" for rule in rules if rule.get('advice')]
    if far := [rule['rule'] for rule in rules if never_close(rule)]:
      which = '; '.join(far) if len(far) <= 3 else f"{len(far)} of the rules"
      advice.append(f"No change came near the limit of {which}: a lower one would catch more.")
    if advice:
      lines += ['', *advice]
  return '\n'.join(lines)
