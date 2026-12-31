"""
The first admin of a new server, and local passwords.

A new server, without accounts yet, offers the setup page (/setup in the web app): it creates the first admin, a local
account, for whoever has the setup token. The server prints the token in its logs, and `qaboard-admin setup-token`
shows it: only the people who run the server know it, not whoever reaches the new server first. Until the setup is
done, local sign-up is refused: the first account is the admin's.

The environment can do it instead, for automated installs:
- QABOARD_ADMIN_PASSWORD (or QABOARD_ADMIN_PASSWORD_FILE, e.g. a Docker or Kubernetes secret) creates the local admin
  QABOARD_ADMIN_USER (default: admin) when the server starts without admins. Later changes don't change the password.
- QABOARD_SETUP_TOKEN chooses the setup token, else it's derived from the server's SECRET_KEY: every replica agrees.
- QABOARD_SETUP=off turns the setup page off: admins then come from QABOARD_ADMINS or `qaboard-admin create-admin`.
- QABOARD_SETUP_PROFILE answers the setup page's question, who uses the server (PROFILES), and is its default there.
"""
import logging
import os
import re
import hmac
import hashlib
import secrets
from functools import cache
from typing import Any, Optional, Tuple

logger = logging.getLogger(__name__)


MIN_PASSWORD_LENGTH = 8
# what the setup creates by default, and QABOARD_ADMIN_PASSWORD
DEFAULT_ADMIN_USER = 'admin'


def password_problem(password) -> Optional[str]:
  """Why a password chosen by an admin or at setup isn't good enough, else None"""
  if not isinstance(password, str) or not password:
    return "Choose a password."
  if len(password) < MIN_PASSWORD_LENGTH:
    return f"Passwords need at least {MIN_PASSWORD_LENGTH} characters."
  if len(password) > 1024:
    return "This password is too long."
  return None


def user_name_format_problem(user_name) -> Optional[str]:
  """
  Why no new local account can have this user name, whoever has it, else None. A user name is also the user's own
  namespace, the first part of their projects' ids (projects.personal_namespace): no spaces, no `.` or `..`, no
  emails (`@`).
  """
  if not isinstance(user_name, str) or not user_name.strip():
    return "Choose a user name."
  if user_name != user_name.strip() or any(c.isspace() for c in user_name):
    return "User names can't have spaces."
  # service accounts are named like ci[bot] or group/repo/ci[bot] (backend/service_accounts.py)
  if any(c in user_name for c in '[]/'):
    return "User names can't have [, ] or /."
  # people see project ids: an email there would be everyone's to read
  if '@' in user_name:
    return "User names can't have @: they name your projects, which others see. Don't use your email."
  if user_name in ('.', '..') or '\0' in user_name:
    return "Choose another user name: it names your projects, like alice/my-project."
  if len(user_name) > 100:
    return "This user name is too long."
  # look-alikes of another account's name: letters of other alphabets, invisible characters
  if not re.fullmatch(r'[A-Za-z0-9._-]+', user_name):
    return "User names only have letters (a-z), digits, -, _ and ."
  return None


def user_name_problem(user_name) -> Optional[str]:
  """Why a new local account can't have this user name, else None. Same rules as sign-up (api/auth.py)."""
  from .models import User
  from .search import escape_like
  if problem := user_name_format_problem(user_name):
    return problem
  # "ALICE" next to "alice" would be confusing, and look like an admin from $QABOARD_ADMINS
  if User.query.filter(User.user_name.ilike(escape_like(user_name), escape='\\')).first():
    return "This user name is already taken."
  return None


def is_namespace(user_name) -> bool:
  """Whether a group or an organization has this name, in any case: no one signs up as them, their projects aren't theirs"""
  from .models import Namespace
  from .search import escape_like
  return Namespace.query.filter(Namespace.path.ilike(escape_like(user_name), escape='\\')).first() is not None


def email_problem(email) -> Optional[str]:
  from sqlalchemy import func
  from .models import User
  if not email:
    return None
  if not isinstance(email, str) or '@' not in email or len(email) > 320:
    return "This email doesn't look right."
  if User.query.filter(func.lower(User.email) == email.lower()).first():
    return "Another account has this email."
  return None


def generate_password() -> str:
  """For admins to give to the people they create accounts for: 16 letters and digits, easy to copy"""
  alphabet = 'abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789'
  return ''.join(secrets.choice(alphabet) for _ in range(16))


# ——— The setup page ———

def setup_enabled() -> bool:
  from .settings import env_flag
  return env_flag(os.environ.get('QABOARD_SETUP', 'on'))


@cache
def _a_person_query():
  """Each page's /api/v1/config makes it: built once"""
  from sqlalchemy import select
  from .models import User
  return select(User.id).where(User.kind == 'human').limit(1)


def setup_open() -> bool:
  """Whether the setup page can create the first admin: a new server, without any account yet"""
  if not setup_enabled():
    return False
  from .database import db_session
  return db_session.execute(_a_person_query()).first() is None


def setup_token() -> str:
  """xxxx-xxxx-xxxx-xxxx-xxxx-xxxx: 96 bits, the same in every process and replica, that share SECRET_KEY"""
  if os.environ.get('QABOARD_SETUP_TOKEN', '').strip():
    return os.environ['QABOARD_SETUP_TOKEN'].strip()
  from backend.flask_app import app
  secret: Any = app.secret_key  # always set (backend/flask_app.py)
  key = secret.encode() if isinstance(secret, str) else secret
  digest = hmac.new(key, b'qaboard first admin setup token', hashlib.sha256).hexdigest()[:24]
  return '-'.join(digest[i:i + 4] for i in range(0, 24, 4))


def normalize_token(token: str) -> str:
  # people copy it from logs: spaces, dashes and case don't matter for the generated ones
  return ''.join(c for c in token.strip().lower() if c not in '- \t')


def check_setup_token(token) -> bool:
  if not isinstance(token, str) or not token.strip():
    return False
  return hmac.compare_digest(normalize_token(token).encode(), normalize_token(setup_token()).encode())


def setup_url() -> str:
  url = (os.environ.get('QABOARD_URL') or '').rstrip('/')
  return f"{url}/setup" if url else "/setup (on QA-Board's URL)"


def log_setup_token():
  # printed, not logged: it's a message to the admin installing QA-Board, with a secret, never a log record to collect
  print("[setup] QA-Board has no accounts yet. To create the first admin, open", setup_url(), "and enter this setup token:", flush=True)
  print(f"[setup]     {setup_token()}", flush=True)
  print("[setup] `qaboard-admin setup-token` shows it again. Automated installs can set QABOARD_ADMIN_PASSWORD instead.", flush=True)


# What the setup page saves for a new server, unless the admin keeps the open defaults (docs/design/user-management.md,
# Appendix G). The settings' defaults stay what servers did before: upgrades change nothing.
RECOMMENDED_SETTINGS = {
  # projects are created by the members of their namespace; anyone signed in claims a new namespace, or has their own
  'projects.create': 'namespace-members',
  'namespaces.create': 'anyone',
  # only signed-in users see projects, and they need a role to send results or act on runs
  'projects.default_visibility': 'internal',
  'projects.signed_in_role': 'viewer',
}


# What every new server saves when its first admin is created, by the setup page or QABOARD_ADMIN_PASSWORD, whatever
# defaults they chose: safer behaviours that existing servers can't get by default without breaking. The environment
# still wins over them (QABOARD_PROXY_VERIFY_TLS=false, QABOARD_DATA_ROOTS_REQUIRED=false).
NEW_SERVER_SETTINGS = {
  # the image and webhook proxies check certificates
  'web.proxy_verify_tls': True,
  # data folders only inside QABOARD_DATA_ROOTS (backend/data_folders.py)
  'storage.data_roots_required': True,
  # projects' webhooks only reach the internet, and the hosts admins configured (backend/outbound.py)
  'actions.webhooks_private_networks': False,
  # who can't see a project doesn't learn whether it exists, nor who owns it (backend/access/__init__.py)
  'projects.hide_from_outsiders': True,
  # the member pickers find the people who share a project, namespace or group with you, others by their exact name
  # or email: signed-in users can't list the server's users (backend/directory.py)
  'users.directory': 'shared',
  # developers could change what the server does for a project (integrations...) by saying they're on its reference
  # branch. Existing servers' CIs may send results with people's tokens (backend/sender_trust.py)
  'projects.configuration_from': 'verified',
  # any signed-in user would start tasks on the Celery workers that wait for an SSH connection (WebCDE, api/tasks.py)
  'actions.ssh_sessions': False,
}


# Who uses the server, asked by the setup page (QABOARD_SETUP_PROFILE for automated installs): what each saves on top of
# NEW_SERVER_SETTINGS and RECOMMENDED_SETTINGS (it wins over them). Saved once: changing the answer later is changing
# these settings in Admin → Settings.
PROFILES = {
  # one organization, whose runners often share a storage with the server: nothing more
  'one-organization': {},
  # several organizations, or anyone on the internet: nothing is shared unless someone grants it
  'several-organizations': {
    # runs send their files (uploads, buckets): the server reads no folder that clients name (backend/storage.py)
    'storage.shared_folders': False,
    # an input, its metadata and its runs are a namespace's own (backend/inputs/scopes.py); results need a token
    'inputs.shared_by': 'namespace',
    # only the people owners give a role see a project
    'projects.default_visibility': 'private',
    # whoever creates a project would choose what the server calls, builds or runs, with its own network and credentials
    # (backend/server_actions.py)
    'actions.webhooks': False,
    'actions.ci_jobs': False,
    'actions.restore_artifacts': False,
  },
}
DEFAULT_PROFILE = 'one-organization'


def env_profile() -> Tuple[str, Optional[str]]:
  """QABOARD_SETUP_PROFILE: (the profile, None), else (DEFAULT_PROFILE, why the value isn't a profile)"""
  value = os.environ.get('QABOARD_SETUP_PROFILE', '').strip()
  if value and value not in PROFILES:
    return DEFAULT_PROFILE, f"QABOARD_SETUP_PROFILE is \"{value}\": choose {' or '.join(PROFILES)}."
  return value or DEFAULT_PROFILE, None


def save_settings(values: dict, user=None, profile=None):
  """In the current session, audited, as the first admin (or the environment's): the caller commits"""
  from . import settings
  from .audit import audit, system_audit
  meta = {"from": "setup", **({"profile": profile} if profile else {})}
  for key, value in values.items():
    before = settings.setting(key)
    settings.save(key, value, by=user)
    changes = {key: {"from": before, "to": value}}
    if user is not None:
      audit('setting.update', 'setting', key, key, user=user, changes=changes, meta=meta)
    else:
      system_audit('setting.update', label='QABOARD_ADMIN_PASSWORD', target_type='setting', target_id=key, target_label=key,
                   changes=changes, meta=meta)


def save_new_server_settings(user=None, recommended=False, profile=DEFAULT_PROFILE):
  """What a new server saves: NEW_SERVER_SETTINGS, RECOMMENDED_SETTINGS if chosen, the profile's: once each"""
  save_settings({**NEW_SERVER_SETTINGS, **(RECOMMENDED_SETTINGS if recommended else {}), **PROFILES[profile]}, user, profile=profile)


# ——— QABOARD_ADMIN_PASSWORD ———

def env_admin_password() -> Optional[str]:
  path = os.environ.get('QABOARD_ADMIN_PASSWORD_FILE', '').strip()
  if path:
    try:
      with open(path) as f:
        return f.read().rstrip('\r\n') or None
    except OSError as e:
      logger.warning("Could not read QABOARD_ADMIN_PASSWORD_FILE: %s", type(e).__name__)
      return None
  return os.environ.get('QABOARD_ADMIN_PASSWORD') or None


def any_admin() -> bool:
  """Whether an active account is an admin, from the database or $QABOARD_ADMINS"""
  from sqlalchemy import or_
  from .models import User
  from .admins import is_admin, env_admin_candidates
  query = (User.query.filter(User.status == 'active', User.kind == 'human')
           .filter(or_(User.is_admin.is_(True), env_admin_candidates())))
  return any(is_admin(u) for u in query.limit(100))


def create_env_admin() -> Optional[str]:
  """
  With QABOARD_ADMIN_PASSWORD, creates the local admin QABOARD_ADMIN_USER if the server has no admin and no such user.
  Never changes existing accounts: an account someone created with that name doesn't become an admin.
  Returns what it did, for the logs, or None if there was nothing to do. Commits.
  """
  password = env_admin_password()
  if not password:
    return None
  from backend.database import db_session
  from .models import User
  from .admins import is_admin
  from .audit import system_audit
  user_name = (os.environ.get('QABOARD_ADMIN_USER') or DEFAULT_ADMIN_USER).strip()
  existing = User.query.filter(User.user_name == user_name).one_or_none()
  if existing is not None:
    if not is_admin(existing):
      return f"WARNING: QABOARD_ADMIN_PASSWORD is ignored: a user named {user_name} already exists, and isn't an admin"
    return None
  if any_admin():
    return None
  if problem := password_problem(password):
    return f"WARNING: QABOARD_ADMIN_PASSWORD is ignored: {problem}"
  # a typo must not set up the server for one organization when it was meant for several
  profile, problem = env_profile()
  if problem:
    return f"WARNING: QABOARD_ADMIN_PASSWORD is ignored: {problem}"
  from sqlalchemy import text
  # several processes start at once: one creates the admin
  db_session.execute(text("SELECT pg_advisory_xact_lock(hashtext('qaboard-first-admin'))"))
  if User.query.filter(User.user_name == user_name).one_or_none() is not None:
    db_session.rollback()
    return None
  # not a server whose users have no admin yet, e.g. with LDAP accounts
  new_server = User.query.filter(User.kind == 'human').first() is None
  user = new_local_user(user_name, password, is_admin=True)
  system_audit('user.create', label='QABOARD_ADMIN_PASSWORD', target_type='user', target_id=user.id, target_label=user.user_name,
               meta={"login_type": "LOCAL", "is_admin": True, "from": "QABOARD_ADMIN_PASSWORD"})
  if new_server:
    save_new_server_settings(profile=profile)
  db_session.commit()
  return f"Created the admin {user_name}, with the password of QABOARD_ADMIN_PASSWORD"


def new_local_user(user_name: str, password: str, full_name=None, email=None, is_admin=False):
  """An active local account (it's created by an admin, or at setup): added and flushed, the caller commits"""
  from backend.database import db_session
  from .models import User
  from .api.auth import generate_password_hash
  user = User(
    user_name=user_name,
    full_name=full_name or None,
    email=email or None,
    login_type='LOCAL',
    data={},
    password=generate_password_hash(password),
    status='active',
    is_admin=bool(is_admin),
  )
  db_session.add(user)
  db_session.flush()
  # the `qa` commands they ran before having an account, as this name, are theirs (backend/usage.py)
  from .usage import claim_events
  claim_events(user)
  return user


_started = False

def first_start():
  """Once per process, at its first request: QABOARD_ADMIN_PASSWORD, else the setup token in the logs"""
  global _started
  if _started:
    return
  _started = True
  from backend.database import db_session
  try:
    done = create_env_admin()
    if done:
      logger.info(done)
    new_server = setup_open()
    if new_server:
      log_setup_token()
    # only new servers: not a message at every restart
    if done or new_server:
      from .maintainers import log_offer
      log_offer()
  except Exception as e:
    # e.g. the database isn't migrated yet: requests must still work
    db_session.rollback()
    logger.warning("Could not check whether QA-Board needs a first admin: %s: %s", type(e).__name__, e)
