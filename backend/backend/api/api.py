"""
Access data related to Projects.
"""
import os
import re
import logging
import pytz
import json
import datetime
import hashlib
from backend import clock

import ujson
from flask import request, jsonify, make_response, g

from sqlalchemy import func, and_, or_, false, text
from sqlalchemy.orm import defer, selectinload

# Like the CLI: ENV > secrets > site package (e.g. qaboard-site-sirc) > default
from qaboard.compat import mappings as _path_mappings
from qaboard.key_metrics import key_metrics, with_key_metrics
from qaboard.sentry_utils import traces_sample_rate

from backend.flask_app import app
from backend.database import db_session
from ..models import Project, CiCommit, Batch, Output, ProjectSettings, ProjectView, DeletedBatch, batches_stats, load_data, outputs_of_batches
from ..search import parse_query, commits_search_filter, escape_like
from ..git_refs import on_branch, branches_query
from ..metrics_aggregation import parse_metrics_arg
from ..metrics_definitions import available_metrics
from ..date_args import date_arg
from ..runs_list import USER_PREFIX, normalized
from ..same_inputs import batches_with_same_inputs
from ..reference_branch import reference_branch_of
from .auth import is_authorized_user, get_current_user, forbidden_project
from ..mine import identity_of, identity_named, commit_is_mine, commit_has_origins, batch_is_mine, batch_is_not_mine, batch_origin_in, parse_origins, SCOPES, BATCH_SCOPES
from ..notifications.mail import email_enabled
from ..project_settings import metrics_settings
from ..settings import app_name, setting, sandbox_html, source as settings_source
from .. import data_folders, public_ids, uploads, server_actions, server_runner, maintenance, storage, export_destinations, embeddings, hybrid_cache
from ..maintenance import UNAVAILABLE_RETRY_AFTER
from ..config import upload_max_file_size
from ..annotations import describe_sources
from ..access import no_such_project

to_datetime = lambda s: timezone.localize(datetime.datetime.strptime(s, '%Y-%m-%dT%H:%M:%S.%fZ'))
timezone = pytz.timezone("utc")
logger = logging.getLogger(__name__)


def _parse_json_env(key, default):
    raw = os.environ.get(key, default)
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return json.loads(default)

DEFAULT_IMAGE_SERVERS = '{"default": "/iiif/2/"}'
_image_servers = _parse_json_env('QABOARD_IMAGE_SERVERS', DEFAULT_IMAGE_SERVERS)


def cli_requirements() -> list:
    """The pip requirements of scripts using qa here: `qaboard`, plus the site's packages (web.cli_requirements)"""
    extra = setting('web.cli_requirements') or []
    return ['qaboard', *[r for r in extra if r != 'qaboard']]


def skip_metrics_aggregation() -> tuple:
    """Projects whose commit lists don't aggregate the batches' metrics (metrics.skip_aggregation): ids or their start"""
    return tuple(setting('metrics.skip_aggregation') or ())


def _setup_required() -> bool:
    from ..first_admin import setup_open
    try:
        return setup_open()
    except Exception:
        db_session.rollback()
        return False


# What callers who aren't signed in don't get: how the server's organization is set up (shares and paths, git hosts, a
# company directory, package requirements...). The sign-in page doesn't need it, and on servers that require sign-in it
# would be all that strangers learn. They get the values of a server without these settings. The web app fetches the
# config again when people sign in or out (setUser in webapp/src/api/queries.js).
SIGNED_IN_ONLY = {
  "path_mappings": [],
  "git_web_url": None,
  "git_hosts": [],
  "annotation_sources": [],
  "cli_requirements": ['qaboard'],
  "avatar_url_template": None,
  "webcde_installer": None,
  # what the server does for projects (server_actions.py): only signed-in users can ask for it. Unknown: the web app
  # offers it, and the server refuses what's off
  "server_actions": {},
}

# What they don't get either where sign-in is required: they read no project, hence no image
SIGNED_IN_ONLY_WHEN_REQUIRED = {
  "image_servers": json.loads(DEFAULT_IMAGE_SERVERS),
}


def _signed_in() -> bool:
    actor = g.get('actor')
    return actor is not None and actor.user is not None


@app.route("/api/v1/config")
def get_site_config():
    """
    Return runtime site configuration for the frontend, and `qa` (doctor, uploads). Open without sign-in (actor.py
    PUBLIC_ENDPOINTS): callers who aren't signed in get it without SIGNED_IN_ONLY. It depends on who asks: not cached.
    What they get is what the sign-in page, public projects and `qa doctor` without a token need (ingest_auth, uploads,
    local_changes...). The Sentry DSN and PostHog's key are meant for browsers: the web app reports from the sign-in page.
    """
    config = _site_config()
    if not _signed_in():
        config.update(SIGNED_IN_ONLY)
        if config['require_sign_in']:
            config.update(SIGNED_IN_ONLY_WHEN_REQUIRED)
    response = jsonify(config)
    response.headers['Cache-Control'] = 'private, no-cache'
    response.vary.update(('Cookie', 'Authorization'))
    return response


def _site_config() -> dict:
    from ..git_hosts import git_hosts
    return {
        "image_servers": _image_servers,
        # what the server does for projects, e.g. {"batches": false, "ci_jobs": true}: the admins' choices (server_actions.py)
        "server_actions": server_actions.summary(),
        # why the server can't start batches or redo runs itself: {"start": null, "redo": "no_lsf_bridge"} (server_runner.py)
        "batches": server_runner.summary(),
        "login_type": os.environ.get('QABOARD_LOGIN_TYPE', 'LOCAL'),
        # login_required: the name before settings were also stored in the database
        "login_required": setting('auth.require_sign_in'),
        "require_sign_in": setting('auth.require_sign_in'),
        "local_signup": setting('auth.local_signup'),
        # a new server, without accounts: the web app sends people to /setup (backend/first_admin.py)
        "setup_required": _setup_required(),
        # how `qa` authenticates the results it sends: off, warn or token
        "ingest_auth": setting('ingest.auth'),
        # what local runs may record of how their code differs from their commit: patch, summary or off
        "local_changes": setting('runs.local_changes'),
        # whether runs can send their files over HTTP, without a storage shared with the server (backend/uploads.py)
        # with why not, for `qa doctor`
        "uploads": {"enabled": uploads.enabled(), "max_file_size": upload_max_file_size,
                    "off_reason": None if uploads.enabled() else uploads.off_reason()},
        # what the web app offers when users create tokens
        "tokens": {"default_lifetime_days": setting('tokens.default_lifetime_days'), "max_lifetime_days": setting('tokens.max_lifetime_days'),
                   "ci_lifetime_minutes": setting('tokens.ci_lifetime_minutes')},
        # The web app can report to its own Sentry project (where its source maps are uploaded)
        "sentry_dsn": os.environ.get('SENTRY_FRONTEND_DSN') or os.environ.get('SENTRY_DSN'),
        "sentry_environment": os.environ.get('SENTRY_ENVIRONMENT') or 'production',
        "sentry_traces_sample_rate": traces_sample_rate(0.2),
        # "stream" sends spans as they end: it needs a recent Sentry server
        "sentry_trace_lifecycle": os.environ.get('SENTRY_FRONTEND_TRACE_LIFECYCLE') or 'static',
        "posthog_api_key": setting('analytics.posthog_api_key'),
        "posthog_host": setting('analytics.posthog_host'),
        "path_mappings": _path_mappings,
        # what people and runs share with the server (backend/storage.py): `shared_folders`, runs may name folders of a
        # storage the server reads (else they send their files); `shared_paths`, people open the server's folders from
        # their machines (else the web app offers no paths to copy and no exports to a folder)
        "storage": {"shared_folders": storage.shared_folders(), "shared_paths": storage.shared_paths(),
                    # whether admins added folders of data the server reads (datasets): without them and without
                    # shared paths, it reads no input but those in buckets (the web app says so)
                    "data_folders": bool(data_folders.paths())},
        # where people can export runs' files (backend/export_destinations): ["folder"] where they open the server's storage,
        # else ["zip"], or what admins chose (storage.export_destinations) among folder, zip, bucket, agent
        "exports": {"destinations": export_destinations.offered()},
        # the Inputs page finds images by what they show: an embeddings service is set (backend/embeddings.py)
        "smart_search": embeddings.enabled(),
        # The docs served by this server at /docs/ match its version. Can be e.g. https://samsung.github.io/qaboard/
        "docs_root": setting('web.docs_root') or '/',
        # What scripts install to use qa and the SDK here: pip requirements, e.g. a site package next to qaboard
        # (web.cli_requirements). The web app's snippets and install hints use them.
        "cli_requirements": cli_requirements(),
        "avatar_url_template": setting('web.avatar_url'),
        # Fallback web URL for git links, when a project doesn't define project.url in qaboard.yaml
        "git_web_url": git_hosts.default.url,
        # The git hosts we know, to link to projects whose data doesn't say where they are hosted: [{type, url, name}]
        "git_hosts": git_hosts.public(),
        # What users see this server called, e.g. a managed service's name: the docs still say QA-Board
        "app_name": app_name(),
        # An image for the navigation bar and the tabs' icon, or null
        "logo_url": setting('web.logo_url'),
        # The line at the bottom of the pages, with [label](url) links. null: none
        "footer": setting('web.footer'),
        # Where users report issues
        "support_url": setting('web.support_url'),
        # Where people report a user's file that abuses the server (e.g. a fake sign-in page): the support link when
        # admins set one, else null. The default one is QA-Board's issue tracker, not this server's admins
        "report_url": setting('web.support_url') if settings_source('web.support_url') != 'default' else None,
        # What signed-out visitors see first, above the projects, and the projects Explore shows first (who can read them)
        "welcome": {"title": setting('web.welcome_title'), "text": setting('web.welcome_text')},
        "featured_projects": featured_projects(),
        # Views worth opening first (web.showcases): [{project, title, text, link}], of the projects this user can read
        "showcases": showcases(),
        # Shown to users who can't log in, e.g. which credentials to use
        "login_hint": setting('auth.login_hint'),
        # Where users install WebCDE, which opens runs whose outputs have a cde.sh
        "webcde_installer": setting('web.webcde_installer'),
        # Users can ask for an email when the batches they start end
        "email_notifications": email_enabled(),
        # The runs' HTML runs apart from the app (its scripts in an origin of their own): see website/docs/viewers.mdx
        "sandbox_html": sandbox_html(),
        # Where the image viewer finds annotations: [{id, label, description}] (backend/annotations.py)
        "annotation_sources": describe_sources(),
        # The web app sends usage events to /api/v1/events (backend/usage.py)
        "analytics_enabled": setting('analytics.enabled'),
        # What admins announce on every page: {text, level, starts_at, ends_at}, or null (backend/maintenance.py)
        "banner": maintenance.banner(),
        # Read-only mode: {message}, or null. Changes are refused with 503 read_only
        "read_only": maintenance.read_only_status(),
    }


def featured_projects() -> list:
  """The featured projects (web.featured_projects) this user can read: the others' ids aren't told"""
  from ..access import can
  return [project_id for project_id in setting('web.featured_projects') or [] if can('project.read', project_id)]


def showcases() -> list:
  """The things to try (web.showcases) in the projects this user can read"""
  from ..access import can
  readable = {}
  def can_read(project_id):
    if project_id not in readable:
      readable[project_id] = can('project.read', project_id)
    return readable[project_id]
  return [{name: record.get(name) for name in ('project', 'title', 'text', 'link')}
          for record in setting('web.showcases') or [] if can_read(record.get('project'))]


@app.route("/api/v1/health")
def health():
    """
    Readiness check used by docker healthchecks, the rolling deploy script and kubernetes probes.
    We only check the database: without it nothing works. Redis is a cache, we work without it.
    """
    try:
        db_session.execute(text("SELECT 1"))
    except Exception as e:
        # anyone can call it: the error's text (the database's host, user...) goes to the logs only
        logger.warning("Health check: the database doesn't answer: %s", e)
        # the contract of maintenance answers (backend/maintenance.py): the web app polls it until it's back
        response = jsonify({"status": "error", "database": "unavailable", "reason": "unavailable", "retry_after": UNAVAILABLE_RETRY_AFTER,
                            "error": "QA-Board can't reach its database right now."})
        response.status_code = 503
        response.headers['Retry-After'] = str(UNAVAILABLE_RETRY_AFTER)
        return response
    return jsonify({"status": "ok"})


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
  stats = batches_stats(db_session, batch_ids, metrics_to_aggregate)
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
    (backend/same_inputs.py), with `same_inputs: {shared, total}`: they ran `shared` of its `total` inputs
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
  projects = [p for p in projects_rows(summary, archived) if is_authorized_user(user_info, p.id)]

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



