"""
`qa gate`: fails the CI when quality regresses against a reference. Experimental: may change without notice.

The rules are in the `gate:` section of qaboard.yaml. The numbers come from the server
(GET /api/v1/commit/<sha>/compare), and are the ones the web app's Summary and Metrics diff show.

Exit codes: 0 pass, 1 fail (a rule failed, or the gate's configuration has an error),
2 undecidable (the reference or the runs are missing or still running, the server can't be reached).

- gate_config.py: the rules, and how they're written
- gate_checks.py: checks them on the comparison
- gate_report.py: what people read
- gate_forges.py: commit statuses and comments on pull requests
Here: asking the server, and the command.
"""
import os
import sys
import time
from functools import partial
from pathlib import Path
from typing import Any
from collections.abc import Callable
from urllib.parse import quote, urlencode

import click

# The server, `qa mcp`, `qa optimize` and the tests import the gate from here: some of these names are for them
from .gate_checks import MAX_LISTED, Comparison, aggregate_of, direction_changes, evaluate_batch, knows_lost_values, \
  missing_tests_summary, name_of_test, new_tests_summary, over_limit_note, overall_verdict, plain_limits_warning, \
  reference_rules_known, regression_of, relative_change, reruns_summary, rules_changes, run_total, smaller_is_better, target_changes, \
  tests_values  # noqa: F401
from .gate_config import EXIT_CODES, EXPERIMENTAL_NOTICE, ON_LOOSER_RULES, PROJECT_GATE_KEYS, GateConfig, GateConfigError, Rule, \
  apply_project_gate, is_pattern, names_of_label, parse_config, section_label  # noqa: F401
from .gate_forges import MAX_COMMENT_LENGTH, RETRY_DELAY, comment_body, comment_sections, make_forge, post_comment, post_commit_status, \
  redact, retry_delay, should_retry, with_retry  # noqa: F401
from .gate_report import check_change, check_label, check_limit, describe_check, describe_reruns, describe_rules_changes, format_change, \
  markdown_text, over_limit_lines, render, render_markdown, render_text, status_description, table_rows, undecidable_reasons  # noqa: F401
from .http_client import LOG_HOOKS


def metrics_diff_url(qaboard_url: str, project: str, commit: str, reference: str | None, batch: str, reference_batch: str) -> str:
  # without a reference, the web app compares with its default one
  params = {'reference': reference} if reference else {}
  params.update({'batch': batch, 'batch_ref': reference_batch, 'selected_views': 'table-compare'})
  return f"{qaboard_url}/{quote(project, safe='/')}/commit/{commit}?{urlencode(params)}"


def fetch_comparison(api_prefix: str, project: str, commit: str, reference: str | None, batch: str, metrics: list[str],
                     bit_accuracy: bool, headers: dict[str, str], verify: Any, token_source: str | None = None,
                     reference_batch: str | None = None) -> tuple[dict[str, Any] | None, str | None]:
  """GET /api/v1/commit/<sha>/compare. Returns (data, None), or (None, why it failed). `token_source`: see credentials.resolve_token"""
  import requests
  params = {'project': project, 'batch': batch}
  if reference:
    params['reference'] = reference
  if reference_batch:
    params['reference_batch'] = reference_batch
  if metrics:
    params['metrics'] = ','.join(metrics)
  if bit_accuracy:
    params['bit_accuracy'] = 'true'
  url = f"{api_prefix}/commit/{commit}/compare"
  try:
    from .credentials import check_destination
    check_destination(url)
    r = requests.get(url, params=params, headers=headers, verify=verify, timeout=300, hooks=LOG_HOOKS)
  except requests.RequestException as e:
    # e.g. requests' InvalidHeader quotes the header, with the token
    from .ui import request_problem, is_connection_error
    problem = request_problem(e) if is_connection_error(e) else str(e)
    return None, redact(f"could not reach QA-Board at {api_prefix}: {problem}", headers.get('Authorization'))
  if r.status_code == 404:
    # The endpoint says why in JSON. A server from before October 2026 doesn't have it: its 404 is a web page,
    # waiting for results would never end
    try:
      knows_compare = isinstance(r.json(), dict)
    except ValueError:
      knows_compare = False
    if not knows_compare:
      return None, f"QA-Board's server at {api_prefix} doesn't have the comparisons qa gate needs: upgrade it"
    return None, f"QA-Board has no results for {commit[:10]} in {project} yet"
  try:
    r.raise_for_status()
    return r.json(), None
  except Exception:
    from .credentials import auth_error_hint
    from .config import is_ci
    hint = auth_error_hint(r, token_source, ci=bool(is_ci), project=project)
    if hint:
      return None, hint.replace('\n', ' ')
    return None, redact(f"QA-Board answered {r.status_code}: {r.text[:300]}", headers.get('Authorization'))


def fetch_glance(api_prefix: str, project: str, batch: dict[str, Any], headers: dict[str, str], verify: Any) -> str | None:
  """
  What the commit page says at a glance of the results a batch's rules were checked on (GET point-of-view): what got worse or
  better, where, and whether the average hides it. For readers: it isn't part of the verdict. None whenever it can't be had,
  e.g. from an older server.
  """
  import requests
  commit, reference = batch.get('commit') or {}, batch.get('reference') or {}
  if batch.get('status') != 'complete' or not commit.get('id') or not reference.get('id'):
    return None
  params = {'project': project, 'batch': batch['batch'], 'reference': reference['id'], 'reference_batch': reference.get('batch') or batch['batch']}
  url = f"{api_prefix}/commit/{commit['id']}/point-of-view"
  try:
    from .credentials import check_destination
    check_destination(url)
    r = requests.get(url, params=params, headers=headers, verify=verify, timeout=30, hooks=LOG_HOOKS)
    r.raise_for_status()
    view = r.json()
    failures, text, start = str(view.get('failures') or ''), str(view.get('text') or ''), view.get('start') or {}
    if not failures and not text:
      return None
    # "They worked in main." follows the count on the commit page
    failed = f"{(commit.get('runs') or {}).get('failed', 0)} failed. {failures}" if failures else ''
    return ' '.join(part for part in (failed, text, f"Start with {start['name']}." if start.get('name') else '') if part)
  except Exception:
    return None


def with_personal_fallback(fetch: Callable[[str, str | None], tuple[dict[str, Any] | None, str | None]],
                           label: str, reference_label: str | None, personal_prefix: str | None) -> tuple[dict[str, Any] | None, str | None]:
  """
  Outside CI, `qa --label X batch` saves its results as `@<user>| X`, and `qa batch` as `@<user>| default`. When the
  commit has no runs labelled X, the gate checks those, against the reference's runs with the same label, else with
  the label X (e.g. the reference branch CI's `default`). When the reference still has no runs to compare with, it
  looks for the user's own and says which --reference-label finds them. Notes go in the batch's messages.
  `fetch(label, reference_label)` returns (data, error), like fetch_comparison.
  """
  data, error = fetch(label, reference_label)
  if not personal_prefix or data is None:
    return data, error
  notes = []
  if not label.startswith('@') and not run_total(data, 'commit'):
    personal = f"{personal_prefix}{label}"
    personal_data, _ = fetch(personal, reference_label)
    if run_total(personal_data, 'commit'):
      assert personal_data is not None
      data, error = personal_data, None
      notes.append(f'Checked your own runs, "{personal}" (the commit has no runs labelled "{label}").')
      if reference_label is None and not run_total(data, 'reference'):
        against_label, _ = fetch(personal, label)
        if run_total(against_label, 'reference'):
          assert against_label is not None
          data = against_label
          notes.append(f'Compared with the reference\'s runs labelled "{label}" (it has none labelled "{personal}"; --reference-label picks others).')
  if run_total(data, 'commit') and not run_total(data, 'reference'):
    new_label = (data.get('commit') or {}).get('batch') or label
    tried = (data.get('reference') or {}).get('batch') or reference_label or new_label
    for candidate in dict.fromkeys([new_label, f"{personal_prefix}default"]):
      if candidate == tried or not candidate.startswith(personal_prefix):
        continue
      probe, _ = fetch(new_label, candidate)
      if run_total(probe, 'reference'):
        notes.append(f'The reference has your own runs: --reference-label "{candidate}" compares with them.')
        break
  if notes:
    data['messages'] = [*notes, *(data.get('messages') or [])]
  return data, error


def describe_reference(comparison: Comparison, diff_url: Callable[[dict[str, Any]], str | None]) -> dict[str, Any]:
  """The reference that some rules have of their own, in the result"""
  data, error = comparison
  if data is None:
    return {'id': None, 'type': None, 'runs': None, 'status': 'missing', 'url': None, 'error': error}
  reference = data.get('reference') or {}
  return {'id': reference.get('id'), 'type': reference.get('type'), 'runs': reference.get('runs'), 'status': data.get('status'), 'url': diff_url(data)}


def run_gate(gate: GateConfig, project: str, commit: str, fetch: Callable[..., Comparison],
             local_metrics: dict[str, Any], qaboard_url: str) -> dict[str, Any]:
  """
  Fetches the comparison of each batch and evaluates the rules. Raises GateConfigError.
  `fetch(label)` compares the label's results with the gate's reference, `fetch(label, reference)` with a rule's own.
  """
  result: dict[str, Any] = {
    'verdict': 'undecidable', 'exit_code': 2, 'experimental': True,
    'project': project, 'commit': commit, 'reference': gate.reference, 'rules': [r.to_dict() for r in gate.rules],
    # `batches`: each label's results (its name from before `labels`, that scripts read)
    'labels': list(gate.labels), 'batches': [], 'errors': [], 'rules_changes': [],
  }
  if gate.expect_batches:
    result['expect_batches'] = gate.expect_batches
  # `ci` and `default` are the same results: checked once, else the comment would get two sections for them
  labels: dict[str, str] = {}
  for label in gate.labels:
    labels.setdefault(section_label(label), label)
  for label in labels.values():
    data, error = fetch(label)
    # The project's rules come with the numbers. When they need more than we asked for (other metrics, the
    # comparison of the runs' files), we ask again: `fetch` reads what the gate needs.
    if data is not None and gate.project is None and apply_project_gate(gate, data.get('project_gate')):
      data, error = fetch(label)
    if data is None:
      result['errors'].append(error)
      result['batches'].append({'batch': label, 'label': label, 'verdict': 'undecidable', 'status': 'missing', 'messages': [error], 'checks': [], 'url': None})
      continue
    new_label = (data.get('commit') or {}).get('batch') or label
    names = names_of_label(label, new_label)
    references = {name: fetch(label, name) for name in gate.other_references(names)}
    reference = data.get('reference') or {}
    changes = rules_changes(gate, reference.get('gate')) if reference_rules_known(reference.get('gate')) else None
    definition_changes = [*direction_changes(data, gate, local_metrics, label), *target_changes(data, gate)]
    evaluation = evaluate_batch(data, gate, local_metrics, changes, label=label, definition_changes=definition_changes, references=references)
    text = plain_limits_warning(gate, data, local_metrics)
    if text and text not in result.setdefault('warnings', []):
      result['warnings'].append(text)
    messages = data.get('messages') or []
    # a PASS without rules on metrics is easy to read as "nothing regressed"
    if evaluation['verdict'] == 'pass' and not any(c.get('metric') or c['kind'] == 'require_bit_accuracy' for c in evaluation['checks']):
      checked = ' and those that miss their targets' if gate.missed_runs_limit[0] is not None else ''
      messages = [*messages, f'No rules on metrics (gate.rules in qaboard.yaml): only the failed runs{checked} were checked.']
    patterns = list(dict.fromkeys(rule.metric for rule in gate.all_rules if rule.applies_to(names) and is_pattern(rule.metric)))
    if patterns and not knows_lost_values(data) and run_total(data, 'reference'):
      messages = [*messages, f"Rules on patterns ({', '.join(patterns)}) don't see the metrics that this commit doesn't return anymore: QA-Board's server is too old to say, upgrade it."]
    def diff_url(comparison: dict[str, Any]) -> str | None:
      ref = comparison.get('reference') or {}
      if not comparison.get('commit'):
        return None
      return metrics_diff_url(qaboard_url, project, comparison['commit']['id'], ref.get('id'), new_label, ref.get('batch') or new_label)
    result['batches'].append({
      'batch': new_label,
      'label': new_label,
      'verdict': evaluation['verdict'],
      'status': data.get('status'),
      'messages': messages,
      'commit': data.get('commit'),
      'reference': reference,
      'checks': evaluation['checks'],
      'bit_accuracy': data.get('bit_accuracy'),
      'reruns': reruns_summary(data),
      # what the rules on changes can't see: the reference's tests that didn't run, and those it doesn't have
      'missing_tests': missing_tests_summary(data),
      'new_tests': new_tests_summary(data),
      'url': diff_url(data),
    })
    if references:
      result['batches'][-1]['references'] = {name: describe_reference(comparison, diff_url) for name, comparison in references.items()}
    # the reference is the same for every batch, but each has its metrics
    result['rules_changes'] += [change for change in [*(changes or []), *definition_changes] if change not in result['rules_changes']]
  if gate.project is not None:
    result['project_rules'] = [r.to_dict() for r in gate.project.rules]
    result['on_looser_rules'] = gate.on_looser_rules
    if gate.project.expect_batches:
      result['project_expect_batches'] = gate.project.expect_batches
  result['verdict'] = overall_verdict([b['verdict'] for b in result['batches']])
  result['exit_code'] = EXIT_CODES[result['verdict']]
  return result


@click.command()
@click.option('--reference', help="Compare with this branch, milestone (its name, or #<number> from its link) or commit. Default: gate.reference in qaboard.yaml, else project.reference_branch.")
@click.option('--label', 'labels', multiple=True, help="The label of the results to check, as `qa --label` sets it (repeat for several). Default: gate.labels, else the CI's (default).")
@click.option('--batch', '-b', 'batches', multiple=True, help="Same as --label, its older name.")
@click.option('--reference-label', help="The label of the reference's results, when it differs, e.g. `default` (the CI's). Default: the same label.")
@click.option('--commit', 'commit', help="The commit to check. Default: the current commit.")
@click.option('--format', 'output_format', type=click.Choice(['text', 'markdown', 'json']), default='text', show_default=True, help="Output format.")
@click.option('--json', 'as_json', is_flag=True, help="Same as --format json.")
@click.option('--wait', is_flag=True, help="While the verdict is undecidable (e.g. the reference is still running), check again until --timeout.")
@click.option('--timeout', type=float, default=1800, show_default=True, help="With --wait, give up after this many seconds.")
@click.option('--interval', type=float, default=30, show_default=True, help="With --wait, seconds between checks.")
@click.option('--post-status', type=click.Choice(['github', 'gitlab']), help="Post a commit status that links to the Metrics diff.")
@click.option('--post-comment', 'comment_on', type=click.Choice(['github', 'gitlab']), help="Post the result as a comment on the commit's open pull request (merge request), or update the one posted before.")
@click.option('--server', help="The QA-Board URL, e.g. http://localhost:5151. Default: from QABOARD_URL or your site's settings.")
@click.pass_context
def gate(ctx, reference, labels, batches, reference_label, commit, output_format, as_json, wait, timeout, interval, post_status, comment_on, server):
  """
  Fail when quality regresses vs a reference (experimental). Exit codes: 0 pass, 1 fail, 2 undecidable.

  \b
  Examples:
    qa gate                                  # this commit's results vs the reference branch's
    qa gate --reference v1.2 --label nightly
    qa gate --label my-change --reference-label default   # your own runs vs the reference branch's CI
    qa gate --wait --post-comment github     # in CI, once the batches ran
    qa gate --format markdown >> report.md

  The rules (metrics, thresholds) are under `gate:` in qaboard.yaml.
  """
  from .config import config, available_metrics, commit_id, project, project_root, subproject, default_batch_label, user, is_ci
  from . import api
  from .credentials import resolve_token
  from .ui import fail, warning
  warning(EXPERIMENTAL_NOTICE)
  output_format = 'json' if as_json else output_format
  obj = ctx.obj or {}
  dryrun = bool(obj.get('dryrun'))
  # `qa --label nightly gate` checks the results `qa --label nightly batch ...` made
  top_label = obj.get('raw_batch_label')
  labels = [*labels, *batches] or ([top_label] if top_label and top_label != default_batch_label else [])

  try:
    gate_config = parse_config(config)
  except GateConfigError as e:
    fail(str(e), hint="Fix `gate:` in qaboard.yaml.", code=EXIT_CODES['fail'])
  if not gate_config.default_reference:
    from .config import reference_branch
    gate_config.default_reference = reference_branch()
  gate_config.reference = reference or gate_config.reference or gate_config.default_reference
  if labels:
    gate_config.labels = list(dict.fromkeys(labels))

  commit = commit or commit_id
  project_name = Path(project).as_posix() if project else None
  if not commit or not project_name or commit.startswith('<local'):
    fail("qa gate needs a project (qaboard.yaml) and a git commit.", hint="Run it in your project's git repository, or give --commit.", code=EXIT_CODES['undecidable'])

  qaboard_url = server.rstrip('/') if server else api.qaboard_url
  api_prefix = f"{qaboard_url}/api/v1" if server else api.api_prefix
  # the token qa uses for another server, if any
  headers = api.headers_for(qaboard_url) if server else api.headers
  token_source = resolve_token(qaboard_url)[1] if server else api.qa_token_source
  def fetch_labels(label, ref_label, rule_reference=None):
    # what the gate needs now: after the first answer, also for the project's rules. Files are compared with the gate's reference
    return fetch_comparison(api_prefix, project_name, commit, rule_reference or gate_config.reference, label, gate_config.metrics,
                            gate_config.needs_bit_accuracy and not rule_reference, headers, api.api_verify, token_source, reference_batch=ref_label)
  # outside CI, `qa --label X batch` labels its results `@<user>| X` (qa.py)
  personal_prefix = None if is_ci else f"@{user}| "
  def fetch(label, rule_reference=None):
    return with_personal_fallback(partial(fetch_labels, rule_reference=rule_reference), label, reference_label, personal_prefix)

  deadline = time.monotonic() + timeout
  while True:
    try:
      result = run_gate(gate_config, project_name, commit, fetch, available_metrics, qaboard_url)
    except GateConfigError as e:
      fail(str(e), hint="Fix `gate:` in qaboard.yaml.", code=EXIT_CODES['fail'])
    if result['verdict'] != 'undecidable' or not wait or time.monotonic() + interval > deadline:
      break
    # e.g. a batch the gate expects has no runs yet
    reasons = [m for b in result['batches'] for m in undecidable_reasons(b)] or ['undecidable']
    click.secho(f"Waiting {interval:g}s: {' '.join(reasons)}", dim=True, err=True)
    time.sleep(interval)

  for batch in result['batches']:
    if glance := fetch_glance(api_prefix, project_name, batch, headers, api.api_verify):
      batch['glance'] = glance
  for text in result.get('warnings') or []:
    warning(text)
  click.echo(render(result, output_format))
  step_summary = os.environ.get('GITHUB_STEP_SUMMARY')
  if step_summary:
    try:
      with open(step_summary, 'a', encoding='utf-8') as f:
        f.write(render_markdown(result))
    except OSError as e:
      warning(f"Could not write the job summary: {e}")
  context = 'qaboard/gate' + (f"/{Path(subproject).as_posix()}" if subproject and Path(subproject) != Path('.') else '')
  forge_project = Path(project_root).as_posix() if project_root else project_name
  if post_status and dryrun:
    click.secho(f"Dry run: would post the commit status {context} on {post_status}: {status_description(result)}", err=True)
  elif post_status:
    error = post_commit_status(post_status, result, context, forge_project)
    if error:
      warning(error)
  if comment_on:
    commented, error = post_comment(comment_on, result, context, forge_project, dryrun=(lambda text: click.echo(text, err=True)) if dryrun else None)
    if commented:
      click.secho(f"{'Would comment' if dryrun else 'Commented'} on {', '.join(commented)}", dim=True, err=True)
    if error and not commented and error.startswith('no open'):
      # a push without a pull request is not a problem
      click.secho(error, dim=True, err=True)
    elif error:
      warning(error)
  sys.exit(result['exit_code'])
