"""
`qa gate --explain`: what each rule of the gate does, in a sentence, and what is wrong with it. The project's own rules too.

It works without a server, on what qaboard.yaml, the metrics file and the batches files say. With results, it also knows which
metrics the runs return, their values, and how much they usually move. So only what is wrong whatever the results are is an
error without them: code can declare metrics that no file has.
Design: docs/rfcs/gate-like-with-like.md
"""
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import yaml

from .gate_checks import Comparison, absolute_limit, commit_metrics, expand_rule, is_guessed, plain_limits_warning, reference_metrics, smaller_is_better, tests_values
from .gate_config import ABSOLUTE_KINDS, CHANGE_KINDS, PER_TEST_KINDS, GateConfig, GateConfigError, Rule, configuration_names, \
  did_you_mean, is_pattern, matches, matches_input, names_of_label, parse_config, parse_rule, section_label
from .gate_init import is_pass_fail
from .gate_report import format_percent, rule_limit
from .gate_results import describe_results, one_line
from .gate_sentences import names_of, other_checks, rule_sentences
from .metric_directions import guessed_direction

# Metrics move more than usual half of the time: a limit just above it often fails
OFTEN = 0.75
# How many names we give when nothing is like the one that's wrong
MAX_NAMES = 6
# `accept`, when it's set: a comment on the pull request accepts a regression (gate_accept.py)
ACCEPT_SENTENCES = {
  'write': "People who can write to the repository can accept a regression, with `/qa accept` on the pull request (accept: write).",
  'others': "People who can write to the repository, but not the pull request's author, can accept a regression with `/qa accept` (accept: others).",
  'never': "Nobody can accept a regression with `/qa accept` (accept: never).",
}


@dataclass
class Known:
  """What there is to check the rules with. Without results, `data` is None"""
  local_metrics: dict[str, Any] = field(default_factory=dict)
  # the comparison of some results, and their label
  data: dict[str, Any] | None = None
  label: str | None = None
  # {metric: how much it usually moves between two commits of `branch`} (gate_results.usual_changes)
  usual: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
  branch: str = 'the reference'
  # the names `qa batch` takes, None when we can't read the batches files: {name: what an alias stands for, None for a batch}
  batches: dict[str, list[str] | None] | None = None

  def info(self, metric: str) -> dict[str, Any]:
    """How a metric is shown, and which way is better, for the sentences"""
    server = ((self.data or {}).get('metrics') or {}).get(metric)
    info = {**(self.local_metrics.get(metric) or {}), **(server or {})}
    direction = smaller_is_better(metric, self.local_metrics, server)
    return {**info, 'smaller_is_better': guessed_direction(metric) if direction is None and server is None and metric not in self.local_metrics else direction}


def problem(level: str, message: str, fix: str = '') -> dict[str, str]:
  return {'level': level, 'message': message, 'fix': fix}


def list_text(names: list[str]) -> str:
  more = f" and {len(names) - MAX_NAMES} more" if len(names) > MAX_NAMES else ''
  return ', '.join(one_line(name) for name in names[:MAX_NAMES]) + more


def suggestion(name: str, known: list[str], what: str) -> str:
  close = did_you_mean(name, known)
  return f"Did you mean {one_line(close)}?" if close else f"{what}: {list_text(known)}" if known else ''


# ---------------------------------------------------------------------------- what's wrong

def metric_problems(rule: Rule, known: Known) -> list[dict[str, str]]:
  """Whether the runs return the metric. Without results, only names that are nearly one of the metrics file's"""
  if known.data is None:
    if is_pattern(rule.metric) or rule.metric in known.local_metrics:
      return []
    close = did_you_mean(rule.metric, list(known.local_metrics))
    return [problem('warning', f"{rule.metric} isn't in your metrics file.", f"Did you mean {close}?")] if close else []
  returned, before = commit_metrics(known.data), reference_metrics(known.data)
  every = list(dict.fromkeys([*returned, *before]))
  if is_pattern(rule.metric) and rule.metric not in every:
    return [] if any(matches(metric, [rule.metric]) for metric in every) else \
      [problem('error', f"No metric matches {rule.metric}: the gate fails.", suggestion(rule.metric.strip('*'), every, 'The runs return'))]
  if rule.metric in returned:
    return []
  if rule.metric in before:
    return [problem('warning', f"These runs don't return {rule.metric} anymore, the reference does: the gate fails.", '')]
  if rule.metric in known.local_metrics:
    return [problem('warning', f"No run returned {rule.metric} yet: the gate fails until they do.", '')]
  return [problem('error', f"No run returns {rule.metric}: the gate fails.", suggestion(rule.metric, every, 'The runs return'))]


def direction_problems(rule: Rule, known: Known) -> list[dict[str, str]]:
  """Rules on regressions must know which way is better"""
  if rule.kind in (*ABSOLUTE_KINDS, *CHANGE_KINDS) or is_pattern(rule.metric):
    return []
  other = 'per_test_max_change' if rule.kind in PER_TEST_KINDS else 'max_change'
  declare = f"Declare it: qaboard.Metric(value, smaller_is_better=...) in your code, or `smaller_is_better` in your metrics file. If it shouldn't move either way, use {other}"
  server = ((known.data or {}).get('metrics') or {}).get(rule.metric)
  if server is None and known.data is not None:
    # metric_problems says it
    return []
  if server is None and rule.metric not in known.local_metrics:
    # a guess is right most of the time, and the code may say it: it does when there's no metrics file
    return [] if guessed_direction(rule.metric) is not None or not known.local_metrics else \
      [problem('warning', f"Your metrics file doesn't say which way is better for {rule.metric}: if your code doesn't either, the gate stops with an error.", declare)]
  better = smaller_is_better(rule.metric, known.local_metrics, server)
  if better is None and rule.pattern:
    return [problem('warning', f"Nothing says which way is better for {rule.metric}, that `{rule.pattern}` matches: if it moves more than the limit, the gate can't decide.", declare)]
  if better is None:
    return [problem('error' if known.data is not None else 'warning', f"Nothing says which way is better for {rule.metric}: the gate stops with an error.", declare)]
  if is_guessed(rule.metric, known.local_metrics, server):
    return [problem('warning', f"That {'lower' if better else 'higher'} is better for {rule.metric} is a guess from its name.", declare.split('. If')[0])]
  return []


def unit_problems(rule: Rule, known: Known) -> list[dict[str, str]]:
  """`1 dB` of a metric in ms"""
  info = ((known.data or {}).get('metrics') or {}).get(rule.metric) or known.local_metrics.get(rule.metric)
  if rule.kind in ABSOLUTE_KINDS or rule.unit in ('', '%') or info is None:
    return []
  try:
    absolute_limit(rule, info)
  except GateConfigError as e:
    # a metric that a pattern matches only has its own check unknown
    return [problem('warning' if rule.pattern else 'error', str(e).removeprefix('gate: '), 'Write the limit in the unit QA-Board shows, or as a percentage of the reference, like 5%')]
  return []


def median_problems(rule: Rule, known: Known) -> list[dict[str, str]]:
  """The median of a 0/1 metric is the same until half of the tests change"""
  if rule.kind in PER_TEST_KINDS or rule.aggregate != 'median' or known.data is None:
    return []
  tests = [test for test in known.data.get('tests') or [] if rule.checks_run(test)]
  values = [value for side in tests_values(tests, rule.metric) for value in side]
  if len(values) < 4 or not is_pass_fail(values):
    return []
  each = 'per_test_min: 1' if known.info(rule.metric).get('smaller_is_better') is False else 'per_test_max: 0'
  return [problem('warning', f"{rule.metric} is 0 or 1: its median only moves when half of the tests change.",
                  f"Add `aggregate: mean` for the share of the tests, or use `{each}` to check each one")]


def usual_problems(rule: Rule, known: Known) -> list[dict[str, str]]:
  """A limit under what the metric moves by without anyone changing it"""
  usual = known.usual.get(rule.metric) or {}
  if rule.kind not in ('max_regression', 'max_change') or rule.only_some_runs or rule.reference is not None:
    return []
  limit, size = rule.limit, usual.get('relative')
  if rule.unit != '%':
    try:
      limit, size = absolute_limit(rule, known.info(rule.metric)), usual.get('absolute')
    except GateConfigError:
      return []
  if not isinstance(size, (int, float)) or size < limit * OFTEN or size < 1e-9:
    return []
  info = known.info(rule.metric)
  text = format_percent(float(f"{size:.2g}")) if rule.unit == '%' else f"{size * (info.get('scale') or 1):.2g}{info.get('suffix') or ''}"
  return [problem('warning', f"Its mean usually moves by {text} between commits of {known.branch}: a limit of {rule_limit(rule)} would often {'warn' if rule.on_fail == 'warn' else 'fail'}.",
                  "`qa gate --backtest 20` says how often. Raise the limit, or check more runs")]


def batch_problems(patterns: list[str], known: Known) -> list[dict[str, str]]:
  """Batches that `qa batch` doesn't know: the gate waits for them forever"""
  seen = [str(test['batch']) for test in (known.data or {}).get('tests') or [] if test.get('batch')]
  if known.batches is None:
    return []
  problems = []
  for pattern in patterns:
    batches = [name for name, stands_for in known.batches.items() if stands_for is None]
    if any(matches(name, [pattern]) for name in [*batches, *seen]):
      continue
    if known.batches.get(pattern):
      problems.append(problem('error', f"{pattern} is an alias: its runs come from {list_text(known.batches[pattern] or [])}. The gate waits for runs of {pattern} forever.",
                              'Name those batches'))
    else:
      problems.append(problem('error', f"No batch is named {pattern} in your batches files: the gate waits for its runs forever.", suggestion(pattern, batches, 'There are')))
  return problems


def scope_problems(rule: Rule, gate: GateConfig, known: Known) -> list[dict[str, str]]:
  problems = batch_problems(rule.batch or [], known)
  if rule.label is not None and not any(rule.applies_to(names_of_label(label)) for label in gate.labels):
    problems.append(problem('warning', f"The gate doesn't check the label {list_text(rule.label)}: this rule only runs with `qa gate --label {rule.label[0]}`.",
                            f"To always check it, add it to `labels:` (now {', '.join(gate.labels)})"))
  if known.data is None or not rule.applies_to(names_of_label(known.label)) or problems:
    return problems
  tests = known.data.get('tests') or []
  in_scope: dict[str, tuple[list[str] | None, Callable[[dict[str, Any], list[str]], bool], Callable[[dict[str, Any]], list[str]]]] = {
    'input': (rule.input, matches_input, lambda t: [str(t.get('label') or t.get('test_input_path'))]),
    'configuration': (rule.configuration, lambda t, patterns: any(matches(name, patterns) for name in configuration_names(t)), configuration_names),
    'platform': (rule.platform, lambda t, patterns: matches(t.get('platform'), patterns), lambda t: [str(t.get('platform'))]),
  }
  for scope, (patterns, is_in, names) in in_scope.items():
    for pattern in patterns or []:
      if tests and not any(is_in(test, [pattern]) for test in tests):
        there = list(dict.fromkeys(name for test in tests for name in names(test)))
        problems.append(problem('warning', f"None of these runs has the {scope} {pattern}.", suggestion(pattern, there, 'There are')))
  if not problems and tests and rule.only_some_runs and not any(rule.checks_run(test) for test in tests):
    problems.append(problem('warning', "None of these runs is in all its scopes: the gate can't decide until one is.", ''))
  return problems


def rule_problems(rules: list[Rule], gate: GateConfig, known: Known, references: Mapping[str, Comparison]) -> list[dict[str, str]]:
  """What's wrong with an item of `rules:`: each thing once, whatever its metrics and limits"""
  problems = []
  for rule in rules:
    # the metrics of other labels' runs aren't these ones'
    checked = known if known.label is None or rule.applies_to(names_of_label(known.label)) else Known(known.local_metrics, batches=known.batches)
    for each in (expand_rule(rule, checked.data) if checked.data else None) or [rule]:
      # what a metric is doesn't depend on the label
      declared = known if each.metric in ((known.data or {}).get('metrics') or {}) else checked
      problems += [*metric_problems(each, checked), *direction_problems(each, declared), *unit_problems(each, declared), *median_problems(each, checked), *usual_problems(each, checked)]
    problems += scope_problems(rule, gate, checked)
    if rule.reference is not None and rule.reference in references:
      data, error = references[rule.reference]
      if data is not None and not (data.get('reference') or {}).get('id'):
        problems.append(problem('error', f"Nothing is named {rule.reference}: no branch with results, shared milestone or commit. The gate can't decide.",
                                f"Share a milestone named {rule.reference} from the web app, or fix the name"))
      elif data is None and error:
        problems.append(problem('warning', f"Its reference {rule.reference} can't be read: {error}"))
  return [p for index, p in enumerate(problems) if p not in problems[:index]]


# ---------------------------------------------------------------------------- the rules, explained

def explain_rules(items: Any, where: str, source: str, gate: GateConfig, known: Known, references: Mapping[str, Comparison]) -> list[dict[str, Any]]:
  """[{rule, source, sentences, metrics, problems}] of the items of `rules:`, as they're written"""
  explained = []
  for index, item in enumerate(items if isinstance(items, list) else []):
    entry: dict[str, Any] = {'source': source, 'rule': item, 'sentences': [], 'problems': []}
    explained.append(entry)
    try:
      rules = parse_rule(item, f"{where}[{index}]")
    except GateConfigError as e:
      entry['problems'].append(problem('error', str(e).removeprefix(f"{where}[{index}]: ")))
      continue
    entry['sentences'] = rule_sentences(item, known.info)
    if patterns := [metric for metric in names_of(item['metric']) if is_pattern(metric)] if known.data else []:
      # what they stand for in these results
      matching = {rule.metric for r in rules if r.metric in patterns for rule in expand_rule(r, known.data or {}) if rule.pattern}
      if matching:
        entry['metrics'] = sorted(matching)
    entry['problems'] = rule_problems(rules, gate, known, references)
  return explained


def explain(config: dict[str, Any], default_reference: str, known: Known, references: Mapping[str, Comparison] | None = None,
            labels: list[str] | None = None) -> dict[str, Any]:
  """
  What `qa gate --explain --json` prints. `config`: qaboard.yaml's, that can be wrong. `references`: the comparisons with the
  references rules have of their own. `labels`: those of `qa gate --label`
  """
  raw = config.get('gate')
  section: dict[str, Any] = raw if isinstance(raw, dict) else {}
  problems = []
  items = section.get('rules')
  if isinstance(items, list):
    # each rule says what's wrong with it, below
    config = {**config, 'gate': {**section, 'rules': []}}
  try:
    gate = parse_config(config)
  except GateConfigError as e:
    problems.append(problem('error', str(e)))
    gate = GateConfig()
  if labels:
    gate.labels = labels
  reference = gate.reference or default_reference
  rules = explain_rules(items, 'gate.rules', 'qaboard.yaml', gate, known, references or {})
  checks = [{'source': 'qaboard.yaml', 'sentence': sentence} for sentence in other_checks(section, 0)] if not problems else []
  if gate.accept:
    checks.append({'source': 'qaboard.yaml', 'sentence': ACCEPT_SENTENCES[gate.accept]})
  problems += [p for batches in gate.expect_batches.values() for p in batch_problems(batches, known) if p not in problems]

  project_gate = (known.data or {}).get('project_gate')
  if isinstance(project_gate, dict):
    rules += explain_rules(project_gate.get('rules'), "the project's rules", 'project', gate, known, references or {})
    checks += [{'source': 'project', 'sentence': sentence} for sentence in other_checks(project_gate)]
    if project_gate.get('on_looser_rules') == 'fail':
      checks.append({'source': 'project', 'sentence': 'Fails when a commit loosens the rules of qaboard.yaml.'})
    if project_gate.get('accept') in ACCEPT_SENTENCES:
      checks.append({'source': 'project', 'sentence': ACCEPT_SENTENCES[project_gate['accept']]})
  if known.data is not None:
    # only once all the rules can be read
    if not any(p['level'] == 'error' for rule in rules for p in rule['problems']) and not problems and isinstance(items, list):
      if text := plain_limits_warning(parse_config({**config, 'gate': section}), known.data, known.local_metrics):
        problems.append(problem('warning', text.removeprefix('gate: ')))
    if not (known.data.get('reference') or {}).get('id'):
      problems.append(problem('warning', f"There's nothing to compare with yet: {one_line(' '.join(known.data.get('messages') or []))}"))
  if raw is None:
    problems.append(problem('warning', "qaboard.yaml has no `gate:` section: only failed runs fail the gate.", '`qa gate --init` writes one from your results'))
  elif not rules:
    problems.append(problem('warning', "No rule on metrics.", 'Add some under `gate.rules`, like {metric: psnr, max_regression: 1%}'))
  every = [*problems, *(p for rule in rules for p in rule['problems'])]
  data = known.data or {}
  return {
    'reference': reference, 'labels': [section_label(label) for label in gate.labels], 'rules': rules, 'checks': checks, 'problems': problems,
    'errors': sum(p['level'] == 'error' for p in every), 'warnings': sum(p['level'] == 'warning' for p in every),
    'results': {'commit': (data.get('commit') or {}).get('id'), 'label': (data.get('commit') or {}).get('batch') or known.label, 'text': describe_results(data)} if known.data else None,
  }


def as_written(rule: Any) -> str:
  """An item of `rules:`, in YAML"""
  return yaml.safe_dump(rule, default_flow_style=True, sort_keys=False, allow_unicode=True, width=10_000).removesuffix('...\n').strip()


def problem_lines(problems: list[dict[str, str]], indent: str, style: Callable[[str, str], str]) -> list[str]:
  lines = []
  for p in problems:
    prefix = f"{p['level']}: "
    lines.append(f"{indent}{style(prefix, p['level'])}{p['message']}")
    if p['fix']:
      lines.append(f"{indent}{style('fix: ', 'fix')}{p['fix']}")
  return lines


def render_explained(explained: dict[str, Any], style: Callable[[str, str], str] = lambda text, _: text) -> str:
  """For people. `style(text, 'error'|'warning'|'fix'|'title')` colors it"""
  labels = ["the CI's results" if label == 'default' else f"the results labelled {label}" for label in explained['labels']]
  lines = [f"Checks {' and '.join(labels)}, against {explained['reference']}'s."]
  lines += problem_lines(explained['problems'], '', style)
  for source, title in (('qaboard.yaml', 'Rules in qaboard.yaml'), ('project', "The project's rules, set in the web app: no commit can change them")):
    rules, checks = [[item for item in explained[key] if item['source'] == source] for key in ('rules', 'checks')]
    if not rules and not checks:
      continue
    lines += ['', style(title, 'title')]
    for index, item in enumerate(rules, 1):
      number, indent = f"{index}. ", ' ' * len(f"{index}. ")
      sentences = item['sentences'] or [f"Can't be read: {one_line(as_written(item['rule']), 120)}"]
      lines += [f"{number if i == 0 else indent}{sentence}" for i, sentence in enumerate(sentences)]
      if item.get('metrics'):
        lines.append(f"{indent}Now: {list_text(item['metrics'])}")
      lines += problem_lines(item['problems'], indent, style)
    lines += [f"- {check['sentence']}" for check in checks]
  errors, warnings = explained['errors'], explained['warnings']
  counts = ' and '.join(f"{count} {what}{'s' if count > 1 else ''}" for count, what in ((errors, 'error'), (warnings, 'warning')) if count)
  found = f"{counts}." if counts else 'No problem found.'
  with_results = f"Checked with {explained['results']['text']}." if explained['results'] else "Checked without results: with some, it also says which metrics they return and how they move."
  return '\n'.join([*lines, '', f"{found} {with_results}"])
