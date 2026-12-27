"""
The commands that help people set the quality gate up: `qa gate --init`, `--explain` and `--backtest`. They read, and post nothing.
Here: what they ask the server for, what goes to stdout and stderr, and exit codes.
- gate_init.py: writes the `gate:` section
- gate_explain.py: says what the rules do, and what's wrong with them (gate_sentences.py: the sentences)
- gate_backtest.py: tries the rules on past commits
- gate_results.py: which results they read
Design: docs/rfcs/gate-like-with-like.md
"""
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

import click

from .gate_checks import Comparison
from .gate_config import EXIT_CODES, GateConfigError, is_pattern, names_of_label, parse_config, section_label
from .gate_report import json_safe
from .gate_results import Found, Server, describe_results, find_results, usual_changes
from .ui import echo, fail, show_hint, style, warning

COLORS: dict[str, dict[str, Any]] = {
  'error': {'fg': 'red', 'bold': True}, 'fail': {'fg': 'red', 'bold': True}, 'warning': {'fg': 'yellow', 'bold': True}, 'undecidable': {'fg': 'yellow'},
  'pass': {'fg': 'green'}, 'fix': {'fg': 'cyan'}, 'title': {'bold': True},
}


@dataclass
class Setup:
  """What was asked, on which project"""
  config: dict[str, Any]
  # the metrics file: its metrics, and all of it
  local_metrics: dict[str, Any]
  local_file: dict[str, Any]
  server: Server
  # None outside a git repository
  commit: str | None
  # as asked: [] and None when they aren't
  labels: list[str]
  reference: str | None
  # the project's reference branch
  default_reference: str
  # `fetch(label, reference)`: the comparison of the commit, with the user's own runs outside the CI
  fetch: Callable[..., Comparison]
  # `compare(commit, reference, label, metrics, bit_accuracy)`: any commit's
  compare: Callable[..., Comparison]
  diff_url: Callable[..., str]
  explicit_commit: bool = False
  as_json: bool = False

  def section(self) -> dict[str, Any]:
    gate = self.config.get('gate')
    return gate if isinstance(gate, dict) else {}


def results_of(setup: Setup, labels: list[str], reference: str) -> tuple[Found | None, str]:
  """The commit's results with all their metrics, else the latest ones: not when a commit was asked for"""
  def fetch(label: str) -> Comparison:
    return setup.fetch(label, reference)
  if setup.explicit_commit:
    problem = None
    for label in labels:
      data, error = fetch(label)
      if data is not None and ((data.get('commit') or {}).get('runs') or {}).get('total'):
        return Found(data, label), ''
      problem = problem or error
    return None, problem or f"{str(setup.commit)[:10]} has no results labelled {' or '.join(labels)}"
  return find_results(setup.server, setup.commit, labels, [reference, setup.default_reference], fetch,
                      lambda sha, label: setup.compare(sha, reference, label))


def colored(text: str, kind: str) -> str:
  return style(text, sys.stdout, **COLORS.get(kind, {}))


# ---------------------------------------------------------------------------- --init

def past_comparisons(setup: Setup, label: str, reference: str, count: int) -> list[dict[str, Any]]:
  """The last commits of the reference branch, each compared with the one before. [] when we can't know: limits are then guesses"""
  from .gate_backtest import compare_all, pairs
  for branch in dict.fromkeys([reference, setup.default_reference]):
    commits, _ = setup.server.commits(branch, label, count + 5, finished=True, with_failed=True)
    if found := pairs(commits, count, section_label(label)):
      echo(f"Reading the last {len(found)} commits of {branch}, to see how much each metric moves..." if len(found) > 1 else f"Reading the last commit of {branch}...", dim=True)
      return [data for data, _ in compare_all(found, lambda commit, before: setup.compare(commit, before, label)) if data is not None]
  return []


def run_init(setup: Setup) -> int:
  from .gate_backtest import MIN_HISTORY
  from .gate_init import HISTORY, as_yaml, propose, verdict_lines
  if 'gate' in setup.config:
    fail("qaboard.yaml already has a `gate:` section: --init only writes the first one.",
         hint=["`qa gate --explain` says what it does and what's wrong with it, `qa gate --backtest 20` how it would have done on the last commits.",
               "To start again, remove it first."], code=EXIT_CODES['fail'])
  labels, reference = setup.labels or ['default'], setup.reference or setup.default_reference
  found, problem = results_of(setup, labels, reference)
  if found is None:
    fail(f"There are no results to write rules from: {problem}", hint="Send some first, e.g. with `qa batch`, or point to a commit that has some with --commit.",
         code=EXIT_CODES['undecidable'])
  settings, recap = setup.server.settings(), setup.server.metrics()
  history = past_comparisons(setup, found.label, reference, HISTORY)
  proposal = propose(found.data, found.label, [section_label(label) for label in labels], reference, setup.local_metrics, setup.local_file, recap, settings, usual_changes(recap), history)
  if found.note:
    echo(found.note)
  echo(f"Rules from {describe_results(found.data)}.")
  click.echo(as_yaml(proposal), nl=False)
  sys.stdout.flush()
  for line in verdict_lines(proposal, found.data):
    echo(line)
  if passed := [verdict for verdict in proposal.history if verdict in ('pass', 'fail')]:
    echo(f"It passes {passed.count('pass')} of the last {len(passed)} commits of the reference branch, each compared with the one before.")
  if sys.stdout.isatty():
    show_hint("Add it with `qa gate --init >> qaboard.yaml`")
  if len(proposal.history) < MIN_HISTORY:
    echo("There are too few commits to know how much each metric usually moves: these limits are guesses.")
  show_hint("Then `qa gate --backtest 20` says which commits it would have failed, and on what: it's how to choose the limits.")
  return 0


# ---------------------------------------------------------------------------- --explain

def batches_known() -> dict[str, list[str] | None] | None:
  """The batches `qa batch` takes, and what the aliases stand for. None without batches files we can read"""
  from .batch_snapshot import available_batches, select
  from .completion import batches_files_of, read_batches_files
  try:
    files = read_batches_files(batches_files_of(None))
    batches, aliases = available_batches([(str(path), content) for path, content in files])
    if not batches:
      return None
    return {**{alias: select([alias], batches, aliases)[0] for alias in aliases}, **dict.fromkeys(batches)}
  except Exception:
    # `qa batch` says what's wrong in them
    return None


def run_explain(setup: Setup) -> int:
  from .gate_explain import Known, explain, render_explained
  try:
    gate = parse_config({**setup.config, 'gate': {key: value for key, value in setup.section().items() if key in ('reference', 'labels', 'batches')}})
  except GateConfigError:
    # explain() says it
    gate = parse_config({})
  labels, reference = setup.labels or gate.labels, setup.reference or gate.reference or setup.default_reference
  found, problem = results_of(setup, labels, reference)
  known = Known(local_metrics=setup.local_metrics, batches=batches_known())
  references: dict[str, Comparison] = {}
  if found is not None:
    recap = setup.server.metrics()
    known.data, known.label, known.usual, known.branch = found.data, found.label, usual_changes(recap), recap.get('branch') or reference
    sha, names = found.data['commit']['id'], names_of_label(found.label)
    items = [item for rules in (setup.section().get('rules'), (found.data.get('project_gate') or {}).get('rules')) if isinstance(rules, list) for item in rules]
    for name in dict.fromkeys(str(item['reference']) for item in items if isinstance(item, dict) and item.get('reference')):
      if name != reference:
        # one metric: only whether it exists
        metric = next((m for m in known.data.get('metrics') or {} if not is_pattern(m)), None)
        references[name] = setup.compare(sha, name, names[0], [metric] if metric else None)
  config = {**setup.config, 'gate': {**setup.section(), 'reference': reference}} if setup.reference and setup.section() else setup.config
  explained = explain(config, setup.default_reference, known, references, labels=setup.labels or None)
  if setup.as_json:
    click.echo(json.dumps(json_safe({'project': setup.server.project, **explained, 'results_note': (found.note if found else problem) or None}), indent=2))
  else:
    click.echo(render_explained(explained, colored))
    if found is None:
      echo(f"No results: {problem}", dim=True)
    elif found.note:
      echo(found.note, dim=True)
  return EXIT_CODES['fail'] if explained['errors'] else 0


# ---------------------------------------------------------------------------- --backtest

def run_backtest(setup: Setup, count: int) -> int:
  from .gate_backtest import backtest, describe, pairs, render_backtest
  gate = parse_config(setup.config)
  if 'gate' not in setup.config:
    show_hint("qaboard.yaml has no `gate:` section, so only failed runs and the project's rules are checked. `qa gate --init` writes one.")
  label = section_label((setup.labels or gate.labels)[0])
  if len(setup.labels or gate.labels) > 1:
    warning(f"Only the results labelled {label} are checked: give another one with --label.")
  asked = setup.reference or gate.reference or setup.default_reference
  notes: list[str] = []
  found, problem, branch = [], None, asked
  for branch in dict.fromkeys([asked, setup.default_reference]):
    # a few more: some only have failed runs, that nothing can be compared with
    commits, error = setup.server.commits(branch, label, count + 5, finished=True, with_failed=True)
    found = pairs(commits, count, label)
    if found:
      if branch != asked:
        notes.append(f"{asked} isn't a branch with results: these are the commits of {branch}.")
      break
    problem = problem or error or f"{asked} has {'only one commit' if commits else 'no commit'} with results labelled {label}: there's nothing to compare."
    if error:
      break
  if not found:
    fail(problem or 'no results', hint="--reference takes the branch to look at, --label its results.", code=EXIT_CODES['undecidable'])
  echo(f"Comparing the last {len(found)} commits of {branch}, each with the one before..." if len(found) > 1 else f"Comparing the last commit of {branch} with the one before...", dim=True)
  def progress(done: int, total: int) -> None:
    if done % 5 == 0 and done < total:
      echo(f"  {done} of {total}", dim=True)
  results, more = backtest(gate, found, label, lambda commit, reference: setup.compare(commit, reference, label, gate.metrics, gate.needs_bit_accuracy),
                           setup.local_metrics, progress)
  if all(result.verdict == 'error' for result in results):
    config_error = next((result for result in results if result.config_error), None)
    if config_error is not None:
      raise GateConfigError(config_error.reasons[0])
    fail(f"No commit could be compared: {results[0].reasons[0]}", code=EXIT_CODES['undecidable'])
  if gate.project is not None:
    notes.append("The project's rules, set in the web app, are checked too.")
  described = describe(results, [*notes, *more], branch, label, gate, partial(setup.diff_url, label=label))
  if setup.as_json:
    click.echo(json.dumps(json_safe({'project': setup.server.project, **described}), indent=2))
  else:
    click.echo(render_backtest(described, colored))
  return 0
