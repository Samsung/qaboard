"""
The admin panel's API: users, tokens, the audit log, settings, a security checklist, the security review for exposed
servers, and what to configure or look at to get more from QA-Board.
Admins are users with `is_admin` and those in $QABOARD_ADMINS (see backend/admins.py).
"""
import os
import datetime
import logging

from flask import request, jsonify, g
from sqlalchemy import func, or_
from sqlalchemy.orm import defer, selectinload

from backend.flask_app import app
from backend.database import db_session
from ..models import User, Token, AuditEvent
from ..admins import active_admins, is_admin, is_env_admin, env_admin_candidates, env_admins_among
from ..audit import audit, diff, serialize as serialize_event, with_public_refs
from .. import settings as settings_lib
from .. import tokens as tokens_lib
from .. import usage as usage_lib
from ..hybrid_cache import hybrid_cache
from .auth import admin_required, is_login_restricted
from . import audit_log
from ..sign_in.profiles import avatar_url, public as public_profile
from ..sign_in import identities
from ..public_ids import resolves

logger = logging.getLogger(__name__)

# what admins set
USER_STATUSES = ('active', 'pending', 'disabled')
# and what they filter on: also local sign-ups that didn't confirm their email (sign_in/email_verification.py)
LISTED_STATUSES = (*USER_STATUSES, 'unverified')


def active_tokens_query():
  now = tokens_lib.utcnow()
  return (Token.query
          .filter(Token.revoked.isnot(True), Token.revoked_at.is_(None))
          .filter(or_(Token.expires_at.is_(None), Token.expires_at > now)))


def serialize_user(user, active_tokens=None, env_admin=None) -> dict:
  """`env_admin`: whether $QABOARD_ADMINS makes them an admin (env_admins_among, for lists), else we look"""
  if env_admin is None:
    env_admin = is_env_admin(user)
  return {
    "id": user.id, "public_id": user.public_id,
    "user_name": user.user_name,
    "full_name": user.full_name,
    "email": user.email,
    "kind": user.kind,
    "status": user.status,
    "is_admin": is_admin(user, env_admin),
    "is_admin_from_env": env_admin,
    "login_type": user.login_type,
    "created_date": tokens_lib.iso(user.created_date),
    "last_login_at": tokens_lib.iso(user.last_login_at),
    "active_tokens": active_tokens,
    "avatar_url": avatar_url(user),
    # the sign-in methods they unlinked: POST {"allow_sign_in": <provider id>} allows one again
    "unlinked_sign_in": identities.unlinked(user),
  }


def pagination(default_limit=50):
  try:
    limit = max(1, min(int(request.args.get('limit', default_limit)), 500))
    offset = max(0, int(request.args.get('offset', 0)))
  except ValueError:
    return None, None
  return limit, offset


def active_token_counts(user_ids) -> dict:
  if not user_ids:
    return {}
  return dict(db_session.query(Token.user_id, func.count(Token.id))
              .filter(Token.user_id.in_(user_ids), tokens_lib.status_sql() == 'active').group_by(Token.user_id).all())


@app.route('/api/v1/admin/overview', methods=['GET'])
@app.route('/api/v1/admin/overview/', methods=['GET'])
@admin_required
def admin_overview():
  now = tokens_lib.utcnow()
  month_ago = now - datetime.timedelta(days=30)
  # who used QA-Board: a usage event, or a sign-in (sessions last for days, so sign-ins alone undercount)
  active = {u for (u,) in db_session.query(User.id).filter(User.last_login_at > month_ago, User.kind == 'human').all()}
  active |= usage_lib.active_user_ids(month_ago)
  humans, pending, disabled, unverified = db_session.query(
    func.count(User.id).filter(User.kind == 'human'),
    func.count(User.id).filter(User.status == 'pending'),
    func.count(User.id).filter(User.status == 'disabled'),
    func.count(User.id).filter(User.status == 'unverified'),
  ).one()
  counts = {
    "users": humans,
    "active_30d": len(active),
    "admins": len(active_admins()),
    "pending": pending,
    "disabled": disabled,
    "unverified": unverified,
    "active_tokens": db_session.query(func.count(Token.id)).filter(tokens_lib.status_sql() == 'active').scalar(),
  }
  from ..maintainers import contact
  return jsonify({"counts": counts, "checklist": checklist(), "value_checklist": value_checklist(),
                  "maintainers": contact(g.actor.user)})


def checklist() -> list:
  """What admins should look at to secure their server"""
  items = []
  def item(id, ok, severity, title, detail, ok_detail=None):
    # what to do when it's not ok, else what to know, if anything
    items.append({"id": id, "ok": ok, "severity": 'info' if ok else severity, "title": title, "detail": ok_detail if ok else detail})

  require_sign_in = settings_lib.setting('auth.require_sign_in')
  item('require_sign_in', require_sign_in, 'warning',
       "Sign-in is required" if require_sign_in else "Anonymous users can read every project",
       "Set auth.require_sign_in to require signing in, except for sending results (see ingest.auth).",
       "Anonymous users only see the sign-in page. Results sent by qa follow ingest.auth.")

  ingest = settings_lib.setting('ingest.auth')
  item('ingest_auth', ingest == 'token', 'warning' if ingest == 'off' else 'info',
       {"off": "Anyone who can reach the server can send results", "warn": "Results without a token are accepted, with a warning",
        "token": "Sending results requires a token"}[ingest],
       {"off": "Results sent without a token are marked unverified. Move ingest.auth to \"warn\", then \"token\", once CI jobs use tokens (QABOARD_TOKEN).",
        "warn": "qa asks users to sign in. Move ingest.auth to \"token\" once all CI jobs use tokens (QABOARD_TOKEN).",
        "token": None}[ingest],
       "CI jobs need a token with the ingest scope, in QABOARD_TOKEN.")

  sandboxed = settings_lib.sandbox_html()
  item('sandbox_html', sandboxed, 'warning',
       "The runs' HTML files are sandboxed" if sandboxed else "The runs' HTML and SVG files run their scripts as whoever opens them",
       "QABOARD_SANDBOX_HTML is off: anyone who can send results can write a report that acts as the admins who open it. Unset it, for the backend and the proxy.")

  anonymous_jobs = settings_lib.setting('jenkins.anonymous_jobs')
  item('jenkins_anonymous_jobs', not anonymous_jobs, 'warning',
       "Jenkins jobs start only with a token, or from a project's qaboard.yaml" if not anonymous_jobs else f"Anyone can start the Jenkins jobs matching {', '.join(anonymous_jobs)}",
       "jenkins.anonymous_jobs lets callers without a token start these jobs with the server's Jenkins credentials. Empty it once their scripts send tokens.")

  from ..server_runner import server_runner, runs_in_server, RUNNERS
  runner = server_runner()
  if runner is not None and runner not in RUNNERS:
    item('server_runner', False, 'warning', f"QABOARD_TUNING_RUNNER is {runner!r}, which isn't a runner",
         f"The server refuses every batch and redo started from the web app: set it to one of {', '.join(RUNNERS)}, or unset it.")
  else:
    item('server_runner', not runs_in_server(runner), 'warning',
         f"Batches started from the web app run in the server's container ({runner})" if runs_in_server(runner)
         else "Batches started from the web app don't run in the server's container",
         f"QABOARD_TUNING_RUNNER={runner}: anyone who can send a project's artifacts or start its batches runs code as the backend's account, with what it can read. Use kubernetes or lsf for a shared server.",
         "Not set, the server starts no batches: set QABOARD_TUNING_RUNNER to kubernetes or lsf to start them from the web app." if runner is None else None)

  from backend.flask_app import app
  secure = bool(app.config.get('SESSION_COOKIE_SECURE'))
  item('https', secure, 'warning', "Cookies are only sent over HTTPS" if secure else "Cookies can be sent over plain HTTP",
       "Serve QA-Board over HTTPS and set QABOARD_URL=https://…: session cookies then get the Secure flag.")

  item('secret_key', bool(os.environ.get('SECRET_KEY')), 'info',
       "SECRET_KEY is set" if os.environ.get('SECRET_KEY') else "SECRET_KEY was generated by the server",
       "The generated key is saved in the data folder: all the replicas must share it. Setting $SECRET_KEY is simpler with several hosts.")

  legacy = active_tokens_query().filter(Token.kind == 'legacy').with_entities(func.count(Token.id)).scalar()
  item('legacy_tokens', legacy == 0, 'warning',
       "No legacy tokens" if not legacy else f"{legacy} legacy token{'s' if legacy > 1 else ''} without an expiry date",
       "Tokens created before scopes can read, send results and act as their user, forever. Ask their owners to replace them (Admin → Tokens).")

  local_signup = settings_lib.setting('auth.local_signup')
  login_type = settings_lib.login_type()
  risky_signup = local_signup and (login_type != 'LOCAL' or require_sign_in)
  item('local_signup', not risky_signup, 'danger' if login_type != 'LOCAL' else 'warning',
       "Local sign-up is off" if not local_signup else ("Anyone can create a local account" if login_type != 'LOCAL' else "Anyone can create an account"),
       "With LDAP or SAML, local accounts could take the names of directory users who never signed in. Turn auth.local_signup off."
       if login_type != 'LOCAL' else "Sign-in is required, but anyone can create an account: turn auth.local_signup off, and create accounts in Admin → Users (New user), or with qaboard-admin create-admin --password.",
       "Turn auth.local_signup off if only admins should create accounts (Admin → Users → New user)." if local_signup else None)
  if local_signup:
    from ..sign_in import email_verification, captcha
    verify_email, unavailable = email_verification.required(), email_verification.unavailable_reason()
    item('signup_verify_email', verify_email and not unavailable, 'danger' if verify_email else 'warning',
         ("Sign-ups are refused" if verify_email and unavailable else "Sign-ups confirm their email" if verify_email else "Sign-ups' emails aren't confirmed"),
         f"Sign-ups must confirm their email, but {unavailable}." if verify_email
         else "Anyone can sign up with any email, or none. Set an SMTP server (Email) and QABOARD_URL, then turn auth.signup_verify_email on: accounts sign in once they opened the link we email them.")
    item('signup_captcha', captcha.provider() is not None, 'warning',
         "Sign-up has a captcha" if captcha.provider() else ("The captcha has no keys" if captcha.misconfigured() else "Sign-up has no captcha"),
         "auth.captcha is set, but its site key or secret key isn't: sign-ups aren't checked." if captcha.misconfigured()
         else "Bots can create accounts. Set auth.captcha (Cloudflare Turnstile, hCaptcha or reCAPTCHA) and its keys.")

  from ..git_hosts import git_hosts
  webhooks_signed = git_hosts.has_webhook_secrets()
  item('webhook_secret', webhooks_signed, 'warning',
       "Git hosts' webhooks must send a secret" if webhooks_signed else "Anyone can send push webhooks",
       "Without a webhook secret, anyone who can reach the server can send fake push events: they change the projects' git data and make the server fetch repositories. Set one in Admin → Settings → Git hosts, and the same secret in the git hosts' webhooks.")

  for key, problem in settings_lib.invalid_env().items():
    definition = settings_lib.DEFINITIONS[key]
    used = settings_lib.masked(key, settings_lib.setting(key))
    item(f'invalid_env:{key}', False, 'danger', f"${definition.env} is invalid: it's ignored",
         f"{problem}. QA-Board uses {key} = {used!r} instead: fix the server's environment.")

  for key, problem in settings_lib.undecryptable().items():
    item(f'undecryptable:{key}', False, 'danger', f"{settings_lib.DEFINITIONS[key].label or key} can't be decrypted",
         f"{problem} Until then, QA-Board uses the default (Admin → Settings).")

  items.extend(encryption_items())

  from ..monitoring import security_item
  if metrics := security_item():
    item('metrics', metrics['ok'], metrics.get('severity', 'info'), metrics['title'], metrics['detail'], metrics['detail'])

  from ..models import RoleGrant
  signed_in_role = settings_lib.setting('projects.signed_in_role')
  owned = RoleGrant.query.filter(RoleGrant.resource_type == 'project', RoleGrant.role == 'owner').count()
  item('signed_in_role', signed_in_role == 'viewer', 'info',
       "Signed-in users are viewers of public and internal projects" if signed_in_role == 'viewer' else "Everyone signed in can send results and act on every project",
       f"projects.signed_in_role is developer, as before project roles. {owned} project owner grant{'s' if owned != 1 else ''} so far: once projects have owners, set it to viewer, and owners make their teams developers (Project → Access).",
       "Owners make their teams developers in Project → Access. Private projects only follow their members.")

  from .. import integer_ids
  if integer_ids.hidden() and (missing := integer_ids.rows_without_public_ids()):
    item('integer_ids', False, 'warning', "Some rows still have no public id: answers send their integer id",
         f"api.hide_integer_ids is on, but rows of {', '.join(sorted(missing))} have no public id (created before the migration, or by an older server during an upgrade). Start the public_ids job (Admin → Jobs, or `qaboard-admin jobs start public_ids`).")

  if is_login_restricted:
    item('restrictions_yaml', True, 'info', "Project restrictions also come from QABOARD_LOGIN_RESTRICTED_YAML",
         "Its projects are private, and the users its rules match are their developers. Owners can add members in Project → Access.")

  # the defaults suit trusted teams: an info item, that points exposed servers to Admin → Security
  from .. import security_review
  reviewed = security_review.review()["summary"]
  to_review = reviewed["to_review"]
  item('security_review', to_review == 0, 'info',
       "Settings follow the recommendations for exposed servers" if to_review == 0
       else f"{to_review} setting{'s differ' if to_review > 1 else ' differs'} from the recommendations for exposed servers",
       "QA-Board's defaults suit trusted teams. If this server is open to sign-up or on the internet, review them in Admin → Security.",
       "Admin → Security shows them, with why each matters.")
  return items


def encryption_items() -> list:
  """The security checklist's items about the key that encrypts the secrets stored in the database"""
  from .admin_settings import encryption_status
  status = encryption_status()
  secrets = status.get("secrets") or {}
  key = status.get("key")
  items = []
  def item(id, severity, title, detail):
    items.append({"id": id, "ok": False, "severity": severity, "title": title, "detail": detail})
  unreadable = secrets.get("unreadable") or []
  if unreadable:
    item('encryption_unreadable', 'danger', f"{len(unreadable)} stored secret{'s' if len(unreadable) > 1 else ''} can't be decrypted",
         "They were encrypted with another key than this server's: restore that key ($QABOARD_ENCRYPTION_KEY, or $QABOARD_ENCRYPTION_KEY_PREVIOUS while you rotate), or enter them again (Admin → Settings → Security).")
  for problem in status.get("problems") or []:
    item('encryption_problem', 'danger', "The encryption key can't be read", problem)
  if key and key["source"] == 'generated' and secrets.get("total"):
    item('encryption_generated', 'warning', "Back up the encryption key the server generated",
         f"The secrets stored in the database can only be decrypted with the key in {key['origin']}, and database backups don't include it. Copy it to your secret store as QABOARD_ENCRYPTION_KEY: `qaboard-admin encryption show-key`.")
  if status.get("weak"):
    item('encryption_weak', 'warning', "The encryption key is short",
         "Use at least 32 random characters, e.g. `openssl rand -base64 32`, then `qaboard-admin encryption rotate` with the old key in $QABOARD_ENCRYPTION_KEY_PREVIOUS.")
  if secrets.get("to_rotate") and not unreadable:
    item('encryption_rotate', 'info', f"{secrets['to_rotate']} stored secret{'s' if secrets['to_rotate'] > 1 else ''} use{'' if secrets['to_rotate'] > 1 else 's'} an older key",
         "Re-encrypt them with the current key (Admin → Settings → Security, or `qaboard-admin encryption rotate`), then remove the old key.")
  return items


USAGE_LOOKBACK_DAYS = 90
# The usage-based items read the last months of events: computed at most every hour (they're about 90 days), for all
# the server's processes (Redis). The overview doesn't wait for them: the web app asks /api/v1/admin/overview/usage.
USAGE_ITEMS_CACHE_SECONDS = 3600


@hybrid_cache(ttl=USAGE_ITEMS_CACHE_SECONDS, maxsize=1)
def usage_items() -> dict:
  """{ci_only, web_only, products} of the last USAGE_LOOKBACK_DAYS days, cached for USAGE_ITEMS_CACHE_SECONDS"""
  since = tokens_lib.utcnow() - datetime.timedelta(days=USAGE_LOOKBACK_DAYS)
  return {
    "ci_only": usage_lib.ci_only_projects(since),
    "web_only": usage_lib.web_only_users(since),
    "products": usage_lib.tuning_products(since),
  }


def value_checklist() -> list:
  """What admins can configure, or look at, to get more from QA-Board: it's not about security"""
  items = []
  def item(id, ok, title, detail, ok_detail=None):
    items.append({"id": id, "ok": ok, "severity": 'info', "title": title, "detail": ok_detail if ok else detail})

  from ..notifications.mail import email_enabled
  emails = email_enabled()
  item('email_notifications', emails,
       "Email notifications are on" if emails else "Email notifications aren't configured",
       "Set the SMTP server in Admin → Settings → Email: users can then ask for an email when the batches they start end, and admins hear about failed jobs.")

  from ..sign_in import providers as providers_lib
  login_type = settings_lib.login_type()
  # the local provider is always there: the company's accounts are LDAP, SAML, or an OpenID Connect provider
  sso = login_type in ('LDAP', 'SAML') or any(p.enabled and p.type not in ('local', 'ldap') for p in providers_lib.all_providers())
  item('single_sign_on', sso,
       "Users sign in with the company's accounts" if sso else "Users sign in with local accounts",
       "Add a single sign-on provider (Admin > Sign-in): no passwords to manage, and groups come from the directory.")

  # gitlab.com and github.com are always known: a host is configured when the settings name one, or give a token
  from ..git_hosts import hosts_configured
  hosts = hosts_configured()
  item('git_hosts', hosts,
       "Git hosts are configured" if hosts else "No git host is configured",
       "Add your git hosts in Admin → Settings → Git hosts, and their webhooks: commits, branches and messages then show up as they're pushed, before runs arrive.")

  # servers many teams share: what each may do and store
  capped = [key for key in ('limits.requests_per_minute', 'limits.runs_per_day', 'limits.runs_per_person_month', 'limits.runs_per_day_total', 'limits.projects_per_namespace')
            if settings_lib.setting(key)]
  item('limits', bool(capped),
       "Limits are set on what people and projects do" if capped else "Nothing limits requests, runs or projects",
       "If teams that don't know each other share this server, set limits in Admin → Settings → Projects and access: requests per person and minute, new runs per project and day, per person and month, projects per namespace.",
       f"Set: {', '.join(capped)}.")
  from .. import quotas as quotas_lib
  try:
    quotas_set, enforced = len(quotas_lib.quotas()), quotas_lib.mode() == 'enforce'
  except Exception:
    quotas_set, enforced = 0, False
  item('storage_quotas', bool(quotas_set) and enforced,
       "Storage quotas are enforced" if quotas_set and enforced else ("Storage quotas are only reported, not enforced" if quotas_set else "No storage quota is set"),
       "Set quotas in Admin → Storage → Storage quotas (a default per project and per person is enough), and enforce them: one project can't fill the storage then." if not quotas_set
       else "Quotas are set but runs over them are still accepted: enforce them in Admin → Storage → Storage quotas once the numbers look right.")

  from ..monitoring import enabled as metrics_enabled
  item('prometheus', metrics_enabled(),
       "Metrics are exported for Prometheus" if metrics_enabled() else "No metrics for Prometheus",
       "Set QABOARD_METRICS=1 and scrape /metrics on the backend's own port: request rates and latency, runs, jobs and storage, with alerts and a Grafana dashboard.")

  sentry = bool(os.environ.get('SENTRY_DSN'))
  item('sentry', sentry, "Errors are reported to Sentry" if sentry else "Errors aren't reported anywhere",
       "Set SENTRY_DSN: errors in users' browsers, in `qa` and in the server are then reported, with what led to them.")

  from ..annotations import describe_sources
  annotations = bool(describe_sources())
  item('annotation_sources', annotations,
       "The image viewer has annotation sources" if annotations else "No annotation sources",
       "Configure QABOARD_ANNOTATION_SOURCES: the image viewer then shows the labels, boxes and regions of other tools over the runs' images.")

  from ..models import JobSchedule
  gc = JobSchedule.query.filter(JobSchedule.kind == 'garbage_collect', JobSchedule.enabled.is_(True)).count() > 0
  item('garbage_collect', gc,
       "Old results are deleted on a schedule" if gc else "Nothing deletes old results",
       "Add a schedule for \"Delete old results\" (Admin > Storage > Schedules): the storage then stays in check without anyone remembering to clean it.")

  from ..models import RoleGrant, Project
  owners = RoleGrant.query.filter(RoleGrant.resource_type == 'project', RoleGrant.role == 'owner').count()
  projects = Project.query.count()
  item('project_owners', owners > 0 or projects == 0,
       "Projects have owners" if owners > 0 else ("No projects yet" if projects == 0 else "No project has an owner"),
       "Make the people in charge of each project its owners (Project > Access): they can then add their team, restrict who sees it, and get the access requests.")

  contacted = settings_lib.setting('web.maintainers_contact')
  item('maintainers', bool(contacted),
       {'sent': "You wrote to QA-Board's maintainers", 'dismissed': "You chose not to write to QA-Board's maintainers"}.get(contacted)
       or "Tell QA-Board's maintainers about your team",
       "They'd love to help you make QA-Board work for your teams, and can tell you about security fixes and new releases: write to them from the card below.",
       ok_detail="Write to them anytime from the card below.")

  return items


def usage_checklist() -> list:
  """The "Get more from QA-Board" items about how QA-Board is used, from the last USAGE_LOOKBACK_DAYS days of events"""
  items = []
  def item(id, ok, title, detail, ok_detail=None):
    items.append({"id": id, "ok": ok, "severity": 'info', "title": title, "detail": ok_detail if ok else detail})

  cached = usage_items()
  ci_only = cached['ci_only']
  item('ci_only_projects', not ci_only,
       f"Every project with CI runs was looked at in the last {USAGE_LOOKBACK_DAYS} days" if not ci_only
       else f"{len(ci_only)} project{'s' if len(ci_only) > 1 else ''} get CI runs nobody looked at in {USAGE_LOOKBACK_DAYS} days",
       f"Show their teams around, or stop their CI jobs: {', '.join(ci_only[:5])}{'…' if len(ci_only) > 5 else ''} (Admin > Usage > Projects).")

  web_only = cached['web_only']
  item('web_only_users', not web_only,
       f"Everyone active in the web app used the CLI in the last {USAGE_LOOKBACK_DAYS} days" if not web_only
       else f"{len(web_only)} user{'s' if len(web_only) > 1 else ''} active in the web app didn't use the CLI in {USAGE_LOOKBACK_DAYS} days",
       "They only read results: `qa batch` from their terminal and `qa auth login` let them run and tune their own experiments (Admin > Usage > Users).")

  products = cached['products']
  without_tuning = sorted(product for product, tuning in products.items() if not tuning)
  item('tuning_products', not without_tuning,
       f"Every product in use started a tuning in the last {USAGE_LOOKBACK_DAYS} days" if not without_tuning
       else f"{len(without_tuning)} product{'s' if len(without_tuning) > 1 else ''} in use didn't start a tuning in {USAGE_LOOKBACK_DAYS} days",
       f"Tuning from the web app may not be known there: {', '.join(without_tuning[:5])}{'…' if len(without_tuning) > 5 else ''}.")
  return items


@app.route('/api/v1/admin/security', methods=['GET'])
@app.route('/api/v1/admin/security/', methods=['GET'])
@admin_required
def admin_security_review():
  """Admin → Security: the security-relevant settings, what this server has and what is recommended for exposed servers (backend/security_review.py)"""
  from .. import security_review
  from ..maintainers import contact, MAINTAINERS_EMAIL
  try:
    # the page offers their help setting up, with the overview's message (backend/maintainers.py)
    maintainers = contact(g.actor.user)
  except Exception:
    db_session.rollback()
    maintainers = {"email": MAINTAINERS_EMAIL}
  return jsonify({**security_review.review(), "maintainers": maintainers})


@app.route('/api/v1/admin/overview/usage', methods=['GET'])
@app.route('/api/v1/admin/overview/usage/', methods=['GET'])
@admin_required
def admin_overview_usage():
  """The overview's usage-based items: apart, they can take seconds when they're not cached"""
  return jsonify({"items": usage_checklist(), "lookback_days": USAGE_LOOKBACK_DAYS})


@app.route('/api/v1/admin/users', methods=['GET'])
@app.route('/api/v1/admin/users/', methods=['GET'])
@admin_required
def admin_users():
  """?search=&status=&admin=true, paged (?limit=&offset=), sorted by ?sort=<column> or -<column> (USER_SORTS)"""
  limit, offset = pagination()
  if limit is None:
    return jsonify({"error": "limit and offset must be numbers"}), 400
  sort = request.args.get('sort')
  if sort and sort.lstrip('-') not in USER_SORTS:
    return jsonify({"error": f"sort must be one of {', '.join(USER_SORTS)}, maybe after a -"}), 400
  query = searched_users(User.query, request.args.get('search'))
  status = request.args.get('status')
  if status:
    if status not in LISTED_STATUSES:
      return jsonify({"error": f"status must be one of {', '.join(LISTED_STATUSES)}"}), 400
    query = query.filter(User.status == status)
  if request.args.get('admin') in ('true', '1'):
    # few admins: we check $QABOARD_ADMINS's rules in Python
    query = query.filter(or_(User.is_admin.is_(True), env_admin_candidates()))
    users = [u for u in sorted_users(query, sort) if is_admin(u) or u.is_admin]
    total = len(users)
    users = users[offset:offset + limit]
  else:
    total = query.with_entities(func.count(User.id)).scalar()
    # `data`: everything the directory knows about each, nothing here shows it
    users = sorted_users(query, sort).options(defer(User.data)).offset(offset).limit(limit).all()
  ids = [u.id for u in users]
  counts, seen, env_admins = active_token_counts(ids), last_seen(ids), env_admins_among(users)
  return jsonify({"users": [{**serialize_user(u, counts.get(u.id, 0), u.id in env_admins), "last_seen_at": tokens_lib.iso(seen.get(u.id))} for u in users], "total": total})


def with_last_seen(query, user_ids=None):
  """
  (`query`, a query of users, joined with what says it; the column): when people were last seen. Their last request in
  the web app (sessions note it every few minutes), with a token (the CLI, scripts), or their last sign-in, whichever is
  the latest. Everyone's sessions and tokens are read at once, or only those of `user_ids`: looking for each user's reads
  all the tokens each time.
  """
  from sqlalchemy import select
  from ..models import UserSession
  dates = [User.last_login_at]
  for owner, date in ((UserSession.user_id, UserSession.last_seen_at), (Token.user_id, Token.last_used_at)):
    latest = select(owner.label('user_id'), func.max(date).label('at')).group_by(owner)
    if user_ids is not None:
      latest = latest.where(owner.in_(user_ids))
    latest = latest.subquery()
    query = query.outerjoin(latest, latest.c.user_id == User.id)
    dates.append(latest.c.at)
  # greatest() skips NULLs
  return query, func.greatest(*dates)


def last_seen(user_ids) -> dict:
  if not user_ids:
    return {}
  query, seen_at = with_last_seen(User.query, user_ids)
  return dict(query.filter(User.id.in_(user_ids)).with_entities(User.id, seen_at).all())


# What Admin → Users sorts by: ?sort=created_date, or ?sort=-created_date for the latest first
def name_column():
  return func.lower(func.coalesce(func.nullif(User.full_name, ''), User.user_name))


USER_SORTS = {
  'name': name_column,
  'email': lambda: User.email,
  'login_type': lambda: User.login_type,
  'status': lambda: User.status,
  # other tables: with_last_seen
  'last_seen_at': None,
  'last_login_at': lambda: User.last_login_at,
  'created_date': lambda: User.created_date,
}


def sorted_users(query, sort):
  """The users in the order of ?sort=, one of USER_SORTS. By default: the last signed in first"""
  if not sort:
    return query.order_by(User.last_login_at.desc().nullslast(), User.id.desc())
  descending, column_of = sort.startswith('-'), USER_SORTS[sort.lstrip('-')]
  if column_of is None:
    query, column = with_last_seen(query)
  else:
    column = column_of()
  # empty values last, either way; ties: the newest accounts first, the pages stay stable
  return query.order_by((column.desc() if descending else column.asc()).nullslast(), User.id.desc())


def searched_users(query, search):
  """Users whose name, user name or email has `search` (Admin → Users' search)"""
  search = (search or '').strip() if isinstance(search, str) else ''
  if not search:
    return query
  from ..search import escape_like
  pattern = f"%{escape_like(search)}%"
  return query.filter(or_(User.user_name.ilike(pattern, escape='\\'), User.full_name.ilike(pattern, escape='\\'), User.email.ilike(pattern, escape='\\')))


# The statuses of accounts that never got in: sign-ups waiting for an admin, or to confirm their email
DELETABLE_STATUSES = ('pending', 'unverified')
# accounts deleted per request: the web app asks again for the rest
DELETE_BATCH = 500


@app.route('/api/v1/admin/users/delete-pending', methods=['POST'])
@app.route('/api/v1/admin/users/delete-pending/', methods=['POST'])
@admin_required
def admin_delete_pending_users():
  """
  {status: pending | unverified, search?}: deletes the accounts with this status, among those Admin → Users lists with
  this search, e.g. after a flood of sign-ups (backend/sign_in/signup_limits.py). Not admins, nor service accounts.
  Up to DELETE_BATCH at once: answers {deleted, remaining}. Their sessions, identities and requests go with them.
  """
  body = request.get_json(silent=True) or {}
  status = body.get('status')
  if status not in DELETABLE_STATUSES:
    return jsonify({"error": f"status must be one of {', '.join(DELETABLE_STATUSES)}: only accounts that never got in are deleted here."}), 400
  query = searched_users(User.query.filter(User.status == status, User.kind == 'human'), body.get('search'))
  candidates = [u for u in query.order_by(User.id).all() if not is_admin(u) and not u.is_admin]
  deleted = []
  for user in candidates[:DELETE_BATCH]:
    try:
      with db_session.begin_nested():
        # tokens don't go with their user (no ON DELETE CASCADE): accounts that wait for an admin can't use them
        Token.query.filter(Token.user_id == user.id).delete(synchronize_session=False)
        db_session.delete(user)
        db_session.flush()
      deleted.append(user.user_name)
    except Exception as e:
      logger.warning("Could not delete the account %s: %s", user.user_name, type(e).__name__)
  if deleted:
    audit('user.delete_pending', 'user', None, f"{len(deleted)} accounts", meta={
      "status": status, "search": body.get('search') or None, "count": len(deleted), "users": deleted[:100],
    })
  db_session.commit()
  return jsonify({"deleted": len(deleted), "remaining": len(candidates) - len(deleted)})


def get_user_or_404(user_id):
  user = User.query.filter(User.id == user_id).one_or_none()
  if user is None:
    return None, (jsonify({"error": "This user doesn't exist."}), 404)
  return user, None


@app.route('/api/v1/admin/users', methods=['POST'])
@app.route('/api/v1/admin/users/', methods=['POST'])
@admin_required
def admin_create_user():
  """
  {user_name, full_name?, email?, password?, is_admin?}: a local account, active right away.
  Without a password, we generate one: the answer has it, once, for the admin to give to its owner.
  """
  from .. import first_admin
  body = request.get_json(silent=True) or {}
  user_name = body.get('user_name')
  user_name = user_name.strip() if isinstance(user_name, str) else user_name
  email = (body.get('email') or '').strip() or None
  full_name = (body.get('full_name') or '').strip() or None
  make_admin = body.get('is_admin', False)
  if not isinstance(make_admin, bool):
    return jsonify({"error": "is_admin must be true or false", "field": "is_admin"}), 400
  generated = not body.get('password')
  password = first_admin.generate_password() if generated else body.get('password')
  for field, problem in [('user_name', first_admin.user_name_problem(user_name)), ('email', first_admin.email_problem(email)),
                         ('password', None if generated else first_admin.password_problem(password))]:
    if problem:
      return jsonify({"error": problem, "field": field}), 400
  user = first_admin.new_local_user(str(user_name), str(password), full_name=full_name, email=email, is_admin=make_admin)
  audit('user.create', 'user', user.id, user.user_name, meta={"login_type": "LOCAL", "is_admin": make_admin, "generated_password": generated})
  db_session.commit()
  return jsonify({"user": serialize_user(user, 0), **({"password": password} if generated else {})}), 201


@app.route('/api/v1/admin/users/<ref:user_id>/password', methods=['POST'])
@app.route('/api/v1/admin/users/<ref:user_id>/password/', methods=['POST'])
@admin_required
@resolves(User, 'user_id')
def admin_reset_password(user_id):
  """
  {password?}: a new password for a local account, generated without one (the answer has it, once).
  Its owner is signed out of every browser. Their tokens keep working: revoke them apart.
  """
  from .. import first_admin
  from ..sign_in.sessions import revoke_all
  user, error = get_user_or_404(user_id)
  if error:
    return error
  if user.kind != 'human' or (user.login_type or '').upper() != 'LOCAL':
    return jsonify({"error": f"{user.user_name} doesn't have a local account: they sign in with {user.login_type or 'single sign-on'}, whose password QA-Board doesn't know."}), 400
  if user.id == g.actor.user.id:
    return jsonify({"error": "Change your own password in Settings → Sign-in methods."}), 400
  body = request.get_json(silent=True) or {}
  generated = not body.get('password')
  password = first_admin.generate_password() if generated else body.get('password')
  if not generated and (problem := first_admin.password_problem(password)):
    return jsonify({"error": problem, "field": "password"}), 400
  from .auth import generate_password_hash
  user.password = generate_password_hash(str(password))
  signed_out = revoke_all(user.id)
  audit('user.password_reset', 'user', user.id, user.user_name, meta={"generated_password": generated, "sessions_revoked": signed_out})
  db_session.commit()
  return jsonify({"signed_out": signed_out, **({"password": password} if generated else {})})


@app.route('/api/v1/admin/users/<ref:user_id>', methods=['GET'])
@app.route('/api/v1/admin/users/<ref:user_id>/', methods=['GET'])
@admin_required
@resolves(User, 'user_id')
def admin_user(user_id):
  user, error = get_user_or_404(user_id)
  if error:
    return error
  tokens = Token.query.filter(Token.user_id == user.id).order_by(Token.id.desc()).all()
  events = (AuditEvent.query
            .filter(or_(AuditEvent.actor_user_id == user.id, (AuditEvent.target_type == 'user') & (AuditEvent.target_id == str(user.id))))
            .order_by(AuditEvent.id.desc()).limit(50).all())
  counts = active_token_counts([user.id])
  from ..models import AccessRequest
  from ..sign_in.access import serialize as serialize_request
  access_request = AccessRequest.query.filter(AccessRequest.user_id == user.id).order_by(AccessRequest.id.desc()).first()
  return jsonify({
    "user": {**serialize_user(user, counts.get(user.id, 0)), "profile": public_profile(user)},
    "tokens": [tokens_lib.serialize(t) for t in tokens],
    "audit": with_public_refs([serialize_event(e) for e in events]),
    # the latest, pending or decided
    "access_request": serialize_request(access_request) if access_request else None,
  })


@app.route('/api/v1/admin/users/<ref:user_id>', methods=['POST'])
@app.route('/api/v1/admin/users/<ref:user_id>/', methods=['POST'])
@admin_required
@resolves(User, 'user_id')
def admin_update_user(user_id):
  user, error = get_user_or_404(user_id)
  if error:
    return error
  body = request.get_json(silent=True) or {}
  me = g.actor.user
  state = lambda: {"status": user.status, "is_admin": bool(user.is_admin), "unlinked_sign_in": identities.unlinked(user)}
  before = state()
  if 'status' in body:
    status = body['status']
    if status not in USER_STATUSES:
      return jsonify({"error": f"status must be one of {', '.join(USER_STATUSES)}"}), 400
    if user.id == me.id and status != 'active':
      return jsonify({"error": "You can't disable your own account: ask another admin."}), 400
    if status != 'active' and is_env_admin(user):
      return jsonify({"error": f"{user.user_name} is an admin because of $QABOARD_ADMINS: remove them from it first."}), 400
    user.status = status
  if 'is_admin' in body:
    if not isinstance(body['is_admin'], bool):
      return jsonify({"error": "is_admin must be true or false"}), 400
    if not body['is_admin'] and is_env_admin(user):
      return jsonify({"error": f"{user.user_name} is an admin because of $QABOARD_ADMINS: remove them from it first."}), 400
    if user.id == me.id and not body['is_admin']:
      return jsonify({"error": "You can't remove your own admin role: ask another admin."}), 400
    user.is_admin = body['is_admin']
  if 'allow_sign_in' in body:
    # a sign-in method the user unlinked, e.g. their password once they lost access to SSO
    if not identities.set_unlinked(user, body['allow_sign_in'], False):
      return jsonify({"error": f"{user.user_name} didn't unlink {body['allow_sign_in']}: they can sign in with it already."}), 400
  changes = diff(before, state())
  meta = {}
  if 'status' in changes and user.status == 'disabled':
    from ..sign_in.sessions import revoke_all
    meta["sessions_revoked"] = revoke_all(user.id)
  if changes:
    audit('user.update', 'user', user.id, user.user_name, changes=changes, meta=meta)
  if 'status' in body and user.status != 'pending':
    from ..sign_in.access import decide
    # also when the status didn't change: an active user's stale request is decided, not left pending
    decide(user, user.status, by=me)
  db_session.commit()
  counts = active_token_counts([user.id])
  return jsonify(serialize_user(user, counts.get(user.id, 0)))


@app.route('/api/v1/admin/users/<ref:user_id>/revoke-tokens', methods=['POST'])
@app.route('/api/v1/admin/users/<ref:user_id>/revoke-tokens/', methods=['POST'])
@admin_required
@resolves(User, 'user_id')
def admin_revoke_user_tokens(user_id):
  user, error = get_user_or_404(user_id)
  if error:
    return error
  revoked = tokens_lib.revoke_all(db_session, user, by=g.actor.user, reason='admin')
  db_session.commit()
  return jsonify({"revoked": revoked})


@app.route('/api/v1/admin/tokens', methods=['GET'])
@app.route('/api/v1/admin/tokens/', methods=['GET'])
@admin_required
def admin_tokens():
  limit, offset = pagination()
  if limit is None:
    return jsonify({"error": "limit and offset must be numbers"}), 400
  query = Token.query
  if request.args.get('user'):
    try:
      query = query.filter(Token.user_id == int(request.args['user']))
    except ValueError:
      return jsonify({"error": "user must be a user id"}), 400
  status = request.args.get('status')
  statuses = ('active', 'expired', 'idle_expired', 'revoked')
  if status and status not in statuses:
    return jsonify({"error": f"status must be one of {', '.join(statuses)}"}), 400
  if status:
    query = query.filter(tokens_lib.status_sql() == status)
  total = query.with_entities(func.count(Token.id)).scalar()
  # each token says whose it is: their users in one query, not one per token
  users = selectinload(Token.user).load_only(User.public_id, User.user_name, User.full_name)
  page = query.options(users).order_by(Token.id.desc()).offset(offset).limit(limit).all()
  return jsonify({"tokens": [tokens_lib.serialize(t, with_user=True) for t in page], "total": total})


@app.route('/api/v1/admin/tokens/<ref:token_id>', methods=['DELETE'])
@app.route('/api/v1/admin/tokens/<ref:token_id>/', methods=['DELETE'])
@admin_required
@resolves(Token, 'token_id')
def admin_revoke_token(token_id):
  token = Token.query.filter(Token.id == token_id).one_or_none()
  if token is None:
    return jsonify({"error": "This token doesn't exist."}), 404
  tokens_lib.revoke(token, by=g.actor.user, reason='admin')
  db_session.commit()
  return jsonify(tokens_lib.serialize(token, with_user=True))


@app.route('/api/v1/admin/audit', methods=['GET'])
@app.route('/api/v1/admin/audit/', methods=['GET'])
@admin_required
def admin_audit():
  """Every event, newest first. Filters: action, category, actor, target_type, target_id, project, since, until. ?format=csv|jsonl exports"""
  query = AuditEvent.query
  if request.args.get('project'):
    query = query.filter(AuditEvent.project_id == request.args['project'])
  return audit_log.answer(query, "qaboard-audit", default_limit=100)


@app.route('/api/v1/admin/audit/actions', methods=['GET'])
@app.route('/api/v1/admin/audit/actions/', methods=['GET'])
@admin_required
def admin_audit_actions():
  """The actions in the log, to filter by"""
  return jsonify({"actions": audit_log.distinct('action')})


# Settings: see api/admin_settings.py
