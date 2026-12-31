"""
The server: importing this package configures the logs, the app and the database, then registers the hooks and the routes.

Nothing imports names from here (tests/test_layers.py), or every module would depend on every route:
  from backend.flask_app import app
  from backend.database import db_session
"""
import os
# Before anything logs: one format for the process's logs (backend/logs.py)
from .logs import configure as configure_logs, register_requests
configure_logs()
from .database import db_session

from flask import jsonify
from flask_cors import CORS
from .flask_app import app
# first: it times the other hooks too
register_requests(app)
# Metrics for Prometheus at /metrics, if $QABOARD_METRICS is set: see backend/monitoring.py
from . import monitoring
monitoring.register(app)
# where each request's time went, in its Server-Timing header (backend/server_timing.py)
from . import server_timing
server_timing.register(app)
monitoring.process_started()

# Errors, traces and profiles are sent to Sentry if $SENTRY_DSN is set: see backend/sentry.py
# Under uWSGI, each worker initializes Sentry after it forks (see the end of this file)
from .sentry import init_sentry, track_users
try:
  import uwsgi
  _in_uwsgi_master = uwsgi.worker_id() == 0 # with lazy-apps, workers load the app after they fork
except ImportError:
  _in_uwsgi_master = False
if not _in_uwsgi_master:
  init_sentry()
if os.environ.get('SENTRY_DSN'):
  track_users(app)

from .git_hosts import git_hosts
# not used here: merged migrations import it from this package, and never change
from .git_clones import repos  # noqa: F401


# Some magic to use sqlalchemy safely with Flask
# http://flask.pocoo.org/docs/0.12/patterns/sqlalchemy/
from backend.database import engine, side_engine, Base
@app.teardown_appcontext
def shutdown_session(exception=None):
    db_session.remove()

import backend.api.site_config
import backend.api.commit_lists
import backend.api.project_lists
import backend.api.commit
import backend.api.commit_artifacts
import backend.api.compare
import backend.api.point_of_view
import backend.api.batch
import backend.api.runs
import backend.api.outputs
import backend.api.webhooks
import backend.api.integrations
import backend.api.tuning
import backend.api.tuning_params
import backend.api.export_to_folder
import backend.api.export_files
import backend.api.export_zip
import backend.api.exports
import backend.api.image
import backend.api.annotations
import backend.api.video
import backend.api.milestones
import backend.api.inputs
import backend.api.agents
import backend.api.project_secrets
import backend.api.export_agents
import backend.api.collections
import backend.api.input_annotations
import backend.api.auth
import backend.api.tokens
import backend.api.oauth
import backend.api.service_accounts
import backend.api.ci_trust
import backend.api.users
import backend.api.people
import backend.api.audit_log
import backend.api.admin
import backend.api.admin_settings
import backend.api.project_settings
import backend.api.sign_in
import backend.api.admin_sign_in
import backend.api.admin_storage_locations
import backend.api.project_storage
import backend.api.input_buckets
import backend.api.admin_data_folders
import backend.api.admin_jobs
import backend.api.storage
import backend.api.admin_storage
import backend.api.admin_database
import backend.api.admin_projects
import backend.api.admin_services
import backend.api.admin_smart_search
import backend.api.activity
import backend.api.tasks
import backend.api.usage
import backend.api.files
import backend.api.access
import backend.api.quotas
import backend.api.projects
import backend.api.admin_access
import backend.api.openapi
import backend.api.setup
import backend.api.feedback
import backend.api.limits
from backend import server_actions


# An action the admins turned off (backend/server_actions.py), wherever the code found out
@app.errorhandler(server_actions.ServerActionDisabled)
def server_action_disabled(e):
    return server_actions.response(e.action)

# A filter of runs we don't match (backend/run_filters.py)
from .run_filters import FilterError
@app.errorhandler(FilterError)
def filter_refused(e):
    return jsonify({"error": str(e)}), 400

# The database is down: 503 `unavailable` with Retry-After, not a 500 (backend/maintenance.py)
from . import maintenance
maintenance.register(app)

# A new server: QABOARD_ADMIN_PASSWORD's admin, else the setup token in the logs (backend/first_admin.py)
@app.before_request
def first_start():
    from .first_admin import first_start
    first_start()

# Who is calling, and whether they may call the API at all: see backend/actor.py
from .actor import register as register_actor
register_actor(app)
# api.hide_integer_ids: answers with public ids only, older `qa` told to upgrade (backend/integer_ids.py)
from .integer_ids import register as register_integer_ids
register_integer_ids(app)

# Enable cross-origin requests to avoid development headaches
# cors = CORS(app, resources={r"/api/*": {"origins": "*"}})
CORS(app)

from .migration_locks import create_missing_tables
create_missing_tables(engine, Base.metadata)


def warm_cache():
    """
    Warm up caches when a worker starts. In the background: meanwhile the worker must answer requests,
    e.g. the healthchecks of rolling deploys (fetching all the users from GitLab takes minutes).
    """
    # https://chatgpt.com/share/67c6e90f-f8b8-8000-953b-b164371166c9
    # Avoids errors
    #   > sqlalchemy.exc.OperationalError: (psycopg2.OperationalError) lost synchronization with server: got message type " "
    # https://docs.sqlalchemy.org/en/13/core/pooling.html#pooling-multiprocessing
    # https://stackoverflow.com/questions/43648075/uwsgi-flask-sqlalchemy-intermittent-postgresql-errors-with-warning-there-is-al
    # https://uwsgi-docs.readthedocs.io/en/latest/articles/TheArtOfGracefulReloading.html#preforking-vs-lazy-apps-vs-lazy
    # https://stackoverflow.com/questions/41279157/connection-problems-with-sqlalchemy-and-multiple-processes
    # close=False: the connections inherited from the uwsgi master are dropped without being closed, closing them
    # would also close them for the master and the other workers (they share the sockets).
    # https://docs.sqlalchemy.org/en/20/core/pooling.html#using-connection-pools-with-multiprocessing-or-os-fork
    engine.dispose(close=False)
    side_engine.dispose(close=False)

    def warm():
        import logging
        logger = logging.getLogger('backend.cache')
        from backend.git_hosts.gitlab import GitLabHost, gitlab_users
        for host in git_hosts:
            if not isinstance(host, GitLabHost) or not host.token:
                continue
            try:
                users = gitlab_users(host)  # also stored in redis, shared with the other workers
            except Exception as e:
                logger.warning("could not warm the users cache for %s: %s", host, e)
                continue
            logger.info("loaded %d users from %s", len(users), host)

    import threading
    threading.Thread(target=warm, name="warm-cache", daemon=True).start()

def post_fork():
  monitoring.process_started()
  init_sentry()
  warm_cache()

try:
  import uwsgi
  uwsgi.post_fork_hook = post_fork
except ImportError:
  pass

if _in_uwsgi_master:
  # The workers share the memory of what the master imported, until they write to it. The garbage collector writes to
  # each object it looks at: its first full collection gave each worker its own copy, 60 MB. Frozen objects are left alone.
  import gc
  gc.collect()
  gc.freeze()
