"""The list of projects, with how much each is used, and one project's configuration"""
import datetime
import hashlib
from backend import clock

import ujson
from flask import request, jsonify, make_response, g

from sqlalchemy import func, text

from backend.flask_app import app
from backend.database import db_session
from ..models import Project, CiCommit, Batch, ProjectView
from .auth import is_authorized_user, get_current_user, forbidden_project
from ..mine import identity_of, batch_is_mine
from ..project_settings import metrics_settings
from .. import hybrid_cache
from ..access import current_actor, no_such_project, to_decide


# What lists of projects need from Project.data.git (often a whole GitLab/GitHub webhook payload)
summary_git_keys = ('name', 'description', 'web_url', 'html_url', 'avatar_url', 'path_with_namespace', 'full_name', 'default_branch', 'hosting_type', 'host')
activity_days = 30
quiet_after_days = 90
human_origins = ('webapp', 'local')
# Everyone's part of /api/v1/projects, for a minute: nearly every page load asks for it, and scripts that watch the server.
# In each process, and in Redis for the others: else each of them reads it again every minute
_usage_cache = {'at': None, 'value': None}
usage_cache_seconds = 60


def usage_cache_key():
  from ..database import engine
  # other databases may use the same Redis
  return f"projects-usage:{hashlib.sha256(str(engine.url).encode()).hexdigest()}"


def forget_usage():
  """For tests: the next request reads it again"""
  _usage_cache.update(at=None, value=None)
  if hybrid_cache.redis_available():
    try:
      hybrid_cache.redis_client.delete(usage_cache_key())
    except hybrid_cache.redis.RedisError:
      hybrid_cache.redis_failed()


def global_usage():
  """What's the same for every user: {project: latest human activity}, {project: batches per day}, {project: viewers}, {project: commits}"""
  now = clock.utcnow()
  is_fresh = lambda cache: cache['at'] and (now - cache['at']).total_seconds() < usage_cache_seconds
  if is_fresh(_usage_cache):
    return _usage_cache['value']
  key = usage_cache_key()
  shared = hybrid_cache.get_many([key]).get(key)
  if shared and is_fresh(shared):
    _usage_cache.update(shared)
    return shared['value']
  # batches' dates are naive UTC (api/outputs.py)
  first_day = (now - datetime.timedelta(days=activity_days - 1)).date()
  # Only what quiet projects need: the index finds the recent batches, whatever the size of the history
  human = dict(db_session
               .query(CiCommit.project_id, func.max(Batch.latest_output_datetime))
               .join(Batch, Batch.ci_commit_id == CiCommit.id)
               .filter(Batch.origin.in_(human_origins), Batch.latest_output_datetime >= now - datetime.timedelta(days=quiet_after_days))
               .group_by(CiCommit.project_id))
  day = func.date(Batch.latest_output_datetime)
  activity = {}
  for project_id, batch_day, count in (db_session
                                       .query(CiCommit.project_id, day, func.count())
                                       .join(Batch, Batch.ci_commit_id == CiCommit.id)
                                       .filter(Batch.latest_output_datetime >= first_day)
                                       .group_by(CiCommit.project_id, day)):
    index = (batch_day - first_day).days
    if 0 <= index < activity_days:
      activity.setdefault(project_id, [0] * activity_days)[index] = count
  views = dict(db_session
               .query(ProjectView.project_id, func.count(func.distinct(ProjectView.user_id)))
               .filter(ProjectView.last_viewed_at >= now - datetime.timedelta(days=quiet_after_days))
               .group_by(ProjectView.project_id))
  value = (human, activity, views, commit_counts())
  _usage_cache.update(at=now, value=value)
  hybrid_cache.set_many({key: {'at': now, 'value': value}}, ttl=usage_cache_seconds)
  return value


def commit_counts(project_ids=None):
  """{project: how many commits it has}, for those that have some. Of all the projects, it reads an index of every commit"""
  query = db_session.query(CiCommit.project_id, func.count()).group_by(CiCommit.project_id)
  if project_ids is not None:
    query = query.filter(CiCommit.project_id.in_(project_ids))
  return dict(query)


def projects_usage(user_id=None, identity=None):
  """For each project: its human activity, its batches per day, its viewers, and mine (see get_projects)"""
  now = clock.utcnow()
  human, activity, views, _ = global_usage()
  my_views = dict(db_session
                  .query(ProjectView.project_id, ProjectView.last_viewed_at)
                  .filter(ProjectView.user_id == user_id)) if user_id is not None else {}
  # my latest batch, or commit (both indexed by user, by email)
  mine = {}
  if identity is not None:
    since = now - datetime.timedelta(days=quiet_after_days)
    my_batches = (db_session
                  .query(CiCommit.project_id, func.max(Batch.latest_output_datetime))
                  .join(Batch, Batch.ci_commit_id == CiCommit.id)
                  .filter(batch_is_mine(identity), Batch.latest_output_datetime >= since)
                  .group_by(CiCommit.project_id))
    my_commits = (db_session
                  .query(CiCommit.project_id, func.max(CiCommit.authored_datetime))
                  .filter(CiCommit.author_email.in_(sorted(identity.emails)), CiCommit.authored_datetime >= since)
                  .group_by(CiCommit.project_id)) if identity.emails else []
    for project_id, date in [*my_batches, *my_commits]:
      # commits' dates are aware, batches' naive UTC
      date = date.astimezone(datetime.timezone.utc).replace(tzinfo=None) if date and date.tzinfo else date
      if date and (project_id not in mine or date > mine[project_id]):
        mine[project_id] = date
  def iso(date):
    return date.isoformat() if date else None
  return lambda project_id: {
    'latest_human_activity': iso(human.get(project_id)),
    'activity': activity.get(project_id),
    'views_90d': views.get(project_id, 0),
    'my_last_view': iso(my_views.get(project_id)),
    **({'my_latest_activity': iso(mine.get(project_id))} if identity is not None else {}),
  }


def projects_rows(summary, archived):
  """
  What get_projects needs from each project, sorted by id. Their data has their whole qaboard.yaml and metrics, tens of kB
  each: PostgreSQL only sends what we answer.
  `data || '{}'` decompresses it once, OFFSET 0 keeps that in the subquery: else each `data->...` decompresses it again.
  It's also why data that isn't an object, or has no valid configuration, gives nulls and not an error for everyone's list.
  """
  if summary:
    columns = "p.data->'git' AS git, p.data->'legacy' AS legacy, p.data->'latest_output_datetime' AS data_latest_output_datetime"
  else:
    columns = "p.data - '{milestones,qatools_metrics,qatools_config}'::text[] AS data, p.data ? 'qatools_config' AS has_config"
  return db_session.execute(text(f"""
    SELECT p.id, p.latest_output_datetime, p.archived_at, p.created_via,
           (SELECT max(c.authored_datetime) FROM ci_commits c WHERE c.project_id = p.id) AS latest_commit_datetime,
           p.data->'qatools_config'->'project' AS project_config,
           {columns}
    FROM (
      SELECT id, latest_output_datetime, archived_at, created_via, data || '{{}}' AS data FROM projects
      {'' if archived else 'WHERE archived_at IS NULL'}
      OFFSET 0
    ) p
    ORDER BY lower(p.id)
  """)).all()


@app.route("/api/v1/projects")
def get_projects():
  """
  The projects with commits (and those created explicitly, before their first commit), with their latest commit date
  and number of commits. Archived projects only with ?archived=true (they have "archived": true).
  With ?summary=true, we only give what lists of projects need from their data (git info, qaboard.yaml's project section):
  it's much smaller. Use /api/v1/project for the rest.

  Explore also needs to know which projects people use (webapp/src/explore/):
  - latest_human_activity: when a batch from the web app or someone's terminal last got a run in the last 90 days
    (the CI's don't count), else null,
  - activity: how many batches got runs on each of the last 30 days (UTC), oldest first. null without any,
  - views_90d: how many users viewed it in the last 90 days, my_last_view: when I did (signed-in users).
  - my_latest_activity: my latest batch or commit in the last 90 days, the home page's "Your projects" (signed-in users).
  Those, and total_commits, can be a minute old. One query each: sites have hundreds of projects.
  """
  summary = request.args.get('summary', 'false') != 'false'
  # archived projects: only with ?archived=true
  archived = request.args.get('archived', 'false') != 'false'
  user_info = get_current_user(to_jsonify=False)
  signed_in = user_info.get('is_authenticated')
  usage = projects_usage(user_info.get('user_id') if signed_in else None, identity_of(g.actor.user) if signed_in else None)
  rows = projects_rows(summary, archived)
  undecided = set(to_decide(current_actor(), 'project.read', [p.id for p in rows]))
  projects = [p for p in rows if p.id not in undecided or is_authorized_user(user_info, p.id)]

  counts = global_usage()[-1]
  # those whose first commit came since we counted (or whose last one was deleted)
  if outdated := [p.id for p in projects if (p.latest_commit_datetime is not None) != (p.id in counts)]:
    counts = {**{id: count for id, count in counts.items() if id not in outdated}, **commit_counts(outdated)}

  response = {}
  for p in projects:
    # projects created explicitly are listed before their first commit
    if p.id not in counts and p.created_via != 'api':
      continue
    if summary:
      data = {}
      if isinstance(p.git, dict):
        data['git'] = {k: p.git[k] for k in summary_git_keys if k in p.git}
      if p.project_config is not None:
        data['qatools_config'] = {'project': p.project_config}
      if p.legacy is not None:
        data['legacy'] = p.legacy
      if p.data_latest_output_datetime is not None:
        data['latest_output_datetime'] = p.data_latest_output_datetime
    else:
      data = p.data if isinstance(p.data, dict) else {}
      if p.has_config:
        data['qatools_config'] = {'project': p.project_config or {}}
    response[p.id] = {
      'data': data,
      'latest_output_datetime': p.latest_output_datetime.isoformat() if p.latest_output_datetime else None, # isoformat not necessary?
      'latest_commit_datetime': p.latest_commit_datetime.isoformat() if p.latest_commit_datetime else None,
      'total_commits': counts.get(p.id, 0),
      **({'archived': True} if p.archived_at is not None else {}),
      **usage(p.id),
    }
  response = make_response(ujson.dumps(response))
  response.headers['Content-Type'] = 'application/json'
  return response


@app.route("/api/v1/project")
def get_project():
  project_id = request.args['project']
  if not is_authorized_user(None, project_id):
    return forbidden_project(project_id)
  project = Project.query.filter(Project.id == project_id).one_or_none()
  if project is None:
    return no_such_project(project_id)

  # Milestones from older versions, kept for rollbacks: they are in their own table, see /api/v1/milestones
  # (data.has_runs_from_code: the project's code creates runs, the sidebar shows the Runs page, see backend/runs_list.py)
  data = {k: v for k, v in project.data.items() if k not in ('milestones', 'metrics_settings')}
  # what its owners set about its metrics: every page needs it, to show them in that order
  if settings := metrics_settings(db_session, project_id):
    data['metrics_settings'] = settings
  return jsonify(data)


# Views are counted at most once an hour per user and project: enough to tell projects people look at
view_throttle = datetime.timedelta(hours=1)


@app.route("/api/v1/project/view", methods=['POST'])
def post_project_view():
  """Signed-in users opened a project page (Explore, "recently viewed"). Signed-out visitors aren't counted."""
  body = request.get_json(silent=True) or {}
  project_id = body.get('project')
  if not isinstance(project_id, str) or not project_id:
    return jsonify({"error": "Which project? Send {\"project\": <id>}."}), 400
  user_info = get_current_user(to_jsonify=False)
  if not user_info.get('is_authenticated') or user_info.get('kind') == 'service':
    return '', 204
  if not is_authorized_user(user_info, project_id):
    return forbidden_project(project_id)
  if db_session.get(Project, project_id) is None:
    return no_such_project(project_id)

  from sqlalchemy.dialects.postgresql import insert
  now = clock.utcnow()
  upsert = insert(ProjectView).values(user_id=user_info['user_id'], project_id=project_id, last_viewed_at=now, views=1)
  db_session.execute(upsert.on_conflict_do_update(
    constraint='uq_project_views_user_project',
    set_={'last_viewed_at': now, 'views': ProjectView.views + 1},
    where=ProjectView.last_viewed_at < now - view_throttle,
  ))
  db_session.commit()
  return '', 204
