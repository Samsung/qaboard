"""
Settings admins change in the web app (Admin → Settings): the environment wins, then the database, then the default.
The admin panel shows, for each setting, where its value comes from and what the other layers say.

- Secret settings (tokens, passwords) are encrypted in the database (backend/encryption.py), and never shown again:
  admins replace or clear them.
- "Records" settings are lists of small objects edited in a form, e.g. the Jenkins servers and their tokens. Their
  secret fields are encrypted one by one, so that admins still see the rest (the hostnames, the users).
- Bootstrap settings (the database, SECRET_KEY, QABOARD_URL, QABOARD_ADMINS, the storage roots...) only come from the
  environment: they're needed before the database is reachable, or they're a security boundary that a stolen admin
  session must not be able to move. SERVER_VARIABLES lists them, so the panel shows them, read-only.

The database values are cached a few seconds per process, so every worker and replica sees changes quickly.
"""
import logging
import os
import re
import json
import time
import uuid
import threading
from typing import Any, Callable, NamedTuple, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


def env_flag(value: str) -> bool:
  """"false", "0", "no", "off" or empty mean False, any other value (e.g. "true", "1") means True."""
  return value.strip().lower() not in ("", "0", "false", "no", "off")


def env_list(value: str) -> list:
  return [v.strip() for v in value.split(',') if v.strip()]


def sandbox_html() -> bool:
  """
  QABOARD_SANDBOX_HTML: the runs' HTML, SVG and XML files can't act as whoever opens them. On by default; "false"
  lets reports with scripts run them in our origin. Read by the proxy too (services/nginx/configure.sh), set it for both.
  """
  return env_flag(os.environ.get('QABOARD_SANDBOX_HTML', '').strip() or 'true')


def login_type() -> str:
  return (os.environ.get('QABOARD_LOGIN_TYPE') or 'LOCAL').upper()


class Records(list):
  """The type of settings that are lists of records, e.g. Jenkins servers: [{"id": ..., "hostname": ..., ...}]"""
Records.__name__ = 'records'


class Field(NamedTuple):
  """A field of the records of a "records" setting"""
  name: str
  label: str
  # str, bool, choice, list (of texts), hostname (URLs are reduced to their hostname), url
  type: str = 'str'
  required: bool = False
  # encrypted, never shown again
  secret: bool = False
  choices: Optional[tuple] = None
  placeholder: Optional[str] = None
  help: Optional[str] = None
  default: Any = None
  # shown, required and kept only when other fields have one of these values, e.g. {"channel": ("telegram",)}
  when: Optional[dict] = None
  # list fields: values to pick from, [{"value", "label", "group"}], or a function returning them
  options: Any = None
  # list fields with options: a regular expression of the other values that can be typed, e.g. "@" for emails
  typed: Optional[str] = None
  # list fields with options: what the web app also searches as people type, e.g. "users"
  search: Optional[str] = None


def field_applies(field: Field, record: dict) -> bool:
  return not field.when or all(record.get(name) in values for name, values in field.when.items())


def describe_field(field: Field) -> dict:
  described = field._asdict()
  if callable(field.options):
    described['options'] = field.options()
  if field.when:
    described['when'] = {name: list(values) for name, values in field.when.items()}
  return described


class Definition(NamedTuple):
  description: str
  # a value, or a function returning it
  default: Any
  # bool, int, str, list, Records
  type: type
  env: Optional[str] = None
  # turns the environment variable's text into the value. Raises ValueError for invalid values.
  parse_env: Optional[Callable[[str], Any]] = None
  choices: Optional[tuple] = None
  nullable: bool = False
  minimum: Optional[int] = None
  maximum: Optional[int] = None
  # encrypted in the database, never shown again
  secret: bool = False
  # for people: "Require signing in"
  label: Optional[str] = None
  # see GROUPS
  group: str = 'security'
  # e.g. days, seconds, GB
  unit: Optional[str] = None
  placeholder: Optional[str] = None
  # explains defaults that depend on something else, e.g. "On with LOCAL sign-in, off with LDAP or SAML"
  default_text: Optional[str] = None
  docs: Optional[str] = None
  # for "records" settings
  fields: tuple = ()
  # the field that identifies a record, unique, e.g. hostname
  record_key: Optional[str] = None
  # what a record is, for people: "Jenkins server"
  record_noun: Optional[str] = None
  # extra checks, raises ValueError with a sentence for people
  check: Optional[Callable[[Any], None]] = None
  # a multi-line text
  multiline: bool = False
  # edited in another admin page, e.g. "Admin → Storage → Data folders": not shown in Admin → Settings
  edited_in: Optional[str] = None


class Group(NamedTuple):
  id: str
  title: str
  icon: str
  description: str
  docs: Optional[str] = None


# a year: more is "forever", 0
MAX_AGENTS_WAIT_MINUTES = 365 * 24 * 60

GROUPS = [
  Group('sign_in', "Sign-in", "log-in", "Who can sign in, who gets an account, and how long sessions last.", "/docs/backend-admin/sign-in"),
  Group('access', "Projects and access", "people", "Who sees projects, and what signed-in users can do on them.", "/docs/backend-admin/project-access"),
  Group('tokens', "API tokens and results", "key", "How `qa`, CI jobs and scripts authenticate, and how long tokens last.", "/docs/backend-admin/user-management#api-tokens"),
  Group('git', "Git hosts", "git-repo", "Where the projects' repositories live: QA-Board clones them, receives their push webhooks, shows their avatars and CI statuses.", "/docs/backend-admin/git-hosts"),
  Group('jenkins', "Jenkins", "build", "The Jenkins servers that QA-Board starts builds on, for projects' integrations.", "/docs/triggering-third-party-tools#trigger-jenkins-builds"),
  Group('email', "Email", "envelope", "How QA-Board sends emails: to users when their batches end, and to admins when scheduled jobs fail.", "/docs/deploy#emails"),
  Group('notifications', "Notifications", "notifications", "Tell admins when things happen: projects created, people signing up or signing in for the first time... by email, Telegram or webhooks.", "/docs/backend-admin/notifications"),
  Group('web_app', "Web app", "application", "What the web app shows users: its name, logo and footer, where they get help, the docs, avatars, install instructions."),
  Group('maintenance', "Maintenance", "wrench", "A banner on every page, e.g. to announce maintenance, and read-only mode while it happens.", "/docs/backend-admin/maintenance"),
  Group('analytics', "Usage analytics", "timeline-line-chart", "What QA-Board records about how people use it (Admin → Usage).", "/docs/backend-admin/usage-analytics"),
  Group('storage', "Storage and performance", "database", "Where exports go, and caches and shortcuts for large projects.", "/docs/backend-admin/storage"),
  Group('smart_search', "Smart search", "search", "Finding inputs by what the images show (an embeddings service, QABOARD_EMBEDDINGS_URL): on or off, and for which projects.", "/docs/backend-admin/smart-search"),
  Group('actions', "Server actions", "play", "What the server does for projects beyond storing and showing their results. Batches started from the web app follow QABOARD_TUNING_RUNNER, under Server.", "/docs/backend-admin/server-actions"),
  Group('security', "Security", "shield", "Encryption of the secrets stored here, cross-origin requests, and the audit log.", "/docs/backend-admin/settings#secrets-and-the-encryption-key"),
  Group('server', "Server", "server", "How this server is deployed. These only come from its environment.", "/docs/deploy#optional-environment-variables"),
]
GROUP_IDS = {g.id for g in GROUPS}


def _json_records(name, to_record):
  """Parses environment variables like JENKINS_AUTH: {"hostname": {...}} => records"""
  def parse(raw):
    try:
      value = json.loads(raw)
    except ValueError as e:
      raise ValueError(f"not valid JSON ({e})")
    if not isinstance(value, dict) or not all(isinstance(v, dict) for v in value.values()):
      raise ValueError('expected {"hostname": {...}, ...}')
    return [to_record(hostname, entry) for hostname, entry in value.items()]
  return parse


def _parse_git_hosts(raw):
  """QABOARD_GIT_HOSTS (JSON, or a JSON/YAML file) => records, with the tokens of `token_env` and `webhook_secret_env`"""
  from .git_hosts import read_hosts_config
  records = []
  for entry in read_hosts_config(raw):
    record = {name: entry.get(name) for name in ('type', 'url', 'name', 'api_url', 'user_avatar_url') if entry.get(name)}
    hostnames = entry.get('hostnames') or []
    record['hostnames'] = [hostnames] if isinstance(hostnames, str) else list(hostnames)
    for secret in ('token', 'webhook_secret'):
      value = entry.get(secret) or (os.environ.get(entry[f'{secret}_env'], '') if entry.get(f'{secret}_env') else '')
      if value:
        record[secret] = value
    records.append(record)
  return records


def _parse_notification_rules(raw):
  """QABOARD_NOTIFICATIONS: a JSON list of rules, e.g. [{"name": "New projects", "events": ["project.create"], "channel": "email", "to": ["admins"]}]"""
  try:
    value = json.loads(raw)
  except ValueError as e:
    raise ValueError(f"QABOARD_NOTIFICATIONS must be a JSON list of rules: {e}")
  if not isinstance(value, list):
    raise ValueError("QABOARD_NOTIFICATIONS must be a JSON list of rules")
  return value


def _default_notification_rules():
  from .notifications.events import DEFAULT_RULES
  return [dict(rule) for rule in DEFAULT_RULES]


def _legacy_webhook_warning():
  from .notifications.events import LEGACY_WEBHOOK_ENV
  if (os.environ.get(LEGACY_WEBHOOK_ENV) or '').strip():
    return (f"Deprecated: access requests are still sent to this webhook. Add a webhook in Notifications (event \"Asked the admins "
            f"for access\"), then remove ${LEGACY_WEBHOOK_ENV} from the server's environment.")
  return None


def _notification_events():
  from .notifications.events import event_options
  return event_options()


def _check_notification_rules(rules):
  from .notifications.events import check_rules
  check_rules(rules)


def _check_url(value, schemes=('http', 'https'), what="a URL"):
  parsed = urlparse(value)
  if parsed.scheme not in schemes or (parsed.scheme in ('http', 'https') and not parsed.netloc):
    raise ValueError(f"must be {what}, e.g. {'https://example.com' if 'https' in schemes else schemes[0] + ':...'}")


def _check_not_local(host: str):
  """
  Hosts the server sends requests to, on behalf of anyone (the image proxy, Jenkins): not itself or the cloud's
  metadata service. Private networks are fine: that's where companies' servers are.
  """
  import ipaddress
  name = host.strip().strip('[]').lower()
  if name in ('localhost', 'localhost.localdomain') or name.endswith('.localhost'):
    raise ValueError(f"can't be {host}: the server would send requests to itself")
  try:
    ip = ipaddress.ip_address(name)
  except ValueError:
    return
  if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
    raise ValueError(f"can't be {host}: the server would send requests to itself or its cloud's metadata service")


def _check_hosts(values):
  for value in values:
    _check_not_local(urlparse(f"//{value}").hostname or value)


def _check_client_metadata_hosts(values):
  for value in values:
    if value != '*' and (not isinstance(value, str) or not re.fullmatch(r'[a-z0-9.-]+(:\d+)?', value.lower()) or '.' not in value):
      raise ValueError(f"{value!r} isn't a host name, e.g. claude.ai, or * for any host on the internet")


def _check_timezone(value):
  import pytz
  try:
    pytz.timezone(value)
  except pytz.UnknownTimeZoneError:
    raise ValueError(f"unknown time zone {value!r}, expected e.g. Europe/Paris or Asia/Jerusalem")


def _check_email(value):
  from email.utils import parseaddr
  address = parseaddr(value)[1]
  if '@' not in address or ' ' in address:
    raise ValueError("must be an email address, e.g. QA-Board <qaboard@example.com>")


def _check_exports_root(value):
  from .storage import check_storage_path, UnsafePathError
  if not value.startswith('/'):
    raise ValueError("must be an absolute path, e.g. /algo/qaboard/exports")
  try:
    check_storage_path(value)
  except UnsafePathError as e:
    raise ValueError(str(e))


def _check_price(value):
  try:
    price = float(value)
  except (TypeError, ValueError):
    raise ValueError("must be a number, e.g. 23 or 4.5")
  if not 0 <= price < 1e9:
    raise ValueError("must be a positive number")


def _check_retention(value):
  from .retention import RetentionError, clean_duration
  try:
    clean_duration(value, '')
  except RetentionError:
    raise ValueError("must be a duration like 1month, 2weeks or 1year, or forever")


def _check_data_folders(value):
  from .data_folders import check_setting
  check_setting(value)


def _email_default_sender():
  import socket
  return f"{app_name()} <qaboard@{setting('email.domain') or socket.getfqdn()}>"


# What the open-source project calls itself. Servers can use another name (web.app_name), e.g. a managed service's.
DEFAULT_APP_NAME = 'QA-Board'
# The links of web.footer: [label](url)
FOOTER_LINK = re.compile(r'\[([^\]\n]+)\]\(([^)\s]+)\)')


def _check_app_name(value):
  if len(value) > 40:
    raise ValueError("must be at most 40 characters")
  if any(c in value for c in '\n\r<>'):
    raise ValueError("must be one line, without < or >")


def _check_footer(value):
  if len(value) > 500:
    raise ValueError("must be at most 500 characters")
  for _, url in FOOTER_LINK.findall(value):
    _check_url(url, ('http', 'https', 'mailto'), "a link to a web page or a mailto: link")


def _check_welcome_title(value):
  if len(value) > 80:
    raise ValueError("must be at most 80 characters")
  if any(c in value for c in '\n\r<>'):
    raise ValueError("must be one line, without < or >")


def _check_welcome_text(value):
  if len(value) > 2000:
    raise ValueError("must be at most 2000 characters")
  for _, url in FOOTER_LINK.findall(value):
    _check_url(url, ('http', 'https', 'mailto'), "a link to a web page or a mailto: link")


def _check_banner_text(value):
  if len(value) > 500:
    raise ValueError("must be at most 500 characters")
  for _, url in FOOTER_LINK.findall(value):
    _check_url(url, ('http', 'https', 'mailto'), "a link to a web page or a mailto: link")


def _check_time(value):
  from .maintenance import parse_time
  parse_time(value)


def _check_read_only_message(value):
  if len(value) > 300:
    raise ValueError("must be at most 300 characters")


PROJECT_ID = re.compile(r'[^\s/][^\s]*')


def _check_export_destinations(values):
  from .export_destinations import CHOICES
  if unknown := [v for v in values if v not in CHOICES]:
    raise ValueError(f"lists destinations among {', '.join(CHOICES)}, not {', '.join(unknown)}")


def _check_project_ids(values):
  if len(values) > 24:
    raise ValueError("must list at most 24 projects")
  for value in values:
    if not isinstance(value, str) or not PROJECT_ID.fullmatch(value) or value.endswith('/'):
      raise ValueError(f"{value!r} isn't a project's id, e.g. acme/examples")


def _check_project_patterns(values):
  if len(values) > 100:
    raise ValueError("must list at most 100 patterns")
  for value in values:
    pattern = value[1:] if isinstance(value, str) and value.startswith('!') else value
    if not isinstance(pattern, str) or not re.fullmatch(r"[A-Za-z0-9_.*/-]{1,200}", pattern):
      raise ValueError(f"{value!r} isn't a project or a pattern, e.g. algo/* or !synthetic/*")


def _parse_showcases(raw):
  """QABOARD_SHOWCASES: a JSON list, e.g. [{"project": "acme/isp", "title": "Compare two denoisers", "link": "/acme/isp/commit/..."}]"""
  try:
    value = json.loads(raw)
  except ValueError as e:
    raise ValueError(f"must be a JSON list of {{project, title, text, link}}: {e}")
  if not isinstance(value, list):
    raise ValueError("must be a JSON list of {project, title, text, link}")
  return value


def _check_showcases(records):
  if len(records) > 60:
    raise ValueError("must list at most 60 views")
  for record in records:
    _check_project_ids([record['project']])
    title, text, link = record['title'], record.get('text') or '', record['link']
    if len(title) > 80 or any(c in title for c in '\n\r<>'):
      raise ValueError(f"{title[:80]!r}: titles are one line of at most 80 characters, without < or >")
    if len(text) > 240:
      raise ValueError(f"{title!r}: its text must be at most 240 characters")
    # a page of this server: links work on any of its hostnames, and never leave it
    if not link.startswith('/') or link.startswith('//') or '\\' in link or any(c.isspace() for c in link) or len(link) > 2000:
      raise ValueError(f"{title!r}: its link must be a path on this server, e.g. /acme/isp/commit/<sha>?selected_views=visualizations")


# The open-source project's footer, on servers that use its name
CREDITS = "Made with ❤️ at Samsung · [Apache License 2.0](https://github.com/Samsung/qaboard/blob/master/LICENSE)"


LOGO_DATA = re.compile(r'data:image/(png|jpeg|gif|webp|svg\+xml|x-icon|vnd\.microsoft\.icon);base64,[A-Za-z0-9+/=]+')


def _check_logo(value):
  if value.startswith('data:'):
    if len(value) > 200_000:
      raise ValueError("is too big: use an image under 150 KB, or a URL")
    if not LOGO_DATA.fullmatch(value):
      raise ValueError("must be a data:image/...;base64, URL of a PNG, SVG, JPEG, GIF, WebP or ICO image")
  elif value.startswith('/'):
    if value.startswith('//') or any(c.isspace() for c in value):
      raise ValueError("must be a path on this server, e.g. /s/branding/logo.png")
  else:
    _check_url(value, ('https', 'http'), "a URL, a path on this server or a data:image/ URL")


def _check_integer_ids(value):
  from .integer_ids import check_backfilled
  check_backfilled(value)


def app_name() -> str:
  """What users see this server called: in the web app, its emails and the tab titles"""
  return setting('web.app_name') or DEFAULT_APP_NAME


def _default_footer():
  """Servers with another name don't speak for the open-source project"""
  return CREDITS if app_name() == DEFAULT_APP_NAME else None


DEFINITIONS = {
  # ---- Sign-in
  'auth.require_sign_in': Definition(
    "Anonymous users can't see anything: the API answers 401 except for signing in, and for ingest unless ingest.auth is \"token\".",
    False, bool, env='QABOARD_LOGIN_REQUIRED', parse_env=env_flag,
    label="Require signing in", group='sign_in', docs="/docs/backend-admin/user-management#blocking-anonymous-users",
  ),
  'auth.access_policy': Definition(
    "Who gets an account when they first sign in: \"open\" (everyone a sign-in method accepts), \"domains\" (emails in auth.allowed_email_domains, the others wait for an admin), \"approval\" (everyone waits for an admin).",
    'open', str, env='QABOARD_ACCESS_POLICY', choices=('open', 'domains', 'approval'),
    label="Who gets an account", group='sign_in', docs="/docs/backend-admin/sign-in#decide-who-gets-an-account",
  ),
  'auth.allowed_email_domains': Definition(
    "With auth.access_policy \"domains\": the email domains whose users get an account right away, e.g. example.com.",
    [], list, env='QABOARD_ALLOWED_EMAIL_DOMAINS', parse_env=env_list,
    label="Email domains accepted right away", group='sign_in', placeholder="example.com",
  ),
  'auth.local_signup': Definition(
    "Anyone can create a local account with a password. Off by default with LDAP or SAML: local accounts could take the names of directory users.",
    lambda: login_type() == 'LOCAL', bool, env='QABOARD_DISABLE_SIGNUP', parse_env=lambda v: not env_flag(v),
    label="Local sign-up", group='sign_in',
    default_text="On when QABOARD_LOGIN_TYPE is LOCAL, off with LDAP or SAML.",
  ),
  'auth.signup_verify_email': Definition(
    "Local sign-up asks for an email and sends a link to confirm it: the account can't sign in before. Confirmed emails count like a directory's: for auth.access_policy \"domains\", QABOARD_ADMINS and groups. Needs an SMTP server.",
    lambda: bool(setting('email.smtp_host') and os.environ.get('QABOARD_URL')), bool, env='QABOARD_SIGNUP_VERIFY_EMAIL', parse_env=env_flag,
    label="Confirm the emails of sign-ups", group='sign_in', docs="/docs/backend-admin/sign-in#local-sign-up",
    default_text="On when an SMTP server is set (Email) and QABOARD_URL too: links in emails need it.",
  ),
  'auth.password_reset': Definition(
    "\"Forgot your password?\" on the sign-in page: local accounts get a link by email to choose a new password, that works once, for 1 hour. Needs an SMTP server and QABOARD_URL; without them, the sign-in page tells people to ask an admin.",
    lambda: bool(setting('email.smtp_host') and os.environ.get('QABOARD_URL')) and login_type() == 'LOCAL', bool,
    env='QABOARD_PASSWORD_RESET', parse_env=env_flag,
    label="Forgotten passwords reset by email", group='sign_in', docs="/docs/backend-admin/sign-in#forgotten-passwords",
    default_text="On when QABOARD_LOGIN_TYPE is LOCAL, an SMTP server is set (Email) and QABOARD_URL too: links in emails need it.",
  ),
  'auth.captcha': Definition(
    "A captcha on the sign-up form: \"off\", \"turnstile\" (Cloudflare), \"hcaptcha\" or \"recaptcha\" (Google's v2 checkbox). Needs the site's keys below, from the provider.",
    'off', str, env='QABOARD_CAPTCHA', choices=('off', 'turnstile', 'hcaptcha', 'recaptcha'),
    label="Captcha on sign-up", group='sign_in', docs="/docs/backend-admin/sign-in#local-sign-up",
  ),
  'auth.captcha_site_key': Definition(
    "The captcha's site key (public: the sign-up page shows it).",
    None, str, env='QABOARD_CAPTCHA_SITE_KEY', nullable=True,
    label="Captcha site key", group='sign_in',
  ),
  'auth.captcha_secret_key': Definition(
    "The captcha's secret key, that QA-Board checks the answers with.",
    None, str, env='QABOARD_CAPTCHA_SECRET_KEY', nullable=True, secret=True,
    label="Captcha secret key", group='sign_in',
  ),
  'auth.signups_per_day': Definition(
    "The most new accounts per day (UTC) that get in without an admin, from local sign-up and first sign-ins with any sign-in method. Beyond, new accounts wait for an admin's approval, as with auth.access_policy \"approval\", and the admins get one notification a day about them. Past twice this many new accounts, local sign-up and public sign-in methods (GitHub, Google...) create none until the next day. Accounts admins create aren't counted. 0: no limit.",
    0, int, env='QABOARD_SIGNUPS_PER_DAY', minimum=0, label="New accounts per day", group='sign_in', unit='accounts',
    docs="/docs/backend-admin/sign-in#limit-sign-ups",
  ),
  'auth.signups_per_address_per_day': Definition(
    "The most local sign-ups, and first sign-ins with public sign-in methods (GitHub, Google...), per client address and day (UTC). More are refused until the next day. Behind a proxy that adds X-Forwarded-For, set QABOARD_TRUSTED_PROXY_HOPS, or every sign-up shares the proxy's address. 0: no limit.",
    0, int, env='QABOARD_SIGNUPS_PER_ADDRESS_PER_DAY', minimum=0, label="Sign-ups per address and day", group='sign_in', unit='accounts',
    docs="/docs/backend-admin/sign-in#limit-sign-ups",
  ),
  'auth.blocked_email_domains': Definition(
    "Emails at these domains, or their subdomains, can't sign up nor get an account from a sign-in method, e.g. disposable email services. Existing accounts aren't affected.",
    [], list, env='QABOARD_BLOCKED_EMAIL_DOMAINS', parse_env=env_list,
    label="Blocked email domains", group='sign_in', placeholder="example.net",
    docs="/docs/backend-admin/sign-in#limit-sign-ups",
  ),
  'auth.provider_order': Definition(
    "The order of the sign-in methods on the sign-in page, by id (e.g. sso, keycloak, ldap, local). Admin → Sign-in sets it with its arrows. Methods not listed come after, in their default order.",
    [], list, env='QABOARD_SIGN_IN_ORDER', parse_env=env_list,
    label="Order of the sign-in methods", group='sign_in', placeholder="sso", docs="/docs/backend-admin/sign-in",
  ),
  'auth.sso_auto_redirect': Definition(
    "When signing in is required and there is a single single sign-on method, the sign-in page goes straight to it. /login?local=1 still shows the password form.",
    False, bool, env='QABOARD_SSO_AUTO_REDIRECT', parse_env=env_flag,
    label="Go straight to single sign-on", group='sign_in',
  ),
  'auth.login_hint': Definition(
    "Shown in the sign-in dialog to users whose user name or password is wrong, e.g. \"Use your Windows credentials.\"",
    None, str, env='QABOARD_LOGIN_HINT', nullable=True,
    label="Sign-in hint", group='sign_in', placeholder="Use your Windows credentials.",
  ),
  'sessions.idle_days': Definition(
    "Browser sessions end after this many days without activity.",
    30, int, minimum=1, label="Idle sessions end after", group='sign_in', unit='days',
  ),
  'sessions.max_days': Definition(
    "Browser sessions end after this many days, active or not: users sign in again.",
    180, int, minimum=1, maximum=365, label="Sessions end after", group='sign_in', unit='days',
  ),

  # ---- Projects and access
  'projects.default_visibility': Definition(
    "Who can see the projects whose owners didn't choose: \"public\" (anyone who can open QA-Board), \"internal\" (signed-in users), \"private\" (only their members).",
    'public', str, env='QABOARD_DEFAULT_VISIBILITY', choices=('public', 'internal', 'private'),
    label="Default project visibility", group='access',
  ),
  'projects.signed_in_role': Definition(
    "The role of signed-in users on public and internal projects: \"developer\" (they can send results and act on runs, as before project roles) or \"viewer\". Members of a project, and private projects, follow their grants.",
    'developer', str, env='QABOARD_SIGNED_IN_ROLE', choices=('viewer', 'developer'),
    label="Role of signed-in users", group='access',
  ),
  'projects.configuration_from': Definition(
    "Whose results update a project's configuration (integrations, reference branch, metrics...) when they come from its reference branch: \"anyone\" who can send it results, or \"verified\": its owners, service accounts, and CI jobs that sign in with their ID token. With \"verified\", a CI that sends results with people's own tokens doesn't update it: qa warns in the job's logs. Commits always keep their own qaboard.yaml.",
    'anyone', str, env='QABOARD_CONFIGURATION_FROM', choices=('anyone', 'verified'),
    label="Who updates projects' configuration", group='access', docs="/docs/backend-admin/project-access#who-updates-configurations",
    default_text="\"anyone\", but the setup of new servers chooses \"verified\"",
  ),
  'projects.create': Definition(
    "Who creates new projects, explicitly or with their first results: \"anywhere\" (anyone who can send results, in any namespace: as before namespaces), \"namespace-members\" (developers and owners of the namespace, e.g. `camera-algo` for camera-algo/isp, or its owner for a personal namespace), \"admins\". Existing projects aren't affected.",
    'anywhere', str, env='QABOARD_PROJECTS_CREATE', choices=('anywhere', 'namespace-members', 'admins'),
    label="Who creates projects", group='access', docs="/docs/backend-admin/project-access#who-creates-projects",
    default_text="\"anywhere\": what servers did before. New servers' setup page chooses \"namespace-members\".",
  ),
  'namespaces.create': Definition(
    "Who claims new top-level names (namespaces, the first part of project ids): \"anyone\" signed in (they become its owner), or \"admins\". Signed-in users always have their own namespace, named like their user name.",
    'anyone', str, env='QABOARD_NAMESPACES_CREATE', choices=('anyone', 'admins'),
    label="Who claims new namespaces", group='access', docs="/docs/backend-admin/project-access#who-creates-projects",
  ),
  'namespaces.reserved': Definition(
    "Names only admins give to namespaces, and nobody gets as a user name by signing up or with a public sign-in method (GitHub, Google...), any case: e.g. your organizations' names, before you open sign-in. Names like admin, root, support or security are always reserved. Existing namespaces and accounts aren't affected.",
    [], list, env='QABOARD_RESERVED_NAMES', parse_env=env_list,
    label="Reserved names", group='access', placeholder="acme", docs="/docs/backend-admin/project-access#reserved-names",
  ),
  'projects.hide_from_outsiders': Definition(
    "People who can't see a project don't learn whether it exists, nor who owns it: refusals are the same for projects that exist and those that don't, and don't name their owners (access requests still reach them); creating a project in a namespace one isn't a member of doesn't say whether it exists. Turn it on when users from different organizations share the server. Off: refusals name the owners to ask.",
    False, bool, env='QABOARD_HIDE_FROM_OUTSIDERS', parse_env=env_flag,
    label="Hide projects from outsiders", group='access', docs="/docs/backend-admin/project-access#servers-shared-by-several-organizations",
    default_text="Off, but the setup of new servers turns it on",
  ),
  'users.directory': Definition(
    "Whom signed-in users find in the member pickers (users and groups): \"everyone\", or \"shared\": the people and groups who share a project, namespace or group with them, and anyone else only by their exact user name, verified email or group name. Admins find everyone.",
    'everyone', str, env='QABOARD_USERS_DIRECTORY', choices=('everyone', 'shared'),
    label="Who users find in the directory", group='access', docs="/docs/backend-admin/project-access#servers-shared-by-several-organizations",
    default_text="\"everyone\", but the setup of new servers chooses \"shared\"",
  ),
  'api.hide_integer_ids': Definition(
    "Answers, links, emails and exports name runs, batches, users, milestones... by their public id only, never by the integer id that tells how many the server has and how fast they grow. Requests still take both. Older qa can't read such answers: qa 1.2.0 and older fail on them: upgrade it everywhere first. Rows from before public ids need the public_ids job first (Admin → Jobs). Turn it on when users from different organizations share the server.",
    False, bool, env='QABOARD_HIDE_INTEGER_IDS', parse_env=env_flag,
    label="Hide integer ids", group='access', docs="/docs/backend-admin/project-access#servers-shared-by-several-organizations",
    check=lambda value: _check_integer_ids(value),
  ),
  'storage.others_visible_to': Definition(
    "Who sees other people's storage usage (Storage usage > Everyone's, Users): \"members\" (the project's developers and owners, from a grant, a group or qaboard.yaml: not every signed-in user) or \"signed_in\" (everyone who can see the project). Admins see everything.",
    'members', str, env='QABOARD_STORAGE_OTHERS_VISIBLE_TO', choices=('members', 'signed_in'),
    label="Who sees others' storage usage", group='access',
  ),

  # ---- API tokens and results
  'ingest.auth': Definition(
    "How runs, batches and commits sent by `qa` are authenticated: \"off\" accepts anonymous results (they're marked unverified), \"warn\" also warns the senders, \"token\" requires a token with the ingest scope (the default).",
    'token', str, env='QABOARD_INGEST_AUTH', choices=('off', 'warn', 'token'),
    label="Authenticate results sent by qa", group='tokens', docs="/docs/backend-admin/user-management#results-sent-by-qa",
  ),
  'limits.requests_per_minute': Definition(
    "The most API requests a person sends per minute, with all their tokens and sessions (anonymous clients: per address). More are answered 429 with when to try again: qa and the web app wait. Admins aren't limited, nor the files nginx serves. A page of the web app is tens of requests, a batch's runs send several each per minute: start from 1000. 0: no limit.",
    0, int, env='QABOARD_LIMIT_REQUESTS_PER_MINUTE', minimum=0, label="Requests per person and minute", group='access', unit='requests',
    docs="/docs/backend-admin/project-access#limits",
  ),
  'limits.runs_per_day': Definition(
    "The most new runs a project creates per day (UTC). More are refused until the next day; runs that exist are still updated. 0: no limit.",
    0, int, env='QABOARD_LIMIT_RUNS_PER_DAY', minimum=0, label="New runs per project and day", group='access', unit='runs',
    docs="/docs/backend-admin/project-access#limits",
  ),
  'limits.runs_per_person_month': Definition(
    "The most new runs a person creates per month (UTC), all projects together, counted by the account that sends them. A project's service account counts for who created it. More are refused until the 1st of the next month; runs that exist are still updated. Admins aren't limited, and set another number for one person in Admin → Users. 0: no limit.",
    0, int, env='QABOARD_LIMIT_RUNS_PER_PERSON_MONTH', minimum=0, label="New runs per person and month", group='access', unit='runs',
    docs="/docs/backend-admin/project-access#limits",
  ),
  'limits.runs_per_day_total': Definition(
    "The most new runs the whole server takes per day (UTC), all projects together: a circuit breaker. More are refused until the next day; runs that exist are still updated. Admins' runs aren't refused. 0: no limit.",
    0, int, env='QABOARD_LIMIT_RUNS_PER_DAY_TOTAL', minimum=0, label="New runs per day, all projects", group='access', unit='runs',
    docs="/docs/backend-admin/project-access#limits",
  ),
  'limits.projects_per_namespace': Definition(
    "The most projects a namespace has, sub-projects included: beyond, only admins create projects in it. 0: no limit.",
    0, int, env='QABOARD_LIMIT_PROJECTS_PER_NAMESPACE', minimum=0, label="Projects per namespace", group='access', unit='projects',
    docs="/docs/backend-admin/project-access#limits",
  ),
  'inputs.shared_by': Definition(
    "Who shares an input (a file runs use), its metadata and the list of its runs: \"server\", every project that names the same path (the default: one storage that everyone shares); \"namespace\", the projects of a namespace only, for servers whose namespaces belong to different organizations. Inputs in a repository are then their repository's. With \"namespace\", results always need a token. Choose when you set up a server: it can't change once the server has inputs.",
    'server', str, env='QABOARD_INPUTS_SHARED_BY', choices=('server', 'namespace'),
    label="Inputs are shared by", group='access', docs="/docs/backend-admin/project-access#who-shares-inputs",
  ),
  'inputs.previews': Definition(
    "Runs send a small preview of their input when the server doesn't read its file (inputs in the repository, or in a storage the server doesn't mount), and the Inputs page shows it. Each project sees the previews its own runs sent. Kept with the thumbnails, under their size limit.",
    True, bool, env='QABOARD_INPUT_PREVIEWS', parse_env=env_flag,
    label="Runs send previews of inputs the server doesn't read", group='storage', docs="/docs/backend-admin/thumbnails#previews-sent-by-runs",
  ),
  'tokens.default_lifetime_days': Definition(
    "The default lifetime of the tokens users create in the web app.",
    90, int, minimum=1, label="Default token lifetime", group='tokens', unit='days',
  ),
  'tokens.max_lifetime_days': Definition(
    "The longest lifetime users may choose for their tokens: tokens without an expiry date can't be created.",
    365, int, minimum=1, label="Longest token lifetime", group='tokens', unit='days',
  ),
  'tokens.cli_idle_expiry_days': Definition(
    "Tokens created by `qa auth login` expire after this many days without being used.",
    180, int, minimum=1, label="Unused CLI tokens expire after", group='tokens', unit='days',
  ),
  'tokens.cli_admin_lifetime_hours': Definition(
    "Tokens created by `qa auth login --scope admin` (for scripts and coding agents that set up the server) expire this many hours after they're created.",
    24, int, minimum=1, maximum=720, label="CLI admin tokens last", group='tokens', unit='hours',
  ),
  'tokens.ci_lifetime_minutes': Definition(
    "How long the tokens that CI jobs get without a stored secret (trusted CI jobs of service accounts) work.",
    360, int, minimum=5, maximum=1440, label="CI jobs' tokens last", group='tokens', unit='minutes',
  ),
  'oauth.refresh_idle_expiry_days': Definition(
    "The apps users allow (MCP clients like Open WebUI) must ask again after this many days without getting a token: users then allow them again.",
    90, int, minimum=1, label="Unused connected apps expire after", group='tokens', unit='days',
    docs="/docs/backend-admin/mcp-clients",
  ),
  'oauth.client_metadata_hosts': Definition(
    "Apps that identify themselves by a URL on these hosts connect to QA-Board's MCP server without being registered: users give them QA-Board's MCP URL, then allow them. claude.ai: Claude (web, Desktop, mobile) and Claude Code; chatgpt.com: ChatGPT; vscode.dev: VS Code. * allows any host on the internet. Empty: only the apps registered in Admin → Connected apps.",
    ['claude.ai', 'chatgpt.com', 'vscode.dev'], list, env='QABOARD_OAUTH_CLIENT_METADATA_HOSTS', parse_env=env_list,
    label="Apps that connect without registration, from", group='tokens', placeholder="claude.ai", check=_check_client_metadata_hosts,
    docs="/docs/backend-admin/mcp-clients#apps-known-by-their-url",
  ),

  # ---- Git hosts
  'git.hosts': Definition(
    "The git hosts of your projects, with their tokens (to clone private repositories and call their API) and the secrets their webhooks send. github.com is always known. GITLAB_HOST, GITLAB_ACCESS_TOKEN, GITHUB_ACCESS_TOKEN and QABOARD_WEBHOOK_SECRET, if set, still apply on top.",
    [], Records, env='QABOARD_GIT_HOSTS', parse_env=_parse_git_hosts,
    label="Git hosts", group='git', docs="/docs/backend-admin/git-hosts", record_key='url', record_noun="git host",
    default_text="gitlab.com and github.com, without tokens (or GITLAB_HOST).",
    fields=(
      Field('type', "Type", 'choice', required=True, choices=('gitlab', 'github', 'gitea', 'forgejo', 'bitbucket', 'generic'), default='gitlab'),
      Field('url', "URL", 'url', required=True, placeholder="https://gitlab.example.com"),
      Field('name', "Name", placeholder="Shown to users, by default the hostname"),
      Field('token', "Access token", secret=True, help="To clone private repositories and call the API. user:password for hosts that need a user name, e.g. Bitbucket app passwords."),
      Field('webhook_secret', "Webhook secret", secret=True, help="The secret its push webhooks send. Empty: the shared webhook secret below."),
      Field('api_url', "API URL", 'url', placeholder="If it's not the usual one, e.g. https://api.github.com"),
      Field('hostnames', "Other hostnames", 'list', placeholder="git-alias, ssh.gitlab.example.com", help="Other names of the host, to recognize repository URLs, e.g. an ssh alias."),
      Field('user_avatar_url', "Users' avatars", placeholder="{url}/{username}.png", help="With {url} and {username}. For GitLab, only for users who didn't upload one."),
    ),
  ),
  'git.webhook_secret': Definition(
    "The secret push webhooks must send (GitLab's \"Secret token\", GitHub's \"Secret\"...), for git hosts without their own. Without it, anyone who can reach the server can send fake push events.",
    None, str, env='QABOARD_WEBHOOK_SECRET', nullable=True, secret=True,
    label="Webhook secret", group='git', docs="/docs/backend-admin/git-hosts",
  ),
  'git.clones': Definition(
    "The server clones the repositories projects are named after, with the git hosts' tokens, and fetches them on pushes: to read qaboard.yaml on the reference branch, the commits of tags in links, the commits that project.milestones protect from cleanups, and to restore artifacts from the source code. Off: it never reaches git hosts for repositories, and relies on what qa sends with results.",
    False, bool, env='QABOARD_GIT_CLONES', parse_env=env_flag,
    label="Clone repositories", group='git', docs="/docs/backend-admin/git-hosts#clones",
  ),
  'git.gitlab_web_logins': Definition(
    "Accounts QA-Board signs in to GitLab's web pages with, to show users the images of private repositories (projects' avatars and badges): GitLab's API can't serve them.",
    [], Records, env='GITLAB_AUTH', record_key='hostname',
    parse_env=_json_records('GITLAB_AUTH', lambda hostname, e: {"hostname": hostname, "user": e.get('user'), "password": e.get('password'), "type": e.get('type', 'user'), "http": bool(e.get('http'))}),
    label="GitLab accounts for images", group='git', record_noun="GitLab account",
    fields=(
      Field('hostname', "Hostname", 'hostname', required=True, placeholder="gitlab.example.com"),
      Field('user', "User", required=True),
      Field('password', "Password", secret=True, required=True),
      Field('type', "Account type", 'choice', choices=('user', 'ldap_user'), default='user', help="ldap_user for LDAP accounts."),
      Field('http', "Over plain HTTP", 'bool', default=False),
    ),
  ),

  # ---- Jenkins
  'jenkins.servers': Definition(
    "The Jenkins servers QA-Board starts builds on and reads their statuses from, with a user's API token. QA-Board only sends these credentials to these hosts.",
    [], Records, env='JENKINS_AUTH', record_key='hostname',
    parse_env=_json_records('JENKINS_AUTH', lambda hostname, e: {"hostname": hostname, "user": e.get('user'), "token": e.get('token'), "crumb": e.get('crumb')}),
    label="Jenkins servers", group='jenkins', docs="/docs/triggering-third-party-tools#trigger-jenkins-builds", record_noun="Jenkins server",
    fields=(
      Field('hostname', "Hostname", 'hostname', required=True, placeholder="jenkins.example.com", help="As in the jobs' build_url. You can paste a URL."),
      Field('user', "User", required=True),
      Field('token', "API token", secret=True, required=True, help="The user's API token (Jenkins → the user → Security → API Token)."),
      Field('crumb', "Crumb", secret=True, help="Only for Jenkins servers that require a CSRF crumb with API tokens."),
    ),
  ),
  'jenkins.build_token': Definition(
    "The authentication token of \"Trigger builds remotely\", sent to the jobs whose integration has no `token`. Older versions sent \"qaboard\": set it to that if your jobs expect it.",
    None, str, env='JENKINS_BUILD_TOKEN', nullable=True, secret=True,
    label="Remote build token", group='jenkins',
  ),
  'jenkins.anonymous_jobs': Definition(
    "Jenkins jobs that callers without a token can start even if no project's qaboard.yaml lists them: a job matches when its path (/job/...) contains one of these texts (case-sensitive), \"*\" matches all. A way out while scripts move to tokens: they get a warning. Ignored when ingest.auth is \"token\".",
    [], list, env='QABOARD_JENKINS_ANONYMOUS_JOBS', parse_env=env_list,
    label="Jobs anyone can start", group='jenkins', docs="/docs/backend-admin/user-management#jenkins-jobs-started-without-a-token",
  ),

  # ---- Server actions (backend/server_actions.py)
  'actions.restore_artifacts': Definition(
    "When a commit's artifacts are missing, the server brings them back from the source code: it checks the commit out and runs qa save-artifacts. Off: users send them again with qa save-artifacts, or projects set recreate_artifacts in their qaboard.yaml.",
    True, bool, env='QABOARD_ACTIONS_RESTORE_ARTIFACTS', parse_env=env_flag,
    label="Restore artifacts from the source code", group='actions', docs="/docs/backend-admin/server-actions",
  ),
  'actions.ci_jobs': Definition(
    "The server starts CI jobs for users with its own credentials: GitLab jobs, GitHub workflows and Jenkins builds, from the projects' integrations, recreate_artifacts and qa's Jenkins runner. Off: it still shows their statuses.",
    True, bool, env='QABOARD_ACTIONS_CI_JOBS', parse_env=env_flag,
    label="Start CI jobs", group='actions', docs="/docs/backend-admin/server-actions",
  ),
  'actions.webhooks': Definition(
    "The server sends the HTTP requests of the projects' qaboard.yaml: webhook integrations, their link checks, and recreate_artifacts with a webhook. They only go to the hosts of the project's integrations, git hosts and web.proxy_hosts.",
    True, bool, env='QABOARD_ACTIONS_WEBHOOKS', parse_env=env_flag,
    label="Send projects' webhooks", group='actions', docs="/docs/backend-admin/server-actions",
  ),
  'actions.webhooks_private_networks': Definition(
    "Projects' webhooks reach private networks: hosts on the server's own network, private addresses and loopback. Off: only addresses on the internet, except the hosts admins configured (web.proxy_hosts, git hosts, Jenkins servers, QA-Board's URL). Link-local addresses, e.g. cloud metadata services, are never reached. New servers save it off.",
    True, bool, env='QABOARD_WEBHOOKS_PRIVATE_NETWORKS', parse_env=env_flag,
    label="Webhooks reach private networks", group='actions', docs="/docs/backend-admin/server-actions#private-networks",
  ),
  'agents.wait_minutes': Definition(
    "How long a batch waits when none of the project's agents (qa agent run) is there to take it, in minutes: then it expires, and who started it gets an email. Behind a busy agent, batches wait as long as needed. A project's owners set another value on its Access page. 0: batches wait until an agent comes.",
    15, int, env='QABOARD_AGENTS_WAIT_MINUTES', minimum=0, maximum=MAX_AGENTS_WAIT_MINUTES,
    label="Batches wait for an agent", group='actions', unit='minutes', docs="/docs/backend-admin/agents#wait",
  ),
  'actions.ssh_sessions': Definition(
    "Signed-in users start tasks on the Celery workers that wait for an SSH connection (WebCDE sessions).",
    True, bool, env='QABOARD_ACTIONS_SSH_SESSIONS', parse_env=env_flag,
    label="Start SSH sessions on Celery workers", group='actions', docs="/docs/backend-admin/server-actions",
  ),

  # ---- Email
  'email.smtp_host': Definition(
    "The SMTP server QA-Board sends emails with. Without it, no emails are sent, and users can't ask for them.",
    None, str, env='QABOARD_SMTP_HOST', nullable=True,
    label="SMTP server", group='email', placeholder="smtp.example.com",
  ),
  'email.smtp_security': Definition(
    "How the connection to the SMTP server is secured: \"none\", \"starttls\" or \"ssl\".",
    'none', str, env='QABOARD_SMTP_SECURITY', choices=('none', 'starttls', 'ssl'),
    label="Connection security", group='email',
  ),
  'email.smtp_port': Definition(
    "The SMTP server's port.",
    None, int, env='QABOARD_SMTP_PORT', nullable=True, minimum=1, maximum=65535,
    label="SMTP port", group='email', default_text="25, or 587 with starttls, 465 with ssl.",
  ),
  'email.smtp_user': Definition(
    "If the SMTP server needs a login.",
    None, str, env='QABOARD_SMTP_USER', nullable=True, label="SMTP user", group='email',
  ),
  'email.smtp_password': Definition(
    "The SMTP user's password.",
    None, str, env='QABOARD_SMTP_PASSWORD', nullable=True, secret=True, label="SMTP password", group='email',
  ),
  'email.smtp_timeout': Definition(
    "How long QA-Board waits for the SMTP server.",
    15, int, env='QABOARD_SMTP_TIMEOUT', minimum=1, maximum=300, label="SMTP timeout", group='email', unit='seconds',
  ),
  'email.from': Definition(
    "The sender of the emails.",
    _email_default_sender, str, env='QABOARD_EMAIL_FROM', label="Sender", group='email',
    placeholder="QA-Board <qaboard-noreply@example.com>", check=_check_email,
    default_text="QA-Board <qaboard@…>, at the email domain below, else at the server's hostname.",
  ),
  'email.reply_to': Definition(
    "Where replies go, e.g. the team that supports QA-Board.",
    None, str, env='QABOARD_EMAIL_REPLY_TO', nullable=True, label="Reply-to", group='email',
    placeholder="qaboard-support@example.com", check=_check_email,
  ),
  'email.domain': Definition(
    "Users whose account has no email address get emails at <user name>@<this domain>, e.g. example.com with LDAP user names.",
    None, str, env='QABOARD_EMAIL_DOMAIN', nullable=True, parse_env=lambda v: v.strip().lstrip('@') or None,
    label="Email domain of users", group='email', placeholder="example.com",
  ),
  'email.timezone': Definition(
    "The time zone of the times in emails.",
    'UTC', str, env='QABOARD_EMAIL_TIMEZONE', label="Time zone", group='email', placeholder="Asia/Jerusalem", check=_check_timezone,
  ),
  'jobs.failure_emails': Definition(
    "Email when a scheduled job (Admin > Storage > Schedules) fails or ends with errors. Requires an SMTP server.",
    True, bool, env='QABOARD_JOBS_FAILURE_EMAILS', parse_env=env_flag,
    label="Email when scheduled jobs fail", group='email',
  ),
  'jobs.failure_email_to': Definition(
    "Who gets the emails about scheduled jobs that went wrong: user names or emails. Empty: the admins.",
    [], list, env='QABOARD_JOBS_FAILURE_EMAIL_TO', parse_env=env_list,
    label="Who gets them", group='email', default_text="The admins.",
  ),

  # ---- Notifications (backend/notifications/events.py)
  'notifications.rules': Definition(
    "Who is told when which events happen. Events are the audit log's actions (project.create, auth.signup, user.create...) and auth.first_login; patterns like auth.* pick several.",
    _default_notification_rules, Records, env='QABOARD_NOTIFICATIONS', parse_env=_parse_notification_rules,
    default_text="Requests for the admins (access, more storage) and feedback from the web app: emailed to the admins.",
    label="Notifications", group='notifications', docs="/docs/backend-admin/notifications", record_key='name', record_noun="notification",
    check=_check_notification_rules,
    fields=(
      Field('name', "Name", required=True, placeholder="New projects"),
      Field('events', "Events", 'list', required=True, options=_notification_events, typed=r'\*',
            help="Pick events, or type patterns: * matches anything, e.g. project.*"),
      Field('channel', "Send by", 'choice', required=True, choices=('email', 'telegram', 'webhook'), default='email'),
      Field('emails', "To", 'list', required=True, when={'channel': ('email',)}, placeholder="Admins, users or emails…",
            options=({"value": 'admins', "label": "All admins", "group": "Groups"},), typed='@', search='users',
            help="All the admins, users (found by name), or any email address."),
      Field('chat_ids', "Chat ids", 'list', required=True, when={'channel': ('telegram',)}, placeholder="-1001234567890",
            help="Of the users or groups the bot writes to: groups' ids start with -100. Add the bot to the group first."),
      Field('bot_token', "Bot token", secret=True, required=True, when={'channel': ('telegram',)}, help="From @BotFather."),
      Field('url', "URL", 'url', required=True, secret=True, when={'channel': ('webhook',)}, placeholder="https://hooks.slack.com/services/…",
            help="POSTed {text, event, label, audit}: Slack, Mattermost and Teams' incoming webhooks show the text."),
      Field('bearer_token', "Bearer token", secret=True, when={'channel': ('webhook',)}, help="Sent as Authorization: Bearer <token>, if set."),
      Field('enabled', "Enabled", 'bool', default=True),
    ),
  ),

  # ---- Web app
  'web.app_name': Definition(
    "What users see this server called: the navigation bar, the tabs' titles, the sign-in page and the emails. The docs still say QA-Board.",
    DEFAULT_APP_NAME, str, env='QABOARD_APP_NAME', label="Name", group='web_app', placeholder="QA Marks", check=_check_app_name,
    docs="/docs/backend-admin/branding",
  ),
  'web.logo_url': Definition(
    "A square image shown before the name in the navigation bar, and as the browsers' tab icon: a URL, a path on this server, or a data:image/...;base64, URL. The tabs' status dots need it from this server, a data: URL, or a host that allows CORS.",
    None, str, env='QABOARD_LOGO_URL', nullable=True, label="Logo", group='web_app', check=_check_logo,
    placeholder="https://example.com/logo.png", default_text="QA-Board's icon, and no logo in the navigation bar.",
    docs="/docs/backend-admin/branding",
  ),
  'web.footer': Definition(
    "The line at the bottom of every page, e.g. \"© Acme · [Terms](https://acme.com/terms)\". Links are written [label](https://...).",
    _default_footer, str, env='QABOARD_FOOTER', nullable=True, label="Footer", group='web_app', check=_check_footer,
    placeholder="© Acme · [Terms](https://example.com/terms) · [Privacy](https://example.com/privacy)",
    default_text="With the name QA-Board: \"Made with ❤️ at Samsung · Apache License 2.0\". With another name: nothing.",
    docs="/docs/backend-admin/branding",
  ),
  'web.welcome_title': Definition(
    "The title of the welcome that signed-out visitors see on the first page, above the projects, e.g. \"QA-Board at Acme\". Without a title or a text, there's no welcome.",
    None, str, env='QABOARD_WELCOME_TITLE', nullable=True, label="Welcome title", group='web_app', check=_check_welcome_title,
    placeholder="QA-Board at Acme", docs="/docs/backend-admin/branding#the-first-page-visitors-see",
  ),
  'web.welcome_text': Definition(
    "The welcome's text: what this server is for, and where visitors go next. An empty line starts a paragraph; links are written [label](https://...).",
    None, str, env='QABOARD_WELCOME_TEXT', nullable=True, multiline=True, label="Welcome text", group='web_app', check=_check_welcome_text,
    placeholder="The quality of Acme's algorithms, commit by commit. Open a featured project, or [read about us](https://example.com).",
    docs="/docs/backend-admin/branding#the-first-page-visitors-see",
  ),
  'web.featured_projects': Definition(
    "Projects shown first on Explore, under Featured, e.g. examples people can open without an account. Visitors only see those they can read.",
    [], list, env='QABOARD_FEATURED_PROJECTS', parse_env=env_list, label="Featured projects", group='web_app', check=_check_project_ids,
    placeholder="acme/examples", docs="/docs/backend-admin/branding#the-first-page-visitors-see",
  ),
  'web.showcases': Definition(
    "Views worth opening first, e.g. in the example projects: shown with their project on Explore and on its page, as \"Things to try\". Visitors only see those of projects they can read.",
    [], Records, env='QABOARD_SHOWCASES', parse_env=_parse_showcases, label="Things to try", group='web_app',
    record_noun="view", check=_check_showcases, docs="/docs/backend-admin/branding#things-to-try",
    fields=(
      Field('title', "Title", required=True, placeholder="Compare two denoisers pixel by pixel"),
      Field('project', "Project", required=True, placeholder="acme/isp", help="Its id. The view is listed with this project."),
      Field('link', "Link", required=True, placeholder="/acme/isp/commit/<sha>?selected_views=visualizations",
            help="A page of this server: copy its address from the browser, without https:// and the hostname."),
      Field('text', "Text", placeholder="The new denoiser next to the reference's, with their difference: notice the edges.",
            help="One or two sentences: what people see, and what to notice."),
    ),
  ),
  'web.support_url': Definition(
    "Where users report bugs and send feedback: a web page, or a mailto: link.",
    'https://github.com/Samsung/qaboard/issues', str, env='QABOARD_SUPPORT_URL',
    label="Support link", group='web_app', check=lambda v: _check_url(v, ('http', 'https', 'mailto'), "a URL or a mailto: link"),
  ),
  'web.docs_root': Definition(
    "Where the web app's links to the docs point. By default, the docs served by this server at /docs/, which match its version.",
    '/', str, env='QABOARD_DOCS_ROOT', label="Docs", group='web_app', placeholder="https://samsung.github.io/qaboard/",
  ),
  'web.avatar_url': Definition(
    "Users' avatars, e.g. from a company directory, with {user_name}: in the user menu, and for GitLab committers who didn't upload one.",
    None, str, env='QABOARD_AVATAR_URL', nullable=True,
    label="Avatars", group='web_app', placeholder="https://directory.example.com/photos/{user_name}.jpg",
  ),
  'web.cli_requirements': Definition(
    "What scripts install besides qaboard to use `qa` here, as pip requirements, e.g. your site package. The web app's Script snippets list them.",
    [], list, env='QABOARD_CLI_REQUIREMENTS', parse_env=env_list,
    label="Packages scripts install", group='web_app', placeholder="qaboard-site>=1.2",
  ),
  'web.webcde_installer': Definition(
    "Runs whose outputs have a cde.sh get a button to open them in WebCDE, a desktop app. When it isn't running, users are told to install it from here.",
    None, str, env='QABOARD_WEBCDE_INSTALLER', nullable=True, label="WebCDE installer", group='web_app',
  ),
  'web.proxy_hosts': Definition(
    "Hostnames the web app may load images from through the server (it adds no credentials), besides the git hosts, the avatars' host and gravatar: the hosts of projects' avatar_url and integrations' images.",
    [], list, env='QABOARD_PROXY_HOSTS', parse_env=env_list,
    label="Other image hosts", group='web_app', placeholder="badges.example.com", check=_check_hosts,
  ),
  'web.proxy_verify_tls': Definition(
    "Whether the server checks the TLS certificates of the hosts it calls for the web app: images through its proxy (avatars, CI badges) and qaboard.yaml's webhooks. New servers' setup turns it on; older servers have it off, as internal hosts often have certificates the server doesn't trust: before turning it on, make sure the backend's image trusts your CA (its CA_CERT_URL build argument).",
    False, bool, env='QABOARD_PROXY_VERIFY_TLS', parse_env=env_flag,
    label="Check the certificates of proxied hosts", group='web_app', default_text="Off, but the setup of new servers turns it on",
  ),
  'web.maintainers_contact': Definition(
    "Whether admins wrote to QA-Board's maintainers from Admin → Overview (sent), or said no thanks (dismissed). Empty: the overview offers it. QA-Board sends them nothing by itself.",
    None, str, env='QABOARD_MAINTAINERS_CONTACT', choices=('sent', 'dismissed'), nullable=True,
    label="Wrote to QA-Board's maintainers", group='web_app', docs="/docs/backend-admin/support",
  ),

  # ---- Maintenance (backend/maintenance.py)
  'banner.text': Definition(
    "A banner on every page of the web app, signed in or not, e.g. \"Maintenance on Saturday 8:00-10:00 UTC: QA-Board will be read-only.\" Links are written [label](https://...). `qa` prints it once per command. Empty: no banner.",
    None, str, env='QABOARD_BANNER_TEXT', nullable=True, label="Banner", group='maintenance', check=_check_banner_text,
    placeholder="Maintenance on Saturday 8:00-10:00 UTC: QA-Board will be read-only.", docs="/docs/backend-admin/maintenance#banners",
  ),
  'banner.level': Definition(
    "How the banner looks: info (blue), warning (orange) or danger (red). People can close info and warning banners, until the text changes; danger banners stay.",
    'info', str, env='QABOARD_BANNER_LEVEL', choices=('info', 'warning', 'danger'), label="Banner level", group='maintenance',
    docs="/docs/backend-admin/maintenance#banners",
  ),
  'banner.starts_at': Definition(
    "When the banner shows, e.g. 2026-12-24T08:00Z (UTC unless the time says otherwise). Empty: now.",
    None, str, env='QABOARD_BANNER_STARTS_AT', nullable=True, label="Banner from", group='maintenance', check=_check_time,
    placeholder="2026-12-24T08:00Z", docs="/docs/backend-admin/maintenance#banners",
  ),
  'banner.ends_at': Definition(
    "When the banner hides itself, e.g. once the maintenance is over (UTC unless the time says otherwise). Empty: when you clear its text.",
    None, str, env='QABOARD_BANNER_ENDS_AT', nullable=True, label="Banner until", group='maintenance', check=_check_time,
    placeholder="2026-12-24T10:00Z", docs="/docs/backend-admin/maintenance#banners",
  ),
  'maintenance.read_only': Definition(
    "Read-only mode: people and `qa` read results, but changes are refused (503, reason read_only), the jobs worker pauses, and every page says so. Signing in and out, and admins changing settings, still work. Set QABOARD_READ_ONLY=true while the database is under maintenance: settings saved here can't be read then.",
    False, bool, env='QABOARD_READ_ONLY', parse_env=env_flag, label="Read-only mode", group='maintenance',
    docs="/docs/backend-admin/maintenance#read-only-mode",
  ),
  'maintenance.read_only_message': Definition(
    "What the read-only banner and refusals say, e.g. \"The database moves to a new server until 10:00 UTC.\"",
    None, str, env='QABOARD_READ_ONLY_MESSAGE', nullable=True, label="Read-only message", group='maintenance', check=_check_read_only_message,
    placeholder="The database moves to a new server until 10:00 UTC.", docs="/docs/backend-admin/maintenance#read-only-mode",
  ),

  # ---- Usage analytics
  'analytics.enabled': Definition(
    "Record what people do in the web app and with `qa` (Admin > Usage): page views, features used, commands run. Off: the web app sends nothing, and the server drops what reaches it.",
    True, bool, env='QABOARD_ANALYTICS_ENABLED', parse_env=env_flag,
    label="Record usage", group='analytics',
  ),
  'analytics.posthog_api_key': Definition(
    "Also send the web app's events to PostHog, with this project API key (it's public: browsers send it).",
    None, str, env='POSTHOG_API_KEY', nullable=True, label="PostHog project key", group='analytics', placeholder="phc_…",
  ),
  'analytics.posthog_host': Definition(
    "PostHog's address, if it's not PostHog Cloud's.",
    None, str, env='POSTHOG_HOST', nullable=True, label="PostHog host", group='analytics', placeholder="https://posthog.example.com",
    check=_check_url,
  ),

  # ---- Smart search (backend/embeddings.py)
  'smart_search.enabled': Definition(
    "Find inputs by what the images show in the Inputs tab, and index them in the background. Off: the web app hides it, the job stops, the backend frees the vectors' memory; the vectors stay in the database. Needs an embeddings service (QABOARD_EMBEDDINGS_URL).",
    True, bool, env='QABOARD_SMART_SEARCH', parse_env=env_flag, label="Smart search", group='smart_search',
    docs="/docs/backend-admin/smart-search",
  ),
  'smart_search.projects': Definition(
    "The projects whose inputs are indexed and searched, e.g. algo/* or isp/denoise; !<pattern> leaves projects out, e.g. !synthetic/*. Empty: every project. Each backend process keeps the vectors of these projects' inputs in memory (~550 bytes each): leave out projects with many inputs nobody searches, like generated images.",
    [], list, env='QABOARD_SMART_SEARCH_PROJECTS', parse_env=env_list, check=_check_project_patterns,
    label="Projects", group='smart_search', placeholder="algo/*", docs="/docs/backend-admin/smart-search#projects",
    default_text="Every project",
  ),

  # ---- Storage and performance
  'storage.exports_root': Definition(
    "Where \"Export to a shared folder\" puts exports: <this folder>/<user>/<project>/<date>-<id>, all in one place where users find and delete them (Storage usage > Exports). Empty: in a share/ folder next to the commit's runs, as before. It must be in the storage (QABOARD_STORAGE_ROOTS).",
    None, str, env='QABOARD_EXPORTS_ROOT', nullable=True,
    label="Exports folder", group='storage', placeholder="/algo/qaboard/exports", check=_check_exports_root,
    default_text="A share/ folder next to each commit's runs.",
  ),
  'storage.export_destinations': Definition(
    "Where people can export runs' files from the commit page. Empty: what suits the server, automatically. Where people open the server's storage from their computers (Runs save files in a storage shared with the server): folders on it, \"A new folder\" or \"A folder I choose\", Windows paths included. Elsewhere: zips, downloaded at once or prepared and sent as a link (Prepare zips bigger than). Or list them: folder, zip, bucket (the project's bucket for exports, Admin → Storage) and agent (team machines, `qa agent run --export-to`). Folders are only offered where people open the server's storage.",
    [], list, env='QABOARD_EXPORT_DESTINATIONS', parse_env=env_list, check=_check_export_destinations,
    label="Export destinations", group='storage', placeholder="zip", docs="/docs/backend-admin/storage#export-destinations",
    default_text="Folders where people open the server's storage, else zips.",
  ),
  'storage.export_link_from_mb': Definition(
    "Zips bigger than this aren't downloaded at once: QA-Board prepares the zip in the background, emails a download link to who asked (when emails are set up), and lists it in Storage usage → Exports. A download at once must end within the request's few minutes: keep it to what an ordinary connection downloads in 3 minutes. 0: always prepared. Prepared zips are kept in the exports folder (else the uploads' folder), in .archives/: without either, every zip is downloaded at once and this does nothing.",
    200, int, env='QABOARD_EXPORT_LINK_FROM_MB', minimum=0,
    label="Prepare zips bigger than", group='storage', unit='MB', docs="/docs/backend-admin/storage#export-links",
  ),
  'storage.export_link_days': Definition(
    "How long the zips QA-Board prepares are kept once ready, and failed exports listed: then they're deleted, as if their owners deleted them in Storage usage → Exports.",
    7, int, env='QABOARD_EXPORT_LINK_DAYS', minimum=1,
    label="Keep prepared zips", group='storage', unit='days', docs="/docs/backend-admin/storage#export-links",
  ),
  'storage.quota_mode': Definition(
    "What happens when a run's files would go over a storage quota: \"report\" only shows who is over, to try limits before they bite; \"enforce\" refuses the files (the run continues, without them). Quotas are set in Admin → Storage and in projects' Admin → Storage.",
    'report', str, env='QABOARD_STORAGE_QUOTA_MODE', choices=('report', 'enforce'),
    label="Storage quotas", group='storage', docs="/docs/backend-admin/storage-quotas",
  ),
  'storage.quota_emails': Definition(
    "Email those who can act when a storage quota is nearly full (storage.quota_warn_at), and when it is full: a project's owners for its quota, each person for their own, the owners of a group of projects for its quota, else the admins. Once per level, after each computation of the storage usage. Needs emails (Admin → Settings → Email).",
    True, bool, env='QABOARD_STORAGE_QUOTA_EMAILS', parse_env=env_flag,
    label="Email when a storage quota fills", group='storage', docs="/docs/backend-admin/storage-quotas#emails",
  ),
  'storage.quota_warn_at': Definition(
    "From how full a storage quota is shown as nearly full, to those it limits and those who can raise it. `qa` also says what is left once it sent files.",
    80, int, env='QABOARD_STORAGE_QUOTA_WARN_AT', parse_env=lambda v: max(1, min(100, round(float(v)))), minimum=1, maximum=100,
    label="Warn when a quota is this full", group='storage', unit='%', docs="/docs/backend-admin/storage-quotas",
  ),
  # no environment variable: a typo there would be ignored, and results deleted after the default
  'retention.default': Definition(
    "How long the results of projects that don't choose are kept, once their commits get no new runs: e.g. 1month, 2weeks, 1year, or forever. They're deleted when Admin → Storage runs or schedules Delete old results. Projects choose in their Admin → Retention page.",
    '1month', str, check=_check_retention,
    label="Keep results, by default", group='storage', placeholder="1month", docs="/docs/storage/deleting-old-data",
  ),
  'retention.max': Definition(
    "The longest projects can keep their results and artifacts, milestones aside: e.g. 1year. What's older is deleted at the next cleanup, also in projects that chose longer before. Empty: no limit, they can keep them forever. For exceptions, override the retention of a project in its Admin → Retention page.",
    None, str, nullable=True, check=_check_retention,
    label="Keep results, at most", group='storage', placeholder="1year", default_text="No limit.", docs="/docs/storage/deleting-old-data",
  ),
  'storage.price_per_tb_month': Definition(
    "What a terabyte (1000 GB) costs you per month in the storage the server provides, to show projects and people an estimate of what their files cost. Empty: no estimate. Buckets that projects connect have their own price.",
    None, str, env='QABOARD_STORAGE_PRICE_PER_TB_MONTH', nullable=True, check=_check_price,
    label="Storage price, per TB per month", group='storage', placeholder="23", default_text="No cost estimates.",
    docs="/docs/backend-admin/storage-quotas#costs",
  ),
  'storage.currency': Definition(
    "The currency of storage prices, as shown next to cost estimates.",
    'USD', str, env='QABOARD_STORAGE_CURRENCY', label="Currency of storage prices", group='storage', placeholder="USD",
    docs="/docs/backend-admin/storage-quotas#costs",
  ),
  'storage.image_cache_gb': Definition(
    "The disk space of the decoded images users read pixel values of, or compare with \"Where they differ\": the least recently used are removed. A 12 MP 16-bit RGB image takes 72 MB.",
    20, int, env='QABOARD_IMAGE_CACHE_GB', parse_env=lambda v: max(1, round(float(v))), minimum=1,
    label="Image cache size", group='storage', unit='GB',
  ),
  'storage.data_folders': Definition(
    "Folders QA-Board reads but never changes: your datasets. Thumbnails and the file viewer can show files there. QA-Board never writes, deletes, cleans or counts them as its storage.",
    [], list, label="Data folders", group='storage', placeholder="/mnt/nas/datasets",
    check=_check_data_folders, edited_in="Admin → Storage → Data folders",
    docs="/docs/backend-admin/storage#data-folders",
  ),
  'storage.shared_folders': Definition(
    "Runs that save their files in a storage shared with the server tell it where they are, and each project's qaboard.yaml says which folders are its own. Off, for servers without such a storage: runs send their files (uploads, buckets), folders that clients name are ignored, the server only serves the files it stored and its data folders, and the web app offers no server paths to copy. Exports are only downloaded as zips.",
    True, bool, env='QABOARD_STORAGE_SHARED_FOLDERS', parse_env=env_flag,
    label="Runs save files in a storage shared with the server", group='storage', docs="/docs/backend-admin/uploads#no-shared-storage",
  ),
  'storage.bucket_redirect_min_mb': Definition(
    "Files of projects' buckets from this size that people download, or open in a tab, come straight from the bucket instead of through this server, for the buckets whose owners turned it on: their bytes don't count in the server's bandwidth. Never HTML, SVG or XML, nor what the web app's viewers read. 0: every file goes through the server.",
    100, int, env='QABOARD_BUCKET_REDIRECT_MIN_MB', minimum=0, label="Downloads straight from buckets, from", group='storage', unit='MB',
    docs="/docs/backend-admin/uploads#downloads-straight-from-the-bucket",
  ),
  'storage.data_roots_required': Definition(
    "Data folders can only be added inside QABOARD_DATA_ROOTS: without it, none can be added, and those added before read nothing. Saved by the setup of new servers. Only the environment changes it: an admin's session can't turn it off.",
    False, bool, env='QABOARD_DATA_ROOTS_REQUIRED', parse_env=env_flag,
    label="Data folders need QABOARD_DATA_ROOTS", group='storage', edited_in="the server's environment (QABOARD_DATA_ROOTS_REQUIRED)",
    default_text="Off, but the setup of new servers turns it on", docs="/docs/backend-admin/storage#data-folders",
  ),
  'metrics.skip_aggregation': Definition(
    "Projects whose commit lists don't show the batches' aggregated metrics (median, average): for projects with so many runs that computing them slows the lists down. Project ids, or their start, e.g. group/ for all the projects of a group. Commit pages still show them.",
    [], list, env='QABOARD_SKIP_METRICS_AGGREGATION', parse_env=env_list,
    label="Projects without metrics in commit lists", group='storage', placeholder="group/huge-project",
  ),

  # ---- Security
  'runs.local_changes': Definition(
    "The most that runs from people's computers record of their uncommitted code changes. \"patch\" (the default): the changed files and the patch, saved with the run. \"summary\": only the changed files' paths, line counts and a hash, no code, for a server that must not receive source code. \"off\": nothing. Projects can record less in qaboard.yaml.",
    'patch', str, env='QABOARD_LOCAL_CHANGES', choices=('patch', 'summary', 'off'),
    label="Code changes kept with local runs", group='security', docs="/docs/backend-admin/settings#local-changes",
  ),
  'auth.allowed_origins': Definition(
    "Other origins (e.g. https://dashboards.example.com) allowed to make changes with the users' cookies. The server's own origin is always allowed.",
    [], list, env='QABOARD_ALLOWED_ORIGINS', parse_env=env_list,
    label="Other allowed origins", group='security', placeholder="https://dashboards.example.com",
  ),
  'audit.retention_days': Definition(
    "Audit events older than this are deleted by `qaboard-admin purge-audit` (run it from a scheduled job).",
    730, int, minimum=30, label="Keep audit events for", group='security', unit='days',
  ),
}


class ServerVariable(NamedTuple):
  """Read-only in the admin panel: only from the environment"""
  name: str
  label: str
  group: str
  description: str
  # why it can't be changed in the web app
  why: str
  # what we show: the value, or a function returning it (None: not set)
  value: Optional[Callable[[], Any]] = None
  secret: bool = False
  default_text: Optional[str] = None
  docs: Optional[str] = None
  # what admins must know about its current value, or None
  warning: Optional[Callable[[], Optional[str]]] = None
  # replaced by something else: only listed while it is set
  deprecated: bool = False


BOOTSTRAP = "Read when the server starts, before it can reach the database."
BOUNDARY = "A security boundary: someone who takes over an admin's session must not be able to move it."
RUNS_COMMANDS = "The server runs it as a command: changing it from a web page would let admins run any command on the server."


def _env(name):
  return lambda: os.environ.get(name, '').strip() or None


def _upload_root_text():
  """The folder the server uses, even when it's the default"""
  from . import config
  if config.upload_root is None:
    return None
  return str(config.upload_root) + ("" if os.environ.get('QABOARD_UPLOAD_ROOT', '').strip() else " (default)")


def _tuning_runner_warning():
  from .server_runner import server_runner, runs_in_server, RUNNERS
  runner = server_runner()
  if runs_in_server(runner):
    return (f"With {runner}, batches started from the web app run the projects' code in the backend's container, as its account: "
            "anyone who can send a project's artifacts (qa save-artifacts) or start its batches runs code with what the server "
            "can read. Its environment's secrets are removed, its files aren't (sign-in keys, the LSF bridge's ssh key, tokens...). "
            "Fine to try QA-Board on a laptop: for a shared server, use kubernetes or lsf.")
  if runner is not None and runner not in RUNNERS:
    return "Unknown runner: the server refuses to start batches. Use kubernetes, lsf, local or celery."
  return None


def _data_roots_warning():
  from . import config, data_folders
  if config.data_roots:
    outside = [p for p in data_folders.paths() if not data_folders.in_roots(data_folders._real(p))]
    return f"Data folders outside it read nothing: {', '.join(outside)}." if outside else None
  if data_folders.roots_required():
    return ("Not set, and required on this server (storage.data_roots_required): data folders can't be added, and "
            "those added before read nothing. Set it to the folders of your data.") if data_folders.paths() else None
  if data_folders.paths():
    return ("Not set: data folders can be anywhere but the system's and the server's own folders, so someone who takes over "
            "an admin's session can add one and read what the server's account reads there. Set it to the folders of your data.")
  return None


def _redact_url(url):
  if not url:
    return None
  parsed = urlparse(url)
  if parsed.password:
    return parsed._replace(netloc=f"{parsed.username}:•••@{parsed.hostname}{f':{parsed.port}' if parsed.port else ''}").geturl()
  return url


def _database():
  e = os.environ.get
  return f"{e('QABOARD_DB_USER') or 'qaboard'}@{e('QABOARD_DB_HOST') or 'db'}:{e('QABOARD_DB_PORT') or '5432'}/{e('QABOARD_DB_NAME') or 'qaboard'}"


def _metrics():
  from . import monitoring
  if not monitoring.enabled():
    return None
  return "on, with a token" if monitoring.token() else "on, without a token"


def _files_limits():
  from .proxy_limits import describe
  return describe()


def _secret_key():
  return "set" if os.environ.get('SECRET_KEY') else None


SERVER_VARIABLES = [
  ServerVariable('QABOARD_URL', "Public URL", 'server', "The address users open: links in emails, single sign-on redirects. With https://, session cookies are only sent over HTTPS.",
                 BOOTSTRAP, _env('QABOARD_URL'), default_text="http://qaboard"),
  ServerVariable('QABOARD_DB_*', "Database", 'server', "The PostgreSQL database: QABOARD_DB_HOST, QABOARD_DB_PORT, QABOARD_DB_NAME, QABOARD_DB_USER and QABOARD_DB_PASSWORD.",
                 BOOTSTRAP, _database),
  ServerVariable('REDIS_HOST', "Cache", 'server', "The Redis cache shared by the replicas (REDIS_HOST, REDIS_PORT, REDIS_PASSWORD). The server still works without it, slower.",
                 BOOTSTRAP, lambda: f"{os.environ.get('REDIS_HOST') or 'localhost'}:{os.environ.get('REDIS_PORT') or '6379'}"),
  ServerVariable('CELERY_BROKER_URL', "Task queue", 'server', "The RabbitMQ broker of the Celery workers that run batches.",
                 BOOTSTRAP, lambda: _redact_url(os.environ.get('CELERY_BROKER_URL'))),
  ServerVariable('QABOARD_TUNING_RUNNER', "Runner of web app batches", 'server', "Where the server runs qa batch for the batches, tuning and redo started from the web app, and qa batch --commit: kubernetes, lsf, or in its own container with local or celery.",
                 RUNS_COMMANDS, _env('QABOARD_TUNING_RUNNER'), default_text="No batches from the web app",
                 docs="/docs/backend-admin/runners", warning=_tuning_runner_warning),
  ServerVariable('QA_RUNNERS_LSF_BRIDGE', "LSF bridge", 'server', "With the lsf runner: the command that submits LSF jobs.",
                 RUNS_COMMANDS, _env('QA_RUNNERS_LSF_BRIDGE')),
  ServerVariable('SENTRY_DSN', "Sentry", 'server', "Where errors and performance data are reported (SENTRY_DSN, SENTRY_FRONTEND_DSN, SENTRY_ENVIRONMENT...).",
                 BOOTSTRAP, lambda: (urlparse(os.environ['SENTRY_DSN']).hostname or "set") if os.environ.get('SENTRY_DSN') else None, docs="/docs/backend-admin/monitoring"),
  ServerVariable('QABOARD_METRICS', "Metrics for Prometheus", 'server', "Serves /metrics on the backend's own port, to private networks, or to who sends QABOARD_METRICS_TOKEN (also QABOARD_METRICS_ALLOWED_NETWORKS).",
                 BOUNDARY, _metrics, default_text="Off", docs="/docs/backend-admin/monitoring#prometheus-metrics"),
  ServerVariable('QABOARD_ACCESS_REQUEST_WEBHOOK', "Access requests webhook (deprecated)", 'notifications',
                 "A webhook told when users wait for an admin. Replaced by the webhooks of Notifications.",
                 "Deprecated: add a notification instead.", lambda: "set" if (os.environ.get('QABOARD_ACCESS_REQUEST_WEBHOOK') or '').strip() else None,
                 secret=True, docs="/docs/backend-admin/notifications", warning=_legacy_webhook_warning, deprecated=True),
  ServerVariable('QABOARD_VERSION', "Version", 'server', "The deployed version.", "Set by the deployment.", _env('QABOARD_VERSION')),

  ServerVariable('QABOARD_LOGIN_TYPE', "Sign-in method", 'sign_in', "LOCAL, LDAP or SAML. Single sign-on providers (Admin → Sign-in) come on top of any of them.",
                 BOOTSTRAP, lambda: login_type(), docs="/docs/backend-admin/sign-in#authentication-providers"),
  ServerVariable('QABOARD_ADMINS', "Admins from the environment", 'sign_in', "User names, verified emails or single sign-on identities (<provider id>:<subject>) that are admins whatever the database says: the way back in if no admin can sign in.",
                 BOUNDARY, _env('QABOARD_ADMINS'), docs="/docs/backend-admin/user-management#admins-and-the-admin-panel"),
  ServerVariable('QABOARD_LDAP_HOST', "LDAP", 'sign_in', "The LDAP server and its service account (QABOARD_LDAP_*), with QABOARD_LOGIN_TYPE=LDAP.",
                 BOOTSTRAP, _env('QABOARD_LDAP_HOST'), docs="/docs/backend-admin/sign-in#environment-variables"),
  ServerVariable('QABOARD_OIDC_ISSUER', "Single sign-on from the environment", 'sign_in', "An OpenID Connect provider configured with QABOARD_OIDC_*. Providers added in Admin → Sign-in need none of it.",
                 BOOTSTRAP, _env('QABOARD_OIDC_ISSUER'), docs="/docs/backend-admin/sign-in"),

  ServerVariable('QABOARD_ENCRYPTION_KEY', "Encryption key", 'security', "Encrypts the secrets stored in the database. Or QABOARD_ENCRYPTION_KEY_FILE, else a key the server generates in its data folder.",
                 "The key must never be stored next to what it encrypts: a dump of the database would then hold the secrets.",
                 lambda: "set" if os.environ.get('QABOARD_ENCRYPTION_KEY') or os.environ.get('QABOARD_ENCRYPTION_KEY_FILE') else None, secret=True,
                 default_text="Generated by the server", docs="/docs/backend-admin/settings#secrets-and-the-encryption-key"),
  ServerVariable('SECRET_KEY', "Session signing key", 'security', "Signs the users' sessions. All the replicas must share it.",
                 BOUNDARY, _secret_key, secret=True, default_text="Generated by the server, in its data folder"),
  ServerVariable('QABOARD_TRUSTED_PROXY_HOPS', "Trusted proxies", 'security', "How many proxies in front of QA-Board add X-Forwarded-For: the audit log, the sign-up limits and the proxy's limits per client see the clients' addresses behind them. Set it for the proxy too.",
                 BOUNDARY, _env('QABOARD_TRUSTED_PROXY_HOPS'), default_text="0"),
  ServerVariable('QABOARD_FILES_*', "Limits per client on files", 'security', "The proxy's limits per client on runs' files and images: requests per second (QABOARD_FILES_REQUESTS_PER_SECOND, QABOARD_FILES_REQUESTS_BURST), downloads at once (QABOARD_FILES_CONNECTIONS), bytes per second of each download (QABOARD_FILES_BYTES_PER_SECOND, QABOARD_FILES_THROTTLE_AFTER).",
                 "The proxy applies them: set them where both are deployed.", lambda: _files_limits(), default_text="No limits",
                 docs="/docs/backend-admin/deployment#limits-per-client"),
  ServerVariable('QABOARD_SANDBOX_HTML', "Sandboxed HTML reports", 'security', "The runs' HTML and SVG files can't act as whoever opens them.",
                 "The proxy reads it too: it must be set where both are deployed.", lambda: None if sandbox_html() else "off", default_text="on", docs="/docs/viewers#html-reports"),

  ServerVariable('QABOARD_STORAGE_ROOTS', "Storage roots", 'storage', "The folders where projects store their results. The server never writes, deletes or runs code outside them.",
                 BOUNDARY, _env('QABOARD_STORAGE_ROOTS'), default_text="/mnt/qaboard"),
  ServerVariable('QABOARD_DATA_ROOTS', "Data folders' roots", 'storage', "Data folders (Admin → Storage → Data folders), that QA-Board reads but never changes, must be inside these folders.",
                 BOUNDARY, _env('QABOARD_DATA_ROOTS'), default_text="Anywhere but the system's and the server's own folders",
                 docs="/docs/backend-admin/storage#data-folders", warning=_data_roots_warning),
  ServerVariable('QABOARD_UPLOAD_ROOT', "Uploads folder", 'storage', "Where the server saves the files of runs that send them over HTTP, without a storage shared with it. Not set: /mnt/qaboard when the storage roots aren't set either and the server can write there. \"off\": the server doesn't accept files.",
                 BOUNDARY, lambda: _upload_root_text(), default_text="Off: the server doesn't accept files.", docs="/docs/backend-admin/uploads"),
  ServerVariable('QABOARD_SILENT_RUN_TIMEOUT_MINUTES', "Silent runs fail after", 'storage', "Runs that say they report every few minutes are failed when they stay silent this long, e.g. their machine was killed. 0: never.",
                 BOUNDARY, _env('QABOARD_SILENT_RUN_TIMEOUT_MINUTES'), default_text="15 minutes", docs="/docs/backend-admin/storage#silent-runs"),
  ServerVariable('QABOARD_FILES_UNIX_PERMISSIONS', "Folders with Unix permissions", 'storage', "Folders where users only read the files their Unix account can read.",
                 BOUNDARY, _env('QABOARD_FILES_UNIX_PERMISSIONS'), docs="/docs/backend-admin/project-access#unix-permissions"),
  ServerVariable('QABOARD_ACCOUNTS_COMMAND', "Accounts command", 'storage', "Prints the users' Unix accounts, like /etc/passwd (and QABOARD_GROUPS_COMMAND the groups), for file owners and Unix permissions.",
                 RUNS_COMMANDS, _env('QABOARD_ACCOUNTS_COMMAND'), docs="/docs/backend-admin/project-access#users-accounts"),
  ServerVariable('QABOARD_DATA_DIR', "Data folder", 'storage', "Where the server keeps its own files: clones of the repositories, caches, generated keys.",
                 BOOTSTRAP, _env('QABOARD_DATA_DIR'), default_text="/var/qaboard"),
  ServerVariable('QABOARD_IMAGE_SERVERS', "Image servers", 'storage', "The IIIF image servers of each file extension.",
                 "The proxy and the image servers are configured with it.", _env('QABOARD_IMAGE_SERVERS'), default_text='{"default": "/iiif/2/"}'),
  ServerVariable('QABOARD_EMBEDDINGS_URL', "Embeddings service", 'storage', "A CLIP-like model's service (services/embeddings/): the Inputs page finds images by what they show, and inputs that look alike. A job sends it the inputs' thumbnails in the background.",
                 "The server sends it every input's thumbnail: who sets it decides where they go.", _env('QABOARD_EMBEDDINGS_URL'),
                 default_text="Off: no smart search", docs="/docs/backend-admin/smart-search"),
  ServerVariable('QABOARD_IMAGE_SERVER_SECRET', "Image server's secret", 'storage', "Lets the image server read the images runs keep in their project's bucket. The image server has the same one.",
                 "The image server is configured with it too.",
                 lambda: "set" if (os.environ.get('QABOARD_IMAGE_SERVER_SECRET') or '').strip() else None, secret=True,
                 default_text="Not set: the image server reads the storage only", docs="/docs/backend-admin/uploads#buckets-images"),
]


# Secrets in the database: {"$encrypted": "qb1:..."}
ENCRYPTED = '$encrypted'
MASK = '••••••••'


class SettingError(ValueError):
  """A setting can't be saved, for a reason that's not its value: e.g. there's no encryption key. HTTP 409."""


CACHE_SECONDS = 5
# saves: how many times it was emptied (invalidate_cache)
_cache: dict = {"rows": None, "loaded_at": 0.0, "version": 0, "signature": None, "saves": 0}
_lock = threading.Lock()
# held by the thread that reads the settings again: one at a time per process
_refreshing = threading.Lock()


def _fresh_rows() -> Optional[dict]:
  rows = _cache["rows"]
  return rows if rows is not None and time.monotonic() - _cache["loaded_at"] < CACHE_SECONDS else None


def _database_rows() -> dict:
  """
  {key: Setting row's data} from the database, cached for CACHE_SECONDS. One thread per process reads them again
  when they expire: meanwhile the others use those they have (they wait for it the first time only).
  """
  if (rows := _fresh_rows()) is not None:
    return rows
  # (read once: a save empties the cache at any time)
  rows = _cache["rows"]
  if not _refreshing.acquire(blocking=rows is None):
    return rows
  try:
    if (rows := _fresh_rows()) is not None:
      return rows
    return _read_rows()
  finally:
    _refreshing.release()


def _read_rows() -> dict:
  from .models import Setting
  now, saves = time.monotonic(), _cache["saves"]
  try:
    from .database import side_engine
    # On a connection of our own, not the caller's session: reading settings must never open, keep or roll back the
    # caller's transaction. E.g. when uWSGI's master imports the app (backend/api/webhooks.py reads the git hosts),
    # a transaction left open in its session would be inherited by every forked worker, on the same connection.
    # From side_engine's pool, not the sessions' (backend/database.py): the caller's session may hold one of theirs.
    from sqlalchemy import select
    with side_engine.connect() as connection:
      result = connection.execute(select(Setting.key, Setting.value, Setting.updated_by_id, Setting.updated_at))
      rows = {key: {"value": (value or {}).get('value'), "updated_by_id": by, "updated_at": at} for key, value, by, at in result}
  except Exception as e:
    logger.warning("Could not read the settings: %s", type(e).__name__)
    if (last := _cache["rows"]) is not None:
      # those read last, until the next try: the defaults would undo what admins set (e.g. actions they turned off)
      with _lock:
        _cache["loaded_at"] = now
      return last
    # never read, e.g. before the migrations ran: the defaults are safe
    rows = {}
  try:
    signature = json.dumps({k: r["value"] for k, r in rows.items()}, sort_keys=True, default=str)
  except (TypeError, ValueError):
    signature = None
  with _lock:
    if saves != _cache["saves"]:
      # a setting was saved while we read: we may have the old value, the next read asks again
      return rows
    if signature != _cache["signature"]:
      _cache["version"] += 1
    _cache.update(rows=rows, loaded_at=now, signature=signature)
  return rows


def version() -> int:
  """Changes when the values in the database change: e.g. to rebuild what's computed from them (the git hosts)"""
  _database_rows()
  return _cache["version"]


def invalidate_cache():
  with _lock:
    _cache.update(rows=None, loaded_at=0.0, saves=_cache["saves"] + 1)


def default(key: str):
  value = DEFINITIONS[key].default
  return value() if callable(value) else value


def _env_raw(definition: Definition) -> Optional[str]:
  # empty means unset: docker-compose.yml passes some variables as `VAR=${VAR:-}`
  if not definition.env:
    return None
  raw = os.environ.get(definition.env, '')
  return raw if raw.strip() else None


def _from_env(key: str):
  """(is set, value, problem) from the environment. Invalid values are ignored: (False, None, problem)."""
  definition = DEFINITIONS[key]
  raw = _env_raw(definition)
  if raw is None:
    return False, None, None
  try:
    if definition.parse_env:
      value = definition.parse_env(raw)
    else:
      value = _normalize(definition, raw if definition.type is str else _parse_text(definition, raw))
    if definition.type is Records or not definition.parse_env:
      value = validate(key, value)
    return True, value, None
  except ValueError as e:
    shown = '…' if definition.secret or definition.type is Records else repr(raw)
    return False, None, f"${definition.env}={shown}: {e}"


def from_env(key: str):
  """(is set, value) from the environment"""
  is_set, value, problem = _from_env(key)
  if problem:
    # the admin panel's checklist shows it (invalid_env)
    logger.warning("Ignoring %s", problem)
  return is_set, value


def _parse_text(definition: Definition, raw: str):
  if definition.type is bool:
    return env_flag(raw)
  if definition.type is int:
    if not raw.strip() and definition.nullable:
      return None
    try:
      return int(raw)
    except ValueError:
      raise ValueError(f"expected a number, got {raw!r}")
  if definition.type is list:
    return env_list(raw)
  return raw


def _decrypt(value):
  from .encryption import decrypt
  return decrypt(value[ENCRYPTED]) if isinstance(value, dict) and ENCRYPTED in value else value


def reveal(key: str, stored):
  """The value of a setting from what the database holds: secrets decrypted. Raises encryption.UnknownKey."""
  definition = DEFINITIONS[key]
  if definition.type is Records and isinstance(stored, list):
    return [{name: _decrypt(v) for name, v in record.items()} for record in stored if isinstance(record, dict)]
  if definition.secret:
    return _decrypt(stored)
  return stored


def _from_database(key: str):
  """(is set, value, problem)"""
  rows = _database_rows()
  if key not in rows:
    return False, None, None
  from .encryption import UnknownKey
  try:
    return True, reveal(key, rows[key]["value"]), None
  except UnknownKey as e:
    return False, None, f"The value saved here can't be decrypted. {e}"


def source(key: str) -> str:
  if from_env(key)[0]:
    return 'env'
  if _from_database(key)[0]:
    return 'database'
  return 'default'


def setting(key: str):
  """The value of a setting: from the environment, else the database, else the default."""
  is_set, value = from_env(key)
  if is_set:
    return value
  is_set, value, problem = _from_database(key)
  if problem:
    logger.error("%s: %s QA-Board uses the default.", key, problem)
  if is_set:
    return value
  return default(key)


def _validate_field(key: str, field: Field, value):
  where = f"{key}: {field.label}"
  if value in (None, '') or (field.type == 'list' and value == []):
    if field.required:
      raise ValueError(f"{where} is required")
    return [] if field.type == 'list' else (False if field.type == 'bool' else None)
  if field.type == 'bool':
    if not isinstance(value, bool):
      raise ValueError(f"{where} must be true or false")
    return value
  if field.type == 'list':
    if isinstance(value, str):
      value = env_list(value)
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
      raise ValueError(f"{where} must be a list of texts")
    return [v.strip() for v in value if v.strip()]
  if not isinstance(value, str):
    raise ValueError(f"{where} must be a text")
  value = value.strip()
  if field.type == 'hostname':
    hostname = urlparse(value).hostname if '//' in value else value.split('/')[0].split(':')[0]
    if not hostname or ' ' in hostname:
      raise ValueError(f"{where} must be a hostname, e.g. jenkins.example.com")
    try:
      _check_not_local(hostname)
    except ValueError as e:
      raise ValueError(f"{where} {e}")
    return hostname.lower()
  if field.type == 'url':
    value = value.rstrip('/')
    try:
      _check_url(value)
    except ValueError as e:
      raise ValueError(f"{where} {e}")
  if field.choices and value not in field.choices:
    raise ValueError(f"{where} must be one of: {', '.join(field.choices)}")
  return value


def _validate_records(key: str, definition: Definition, value) -> list:
  if not isinstance(value, list) or not all(isinstance(r, dict) for r in value):
    raise ValueError(f"{key} must be a list of {{{', '.join(f.name for f in definition.fields)}}}")
  records, seen = [], set()
  for record in value:
    clean = {}
    if record.get('id'):
      clean['id'] = str(record['id'])
    # the fields that depend on others (`when`) last, emptied when they don't apply
    for field in sorted(definition.fields, key=lambda f: f.when is not None):
      if field.when and not field_applies(field, clean):
        clean[field.name] = [] if field.type == 'list' else (False if field.type == 'bool' else None)
        continue
      raw = record.get(field.name, field.default)
      # secrets being kept: see prepare()
      if field.secret and isinstance(raw, dict) and ENCRYPTED in raw:
        clean[field.name] = raw
        continue
      clean[field.name] = _validate_field(key, field, raw)
    clean = ({'id': clean['id']} if 'id' in clean else {}) | {f.name: clean[f.name] for f in definition.fields if f.name in clean}
    unknown = set(record) - {f.name for f in definition.fields} - {'id'}
    if unknown:
      raise ValueError(f"{key}: unknown field{'s' if len(unknown) > 1 else ''} {', '.join(sorted(unknown))}")
    if definition.record_key:
      identity = str(clean.get(definition.record_key) or '').lower()
      if identity in seen:
        raise ValueError(f"{key}: {identity} is listed twice")
      seen.add(identity)
    records.append(clean)
  return records


def validate(key: str, value):
  """The value, checked against the setting's definition. Raises ValueError with a sentence for people."""
  if key not in DEFINITIONS:
    raise ValueError(f"Unknown setting: {key}")
  definition = DEFINITIONS[key]
  if value is None:
    if definition.nullable:
      return None
    raise ValueError(f"{key} can't be empty")
  if definition.type is bool:
    if not isinstance(value, bool):
      raise ValueError(f"{key} must be true or false")
  elif definition.type is int:
    if isinstance(value, bool) or not isinstance(value, int):
      raise ValueError(f"{key} must be a whole number")
    if definition.minimum is not None and value < definition.minimum:
      raise ValueError(f"{key} must be at least {definition.minimum}")
    if definition.maximum is not None and value > definition.maximum:
      raise ValueError(f"{key} must be at most {definition.maximum}")
  elif definition.type is list:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
      raise ValueError(f"{key} must be a list of texts")
    value = [v.strip() for v in value if v.strip()]
  elif definition.type is Records:
    value = _validate_records(key, definition, value)
  elif definition.type is str:
    if not isinstance(value, str):
      raise ValueError(f"{key} must be a text")
    value = value.strip()
    if not value:
      if definition.nullable:
        return None
      raise ValueError(f"{key} can't be empty")
  if definition.choices and value not in definition.choices:
    raise ValueError(f"{key} must be one of: {', '.join(definition.choices)}")
  if definition.check and value is not None:
    try:
      definition.check(value)
    except ValueError as e:
      raise ValueError(f"{key} {e}")
  return value


def _encrypt(plaintext: str) -> dict:
  from .encryption import encrypt, NoEncryptionKey, KeyMismatch
  try:
    return {ENCRYPTED: encrypt(plaintext)}
  except (NoEncryptionKey, KeyMismatch) as e:
    raise SettingError(str(e))


def prepare(key: str, value):
  """
  What to store for a new value of a setting: validated, with its secrets encrypted. None resets to the default.
  Records: a secret field that is `true` keeps the stored secret of the record with the same id, a text replaces it,
  and empty clears it.
  """
  definition = DEFINITIONS.get(key)
  if definition is None:
    raise ValueError(f"Unknown setting: {key}")
  if value is None:
    return None
  if definition.type is Records:
    if not isinstance(value, list):
      raise ValueError(f"{key} must be a list")
    from .models import Setting
    row = Setting.query.filter(Setting.key == key).one_or_none()
    current = (row.value or {}).get('value') if row is not None else None
    stored = {r.get('id'): r for r in (current if isinstance(current, list) else []) if isinstance(r, dict) and r.get('id')}
    secrets = [f for f in definition.fields if f.secret]
    incoming = []
    for record in value:
      if not isinstance(record, dict):
        raise ValueError(f"{key} must be a list of records")
      record = dict(record)
      for field in secrets:
        # what admins saw: true (set) or false (not set)
        if record.get(field.name) is False:
          record[field.name] = None
        if record.get(field.name) is True:
          kept = stored.get(record.get('id'), {}).get(field.name)
          if not kept:
            raise ValueError(f"{key}: {field.label} of {record.get(definition.record_key) or 'a new entry'} must be given again")
          record[field.name] = kept
      incoming.append(record)
    records = validate(key, incoming)
    for record in records:
      record.setdefault('id', uuid.uuid4().hex[:12])
      for field in secrets:
        if isinstance(record.get(field.name), str):
          record[field.name] = _encrypt(record[field.name])
    return records
  value = validate(key, value)
  if definition.secret and value is not None:
    return _encrypt(value)
  return value


def store(key: str, stored, by=None):
  """Stores what prepare() returned, in the current database session: the caller commits."""
  from backend.database import db_session
  from .models import Setting
  from .tokens import utcnow
  row = Setting.query.filter(Setting.key == key).one_or_none()
  if stored is None:
    if row is not None:
      db_session.delete(row)
    return
  if row is None:
    row = Setting(key=key)
    db_session.add(row)
  row.value = {"value": stored}
  row.updated_by_id = by.id if by is not None else None
  row.updated_at = utcnow()


def save(key: str, value, by=None):
  """Stores a valid value (None resets the default), in the current database session: the caller commits. Returns the new value."""
  store(key, prepare(key, value), by=by)
  invalidate_cache()
  return default(key) if value is None else value


def import_env(key: str, by=None):
  """Saves the environment's value in the database, so that the variable can be removed from the environment"""
  is_set, value, problem = _from_env(key)
  if problem:
    raise ValueError(problem)
  if not is_set:
    raise ValueError(f"${DEFINITIONS[key].env} isn't set")
  definition = DEFINITIONS[key]
  if definition.type is Records:
    # new records: their secrets come from the environment
    value = [{k: v for k, v in record.items() if k != 'id'} for record in value]
  store(key, prepare(key, value), by=by)
  invalidate_cache()


def invalid_env() -> dict:
  """{key: problem} for the settings whose environment variable is set but invalid (they're ignored)"""
  return {key: problem for key in DEFINITIONS for problem in [_from_env(key)[2]] if problem}


def undecryptable() -> dict:
  """{key: problem} for the settings saved here that can't be decrypted"""
  return {key: problem for key in DEFINITIONS for problem in [_from_database(key)[2]] if problem}


def _normalize(definition: Definition, value):
  # QABOARD_INGEST_AUTH=Token means "token"
  if definition.choices and isinstance(value, str):
    return value.strip().lower()
  return value


def masked(key: str, value):
  """What admins see of a setting: secrets hidden, records without their secrets"""
  definition = DEFINITIONS[key]
  if definition.type is Records and isinstance(value, list):
    secret_fields = {f.name for f in definition.fields if f.secret}
    return [{name: (bool(v) if name in secret_fields else v) for name, v in record.items()} for record in value]
  if not definition.secret or value in (None, ''):
    return value
  return MASK


def _user_names() -> dict:
  """{id: user name} of the admins who changed the settings"""
  ids = {row["updated_by_id"] for row in _database_rows().values() if row["updated_by_id"]}
  if not ids:
    return {}
  from .models import User
  try:
    return {user.id: user.user_name for user in User.query.filter(User.id.in_(ids)).all()}
  except Exception:
    return {}


def _iso(date):
  return date.isoformat() + 'Z' if date is not None and getattr(date, 'tzinfo', None) is None else (date.isoformat() if date else None)


def _type_name(definition: Definition) -> str:
  return definition.type.__name__


def describe(key: str, user_names=None) -> dict:
  definition = DEFINITIONS[key]
  if user_names is None:
    user_names = _user_names()
  env_set, env_value, env_problem = _from_env(key)
  db_set, db_value, db_problem = _from_database(key)
  row = _database_rows().get(key)
  current_source = 'env' if env_set else 'database' if db_set else 'default'
  value = env_value if env_set else db_value if db_set else default(key)
  default_value = default(key)
  if definition.type is Records and env_set:
    env_value = [{"id": f"env-{i}", **r} for i, r in enumerate(env_value)]
    if current_source == 'env':
      value = env_value
  same = env_set and row is not None and db_set and _comparable(definition, env_value) == _comparable(definition, db_value)
  return {
    "key": key,
    "kind": "setting",
    "label": definition.label or key,
    "group": definition.group,
    "value": masked(key, value),
    "is_set": value not in (None, '', []),
    "default": masked(key, default_value),
    "default_text": definition.default_text,
    "secret": definition.secret,
    "source": current_source,
    "env": definition.env,
    "description": definition.description,
    "type": _type_name(definition),
    "choices": list(definition.choices) if definition.choices else None,
    "nullable": definition.nullable,
    "minimum": definition.minimum,
    "maximum": definition.maximum,
    "unit": definition.unit,
    "placeholder": definition.placeholder,
    "docs": definition.docs,
    "multiline": definition.multiline,
    "fields": [describe_field(field) for field in definition.fields] or None,
    "record_key": definition.record_key,
    "record_noun": definition.record_noun,
    # the environment wins: changing the database value would have no effect
    "editable": current_source != 'env',
    # what each layer says: the environment wins over the database, that wins over the default
    "layers": {
      "env": {"name": definition.env, "set": env_set, "value": masked(key, env_value) if env_set else None, "error": env_problem},
      "database": {
        "set": row is not None,
        "value": masked(key, db_value) if db_set else None,
        "updated_by": user_names.get(row["updated_by_id"]) if row else None,
        "updated_at": _iso(row["updated_at"]) if row else None,
        "error": db_problem,
      },
      "default": {"value": masked(key, default_value), "text": definition.default_text},
    },
    # saved here, but the environment wins
    "shadowed": env_set and row is not None,
    "env_matches_database": bool(same),
    "can_import_env": env_set and not same,
    "error": env_problem or db_problem,
  }


def _comparable(definition: Definition, value):
  if definition.type is Records and isinstance(value, list):
    return [{k: v for k, v in r.items() if k != 'id'} for r in value]
  return value


def _is_in_env(name: str) -> bool:
  if name.endswith('*'):
    return any(k.startswith(name[:-1]) and v.strip() for k, v in os.environ.items())
  return bool(os.environ.get(name, '').strip()) or (name == 'QABOARD_ENCRYPTION_KEY' and bool(os.environ.get('QABOARD_ENCRYPTION_KEY_FILE', '').strip()))


def describe_server_variable(variable: ServerVariable) -> dict:
  try:
    value = variable.value() if variable.value else None
  except Exception as e:
    value = f"error: {type(e).__name__}"
  return {
    "key": variable.name,
    "kind": "environment",
    "label": variable.label,
    "group": variable.group,
    "env": variable.name,
    "value": value,
    "is_set": value is not None,
    "secret": variable.secret,
    "source": 'env' if _is_in_env(variable.name) else 'default',
    "description": variable.description,
    "why": variable.why,
    "default_text": variable.default_text,
    "docs": variable.docs,
    "warning": _variable_warning(variable),
    "editable": False,
  }


def _variable_warning(variable: ServerVariable) -> Optional[str]:
  try:
    return variable.warning() if variable.warning else None
  except Exception as e:
    return f"error: {type(e).__name__}"


def describe_all() -> list:
  """The settings of Admin → Settings: not those edited in other admin pages"""
  user_names = _user_names()
  return [describe(key, user_names) for key, definition in DEFINITIONS.items() if not definition.edited_in]


def describe_groups() -> list:
  return [group._asdict() for group in GROUPS]


def describe_server() -> list:
  described = [describe_server_variable(v) for v in SERVER_VARIABLES]
  return [d for v, d in zip(SERVER_VARIABLES, described) if not v.deprecated or d.get("is_set")]


def stored_secrets():
  """The encrypted values of the settings, for backend/encryption.py"""
  from .models import Setting
  from .encryption import StoredSecret
  for row in Setting.query.all():
    definition = DEFINITIONS.get(row.key)
    if definition is None:
      continue
    value = (row.value or {}).get('value')
    def replacer(path, row=row):
      def replace(encrypted):
        data = json.loads(json.dumps(row.value))
        target = data
        for part in path[:-1]:
          target = target[part]
        target[path[-1]] = {ENCRYPTED: encrypted}
        row.value = data
      return replace
    if definition.type is Records and isinstance(value, list):
      labels = {f.name: f.label for f in definition.fields}
      for i, record in enumerate(value):
        for name, v in (record or {}).items():
          if isinstance(v, dict) and ENCRYPTED in v:
            yield StoredSecret('setting', f"{row.key}: {record.get(definition.record_key) or i + 1}, {labels.get(name, name)}", v[ENCRYPTED], replacer(['value', i, name]))
    elif isinstance(value, dict) and ENCRYPTED in value:
      yield StoredSecret('setting', row.key, value[ENCRYPTED], replacer(['value']))


def plaintext_secrets():
  """(label, plaintext, replace) for secret settings saved before they were encrypted"""
  from .models import Setting
  for row in Setting.query.all():
    definition = DEFINITIONS.get(row.key)
    value = (row.value or {}).get('value')
    if definition is not None and definition.secret and isinstance(value, str) and value:
      def replace(encrypted, row=row):
        row.value = {"value": {ENCRYPTED: encrypted}}
      yield row.key, value, replace
