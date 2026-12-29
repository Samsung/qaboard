"""What clients ask first: the server's configuration (/api/v1/config) and whether it works (/api/v1/health)"""
import os
import logging
import json

from flask import jsonify, g

from sqlalchemy import text

# Like the CLI: ENV > secrets > site package (e.g. qaboard-site-sirc) > default
from qaboard.compat import mappings as _path_mappings
from qaboard.sentry_utils import traces_sample_rate

from backend.flask_app import app
from backend.database import db_session
from ..notifications.mail import email_enabled
from ..settings import app_name, setting, sandbox_html, source as settings_source
from .. import data_folders, uploads, server_actions, server_runner, maintenance, storage, export_destinations, embeddings
from ..maintenance import UNAVAILABLE_RETRY_AFTER
from ..config import upload_max_file_size
from ..annotations import describe_sources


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
