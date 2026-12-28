"""
The pages of `qa mcp`'s app (webapp/src/mcp-app/): what people browse in the conversation, whole, where the tools' answers
(qaboard/evidence.py) are cut to what a model reads. One tool gives them all, `browse` (qaboard/mcp_server.py), which
hosts don't offer to models: the app calls it as people click. Nothing here depends on MCP.

    home      the projects with their latest results and activity, and the person's own work
    project   its commits with their batches and main metrics, branches, milestones, metrics
    batch     every run of a commit's batch, with its metrics next to the reference's
    run       one run (evidence_runs.run_details)
    runs      a project's runs across commits
    inputs    the inputs a project ran
    open      the one that a URL of the web app shows, or that a project, a commit or a run is about

Everything is read with the person's token, and only read. An app that is newer than `qa` asks for pages it doesn't know: it
gets an error that says to upgrade, and shows it. What this `qa` has, answers say it themselves: `CAN`.
"""
import base64
import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote, unquote, urlsplit

from . import evidence_outputs
from .evidence import (Image, batch_outputs, batches_of, fetch_comparison, metric_definitions, metric_order, missed_in_reference, misses_targets, project_row, run_with_files, select)
from .evidence_base import Answer, Api, EvidenceError, RunRef, code, one_line, run_ref, reference_ref
from .evidence_runs import across_commits, describe_metric, is_number, key_of, numbers_in, numbers_of, run_details, run_row, runs_query, shown_runs, varying_params
from .evidence_work import days_ago, my_work, whoami
from .metrics import aggregation_of
from .results import ResultsError

# What the app can ask this version of `qa`, in the data of each answer: the app hides what it can't have
CAN = ('browse', 'thumbnails', 'media', 'tuning_results')
PAGES = ('home', 'project', 'batch', 'run', 'runs', 'inputs')
# The web app's pages of a project (webapp/src/route_paths.js), and the app's that shows the same
PAGES_OF_PROJECTS = {'commits': 'project', 'committer': 'project', 'history': 'project', 'trends': 'project', 'dashboard': 'project', 'milestones': 'project', 'settings': 'project',
                     'runs': 'runs', 'inputs': 'inputs'}

# A page is one message to the client: past this, the app says that the rest is in the web app
MAX_RUNS = 2000
MAX_METRICS = 40
MAX_PROJECTS = 1000
COMMITS = 30
LISTED = 100
# Requests to QA-Board at the same time, for one page
AT_ONCE = 6
# Thumbnails: how many at a time, their largest side
MAX_THUMBNAILS = 32
THUMBNAIL_BYTES = 200_000


def browse(api: Api, page: str, url: Optional[str] = None, project: Optional[str] = None, commit: Optional[str] = None, label: Optional[str] = None,
           reference: Optional[str] = None, reference_label: Optional[str] = None, run_id: Optional[RunRef] = None, reference_run_id: Optional[RunRef] = None,
           branch: Optional[str] = None, search: Optional[str] = None, input: Optional[str] = None, status: Optional[str] = None, sort_by: Optional[str] = None,
           worst_first: bool = False, days: int = 30, offset: int = 0, limit: Optional[int] = None) -> Answer:
  if page == 'open':
    page, project = place_of(api, url, project, commit, run_id)
    url = url if page == 'batch' else None
  if page not in PAGES:
    raise EvidenceError(f"This `qa` has no page {code(page)}: upgrade it (pip install --upgrade \"qaboard[mcp]\"), or open it in the web app.")
  if page == 'home':
    data = home(api)
  elif page == 'run':
    if run_id is None:
      raise EvidenceError("Which run? Give `run_id`.")
    data, _ = run_details(api, run_id, reference_run_id, reference)
  elif page == 'batch':
    data = batch_page(api, url, project, commit, label, reference, reference_label, branch)
  else:
    if not project:
      raise EvidenceError("Which project?")
    if page == 'project':
      data = project_page(api, project, branch, search, offset, limit or COMMITS)
    elif page == 'runs':
      data = runs_page(api, project, input, search, label, status, sort_by, worst_first, days, offset, limit or LISTED)
    else:
      data = inputs_page(api, project, search, offset, limit or LISTED)
  return Answer(f"QA-Board's {page} page, for its app: it's in this answer's data. Models: call `find_results`, `compare`, `look_at_run`, `find_runs`.", data)


def place_of(api: Api, url: Optional[str], project: Optional[str] = None, commit: Optional[str] = None, run_id: Optional[RunRef] = None) -> Tuple[str, Optional[str]]:
  """The page to open, and its project: from a URL of the web app, any page of it, or from what's given"""
  page = None
  if url:
    ours = next((ours for ours in (api.server, api.public_url) if url == ours or url.startswith((f"{ours}/", f"{ours}?"))), None)
    if ours is None:
      raise EvidenceError(f"{url} isn't a page of {api.public_url}, the QA-Board this reads.")
    segments = [s for s in unquote(urlsplit(url[len(ours):]).path).split('/') if s]
    # projects' names have slashes: the page's name is what ends them
    at = next((i for i, s in enumerate(segments) if i and (s == 'commit' or s in PAGES_OF_PROJECTS)), len(segments))
    project = project or '/'.join(segments[:at]) or None
    page = ('batch' if segments[at] == 'commit' else PAGES_OF_PROJECTS[segments[at]]) if at < len(segments) else None
  if run_id is not None:
    return 'run', project
  if commit:
    return 'batch', project
  return page or ('project' if project else 'home'), project


def together(*calls: Callable[[], Any]) -> List[Any]:
  """What the calls answer, asked at the same time: a page shows once it has them all"""
  with ThreadPoolExecutor(min(AT_ONCE, len(calls))) as pool:
    return [future.result() for future in [pool.submit(call) for call in calls]]


def or_nothing(call: Callable[[], Any], nothing: Any) -> Any:
  """For the parts a page does without"""
  try:
    return call()
  except (ResultsError, EvidenceError):
    return nothing


# ---------------------------------------------------------------------------- home

def home(api: Api) -> Dict[str, Any]:
  def person():
    me = whoami(api)
    return {'user_name': me['user_name'], 'full_name': me.get('full_name') or me['user_name']}
  projects, me, work = together(
    lambda: api.get('projects', {'summary': 'true'}) or {},
    lambda: or_nothing(person, None),
    lambda: or_nothing(lambda: my_work(api, days=30).data, None),
  )
  items = projects.items() if isinstance(projects, dict) else [(p.get('id'), p) for p in projects]
  rows = sorted((project_row(name, info or {}) for name, info in items), key=lambda p: str(p['latest'] or ''), reverse=True)
  return {'view': 'home', 'version': 1, 'server': api.public_url, 'user': me, 'projects': rows[:MAX_PROJECTS], 'count': len(rows),
          'batches': (work or {}).get('batches') or [], 'milestones': (work or {}).get('milestones') or [], 'links': {'home': api.public_url}}


# ---------------------------------------------------------------------------- a project

def project_page(api: Api, project: str, branch: Optional[str], search: Optional[str], offset: int, limit: int) -> Dict[str, Any]:
  project_data = api.project(project)
  definitions = metric_definitions(project_data)
  config = (project_data.get('qatools_config') or {}).get('project') or {}
  metrics = [describe_metric(definitions, m) for m in metric_order(definitions, project_data)]
  # those its lists show, in the order the web app gives them
  shown = metrics[:3]
  params: Dict[str, Any] = {'project': project, 'limit': limit + 1, 'offset': offset, 'metrics': json.dumps({m['metric']: m['target'] for m in shown})}
  if search:
    params['q'] = search
  else:
    params['from'] = days_ago(365)

  def milestones() -> List[Dict[str, Any]]:
    found = api.get('milestones', {'project': project}) or {}
    return [{'label': m.get('label'), 'name': m.get('label') if m.get('shared', True) else f"#{m.get('number') or m.get('public_id') or m.get('id')}",
             'commit': m.get('commit'), 'batch': m.get('batch') or 'default', 'branch': m.get('branch'), 'notes': one_line(m.get('notes'), 200), 'shared': m.get('shared', True), 'mine': bool(m.get('is_mine')),
             'date': m.get('created_at') or m.get('updated_at'), 'owner': (m.get('owner') or {}).get('full_name') if isinstance(m.get('owner'), dict) else None}
            for m in (found.get('milestones') or [] if isinstance(found, dict) else found) if isinstance(m, dict)]
  # later pages of the list only need the commits
  first = offset == 0
  commits, branches, saved = together(
    lambda: api.get(f"commits/{quote(branch, safe='')}" if branch else 'commits', params) or [],
    lambda: or_nothing(lambda: api.get('project/branches', {'project': project, 'limit': LISTED}) or [], []) if first else [],
    lambda: or_nothing(milestones, []) if first else [],
  )
  rows = []
  for c in commits[:limit]:
    batches = batches_of(c)
    for batch in batches:
      aggregated = (c.get('batches') or {}).get(batch['label'], {}).get('aggregated_metrics') or {}
      batch['metrics'] = {m['metric']: value for m in shown if is_number(value := aggregated.get(f"{m['metric']}_{aggregation_of(definitions.get(m['metric']))}"))}
    rows.append({'commit': c['id'], 'branch': c.get('branch'), 'date': c.get('authored_datetime'), 'committer': c.get('committer_name'), 'message': one_line(c.get('message'), 120),
                 'batches': batches, 'url': api.page(project, 'commit', c['id'])})
  return {'view': 'project', 'version': 1, 'project': project, 'description': one_line(config.get('description'), 300) if isinstance(config.get('description'), str) else None,
          'reference_branch': config.get('reference_branch'), 'branch': branch, 'search': search, 'offset': offset, 'commits': rows, 'more': len(commits) > limit,
          'branches': [str(b) for b in branches], 'milestones': saved, 'metrics': metrics[:MAX_METRICS], 'shown_metrics': [m['metric'] for m in shown],
          'links': {'project': api.page(project, 'commits', branch), 'history': api.page(project, 'history', branch)}}


# ---------------------------------------------------------------------------- a commit's batch

def batch_page(api: Api, url: Optional[str], project: Optional[str], commit: Optional[str], label: Optional[str], reference: Optional[str], reference_label: Optional[str], branch: Optional[str]) -> Dict[str, Any]:
  selection = select(api, url, project, commit, label, reference, reference_label, branch)
  project_data = api.project(selection.project)
  definitions = metric_definitions(project_data)
  (comparison, notes), outputs, summary = together(
    # a commit whose reference can't be found still has runs to look at
    lambda: compared(api, selection),
    lambda: batch_outputs(api, selection.project, selection.commit, selection.label),
    lambda: or_nothing(lambda: api.get(f"commit/{selection.commit}", {'project': selection.project, 'with_outputs': 'false', 'metrics': '{}'}) or {}, {}),
  )
  runs = shown_runs(outputs, selection.filter)
  runs.sort(key=lambda r: (str(r.get('test_input_path') or ''), str(r.get('created_date') or '')))
  tests = {str(run_ref(t)): t for t in comparison.get('tests') or []}
  found = numbers_in(runs)
  # those only the reference has are worth seeing: the runs lost them
  for test in tests.values():
    for name, cell in (test.get('metrics') or {}).items():
      if is_number((cell or {}).get('ref')):
        found.setdefault(name, 0)
  definitions = {**definitions, **{k: v for k, v in (comparison.get('metrics') or {}).items() if isinstance(v, dict)}}
  names = metric_order({m: {} for m in found}, project_data)
  metrics = names[:MAX_METRICS]
  rows, params = [], []
  for run in runs[:MAX_RUNS]:
    row = run_row(run, definitions, [])
    test = tests.get(str(run_ref(run))) or {}
    cells = test.get('metrics') or {}
    numbers = numbers_of(run.get('metrics'))
    row.pop('metrics')
    params.append(row['params'])
    in_reference = {} if not reference_ref(test) else {
      'reference_run_id': reference_ref(test), 'reference_failed': bool(test.get('reference_is_failed')), 'reference_missed': missed_in_reference(test) if misses_targets(test) else None,
      **({'mismatch': test['reference_mismatch']} if test.get('reference_mismatch') else {})}
    rows.append({**row, 'new': [numbers.get(m) for m in metrics], 'ref': [(cells.get(m) or {}).get('ref') for m in metrics],
                 'same': [i for i, m in enumerate(metrics) if (cells.get(m) or {}).get('within_tolerance') is True], **in_reference})
  # the settings that differ between runs: the others are on each run's page
  varying = varying_params(params)
  for row in rows:
    row['params'] = {k: row['params'][k] for k in varying if k in row['params']}
  ref = comparison.get('reference') or {}
  configs_vary = len({key_of(r['configs']) for r in rows}) > 1
  links = {'commit': api.page(selection.project, 'commit', selection.commit, batch=selection.label)}
  if ref.get('id'):
    links['metrics_diff'] = api.metrics_diff_url(selection.project, selection.commit, selection.label, ref['id'], ref.get('batch'))
    links['reference'] = api.page(selection.project, 'commit', ref['id'], batch=ref.get('batch'))
  return {
    'view': 'batch', 'version': 1, 'project': selection.project, 'status': comparison.get('status'), 'messages': [*(comparison.get('messages') or []), *notes], 'chosen': selection.chosen,
    'filter': selection.filter,
    'commit': {'id': selection.commit, 'batch': selection.label, 'branch': summary.get('branch'), 'message': one_line(summary.get('message'), 200), 'committer': summary.get('committer_name'), 'date': summary.get('authored_datetime')},
    'batches': batches_of(summary), 'reference': {'id': ref.get('id'), 'batch': ref.get('batch'), 'branch': ref.get('branch'), 'name': ref.get('milestone') or ref.get('requested') or ref.get('id'),
                                                  'message': one_line(ref.get('message'), 120)} if ref.get('id') else None,
    'reference_asked': reference, 'metrics': [describe_metric(definitions, m) for m in metrics], 'metrics_count': len(names), 'params': varying, 'configs_vary': configs_vary,
    'runs': rows, 'count': len(runs), 'links': links,
  }


def compared(api: Api, selection: Any) -> Any:
  try:
    return fetch_comparison(api, selection)
  except EvidenceError as e:
    return {'status': 'missing', 'tests': []}, [str(e)]


# ---------------------------------------------------------------------------- runs, inputs

def runs_page(api: Api, project: str, input: Optional[str], search: Optional[str], label: Optional[str], status: Optional[str], sort_by: Optional[str], worst_first: bool,
              days: int, offset: int, limit: int) -> Dict[str, Any]:
  project_data = api.project(project)
  definitions = metric_definitions(project_data)
  query = runs_query(definitions, input, search, label, status, sort_by, not worst_first, days, True, limit + 1, offset)
  runs, experiments = together(
    lambda: api.get('runs', {'project': project, **query}) or [],
    lambda: or_nothing(lambda: api.get('experiments', {'project': project, 'since_days': query['since_days']}) or [], []) if not offset else [],
  )
  names = metric_order({m: {} for m in numbers_in(runs)}, project_data)[:MAX_METRICS]
  return {'view': 'runs', 'version': 1, 'project': project, 'metrics': [describe_metric(definitions, m) for m in names],
          'runs': [across_commits(r, definitions, names, api, project) for r in runs[:limit]], 'more': len(runs) > limit, 'offset': offset,
          'query': {'input': input, 'search': search, 'label': label, 'status': status, 'sort_by': sort_by, 'worst_first': worst_first, 'days': query['since_days']},
          'labels': [e.get('experiment') for e in experiments if e.get('experiment')], 'links': {'runs': api.page(project, 'runs')}}


def inputs_page(api: Api, project: str, search: Optional[str], offset: int, limit: int) -> Dict[str, Any]:
  found = api.get('inputs', {'project': project, 'limit': limit, 'offset': offset, **({'search': search} if search else {})}) or {}
  rows = []
  for item in found.get('inputs') or []:
    metadata = (item.get('data') or {}).get('metadata') if isinstance(item.get('data'), dict) else None
    # short values people sort inputs by (a scene, an ISO...), not what measures read: boxes, polygons...
    tags = {str(k): v for k, v in (metadata if isinstance(metadata, dict) else {}).items() if isinstance(v, (int, float, bool)) or (isinstance(v, str) and len(v) <= 80)}
    rows.append({'id': run_ref(item), 'path': item.get('path'), 'database': item.get('database'), 'name': item.get('name'), 'folder': item.get('folder'), 'runs': item.get('runs'),
                 'last_run': item.get('last_run_at'), 'first_run': item.get('first_run_at'), 'recorded': item.get('recorded_at'), 'missing': bool(item.get('file_missing_since')),
                 'metadata': dict(list(tags.items())[:12])})
  total = found.get('total') or 0
  return {'view': 'inputs', 'version': 1, 'project': project, 'search': search, 'inputs': rows, 'count': total, 'offset': offset, 'more': offset + len(rows) < total,
          'links': {'inputs': api.page(project, 'inputs')}}


# ---------------------------------------------------------------------------- thumbnails

def thumbnails(api: Api, run_ids: Sequence[RunRef], path: str, size: int = 240) -> Answer:
  """
  The same image of many runs, small, as the image server scales them: the app's contact sheet. In the answer, not
  streamed: it works in clients whose page can't reach QA-Board. A run without the image has none, and why.
  """
  if evidence_outputs.output_type(path, []).kind != 'image':
    raise EvidenceError(f"{path} isn't an image.")
  def one(run_id: RunRef) -> Dict[str, Any]:
    try:
      image = Image(api, run_with_files(api, run_id), path)
      # by its width, not "!w,h": see Image.png
      content = api.fetch(f"{image.base}/full/{size},/0/default.jpg", max_bytes=THUMBNAIL_BYTES, truncate=False)
    except (EvidenceError, ResultsError) as e:
      return {'run_id': run_id, 'error': one_line(str(e), 200)}
    kind = 'image/png' if content.startswith(b'\x89PNG') else 'image/jpeg' if content.startswith(b'\xff\xd8') else None
    if kind is None:
      return {'run_id': run_id, 'error': "The image server didn't answer an image."}
    return {'run_id': run_id, 'image': f"data:{kind};base64,{base64.b64encode(content).decode()}"}
  wanted = list(dict.fromkeys(run_ids))[:MAX_THUMBNAILS]
  images = together(*[lambda r=r: one(r) for r in wanted]) if wanted else []
  return Answer(f"Thumbnails of {code(path)}, for QA-Board's app, in this answer's data. To look at an image, call `look_at_output`.",
                {'view': 'thumbnails', 'version': 1, 'path': path, 'images': images})
