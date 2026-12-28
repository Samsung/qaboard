"""
What the quality gate's rules do, in plain sentences, from what qaboard.yaml or the project's owners wrote: `qa gate --explain`
and `--init`. The web app's rule editor says the same ones, `rule_sentence` in webapp/src/projectAdmin/rules.js. Both are
tested on tests/fixtures/gate-sentences.json: change one, change the other.
"""
import re
from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Any

from .gate_config import ABSOLUTE_KINDS, PER_TEST_KINDS, RULE_KINDS, RULE_SCOPES, is_pattern
from .tolerance import split_unit

AGGREGATE_WORDS = {
  'median': 'the median of', 'mean': 'the mean of', 'geomean': 'the geometric mean of', 'sum': 'the sum of',
  'min': 'the lowest', 'max': 'the highest',
}
# How a metric is shown and which way is better: {smaller_is_better, suffix, scale}, as the server's comparisons have it
InfoOf = Callable[[str], Mapping[str, Any] | None]


def number_text(value: float) -> str:
  """A number like JavaScript prints it, without the noise of floating point: 7, 0.1, 1e-7"""
  value = float(f"{value:.10g}")
  if value == int(value) and abs(value) < 1e21:
    return str(int(value))
  if abs(value) >= 1e-6:
    return format(Decimal(repr(value)), 'f')
  return re.sub(r'e-0*', 'e-', repr(value))


def as_text(value: Any) -> str:
  if isinstance(value, (int, float)) and not isinstance(value, bool):
    return number_text(value)
  return '' if value is None else str(value).strip()


def as_number(text: str) -> float | None:
  try:
    return float(text)
  except ValueError:
    return None


def names_of(value: Any) -> list[str]:
  """A rule's metrics or scopes, a name or a list"""
  return [name for item in (value if isinstance(value, list) else [value]) if (name := as_text(item))]


def or_list(names: list[str]) -> str:
  return f"{', '.join(names[:-1])} or {names[-1]}" if len(names) > 1 else (names[0] if names else '…')


def aggregate_words(aggregate: str) -> str:
  if aggregate in AGGREGATE_WORDS:
    return AGGREGATE_WORDS[aggregate]
  number = aggregate.removeprefix('p')
  suffix = 'th' if '.' in number or re.fullmatch(r'1\d', number) else {'1': 'st', '2': 'nd', '3': 'rd'}.get(number[-1:], 'th')
  return f"the {number}{suffix} percentile of"


def limit_words(kind: str, limit: Any, info: Mapping[str, Any]) -> str:
  """The limit with the metric's unit. A number compared with the reference isn't a percentage: said when no unit shows it"""
  text, number = as_text(limit), as_number(as_text(limit))
  if not text:
    return '…'
  if number is None:
    return text
  suffix, scaled = str(info.get('suffix') or ''), number_text(number * (info.get('scale') or 1))
  if kind in ABSOLUTE_KINDS:
    return f"{scaled}{suffix}"
  # percentages change by points
  return f"{scaled}{' pts' if suffix.strip() == '%' else suffix}" if suffix.strip() else f"{scaled} (a value, not a %)"


def rule_scope(rule: Mapping[str, Any]) -> list[str]:
  parts = []
  for scope in RULE_SCOPES:
    names = names_of(rule.get(scope))
    if names and scope == 'batch':
      parts.append(' or '.join(f"qa batch {name}" for name in names))
    elif names:
      parts.append(f"the {scope}{'s' if len(names) > 1 else ''} {', '.join(names)}")
  return parts


def limit_sentence(rule: Mapping[str, Any], kind: str, info_of: InfoOf) -> str:
  """
  What one of the limits of a rule does: "Fails when any test's latency_p99 is more than 10% worse (higher) than in the
  reference, but for up to 2 tests."
  """
  metrics = names_of(rule.get('metric'))
  infos = [] if any(is_pattern(metric) for metric in metrics) else [info_of(metric) or {} for metric in metrics]
  directions = {info.get('smaller_is_better') for info in infos}
  worse = 'worse (higher)' if directions == {True} else 'worse (lower)' if directions == {False} else 'worse'
  limit, per_test = limit_words(kind, rule.get(kind), infos[0] if len(infos) == 1 else {}), kind in PER_TEST_KINDS
  subject = "any test's" if per_test else aggregate_words(rule.get('aggregate') or 'median')
  reference = as_text(rule.get('reference')) or 'the reference'
  try:
    is_zero = split_unit(as_text(rule.get(kind)))[0] == 0
  except ValueError:
    is_zero = False
  over = {
    'max_regression': f"is {worse} than in {reference}" if is_zero else f"is more than {limit} {worse} than in {reference}",
    'max_change': f"isn't the same as in {reference}" if is_zero else f"changes by more than {limit} from {reference}, up or down",
    'min': f"is under {limit}",
    'max': f"is over {limit}",
  }[kind.removeprefix('per_test_')]
  allowed, but = as_text(rule.get('allowed_tests')), ''
  if per_test and allowed and as_number(allowed) != 0:
    but = f", but for up to {allowed} {'of the tests' if allowed.endswith('%') else 'test' if as_number(allowed) == 1 else 'tests'}"
  sentences = [f"{'Warns, without failing,' if rule.get('on_fail') == 'warn' else 'Fails'} when {subject} {or_list(metrics)} {over}{but}."]
  if rule.get('missing_values') == 'ignore':
    # limits on values fail only for those that ended NaN or infinite
    sentences.append('Tests may end NaN or infinite.' if kind in ABSOLUTE_KINDS else 'Tests may stop returning it.')
  if scope := rule_scope(rule):
    sentences.append(f"Only for {', '.join(scope)}.")
  return ' '.join(sentences)


def rule_sentences(rule: Mapping[str, Any], info_of: InfoOf) -> list[str]:
  """...a sentence per limit"""
  return [limit_sentence(rule, kind, info_of) for kind in RULE_KINDS if kind in rule]


def other_checks(gate: Mapping[str, Any], failed_runs_default: int | None = None) -> list[str]:
  """What `gate:`, or the project's settings, check besides the metrics. `failed_runs_default`: max_failed_runs when it isn't there"""
  sentences = []
  expect = gate.get('expect_batches')
  for label, batches in (expect.items() if isinstance(expect, dict) else [('*', expect)]):
    if names := names_of(batches):
      where = '' if label == '*' else f" with the label {label}"
      sentences.append(f"Waits until there are runs of {' and '.join(f'qa batch {name}' for name in names)}{where}.")
  failed = gate.get('max_failed_runs', failed_runs_default)
  if failed is not None:
    sentences.append('Fails when a run fails.' if failed == 0 else f"Fails when more than {failed} {'runs fail' if failed > 1 else 'run fails'}.")
  elif 'max_failed_runs' in gate and failed_runs_default is not None:
    sentences.append("Doesn't fail when runs fail (max_failed_runs: null).")
  missed = gate.get('max_missed_runs')
  if missed is not None:
    sentences.append('Fails when a run misses its targets.' if missed == 0 else
                     f"Fails when more than {missed} {'runs miss their' if missed > 1 else 'run misses its'} targets.")
  missing = gate.get('max_missing_tests')
  if missing is not None:
    sentences.append("Fails when a test of the reference didn't run." if missing == 0 else
                     f"Fails when more than {missing} test{'s' if missing > 1 else ''} of the reference didn't run.")
  if bit_accuracy := gate.get('require_bit_accuracy'):
    which = 'or some are missing' if bit_accuracy == 'strict' else 'among those both have'
    sentences.append(f"Fails when a run's output files differ from the reference's, {which}.")
  return sentences
