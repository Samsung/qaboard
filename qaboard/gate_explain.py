"""
`qa gate --explain`: what each rule of the gate does, in a sentence, and what is wrong with it. The project's own rules too.

It works without a server, on what qaboard.yaml, the metrics file and the batches files say. With results, it also knows which
metrics the runs return, their values, and how much they usually move. So only what is wrong whatever the results are is an
error without them: code can declare metrics that no file has.
Design: docs/rfcs/gate-like-with-like.md
"""
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from .gate_backtest import change_text
from .gate_checks import Comparison, absolute_limit, commit_metrics, expand_rule, is_absolute, is_guessed, plain_limits_warning, \
  reference_metrics, smaller_is_better, tests_values
from .gate_config import ABSOLUTE_KINDS, CHANGE_KINDS, PER_TEST_KINDS, GateConfig, GateConfigError, Rule, configuration_names, \
  did_you_mean, is_pattern, matches, names_of_label, parse_config, parse_rule, section_label
from .gate_init import in_yaml, is_pass_fail
from .gate_report import rule_limit
from .gate_results import describe_results, one_line
from .gate_sentences import other_checks, rule_sentences
from .metric_directions import guessed_direction

# Metrics move more than usual half of the time: a limit just above it often fails
OFTEN = 0.75
# How many names we give when nothing is like the one that's wrong
MAX_NAMES = 6
# `accept`, when it's set: a comment on the pull request accepts a regression (gate_accept.py)
ACCEPT_SENTENCES = {
  'write': "People who can write to the repository (GitLab: merge into the target branch) can accept a regression, with `/qa accept` on the pull request (accept: write).",
  'others': "People who can write to the repository (GitLab: merge into the target branch), but not the pull request's author, can accept a regression with `/qa accept` (accept: others).",
  'never': "Nobody can accept a regression with `/qa accept` (accept: never).",
}
# {level: 'error' or 'warning', message, fix}
Problem = dict[str, str]
# The comparisons with the references that rules have of their own
References = Mapping[str, Comparison]


@dataclass
class Known:
  """What there is to check the rules with. Without results, `data` is None"""
  local_metrics: dict[str, Any] = field(default_factory=dict)
  # the comparison of some results, and their label
  data: dict[str, Any] | None = None
  label: str | None = None
  # {metric: how much it usually moves between two commits of `branch`} (usual_change in backend/backend/metrics_recap.py)
  usual: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
  branch: str = 'the reference'
  # the names `qa batch` takes, None when we can't read the batches files: {name: what an alias stands for, None for a batch}
  batches: dict[str, list[str] | None] | None = None

  def server_info(self, metric: str) -> dict[str, Any] | None:
    return ((self.data or {}).get('metrics') or {}).get(metric)

  def info(self, metric: str) -> dict[str, Any]:
    """How a metric is shown, and which way is better, for the sentences"""
    server = self.server_info(metric)
    direction = smaller_is_better(metric, self.local_metrics, server)
    if direction is None and server is None and metric not in self.local_metrics:
      direction = guessed_direction(metric)
    return {**(self.local_metrics.get(metric) or {}), **(server or {}), 'smaller_is_better': direction}


def problem(level: str, message: str, fix: str = '') -> Problem:
  return {'level': level, 'message': message, 'fix': fix}


def list_text(names: list[str]) -> str:
  more = f" and {len(names) - MAX_NAMES} more" if len(names) > MAX_NAMES else ''
  return ', '.join(one_line(name) for name in names[:MAX_NAMES]) + more


def suggestion(name: str, known: list[str], what: str) -> str:
  close = did_you_mean(name, known)
  return f"Did you mean {one_line(close)}?" if close else f"{what}: {list_text(known)}" if known else ''


# ---------------------------------------------------------------------------- what's wrong

def metric_problems(rule: Rule, known: Known) -> list[Problem]:
  """Whether the runs return the metric. Without results, only names that are nearly one of the metrics file's"""
  metric = rule.metric
  if known.data is None:
    close = None if is_pattern(metric) or metric in known.local_metrics else did_you_mean(metric, list(known.local_metrics))
    return [problem('warning', f"{metric} isn't in your metrics file.", f"Did you mean {close}?")] if close else []
  returned, before = commit_metrics(known.data), reference_metrics(known.data)
  every = list(dict.fromkeys([*returned, *before]))
  if metric in returned:
    return []
  if metric in before:
    return [problem('warning', f"These runs don't return {metric} anymore, the reference does: the gate fails.")]
  if metric in known.local_metrics:
    return [problem('warning', f"No run returned {metric} yet: the gate fails until they do.")]
  if not is_pattern(metric):
    return [problem('error', f"No run returns {metric}: the gate fails.", suggestion(metric, every, 'The runs return'))]
  if any(matches(name, [metric]) for name in every):
    return []
  return [problem('error', f"No metric matches {metric}: the gate fails.", suggestion(metric.strip('*'), every, 'The runs return'))]


def direction_problems(rule: Rule, known: Known) -> list[Problem]:
  """Rules on regressions must know which way is better"""
  metric, server, local = rule.metric, known.server_info(rule.metric), known.local_metrics
  if rule.kind in (*ABSOLUTE_KINDS, *CHANGE_KINDS) or is_pattern(metric):
    return []
  if server is None and known.data is not None:
    # metric_problems says it
    return []
  declare = "Declare it: qaboard.Metric(value, smaller_is_better=...) in your code, or `smaller_is_better` in your metrics file"
  better = smaller_is_better(metric, local, server)
  if better is not None:
    guess = f"That {'lower' if better else 'higher'} is better for {metric} is a guess from its name."
    return [problem('warning', guess, declare)] if is_guessed(metric, local, server) else []
  declare += f". If it shouldn't move either way, use {'per_test_max_change' if rule.kind in PER_TEST_KINDS else 'max_change'}"
  if rule.pattern:
    return [problem('warning', f"Nothing says which way is better for {metric}, that `{rule.pattern}` matches: "
                               "if it moves more than the limit, the gate can't decide.", declare)]
  if known.data is not None:
    return [problem('error', f"Nothing says which way is better for {metric}: the gate stops with an error.", declare)]
  if metric not in local and (guessed_direction(metric) is not None or not local):
    # a guess is right most of the time, and the code may say it: it does when there's no metrics file
    return []
  return [problem('warning', f"Your metrics file doesn't say which way is better for {metric}: if your code doesn't either, "
                             "the gate stops with an error.", declare)]


def unit_problems(rule: Rule, known: Known) -> list[Problem]:
  """`1 dB` of a metric in ms"""
  info = known.server_info(rule.metric) or known.local_metrics.get(rule.metric)
  if rule.kind in ABSOLUTE_KINDS or rule.unit in ('', '%') or info is None:
    return []
  try:
    absolute_limit(rule, info)
  except GateConfigError as e:
    # a metric that a pattern matches only has its own check unknown
    return [problem('warning' if rule.pattern else 'error', str(e).removeprefix('gate: '),
                    'Write the limit in the unit QA-Board shows, or as a percentage of the reference, like 5%')]
  return []


def median_problems(rule: Rule, known: Known) -> list[Problem]:
  """The median of a 0/1 metric is the same until half of the tests change"""
  if rule.aggregate != 'median' or known.data is None:
    return []
  tests = [test for test in known.data.get('tests') or [] if rule.checks_run(test)]
  values = [value for side in tests_values(tests, rule.metric) for value in side]
  if len(values) < 4 or not is_pass_fail(values):
    return []
  each = 'per_test_min: 1' if known.info(rule.metric)['smaller_is_better'] is False else 'per_test_max: 0'
  return [problem('warning', f"{rule.metric} is 0 or 1: its median only moves when half of the tests change.",
                  f"Add `aggregate: mean` for the share of the tests, or use `{each}` to check each one")]


def usual_problems(rule: Rule, known: Known) -> list[Problem]:
  """A limit under what the metric moves by without anyone changing it"""
  usual, info = known.usual.get(rule.metric), known.info(rule.metric)
  if usual is None or rule.kind not in ('max_regression', 'max_change') or rule.only_some_runs or rule.reference is not None:
    return []
  absolute = is_absolute(rule)
  try:
    limit = absolute_limit(rule, info) if absolute else rule.limit
  except GateConfigError:
    # unit_problems says it
    return []
  size = usual.get('absolute' if absolute else 'relative')
  if not isinstance(size, (int, float)) or size < limit * OFTEN or size < 1e-9:
    return []
  text = change_text(size, {**info, 'absolute': absolute})
  what = 'warn' if rule.on_fail == 'warn' else 'fail'
  return [problem('warning', f"Its mean usually moves by {text} between commits of {known.branch}: "
                             f"a limit of {rule_limit(rule)} would often {what}.",
                  "`qa gate --backtest 20` says how often. Raise the limit, or check more runs")]


def batch_problems(patterns: list[str], known: Known) -> list[Problem]:
  """Batches that `qa batch` doesn't know: the gate waits for them forever"""
  if known.batches is None:
    return []
  batches = [name for name, stands_for in known.batches.items() if stands_for is None]
  seen = [str(test['batch']) for test in (known.data or {}).get('tests') or [] if test.get('batch')]
  problems = []
  for pattern in patterns:
    if any(matches(name, [pattern]) for name in [*batches, *seen]):
      continue
    if alias := known.batches.get(pattern):
      problems.append(problem('error', f"{pattern} is an alias: its runs come from {list_text(alias)}. "
                                       f"The gate waits for runs of {pattern} forever.", 'Name those batches'))
    else:
      problems.append(problem('error', f"No batch is named {pattern} in your batches files: the gate waits for its runs forever.",
                              suggestion(pattern, batches, 'There are')))
  return problems


def scope_problems(rule: Rule, known: Known) -> list[Problem]:
  """Rules that check none of these runs"""
  tests = (known.data or {}).get('tests') or []
  if not tests or not rule.only_some_runs:
    return []
  problems = []
  names_of: dict[str, Callable[[dict[str, Any]], list[str]]] = {
    'input': lambda test: [str(test.get('label') or test.get('test_input_path'))],
    'configuration': configuration_names,
    'platform': lambda test: [str(test.get('platform'))],
  }
  for scope, names in names_of.items():
    for pattern in getattr(rule, scope) or []:
      only: dict[str, Any] = {scope: [pattern]}
      alone = Rule(rule.metric, rule.kind, rule.limit, **only)
      if not any(alone.checks_run(test) for test in tests):
        there = list(dict.fromkeys(name for test in tests for name in names(test)))
        problems.append(problem('warning', f"None of these runs has the {scope} {pattern}.", suggestion(pattern, there, 'There are')))
  if not problems and not any(rule.checks_run(test) for test in tests):
    problems.append(problem('warning', "None of these runs is in all its scopes: the gate can't decide until one is."))
  return problems


def reference_problems(name: str, comparison: Comparison | None) -> list[Problem]:
  """Whether a rule's own reference exists"""
  data, error = comparison or (None, None)
  if data is not None and not (data.get('reference') or {}).get('id'):
    return [problem('error', f"Nothing is named {name}: no branch with results, shared milestone or commit. The gate can't decide.",
                    f"Share a milestone named {name} from the web app, or fix the name")]
  return [problem('warning', f"Its reference {name} can't be read: {error}")] if error else []


def rule_problems(rules: list[Rule], labels: list[str], known: Known, references: References) -> list[Problem]:
  """What's wrong with an item of `rules:`: each thing once, whatever its metrics and limits"""
  problems = []
  for rule in rules:
    # the metrics of other labels' runs aren't these ones'
    checked = known if known.label is None or rule.applies_to(names_of_label(known.label)) else replace(known, data=None, usual={})
    for each in expand_rule(rule, checked.data or {}) or [rule]:
      # what a metric is doesn't depend on the label
      declared = known if known.server_info(each.metric) else checked
      problems += [*metric_problems(each, checked), *direction_problems(each, declared), *unit_problems(each, declared),
                   *median_problems(each, checked), *usual_problems(each, checked)]
    in_batches = batch_problems(rule.batch or [], checked)
    problems += in_batches
    if rule.label is not None and not any(rule.applies_to(names_of_label(label)) for label in labels):
      problems.append(problem('warning', f"The gate doesn't check the label {list_text(rule.label)}: "
                                         f"this rule only runs with `qa gate --label {rule.label[0]}`.",
                              f"To always check it, add it to `labels:` (now {', '.join(labels)})"))
    if not in_batches:
      problems += scope_problems(rule, checked)
    if rule.reference is not None:
      problems += reference_problems(rule.reference, references.get(rule.reference))
  return [p for index, p in enumerate(problems) if p not in problems[:index]]


# ---------------------------------------------------------------------------- the rules, explained

def explain_rules(items: Any, where: str, source: str, labels: list[str], known: Known, references: References) -> list[dict[str, Any]]:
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
    # what patterns stand for in these results
    if matching := {each.metric for rule in rules for each in expand_rule(rule, known.data or {}) if each.pattern}:
      entry['metrics'] = sorted(matching)
    entry['problems'] = rule_problems(rules, labels, known, references)
  return explained


def explain_checks(section: Mapping[str, Any], source: str, failed_runs_default: int | None = None) -> list[dict[str, str]]:
  """[{source, sentence}] of what a section checks besides the metrics"""
  sentences = other_checks(section, failed_runs_default)
  if section.get('on_looser_rules') == 'fail':
    sentences.append('Fails when a commit loosens the rules of qaboard.yaml.')
  if section.get('accept') in ACCEPT_SENTENCES:
    sentences.append(ACCEPT_SENTENCES[section['accept']])
  return [{'source': source, 'sentence': sentence} for sentence in sentences]


def explain(config: dict[str, Any], reference: str, labels: list[str], known: Known, references: References) -> dict[str, Any]:
  """
  What `qa gate --explain --json` prints. `config`: qaboard.yaml's, that can be wrong. `reference`, `labels`: what the gate checks.
  `references`: the comparisons with the references rules have of their own
  """
  raw, data = config.get('gate'), known.data or {}
  section: dict[str, Any] = raw if isinstance(raw, dict) else {}
  items, problems = section.get('rules'), []
  try:
    # each rule says what's wrong with it, below
    gate = parse_config({**config, 'gate': {**section, 'rules': []}} if isinstance(items, list) else config)
  except GateConfigError as e:
    problems.append(problem('error', str(e)))
    gate = GateConfig()
  rules = explain_rules(items, 'gate.rules', 'qaboard.yaml', labels, known, references)
  checks = [] if problems else explain_checks(section, 'qaboard.yaml', 0)
  problems += [p for batches in gate.expect_batches.values() for p in batch_problems(batches, known)]

  if isinstance(project_gate := data.get('project_gate'), dict):
    rules += explain_rules(project_gate.get('rules'), "the project's rules", 'project', labels, known, references)
    checks += explain_checks(project_gate, 'project')
  # only once all the rules can be read
  if not any(p['level'] == 'error' for p in [*problems, *(p for rule in rules for p in rule['problems'])]):
    if text := plain_limits_warning(parse_config(config), data, known.local_metrics) if data else None:
      problems.append(problem('warning', text.removeprefix('gate: ')))
  if data and not (data.get('reference') or {}).get('id'):
    problems.append(problem('warning', f"There's nothing to compare with yet: {one_line(' '.join(data.get('messages') or []))}"))
  if raw is None:
    problems.append(problem('warning', "qaboard.yaml has no `gate:` section: only failed runs fail the gate.",
                            '`qa gate --init` writes one from your results'))
  elif not rules:
    problems.append(problem('warning', "No rule on metrics.", 'Add some under `gate.rules`, like {metric: psnr, max_regression: 1%}'))
  levels = [p['level'] for p in [*problems, *(p for rule in rules for p in rule['problems'])]]
  commit = data.get('commit') or {}
  return {
    'reference': reference, 'labels': [section_label(label) for label in labels], 'rules': rules, 'checks': checks, 'problems': problems,
    'errors': levels.count('error'), 'warnings': levels.count('warning'),
    'results': {'commit': commit.get('id'), 'label': commit.get('batch') or known.label, 'text': describe_results(data)} if data else None,
  }


def problem_lines(problems: list[Problem], indent: str, style: Callable[[str, str], str]) -> list[str]:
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
  titles = {'qaboard.yaml': 'Rules in qaboard.yaml', 'project': "The project's rules, set in the web app: no commit can change them"}
  for source, title in titles.items():
    rules, checks = [[item for item in explained[key] if item['source'] == source] for key in ('rules', 'checks')]
    if rules or checks:
      lines += ['', style(title, 'title')]
    for index, item in enumerate(rules, 1):
      sentences = item['sentences'] or [f"Can't be read: {one_line(in_yaml(item['rule']), 120)}"]
      number = f"{index}. "
      indent = ' ' * len(number)
      lines += [f"{number if i == 0 else indent}{sentence}" for i, sentence in enumerate(sentences)]
      if item.get('metrics'):
        lines.append(f"{indent}Now: {list_text(item['metrics'])}")
      lines += problem_lines(item['problems'], indent, style)
    lines += [f"- {check['sentence']}" for check in checks]
  errors, warnings = explained['errors'], explained['warnings']
  counts = ' and '.join(f"{count} {what}{'s' if count > 1 else ''}" for count, what in ((errors, 'error'), (warnings, 'warning')) if count)
  found = f"{counts}." if counts else 'No problem found.'
  with_results = f"Checked with {explained['results']['text']}." if explained['results'] else \
    "Checked without results: with some, it also says which metrics they return and how they move."
  return '\n'.join([*lines, '', f"{found} {with_results}"])
