"""
Secrets of projects and folders, for their integrations (models/ProjectSecret, api/project_secrets.py; design:
docs/rfcs/project-integrations-and-secrets.md, step 1). Owners set them in the project's Admin → Secrets; a webhook
or a Jenkins job of the integrations names one `${secrets.NAME}`, and the server sends its value.

A secret goes where its owners said, and nowhere else:
1. The browser never sees a value: it leaves `${secrets.NAME}` in what it sends (webapp/src/templates.js), the server
   substitutes it when it sends the request.
2. Only integrations of the project's qaboard.yaml from its reference branch use secrets, never a branch's or a
   batch's: anyone who can push a branch could otherwise send `${secrets.TOKEN}` to their own Jenkins job.
   The request the browser sent must be what the web app makes from one of them (`rebuild`).
3. Only in the places that integration has them: the request is rebuilt from its template, the browser's values
   filling its other `${...}`, never substituted. A branch named `x${secrets.TOKEN}` stays that text.
4. Only to the hosts listed with the secret, and a request with secrets follows no redirect (api/integrations.py).
5. Never back: the answer passed to the browser has the values replaced (`scrub`).

Folders: a secret of `group/` is used by its projects, unless they (or a closer folder) have one of the same name.
"""
import re
import base64
import logging
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import quote, quote_plus

from . import encryption
from .clock import utcnow

logger = logging.getLogger(__name__)

NAME = re.compile(r'[A-Z][A-Z0-9_]{0,63}')
# how the web app leaves a secret in what it sends, and how integrations name it (spaces allowed there)
SENT = re.compile(r'\$\{secrets\.([A-Z][A-Z0-9_]{0,63})\}')
REFERENCE = re.compile(r'\s*secrets\s*\.\s*([A-Z][A-Z0-9_]{0,63})\s*')
HOST = re.compile(r'(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*')
MIN_VALUE = 4
MAX_VALUE = 8 * 1024
MAX_HOSTS = 20
MAX_NOTE = 500
MAX_PER_SCOPE = 100
# what the server matches against integrations' templates: requests people send with a click
MAX_TEXT = 16 * 1024
MAX_EXPRESSIONS = 32
REDACTED = '[secret]'


class SecretError(Exception):
  def __init__(self, message: str, status: int = 400, reason: str = 'invalid_secret'):
    super().__init__(message)
    self.message = message
    self.status = status
    self.reason = reason


# ---- where secrets apply

def scopes_of(project_id: str) -> List[str]:
  """The project, then its folders, closest first: group/repo/sub => [group/repo/sub, group/repo, group]"""
  parts = project_id.strip('/').split('/')
  return ['/'.join(parts[:n]) for n in range(len(parts), 0, -1)]


def rows_for(project_id: str):
  """The secrets a project can use, by name: its own, else its closest folder's"""
  from .models import ProjectSecret
  scopes = scopes_of(project_id)
  rows = ProjectSecret.query.filter(ProjectSecret.scope.in_(scopes)).all()
  rank = {scope: n for n, scope in enumerate(scopes)}
  chosen: Dict[str, Any] = {}
  for row in sorted(rows, key=lambda r: rank[r.scope]):
    chosen.setdefault(row.name, row)
  return chosen


def listed(project_id: str) -> List[Dict[str, Any]]:
  """What people see of the secrets of a project or folder: its own and those it inherits, never their values"""
  from .models import ProjectSecret
  scopes = scopes_of(project_id)
  rows = ProjectSecret.query.filter(ProjectSecret.scope.in_(scopes)).all()
  rank = {scope: n for n, scope in enumerate(scopes)}
  used: Set[str] = set()
  result = []
  for row in sorted(rows, key=lambda r: (rank[r.scope], r.name)):
    result.append({**describe(row), "inherited": row.scope != project_id, "overridden": row.name in used})
    used.add(row.name)
  return sorted(result, key=lambda s: (s["name"], s["inherited"], -len(s["scope"])))


def _user_name(user_id) -> Optional[str]:
  if user_id is None:
    return None
  from .models import User
  user = User.query.get(user_id)
  return user.user_name if user else None


def _iso(date) -> Optional[str]:
  return f"{date.isoformat()}Z" if date else None


def describe(row) -> Dict[str, Any]:
  return {
    "name": row.name, "scope": row.scope, "hosts": list(row.hosts or []), "note": row.note,
    "created_at": _iso(row.created_at), "created_by": _user_name(row.created_by_id),
    "updated_at": _iso(row.updated_at), "updated_by": _user_name(row.updated_by_id),
    "last_used_at": _iso(row.last_used_at), "last_used_by": _user_name(row.last_used_by_id),
  }


# ---- changes by owners

def clean_name(name: Any) -> str:
  if not isinstance(name, str) or not NAME.fullmatch(name):
    raise SecretError("The name is in capitals, digits and underscores, starting with a letter, e.g. JENKINS_TOKEN (64 characters at most).")
  return name


def clean_hosts(hosts: Any) -> List[str]:
  if isinstance(hosts, str):
    hosts = [h for h in re.split(r'[\s,]+', hosts) if h]
  if not isinstance(hosts, list) or not hosts:
    raise SecretError("Which hosts may get it? Send `hosts`, e.g. [\"jenkins.example.com\"]: the server sends the secret to them only.")
  cleaned = []
  for host in hosts:
    if not isinstance(host, str) or not HOST.fullmatch(host.strip().lower().rstrip('.')):
      raise SecretError(f"{host!r} isn't a host name: give the exact host, like jenkins.example.com, without https:// nor a path, port or wildcard.")
    host = host.strip().lower().rstrip('.')
    if host not in cleaned:
      cleaned.append(host)
  if len(cleaned) > MAX_HOSTS:
    raise SecretError(f"At most {MAX_HOSTS} hosts.")
  return cleaned


def clean_value(value: Any) -> str:
  if not isinstance(value, str) or len(value) < MIN_VALUE:
    raise SecretError(f"The value has at least {MIN_VALUE} characters.")
  if len(value) > MAX_VALUE:
    raise SecretError(f"The value has at most {MAX_VALUE // 1024} KB.")
  if '${' in value:
    raise SecretError("The value can't contain \"${\".")
  return value


def save(scope: str, body: Dict[str, Any], user) -> Tuple[Any, bool, Dict[str, Any]]:
  """
  Creates or changes the secret `body['name']` of a project or folder: {name, value?, hosts, note?}. Without `value`,
  an existing secret keeps its own. Returns (row, created, what changed for the audit log). The caller commits.
  """
  from backend.database import db_session
  from .models import ProjectSecret
  name = clean_name(body.get('name'))
  hosts = clean_hosts(body.get('hosts'))
  note = body.get('note')
  if note is not None and not isinstance(note, str):
    raise SecretError("`note` is text.")
  note = (note or '').strip()[:MAX_NOTE] or None
  row = ProjectSecret.query.filter(ProjectSecret.scope == scope, ProjectSecret.name == name).with_for_update().one_or_none()
  created = row is None
  if created:
    if 'value' not in body:
      raise SecretError(f"{name} is a new secret: send its `value`.")
    if ProjectSecret.query.filter(ProjectSecret.scope == scope).count() >= MAX_PER_SCOPE:
      raise SecretError(f"{scope} has {MAX_PER_SCOPE} secrets already: remove some first.")
  value = clean_value(body['value']) if 'value' in body and body['value'] is not None else None
  if created and value is None:
    raise SecretError(f"{name} is a new secret: send its `value`.")
  try:
    encrypted = encryption.encrypt(value) if value is not None else None
  except encryption.NoEncryptionKey as e:
    raise SecretError(f"The server can't encrypt secrets: {e}. Ask its admins (Admin → Settings → Security).", 503, 'no_encryption_key')
  now = utcnow()
  user_id = getattr(user, 'id', None)
  if created:
    row = ProjectSecret(scope=scope, name=name, value_encrypted=encrypted, hosts=hosts, note=note,
                        created_by_id=user_id, created_at=now, updated_by_id=user_id, updated_at=now)
    db_session.add(row)
    return row, True, {"hosts": hosts, "note": note}
  changes = {}
  if list(row.hosts or []) != hosts:
    changes["hosts"] = [list(row.hosts or []), hosts]
  if row.note != note:
    changes["note"] = [row.note, note]
  if encrypted is not None:
    changes["value"] = "changed"
    row.value_encrypted = encrypted
  row.hosts, row.note = hosts, note
  row.updated_by_id, row.updated_at = user_id, now
  return row, False, changes


def delete(scope: str, name: str):
  """The secret removed, None if there was none. The caller commits."""
  from backend.database import db_session
  from .models import ProjectSecret
  row = ProjectSecret.query.filter(ProjectSecret.scope == scope, ProjectSecret.name == name).one_or_none()
  if row is not None:
    db_session.delete(row)
  return row


def stored_secrets():
  """For `qaboard-admin encryption rotate` and its status (backend/encryption.py)"""
  from .models import ProjectSecret
  for row in ProjectSecret.query.all():
    def replace(value, row=row):
      row.value_encrypted = value
    yield encryption.StoredSecret('project_secret', f"Secret {row.name} of {row.scope}", row.value_encrypted, replace)


# ---- using them

def sends_secrets(value: Any) -> bool:
  """Whether what the browser sent names a secret"""
  if isinstance(value, str):
    return '${secrets.' in value
  if isinstance(value, dict):
    return any(sends_secrets(v) for v in value.values())
  if isinstance(value, list):
    return any(sends_secrets(v) for v in value)
  return False


class NoMatch(Exception):
  pass


_ESCAPES = {'n': '\n', 't': '\t', 'r': '\r', 'b': '\b', 'f': '\f', 'v': '\v', '0': '\0'}

def _unescape(text: str, i: int) -> Tuple[str, int]:
  """The character of the escape at text[i] (after its backslash) and the escape's length, like templates.js"""
  c = text[i] if i < len(text) else None
  if c is None:
    return '\\', 0
  if c == 'u' and text[i + 1:i + 2] == '{':
    end = text.find('}', i)
    digits, length = text[i + 2:end], end - i + 1
  elif c in ('u', 'x'):
    length = 5 if c == 'u' else 3
    digits = text[i + 1:i + length]
  else:
    return _ESCAPES.get(c, c), 1
  if not re.fullmatch(r'[0-9a-fA-F]+', digits or '') or int(digits, 16) > 0x10FFFF:
    raise NoMatch("invalid escape")
  return chr(int(digits, 16)), length


def _expression_end(template: str, start: int) -> int:
  depth = 0
  i = start
  while i < len(template):
    c = template[i]
    if c in ('"', "'"):
      i += 1
      while i < len(template) and template[i] != c:
        i += 2 if template[i] == '\\' else 1
    elif c == '{':
      depth += 1
    elif c == '}':
      if depth == 0:
        return i
      depth -= 1
    i += 1
  raise NoMatch("a ${ is not closed")


def parts_of(template: str) -> List[Tuple[str, str]]:
  """A template's parts, like the web app reads them: ('text', t), ('secret', NAME) or ('value', expression)"""
  parts: List[Tuple[str, str]] = []
  text = ''
  i = 0
  while i < len(template):
    c = template[i]
    if c == '\\':
      char, length = _unescape(template, i + 1)
      text += char
      i += length + 1
    elif c == '$' and template[i + 1:i + 2] == '{':
      end = _expression_end(template, i + 2)
      if text:
        parts.append(('text', text))
        text = ''
      expression = template[i + 2:end]
      secret = REFERENCE.fullmatch(expression)
      parts.append(('secret', secret.group(1)) if secret else ('value', expression))
      i = end + 1
    else:
      text += c
      i += 1
  if text:
    parts.append(('text', text))
  return parts


def _rebuild_text(template: str, value: str, secrets: Dict[str, str], used: Set[str]) -> str:
  if '${' not in template and '\\' not in template:
    if template != value:
      raise NoMatch("different text")
    return value
  if len(value) > MAX_TEXT:
    raise NoMatch("too long")
  parts = parts_of(template)
  # consecutive values are one: what the browser filled them with is sent as it is
  merged: List[Tuple[str, str]] = []
  for kind, content in parts:
    if kind == 'value' and merged and merged[-1][0] == 'value':
      continue
    merged.append((kind, content))
  if sum(kind == 'value' for kind, _ in merged) > MAX_EXPRESSIONS:
    raise NoMatch("too many templates")
  pattern = ''.join(
    re.escape(content) if kind == 'text' else re.escape(f'${{secrets.{content}}}') if kind == 'secret' else '(.*?)'
    for kind, content in merged
  )
  match = re.fullmatch(pattern, value, re.DOTALL)
  if not match:
    raise NoMatch("not made from this template")
  groups = iter(match.groups())
  rebuilt = []
  for kind, content in merged:
    if kind == 'text':
      rebuilt.append(content)
    elif kind == 'secret':
      if content not in secrets:
        raise SecretError(f"No secret {content}: owners add it in the project's Admin → Secrets.", 400, 'secret_missing')
      used.add(content)
      rebuilt.append(secrets[content])
    else:
      rebuilt.append(next(groups))
  return ''.join(rebuilt)


def rebuild(template: Any, value: Any, secrets: Dict[str, str], used: Set[str], ignore: Iterable[str] = ()) -> Any:
  """
  `value`, what the browser sent, if the web app makes it from `template`, an integration's (its `webhook`, its
  `jenkins`), with the secrets the template names substituted where it names them. Raises NoMatch otherwise.
  `ignore`: keys the browser adds (Jenkins' `project` and `wait`), kept as sent.
  """
  if isinstance(template, dict):
    if not isinstance(value, dict):
      raise NoMatch("not an object")
    ignored = {k: value[k] for k in ignore if k in value}
    keys = set(value) - set(ignored)
    if keys != set(template):
      raise NoMatch("different keys")
    return {**{k: rebuild(template[k], value[k], secrets, used) for k in template}, **ignored}
  if isinstance(template, list):
    if not isinstance(value, list) or len(value) != len(template):
      raise NoMatch("different lists")
    return [rebuild(t, v, secrets, used) for t, v in zip(template, value)]
  if isinstance(template, str):
    if not isinstance(value, str):
      raise NoMatch("not text")
    return _rebuild_text(template, value, secrets, used)
  if template != value or type(template) is not type(value):
    raise NoMatch("different values")
  return value


def names_in(template: Any) -> Set[str]:
  """The secrets a template names"""
  if isinstance(template, str):
    try:
      return {content for kind, content in parts_of(template) if kind == 'secret'} if '${' in template else set()
    except NoMatch:
      return set()
  if isinstance(template, dict):
    return set().union(*(names_in(v) for v in template.values())) if template else set()
  if isinstance(template, list):
    return set().union(*(names_in(v) for v in template)) if template else set()
  return set()


@dataclass
class Resolved:
  # what to send, secrets substituted
  value: Any
  # the rows of the secrets it uses, by name
  rows: Dict[str, Any]
  # the integration it came from (its text, for the audit log)
  integration: Dict[str, Any]

  @property
  def values(self) -> List[str]:
    return [encryption.decrypt(row.value_encrypted) for row in self.rows.values()]

  def check_host(self, host: Optional[str]):
    """Rule 4: every secret it uses may go to that host"""
    host = (host or '').lower().rstrip('.')
    for name, row in self.rows.items():
      if host not in (row.hosts or []):
        raise SecretError(
          f"The secret {name} is only sent to {', '.join(row.hosts or []) or 'no host'}, not to {host or 'this URL'}: "
          "owners add hosts in the project's Admin → Secrets.", 403, 'secret_host')

  def mark_used(self, user):
    now = utcnow()
    for row in self.rows.values():
      row.last_used_at, row.last_used_by_id = now, getattr(user, 'id', None)


def resolve(project_id: str, value: Any, trusted: Iterable[Dict[str, Any]], kind: str, ignore: Iterable[str] = ()) -> Resolved:
  """
  What to send for `value`, a `kind` ('webhook', 'jenkins') the browser sent with ${secrets.X} in it, made from one
  of the `trusted` integrations. Raises SecretError: refused (not from a trusted integration), or a secret missing.
  """
  rows = rows_for(project_id)
  integrations = [i for i in trusted if isinstance(i, dict) and isinstance(i.get(kind), (dict, list))]
  for integration in integrations:
    template = integration[kind]
    names = names_in(template)
    if not names:
      continue
    try:
      # the values are decrypted only for the templates that need them
      secrets = {name: encryption.decrypt(rows[name].value_encrypted) for name in names if name in rows}
    except encryption.UnknownKey as e:
      raise SecretError(f"A secret of {project_id} can't be decrypted: {e}", 500, 'secret_unreadable')
    used: Set[str] = set()
    try:
      rebuilt = rebuild(template, value, secrets, used, ignore=ignore)
    except NoMatch:
      continue
    return Resolved(rebuilt, {name: rows[name] for name in used}, integration)
  raise SecretError(
    "Only the integrations of the project's qaboard.yaml, from its reference branch, use secrets: this one isn't "
    "there, or the web app didn't make this request from it.", 403, 'secret_untrusted_source')


def scrub(content: bytes, values: Iterable[str], auth: Optional[Tuple[str, str]] = None) -> bytes:
  """Rule 5: what an answer passed back to the browser says of the secrets, replaced (echoes, errors that quote the request)"""
  forms: Set[str] = set()
  for value in values:
    if not value or len(value) < MIN_VALUE:
      continue
    forms |= {value, quote(value, safe=''), quote(value), quote_plus(value)}
  if auth is not None:
    forms.add(base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode())
  # the longest first: a form can contain another
  for form in sorted(forms, key=len, reverse=True):
    content = content.replace(form.encode(), REDACTED.encode())
  return content


def scrub_text(text: str, values: Iterable[str]) -> str:
  return scrub(text.encode(), values).decode(errors='replace')
