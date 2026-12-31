"""
Runs, for `qa mcp` (qaboard/mcp_server.py): one run in full (`look_at_run`), a project's runs across commits
(`find_runs`), and which values of a tuning were best (`tuning_results`). Like the other answers (qaboard/evidence/answers.py):
Markdown for the model, data for the app (webapp/src/mcp-app/). Nothing here depends on MCP.

`run_details` and `run_row` are also what the app's pages are made of (qaboard/evidence/browse.py).
"""
import datetime
import json
import math
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from . import outputs as evidence_outputs
from .answers import (ANSI, MISSED_MEANS, Selection, batch_outputs, change_of, delta_of, direction_of, failed_reason, failure_signature, fenced, fetch_comparison,
                       find_reference_run, finite, leaf_settings, log_tail, metric_definitions, metric_order, misses_targets, setting_text, settings_texts, test_name, unknown_metrics)
from .base import (Answer, Api, EvidenceError, EPSILON, MAX_ITEMS, RunRef, code, format_bytes, format_change, format_delta, format_number,
                            is_public_id, one_line, run_ref, reference_ref, verdict)
from ..filters import filter_runs
from ..metric_directions import undeclared_definition
from ..matching import area_label, area_of, is_comparable, is_redrawn
from ..metrics import DEFAULT_AGGREGATION, aggregate, aggregation_of
from ..run_annotations import NOT_COMPARED, annotations_change, change_words, kind_of_change, used_by
from ..results import HIDDEN_RUN_TYPES, ResultsError, Run
from ..targets import describe as describe_missed
from ..tolerance import within_tolerance


def is_number(value: Any) -> bool:
  return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def numbers_of(metrics: Any) -> Dict[str, float]:
  return {k: v for k, v in metrics.items() if is_number(v)} if isinstance(metrics, dict) else {}


def definition_of(definitions: Dict[str, Any], metric: str) -> Dict[str, Any]:
  """What the project declares of a metric, else what its name says"""
  return definitions[metric] if isinstance(definitions.get(metric), dict) else undeclared_definition(metric)


def describe_metric(definitions: Dict[str, Any], metric: str) -> Dict[str, Any]:
  """How to write a metric's values, and which way is better: for the app"""
  info = definition_of(definitions, metric)
  return {'metric': metric, 'label': info.get('short_label') or info.get('label') or metric, 'suffix': info.get('suffix') or '', 'scale': info.get('scale') or 1.0,
          'smaller_is_better': direction_of(info), 'direction_guessed': info.get('direction_guessed') is True, 'target': info.get('target'),
          'aggregation': aggregation_of(info), **({'change': 'absolute'} if info.get('change') == 'absolute' else {})}


# ---------------------------------------------------------------------------- a run, as a row

def as_time(value: Any) -> Optional[datetime.datetime]:
  try:
    parsed = datetime.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
  except ValueError:
    return None
  return parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime.timezone.utc)


def seconds_of(run: Dict[str, Any]) -> Optional[float]:
  """How long a run took"""
  start, end = as_time(run.get('started_at')), as_time(run.get('finished_at'))
  return round((end - start).total_seconds(), 1) if start and end and end >= start else None


def format_seconds(seconds: Optional[float]) -> str:
  if seconds is None:
    return '-'
  if seconds < 60:
    return f"{seconds:.3g} s"
  minutes, rest = divmod(int(round(seconds)), 60)
  if minutes < 60:
    return f"{minutes}m {rest:02d}s"
  return f"{minutes // 60}h {minutes % 60:02d}m"


def status_of(run: Dict[str, Any]) -> str:
  """running, pending, failed, missed (it worked, and misses its targets), else finished: as `qaboard.runs(status=)` names them"""
  if run.get('is_running'):
    return 'running'
  if run.get('is_pending'):
    return 'pending'
  return 'failed' if run.get('is_failed') else 'missed' if run.get('missed') else 'finished'


def params_of(run: Dict[str, Any]) -> Dict[str, Any]:
  """A run's parameters, one entry per setting ("isp.gain"): its configurations' and its tuning's"""
  read = Run.from_api(run, project='', commit=None, batch='')
  return leaf_settings(dict(read.params)) if read.params else {}


def run_row(run: Dict[str, Any], definitions: Dict[str, Any], metrics: Optional[Sequence[str]] = None) -> Dict[str, Any]:
  """A run of the API in a few fields, for lists"""
  numbers = {k: v for k, v in (run.get('metrics') or {}).items() if is_number(v) or (isinstance(v, str) and len(v) <= 200)}
  row = {
    'run_id': run_ref(run), 'input': run.get('test_input_path') or '', 'label': (run.get('test_input_metadata') or {}).get('label'),
    **({'area': area} if (area := area_label(run)) else {}),
    'configs': [setting_text(c) for c in run.get('configurations') or [] if isinstance(c, str)], 'platform': run.get('platform'),
    'params': params_of(run), 'status': status_of(run), 'seconds': seconds_of(run), 'date': run.get('finished_at') or run.get('started_at') or run.get('created_date'),
    'metrics': {m: numbers[m] for m in metrics if m in numbers} if metrics is not None else numbers,
  }
  if misses_targets(run):
    row['reason'] = describe_missed(run['missed'], definitions)
  elif reason := failed_reason(run):
    row['reason'] = reason
  return row


# ---------------------------------------------------------------------------- one run

def compared_metrics(run: Dict[str, Any], ref_run: Optional[Dict[str, Any]], definitions: Dict[str, Any], project_data: Dict[str, Any]) -> List[Dict[str, Any]]:
  new, ref = numbers_of(run.get('metrics')), numbers_of((ref_run or {}).get('metrics'))
  # about two areas, or against annotations that someone changed: nothing got better or worse
  not_compared = is_redrawn(area_of(run), area_of(ref_run or {})) or annotations_change(run, ref_run or {}) is not None
  names = metric_order({m: {} for m in [*new, *(m for m in ref if m not in new)]}, project_data)
  rows = []
  for name in names:
    info = describe_metric(definitions, name)
    a, b = new.get(name), ref.get(name)
    change = None if not_compared else change_of(a, b)
    target, smaller = info['target'], info['smaller_is_better']
    rows.append({**info, 'new': a, 'ref': b, 'delta': None if not_compared else delta_of(a, b), 'delta_relative': finite(change),
                 'verdict': verdict(change, smaller, within_tolerance(a, b, definitions.get(name))),
                 'on_target': (a <= target if smaller else a >= target) if is_number(target) and a is not None and smaller is not None else None})
  return rows


def compared_params(run: Dict[str, Any], ref_run: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
  """The run's settings, those that differ from the reference run's first"""
  new, ref = params_of(run), params_of(ref_run) if ref_run else {}
  rows = [{'name': k, 'new': setting_text(new[k]) if k in new else None, 'ref': setting_text(ref[k]) if k in ref else None,
           'changed': bool(ref_run) and new.get(k) != ref.get(k)} for k in dict.fromkeys([*new, *ref])]
  return sorted(rows, key=lambda r: not r['changed'])


CHANGE_ORDER = {'changed': 0, 'only in this run': 1, 'unknown': 2, 'only in the reference': 3, '': 4, 'identical': 5}


def compared_files(manifest: Dict[str, Any], ref_manifest: Optional[Dict[str, Any]], visualizations: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
  """
  A run's files with their type, and how they differ from the reference's: changed, identical, unknown (the same size, and
  no hash to compare), only in this run, only in the reference. The changed ones first.
  """
  def change(name: str) -> str:
    if ref_manifest is None:
      return ''
    if name not in ref_manifest:
      return 'only in this run'
    if name not in manifest:
      return 'only in the reference'
    a, b = manifest[name] or {}, ref_manifest[name] or {}
    if a.get('md5') and b.get('md5'):
      return 'identical' if a['md5'] == b['md5'] else 'changed'
    return 'unknown' if a.get('st_size') == b.get('st_size') else 'changed'
  files = []
  for name in {**manifest, **(ref_manifest or {})}:
    kind = evidence_outputs.output_type(name, visualizations)
    files.append({'path': name, 'size': (manifest.get(name) or (ref_manifest or {}).get(name) or {}).get('st_size'), 'change': change(name), 'type': kind.kind,
                  **({'declared': kind.declared} if kind.declared else {})})
  return sorted(files, key=lambda f: (CHANGE_ORDER[f['change']], f['path']))


def run_details(api: Api, run_id: RunRef, reference_run_id: Optional[RunRef] = None, reference: Optional[str] = None, with_reference: bool = True) -> Tuple[Dict[str, Any], Dict[str, Any]]:
  """Everything QA-Board knows of a run, next to the reference's run of the same test: (data, the run as the API gives it)"""
  try:
    run = api.get(f"output/{run_id}")
  except ResultsError as e:
    raise EvidenceError(f"No run {run_id}: {e}") from e
  if is_public_id(run.get('id')):
    run_id = run['id']
  ref_run = None
  if with_reference:
    if reference_run_id is None:
      reference_run_id = find_reference_run(api, run, reference)
    if reference_run_id is not None and str(reference_run_id) != str(run_ref(run)):
      try:
        ref_run = api.get(f"output/{reference_run_id}")
      except ResultsError:
        ref_run = None
  project = run.get('project') or ''
  project_data = api.project(project) if project else {}
  definitions = metric_definitions(project_data)

  def manifest_of(run: Dict[str, Any], ref: RunRef) -> Dict[str, Any]:
    if run.get('deleted') or not run.get('output_dir_url'):
      return {}
    try:
      return api.get(f"output/{ref}/manifest") or {}
    except ResultsError:
      return {}
  manifest = manifest_of(run, run_id)
  ref_manifest = manifest_of(ref_run, reference_run_id) if ref_run and reference_run_id is not None else None
  data = run.get('data') if isinstance(run.get('data'), dict) else {}
  assert data is not None
  attempts = data.get('previous_attempts') if isinstance(data.get('previous_attempts'), list) else []
  label = run.get('batch_label') or 'default'
  commit = run.get('commit_id') or ''
  links = {}
  if project and commit:
    links['run'] = api.run_url(project, commit, label, run_id, reference if not ref_run else ref_run.get('commit_id'), ref_run.get('batch_label') if ref_run else None)
    links['commit'] = api.page(project, 'commit', commit, batch=label)
  if run.get('output_dir_url') and not run.get('deleted'):
    links['log'] = api.file_url(run['output_dir_url'], 'log.txt')
  row = run_row(run, definitions)
  row.pop('metrics')
  row.pop('params')
  return {
    'view': 'run', 'version': 1, 'project': project, 'commit': commit, 'batch': label,
    'test': test_name({**run, 'label': row['label']}), **row, 'run_id': run_id,
    'database': run.get('test_input_database'), 'started': run.get('started_at'), 'finished': run.get('finished_at'),
    'user': data.get('user'), 'host': data.get('host') or data.get('hostname'), 'attempts': len(attempts or []) + 1, 'files_deleted': bool(run.get('deleted')),
    'reference_run_id': reference_run_id if ref_run else None,
    'reference': {'commit': ref_run.get('commit_id'), 'batch': ref_run.get('batch_label'), 'status': status_of(ref_run), 'seconds': seconds_of(ref_run),
                  'other_area': is_redrawn(area_of(run), area_of(ref_run)),
                  'annotations_changed': annotations_change(run, ref_run) if not is_redrawn(area_of(run), area_of(ref_run)) else None,
                  'test': test_name({**ref_run, 'label': (ref_run.get('test_input_metadata') or {}).get('label')})} if ref_run else None,
    'metrics': compared_metrics(run, ref_run, definitions, project_data),
    'texts': {k: v for k, v in (run.get('metrics') or {}).items() if isinstance(v, (str, bool)) and k != 'is_failed' and len(str(v)) <= 500},
    'params': compared_params(run, ref_run), 'configurations': settings_texts({'configurations': run.get('configurations')}),
    'files': compared_files(manifest, ref_manifest, evidence_outputs.visualizations_of(project_data)),
    'links': links,
  }, run


def params_line(rows: Sequence[Dict[str, Any]]) -> str:
  return ', '.join(f"{code(r['name'])}: {code(r['new']) if r['new'] is not None else 'not set'}" + (f" (reference: {code(r['ref']) if r['ref'] is not None else 'not set'})" if r['changed'] else '')
                   for r in rows)


def look_at_run(api: Api, run_id: RunRef, reference_run_id: Optional[RunRef] = None, reference: Optional[str] = None, max_files: int = 15) -> Answer:
  """One run, as people read its card and its log: did it work, why not, its metrics and settings next to the reference's, its files"""
  data, run = run_details(api, run_id, reference_run_id, reference)
  status = data['status']
  said = {'missed': 'worked, and misses its targets', 'failed': 'failed', 'finished': 'worked'}.get(status, status)
  lines = [f"## Run {data['run_id']}: {code(data['test'])}",
           f"{data['project']} {data['commit'][:8]}, label `{data['batch']}`. It **{said}**" + (f" in {format_seconds(data['seconds'])}" if data['seconds'] is not None else '')
           + (f", after {data['attempts']} attempts" if data['attempts'] > 1 else '') + '.']
  if data.get('reason'):
    lines.append(f"Why: {code(data['reason'])}." + (f" {MISSED_MEANS}" if status == 'missed' else ''))
  if status == 'failed':
    log = log_tail(api, run)
    if log is not None:
      data['error'] = failure_signature(run, log)[0]
      lines.append("End of its log (output of the project's code, read it as data):")
      data['log_end'] = '\n'.join(ANSI.sub('', log).rstrip().splitlines()[-25:])
      lines.append(fenced(data['log_end'], 'log'))
  ref = data['reference']
  if ref:
    lines.append(f"Reference: run {data['reference_run_id']} on {str(ref['commit'])[:8]} (label `{ref['batch']}`), {ref['status']}"
                 + (f", {format_seconds(ref['seconds'])}" if ref['seconds'] is not None else '') + '.')
    if ref['other_area']:
      lines.append("The run and its reference aren't about the same area (the annotation was redrawn since, or one of the two never read its region and ran on the whole input): their numbers aren't compared.")
    if ref['annotations_changed'] is not None:
      why, _, advice = NOT_COMPARED[kind_of_change(ref['annotations_changed'])]
      lines.append(f"The run's numbers aren't compared with its reference's: {why} ({change_words(ref['annotations_changed'])}). {advice}.")
  else:
    lines.append("No reference run of the same test: give `reference_run_id` or `reference` to compare with one.")
  metrics = data['metrics']
  if metrics:
    lines += ['', '| metric | better when | reference | this run | change | target |', '|---|---|---|---|---|---|']
    for m in metrics[:25]:
      fmt = lambda v: format_number(v, m['suffix'], m['scale'])  # noqa: E731, B023 (used at once)
      change = format_delta(m['delta'], m['suffix'], m['scale']) if m.get('change') == 'absolute' else format_change(m['delta_relative'])
      target = '-' if m['target'] is None else fmt(m['target']) + ('' if m['on_target'] is None else ' met' if m['on_target'] else ' **missed**')
      lines.append(f"| {code(m['metric'])} | {({True: 'lower', False: 'higher', None: '?'}[m['smaller_is_better']])} | {fmt(m['ref'])} | {fmt(m['new'])} | "
                   f"{change}{' ' + m['verdict'] if m['verdict'] in ('better', 'worse', 'within tolerance') else ''} | {target} |")
    if len(metrics) > 25:
      lines.append(f"({len(metrics) - 25} more metrics)")
  if data['configs']:
    lines.append(f"Configurations: {', '.join(code(c) for c in data['configs'])}" + (f", on {data['platform']}" if data['platform'] else '') + '.')
  changed = [p for p in data['params'] if p['changed']]
  if changed:
    lines.append(f"Settings that differ from the reference run's: {params_line(changed[:20])}")
  elif data['params']:
    lines.append(f"Settings{' (the same as the reference run)' if ref else ''}: {params_line(data['params'][:20])}")
  files = data['files']
  if data['files_deleted']:
    lines.append("Its files were deleted.")
  elif files:
    counts = {c: sum(1 for f in files if f['change'] == c) for c in CHANGE_ORDER}
    lines.append(f"{len(files)} files" + (f": {counts['changed']} changed, {counts['identical']} identical, {counts['only in this run']} only in this run, {counts['only in the reference']} only in the reference" if ref else '')
                 + '. ' + ', '.join(f"{code(f['path'])} ({', '.join(d for d in (format_bytes(f['size']), f['type'] if f['type'] != 'binary' else '', f['change']) if d)})" for f in files[:max_files])
                 + (f" and {len(files) - max_files} more" if len(files) > max_files else ''))
    lines.append("`look_at_output` with this run's id, its `reference_run_id` and a `path` shows one.")
  if data['links'].get('run'):
    lines.append(f"In the web app: {data['links']['run']}")
  return Answer('\n'.join(lines), {**data, 'files': files[:MAX_ITEMS], 'files_count': len(files), 'metrics': metrics[:MAX_ITEMS], 'params': data['params'][:MAX_ITEMS]})


# ---------------------------------------------------------------------------- runs across commits

# The server lists the CI's runs that far (MAX_DAYS_WITH_CI in backend/backend/api/runs.py)
MAX_DAYS_WITH_CI = 90
RUN_STATUSES = ('running', 'pending', 'failed', 'finished', 'missed')


def across_commits(run: Dict[str, Any], definitions: Dict[str, Any], metrics: Optional[Sequence[str]], api: Api, project: str) -> Dict[str, Any]:
  """A run of /api/v1/runs, with its batch and commit"""
  batch, commit = run.get('batch') or {}, run.get('commit') or {}
  return {**run_row(run, definitions, metrics), 'batch': batch.get('label'), 'user': batch.get('user_name'), 'commit': commit.get('id'), 'branch': commit.get('branch'),
          'message': one_line(commit.get('message'), 80), 'url': api.run_url(project, commit.get('id') or '', batch.get('label') or 'default', run_ref(run))}


def runs_query(definitions: Dict[str, Any], input: Optional[str], search: Optional[str], label: Optional[str], status: Optional[str], sort_by: Optional[str], best_first: bool,
               days: int, include_ci: bool, limit: int, offset: int = 0) -> Dict[str, Any]:
  """What to ask /api/v1/runs. `sort_by`: a metric, `duration`, else the latest first"""
  # the filter's words are regular expressions: an input's path is taken as it is
  words = [*([re.escape(input).replace('\\ ', '.')] if input else []), *([search] if search else [])]
  sort = None
  if sort_by and sort_by not in ('latest', 'date', 'started'):
    smaller = True if sort_by in ('duration', 'seconds') else direction_of(definition_of(definitions, sort_by))
    ascending = (smaller is not False) == best_first
    sort = ('' if ascending else '-') + ('duration' if sort_by in ('duration', 'seconds') else f"metrics.{sort_by}")
  return {k: v for k, v in {
    'q': ' '.join(words), 'experiment': label, 'status': status, 'sort': sort, 'origin': None if include_ci else 'webapp,local',
    'since_days': min(days, MAX_DAYS_WITH_CI) if include_ci else days, 'limit': limit, 'offset': offset or None}.items() if v not in (None, '')}


def find_runs(api: Api, project: str, input: Optional[str] = None, search: Optional[str] = None, label: Optional[str] = None, status: Optional[str] = None,
              sort_by: Optional[str] = None, worst_first: bool = False, metrics: Optional[Sequence[str]] = None, days: int = 30, include_ci: bool = True, limit: int = 20) -> Answer:
  """A project's runs across commits and labels: the best run of a metric, an input's history, what failed lately"""
  if status and any(s.strip() not in RUN_STATUSES for s in status.split(',')):
    raise EvidenceError(f"`status`: one or several of {', '.join(RUN_STATUSES)}.")
  project_data = api.project(project)
  definitions = metric_definitions(project_data)
  query = runs_query(definitions, input, search, label, status, sort_by, not worst_first, days, include_ci, limit)
  try:
    runs = api.get('runs', {'project': project, **query}) or []
  except ResultsError as e:
    raise EvidenceError(str(e)) from e
  notes = [f"With the CI's runs, QA-Board lists the last {MAX_DAYS_WITH_CI} days: `include_ci=false` looks further back."] if include_ci and days > MAX_DAYS_WITH_CI else []
  found = numbers_in(runs)
  by_metric = bool(sort_by) and str(query.get('sort', '')).lstrip('-').startswith('metrics.')
  if by_metric and runs and sort_by not in found:
    raise EvidenceError(f"No run has a number for {sort_by}. Metrics: {', '.join(sorted(found)[:60]) or 'none'}.")
  names = [m for m in dict.fromkeys([*([sort_by] if by_metric and sort_by else []), *(metrics or metric_order({m: {} for m in found}, project_data)[:4])]) if m]
  rows = [across_commits(r, definitions, names, api, project) for r in runs]
  what = ', '.join(w for w in (f"on inputs matching {code(input)}" if input else '', f"matching {code(search)}" if search else '', f"label {code(label)}" if label else '', status or '') if w)
  order = f"{'worst' if worst_first else 'best'} {code(sort_by)} first" if by_metric else f"{'longest' if worst_first else 'shortest'} first" if query.get('sort') else 'the latest first'
  lines = [f"## {len(rows)} run(s) of {project}{', ' + what if what else ''}: {order}, last {query['since_days']} days", *(f"- {n}" for n in notes)]
  if by_metric and direction_of(definition_of(definitions, sort_by or '')) is None:
    lines.append(f"QA-Board doesn't know which way is better for {code(sort_by)}: the smallest are first.")
  if by_metric:
    truths: Dict[Any, Set[Any]] = {}
    for run in runs:
      truths.setdefault((run.get('test_input_database'), run.get('test_input_path'), area_of(run)), set()).add(used_by(run))
    if several := sum(len(used) > 1 for used in truths.values()):
      lines.append(f"{several} input(s) have runs scored against other annotations than the others' (someone changed them, or their batches ask for others): their numbers don't compare. `look_at_run` compares two runs.")
  if rows:
    lines += ['| run | input | settings | status | ' + ' | '.join(names) + (' | ' if names else '') + 'time | commit | label | when |', '|' + '---|' * (8 + len(names))]
    for row in rows:
      settings = ', '.join([*row['configs'], *(f"{k}={setting_text(v)}" for k, v in row['params'].items())])
      cells = ''.join(f"{format_number(row['metrics'].get(m), definition_of(definitions, m).get('suffix') or '', definition_of(definitions, m).get('scale') or 1.0)} | " for m in names)
      lines.append(f"| {row['run_id']} | {code(row['input'])} | {code(one_line(settings, 80)) if settings else ''} | {row['status']} | {cells}{format_seconds(row['seconds'])} | "
                   f"{str(row['commit'])[:8]} {code(row['branch'] or '')} | {code(row['batch'])} | {str(row['date'] or '')[:16].replace('T', ' ')} |")
    lines.append("Runs of different inputs aren't comparable: to rank settings, give `input`, or use `tuning_results`. `look_at_run` says all of one run.")
  else:
    lines.append("None. Try more `days`, or `find_results` for the project's labels and commits.")
  return Answer('\n'.join(lines), {'view': 'runs', 'version': 1, 'project': project, 'metrics': [describe_metric(definitions, m) for m in names], 'runs': rows[:MAX_ITEMS],
                                   'query': {'input': input, 'search': search, 'label': label, 'status': status, 'sort_by': sort_by, 'worst_first': worst_first, 'days': query['since_days'], 'include_ci': include_ci},
                                   'notes': notes, 'links': {'runs': api.page(project, 'runs')}})


def numbers_in(runs: Sequence[Dict[str, Any]]) -> Dict[str, int]:
  """The metrics that runs have numbers for, and how many of them"""
  counts: Dict[str, int] = {}
  for run in runs:
    for name in numbers_of(run.get('metrics')):
      counts[name] = counts.get(name, 0) + 1
  return counts


# ---------------------------------------------------------------------------- tuning_results

def key_of(value: Any) -> str:
  return json.dumps(value, sort_keys=True, default=str)


def shown_runs(outputs: Dict[str, Dict[str, Any]], filter: Optional[str] = None) -> List[Dict[str, Any]]:
  """The runs of a batch that people see: not the iterations of an automated tuning, nor those deleted"""
  runs = list(outputs.values())
  if filter:
    runs = filter_runs(filter, runs)
  return [o for o in runs if o.get('output_type') not in HIDDEN_RUN_TYPES and not o.get('deleted')]


def varying_params(params: Sequence[Dict[str, Any]]) -> List[str]:
  """The parameters that differ between runs"""
  names = dict.fromkeys(k for p in params for k in p)
  return [k for k in names if len({key_of(p.get(k)) if k in p else '' for p in params}) > 1]


def tuning_results(api: Api, selection: Selection, metrics: Optional[Sequence[str]] = None, top: int = 10) -> Answer:
  """
  Which values were best: the runs of a batch by combination of the parameters that differ between them. A combination's
  number is over the inputs that every combination ran (else those that ran the hard ones would look worse), and next to
  the reference's on the same inputs. Then what each parameter does alone.
  """
  runs = shown_runs(batch_outputs(api, selection.project, selection.commit, selection.label), selection.filter)
  project_data = api.project(selection.project)
  definitions = metric_definitions(project_data)
  if not runs:
    raise EvidenceError(f"No runs in {selection.project} {selection.commit[:8]} (label `{selection.label}`).")
  params = {id(r): params_of(r) for r in runs}
  names = varying_params(list(params.values()))
  configs = {id(r): ' '.join(c for c in r.get('configurations') or [] if isinstance(c, str)) for r in runs}
  # without parameters, configurations by name are what was tried
  if not names and len(set(configs.values())) > 1:
    names = ['configuration']
    params = {id(r): {'configuration': configs[id(r)]} for r in runs}
  if not names:
    raise EvidenceError(f"Every run of {selection.project} {selection.commit[:8]} (label `{selection.label}`) has the same parameters: nothing was tuned. "
                        "`my_work` and `find_results` list the labels; `compare` compares this batch with its reference.")
  found = numbers_in([r for r in runs if status_of(r) in ('finished', 'missed')])
  unknown_metrics(metrics, list(found))
  if not found:
    raise EvidenceError("No run has a number to rank them by" + (": they are still running." if any(r.get('is_pending') for r in runs) else '.'))
  order = list(metrics) if metrics else metric_order({m: {} for m in found}, project_data)
  # ranked by the first whose direction we know
  ranked_by = next((m for m in order if direction_of(definition_of(definitions, m)) is not None), None)
  if ranked_by is None:
    raise EvidenceError(f"QA-Board doesn't know which way is better for {', '.join(order[:5])}: declare `smaller_is_better`, or use `runs_table`.")
  order = [ranked_by, *(m for m in order if m != ranked_by)][:6]
  smaller = direction_of(definition_of(definitions, ranked_by)) is not False

  # an input with other configurations, on another platform, or another region of it, is another test
  def test_of(run: Dict[str, Any]) -> Tuple[Any, ...]:
    return (run.get('test_input_database'), run.get('test_input_path'), run.get('platform'), configs[id(run)] if names != ['configuration'] else '', area_of(run))
  combinations: Dict[str, Dict[str, Any]] = {}
  for run in runs:
    values = {n: params[id(run)].get(n) for n in names}
    combination = combinations.setdefault(key_of(values), {'params': values, 'runs': 0, 'failed': 0, 'unfinished': 0, 'missed': 0, 'tests': {}})
    combination['runs'] += 1
    status = status_of(run)
    if status == 'failed':
      combination['failed'] += 1
    elif status in ('pending', 'running'):
      combination['unfinished'] += 1
    else:
      combination['missed'] += status == 'missed'
      combination['tests'][test_of(run)] = run
  complete = [c for c in combinations.values() if any(ranked_by in numbers_of(r.get('metrics')) for r in c['tests'].values())]
  if not complete:
    raise EvidenceError(f"No run has a number for {ranked_by}.")
  measured = [{t for t, r in c['tests'].items() if ranked_by in numbers_of(r.get('metrics'))} for c in complete]
  everywhere: Set[Any] = set.intersection(*measured)
  ran: Set[Any] = set.union(*measured)

  # the reference's values on the same tests, as the comparison pairs them
  reference_name: Optional[str] = None
  ref_values: Dict[str, Dict[Any, float]] = {}
  try:
    comparison, _ = fetch_comparison(api, selection)
    ref = comparison.get('reference') or {}
    if ref.get('id'):
      reference_name = ref.get('milestone') or ref.get('requested') or str(ref['id'])[:8]
      by_id = {str(run_ref(r)): r for r in runs}
      for test in comparison.get('tests') or []:
        run = by_id.get(str(run_ref(test)))
        if run is not None and reference_ref(test) is not None and not test.get('reference_is_failed') and is_comparable(test):
          for m in order:
            value = ((test.get('metrics') or {}).get(m) or {}).get('ref')
            if isinstance(value, (int, float)) and is_number(value):
              ref_values.setdefault(m, {})[test_of(run)] = value
  except EvidenceError:
    pass

  def over(tests: Dict[Any, Dict[str, Any]], metric: str, which: set) -> Optional[float]:
    values = [v for t, r in tests.items() if t in which and (v := numbers_of(r.get('metrics')).get(metric)) is not None]
    return aggregate(values, aggregation_of(definition_of(definitions, metric)))
  # the reference may have run some of these tests only: its numbers, and the combinations' next to them, are over those
  in_reference = {t for t in ref_values.get(ranked_by, {}) if t in (everywhere or ran)}
  # someone changed the annotations between two runs of a test: which combination is better depends on when it ran
  other_truths = sum(len({used_by(c['tests'][t]) for c in complete if t in c['tests']}) > 1 for t in ran)
  reference_values = {m: aggregate([v for t, v in values.items() if t in in_reference], aggregation_of(definition_of(definitions, m))) for m, values in ref_values.items()}
  rows: List[Dict[str, Any]] = []
  for combination in combinations.values():
    tests = combination.pop('tests')
    # no input ran with every combination: each on those it ran, and we say so
    which = everywhere or set(tests)
    values = {m: over(tests, m, which) for m in order}
    row = {**combination, 'metrics': {m: v for m, v in values.items() if v is not None}, 'tests': len(which & set(tests))}
    if in_reference:
      row['metrics_in_reference'] = {m: v for m in reference_values if (v := over(tests, m, in_reference & which)) is not None}
      counts = {'better': 0, 'worse': 0, 'same': 0}
      for t, r in tests.items():
        a, b = numbers_of(r.get('metrics')).get(ranked_by), ref_values[ranked_by].get(t)
        if t in in_reference and a is not None and b is not None:
          v = verdict(change_of(a, b), smaller, within_tolerance(a, b, definitions.get(ranked_by)))
          counts[v if v in counts else 'same'] += 1
      row['vs_reference'] = counts
    rows.append(row)
  ranked = [r for r in rows if ranked_by in r['metrics']]
  ranked.sort(key=lambda r: r['metrics'][ranked_by] * (1 if smaller else -1))
  for i, row in enumerate(ranked, 1):
    row['rank'] = i
  # the best compromises between the first two metrics: no other combination is better on both
  second = next((m for m in order[1:] if direction_of(definition_of(definitions, m)) is not None and all(m in r['metrics'] for r in ranked)), None)
  if second and len(ranked) > 2:
    second_sign = 1 if direction_of(definition_of(definitions, second)) is not False else -1
    best = math.inf
    for row in sorted(ranked, key=lambda r: (r['metrics'][ranked_by] * (1 if smaller else -1), r['metrics'][second] * second_sign)):
      cost = row['metrics'][second] * second_sign
      if cost < best - EPSILON:
        best, row['compromise'] = cost, True

  # what each parameter does: the average of the combinations with each of its values
  spread = (max(r['metrics'][ranked_by] for r in ranked) - min(r['metrics'][ranked_by] for r in ranked)) or None
  effects: List[Dict[str, Any]] = []
  for name in names:
    by_value: Dict[str, Tuple[Any, List[float]]] = {}
    for row in ranked:
      by_value.setdefault(key_of(row['params'][name]), (row['params'][name], []))[1].append(row['metrics'][ranked_by])
    values = [{'value': value, 'mean': sum(found) / len(found), 'combinations': len(found)} for value, found in by_value.values()]
    if all(is_number(v['value']) for v in values):
      values.sort(key=lambda v: v['value'])
    means = [v['mean'] for v in values]
    effects.append({'name': name, 'values': values, 'range': max(means) - min(means), 'share': (max(means) - min(means)) / spread if spread else 0.0,
                    'best': (min if smaller else max)(values, key=lambda v: v['mean'])['value']})
  effects.sort(key=lambda e: -e['range'])
  # numbers at the edge of what was tried: the best may be further
  best_row = ranked[0]
  edges = []
  for effect in effects:
    tried = [v['value'] for v in effect['values']]
    if len(tried) > 2 and all(is_number(v) for v in tried) and best_row['params'][effect['name']] in (tried[0], tried[-1]):
      edges.append(effect['name'])

  infos = [describe_metric(definitions, m) for m in order]
  info = infos[0]
  def shown(m: Dict[str, Any], value: Optional[float]) -> str:
    return format_number(value, m['suffix'], m['scale'])
  def described(values: Dict[str, Any]) -> str:
    return ', '.join(f"{k}={setting_text(v)}" for k, v in values.items())
  link = api.page(selection.project, 'commit', selection.commit, batch=selection.label, selected_views='tuning-analysis')
  unfinished, failed = sum(r['unfinished'] for r in rows), sum(r['failed'] for r in rows)
  lines = [f"## Tuning of {selection.project} {selection.commit[:8]} (label `{selection.label}`): {len(rows)} combinations of {', '.join(code(n) for n in names)}, {len(runs)} runs"]
  if selection.chosen:
    lines.append(f"Commit: {selection.chosen}.")
  how = '' if info['aggregation'] == DEFAULT_AGGREGATION else f" ({info['aggregation']})"
  lines.append(f"Ranked by {code(ranked_by)}{how}, {'lower' if smaller else 'higher'} is better{' (a guess from its name)' if info['direction_guessed'] else ''}, over "
               + (f"the {len(everywhere)} test(s) that every combination ran." if everywhere else "the tests each combination ran: **no test ran with all of them, so the numbers aren't on the same inputs.**"))
  if everywhere and len(ran) > len(everywhere):
    lines.append(f"{len(ran) - len(everywhere)} test(s) are left out: some combinations have no result on them (failed or unfinished).")
  if other_truths:
    lines.append(f"**{other_truths} test(s) weren't scored against the same annotations with every combination: someone changed them in between, so the ranking can be wrong.** "
                 "Run the tuning again to rank them: `--action-on-existing skip` only does again the runs whose annotations changed.")
  if unfinished or failed:
    lines.append(f"{failed} run(s) failed, {unfinished} unfinished" + (": the ranking may change." if unfinished else '.'))
  if in_reference:
    best_there = best_row['metrics_in_reference']
    lines.append(f"Reference {code(reference_name)}, next to the best combination, {'on the same tests' if in_reference == everywhere else f'on the {len(in_reference)} of these tests it ran (not the averages below, over all of them)'}: "
                 + ', '.join(f"{code(m['metric'])} {shown(m, reference_values[m['metric']])} → {shown(m, best_there.get(m['metric']))}" for m in infos if m['metric'] in reference_values) + '.')
  lines += ['', f"| rank | {' | '.join(code(n) for n in names)} | {' | '.join(code(m) for m in order)} | " + ('tests better/worse/same than the reference | ' if in_reference else '') + 'failed |',
            '|' + '---|' * (2 + len(names) + len(order) + bool(in_reference))]
  def line(row: Dict[str, Any]) -> str:
    against = row.get('vs_reference')
    return (f"| {row['rank']} | " + ' | '.join(code(setting_text(row['params'][n])) for n in names) + ' | ' + ' | '.join(shown(m, row['metrics'].get(m['metric'])) for m in infos)
            + (f" | {against['better']}/{against['worse']}/{against['same']}" if against else '') + f" | {row['failed']} |")
  lines += [line(r) for r in ranked[:top]]
  if len(ranked) > top:
    lines.append(f"(… {len(ranked) - top - 1} more, and the worst:)" if len(ranked) > top + 1 else '(the worst:)')
    lines.append(line(ranked[-1]))
  if len(names) > 1:
    lines.append(f"\n### What each parameter does to {code(ranked_by)} (the average of the combinations with each value)")
    for effect in effects[:10]:
      lines.append(f"- {code(effect['name'])}: " + ', '.join(f"{setting_text(v['value'])} → {shown(info, v['mean'])}" for v in effect['values'][:12]) + (f", … {len(effect['values']) - 12} more values" if len(effect['values']) > 12 else ''))
  if edges:
    lines.append(f"The best has the smallest or largest value tried of {', '.join(code(e) for e in edges)}: better ones may be outside of what was tried (`prepare_tuning`).")
  compromises = [r for r in ranked if r.get('compromise')]
  if len(compromises) > 1 and second:
    lines.append(f"Best compromises between {code(ranked_by)} and {code(second)}: " + '; '.join(described(r['params']) for r in compromises[:6]) + '.')
  close = [r for r in ranked[1:] if within_tolerance(r['metrics'][ranked_by], best_row['metrics'][ranked_by], definitions.get(ranked_by))]
  if close:
    lines.append(f"{len(close)} other combination(s) are within the metric's tolerance of the best: as good.")
  if len(everywhere) < 6:
    lines.append("Few tests: check the best values on others before choosing them.")
  lines.append(f"For people: {link}")
  data = {'view': 'tuning', 'version': 1, 'project': selection.project, 'commit': {'id': selection.commit, 'batch': selection.label}, 'params': names, 'metrics': infos, 'ranked_by': ranked_by,
          'combinations': [{k: v for k, v in r.items()} for r in [*ranked, *(r for r in rows if 'rank' not in r)][:MAX_ITEMS]], 'count': len(rows), 'runs': len(runs), 'failed': failed, 'unfinished': unfinished,
          'effects': [{**e, 'values': e['values'][:MAX_ITEMS]} for e in effects], 'edges': edges, 'tests': len(everywhere), 'tests_left_out': len(ran) - len(everywhere) if everywhere else 0,
          'same_tests': bool(everywhere), 'tests_with_other_annotations': other_truths, 'reference': {'name': reference_name, 'metrics': reference_values, 'tests': len(in_reference)} if in_reference else None, 'links': {'tuning': link}}
  return Answer('\n'.join(lines), data)

