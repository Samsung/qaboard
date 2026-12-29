"""
The email users get when a batch they started ends: what we say (summarize) and how (render).
Pure functions, tested in tests/test_notifications.py. backend/notifications/batches.py gathers the data.

The HTML must look good in Outlook 2016/2019 (Word's HTML engine): tables for layout, inline styles,
bgcolor attributes, no flexbox, grid, CSS variables, background images or web fonts. Buttons use VML for Outlook.
"""
import math
import json
from pathlib import Path
from typing import Optional
from urllib.parse import quote, urlencode

from jinja2 import Environment, FileSystemLoader, select_autoescape
from qaboard.key_metrics import chosen_metrics, key_metrics
from qaboard.matching import without_region
from qaboard.metric_directions import undeclared_definition
from qaboard.metrics import aggregate as aggregate_numbers, aggregation_of
from qaboard.words import plural_number


MAX_FAILED_RUNS = 8
MAX_MISSED_RUNS = 8
MAX_COMBINATIONS = 5
MAX_METRICS = 6

# Blueprint's palette, like the web app
colors = {
  'success': {'accent': '#238551', 'background': '#E8F4EE', 'text': '#1C6E42'},
  'warning': {'accent': '#C87619', 'background': '#FBF0E2', 'text': '#935610'},
  'danger': {'accent': '#CD4246', 'background': '#FAE9E9', 'text': '#AC2F33'},
}


def aggregate(values, aggregation='average'):
  """The numbers among `values`, as one: None without any"""
  values = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)]
  return aggregate_numbers(values, aggregation)


def format_number(x) -> str:
  if x is None:
    return '–'
  if x == 0:
    return '0'
  a = abs(x)
  if a >= 1000:
    return f"{x:,.0f}"
  if a < 0.001:
    return f"{x:.2e}"
  decimals = 0 if a >= 100 else 1 if a >= 10 else 2 if a >= 1 else 3
  text = f"{x:.{decimals}f}"
  return text.rstrip('0').rstrip('.') if '.' in text else text


def format_metric(value, info) -> str:
  if value is None:
    return '–'
  scale = info.get('scale', 1)
  scale = scale if isinstance(scale, (int, float)) and not isinstance(scale, bool) else 1
  return f"{format_number(value * scale)}{info.get('suffix', '')}"


def smaller_is_better(info) -> bool:
  value = info.get('smaller_is_better', True)
  if isinstance(value, str):
    return value.lower() != 'false'
  return bool(value)


def has_direction(info) -> bool:
  """Not for metrics that aren't declared. smaller_is_better: null says that neither is better, or that we don't know"""
  return isinstance(info, dict) and info.get('smaller_is_better', True) is not None


def meets_target(value, info):
  """True/False, or None without target"""
  target = info.get('target')
  if value is None or not has_direction(info) or not isinstance(target, (int, float)) or isinstance(target, bool):
    return None
  return value <= target if smaller_is_better(info) else value >= target


def format_duration(seconds) -> str:
  if seconds is None or seconds < 0:
    return '–'
  seconds = int(round(seconds))
  if seconds < 60:
    return f"{seconds} s"
  minutes = seconds // 60
  if minutes < 60:
    return f"{minutes} min"
  hours, minutes = divmod(minutes, 60)
  if hours < 48:
    return f"{hours} h {minutes:02d} min" if minutes else f"{hours} h"
  days, hours = divmod(hours, 24)
  return f"{days} d {hours} h" if hours else f"{days} d"


def format_value(value) -> str:
  if isinstance(value, str):
    return value
  return json.dumps(value, separators=(',', ':'))


def format_params(params, max_length=140) -> str:
  if not params:
    return 'default parameters'
  text = ', '.join(f"{key}={format_value(value)}" for key, value in sorted(params.items()))
  return text if len(text) <= max_length else text[:max_length - 1] + '…'


def tuning_params(extra_parameters) -> dict:
  """The tuning parameters of a run, without the arguments forwarded to `qa run`, nor the region of its input it's about"""
  return {k: v for k, v in (without_region(extra_parameters) or {}).items() if k != 'forwarded_args'}


def missed_text(n) -> str:
  return f"{n:,} {'misses its targets' if n == 1 else 'miss their targets'}"


def summarize(runs, metrics_config=None) -> dict:
  """
  runs: [{id, input, platform, batch, params, is_failed, missed, metrics}], the runs of the command. `missed`: why the run
  misses its targets, as text (None if it doesn't). Those runs succeeded: they count in `succeeded`, not in `failed`.
  metrics_config: the project's metrics (see qaboard/key_metrics.py): its metrics file, and those declared in code
  """
  metrics_config = metrics_config if isinstance(metrics_config, dict) else {}
  available = metrics_config.get('available_metrics') or {}
  available = available if isinstance(available, dict) else {}

  failed = [r for r in runs if r.get('is_failed')]
  succeeded = [r for r in runs if not r.get('is_failed')]
  missed = [r for r in succeeded if r.get('missed')]

  def values(name, of=succeeded):
    return [r['metrics'].get(name) for r in of if isinstance(r.get('metrics'), dict)]
  # those the project chose, else those declared that all the runs have: the others may not be about quality
  def has_all(name):
    return bool(succeeded) and all(aggregate([value]) is not None for value in values(name)) and len(values(name)) == len(succeeded)
  with_values = {m for m in {*available, *chosen_metrics(metrics_config)} if aggregate(values(m)) is not None}
  used = with_values if with_values.intersection(chosen_metrics(metrics_config)) else {m for m in with_values if has_all(m)}
  shown_metrics = key_metrics({**metrics_config, 'available_metrics': available}, used)[:MAX_METRICS]
  metrics = []
  for name in shown_metrics:
    info = value if isinstance(value := available.get(name), dict) else {}
    aggregation = aggregation_of(info)
    value = aggregate(values(name), aggregation)
    # targets are for a run's value, not for a total over the runs
    target = info.get('target') if aggregation != 'sum' else None
    metrics.append({
      'name': name,
      'label': info.get('short_label') or info.get('label') or name,
      # said next to the metrics that aren't averaged
      'aggregation': {'sum': 'total', 'median': 'median', 'geomean': 'geometric mean'}.get(aggregation),
      'value': format_metric(value, info),
      'target': format_metric(target, info) if isinstance(target, (int, float)) and not isinstance(target, bool) else None,
      'meets_target': meets_target(value, info) if aggregation != 'sum' else None,
    })

  # Tuning: which parameters did best, on the first main metric, else on the first that says which way is better
  combinations = {}
  for run in runs:
    key = json.dumps(run.get('params') or {}, sort_keys=True)
    combinations.setdefault(key, []).append(run)
  ranking = None
  # metrics that owners chose, and nobody declared: their name may say which way is better
  definition_of = lambda name: available[name] if name in available else undeclared_definition(name)  # noqa: E731
  ranked = [m for m in shown_metrics if has_direction(definition_of(m))]
  if len(combinations) > 1 and ranked:
    name = ranked[0]
    info = definition_of(name)
    # not totals: combinations may not have as many successful runs
    aggregation = aggregation_of(info) if aggregation_of(info) != 'sum' else 'average'
    rows: list[dict] = []
    for key, combination_runs in combinations.items():
      ok = [r for r in combination_runs if not r.get('is_failed')]
      value = aggregate(values(name, ok), aggregation)
      if value is None:
        continue
      rows.append({
        'params': format_params(json.loads(key)),
        'raw_value': value,
        'value': format_metric(value, info),
        'runs': len(combination_runs),
        'failed': len(combination_runs) - len(ok),
        'missed': missed_text(n) if (n := sum(1 for r in ok if r.get('missed'))) else None,
      })
    rows.sort(key=lambda row: row['raw_value'], reverse=not smaller_is_better(info))
    for index, row in enumerate(rows):
      row['rank'] = index + 1
      del row['raw_value']
    if rows:
      ranking = {
        'metric': info.get('short_label') or info.get('label') or name,
        'direction': ('lower is better' if smaller_is_better(info) else 'higher is better')
                     + (', a guess from its name' if info.get('direction_guessed') else ''),
        'rows': rows[:MAX_COMBINATIONS],
        'more': max(0, len(rows) - MAX_COMBINATIONS),
      }

  def listed(of, limit):
    return [{
      'id': r.get('id'),
      'input': r.get('input') or '?',
      'details': ' · '.join(x for x in (r.get('platform'), format_params(r.get('params'), 80) if r.get('params') else None) if x),
      'batch': r.get('batch'),
      'missed': r.get('missed'),
    } for r in sorted(of, key=lambda r: (str(r.get('batch') or ''), str(r.get('input') or '')))[:limit]]
  return {
    'total': len(runs),
    'failed': len(failed),
    'succeeded': len(succeeded),
    'batches': sorted({r.get('batch') for r in runs if r.get('batch')}),
    'combinations': len(combinations),
    'metrics': metrics,
    'ranking': ranking,
    'failed_runs': listed(failed, MAX_FAILED_RUNS),
    'more_failed': max(0, len(failed) - MAX_FAILED_RUNS),
    'missed': len(missed),
    'missed_runs': listed(missed, MAX_MISSED_RUNS),
    'more_missed': max(0, len(missed) - MAX_MISSED_RUNS),
  }


# the `failure` of a batch no agent took in time (backend/agents.py expire_stale)
NO_AGENT = 'no_agent'


def commit_url(qaboard_url, project_id, hexsha, **params) -> str:
  url = f"{qaboard_url.rstrip('/')}/{quote(project_id, safe='/')}/commit/{quote(hexsha)}"
  # the default batch is shown without ?batch=
  params = {k: v for k, v in params.items() if v is not None and not (k == 'batch' and v == 'default')}
  return f"{url}?{urlencode(params)}" if params else url


def status_of(summary) -> str:
  if summary['total'] and summary['failed'] == summary['total']:
    return 'danger'
  # amber too when runs miss their targets: the texts say which
  return 'warning' if summary['failed'] or summary['missed'] else 'success'


def email_content(summary, info) -> dict:
  """
  The texts and links of the email. info: {qaboard_url, project_id, project_name, hexsha, branch, commit_message,
  committer, label, selected_group, platform, source, user_name, duration_s, started_at, docs_url, app_name}
  """
  status = status_of(summary)
  label = info['label']
  app_name = info.get('app_name') or 'QA-Board'
  total, failed, missed = summary['total'], summary['failed'], summary['missed']
  # `qa batch` ran out of disk space (qaboard/disk_full.py): said as soon as it happens, whatever its runs did so far
  failure = info.get('failure')
  badge, advice = None, None
  if failure and failure.get('reason') == NO_AGENT:
    status = 'danger'
    badge = "Never started"
    headline = f"{label} never started"
    # e.g. No agent of acme/app asked for work in 15 minutes: start one (`qa agent run`) and start the batch again
    verdict = (failure.get('error') or "No agent took the batch").rstrip('.')
    advice = "QA-Board stopped waiting: the batch doesn't start by itself if an agent comes back later.".replace('QA-Board', app_name)
    subject = f"{label}: never started, no agent took it"
  elif failure:
    status = 'danger'
    badge = "Out of disk space"
    advice = "Its logs may stop there, and its runs may fail too. Free some space (or ask for a bigger quota), then start the batch again."
    headline = f"{label} ran out of disk space"
    where = f" in {failure['path']}" if failure.get('path') else ''
    verdict = f"qa batch could not write{where}: {failure.get('error') or 'no space left'}"
    subject = f"{label}: out of disk space"
  elif not failed:
    headline = f"{label} is done"
    verdict = f"All {plural_number(total, 'run')} succeeded" if total > 1 else "The run succeeded"
    if not missed:
      outcome = f"{'all ' if total > 1 else ''}{plural_number(total, 'run')} succeeded"
    elif missed == total:
      outcome = f"all {plural_number(total, 'run')} miss their targets" if total > 1 else "the run misses its targets"
    else:
      outcome = f"{missed:,} of {plural_number(total, 'run')} {'misses its targets' if missed == 1 else 'miss their targets'}"
    # they worked, and some results aren't good enough
    badge = missed_text(missed) if missed and total > 1 else "Misses its targets" if missed else None
    subject = f"{label}: {outcome}"
  elif status == 'danger':
    headline = f"{label} failed"
    verdict = f"All {plural_number(total, 'run')} failed" if total > 1 else "The run failed"
    subject = f"{label}: {'all ' if total > 1 else ''}{plural_number(total, 'run')} failed"
  else:
    badge = f"{failed:,} failed"
    headline = f"{label} is done, with failures"
    verdict = f"{failed:,} of {plural_number(total, 'run')} failed"
    subject = f"{label}: {verdict}"
    if missed:
      badge, subject = f"{badge}, {missed_text(missed)}", f"{subject}, {missed_text(missed)}"
  # after the verdict, a sentence of its own
  missed_verdict = None
  if missed and not failure:
    missed_verdict = "It misses its targets" if total == 1 else "They all miss their targets" if missed == total else missed_text(missed)
  subject = f"{subject} · {info['project_name']}"

  links = {
    'results': commit_url(info['qaboard_url'], info['project_id'], info['hexsha'], batch=label),
    'failed': commit_url(info['qaboard_url'], info['project_id'], info['hexsha'], batch=label, filter='fail', selected_views='logs') if failed else None,
    'missed': commit_url(info['qaboard_url'], info['project_id'], info['hexsha'], batch=label, filter='status:missed') if missed else None,
    'tuning': commit_url(info['qaboard_url'], info['project_id'], info['hexsha'], batch=label, selected_views='tuning') if summary['combinations'] > 1 else None,
    'commit': commit_url(info['qaboard_url'], info['project_id'], info['hexsha']),
  }
  for run in summary['failed_runs']:
    run['url'] = commit_url(info['qaboard_url'], info['project_id'], info['hexsha'], batch=run.get('batch') or label, filter=f"id:{run['id']}", selected_views='logs')
  for run in summary['missed_runs']:
    run['url'] = commit_url(info['qaboard_url'], info['project_id'], info['hexsha'], batch=run.get('batch') or label, filter=f"id:{run['id']}")

  duration = format_duration(info.get('duration_s'))
  preheader = [verdict, f"after {duration}" if failure and duration != '–' else f"in {duration}" if duration != '–' and not failure else None]
  if missed_verdict:
    preheader.append(f"· {missed_verdict[0].lower()}{missed_verdict[1:]}")
  best = summary['ranking']['rows'][0] if summary['ranking'] else None
  if best:
    preheader.append(f"· best {summary['ranking']['metric']}: {best['value']} with {best['params']}")
  elif summary['metrics']:
    preheader.append('· ' + ', '.join(f"{m['label']} {m['value']}" for m in summary['metrics'][:3]))

  source = 'the web app' if info.get('source') == 'webapp' else 'the terminal'
  details: list[tuple[str, str, Optional[str]]] = [
    ('Project', info['project_name'], None),
    ('Commit', ' · '.join(x for x in (info['hexsha'][:8], info.get('branch'), info.get('commit_message')) if x), links['commit']),
    ('Batch', label, links['results']),
  ]
  if info.get('selected_group'):
    details.append(('Inputs', info['selected_group'], None))
  if len(summary['batches']) > 1:
    details.append(('Batches', ', '.join(summary['batches']), None))
  if info.get('platform'):
    details.append(('Platform', info['platform'], None))
  if summary['combinations'] > 1:
    details.append(('Tuning', f"{plural_number(summary['combinations'], 'combination')} of parameters", links['tuning']))
  details.append(('Started', ' · '.join(x for x in (info.get('started_at'), f"from {source}", f"as {info['user_name']}" if info.get('user_name') else None) if x), None))

  if failure and failure.get('reason') != NO_AGENT:
    details.append(('Error', ' · '.join(x for x in (failure.get('errno'), failure.get('error')) if x), None))
    if failure.get('path'):
      details.append(('Where', failure['path'], None))
  if info.get('source') == 'webapp':
    reason = f"You get this email because you started this batch from {app_name}."
  else:
    reason = "You get this email because you started this batch with qa batch. To stop them: export QA_NOTIFY=none."
  return {
    'status': status,
    'failure': failure,
    'badge': badge,
    'missed_verdict': missed_verdict,
    'missed_text': missed_text(missed) if missed else None,
    'advice': advice,
    'color': colors[status],
    'subject': subject,
    'preheader': ' '.join(x for x in preheader if x),
    'headline': headline,
    'verdict': verdict,
    'duration': duration,
    'links': links,
    'details': details,
    'reason': reason,
    'docs_url': info.get('docs_url'),
    'project_name': info['project_name'],
    'app_name': app_name,
  }


_environment = Environment(
  loader=FileSystemLoader(Path(__file__).parent / 'templates'),
  autoescape=select_autoescape(['html']),
  trim_blocks=True,
  lstrip_blocks=True,
)


def render_batch_email(summary, info):
  """Returns (subject, html, text)"""
  content = email_content(summary, info)
  context = {**content, 'summary': summary}
  html = _environment.get_template('batch_ended.html').render(**context)
  text = _environment.get_template('batch_ended.txt').render(**context)
  return content['subject'], html, text
