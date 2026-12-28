"""
What people read of the quality gate: its result as text, Markdown (job summaries, comments on pull requests), JSON, and one
line for commit statuses. It only shows the checks of gate_checks.py, and decides nothing.
"""
import re
import json
import math
from typing import Any
from collections.abc import Mapping

from .gate_config import ABSOLUTE_KINDS, CHANGE_KINDS, EXPERIMENTAL_NOTICE, FLOOR_KINDS, PER_TEST_KINDS, Rule, batches_text, section_label
from .targets import count_text


def plural(count: int, noun: str) -> str:
  return f"{count} {noun}{'' if count == 1 else 's'}"


def runs_that(count: int, one: str, several: str) -> str:
  """`1 run lost its value`, `3 runs lost their value`"""
  return f"{plural(count, 'run')} {one if count == 1 else several}"


def names_text(names: list[str], count: int | None = None) -> str:
  """`a, b, c and 4 more`: the first names, of `count`"""
  more = (count or 0) - len(names)
  return ', '.join(names) + (f" and {more} more" if more > 0 else '')


def with_more(lines: list[str], count: int) -> list[str]:
  """...on lines: `and 4 more` is the last"""
  return [*lines, f"and {count - len(lines)} more"] if count > len(lines) else lines


def describe_reruns(reruns: dict[str, Any] | None) -> list[str]:
  """Sentences about the runs that were done again: a headline, then a line per run"""
  if not reruns:
    return []
  earlier = {'after_failure': 'a failed attempt', 'after_unfinished': "an attempt that didn't finish"}
  parts = [f"{reruns[key]} passed after {what}" for key, what in earlier.items() if reruns.get(key)]
  headline = runs_that(reruns['runs'], 'was done again', 'were done again') + (f": {', '.join(parts)}" if parts else '') + '.'
  status_text = {'failed': 'failed', 'unfinished': "didn't finish", 'success': 'succeeded'}
  lines = []
  for test in reruns.get('tests') or []:
    previous = ', '.join(status_text.get(status, status) for status in test.get('previous') or [])
    attempt = f"attempt {test['attempt']}" if test.get('attempt', 1) > 1 else 'done again in place'
    lines.append(f"{test['test']}: {attempt}{' (failed)' if test.get('is_failed') else ''}{f', earlier: {previous}' if previous else ''}")
  return [headline, *with_more(lines, reruns['runs'])]


def scope_text(rule: Rule) -> str:
  """Which runs a rule checks, for people"""
  parts = []
  if rule.batch is not None:
    parts.append(f"only {batches_text(rule.batch)}")
  for what, names in (('label', rule.label), ('input', rule.input), ('configuration', rule.configuration), ('platform', rule.platform)):
    if names is not None:
      parts.append(f"only the {what}{'s' if len(names) > 1 else ''} {', '.join(names)}")
  return ', '.join(parts) or 'every run'


def scope_marker(scope: Mapping[str, Any], *more: str) -> str:
  """` [perf]`, ` [perf, vs last-release, project rule]`: what the tables add to a check's name. `scope`: a check, or a rule's to_dict()"""
  parts = [' or '.join(scope['batch'])] if scope.get('batch') else []
  parts += [f"{key} {' or '.join(scope[key])}" for key in ('input', 'configuration', 'platform') if scope.get(key)]
  parts += [f"vs {scope['reference']}"] if scope.get('reference') else []
  parts += [part for part in more if part]
  return f" [{', '.join(parts)}]" if parts else ''


def rule_label(rule: Rule, with_scope: bool = True) -> str:
  if rule.kind in PER_TEST_KINDS:
    # nothing for regressions, what most rules on each test are about
    what = {'per_test_max_change': ', max change', 'per_test_min': ', min', 'per_test_max': ', max'}.get(rule.kind, '')
    label = f"{rule.metric}, each test{what}"
  else:
    label = f"{rule.metric}, {rule.aggregate or 'median'}, {rule.kind.replace('_', ' ')}"
  if not with_scope:
    return label
  return label + scope_marker(rule.to_dict(), f"label {' or '.join(rule.label)}" if rule.label else '')


def rule_limit(rule: Rule) -> str:
  if rule.kind in ABSOLUTE_KINDS:
    return f"{rule.limit:g}"
  return format_percent(rule.limit) if rule.unit == '%' else f"{rule.limit:g} {rule.unit}".strip()


def rule_settings(rule: Rule) -> str:
  """`5%, 2 tests may be over, only warns`"""
  parts = [rule_limit(rule)]
  if rule.allowed_tests:
    parts.append(f"{rule.allowed_tests}{' of the' if isinstance(rule.allowed_tests, str) else ''} test{'' if rule.allowed_tests == 1 else 's'} may be over")
  if rule.missing_values == 'ignore':
    parts.append('missing values ignored')
  if rule.on_fail == 'warn':
    parts.append('only warns')
  return ', '.join(parts)


def describe_rules_changes(changes: list[dict[str, Any]]) -> list[str]:
  if not changes:
    return []
  verb = 'loosens' if any(change['looser'] for change in changes) else 'changes'
  return [f"This commit {verb} the gate's rules, compared with the reference's:",
          *[f"{change['text']}{' (looser)' if change['looser'] else ''}" for change in changes]]


def undecidable_reasons(batch: dict[str, Any]) -> list[str]:
  """Why a label's results can't be decided yet: the server's messages, then the checks that can't tell"""
  unknown = [c['message'] for c in batch.get('checks') or [] if c['status'] == 'unknown' and c.get('message') and c.get('on_fail') != 'warn']
  # rules often can't be checked for the same reason
  return list(dict.fromkeys([*(batch.get('messages') or []), *unknown]))


def status_description(result: dict[str, Any]) -> str:
  """One line for a commit status (GitHub keeps 140 characters)"""
  verdict = result['verdict']
  if verdict == 'undecidable' and result.get('exit_code') == 0:
    # --allow-undecidable: a green status must not look like the results are good
    return f"Undecided, nothing was checked: {undecided_why(result)}"[:140]
  for batch in result['batches']:
    failed = [c for c in batch['checks'] if c['status'] == 'fail']
    if verdict == 'fail' and failed:
      return f"fail: {describe_check(failed[0])}"[:140]
  if verdict == 'undecidable':
    return f"undecidable: {undecided_why(result)}"[:140]
  checks = sum(len(b['checks']) for b in result['batches'])
  missing = sum((b.get('missing_tests') or {}).get('count') or 0 for b in result['batches'])
  # what green alone would hide
  more = [text for text in (accepted_count(result), *(own_branch_note(b) for b in result['batches'])) if text]
  more += ["the commit loosens its rules"] if any(change['looser'] for change in result.get('rules_changes') or []) else []
  more += [f"{plural(missing, 'test')} of the reference didn't run"] if missing else []
  more += [f"warning: {describe_check(c)}" for b in result['batches'] for c in b['checks'] if c['status'] == 'warn'][:1]
  return ', '.join([f"pass: {checks} checks vs {result['reference'] or 'the reference'}", *more])[:140]


def undecided_why(result: dict[str, Any]) -> str:
  reasons = [reason for batch in result['batches'] if batch['verdict'] == 'undecidable' for reason in undecidable_reasons(batch)]
  return [*reasons, *(result.get('errors') or []), 'the reference or the runs are missing'][0]


def own_branch_note(compared: Mapping[str, Any]) -> str:
  """
  `compared with earlier commits of my-branch, not with main`, '' otherwise (own_branch, gate_checks.py). Never left out: the results
  can then drift away from the reference branch's while every commit passes.
  """
  own = compared.get('own_branch')
  return f"compared with earlier commits of {own['branch']}, not with {own['reference_branch']}" if own else ''


def format_value(value: float | None, check: dict[str, Any]) -> str:
  if value is None:
    return ''
  if check.get('kind') in COUNT_KINDS:
    return str(value)
  scaled = value * (check.get('scale') or 1)
  text = f"{scaled:,.0f}" if abs(scaled) >= 10_000 else f"{scaled:.4g}"
  return f"{text}{check.get('suffix') or ''}"


def format_regression(regression: float | None, check: dict[str, Any]) -> str:
  if regression is None:
    return ''
  if check.get('absolute'):
    return f"{format_in_unit(regression, check)} {'worse' if regression > 0 else 'better'}" if regression else 'no change'
  if math.isinf(regression):
    return 'worse (reference: 0)' if regression > 0 else 'better (reference: 0)'
  limit, digits = check.get('limit'), 1
  if check.get('kind') in ('max_regression', 'per_test_max_regression') and isinstance(limit, (int, float)) and regression > limit:
    # over by a little: `5.0% worse` with a limit of 5% would look like a mistake
    while digits < 6 and round(regression * 100, digits) <= limit * 100:
      digits += 1
  elif abs(regression) < 0.0005:
    return 'no change'
  return f"{abs(regression):.{digits}%} {'worse' if regression > 0 else 'better'}"


def format_in_unit(value: float, check: dict[str, Any]) -> str:
  """How much it changed, in the metric's unit: `4.7 dB`, `2 pts` for percentages"""
  suffix = ' pts' if (check.get('suffix') or '').strip() == '%' else check.get('suffix')
  text = format_value(abs(value), {**check, 'suffix': suffix})
  return '1 pt' if text == '1 pts' else text


def format_change(change: float | None) -> str:
  """A change that isn't better or worse. With its digits: limits on those can be tiny. None: from a reference of 0"""
  if change is None:
    return 'changed (reference: 0)'
  if change == 0:
    return 'no change'
  size = abs(change) * 100
  return f"{f'{size:,.0f}' if size >= 1000 else f'{size:.3g}'}% {'higher' if change > 0 else 'lower'}"


def check_change(check: dict[str, Any], test: dict[str, Any] | None = None) -> str:
  """The Change column, or how much a test over the limit changed"""
  changed = check if test is None else test
  if check['kind'] not in CHANGE_KINDS and not check.get('direction_unknown'):
    text = format_regression(changed.get('regression'), check)
  elif delta := changed.get('delta'):
    text = f"{format_in_unit(delta, check)} {'higher' if delta > 0 else 'lower'}"
  else:
    text = format_change(changed['change']) if 'change' in changed else ''
  tolerated = test is None and check.get('within_tolerance') and text not in ('', 'no change')
  return f"{text}, within tolerance" if tolerated else text


def format_percent(fraction: float) -> str:
  return f"{fraction * 100:.6g}%"


# What the checks that aren't about a metric are about
CHECK_NAMES = {
  'max_failed_runs': 'failed runs',
  'max_missed_runs': 'runs that miss their targets',
  'max_missing_tests': "tests of the reference that didn't run",
  'require_bit_accuracy': 'bit accuracy',
  'rules': "the gate's rules",
  'expect_batches': 'batches with runs',
}
COUNT_KINDS = ('max_failed_runs', 'max_missed_runs', 'max_missing_tests')


def check_name(check: dict[str, Any]) -> str:
  if check['kind'] in CHECK_NAMES:
    return CHECK_NAMES[check['kind']]
  return f"{check['metric']}, {'each test' if check['kind'] in PER_TEST_KINDS else check.get('aggregate') or 'median'}"


def check_label(check: dict[str, Any]) -> str:
  """What a check is about. Those the project's owners set in the web app say so: no commit can change them."""
  worst = ''
  if check['kind'] in PER_TEST_KINDS and check.get('worst'):
    either_way = check['kind'] in CHANGE_KINDS or check.get('direction_unknown')
    worst = f" ({'moved most' if either_way else 'worst'}: {check['worst']['test']})"
  # Rules for some labels only are in those labels' tables: they don't need saying
  return check_name(check) + worst + scope_marker(check, 'project rule' if check.get('source') == 'project' else '')


def check_limit(check: dict[str, Any]) -> str:
  allowed = check.get('allowed_count')
  return limit_text(check) if allowed is None else f"{limit_text(check)}, {plural(allowed, 'test')} may be over"


def limit_text(check: dict[str, Any]) -> str:
  kind = check['kind']
  if kind in COUNT_KINDS:
    return f"at most {check['limit']}"
  if kind in FLOOR_KINDS:
    return f"at least {format_value(check['limit'], check)}"
  if kind in ABSOLUTE_KINDS:
    return f"at most {format_value(check['limit'], check)}"
  if kind == 'rules':
    return "not looser than the reference's"
  if kind == 'expect_batches':
    return f"runs from {', '.join(check['limit'])}"
  if kind == 'require_bit_accuracy':
    return 'identical outputs, none missing' if check.get('strict') else 'identical outputs'
  change = format_in_unit(check['limit'], check) if check.get('absolute') else format_percent(check['limit'])
  if kind in CHANGE_KINDS:
    return f"±{change}"
  better = 'lower' if check.get('smaller_is_better') else 'higher'
  return f"{change} worse{f' ({better} is better: a guess from its name)' if check.get('direction_guessed') else ''}"


def check_new(check: dict[str, Any]) -> str:
  if check['kind'] == 'rules':
    looser = check.get('looser') or []
    return f"{len(looser)} looser" if looser else ('' if check['status'] == 'unknown' else 'not looser')
  if check['kind'] == 'expect_batches':
    return f"{check['new']} of {len(check['limit'])}" if check.get('new') is not None else ''
  if check['kind'] == 'require_bit_accuracy':
    if check['status'] == 'unknown':
      return f"{check.get('unavailable', '?')} runs not compared"
    return f"{check.get('differing', check.get('mismatched', 0))} of {check.get('checked', 0)} runs differ"
  value = format_value(check.get('new'), check)
  run = check.get('new_run')
  # which run broke the rule. Not when it passes: any run may have the value, like the 0 of a 0/1 metric
  if not run or check['status'] not in ('fail', 'accepted'):
    return value
  others = f" and {plural(run['others'], 'other')}" if run.get('others') else ''
  return f"{value} ({run['test']}{others})"


def limit_exceeded(check: dict[str, Any]) -> bool:
  """Whether the numbers break the limit. Checks also fail for the values that are gone (`lost_values`)"""
  return check.get('limit_exceeded', check['status'] in ('fail', 'warn', 'accepted'))


def describe_check(check: dict[str, Any]) -> str:
  """One line, for statuses and messages"""
  lost = lost_text(check)
  if check.get('message'):
    return f"{check['message']}, and {lost}" if lost else check['message']
  if lost and not limit_exceeded(check):
    return f"{check_label(check)}: {lost}"
  new, ref = check_new(check), check.get('ref')
  has_ref = ref is not None and check['kind'] not in ('max_failed_runs', 'max_missed_runs')
  what = check_change(check) or f"{new}{f' vs {format_value(ref, check)}' if has_ref else ''}"
  if check_change(check) and check.get('new_run'):
    what += f", {new}"
  others = (check.get('over_limit') or 0) - 1 if check['kind'] in PER_TEST_KINDS else 0
  more = f", {plural(others, 'other test')} over" if others > 0 else ''
  return f"{check_label(check)}: {what}{more}{f', and {lost}' if lost else ''} (limit: {check_limit(check)})"


def lost_text(check: dict[str, Any]) -> str:
  lost = check.get('lost_values')
  # limits on values only say it (note_lines): they're about the commit alone
  if not lost or check['kind'] in ABSOLUTE_KINDS:
    return ''
  if lost.get('diverged') == lost['count']:
    return f"{plural(lost['count'], 'run')} ended NaN or infinite"
  return runs_that(lost['count'], 'lost its value', 'lost their value')


# What to read first
STATUS_ORDER = ('fail', 'warn', 'unknown', 'accepted', 'skip', 'pass')


def by_status(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
  """The failures first, else in the order of the rules"""
  return sorted(checks, key=lambda check: STATUS_ORDER.index(check['status']))


def check_reasons(check: dict[str, Any]) -> list[str]:
  """What the numbers of a check don't say"""
  reasons = [check['message']] if check.get('message') else []
  if check['kind'] in PER_TEST_KINDS and (check.get('over_limit') or 0) > 1:
    reasons.append(f"{check['over_limit']} of {check['tests_compared']} tests are over")
  if lost := lost_text(check):
    reasons.append(lost)
  return reasons


def check_reference(check: dict[str, Any]) -> str:
  return '' if check['kind'] in (*ABSOLUTE_KINDS, 'require_bit_accuracy', 'rules', 'expect_batches') else format_value(check.get('ref'), check)


# Each status in the text's table. What people accepted says who
RESULTS = {'pass': 'pass', 'fail': 'FAIL', 'warn': 'warning', 'skip': 'skipped', 'unknown': 'unknown'}


def table_rows(batch: dict[str, Any]) -> list[list[str]]:
  rows = []
  for check in by_status(batch['checks']):
    result, reasons = accepted_text(check) if check['status'] == 'accepted' else RESULTS[check['status']], ', '.join(check_reasons(check))
    if reasons:
      result = f"{reasons}. {result[0].upper()}{result[1:]}" if check['status'] == 'accepted' else f"{result}: {reasons}"
    rows.append([check_label(check), check_new(check), check_reference(check), check_change(check), check_limit(check), result])
  return rows


def test_change(check: dict[str, Any], test: dict[str, Any]) -> str:
  """What we say of a test we list: `20.0% worse, 25 dB → 20 dB`, or its value"""
  if 'value' in test:
    return format_value(test['value'], check)
  has_both = test.get('new') is not None and test.get('ref') is not None
  values = f", {format_value(test['ref'], check)} → {format_value(test['new'], check)}" if has_both else ''
  return f"{check_change(check, test)}{values}"


def over_limit_lines(check: dict[str, Any]) -> list[str]:
  """
  The runs that break a rule, the worst first. When it's their median (or mean...) that breaks it, those to open first.
  Limits on values: only when there are several, the table names one.
  """
  name = f"{check['metric']}{scope_marker(check)}"
  if worst := check.get('worst_tests'):
    runs = [f"{test['test']} ({format_value(test['value'], check) if 'value' in test else check_change(check, test)})" for test in worst]
    return [f"{name}, {check.get('aggregate') or 'median'}: start with {', '.join(runs)}"]
  # when they pass, a note says it (over_limit_note)
  if check['kind'] not in PER_TEST_KINDS and check['status'] == 'pass':
    return []
  tests = check.get('over_limit_tests') or []
  if len(tests) == 1 and 'value' in tests[0]:
    return []
  return with_more([f"{name} on {test['test']}: {test_change(check, test)}" for test in tests], check.get('over_limit') or 0)


def lost_values_lines(checks: list[dict[str, Any]]) -> list[str]:
  """The runs that don't return a metric that their reference run has. Several rules on a metric say it once"""
  lines: dict[str, str] = {}
  # the rules that fail for them first: limits on values only say that they don't see them
  for check in sorted(checks, key=lambda check: check['kind'] in ABSOLUTE_KINDS):
    lost = check.get('lost_values')
    if not lost:
      continue
    runs = [f"{test['test']} (was {format_value(test['ref'], check)})" if test.get('ref') is not None else test['test'] for test in lost['tests']]
    diverged = lost.get('diverged') == lost['count']
    what = f"{check['metric']}{scope_marker(check)}: {'ended' if diverged else 'missing,'} NaN or infinite on {names_text(runs, lost['count'])}"
    # one that diverged isn't something to ignore
    then = '' if diverged else ". Limits on values don't check them" if check['kind'] in ABSOLUTE_KINDS else \
      '. If some runs may not return it, write `missing_values: ignore` in the rule'
    lines.setdefault(what, what + then)
  return list(lines.values())


def note_lines(checks: list[dict[str, Any]]) -> list[str]:
  """The checks' notes. What several say is said once"""
  notes: dict[str, list[dict[str, Any]]] = {}
  for check in checks:
    if check.get('note'):
      notes.setdefault(check['note'], []).append(check)
  def line(note: str, about: list[dict[str, Any]]) -> str:
    check = about[0]
    if len(about) > 1 or note.startswith(f"{check['metric']}:"):
      return note
    return f"{check_label(check) if check['metric'] is None else check_name(check) + scope_marker(check)}: {note}"
  lines = [line(note, about) for note, about in notes.items()]
  # rules on the same runs compare about the same ones, those that have the metric: said once, for the most runs
  widest: dict[str, dict[str, Any]] = {}
  for check in checks:
    scope = scope_marker(check)
    if check.get('compared_with_others') and check['tests_compared'] > widest.get(scope, {'tests_compared': 0})['tests_compared']:
      widest[scope] = check
  return [*lines, *[f"{scope.strip()}{' ' if scope else ''}{check['compared_with_others']}" for scope, check in widest.items()]]


def tests_lines(batch: dict[str, Any]) -> list[str]:
  """The tests that only one side has: limits on changes can't see them"""
  def names(tests: dict[str, Any]) -> str:
    return names_text([test['test'] for test in tests['tests']], tests['count'])
  lines = []
  if missing := (batch.get('missing_tests') or {}).get('count'):
    lines.append(f"{plural(missing, 'test')} of the reference didn't run: {names(batch['missing_tests'])}")
  if new := (batch.get('new_tests') or {}).get('count'):
    if new == ((batch.get('commit') or {}).get('runs') or {}).get('total'):
      lines.append("No test in common with the reference. If inputs or configurations were renamed, nothing says whether results changed: "
                   "compare them yourself")
    else:
      which = f" ({names(batch['new_tests'])})" if new <= 3 else ''
      lines.append(f"{plural(new, 'test')} {'is' if new == 1 else 'are'} new{which}: limits on changes don't check {'it' if new == 1 else 'them'}")
  return lines


def details_lines(batch: dict[str, Any]) -> list[str]:
  """What's under the table: which tests break which rule, one line per reason, the failures first"""
  checks = by_status(batch['checks'])
  lines = lost_values_lines(checks)
  # a limit on each test already names them
  about = lambda check: (check['metric'], check['kind'] in ABSOLUTE_KINDS, scope_marker(check))
  listed = {about(check) for check in checks if check['kind'] in PER_TEST_KINDS and check.get('over_limit_tests')}
  for check in checks:
    if not (check.get('worst_tests') and about(check) in listed):
      lines += over_limit_lines(check)
    lines += [f"{test['test']}: {', '.join(test['files'] or [])}" for test in check.get('differing_tests') or []]
    lines += missed_tests_lines(check)
    if failed := check.get('failed_tests'):
      lines.append(f"failed: {names_text([test['test'] for test in failed], check['new'])}")
  return [*lines, *note_lines(checks)]


def missed_tests_lines(check: dict[str, Any]) -> list[str]:
  """Which runs miss their targets, and why"""
  tests = check.get('missed_tests')
  return with_more([f"{test['test']}: {test['reason']}" for test in tests], check['new']) if tests else []


# ---------------------------------------------------------------------------- what people accepted (gate_accept.py)

def accepted_text(check: Mapping[str, Any]) -> str:
  """`accepted up to 3.2% by alice: needed for the denoiser`"""
  accepted = check['accepted']
  return f"accepted {accepted['direction']} to {accepted['up_to']} by {accepted['by']}: {accepted['reason']}"


def accepted_count(result: Mapping[str, Any]) -> str:
  """`1 regression accepted by alice`, '' without any"""
  checks = [check for batch in result['batches'] for check in batch['checks'] if check['status'] == 'accepted']
  people = list(dict.fromkeys(check['accepted']['by'] for check in checks))
  return f"{plural(len(checks), 'regression')} accepted by {', '.join(people[:3])}{' and others' if len(people) > 3 else ''}" if checks else ''


def verdict_title(verdict: str, accepted: int) -> str:
  """`pass, with 1 regression accepted`"""
  return f"{verdict}, with {plural(accepted, 'regression')} accepted" if accepted else verdict


def count_accepted(batches: list[dict[str, Any]]) -> int:
  return sum(check['status'] == 'accepted' for batch in batches for check in batch['checks'])


def refused_lines(result: Mapping[str, Any]) -> list[tuple[str, str | None]]:
  """Which `/qa accept` weren't accepted and why, with the link to each"""
  acceptances = result.get('acceptances') or {}
  if acceptances.get('error'):
    return [(f"Nothing could be accepted: {acceptances['error']}", None)]
  lines = [(f"The `/qa accept` of {refusal['by']} wasn't accepted: {refusal['why']}", refusal['url']) for refusal in acceptances.get('refused') or []]
  more = (acceptances.get('refused_count') or 0) - len(lines)
  return [*lines, *([(f"and {more} more", None)] if more > 0 else [])]


# Lines to copy, per label
MAX_PROPOSED = 20


def proposals(batch: Mapping[str, Any]) -> list[tuple[str, list[str]]]:
  """The lines that accept what failed, for people to copy: [(who can, lines)]"""
  groups = []
  for who in ('write', 'others'):
    accept = [check['accept'] for check in batch['checks'] if (check.get('accept') or {}).get('who') == who]
    commands = list(dict.fromkeys(a['command'] for a in accept))
    if commands:
      more = f" ({len(commands) - MAX_PROPOSED} more aren't shown)" if len(commands) > MAX_PROPOSED else ''
      whose = f" and didn't open the {accept[0]['kind']}" if who == 'others' else ''
      # nothing starts a pipeline of GitLab when someone comments
      then = " Then run the gate's job again." if accept[0]['forge'] == 'GitLab' else ''
      groups.append((f"If it's worth it, someone who can {accept[0]['can']}{whose} can accept {'it' if len(commands) == 1 else 'each'}: "
                     f"comment on {' or '.join(accept[0]['on'])} with its line, and say why{more}.{then}", commands[:MAX_PROPOSED]))
  return groups


def markdown_code_block(lines: list[str]) -> list[str]:
  """...that what's in it can't close"""
  fence = '`' * max(3, 1 + max((len(ticks) for line in lines for ticks in re.findall('`+', line)), default=0))
  return [fence, *lines, fence]


# What reviewers should know, in a comment that is too long for its lists of tests
MAX_NOTES = 10
HEADER = ['Check', 'New', 'Reference', 'Change', 'Limit', 'Result']


def batch_title(batch: dict[str, Any], project: str) -> str:
  commit = batch.get('commit') or {}
  reference = batch.get('reference') or {}
  label = 'CI' if section_label(batch['batch']) == 'default' else batch['batch']
  if batch.get('status') == 'missing' and not reference and not commit.get('runs'):
    # we have no comparison: its message says why
    return f"{project} {(commit.get('id') or '')[:10]}, batch {label}"
  requested = reference.get('requested') or ''
  if reference.get('id'):
    ref = reference['id'][:10] if reference.get('type') == 'commit' else f"{requested} ({reference['id'][:10]})"
  else:
    ref = f"{requested} (not found)"
  runs = commit.get('runs') or {}
  # said even when max_missed_runs isn't set: it doesn't change the verdict. Older servers don't say
  missed = f", {count_text(runs['missed'])}" if runs.get('missed') else ''
  return f"{project} {(commit.get('id') or '')[:10]} vs {ref}, batch {label}: {runs.get('total', 0)} runs, {runs.get('failed', 0)} failed{missed}"


def other_errors(result: dict[str, Any]) -> list[str]:
  """The errors that no label's results say"""
  said = {message for batch in result['batches'] for message in batch.get('messages') or []}
  return [error for error in result.get('errors') or [] if error not in said]


def branch_notes(batch: dict[str, Any]) -> list[str]:
  """What the label's results are compared with, when it isn't what people expect, then the references that rules have of their own"""
  others = [f"rules vs {name}: {note}" for name, reference in (batch.get('references') or {}).items() if (note := own_branch_note(reference))]
  return [note for note in (own_branch_note(batch), *others) if note]


def sentence(text: str) -> str:
  return f"{text[:1].upper()}{text[1:]}."


def render_text(result: dict[str, Any]) -> str:
  lines = [f"Quality gate: {verdict_title(result['verdict'].upper(), count_accepted(result['batches']))}"]
  lines += [f"  {error}" for error in other_errors(result)]
  for batch in result['batches']:
    lines += ['', batch_title(batch, result['project'])]
    lines += [f"  {sentence(note)}" for note in branch_notes(batch)]
    lines += [f"  {message}" for message in batch.get('messages') or []]
    if batch.get('glance'):
      lines.append(f"  What changed: {batch['glance']}")
    rows = table_rows(batch)
    if rows:
      widths = [max(len(r[i]) for r in [HEADER, *rows]) for i in range(len(HEADER))]
      for row in [HEADER, *rows]:
        lines.append('  ' + '  '.join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip())
    lines += [f"    {line}" for line in details_lines(batch)]
    lines += [f"  {line}" for line in tests_lines(batch)]
    for who, commands in proposals(batch):
      lines += [f"  {who}", *[f"    {command}" for command in commands]]
    reruns = describe_reruns(batch.get('reruns'))
    if reruns:
      lines += [f"  {reruns[0]}", *[f"    {line}" for line in reruns[1:]]]
    if batch.get('url'):
      lines.append(f"Metrics diff: {batch['url']}")
    lines += [f"Metrics diff vs {name}: {reference['url']}" for name, reference in (batch.get('references') or {}).items() if reference.get('url')]
  changes = describe_rules_changes(result.get('rules_changes') or [])
  if changes:
    lines += ['', changes[0], *[f"  {line}" for line in changes[1:]]]
  if refused := refused_lines(result):
    lines += ['', *[f"{text}{f' ({url})' if url else ''}" for text, url in refused]]
  return '\n'.join(lines)


# Our texts put commands in code spans (`qa batch perf`): kept, inert. Elsewhere, names come from users (tests,
# metrics, labels, batches) or the server (messages): no Markdown or HTML of theirs may render.
CODE_SPAN = re.compile(r'`[^`]+`')
# Outside code spans, what could render as something else than text: HTML (comments that hide what follows, tags),
# entities, emphasis, links and images, the cells' separator, the backslash that would escape ours
MARKDOWN_SPECIAL = re.compile(r'[\\`*~|&<>]|\]\(|\]\[|!\[|(?<![0-9A-Za-z])_|_(?![0-9A-Za-z])')
# What GitHub and GitLab make links, emojis or changes of, and that a backslash doesn't stop on both: @name #12 !12 $12 %12 %v1.0 GH-12
# GL-12 [issue:12] [[page]] :smile: {+added+} {-removed-}. A mention notifies people, a link to an issue also writes in it
REFERENCES = re.compile(r'@|[#!$](?=\d)|%(?=[\w"])|\bG[HL]-(?=\d)|\[(?=\[|\w+:)|:(?=(?:100|1234|[\w+-]*[A-Za-z+-][\w+-]*):)|\{(?=[+-])')
HTML_ENTITIES = {'&': '&amp;', '<': '&lt;', '>': '&gt;'}


def escape_markdown(text: str) -> str:
  def escape(match: Any) -> str:
    special = match.group(0)
    if special in HTML_ENTITIES:
      return HTML_ENTITIES[special]
    # `](`: escaping the second character is enough to keep it from being a link
    return f"{special[0]}\\{special[1]}" if len(special) == 2 else f"\\{special}"
  # a zero-width space inside: entities wouldn't do, the forges look in the rendered text
  return MARKDOWN_SPECIAL.sub(escape, REFERENCES.sub('\\g<0>\u200b', text)).replace('\u200b', '&#8203;')


def markdown_text(text: Any) -> str:
  """
  Text in one line of Markdown, as it is: whatever a test, metric, label name or a server's message has, it can't
  break a table, open an HTML comment that hides what follows, forge our sections' markers, link elsewhere, or
  notify people. Our texts' code spans (`qa batch perf`) stay code: nothing renders in them.
  """
  text = re.sub(r'[\r\n]+', ' ', str(text))
  parts, start = [], 0
  for match in CODE_SPAN.finditer(text):
    parts.append(escape_markdown(text[start:match.start()]))
    # in tables, `|` would still end the cell
    parts.append(match.group(0).replace('|', '\\|'))
    start = match.end()
  parts.append(escape_markdown(text[start:]))
  return ''.join(parts)


ICONS = {'pass': '✅', 'fail': '❌', 'undecidable': '⏳', 'warn': '⚠️', 'unknown': '❔', 'accepted': '☑️', 'skip': '➖'}


def markdown_title(verdict: str, accepted: int) -> str:
  return f"### {ICONS[verdict]} Quality gate: {verdict_title(verdict, accepted)}"


def markdown_summary(batch: dict[str, Any]) -> list[str]:
  """What failed, in a line: it's what the inbox shows of the forge's email"""
  failed = [check for check in batch['checks'] if check['status'] == 'fail']
  if not failed:
    return []
  def said(check: dict[str, Any]) -> str:
    result = check_change(check) or ', '.join(check_reasons(check)) or check_new(check)
    return f"**{markdown_text(check['metric'] or check_label(check))}** {markdown_text(result)}".strip()
  names = names_text([said(check) for check in failed[:3]], len(failed))
  return [f"{len(failed)} of {plural(len(batch['checks']), 'check')} failed: {names}", '']


def markdown_table(checks: list[dict[str, Any]]) -> list[str]:
  """Few columns, with lines in the cells: people read it on phones, and in emails"""
  lines = ['| | Check | Result | Limit |', '|---|---|---|---|']
  for check in checks:
    metric, label = check['metric'] or '', check_label(check)
    about = label.removeprefix(metric).removeprefix(', ') if metric else ''
    new, ref, change = check_new(check), check_reference(check), check_change(check)
    result = [change or new, f"{ref} → {new}" if change and ref else '', *check_reasons(check),
              accepted_text(check) if check['status'] == 'accepted' else '']
    result = [markdown_text(text) for text in result if text]
    if check['status'] in ('fail', 'warn') and result:
      result[0] = f"**{result[0]}**"
    name = f"**{markdown_text(metric or label)}**{f'<br>{markdown_text(about)}' if about else ''}"
    cells = [ICONS[check['status']], name, '<br>'.join(result), markdown_text(check_limit(check))]
    lines.append(f"| {' | '.join(cells)} |")
  return [*lines, '']


def markdown_section(batch: dict[str, Any], project: str, details: bool = True) -> list[str]:
  """The Markdown of one label's results: what failed, the table, what reviewers should know, then the checks that pass. `details`:
  the lists of tests, which a long comment leaves out first"""
  links = [f"**[Open the Metrics diff]({batch['url']})**"] if batch.get('url') else []
  links += [f"[vs {markdown_text(name)}]({reference['url']})" for name, reference in (batch.get('references') or {}).items() if reference.get('url')]
  lines = [*markdown_summary(batch), *([' · '.join(links), ''] if links else []), f"<sub>{markdown_text(batch_title(batch, project))}</sub>", '']
  for note in branch_notes(batch):
    lines += [markdown_text(sentence(note)), '']
  lines += [f"- {markdown_text(message)}" for message in batch.get('messages') or []]
  if batch.get('messages'):
    lines.append('')
  if batch.get('glance'):
    lines += [f"What changed: {markdown_text(batch['glance'])}", '']
  if not details and (about_tests := tests_lines(batch) + note_lines(by_status(batch['checks']))):
    # Before the table: it may be cut. A commit that returns many metrics, for a rule on a pattern, doesn't hide that most tests didn't run
    more = [f"and {len(about_tests) - MAX_NOTES} more"] if len(about_tests) > MAX_NOTES else []
    lines += [*[f"- {markdown_text(line)}" for line in [*about_tests[:MAX_NOTES], *more]], '']
  checks = by_status(batch['checks'])
  passed = [check for check in checks if check['status'] in ('pass', 'skip')]
  if len(passed) < len(checks):
    lines += markdown_table([check for check in checks if check not in passed])
  # always which tests are missing: no limit may be there to say it
  if details and (about_tests := [*details_lines(batch), *tests_lines(batch)]):
    lines += [*[f"- {markdown_text(line)}" for line in about_tests], '']
  reruns = describe_reruns(batch.get('reruns'))
  if reruns:
    lines += [f"🔁 {markdown_text(reruns[0])}", *([f"- {markdown_text(line)}" for line in reruns[1:]] if details else []), '']
  for who, commands in proposals(batch):
    # `who` is our words and the pull requests' numbers, which the forge makes links of
    lines += [who, *markdown_code_block(commands), '']
  if passed:
    # last: when the comment is too long, it's what is cut
    skipped = sum(check['status'] == 'skip' for check in passed)
    summary = f"{ICONS['pass']} {plural(len(passed) - skipped, 'check')} passed{f', {skipped} skipped' if skipped else ''}"
    lines += [f"<details{' open' if len(passed) == len(checks) else ''}><summary>{summary}</summary>", '', *markdown_table(passed), '</details>', '']
  return lines


def markdown_rules_changes(result: dict[str, Any]) -> list[str]:
  changes = describe_rules_changes(result.get('rules_changes') or [])
  if not changes:
    return []
  return [f"⚠️ **{markdown_text(changes[0])}**", *[f"- {markdown_text(line)}" for line in changes[1:]], '']


def markdown_refused(result: dict[str, Any]) -> list[str]:
  """`url` was checked when it was read: comment_url (gate_accept.py)"""
  lines = [f"- {markdown_text(text)}{f' ([comment]({url}))' if url else ''}" for text, url in refused_lines(result)]
  return [*lines, ''] if lines else []


def render_markdown(result: dict[str, Any]) -> str:
  lines = [markdown_title(result['verdict'], count_accepted(result['batches'])), '']
  lines += [f"- {markdown_text(error)}" for error in other_errors(result)]
  for batch in result['batches']:
    lines += markdown_section(batch, result['project'])
  lines += [*markdown_refused(result), *markdown_rules_changes(result)]
  lines.append(f"<sub>{EXPERIMENTAL_NOTICE}</sub>")
  return '\n'.join(lines) + '\n'


def json_safe(value: Any) -> Any:
  """JSON has no Infinity: a regression vs a reference of 0 is null"""
  if isinstance(value, float) and not math.isfinite(value):
    return None
  if isinstance(value, dict):
    return {k: json_safe(v) for k, v in value.items()}
  if isinstance(value, (list, tuple)):
    return [json_safe(v) for v in value]
  return value


def render(result: dict[str, Any], output_format: str) -> str:
  if output_format == 'json':
    return json.dumps(json_safe(result), indent=2, allow_nan=False)
  if output_format == 'markdown':
    return render_markdown(result)
  return render_text(result)
