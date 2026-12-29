"""
Admin → Security: the settings that matter on servers more exposed than a trusted team's (open to sign-up, on the
internet), what this server has, and what we recommend for them.

QA-Board's defaults suit trusted teams, and upgrades never change what a server does (first_admin.py
RECOMMENDED_SETTINGS and NEW_SERVER_SETTINGS are only saved by new servers). This module doesn't change anything: it
compares. The checks are data (CHECKS): a setting of backend/settings.py and the value recommended for an exposed
server, or a check of the server's environment that reads what the process already knows (no network, no files).

Checks of settings this server doesn't define are skipped: the list can name settings added later, or removed.
Docs: website/docs/backend-admin/security.mdx. API: GET /api/v1/admin/security (api/admin.py).
"""
import logging
import os
from typing import Any, Callable, NamedTuple, Optional
from urllib.parse import urlsplit

from . import settings

logger = logging.getLogger(__name__)


SEVERITIES = ('high', 'medium', 'low')
DOCS = "/docs/backend-admin/security"


class Check(NamedTuple):
  id: str
  # high: outsiders read or change what isn't theirs, or run code on the server; medium: they learn or abuse more than
  # they should; low: hardening
  severity: str
  # why it matters on an exposed server, for admins: one or two sentences
  why: str
  docs: str = DOCS
  # a setting of backend/settings.py (DEFINITIONS)
  setting: Optional[str] = None
  # the value recommended for an exposed server, that "Apply" saves. None: there's no one value (e.g. a limit)
  recommended: Any = None
  # what to choose, for people, when it isn't just the recommended value
  recommended_text: Optional[str] = None
  # whether the current value is fine; by default, when it equals `recommended`
  ok: Optional[Callable[[Any], bool]] = None
  # None when the check applies, else why it doesn't matter on this server
  not_needed: Optional[Callable[[], Optional[str]]] = None
  # more about this server's value, when it helps to fix it, or None
  note: Optional[Callable[[Any], Optional[str]]] = None
  # checks of the server's environment, not of a setting: its variable, a label, and a function returning
  # {"current": what it is, for people, or None when unset, "ok": bool, "note": optional}
  env: Optional[str] = None
  label: Optional[str] = None
  probe: Optional[Callable[[], dict]] = None


# ——— What the checks read ———

def _local_signup() -> bool:
  return bool(settings.setting('auth.local_signup'))


def _no_local_signup() -> Optional[str]:
  return None if _local_signup() else "Local sign-up is off."


def _public_providers() -> list:
  """The enabled sign-in methods anyone can make an account at (GitHub, Google...): sign_in/presets.py"""
  from .sign_in.providers import all_providers
  from .sign_in.presets import public_service
  return [p.id for p in all_providers() if p.enabled and p.type == 'oidc' and public_service(p.config)]


def _signups_closed() -> Optional[str]:
  """None when people we don't know can get an account without an admin, else why not"""
  if settings.setting('auth.access_policy') == 'approval':
    return "New accounts wait for an admin (auth.access_policy \"approval\")."
  if not _local_signup() and not _public_providers():
    return "Local sign-up is off, and no sign-in method is open to anyone."
  return None


def _no_local_signup_or_closed() -> Optional[str]:
  return _signups_closed() or _no_local_signup()


def _blocked_domains_note(value) -> Optional[str]:
  if _local_signup() and not _verified_signups():
    return "Local sign-ups don't confirm their email: they can type another one. The list only stops sign-in methods' emails."
  return None


def _email_unavailable() -> Optional[str]:
  from .sign_in import email_verification
  return email_verification.unavailable_reason()


def _captcha() -> Optional[str]:
  from .sign_in import captcha
  return captcha.provider()


def _verified_signups() -> bool:
  from .sign_in import email_verification
  return email_verification.required() and not _email_unavailable()


def _open_policy_ok(policy) -> bool:
  """"open" gives an account to whoever signs in: fine when local sign-ups can't be scripted, or there are none"""
  return policy != 'open' or not _local_signup() or (_captcha() is not None and _verified_signups())


def _open_policy_note(policy) -> Optional[str]:
  if policy != 'open' or not _local_signup():
    return None
  missing = [what for what, done in (("a captcha", _captcha() is not None), ("confirmed emails", _verified_signups())) if not done]
  return f"Local sign-up is on, without {' and '.join(missing)}." if missing else None


def _captcha_note(value) -> Optional[str]:
  from .sign_in import captcha
  return "A captcha is chosen, but its site key or secret key isn't set: sign-ups aren't checked." if captcha.misconfigured() else None


def _verify_note(value) -> Optional[str]:
  unavailable = _email_unavailable()
  if not unavailable:
    return None
  return f"Sign-ups are refused: {unavailable}." if value else f"Before you turn it on: {unavailable}, else sign-ups are refused."


def _webhooks_signed(value) -> bool:
  from .git_hosts import git_hosts
  return git_hosts.has_webhook_secrets()


def _is_set(value) -> bool:
  return bool(value)


def _tuning_runner() -> dict:
  from .server_runner import server_runner, runs_in_server
  runner = server_runner()
  return {"current": runner, "ok": not runs_in_server(runner)}


def _sandbox_html() -> dict:
  sandboxed = settings.sandbox_html()
  return {"current": "on" if sandboxed else "off", "ok": sandboxed, "set": bool(os.environ.get('QABOARD_SANDBOX_HTML', '').strip())}


def _files_host() -> dict:
  """
  Users' files (runs' outputs, reports, artifacts) are served from the web app's own host, unless QABOARD_FILES_URL
  gives them hosts of their own, one per project under its domain (backend/files_host.py), on another domain: a
  subdomain of the app's shares its reputation on blocklists and its cookies. Not needed where only people you let in
  upload files
  """
  from . import files_host
  configured = os.environ.get('QABOARD_FILES_URL', '').strip()
  url = files_host.files_url()
  if configured and url is None:
    return {"current": configured, "ok": False, "set": True, "note": "Not a URL: set it like https://files.example.net, with DNS and a certificate for *.files.example.net."}
  if url is not None:
    app_url = os.environ.get('QABOARD_URL', '').strip()
    if app_url and files_host.same_site(url, app_url):
      return {"current": url, "ok": False, "set": True,
              "note": f"On the same domain as QA-Board ({files_host.registrable_domain(urlsplit(url).hostname or '')}): blocklists "
                      "that flag a file there flag QA-Board too, and its pages can set cookies for QA-Board. Use another domain."}
    return {"current": url, "ok": True, "set": True}
  current = "The web app's host"
  closed = _signups_closed()
  anonymous = settings.setting('ingest.auth') != 'token'
  if closed and not anonymous:
    return {"current": current, "ok": True, "set": False, "not_needed": f"{closed} Only people you let in upload files."}
  return {"current": current, "ok": False, "set": False,
          "note": "Meanwhile, users' HTML, SVG and XML files are sandboxed, and opened in a tab they show in a frame that "
                  "says who uploaded them (QABOARD_SANDBOX_HTML, QABOARD_FRAME_HTML)."}


def _https() -> dict:
  from backend.flask_app import app
  url = os.environ.get('QABOARD_URL', '').strip() or None
  return {"current": url, "ok": bool(app.config.get('SESSION_COOKIE_SECURE'))}


def _metrics() -> dict:
  from . import monitoring
  if not monitoring.enabled():
    return {"current": None, "ok": True}
  if monitoring.token():
    return {"current": "on, with a token", "ok": True}
  networks = os.environ.get('QABOARD_METRICS_ALLOWED_NETWORKS', '').strip() or 'private'
  where = "any address" if 'any' in settings.env_list(networks.lower()) else "private networks" if networks == 'private' else networks
  return {"current": f"on, without a token, for {where}", "ok": False}


def _yaml_variables() -> dict:
  names = settings.env_list(os.environ.get('QABOARD_YAML_VARIABLES', ''))
  return {"current": ', '.join(names) or None, "ok": not names}


def _sentry() -> dict:
  if not os.environ.get('SENTRY_DSN', '').strip():
    return {"current": None, "ok": True}
  from qaboard.sentry_utils import traces_sample_rate, ca_certs
  rate = traces_sample_rate(0.2)
  chosen = any(os.environ.get(name, '').strip() for name in ('SENTRY_TRACES_SAMPLE_RATE', 'SENTRY_SAMPLE_RATE'))
  _, verify = ca_certs(os.environ.get('SENTRY_CA_CERTS'))
  current = f"on, {round(rate * 100, 2):g}% of requests traced{'' if chosen else ' (the default)'}"
  if not verify:
    current += ", without checking Sentry's certificate"
  return {"current": current, "ok": chosen and verify,
          "note": None if verify else "SENTRY_CA_CERTS=false: the errors and traces go to a server whose certificate isn't checked."}


def _files_limits() -> dict:
  """The proxy's limits per client on files: the backend gets the same variables as nginx (proxy_limits.py)"""
  from . import proxy_limits
  limits = proxy_limits.files_limits()
  missing = proxy_limits.missing(limits)
  is_set = any(os.environ.get(name, '').strip() for name in proxy_limits.VARIABLES)
  notes = []
  if missing and len(missing) < 3:
    notes.append(f"Not set: {', '.join(missing)}.")
  if is_set and not limits.trusted_proxy_hops:
    notes.append("They count the address the proxy sees: behind a load balancer, an ingress or a CDN, set "
                 "QABOARD_TRUSTED_PROXY_HOPS for the proxy too, else all your users share one limit.")
  return {"current": proxy_limits.describe(limits), "ok": not missing, "set": is_set, "note": ' '.join(notes) or None}


SET_A_LIMIT = "Set a limit (0: none)"


CHECKS = [
  # ——— Sign-in
  Check('require_sign_in', 'high', setting='auth.require_sign_in', recommended=True,
        why="Off, anyone who reaches the server reads the public projects, their runs and their files, without an account.",
        docs="/docs/backend-admin/user-management#blocking-anonymous-users"),
  Check('access_policy', 'high', setting='auth.access_policy', recommended='approval', ok=_open_policy_ok, note=_open_policy_note,
        recommended_text="\"approval\" or \"domains\"; \"open\" only with a captcha and confirmed emails on local sign-up",
        why="\"open\" gives an account to everyone a sign-in method accepts: with local sign-up, to anyone, scripts "
            "included, unless sign-ups solve a captcha and confirm their email. Providers anyone can join (GitHub, Google...) "
            "also give everyone an account.",
        docs="/docs/backend-admin/sign-in#decide-who-gets-an-account"),
  Check('captcha', 'medium', setting='auth.captcha', ok=lambda value: _captcha() is not None, not_needed=_no_local_signup, note=_captcha_note,
        recommended_text="turnstile, hcaptcha or recaptcha, with its keys",
        why="Without one, scripts create accounts with the sign-up form.",
        docs="/docs/backend-admin/sign-in#local-sign-up"),
  Check('signup_verify_email', 'medium', setting='auth.signup_verify_email', recommended=True,
        ok=lambda value: bool(value) and not _email_unavailable(), not_needed=_no_local_signup, note=_verify_note,
        why="Unconfirmed, sign-ups give any email, or none: one person creates as many accounts as they like, and you "
            "can't reach them.",
        docs="/docs/backend-admin/sign-in#local-sign-up"),
  Check('signups_per_day', 'medium', setting='auth.signups_per_day', ok=_is_set, not_needed=_signups_closed,
        recommended_text=SET_A_LIMIT,
        why="Unlimited, scripts or many people at once create accounts without end, with local sign-up or a sign-in "
            "method anyone can join. Beyond the limit, new accounts wait for an admin: people aren't turned away.",
        docs="/docs/backend-admin/sign-in#limit-sign-ups"),
  Check('signups_per_address_per_day', 'low', setting='auth.signups_per_address_per_day', ok=_is_set,
        not_needed=_no_local_signup_or_closed, recommended_text=SET_A_LIMIT,
        why="Unlimited, one address creates as many local accounts as it likes. Behind proxies, set "
            "QABOARD_TRUSTED_PROXY_HOPS, else every sign-up has the proxy's address and they share one count.",
        docs="/docs/backend-admin/sign-in#limit-sign-ups"),
  Check('blocked_email_domains', 'low', setting='auth.blocked_email_domains', ok=_is_set, not_needed=_signups_closed,
        note=_blocked_domains_note,
        recommended_text="The domains of disposable email services, from a maintained list",
        why="Disposable emails make throwaway accounts. A suggestion, that only holds with confirmed emails: local "
            "sign-ups that don't confirm theirs type any email, or none.",
        docs="/docs/backend-admin/sign-in#limit-sign-ups"),

  # ——— Projects and access
  Check('default_visibility', 'high', setting='projects.default_visibility', recommended='private',
        why="\"public\" shows the projects whose owners didn't choose to anyone who opens the server, \"internal\" to "
            "every account: anyone, on a server open to sign-up. Owners can still open their own projects.",
        docs="/docs/backend-admin/project-access#give-projects-owners-then-tighten"),
  Check('signed_in_role', 'high', setting='projects.signed_in_role', recommended='viewer',
        why="\"developer\" lets every signed-in user send results to public and internal projects and act on their runs: "
            "redo, stop, rename, delete them, start tuning.",
        docs="/docs/backend-admin/project-access#give-projects-owners-then-tighten"),
  Check('configuration_from', 'medium', setting='projects.configuration_from', recommended='verified',
        why="\"anyone\" lets every developer of a project change its integrations and reference branch, by sending a commit "
            "as if it were on the reference branch. First give the CIs that use people's tokens a service account's.",
        docs="/docs/backend-admin/project-access#who-updates-configurations"),
  Check('projects_create', 'medium', setting='projects.create', recommended='namespace-members', ok=lambda value: value != 'anywhere',
        recommended_text="\"namespace-members\" or \"admins\"",
        why="\"anywhere\" lets anyone who can send results create projects in any namespace, also in other teams'.",
        docs="/docs/backend-admin/project-access#who-creates-projects"),
  Check('namespaces_create', 'medium', setting='namespaces.create', recommended='admins',
        why="\"anyone\" lets the first to ask claim a top-level name, e.g. your organization's. Create your organizations' "
            "namespaces before you open sign-up: personal namespaces still go to whoever signs in with that user name.",
        docs="/docs/backend-admin/project-access#who-creates-projects"),
  Check('hide_from_outsiders', 'medium', setting='projects.hide_from_outsiders', recommended=True,
        why="Off, refusals tell outsiders which projects exist, and name their owners.",
        docs="/docs/backend-admin/project-access#servers-shared-by-several-organizations"),
  Check('users_directory', 'medium', setting='users.directory', recommended='shared',
        why="\"everyone\" lets any signed-in user list the server's users, with their names and pictures, and find an "
            "organization's people by their email domain.",
        docs="/docs/backend-admin/project-access#servers-shared-by-several-organizations"),
  Check('hide_integer_ids', 'low', setting='api.hide_integer_ids', recommended=True,
        why="Integer ids in answers and links tell how many runs, users and projects the server has, and how fast they "
            "grow. Older qa can't read the answers once it's on (1.2.0 and older fail): upgrade them first.",
        docs="/docs/backend-admin/project-access#servers-shared-by-several-organizations"),
  Check('inputs_shared_by', 'low', setting='inputs.shared_by', recommended='namespace',
        why="\"server\" shares an input's metadata and list of runs with every project that names the same path. Choose "
            "\"namespace\" when namespaces belong to different organizations: it can't change once the server has inputs.",
        docs="/docs/backend-admin/project-access#who-shares-inputs"),
  Check('storage_others_visible_to', 'low', setting='storage.others_visible_to', recommended='members',
        why="\"signed_in\" shows who stores what in a project to everyone who can see the project.",
        docs="/docs/backend-admin/storage#users-storage-usage"),

  # ——— Results and limits
  Check('ingest_auth', 'high', setting='ingest.auth', recommended='token',
        why="Otherwise anyone who reaches the server sends results to its projects, without an account.",
        docs="/docs/backend-admin/user-management#results-sent-by-qa"),
  Check('jenkins_anonymous_jobs', 'medium', setting='jenkins.anonymous_jobs', recommended=[],
        ok=lambda value: not value or settings.setting('ingest.auth') == 'token',
        why="Callers without a token start these Jenkins jobs with the server's credentials (unless ingest.auth is \"token\").",
        docs="/docs/backend-admin/user-management#jenkins-jobs-started-without-a-token"),
  Check('webhook_secret', 'medium', setting='git.webhook_secret', ok=_webhooks_signed,
        recommended_text="Set, here or for each git host, and the same in the git hosts' webhooks",
        why="Without it, anyone who reaches the server sends fake push events: they change projects' git data and make "
            "the server fetch repositories.",
        docs="/docs/backend-admin/git-hosts"),
  Check('requests_per_minute', 'medium', setting='limits.requests_per_minute', ok=_is_set, recommended_text=SET_A_LIMIT,
        why="Unlimited, one person or script sends requests until the server slows down for everyone.",
        docs="/docs/backend-admin/project-access#limits"),
  Check('runs_per_day', 'medium', setting='limits.runs_per_day', ok=_is_set, recommended_text=SET_A_LIMIT,
        why="Unlimited, one project fills the database and the storage with runs.",
        docs="/docs/backend-admin/project-access#limits"),
  Check('runs_per_person_month', 'medium', setting='limits.runs_per_person_month', ok=_is_set, recommended_text=SET_A_LIMIT,
        why="Limits per project don't add up: one person with many projects creates runs without end. Admins raise it per person.",
        docs="/docs/backend-admin/project-access#limits"),
  Check('runs_per_day_total', 'low', setting='limits.runs_per_day_total', ok=_is_set, recommended_text=SET_A_LIMIT,
        why="A cap on all the server's new runs per day: a script or many accounts at once can't fill the database and the storage.",
        docs="/docs/backend-admin/project-access#limits"),
  Check('projects_per_namespace', 'low', setting='limits.projects_per_namespace', ok=_is_set, recommended_text=SET_A_LIMIT,
        why="Unlimited, one namespace creates projects without end.",
        docs="/docs/backend-admin/project-access#limits"),

  # ——— Server actions
  Check('restore_artifacts', 'high', setting='actions.restore_artifacts', recommended=False,
        why="When a commit's artifacts are missing, the server checks out the project's repository at that commit and "
            "runs qa save-artifacts in it, with the server's account. Projects can send them with qa save-artifacts from "
            "CI, or set recreate_artifacts; agents run work on the projects' own machines.",
        docs="/docs/backend-admin/server-actions"),
  Check('git_clones', 'medium', setting='git.clones', recommended=False,
        why="The server reads the repository a project is named after with the git hosts' tokens: whoever names a project "
            "like a repository these tokens can read learns about its commits. Off, it relies on what qa sends.",
        docs="/docs/backend-admin/git-hosts#clones"),
  Check('webhooks', 'medium', setting='actions.webhooks', recommended=False,
        why="The server sends the HTTP requests of projects' integrations, to the hosts their qaboard.yaml list: "
            "whoever can create a project makes the server call the hosts they choose. Off, webhook buttons and link "
            "checks stop working.",
        docs="/docs/backend-admin/server-actions"),
  Check('webhooks_private_networks', 'high', setting='actions.webhooks_private_networks', recommended=False,
        why="Projects' qaboard.yaml choose where their webhooks go: on, whoever sends results makes the server call hosts "
            "on its own network.",
        docs="/docs/backend-admin/server-actions#private-networks"),
  Check('ssh_sessions', 'medium', setting='actions.ssh_sessions', recommended=False,
        why="Any signed-in user starts tasks on the Celery workers that wait for an SSH connection.",
        docs="/docs/backend-admin/server-actions"),
  Check('ci_jobs', 'low', setting='actions.ci_jobs', recommended=False,
        why="The server starts GitLab jobs, GitHub workflows and Jenkins builds with its own credentials, for what "
            "projects' qaboard.yaml ask. Off, projects still start the workflow that runs their batches with their own token.",
        docs="/docs/backend-admin/server-actions"),

  # ——— Storage
  Check('shared_folders', 'high', setting='storage.shared_folders', recommended=False,
        why="On, runs say which folder of the storage is theirs, and projects' qaboard.yaml which folders they own: whoever "
            "sends results reads those folders, and deleting the run deletes them. Files no project claims are read "
            "without a project check. Off, runs send their files (uploads, buckets).",
        docs="/docs/backend-admin/uploads#no-shared-storage"),
  Check('quota_mode', 'medium', setting='storage.quota_mode', recommended='enforce',
        why="\"report\" shows who is over their quota, but still takes their files. Set quotas first (Admin → Storage).",
        docs="/docs/backend-admin/storage-quotas"),
  Check('data_roots_required', 'medium', setting='storage.data_roots_required', recommended=True,
        recommended_text="On, with QABOARD_DATA_ROOTS set to the folders of your data",
        why="Off, someone who takes over an admin's session adds a data folder wherever the server's account reads, and "
            "reads it from the web app.",
        docs="/docs/backend-admin/storage#data-folders"),
  Check('proxy_verify_tls', 'medium', setting='web.proxy_verify_tls', recommended=True,
        why="Off, the server doesn't check the certificates of the hosts it calls for images and webhooks: whoever is on "
            "the network between them reads or changes the answers.",
        docs="/docs/backend-admin/settings#new-servers"),

  # ——— The server's environment
  Check('tuning_runner', 'high', env='QABOARD_TUNING_RUNNER', label="Runner of web app batches", probe=_tuning_runner,
        recommended_text="Unset, kubernetes or lsf; or agents, on the projects' own machines",
        why="With local or celery, batches started from the web app run the projects' code in the server's container, "
            "with its account: anyone who can send a project's artifacts or start its batches runs code with what the "
            "server reads.",
        docs="/docs/backend-admin/runners#security"),
  Check('sandbox_html', 'high', env='QABOARD_SANDBOX_HTML', label="Sandboxed HTML reports", probe=_sandbox_html,
        recommended_text="on (unset)",
        why="Off, a run's HTML or SVG report runs its scripts as whoever opens it, admins included.",
        docs="/docs/viewers#html-reports"),
  Check('files_host', 'medium', env='QABOARD_FILES_URL', label="A host for users' files", probe=_files_host,
        recommended_text="Hosts of their own, on another domain",
        why="Users' files are served from this server's address: whoever can send results uploads an HTML page, e.g. a "
            "fake sign-in form, and links to it with your domain. People trust it for the domain, and browsers' "
            "phishing lists can block the whole domain.",
        docs=f"{DOCS}#users-files"),
  Check('https', 'high', env='QABOARD_URL', label="HTTPS", probe=_https,
        recommended_text="https://…",
        why="Over plain HTTP, passwords, sessions and tokens cross the network readable, and session cookies aren't "
            "marked Secure.",
        docs=f"{DOCS}#internet-facing-servers"),
  Check('files_limits', 'medium', env='QABOARD_FILES_*', label="Limits per client on files", probe=_files_limits,
        recommended_text="Requests per second, downloads at once and bytes per second of each download, set for the proxy "
                         "and the backend (e.g. 20, 8 and 2m)",
        why="Off, one client downloads runs' files and images as fast and as often as the server sends them: a loop runs "
            "up the bandwidth bill and slows the server down for everyone. The proxy's limits per client cap that; downloads "
            "that buckets send straight to browsers (storage.bucket_redirect_min_mb) aren't throttled.",
        docs="/docs/backend-admin/deployment#limits-per-client"),
  Check('metrics', 'medium', env='QABOARD_METRICS', label="Metrics for Prometheus", probe=_metrics,
        recommended_text="Off, or with QABOARD_METRICS_TOKEN",
        why="/metrics, on the backend's own port, tells request rates, projects' names and jobs to whoever reaches it.",
        docs="/docs/backend-admin/monitoring#who-can-read-them"),
  Check('yaml_variables', 'low', env='QABOARD_YAML_VARIABLES', label="Variables qaboard.yaml can read", probe=_yaml_variables,
        recommended_text="Unset, or variables without secrets",
        why="Projects' qaboard.yaml read these variables of the server's environment in their paths: whoever writes a "
            "project's qaboard.yaml can read their values back.",
        docs=f"{DOCS}#the-servers-environment"),
  Check('sentry', 'low', env='SENTRY_DSN', label="Sentry", probe=_sentry,
        recommended_text="A traces rate you chose (SENTRY_TRACES_SAMPLE_RATE, 0: errors only), and certificates checked",
        why="Errors and a share of the requests' traces go to Sentry, with URLs, database queries and user names (tokens "
            "and cookies are filtered out).",
        docs="/docs/backend-admin/monitoring#sentry"),
]


# ——— The review ———

def _evaluate_setting(check: Check) -> dict:
  key = check.setting or ''
  definition = settings.DEFINITIONS[key]
  value = settings.setting(key)
  source = settings.source(key)
  not_needed = check.not_needed() if check.not_needed else None
  ok = True if not_needed else (check.ok(value) if check.ok else value == check.recommended)
  # "Apply" saves the recommended value with the settings' endpoint (audited): not over the environment, which wins,
  # nor what another page or only the environment edits, nor secrets
  can_apply = (not ok and check.recommended is not None and source != 'env' and not definition.edited_in and not definition.secret)
  return {
    "kind": "setting",
    "key": key,
    "label": definition.label or key,
    "current": settings.masked(key, value),
    "source": source,
    "env": definition.env,
    "default": settings.masked(key, settings.default(key)),
    "recommended": check.recommended,
    "recommended_text": check.recommended_text,
    "ok": bool(ok),
    "not_needed": not_needed,
    "note": None if ok else (check.note(value) if check.note else None),
    "can_apply": bool(can_apply),
    "edited_in": definition.edited_in,
  }


def _evaluate_environment(check: Check) -> dict:
  probed = check.probe() if check.probe else {}
  is_set = probed.get("set", bool(os.environ.get(check.env or '', '').strip()))
  return {
    "kind": "environment",
    "key": check.env,
    "label": check.label or check.env,
    "current": probed.get("current"),
    "source": 'env' if is_set else 'default',
    "env": check.env,
    "default": None,
    "recommended": None,
    "recommended_text": check.recommended_text,
    "ok": bool(probed.get("ok")),
    "not_needed": probed.get("not_needed"),
    "note": probed.get("note"),
    "can_apply": False,
    "edited_in": None,
  }


def evaluate(check: Check) -> Optional[dict]:
  """What the server has and what is recommended, or None for a check of a setting this server doesn't know"""
  if check.setting is not None and check.setting not in settings.DEFINITIONS:
    return None
  described = {"id": check.id, "severity": check.severity, "why": check.why, "docs": check.docs}
  try:
    evaluated = _evaluate_setting(check) if check.setting is not None else _evaluate_environment(check)
  except Exception as e:
    # one broken check doesn't hide the others
    logger.warning("The security check %s failed: %s: %s", check.id, type(e).__name__, e)
    return {**described, "kind": "setting" if check.setting else "environment", "key": check.setting or check.env,
            "label": check.label or check.setting or check.env, "ok": None, "can_apply": False, "error": type(e).__name__}
  return {**described, **evaluated, "error": None}


def summary(checks: list) -> dict:
  """How many checks differ from the recommendations, by severity"""
  to_review = [c for c in checks if c.get("ok") is False]
  return {
    "total": len(checks),
    "to_review": len(to_review),
    "by_severity": {severity: sum(1 for c in to_review if c["severity"] == severity) for severity in SEVERITIES},
  }


def review(checks=None) -> dict:
  evaluated = [e for e in (evaluate(check) for check in (CHECKS if checks is None else checks)) if e is not None]
  return {"checks": evaluated, "summary": summary(evaluated)}
