"""
The quality gate's configuration: the `gate:` section of qaboard.yaml and the rules a project's owners set in the web app,
parsed into GateConfig and Rule. The server validates the owners' with this module too (backend/backend/project_settings.py).
The language and its reasons: docs/rfcs/gate-like-with-like.md. See gate.py for the command.
"""
import re
import json
import math
from collections.abc import Collection
from difflib import get_close_matches
from fnmatch import fnmatchcase
from dataclasses import dataclass, field
from typing import Any

from .tolerance import split_unit


EXIT_CODES = {'pass': 0, 'fail': 1, 'undecidable': 2}
EXPERIMENTAL_NOTICE = "qa gate is experimental: its configuration and output may change without notice."
# `labels` was named `batches`, which reads like `qa batch <name>`: still accepted
GATE_KEYS = {'reference', 'labels', 'batches', 'expect_batches', 'rules', 'max_failed_runs', 'max_missed_runs', 'max_missing_tests', 'require_bit_accuracy', 'accept'}
RULE_KINDS = ('max_regression', 'per_test_max_regression', 'max_change', 'per_test_max_change', 'min', 'max', 'per_test_min', 'per_test_max')
# Limits on the commit alone: they need no reference
ABSOLUTE_KINDS = ('min', 'max', 'per_test_min', 'per_test_max')
# ...of which those that values must be above
FLOOR_KINDS = ('min', 'per_test_min')
# Limits in both directions, for results that shouldn't move (a simulation's): they don't need to know which way is better
CHANGE_KINDS = ('max_change', 'per_test_max_change')
# Limits on each run: they don't aggregate them
PER_TEST_KINDS = ('per_test_max_regression', 'per_test_max_change', 'per_test_min', 'per_test_max')
# What a rule can be limited to: the runs of some `qa batch <name>`, some labels (`qa --label`), inputs, configurations or platforms
RULE_SCOPES = ('batch', 'label', 'input', 'configuration', 'platform')
# The other keys of a rule, with `metric` and its limits (RULE_KINDS)
RULE_OPTIONS = ('aggregate', 'allowed_tests', 'missing_values', 'reference', 'on_fail')
# What happens when a run doesn't return a metric (or returns NaN, or infinity) that its reference run has
MISSING_VALUES = ('fail', 'ignore')
# What a broken rule does: fails the gate, or is only said
ON_FAIL = ('fail', 'warn')
# `require_bit_accuracy`, from the loosest
BIT_ACCURACY = (False, True, 'strict')
# `accept`, who may accept a regression from the pull request (gate_accept.py), from the loosest: those who can write to the
# repository, those of them who didn't open the pull request, nobody
ACCEPT = ('write', 'others', 'never')
# How the rules on all the runs (min, max, max_regression) aggregate them. The server gives medians, the others are
# computed from each test's values: e.g. `max` for 0/1 metrics that no test may have.
# Percentiles too: p99, p5, p99.9 (parse_percentile).
AGGREGATES = ('median', 'mean', 'geomean', 'sum', 'min', 'max')
RULE_KEYS = ('metric', *RULE_KINDS, *RULE_OPTIONS, *RULE_SCOPES)
# Floating point noise should not decide a verdict: a 10.0000000001% regression is a 10% regression
EPSILON = 1e-9


class GateConfigError(ValueError):
  pass


def matches(name: str | None, patterns: list[str]) -> bool:
  """Whether a batch's or label's name is one of the names or shell patterns (`perf-*`)"""
  # names can look like patterns: `iso[100]`
  return name is not None and any(str(name) == pattern or fnmatchcase(str(name), pattern) for pattern in patterns)


def matches_input(test: dict[str, Any], patterns: list[str]) -> bool:
  """
  Whether a run's input is one of the inputs or patterns: by its path in the database, or by its label, which is what
  the gate's tables call it. Whatever the case, like batches' `only` and `exclude` (iterators.py).
  """
  names = [str(name).casefold() for name in (test.get('test_input_path'), test.get('label')) if name]
  return any(matches(name, [pattern.casefold() for pattern in patterns]) for name in names)


def configuration_names(test: dict[str, Any]) -> list[str]:
  """What rules can call a run's configurations: their name, or `key=value` for those that are objects"""
  names = []
  for configuration in test.get('configurations') or []:
    if isinstance(configuration, dict):
      # like in YAML and JSON: `denoise=true`, not `denoise=True`
      names += [f"{key}={value if isinstance(value, str) else json.dumps(value)}" for key, value in configuration.items()]
    else:
      names.append(str(configuration))
  return names


def is_pattern(metric: str) -> bool:
  """Whether a rule's metric is a shell pattern. Some names look like one, `mAP@[.5:.95]`: see expand_rule (gate_checks.py)"""
  return any(character in metric for character in '*?[')


@dataclass
class Rule:
  """One limit on one metric. An item of `rules:` gives one per metric and limit."""
  metric: str  # or a pattern, until we know the metrics: see is_pattern
  kind: str  # one of RULE_KINDS
  limit: float
  aggregate: str | None = None  # one of AGGREGATES or a percentile like p99, None for PER_TEST_KINDS
  # None: every run of every label checked. Else names or patterns
  batch: list[str] | None = None
  label: list[str] | None = None
  input: list[str] | None = None
  # of limits on changes: '%' (limit is then a fraction), the metric's unit (`1 dB`), '' for a plain number, a value like
  # those runs return. See tolerance.py, they're written the same way
  unit: str = ''
  configuration: list[str] | None = None
  platform: list[str] | None = None
  # of PER_TEST_KINDS: how many tests may be over the limit, 2 or '5%' of those compared. See allowed_count
  allowed_tests: int | str | None = None
  missing_values: str = 'fail'  # one of MISSING_VALUES
  reference: str | None = None  # None: the gate's
  on_fail: str = 'fail'  # one of ON_FAIL
  pattern: str | None = None  # the pattern the metric comes from

  def to_dict(self) -> dict[str, Any]:
    rule: dict[str, Any] = {'metric': self.metric, 'kind': self.kind, 'limit': self.limit}
    if self.unit not in ('', '%'):
      rule['unit'] = self.unit
    if self.aggregate is not None:
      rule['aggregate'] = self.aggregate
    for key in (*RULE_SCOPES, 'allowed_tests', 'reference', 'pattern'):
      if getattr(self, key) is not None:
        rule[key] = getattr(self, key)
    if self.missing_values != 'fail':
      rule['missing_values'] = self.missing_values
    if self.on_fail != 'fail':
      rule['on_fail'] = self.on_fail
    return rule

  @property
  def only_some_runs(self) -> bool:
    """Whether it checks some of the label's runs, not all"""
    return any(scope is not None for scope in (self.batch, self.input, self.configuration, self.platform))

  @property
  def needs_reference(self) -> bool:
    return self.kind not in ABSOLUTE_KINDS

  def allowed_count(self, compared: int) -> int:
    """How many of the tests compared may be over the limit"""
    if isinstance(self.allowed_tests, str):
      return math.floor(compared * split_unit(self.allowed_tests)[0] / 100 + EPSILON)
    return self.allowed_tests or 0

  def checks_run(self, test: dict[str, Any]) -> bool:
    return (self.batch is None or matches(test.get('batch'), self.batch)) \
      and (self.input is None or matches_input(test, self.input)) \
      and (self.configuration is None or any(matches(name, self.configuration) for name in configuration_names(test))) \
      and (self.platform is None or matches(test.get('platform'), self.platform))

  def applies_to(self, label_names: list[str]) -> bool:
    """Whether the rule is about the label being checked (any of its names, see names_of_label)"""
    return self.label is None or any(matches(name, self.label) for name in label_names)

  @property
  def identity(self) -> tuple[Any, ...]:
    """What makes it the same rule in another qaboard.yaml: its limit can change, not what it checks"""
    return (self.metric, self.kind, self.aggregate, self.reference, *(tuple(getattr(self, scope) or ()) for scope in RULE_SCOPES))


def names_of_label(requested: str | None, resolved: str | None = None) -> list[str]:
  """
  The names of the label being checked: as given to the gate, and as the server found it. `ci` names the CI's
  results, whose label is `default`.
  """
  names = [str(n) for n in (requested, resolved) if n]
  if not names or any(n == 'default' or n.lower() == 'ci' for n in names):
    names += ['default', 'ci']
  return list(dict.fromkeys(names))


def section_label(label: Any) -> str:
  """The comment's sections have the same label whether a job said `ci` or `default`"""
  return 'default' if str(label).lower() == 'ci' else str(label)


@dataclass
class GateConfig:
  reference: str | None = None
  # the labels to check, as `qa --label` sets them
  labels: list[str] = field(default_factory=lambda: ['default'])
  rules: list[Rule] = field(default_factory=list)
  # {label or pattern: [batch names or patterns]}: the batches that must have runs before the gate decides.
  # A list in qaboard.yaml applies to every label: {'*': [...]}
  expect_batches: dict[str, list[str]] = field(default_factory=dict)
  max_failed_runs: int | None = 0
  # runs that worked and miss their targets (targets.py). None: not checked, as before they existed
  max_missed_runs: int | None = None
  # tests of the reference that the commit didn't run. None: said, not checked, as people remove tests for good reasons
  max_missing_tests: int | None = None
  # True, or 'strict': the reference's files that a run doesn't write anymore fail too
  require_bit_accuracy: bool | str = False
  # one of ACCEPT. None: not set, see who_may_accept (gate_accept.py)
  accept: str | None = None
  # `gate.reference` and `gate.labels` as qaboard.yaml has them, whatever `qa gate --reference` or `--label` ask, and the
  # reference without `gate.reference`: to say when a commit changes them (rules_changes)
  yaml_reference: str | None = None
  yaml_labels: list[str] = field(default_factory=lambda: ['default'])
  default_reference: str | None = None
  # `project.reference_branch` in our qaboard.yaml, None when it's left out
  yaml_reference_branch: str | None = None
  # What the project's owners set in the web app (docs/rfcs/project-admin.md), learned from the server with the
  # numbers: rules checked on top of ours, that no commit can change. None until we know, or if they set none.
  project: 'GateConfig | None' = None
  # When our rules are looser than the reference's: 'warn' says so, 'fail' fails the gate. The project decides.
  on_looser_rules: str = 'warn'

  @property
  def batches(self) -> list[str]:
    """The labels' older name, that scripts may use"""
    return self.labels

  @batches.setter
  def batches(self, labels: list[str]) -> None:
    self.labels = labels

  def expected_batches(self, label_names: list[str]) -> tuple[list[str], bool]:
    """The batches that must have runs in this label, ours and the project's, and whether they're only the project's"""
    def of(expect: dict[str, list[str]]) -> list[str]:
      return [b for key, batches in expect.items() if any(fnmatchcase(name, key) for name in label_names) for b in batches]
    ours = of(self.expect_batches)
    project = of(self.project.expect_batches) if self.project else []
    return list(dict.fromkeys([*ours, *project])), bool(project) and not ours

  @property
  def metrics(self) -> list[str]:
    """The metrics to ask the server for: those of the rules, ours and the project's. [] for all: patterns are matched here"""
    metrics = list(dict.fromkeys(rule.metric for rule in self.all_rules))
    return [] if any(is_pattern(metric) for metric in metrics) else metrics

  @property
  def all_rules(self) -> list[Rule]:
    return [*self.rules, *(self.project.rules if self.project else [])]

  def other_references(self, label_names: list[str]) -> list[str]:
    """The references that rules for this label ask for, besides the gate's"""
    asked = [r.reference for r in self.all_rules if r.reference is not None and r.applies_to(label_names)]
    return list(dict.fromkeys(name for name in asked if name != self.reference))

  @property
  def needs_bit_accuracy(self) -> bool:
    return bool(self.bit_accuracy[0])

  @property
  def bit_accuracy(self) -> tuple[bool | str, str | None]:
    """What we ask of the output files: the stricter of ours and the project's, and 'project' when it's the project's"""
    project = self.project.require_bit_accuracy if self.project else False
    if BIT_ACCURACY.index(project) > BIT_ACCURACY.index(self.require_bit_accuracy):
      return project, 'project'
    return self.require_bit_accuracy, None

  @property
  def failed_runs_limit(self) -> tuple[int | None, str | None]:
    """How many runs may fail: the stricter of our limit and the project's, and 'project' when it's the project's"""
    return stricter_limit(self.max_failed_runs, self.project.max_failed_runs if self.project else None)

  @property
  def missed_runs_limit(self) -> tuple[int | None, str | None]:
    """...and how many may miss their targets"""
    return stricter_limit(self.max_missed_runs, self.project.max_missed_runs if self.project else None)

  @property
  def missing_tests_limit(self) -> tuple[int | None, str | None]:
    """...and how many tests of the reference may not run"""
    return stricter_limit(self.max_missing_tests, self.project.max_missing_tests if self.project else None)


def stricter_limit(ours: int | None, project: int | None) -> tuple[int | None, str | None]:
  if project is not None and (ours is None or project < ours):
    return project, 'project'
  return ours, None


ON_LOOSER_RULES = ('warn', 'fail')
# What the project's settings can have (the server validates them with this module: one list). Not `reference` or
# `labels`: those say what a commit is compared with.
PROJECT_GATE_KEYS = ('rules', 'max_failed_runs', 'max_missed_runs', 'max_missing_tests', 'require_bit_accuracy', 'on_looser_rules', 'expect_batches', 'accept')


def apply_project_gate(gate: GateConfig, project_gate: Any) -> bool:
  """
  Adds the project's settings, as the server gives them, to the gate. Returns whether we must ask the server again:
  the project's rules need metrics we didn't ask for, or the comparison of the runs' files.
  Raises GateConfigError if we can't read them: a newer server's settings must not be half-applied.
  """
  if not isinstance(project_gate, dict):
    return False
  asked_metrics, asked_bit_accuracy = set(gate.metrics), gate.needs_bit_accuracy
  unknown = set(project_gate) - set(PROJECT_GATE_KEYS)
  if unknown:
    raise GateConfigError(f"the project's gate settings have keys this version of qa doesn't know ({', '.join(sorted(unknown))}): upgrade qaboard")
  try:
    project = parse_config({'gate': {
      'rules': project_gate.get('rules') or [],
      'max_failed_runs': project_gate.get('max_failed_runs'),
      'max_missed_runs': project_gate.get('max_missed_runs'),
      'max_missing_tests': project_gate.get('max_missing_tests'),
      'require_bit_accuracy': project_gate.get('require_bit_accuracy') or False,
      'expect_batches': project_gate.get('expect_batches'),
      'accept': project_gate.get('accept'),
    }})
  except GateConfigError as e:
    # the server accepted them with its own version of parse_config
    raise GateConfigError(f"the project's gate settings, set in the web app: {e}. The server accepts them, this version of qa doesn't: upgrade qaboard")
  on_looser_rules = project_gate.get('on_looser_rules') or 'warn'
  if on_looser_rules not in ON_LOOSER_RULES:
    raise GateConfigError(f"the project's gate settings: on_looser_rules is {on_looser_rules!r}, this version of qa knows {', '.join(ON_LOOSER_RULES)}: upgrade qaboard")
  gate.project, gate.on_looser_rules = project, on_looser_rules
  # without rules of our own, or with patterns, we asked for every metric
  needs_metrics = bool(asked_metrics) and (not gate.metrics or not set(gate.metrics) <= asked_metrics)
  return needs_metrics or (gate.needs_bit_accuracy and not asked_bit_accuracy)


def parse_change(value: Any, where: str) -> tuple[float, str]:
  """How much a metric may change, and its unit (Rule.unit): `5%`, `1 dB`, or 0.05 in the metric's unit"""
  try:
    if isinstance(value, bool):
      raise ValueError
    number, unit = split_unit(value) if isinstance(value, str) else (float(value), '')
  except (TypeError, ValueError, OverflowError):
    raise GateConfigError(f"{where}: expected a percentage like 5%, or a number in the metric's unit, like 1 dB or 0.05, got {value!r}")
  if number < 0 or not math.isfinite(number):
    raise GateConfigError(f"{where}: must be a positive number, got {value!r}")
  return (number / 100 if unit == '%' else number), unit


def parse_number(value: Any, where: str) -> float:
  try:
    if isinstance(value, bool):
      raise ValueError
    number = float(value)
  except (TypeError, ValueError, OverflowError):
    raise GateConfigError(f"{where}: expected a number, got {value!r}")
  if not math.isfinite(number):
    raise GateConfigError(f"{where}: expected a number, got {value!r}")
  return number


def parse_percentile(aggregate: Any) -> float | None:
  """99 for p99, 99.9 for p99.9, None for what isn't a percentile between 0 and 100"""
  match = re.fullmatch(r'p(\d{1,2}(?:\.\d+)?)', aggregate, re.ASCII) if isinstance(aggregate, str) else None
  return float(match.group(1)) or None if match else None


def did_you_mean(name: str, known: Collection[str]) -> str | None:
  """The name they probably meant, None when nothing is like it"""
  return next(iter(get_close_matches(name, known, n=1, cutoff=0.7)), None)


def unknown_keys(where: str, unknown: Collection[Any], known: Collection[str], elsewhere: Collection[str], where_else: str) -> str:
  """
  What to say of keys we don't know: what they probably are, else those there are.
  `elsewhere`: the keys of the other level of `gate:`, and how to say where it is
  """
  names = sorted(map(str, unknown))
  hints, all_known = [], True
  for name in names:
    if name in elsewhere:
      hints.append(f"{name} goes {where_else}")
    elif close := did_you_mean(name, known):
      hints.append(f"Did you mean {close}{f' for {name}' if len(names) > 1 else ''}?")
    else:
      all_known = False
  hints = [hint if hint.endswith('?') else f"{hint}." for hint in hints] + ([] if all_known else [f"Use: {', '.join(known)}"])
  return f"{where}: unknown keys {', '.join(names)}. {' '.join(hints)}"


def parse_config(config: dict[str, Any]) -> GateConfig:
  """The `gate:` section of qaboard.yaml"""
  gate = config.get('gate')
  if gate is None:
    gate = {}
  if not isinstance(gate, dict):
    raise GateConfigError("gate: expected a mapping, with `rules:`...")
  unknown = set(gate) - GATE_KEYS
  if unknown:
    raise GateConfigError(unknown_keys('gate', unknown, sorted(GATE_KEYS), RULE_KEYS, "in a rule, under `rules:`"))

  yaml_reference = str(gate['reference']) if gate.get('reference') else None
  project = config.get('project')
  default_reference = str((project if isinstance(project, dict) else {}).get('reference_branch') or '') or None
  if 'labels' in gate and 'batches' in gate:
    raise GateConfigError("gate: give `labels`, or `batches`, its older name, not both")
  labels_key = 'labels' if 'labels' in gate else 'batches'
  labels = gate.get(labels_key, ['default'])
  if isinstance(labels, (str, int)) and not isinstance(labels, bool):
    labels = [labels]
  if not isinstance(labels, list) or not labels or not all(isinstance(b, (str, int)) and not isinstance(b, bool) for b in labels):
    raise GateConfigError(f"gate.{labels_key}: expected a list of labels (as `qa --label` sets them), e.g. [default]")
  expect_batches = parse_expect_batches(gate.get('expect_batches'))

  rules_config = gate.get('rules') or []
  if not isinstance(rules_config, list):
    raise GateConfigError("gate.rules: expected a list, e.g. [{metric: psnr, max_regression: 1%}]")
  rules = [rule for index, item in enumerate(rules_config) for rule in parse_rule(item, f"gate.rules[{index}]")]

  max_failed_runs = gate.get('max_failed_runs', 0)
  # none by default: projects had targets before the gate could check them
  max_missed_runs = gate.get('max_missed_runs')
  max_missing_tests = gate.get('max_missing_tests')
  for key, limit in (('max_failed_runs', max_failed_runs), ('max_missed_runs', max_missed_runs), ('max_missing_tests', max_missing_tests)):
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 0):
      raise GateConfigError(f"gate.{key}: expected a number of {'tests' if key == 'max_missing_tests' else 'runs'}, got {limit!r}")
  require_bit_accuracy = gate.get('require_bit_accuracy', False)
  if not isinstance(require_bit_accuracy, bool) and require_bit_accuracy != 'strict':
    raise GateConfigError(f"gate.require_bit_accuracy: expected true, false or strict, got {require_bit_accuracy!r}")
  accept = gate.get('accept')
  if accept is not None and accept not in ACCEPT:
    raise GateConfigError(f"gate.accept: expected {', '.join(ACCEPT[:-1])} or {ACCEPT[-1]}, got {accept!r}")
  return GateConfig(
    reference=yaml_reference or default_reference,
    yaml_reference=yaml_reference,
    default_reference=default_reference,
    yaml_reference_branch=default_reference,
    labels=[str(b) for b in labels],
    yaml_labels=[str(b) for b in labels],
    rules=rules,
    expect_batches=expect_batches,
    max_failed_runs=max_failed_runs,
    max_missed_runs=max_missed_runs,
    max_missing_tests=max_missing_tests,
    require_bit_accuracy=require_bit_accuracy,
    accept=accept,
  )


def parse_rule(rule: Any, where: str) -> list[Rule]:
  """An item of `rules:`: a rule per metric and limit"""
  if not isinstance(rule, dict) or not rule.get('metric'):
    raise GateConfigError(f"{where}: expected a mapping with a `metric`, e.g. {{metric: psnr, max_regression: 1%}}")
  unknown = set(rule) - set(RULE_KEYS)
  if unknown:
    raise GateConfigError(unknown_keys(where, unknown, RULE_KEYS, sorted(GATE_KEYS), "in `gate:`, next to `rules:`"))
  metrics = list(dict.fromkeys(parse_names(rule['metric'], f"{where}.metric", 'latency_*')))
  # as they'd be written, for the examples of the errors
  name = metrics[0] if len(metrics) == 1 else f"[{', '.join(metrics)}]"
  scope: dict[str, Any] = {key: parse_names(rule[key], f"{where}.{key}") if rule.get(key) is not None else None for key in RULE_SCOPES}
  kinds = [k for k in RULE_KINDS if k in rule]
  if not kinds:
    raise GateConfigError(f"{where}: give a limit for {name}: {', '.join(RULE_KINDS)}")

  aggregate = rule.get('aggregate')
  if aggregate is not None and aggregate not in AGGREGATES and parse_percentile(aggregate) is None:
    raise GateConfigError(f"{where}.aggregate: expected one of {', '.join(AGGREGATES)}, or a percentile like p99, got {aggregate!r}")
  per_test = next((k for k in kinds if k in PER_TEST_KINDS), None)
  if aggregate is not None and per_test:
    raise GateConfigError(
      f"{where}.aggregate: {per_test} checks each test, it doesn't aggregate them. "
      f"Give it its own rule, without aggregate, e.g. {{metric: {name}, {per_test}: {rule[per_test]}}}"
    )
  allowed_tests = parse_allowed_tests(rule.get('allowed_tests'), f"{where}.allowed_tests")
  if allowed_tests is not None and not per_test:
    raise GateConfigError(
      f"{where}.allowed_tests: it's how many tests may be over a limit on each test ({', '.join(PER_TEST_KINDS)}), "
      f"and this rule only has {', '.join(kinds)}"
    )
  reference = rule.get('reference')
  if reference is not None:
    if isinstance(reference, bool) or not isinstance(reference, (str, int)) or not str(reference):
      raise GateConfigError(f"{where}.reference: expected a branch, a shared milestone or a commit, got {reference!r}")
    absolute = next((k for k in kinds if k in ABSOLUTE_KINDS), None)
    if absolute:
      raise GateConfigError(f"{where}.reference: {absolute} doesn't compare with a reference. Give it its own rule, e.g. {{metric: {name}, {absolute}: {rule[absolute]}}}")

  def one_of(key: str, choices: tuple[str, ...]) -> str:
    value = rule.get(key)
    if value is not None and value not in choices:
      raise GateConfigError(f"{where}.{key}: expected {' or '.join(choices)}, got {value!r}")
    return str(value or choices[0])
  missing_values, on_fail = one_of('missing_values', MISSING_VALUES), one_of('on_fail', ON_FAIL)

  rules = []
  for metric in metrics:
    for kind in kinds:
      if kind in ABSOLUTE_KINDS:
        limit, unit = parse_number(rule[kind], f"{where}.{kind}"), ''
      else:
        limit, unit = parse_change(rule[kind], f"{where}.{kind}")
      rules.append(Rule(
        metric=metric, kind=kind, limit=limit, unit=unit, **scope,
        aggregate=None if kind in PER_TEST_KINDS else aggregate or 'median',
        allowed_tests=allowed_tests if kind in PER_TEST_KINDS else None,
        missing_values=missing_values, on_fail=on_fail, reference=str(reference) if reference is not None else None,
      ))
  return rules


def parse_allowed_tests(value: Any, where: str) -> int | str | None:
  """2 tests, or '5%' of them"""
  if value is None or (isinstance(value, int) and not isinstance(value, bool) and value >= 0):
    return value
  try:
    number, unit = split_unit(value) if isinstance(value, str) else (math.nan, '')
  except ValueError:
    number, unit = math.nan, ''
  if unit == '%' and 0 <= number <= 100:
    return f"{number:g}%"
  raise GateConfigError(f"{where}: expected a number of tests, like 2, or a part of them, like 5%, got {value!r}")


def parse_names(value: Any, where: str, example: str = 'perf-*') -> list[str]:
  """A name, or a list of names, of metrics, batches, labels, inputs... Shell patterns like `perf-*` work too."""
  names = [value] if isinstance(value, (str, int)) and not isinstance(value, bool) else value
  if not isinstance(names, list) or not names or not all(isinstance(n, (str, int)) and not isinstance(n, bool) and str(n) for n in names):
    raise GateConfigError(f"{where}: expected a name, a list of names, or patterns like \"{example}\", got {value!r}")
  return [str(n) for n in names]


def parse_expect_batches(value: Any) -> dict[str, list[str]]:
  """`expect_batches: [ci, perf]`, for every label checked, or per label: `{default: [ci, perf], nightly: [all]}`"""
  if value is None or value == []:
    return {}
  if isinstance(value, dict):
    return {str(label): parse_names(batches, f"gate.expect_batches.{label}") for label, batches in value.items() if batches not in (None, [])}
  try:
    return {'*': parse_names(value, 'gate.expect_batches')}
  except GateConfigError:
    raise GateConfigError(f"gate.expect_batches: expected a list of batches, e.g. [ci, perf], or a list per label, e.g. {{default: [ci, perf]}}, got {value!r}")


def batches_text(patterns: list[str]) -> str:
  """`qa batch perf` or `qa batch perf-*`"""
  return ' or '.join(f"`qa batch {p}`" for p in patterns)


def runs_text(rule: Rule) -> str:
  """from `qa batch perf` on the input `metal-*` with the configuration `low-light`"""
  parts = [f"from {batches_text(rule.batch)}"] if rule.batch else []
  for how, what, names in (('on', 'input', rule.input), ('with', 'configuration', rule.configuration), ('on', 'platform', rule.platform)):
    if names:
      parts.append(f"{how} the {what}{'s' if len(names) > 1 else ''} {' or '.join(f'`{name}`' for name in names)}")
  return ' '.join(parts)
