"""
Users' files on hosts of their own, QABOARD_FILES_URL (docs/design/user-content-host.md, phase 2): another domain than
the web app's serves the files under /s/, so that an HTML page anyone uploads never has the app's address.

QABOARD_FILES_URL is a base, e.g. https://files.example.org: each project's files are at
https://<label>.files.example.org/s/<path>, an origin of their own. A page of one project can't read another's files
through the browser of whoever opens it, whatever it opens: the app sends each file to its project's host, never to
the page's (label_of). The label is a keyed hash: it says nothing of the project, and doesn't change with its name.

The files hosts never see the app's session (another site), and ignore cookies and Authorization meant for it. Who
reads private files there is in a cookie of that host only (__Host-, HttpOnly, SameSite=Lax), signed, for one user's app
session and one host:
1. Without it, the files host sends the browser to the same file on the app's host (/s/<path>: the URL people share).
2. The app's host checks the session (or asks to sign in) and the user's access, then sends the browser to
   <label host>/_auth?token=<a minute, for this user and host>&next=/s/<path>.
3. The files host checks the token, sets the cookie and sends the browser to /s/<path>: the token never stays in the
   address bar.
The cookie lasts COOKIE_LIFETIME, renewed when past half of it while it's used (long-open reports keep loading), never
past its app session (backend/sign_in/sessions.py), which each request checks: signing out of QA-Board, or a session
ended by an admin or expired, ends the files hosts' cookies too. Each request also checks that its user can read the
file (api/files.py authorize_files): removing access works at once.
Public files need no cookie. Tokens and cookies are signed with QABOARD_FILES_SECRET, else a key derived from the app's.
nginx (services/nginx/snippets/qaboard-files-host.conf) tells the backend the host's label (QABOARD_FILES_HOST: clients
can't set it).
"""
import base64
import hashlib
import hmac
import os
import time
from datetime import timezone
from typing import NamedTuple, Optional
from urllib.parse import quote, urlencode, urlsplit

COOKIE_LIFETIME = 7 * 24 * 3600  # seconds, renewed while used
SIGN_IN_LIFETIME = 60  # seconds: the token of /_auth only takes the browser from the app's host to the files host
VERSION = '1'
LABEL_LENGTH = 16  # base32 characters (80 bits), what services/nginx/files-host.sh accepts
# What nginx sets on the files hosts' requests to the backend: a uwsgi param, which clients can't set
NGINX_LABEL = 'QABOARD_FILES_HOST'
# The endpoints the files hosts reach: nginx's checks of a file, of a file in a project's bucket, and /_auth
ENDPOINTS = {'authorize_files', 'object_location', 'files_host_sign_in'}


def files_url() -> Optional[str]:
  """
  QABOARD_FILES_URL without its trailing slash, or None when unset or not an http(s) URL of a host without a path
  (as services/nginx/files-host.sh reads it)
  """
  url = os.environ.get('QABOARD_FILES_URL', '').strip().rstrip('/')
  parts = urlsplit(url)
  if parts.scheme not in ('http', 'https') or not parts.hostname or parts.path or parts.query or parts.fragment:
    return None
  return url


def host_url(label: str) -> str:
  """The URL of a project's files host: the label, then QABOARD_FILES_URL's host"""
  parts = urlsplit(files_url())
  return f"{parts.scheme}://{label}.{parts.netloc.lower()}"


def registrable_domain(host: str) -> str:
  """
  The domain blocklists and cookies treat as one site: 'files.example.com' => 'example.com', 'a.example.co.uk' =>
  'example.co.uk'. An approximation of the Public Suffix List: two labels, three under a short second-level one.
  """
  labels = host.lower().rstrip('.').split('.')
  size = 3 if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in ('ac', 'co', 'com', 'edu', 'gov', 'net', 'org', 'ne', 'or') else 2
  return '.'.join(labels[-size:])


def same_site(url: str, other: str) -> bool:
  """Whether two URLs' hosts share their registrable domain"""
  a, b = urlsplit(url).hostname or '', urlsplit(other).hostname or ''
  return bool(a) and bool(b) and registrable_domain(a) == registrable_domain(b)


def _secret() -> bytes:
  secret = os.environ.get('QABOARD_FILES_SECRET', '').strip()
  if secret:
    return secret.encode()
  from backend.flask_app import app
  key = app.secret_key if isinstance(app.secret_key, bytes) else str(app.secret_key).encode()
  # its own key: what it signs can't be anything else signed with the app's
  return hmac.new(key, b'qaboard files host tokens', hashlib.sha256).digest()


def _mac(purpose: str, payload: str) -> bytes:
  return hmac.new(_secret(), f"{purpose}|{payload}".encode('utf-8', 'surrogateescape'), hashlib.sha256).digest()


def scope_of(path: str) -> str:
  """
  Who decides who reads the file at `path` (normalized), and so which host serves it: its project (the projects of a
  folder sub-projects share), the folder of QABOARD_LOGIN_RESTRICTED_YAML, the Unix permissions' root, or nobody
  ('public'). Of the file and of where its symlinks lead: a symlink to another project's file isn't served by this one's host.
  """
  from .config import files_unix_permissions_roots
  from .files import longest_prefix
  from .api.files import file_restriction
  scopes = []
  for candidate in dict.fromkeys((path, os.path.realpath(path))):
    restriction = file_restriction(candidate)
    if restriction is None:
      scope = 'public'
    elif restriction[0] == 'projects':
      scope = 'projects:' + ','.join(sorted(str(p) for p in restriction[2]))
    else:
      scope = f'paths:{restriction[1]}'
    root = longest_prefix(candidate, {r: r for r in files_unix_permissions_roots})
    scopes.append(f'{scope}|unix:{root}' if root else scope)
  return ' '.join(dict.fromkeys(scopes))


def label_of(path: str) -> str:
  """The host label of the file at `path` (normalized): the same for all the files of a project, and DNS-safe"""
  digest = _mac('label', scope_of(path))
  return base64.b32encode(digest).decode().lower()[:LABEL_LENGTH]


class Signed(NamedTuple):
  """What a sign-in token or a cookie says: who, in which app session (its id), until when (Unix time)"""
  user_id: int
  session_id: int
  expires: int


def _sign(purpose: str, user_id: int, session_id: int, label: str, expires: int) -> str:
  payload = f"{VERSION}.{int(expires)}.{int(user_id)}.{int(session_id)}.{label}"
  return f"{payload}.{base64.urlsafe_b64encode(_mac(purpose, payload)).rstrip(b'=').decode()}"


def _read(purpose: str, value: Optional[str], label: str) -> Optional[Signed]:
  """What a value signed for `purpose` and the host `label` says, expired or not, else None"""
  parts = (value or '').split('.')
  if len(parts) != 6 or parts[0] != VERSION or not all(p.isdigit() for p in parts[1:4]) or parts[4] != label:
    return None
  expected = base64.urlsafe_b64encode(_mac(purpose, '.'.join(parts[:5]))).rstrip(b'=').decode()
  if not hmac.compare_digest(parts[5], expected):
    return None
  return Signed(int(parts[2]), int(parts[3]), int(parts[1]))


def _now(now: Optional[float]) -> int:
  return int(now if now is not None else time.time())


def mint_sign_in(user_id: int, session_id: int, label: str, now: Optional[float] = None) -> str:
  """The token of /_auth: takes `user_id`, signed in with the app session `session_id`, to the host `label`"""
  return _sign('sign-in', user_id, session_id, label, _now(now) + SIGN_IN_LIFETIME)


def read_sign_in(token: Optional[str], label: str) -> Optional[Signed]:
  return _read('sign-in', token, label)


def mint_cookie(user_id: int, session_id: int, label: str, now: Optional[float] = None, until: Optional[float] = None) -> str:
  """The host's cookie: COOKIE_LIFETIME, never past `until` (when its app session ends)"""
  expires = _now(now) + COOKIE_LIFETIME
  return _sign('cookie', user_id, session_id, label, min(expires, int(until)) if until is not None else expires)


def read_cookie(value: Optional[str], label: str) -> Optional[Signed]:
  return _read('cookie', value, label)


def app_session(user_id: int, session_id: int):
  """The app session (models.UserSession) a token or cookie was made in, if it's still active and the user's, else None"""
  from backend.database import db_session
  from .models import UserSession
  from .sign_in import sessions
  row = db_session.get(UserSession, session_id)
  if row is None or row.user_id != user_id or sessions.status(row) != 'active':
    return None
  return row


def cookie_name() -> str:
  """__Host-: only this host, over HTTPS, at /. Plain HTTP (tests, trials) can't have it"""
  return '__Host-qaboard-files' if (files_url() or '').startswith('https://') else 'qaboard-files'


def set_cookie(user_id: int, session, label: str) -> str:
  """The Set-Cookie header of the files host `label` for `user_id` in the app session `session` (a UserSession)"""
  from werkzeug.http import dump_cookie
  ends = session.expires_at if session.expires_at.tzinfo else session.expires_at.replace(tzinfo=timezone.utc)
  value = mint_cookie(user_id, session.id, label, until=ends.timestamp())
  max_age = max(0, int(value.split('.')[1]) - int(time.time()))
  return dump_cookie(cookie_name(), value, max_age=max_age, path='/', secure=cookie_name().startswith('__Host-'), httponly=True, samesite='Lax')


def file_url(path: str, query: str = '') -> str:
  """/s/<path>?<query>, as the files hosts and the app's host serve it"""
  url = f"/s{quote(path.encode('utf-8', 'surrogateescape'))}"
  return f"{url}?{query}" if query else url


def link(path: str, user_id: Optional[int], session_id: Optional[int] = None, query: str = '') -> str:
  """
  Where the app's host sends the browser that opens the file at `path`: its host's /_auth to sign `user_id` in (in
  their app session `session_id`), else the file there
  """
  label = label_of(path)
  target = file_url(path, query)
  if user_id is None or session_id is None:
    return host_url(label) + target
  return f"{host_url(label)}/_auth?{urlencode({'token': mint_sign_in(user_id, session_id, label), 'next': target})}"


def host_label(request) -> str:
  """The label of the files host the request came to (nginx says), else ''"""
  return request.environ.get(NGINX_LABEL) or ''


def on_files_host(request) -> bool:
  return bool(host_label(request))


def resolve_actor():
  """
  Who reads on a files host (actor.resolve_actor): the user of its valid cookie, whose app session is still active, else
  nobody. Never the app's cookies or Authorization. g.files_cookie: the Set-Cookie that renews it, when past half its life.
  """
  from flask import g, request, jsonify
  from .actor import Actor
  g.actor, g.files_cookie = Actor(), None
  if request.endpoint not in ENDPOINTS:
    return jsonify({"error": "Not found", "reason": "not-found"}), 404
  label = host_label(request)
  found = read_cookie(request.cookies.get(cookie_name()), label)
  if found is None or found.expires < time.time():
    return None
  from backend.database import db_session
  from .models import User
  session = app_session(found.user_id, found.session_id)
  user = db_session.get(User, found.user_id) if session is not None else None
  if user is not None and user.is_active and user.status != 'pending':
    g.actor = Actor(user)
    if found.expires - time.time() < COOKIE_LIFETIME / 2:
      g.files_cookie = set_cookie(user.id, session, label)
  return None
