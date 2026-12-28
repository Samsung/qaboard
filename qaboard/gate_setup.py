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

from .gate_backtest import MIN_HISTORY, Pair, backtest, compare_all, describe, pairs, render_backtest
from .gate_checks import Comparison, run_total
from .gate_config import EXIT_CODES, GateConfigError, is_pattern, parse_config, section_label
from .gate_explain import Known, explain, render_explained
from .gate_init import HISTORY, as_yaml, propose, verdict_lines
from .gate_report import json_safe
from .gate_results import Server, describe_results
from .ui import echo, fail, show_hint, style, warning

COLORS: dict[str, dict[str, Any]] = {
  'error': {'fg': 'red', 'bold': True}, 'fail': {'fg': 'red', 'bold': True}, 'warning': {'fg': 'yellow', 'bold': True},
  'undecidable': {'fg': 'yellow'}, 'pass': {'fg': 'green'}, 'fix': {'fg': 'cyan'}, 'title': {'bold': True},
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


@dataclass
class Found:
  """The results that say what the project measures: the commit's, else the reference branch's latest"""
  data: dict[str, Any]
  label: str
  # said to people when they aren't the commit's
  note: str | None = None


def find_results(setup: Setup, labels: list[str], reference: str) -> tuple[Found | None, str]:
  """
  The commit's results with all their metrics, compared with the reference. A commit that was just made has none yet: then the latest that
  finished on the reference's branch, on the project's, or on any, unless this commit was asked for. Or (None, why there are none).
  """
  problem = None
  for label in labels if setup.commit else []:
    data, error = setup.fetch(label, reference)
    if data is not None and run_total(data, 'commit'):
      return Found(data, label), ''
    problem = problem or error
    if error and 'could not reach' in error:
      return None, error
  labelled = f"labelled {' or '.join(labels)}"
  if setup.explicit_commit:
    return None, problem or f"{str(setup.commit)[:10]} has no results {labelled}"
  for branch in dict.fromkeys([reference, setup.default_reference, None]):
    for label in labels:
      commits, error = setup.server.commits(branch, label, 1)
      if not commits:
        problem = problem or error
        continue
      sha = commits[0]['id']
      data, error = setup.compare(sha, reference, label)
      if data is not None and run_total(data, 'commit'):
        ours = setup.commit[:8] if setup.commit else 'This checkout'
        whose = f"the latest of {branch}" if branch else "the project's latest"
        return Found(data, label, f"{ours} has no results yet: used those of {sha[:8]}, {whose}."), ''
      problem = problem or error
  return None, problem or f"no commit of {setup.server.project} has results {labelled} yet"


def past_commits(setup: Setup, label: str, reference: str, count: int) -> tuple[str, list[Pair], str]:
  """
  The last commits of the reference's branch, each with the one before: (the branch, the pairs, why there are none). When the
  reference isn't a branch, e.g. a milestone, those of the project's reference branch.
  """
  problem = None
  for branch in dict.fromkeys([reference, setup.default_reference]):
    # a few more: some only have failed runs, that nothing can be compared with
    commits, error = setup.server.commits(branch, label, count + 5, with_failed=True)
    if found := pairs(commits, count, label):
      echo(f"Comparing the last {len(found)} commits of {branch}, each with the one before..." if len(found) > 1 else
           f"Comparing the last commit of {branch} with the one before...", dim=True)
      return branch, found, ''
    how_many = 'only one commit' if commits else 'no commit'
    problem = problem or error or f"{branch} has {how_many} with results labelled {label}: there's nothing to compare."
    if error:
      break
  return reference, [], problem or ''


def show_progress(done: int, total: int) -> None:
  if done % 5 == 0 and done < total:
    echo(f"  {done} of {total}", dim=True)


def colored(text: str, kind: str) -> str:
  return style(text, sys.stdout, **COLORS.get(kind, {}))


# ---------------------------------------------------------------------------- --init

def run_init(setup: Setup) -> int:
  if 'gate' in setup.config:
    fail("qaboard.yaml already has a `gate:` section: --init only writes the first one.",
         hint=["`qa gate --explain` says what it does and what's wrong with it, "
               "`qa gate --backtest 20` how it would have done on the last commits.",
               "To start again, remove it first."], code=EXIT_CODES['fail'])
  labels, reference = setup.labels or ['default'], setup.reference or setup.default_reference
  found, problem = find_results(setup, labels, reference)
  if found is None:
    fail(f"There are no results to write rules from: {problem}",
         hint="Send some first, e.g. with `qa batch`, or point to a commit that has some with --commit.", code=EXIT_CODES['undecidable'])
  label = section_label(found.label)
  # without any, limits are guesses
  _, commits, _ = past_commits(setup, label, reference, HISTORY)
  comparisons = compare_all(commits, lambda commit, before: setup.compare(commit, before, label), show_progress)
  history = [data for data, _ in comparisons if data is not None]
  proposal = propose(found.data, label, [section_label(label) for label in labels], reference, setup.local_metrics, setup.local_file,
                     setup.server.metrics(), setup.server.settings(), history)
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


def references_of(*sections: Any) -> list[str]:
  """The references that rules have of their own, in sections that can be wrong"""
  rules = [section.get('rules') for section in sections if isinstance(section, dict)]
  items = [item for items in rules if isinstance(items, list) for item in items if isinstance(item, dict)]
  return list(dict.fromkeys(str(item['reference']) for item in items if item.get('reference')))


def run_explain(setup: Setup) -> int:
  try:
    compared = {key: value for key, value in setup.section().items() if key in ('reference', 'labels', 'batches')}
    gate = parse_config({**setup.config, 'gate': compared})
  except GateConfigError:
    # explain() says it
    gate = parse_config({})
  labels, reference = setup.labels or gate.labels, setup.reference or gate.reference or setup.default_reference
  found, problem = find_results(setup, labels, reference)
  known = Known(setup.local_metrics, batches=batches_known())
  references: dict[str, Comparison] = {}
  if found is not None:
    recap = setup.server.metrics()
    known.data, known.label, known.branch = found.data, found.label, recap.get('branch') or reference
    known.usual = {metric['metric']: metric['usual_change'] for metric in recap.get('metrics') or [] if metric.get('usual_change')}
    # one metric: only whether they exist
    metrics = [metric for metric in found.data.get('metrics') or {} if not is_pattern(metric)][:1]
    for name in references_of(setup.section(), found.data.get('project_gate')):
      if name != reference:
        references[name] = setup.compare(found.data['commit']['id'], name, found.label, metrics)
  explained = explain(setup.config, reference, labels, known, references)
  if setup.as_json:
    note = (found.note if found else problem) or None
    click.echo(json.dumps(json_safe({'project': setup.server.project, **explained, 'results_note': note}), indent=2))
  else:
    click.echo(render_explained(explained, colored))
    if found is None:
      echo(f"No results: {problem}", dim=True)
    elif found.note:
      echo(found.note, dim=True)
  return EXIT_CODES['fail'] if explained['errors'] else 0


# ---------------------------------------------------------------------------- --backtest

def run_backtest(setup: Setup, count: int) -> int:
  gate = parse_config(setup.config)
  if 'gate' not in setup.config:
    show_hint("qaboard.yaml has no `gate:` section, so only failed runs and the project's rules are checked. `qa gate --init` writes one.")
  labels = [section_label(label) for label in setup.labels or gate.labels]
  label = labels[0]
  if len(labels) > 1:
    warning(f"Only the results labelled {label} are checked: give another one with --label.")
  reference = setup.reference or gate.reference or setup.default_reference
  branch, commits, problem = past_commits(setup, label, reference, count)
  if not commits:
    fail(problem, hint="--reference takes the branch to look at, --label its results.", code=EXIT_CODES['undecidable'])
  # what the gate needs now: the project's rules are known after the first answers
  compare = lambda commit, before: setup.compare(commit, before, label, gate.metrics, gate.needs_bit_accuracy)
  results, notes = backtest(gate, commits, label, compare, setup.local_metrics, show_progress)
  if all(result.verdict == 'error' for result in results):
    fail(f"No commit could be compared: {results[0].reasons[0]}",
         hint="If it's about the rules, `qa gate --explain` lists everything that's wrong with them.",
         code=EXIT_CODES['undecidable'])
  if gate.project is not None:
    notes = ["The project's rules, set in the web app, are checked too.", *notes]
  if branch != reference:
    notes = [f"{reference} isn't a branch with results: these are the commits of {branch}.", *notes]
  described = describe(results, notes, branch, label, gate, partial(setup.diff_url, label=label))
  if setup.as_json:
    click.echo(json.dumps(json_safe({'project': setup.server.project, **described}), indent=2))
  else:
    click.echo(render_backtest(described, colored))
  return 0
