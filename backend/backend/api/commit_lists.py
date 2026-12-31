"""The lists of a project's commits, batches and branches"""
import re
import pytz
import json
import datetime
from backend import clock

import ujson
from flask import request, jsonify, make_response, g

from sqlalchemy import func, and_, or_, false
from sqlalchemy.orm import defer, selectinload

from qaboard.key_metrics import key_metrics, with_key_metrics

from backend.flask_app import app
from backend.database import db_session
from ..models import Project, CiCommit, Batch, Output, ProjectSettings, DeletedBatch, batches_stats, load_data, outputs_of_batches
from ..search import parse_query, commits_search_filter, escape_like
from ..commit_ids import id_filter
from ..git_refs import on_branch, branches_query
from ..metrics_aggregation import parse_metrics_arg
from ..metrics_definitions import available_metrics
from ..date_args import date_arg
from ..runs_list import USER_PREFIX, normalized
from ..inputs.same_inputs import batches_with_same_inputs
from ..reference_branch import reference_branch_of
from .auth import is_authorized_user, forbidden_project
from ..mine import identity_of, identity_named, commit_is_mine, commit_has_origins, batch_is_mine, batch_is_not_mine, batch_origin_in, parse_origins, SCOPES, BATCH_SCOPES
from ..settings import setting
from .. import public_ids


to_datetime = lambda s: timezone.localize(datetime.datetime.strptime(s, '%Y-%m-%dT%H:%M:%S.%fZ'))
timezone = pytz.timezone("utc")


def skip_metrics_aggregation() -> tuple:
    """Projects whose commit lists don't aggregate the batches' metrics (metrics.skip_aggregation): ids or their start"""
    return tuple(setting('metrics.skip_aggregation') or ())


# Without ?limit=, we answer with at most this many commits
max_commits = 1000


def int_arg(name, default=None, min_value=0, max_value=None):
  """An integer from the query string, or ValueError"""
  value = request.args.get(name)
  if value is None or value == '':
    return default
  value = int(value)
  if value < min_value:
    raise ValueError(f"{name} must be >= {min_value}")
  return min(value, max_value) if max_value is not None else value


def commit_is_listed():
  """
  The commits the lists show: those with batches, or that had runs, e.g. a commit whose batches people deleted to
  run tests on it again. Not those that never had any: what older servers created for each push, or what only
  `qa save-artifacts` sent (latest_output_datetime is set when runs are sent, and never cleared).
  """
  return or_(CiCommit.latest_output_datetime.isnot(None), CiCommit.batches.any())


@app.route("/api/v1/commits")
@app.route("/api/v1/commits/")
@app.route("/api/v1/commits/<path:branch>")
def get_commits(branch=None):
  """
  The commits of a project that have or had results (commit_is_listed), newest first, as a list.
  - By default, those in the date range ?from=&to=, or the last days with commits.
  - Only a branch's: /api/v1/commits/<branch>, or a committer's: ?committer=
  - ?q=: search the whole history, see backend/search.py. The date range applies only if from/to are given.
  - Pages: ?limit=&offset=. The X-Has-More header says if there are more.
  - ?metrics={"name": target}: aggregate those metrics over each batch's outputs
  - ?with_outputs=true: include the batches' outputs. ?batch=label or ?only_ci_batches=true: only those batches.
  - ?scope=mine: only the commits I wrote or have batches in (backend/mine.py), &user=<user name or email>: someone
    else's. ?origin=webapp,local: only commits
    with batches from there, and only those batches.
  - ?config=once: commits with the same qaboard.yaml and metrics as one before them in the answer have
    `same_config_as` (its id), without `data.qatools_config` and `data.qatools_metrics`: 15 kB less per commit
  """
  project_id = request.args['project']

  if not is_authorized_user(None, project_id):
    return forbidden_project(project_id)

  try:
    limit = int_arg('limit', min_value=1, max_value=max_commits)
    # bigger offsets would overflow postgres' bigint
    offset = int_arg('offset', default=0, max_value=10**12)
  except ValueError as e:
    return jsonify({"error": f"Invalid pagination: {e}"}), 400
  try:
    metrics_to_aggregate = parse_metrics_arg(request.args.get('metrics'))
  except ValueError as e:
    return jsonify({"error": f"{e}"}), 400
  search_terms = parse_query(request.args.get('q', ''))
  try:
    identity, origins = scope_and_origins()
  except ValueError as e:
    return jsonify({"error": f"{e}"}), 400
  except PermissionError as e:
    return jsonify({"error": f"{e}", "reason": "sign_in_required"}), 401

  if branch:
    branch = branch.replace('origin/', '')
  committer_name = request.args.get('committer', None)
  def in_scope(query):
    query = query.filter(CiCommit.project_id == project_id)
    if branch:
      query = query.filter(on_branch(db_session, branch, project_id))
    if committer_name:
      query = query.filter(CiCommit.committer_name == committer_name)
    if identity:
      query = query.filter(commit_is_mine(identity))
    if origins:
      query = query.filter(commit_has_origins(origins))
    return query

  to_date_s = request.args.get('to', None)
  from_date_s = request.args.get('from', None)
  try:
    from_date_arg = to_datetime(from_date_s) if from_date_s else None
    to_date_arg = to_datetime(to_date_s) if to_date_s else None
  except ValueError as e:
    return jsonify({"error": f"Invalid date range, use e.g. 2026-09-01T00:00:00.000Z: {e}"}), 400
  # in UTC, like the dates: the server's time zone doesn't matter
  now = datetime.datetime.now(datetime.timezone.utc)
  # We only care about days, and this makes sure we smooth out TZ issues
  # It's likely unnecessary...
  to_date = (to_date_arg or now) + datetime.timedelta(hours=3)
  if search_terms:
    # Searches look at the whole history, unless asked otherwise
    from_date = from_date_arg - datetime.timedelta(hours=3) if from_date_arg else None
    to_date = to_date if to_date_arg else None
  else:
    from_date = from_date_arg or (now - datetime.timedelta(days=4))
    latest_authored_datetime = in_scope(db_session.query(func.max(CiCommit.authored_datetime))).scalar()
    if not latest_authored_datetime:
      return commits_response([], has_more=False if limit else None)
    # If there are no recent commits, we show the latest ones
    from_date = min(latest_authored_datetime - (to_date - from_date), from_date)
    from_date = from_date - datetime.timedelta(hours=3) # timezones as above

  with_batches = None
  batch = request.args.get('batch', None)
  if batch:
    with_batches = [batch]
  else:
    only_ci_batches = False if request.args.get('only_ci_batches', 'false')=='false' else True
    if only_ci_batches:
      with_batches = ['default']

  with_outputs = False if request.args.get('with_outputs', 'false')=='false' else True
  ci_commits = db_session.query(CiCommit)
  # We only load the batches we show
  batches = CiCommit.batches.and_(Batch.label.in_(with_batches)) if with_batches else CiCommit.batches
  if origins:
    batches = batches.and_(batch_origin_in(origins))
  # outputs are serialized from rows, and the commits' data is loaded on its own, below
  ci_commits = ci_commits.options(defer(CiCommit.data), selectinload(batches))
  ci_commits = (in_scope(ci_commits)
    .filter(commit_is_listed())
    # the id makes pages stable when commits have the same date
    .order_by(CiCommit.authored_datetime.desc(), CiCommit.id.desc())
  )
  if from_date:
    ci_commits = ci_commits.filter(CiCommit.authored_datetime >= from_date)
  if to_date:
    ci_commits = ci_commits.filter(CiCommit.authored_datetime <= to_date)
  if search_terms:
    ci_commits = ci_commits.filter(commits_search_filter(search_terms))
  # one more to know if there are more
  ci_commits = ci_commits.offset(offset).limit(limit + 1 if limit else max_commits)

  # QABOARD_SKIP_METRICS_AGGREGATION: projects with too many runs for it to be fast
  if project_id.startswith(skip_metrics_aggregation()):
    metrics_to_aggregate = {}

  commits = ci_commits.all()
  has_more = len(commits) > limit if limit else None
  commits = commits[:limit] if limit else commits
  same_config = load_data(db_session, commits)
  if request.args.get('config') != 'once':
    same_config = {}
  batch_ids = [b.id for c in commits for b in c.batches]
  # One query for the counts of outputs and aggregated metrics of all batches
  stats = batches_stats(db_session, batch_ids, metrics_to_aggregate, with_annotations=request.args.get('annotations') == 'true')
  # and one for their outputs
  outputs = outputs_of_batches(db_session, [b for c in commits for b in c.batches]) if with_outputs else None
  cache = {}
  serializable_commits = [c.to_dict(
      db_session,
      with_aggregation=metrics_to_aggregate,
      with_batches=with_batches,
      with_outputs=with_outputs,
      batch_stats=stats,
      cache=cache,
      outputs=outputs,
      same_config_as=same_config[c.id].hexsha if c.id in same_config else None,
    )
    for c in commits
  ]
  return commits_response(serializable_commits, has_more)


@app.route("/api/v1/commit-projects")
@app.route("/api/v1/commit-projects/")
def get_commit_projects():
  """
  The projects with runs of a commit, among those the caller can read, the latest runs first: [{"project", "commit",
  "batches", "latest_output_datetime"}]. ?commit= is its id, or its start: `commit` is the full one. The projects of a
  repository, and its forks, share their commits. Like the list of projects, without the archived ones.
  """
  hexsha = (request.args.get('commit') or '').strip().lower()
  if not re.fullmatch(r'[0-9a-f]{7,64}', hexsha):
    return jsonify({"error": "Give the commit's id, at least its first 7 characters: ?commit="}), 400
  rows = (db_session
          .query(CiCommit.project_id, CiCommit.hexsha, func.count(Batch.id), CiCommit.latest_output_datetime)
          .join(Project, Project.id == CiCommit.project_id)
          .outerjoin(Batch, Batch.ci_commit_id == CiCommit.id)
          .filter(id_filter(CiCommit.hexsha, hexsha), Project.archived_at.is_(None), commit_is_listed())
          .group_by(CiCommit.id)
          .order_by(CiCommit.latest_output_datetime.desc().nulls_last(), CiCommit.project_id))
  return jsonify([
    {"project": project_id, "commit": commit_id, "batches": nb_batches, "latest_output_datetime": latest.isoformat() if latest else None}
    for project_id, commit_id, nb_batches, latest in rows if is_authorized_user(None, project_id)
  ])


def scope_and_origins(scopes=SCOPES):
  """
  ?scope=mine|all and ?origin=webapp,local,ci: (identity or None, origins or None). Raises ValueError for bad values.
  With ?user=<user name or email>, "mine" is that person's (mine.identity_named), e.g. to look at a colleague's work.
  """
  scope = request.args.get('scope') or 'all'
  if scope not in scopes:
    raise ValueError(f"Unknown scope {scope!r}: use {' or '.join(scopes)}")
  origins = parse_origins(request.args.get('origin'))
  someone = (request.args.get('user') or '').strip()
  if someone and scope not in ('mine', 'others'):
    raise ValueError("?user= goes with ?scope=mine (their batches) or ?scope=others")
  identity = None
  if scope in ('mine', 'others'):
    if g.actor.user is None:
      raise PermissionError("Sign in to see your commits and batches.")
    identity = identity_named(someone) if someone else identity_of(g.actor.user)
  return identity, origins


@app.route("/api/v1/commit-counts")
@app.route("/api/v1/commit-counts/")
def get_commits_counts():
  """
  How many commits the lists would show, for each scope: {"all", "mine", "without_ci", "mine_without_ci"}.
  `mine` and `mine_without_ci` are null for anonymous users. Same parameters as /api/v1/commits: project, branch, committer, from, to
  (by default the last 30 days: counts are never over the whole history), and ?user=: "mine" is that person's.
  """
  project_id = request.args['project']
  if not is_authorized_user(None, project_id):
    return forbidden_project(project_id)
  try:
    now = timezone.localize(datetime.datetime.now())
    to_date = (to_datetime(request.args['to']) if request.args.get('to') else now) + datetime.timedelta(hours=3)
    from_date = (to_datetime(request.args['from']) if request.args.get('from') else now - datetime.timedelta(days=30)) - datetime.timedelta(hours=3)
  except ValueError as e:
    return jsonify({"error": f"Invalid dates: {e}"}), 400
  query = db_session.query(CiCommit.id).filter(CiCommit.project_id == project_id, commit_is_listed())
  branch = (request.args.get('branch') or '').replace('origin/', '')
  if branch:
    query = query.filter(on_branch(db_session, branch, project_id))
  if request.args.get('committer'):
    query = query.filter(CiCommit.committer_name == request.args['committer'])
  query = query.filter(CiCommit.authored_datetime >= from_date, CiCommit.authored_datetime <= to_date)
  someone = (request.args.get('user') or '').strip()
  identity = (identity_named(someone) if someone else identity_of(g.actor.user)) if g.actor.user is not None else None
  # one pass over the commits for the four counts
  mine = commit_is_mine(identity) if identity else false()
  without_ci = commit_has_origins(['webapp', 'local'])
  nb_all, nb_mine, nb_without_ci, nb_mine_without_ci = query.with_entities(
    func.count(), func.count().filter(mine), func.count().filter(without_ci), func.count().filter(and_(mine, without_ci)),
  ).one()
  return jsonify({
    "all": nb_all,
    "mine": nb_mine if identity else None,
    "without_ci": nb_without_ci,
    "mine_without_ci": nb_mine_without_ci if identity else None,
  })


@app.route("/api/v1/batches")
@app.route("/api/v1/batches/")
def get_batches():
  """
  Batches, the latest first (by their latest run), with their commit: what users ran, rather than commits.
  - ?project=: a project's, ?projects=a,b,c: those of several (we skip those the user can't read),
    else in every project the user can read (then ?scope=mine is required).
  - ?scope=mine|others|all, ?origin=webapp,local,ci (backend/mine.py), ?branch=
  - ?user=<user name or email> with ?scope=mine: someone else's batches, e.g. a colleague's tunings, still only in the
    projects the caller can read
  - ?experiment=loss/focal: this experiment's, whoever ran it ("@ada| loss/focal" too), not those under it
  - ?same_inputs_as=<batch id>, alone with ?project=: the earlier batches that ran its inputs, those that ran the most first
    (backend/inputs/same_inputs.py), with `same_inputs: {shared, total}`: they ran `shared` of its `total` inputs
  - ?person=ada: of commits whose author's name has it, or started by a user whose name has it. Unlike ?user=, for
    people we only know from git
  - ?status=pending: with runs that wait or run, failed: with failed runs, missed: with runs that worked and
    miss their targets. ?since_days=7: with runs in the last days. ?from=&to=: whose latest run is between two dates, days
    (the last one included) or dates and times, like /api/v1/runs.
  - ?metrics={"name": target}: aggregate those metrics over each batch's runs, like /api/v1/commits.
    ?metrics=default: each project's first key metric (qaboard/key_metrics.py), its name is the batch's `default_metric`,
    its definition `default_metric_info` (label, unit...): lists across projects don't fetch each project
  - Pages: ?limit= (default 50) &offset=. The X-Has-More header says if there are more.
  - ?with_deleted=true, with ?project= and no ?status= nor ?experiment=: also the batches that had runs and were deleted
    (models/DeletedBatch.py), where they were in the list, with `deleted: {at, by, runs}` and no runs
  """
  project_id = request.args.get('project')
  if project_id and not is_authorized_user(None, project_id):
    return forbidden_project(project_id)
  project_ids = [p.strip() for p in (request.args.get('projects') or '').split(',') if p.strip()]
  try:
    if project_id and project_ids:
      raise ValueError("Give either ?project= or ?projects=")
    if len(project_ids) > 200:
      raise ValueError("Ask for at most 200 projects")
    identity, origins = scope_and_origins(BATCH_SCOPES)
    limit = int_arg('limit', default=50, min_value=1, max_value=200)
    # lists are scrolled, not paged: deep offsets would only be slow
    offset = int_arg('offset', default=0, max_value=10000)
    since_days = int_arg('since_days', min_value=1, max_value=3650)
    from_date, to_date = date_arg('from', request.args), date_arg('to', request.args, end=True)
    status = request.args.get('status') or None
    if status not in (None, 'pending', 'failed', 'missed'):
      raise ValueError(f"Unknown status {status!r}: use pending, failed or missed")
    default_metrics = request.args.get('metrics') == 'default'
    metrics_to_aggregate = {} if default_metrics else json.loads(request.args.get('metrics', '{}'))
  except PermissionError as e:
    return jsonify({"error": f"{e}", "reason": "sign_in_required"}), 401
  except ValueError as e:  # also bad JSON
    return jsonify({"error": f"{e}"}), 400
  if not project_id and not project_ids and not (identity and request.args.get('scope') == 'mine'):
    return jsonify({"error": "Give a ?project=, or ask for your batches with ?scope=mine"}), 400
  if request.args.get('same_inputs_as'):
    return get_batches_with_same_inputs(project_id, request.args['same_inputs_as'], limit)
  skipped = skip_metrics_aggregation()
  if any(p.startswith(skipped) for p in ([project_id] if project_id else project_ids)):
    metrics_to_aggregate, default_metrics = {}, False
  if status:
    # they look at the batches' runs: only recent batches (by default the last 30 days, at most 90)
    since_days = min(since_days or 30, 90)
  if project_ids:
    project_ids = [p for p in dict.fromkeys(project_ids) if is_authorized_user(None, p)]
    if not project_ids:
      return batches_response([], has_more=False)

  query = (db_session.query(Batch)
           .join(CiCommit, Batch.ci_commit_id == CiCommit.id)
           # their folder (batch_dir_url) needs their commit's project: loaded together, not once per project
           .options(selectinload(Batch.ci_commit).selectinload(CiCommit.project))
          )
  if project_id:
    query = query.filter(CiCommit.project_id == project_id)
  if project_ids:
    query = query.filter(CiCommit.project_id.in_(project_ids))
  if identity:
    query = query.filter(batch_is_not_mine(identity) if request.args.get('scope') == 'others' else batch_is_mine(identity))
  if origins:
    query = query.filter(batch_origin_in(origins))
  branch = (request.args.get('branch') or '').replace('origin/', '')
  if branch:
    query = query.filter(on_branch(db_session, branch, project_id or project_ids or None))
  experiment = normalized(request.args.get('experiment'))
  if experiment:
    query = query.filter(is_experiment(experiment))
  person = (request.args.get('person') or '').strip()
  if person:
    query = query.filter(batch_is_by(person))
  if since_days:
    # naive UTC, like the batches' dates
    query = query.filter(Batch.latest_output_datetime >= clock.utcnow() - datetime.timedelta(days=since_days))
  if from_date:
    query = query.filter(Batch.latest_output_datetime >= from_date)
  if to_date:
    query = query.filter(Batch.latest_output_datetime < to_date)
  if status == 'pending':
    query = query.filter(Batch.outputs.any(Output.is_pending == True))  # noqa: E712
  elif status == 'failed':
    query = query.filter(Batch.outputs.any(and_(Output.is_failed == True, Output.deleted.isnot(True))))  # noqa: E712
  elif status == 'missed':
    # they worked, and miss their targets (backend/missed.py)
    query = query.filter(Batch.outputs.any(and_(Output.missed.isnot(None), Output.is_failed.isnot(True), Output.is_pending.isnot(True), Output.deleted.isnot(True))))
  query = query.order_by(Batch.latest_output_datetime.desc().nulls_last(), Batch.id.desc())

  with_deleted = request.args.get('with_deleted') == 'true' and bool(project_id) and not status and not experiment
  if with_deleted:
    # the first pages of both lists, merged: the page is in them
    deleted = deleted_batches_query(project_id, identity, origins, branch, since_days, person, from_date, to_date).limit(offset + limit + 1).all()
    live = query.limit(offset + limit + 1).all()
    by_date = lambda b: (b.latest_output_datetime or datetime.datetime.min, b.id)  # noqa: E731
    batches = sorted([*live, *deleted], key=by_date, reverse=True)[offset:]
    has_more = len(batches) > limit
  elif project_id or project_ids:
    batches = query.offset(offset).limit(limit + 1).all()
    has_more = len(batches) > limit
  else:
    # Across projects, we skip those the user can't read anymore (their own batches: there aren't many)
    readable = {}
    def can_read(project):
      if project not in readable:
        readable[project] = is_authorized_user(None, project)
      return readable[project]
    batches, read, chunk, exhausted = [], 0, offset + limit + 1, False
    for _ in range(10):  # users who lost access to many projects get shorter pages rather than slow ones
      page = query.offset(read).limit(chunk).all()
      read += len(page)
      batches.extend(b for b in page if can_read(b.ci_commit.project_id))
      exhausted = len(page) < chunk
      if exhausted or len(batches) > offset + limit:
        break
    batches = batches[offset:]
    # we may have stopped before the end
    has_more = len(batches) > limit or not exhausted
  batches = batches[:limit]
  page_order = list(batches)

  from ..models.Batch import no_stats
  default_metric = {}
  # deleted batches have no runs: no stats
  batches = [b for b in batches if not isinstance(b, DeletedBatch)]
  if default_metrics:
    # one aggregation per metric: projects often share theirs
    skipped = skip_metrics_aggregation()
    projects = {b.ci_commit.project_id for b in batches if not b.ci_commit.project_id.startswith(skipped)}
    metrics = Project.data['qatools_metrics']
    rows = (db_session
            .query(Project.id, metrics, Project.data['metrics_definitions'], ProjectSettings.data['metrics'])
            .outerjoin(ProjectSettings, ProjectSettings.project_id == Project.id)
            .filter(Project.id.in_(projects))) if projects else []
    names, definitions = {}, {}
    for id, config, declared, settings in rows:
      # how to show it: its label, unit, scale, whether it adds up... from the metrics file and from the code
      config = config if isinstance(config, dict) else {}
      config = with_key_metrics({**config, 'available_metrics': available_metrics(config, declared)}, settings)
      known = config['available_metrics']
      names[id] = next(iter(key_metrics(config)), None)
      definitions[id] = known.get(names[id]) if names[id] else None
    default_metric = {b.id: names[b.ci_commit.project_id] for b in batches if names.get(b.ci_commit.project_id)}
    stats = {}
    for name in set(default_metric.values()):
      stats.update(batches_stats(db_session, [id for id, n in default_metric.items() if n == name], {name: 0}))
    stats.update(batches_stats(db_session, [b.id for b in batches if b.id not in default_metric]))
  else:
    stats = batches_stats(db_session, [b.id for b in batches], metrics_to_aggregate)
  def serialize(batch):
    commit = batch.ci_commit
    if isinstance(batch, DeletedBatch):
      return {
        **batch.to_dict(),
        # not a batch's id: nothing opens it
        'id': f'deleted-{batch.id}',
        'deleted': {'at': batch.to_dict()['deleted_at'], 'by': batch.deleted_by, 'runs': batch.runs},
        **no_stats,
        'project': commit.project_id,
        'commit': serialize_commit(commit),
      }
    return {
      **batch.to_dict(db_session, with_aggregation=metrics_to_aggregate, stats=stats.get(batch.id, no_stats)),
      'project': commit.project_id,
      'commit': serialize_commit(commit),
      **({
        'default_metric': default_metric.get(batch.id),
        'default_metric_info': definitions.get(commit.project_id) if batch.id in default_metric else None,
      } if default_metrics else {}),
    }
  # in the merged order
  return batches_response([serialize(b) for b in page_order], has_more)


def get_batches_with_same_inputs(project_id, batch_ref, limit):
  """GET /api/v1/batches?project=&same_inputs_as=: the caller checked that the user can read the project"""
  if not project_id:
    return jsonify({"error": "Give the ?project= of the batch in ?same_inputs_as="}), 400
  batch = public_ids.find(Batch, batch_ref)
  # another project's: as if it didn't exist
  if batch is None or batch.ci_commit.project_id != project_id:
    return jsonify({"error": f"No batch {batch_ref} in {project_id}"}), 404
  project = db_session.query(Project.data).filter(Project.id == project_id).scalar()
  found = batches_with_same_inputs(db_session, batch, reference_branch_of(project), limit)
  ids = [id for id, _ in found]
  batches = {b.id: b for b in (db_session.query(Batch).options(selectinload(Batch.ci_commit).selectinload(CiCommit.project)).filter(Batch.id.in_(ids)))}
  stats = batches_stats(db_session, ids)
  return batches_response([{
    **batches[id].to_dict(db_session, stats=stats.get(id)),
    'project': project_id,
    'commit': serialize_commit(batches[id].ci_commit),
    'same_inputs': same_inputs,
  } for id, same_inputs in found if id in batches], has_more=False)


def serialize_commit(commit):
  """What lists of batches say of their commit"""
  return {
    'id': commit.hexsha,
    'branch': re.sub('^origin/', '', commit.branch) if commit.branch else '',
    'message': commit.message,
    'committer_name': commit.committer_name,
    'authored_datetime': commit.authored_datetime.isoformat() if commit.authored_datetime else None,
  }


def is_experiment(experiment):
  """Batches of this experiment (normalized), whoever ran it: EXPERIMENT_SQL (backend/runs_list.py) for the ORM"""
  label = func.regexp_replace(func.regexp_replace(Batch.label, USER_PREFIX, ''), '/+', '/', 'g')
  return func.btrim(label, '/') == experiment


def batch_is_by(person, model=Batch):
  """A filter on batches (joined with their commit): the commit's author or who started it, by a part of their name"""
  pattern = f'%{escape_like(person)}%'
  return or_(CiCommit.committer_name.ilike(pattern, escape='\\'), model.user_name.ilike(pattern, escape='\\'))


def deleted_batches_query(project_id, identity, origins, branch, since_days, person='', from_date=None, to_date=None):
  """The batches of a project that had runs and were deleted, like the live ones get_batches lists"""
  from ..deleted_batches import not_replaced
  query = (db_session.query(DeletedBatch)
           .join(CiCommit, DeletedBatch.ci_commit_id == CiCommit.id)
           .options(selectinload(DeletedBatch.ci_commit))
           .filter(CiCommit.project_id == project_id, not_replaced()))
  if identity:
    query = query.filter(batch_is_not_mine(identity, DeletedBatch) if request.args.get('scope') == 'others' else batch_is_mine(identity, DeletedBatch))
  if origins:
    query = query.filter(batch_origin_in(origins, DeletedBatch))
  if branch:
    query = query.filter(on_branch(db_session, branch, project_id))
  if person:
    query = query.filter(batch_is_by(person, DeletedBatch))
  if since_days:
    query = query.filter(DeletedBatch.latest_output_datetime >= clock.utcnow() - datetime.timedelta(days=since_days))
  if from_date:
    query = query.filter(DeletedBatch.latest_output_datetime >= from_date)
  if to_date:
    query = query.filter(DeletedBatch.latest_output_datetime < to_date)
  return query.order_by(DeletedBatch.latest_output_datetime.desc().nulls_last(), DeletedBatch.id.desc())


def batches_response(batches, has_more):
  response = make_response(ujson.dumps(batches))
  response.headers['Content-Type'] = 'application/json'
  response.headers['X-Has-More'] = 'true' if has_more else 'false'
  response.headers['Access-Control-Expose-Headers'] = 'X-Has-More'
  return response


def commits_response(commits, has_more=None):
  response = make_response(ujson.dumps(commits))
  response.headers['Content-Type'] = 'application/json'
  if has_more is not None:
    response.headers['X-Has-More'] = 'true' if has_more else 'false'
    response.headers['Access-Control-Expose-Headers'] = 'X-Has-More'
  return response


@app.route("/api/v1/project/branches")
def get_branches():
  """
  Returns a list of that project's branches, by default all of them sorted by name.
  With ?q= (only branches containing that text) or ?limit=, the most recently active branches come first.
  """
  project_id = request.args.get('project')
  if not is_authorized_user(None, project_id):
    return forbidden_project(project_id)

  search = request.args.get('q')
  try:
    limit = int_arg('limit', min_value=1, max_value=max_commits)
  except ValueError as e:
    return jsonify({"error": f"Invalid limit: {e}"}), 400

  branches, name, latest = branches_query(db_session, project_id or '')
  if search is None and limit is None:
    return jsonify([b for b, _ in branches.order_by(name).yield_per(1000)])

  if search:
    # what we show: names without origin/
    branches = branches.filter(name.ilike(f'%{escape_like(search)}%', escape='\\'))
  branches = branches.order_by(latest.desc().nulls_last(), name).limit(limit or 50)
  return jsonify([b for b, _ in branches])
