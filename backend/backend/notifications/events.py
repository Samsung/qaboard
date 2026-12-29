"""
Telling admins when things happen on the server: a project is created, someone signs up or signs in for the first
time... by email, Telegram or a webhook. Configured in Admin → Settings → Notifications (`notifications.rules`).

The events are the audit log's (backend/audit_actions.py), and a few named after them (DERIVED, e.g. a first sign-in):
a new audit action can be notified with no change here. Rules pick events with patterns: `project.create`, `auth.*`.

Sent once the transaction that recorded the event commits (audit.on_commit), in a thread: never in the way of the
request, never for changes that were rolled back. No delivery state, no retries: a channel that fails raises, and
the failure is logged (one rule failing doesn't stop the others).
"""
import fnmatch
import logging
import threading
from html import escape
from typing import Iterable, List, Optional

logger = logging.getLogger(__name__)

CHANNELS = ('email', 'telegram', 'webhook')
TIMEOUT = 10

def _meta(event: dict) -> dict:
  return event.get("meta") or {}


# Events that are audit events with something more, e.g. auth.login with meta.first_login: {name: (label, category, test)}
DERIVED = {
  'auth.first_login': ("Signed in for the first time", 'sign_in', lambda e: e["action"] == 'auth.login' and bool(_meta(e).get("first_login"))),
  # requests the admins decide: to use QA-Board (sign_in/access.py), for more storage (api/quotas.py) but a member's.
  # Not the `quiet` ones: accounts held by auth.signups_per_day, past the day's first (sign_in/signup_limits.py)
  'access_request.to_admins': ("Asked the admins for access", 'access',
                               lambda e: e["action"] in ('access_request.create', 'access_request.update') and _meta(e).get("kind") == 'instance'
                               and not _meta(e).get("quiet")),
  'quota_request.to_admins': ("Asked the admins for more storage", 'storage',
                              lambda e: e["action"] == 'quota_request.create' and _meta(e).get("subject") != 'member'),
  # feedback by kind (backend/feedback.py), e.g. problems to the team's chat, ideas by email
  'feedback.problem': ("Reported a problem", 'feedback', lambda e: e["action"] == 'feedback.send' and _meta(e).get("kind") == 'problem'),
  'feedback.idea': ("Suggested an idea", 'feedback', lambda e: e["action"] == 'feedback.send' and _meta(e).get("kind") == 'idea'),
}

# Feedback from the web app's button (backend/feedback.py), emailed to the admins. Added to the rules servers had saved
# by the migration that brought feedback (alembic/versions/e8a0c2d4f6b8_feedback_notifications.py).
FEEDBACK_RULE = {"id": 'default-feedback', "name": "Feedback", "events": ['feedback.*'],
                 "channel": 'email', "emails": ['admins'], "chat_ids": [], "bot_token": None, "url": None, "bearer_token": None, "enabled": True}

# The rules of servers whose admins saved none: what admins were told before notifications.rules, and feedback
DEFAULT_RULES = [
  {"id": 'default-requests', "name": "Requests for the admins", "events": ['access_request.to_admins', 'quota_request.to_admins'],
   "channel": 'email', "emails": ['admins'], "chat_ids": [], "bot_token": None, "url": None, "bearer_token": None, "enabled": True},
  FEEDBACK_RULE,
]

# Before notifications.rules, a webhook told about access requests: still read from the environment, as a rule
LEGACY_WEBHOOK_ENV = 'QABOARD_ACCESS_REQUEST_WEBHOOK'


def event_names() -> List[str]:
  """Every event a rule can pick"""
  from ..audit_actions import ACTIONS
  return sorted([*ACTIONS, *DERIVED])


def label_of(name: str) -> str:
  from ..audit_actions import ACTIONS
  if name in DERIVED:
    return DERIVED[name][0]
  action = ACTIONS.get(name)
  return action.label if action else name


def names_of(event: dict) -> List[str]:
  """The names of an audit event (serialized, audit.serialize): its action, and the derived events it is"""
  return [event["action"], *(name for name, (_, _, test) in DERIVED.items() if test(event))]


def matches(patterns: Iterable[str], name: str) -> bool:
  return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def event_options() -> List[dict]:
  """What the admin form offers to pick: every event, by audit log category, then a pattern per kind of event"""
  from ..audit_actions import ACTIONS, CATEGORIES
  def category(name):
    return ACTIONS[name].category if name in ACTIONS else DERIVED[name][1]
  options = [{"value": name, "label": label_of(name), "group": CATEGORIES[category(name)].label} for name in event_names()]
  category_of = {category.label: i for i, category in enumerate(CATEGORIES.values())}
  options.sort(key=lambda o: (category_of.get(o["group"], len(category_of)), o["label"]))
  prefixes = sorted({name.split('.')[0] for name in event_names()})
  return options + [{"value": f"{prefix}.*", "label": f"Any {prefix}.* event", "group": "Patterns"} for prefix in prefixes]


def check_rules(rules: list):
  """Definition.check of notifications.rules: raises ValueError with a sentence for people"""
  known = event_names()
  for rule in rules:
    for pattern in rule.get('events') or []:
      if not any(fnmatch.fnmatchcase(n, pattern) for n in known):
        raise ValueError(f"({rule.get('name')}): no event is called {pattern!r}, e.g. project.create, auth.signup, auth.first_login, auth.*")


def legacy_rule() -> Optional[dict]:
  """The webhook of $QABOARD_ACCESS_REQUEST_WEBHOOK, deprecated: Admin → Settings → Server warns about it"""
  import os
  url = (os.environ.get(LEGACY_WEBHOOK_ENV) or '').strip()
  if not url:
    return None
  return {"id": 'env-access-request-webhook', "name": f"${LEGACY_WEBHOOK_ENV}", "events": ['access_request.to_admins'],
          "channel": 'webhook', "url": url, "bearer_token": None, "emails": [], "chat_ids": [], "bot_token": None, "enabled": True}


def rules() -> List[dict]:
  from ..settings import setting
  found = [r for r in setting('notifications.rules') or [] if r.get('enabled', True)]
  legacy = legacy_rule()
  return found + ([legacy] if legacy else [])


# Rendering

def _user_ref(user_id):
  """A user's public id, else (older users, or it can't be read) their integer id"""
  try:
    from ..models import User
    from ..public_ids import ref_of
    user = User.query.get(int(user_id))
    return ref_of(user) if user is not None else user_id
  except Exception:
    return user_id


def link_of(event: dict) -> Optional[str]:
  from ..config import qaboard_url
  from urllib.parse import quote, urljoin
  base = qaboard_url.rstrip('/')
  # the page people were on: a path on this server (feedback.clean_page)
  if event.get("action") == 'feedback.send' and _meta(event).get("page"):
    return urljoin(f"{base}/", _meta(event)["page"])
  if event.get("target_type") == 'user' and event.get("target_id"):
    # links name users by their public id (docs/design/public-ids.md), else (older users) their integer id
    ref = event.get("target_public_id") or _user_ref(event['target_id'])
    return f"{base}/admin/users/{ref}"
  if event.get("target_type") == 'quota':
    return f"{base}/admin/storage/quotas"
  if event.get("project_id"):
    return f"{base}/{quote(event['project_id'], safe='/')}"
  return None


def feedback_text(name: str, event: dict, test: bool = False) -> str:
  """Feedback (backend/feedback.py): its first words in the subject, who wrote, the message, then what the page knew"""
  from ..settings import app_name
  meta = _meta(event)
  message = str(meta.get("message") or '')
  first = message.strip().splitlines()[0] if message.strip() else ''
  first = first if len(first) <= 70 else first[:70].rstrip() + '…'
  lines = [f"[{app_name()}] {'Test: ' if test else ''}{label_of(name)}" + (f": {first}" if first else '')]
  sender = event.get("target_label") or event.get("actor_label") or 'someone'
  if meta.get("email"):
    lines.append(f"From {sender} <{meta['email']}>")
  else:
    lines.append(f"From {sender}" + ('' if meta.get("contact", True) else ", who would rather not be contacted"))
  if event.get("project_id"):
    lines.append(f"Project: {event['project_id']}")
  link = link_of(event)
  if link:
    lines.append(f"Page: {link}")
  lines += ['', message, '']
  context = meta.get("context") or {}
  details = [
    ("Page title", context.get("title")),
    ("Version", context.get("version")),
    ("Browser", event.get("user_agent")),
    ("Window", context.get("viewport")),
    ("Theme", context.get("theme")),
    ("Time zone", context.get("timezone")),
  ]
  lines += [f"{label}: {value}" for label, value in details if value]
  errors = context.get("errors") or []
  if errors:
    lines.append("Errors on the page, latest last:")
    lines += [f"- {e.get('message')}" + (f" ({e['at']})" if e.get('at') else '') for e in errors]
  return '\n'.join(lines).rstrip()


def text_of(name: str, event: dict, test: bool = False) -> str:
  """One or a few lines, for chats and email subjects (the first line)"""
  from ..settings import app_name
  if event.get("action") == 'feedback.send':
    return feedback_text(name, event, test)
  target = f": {event['target_label']}" if event.get("target_label") else ''
  lines = [f"[{app_name()}] {'Test: ' if test else ''}{label_of(name)}{target}"]
  actor = event.get("actor_label")
  if actor and actor != event.get("target_label"):
    lines.append(f"By {actor}")
  if event.get("project_id") and event["project_id"] != event.get("target_label"):
    lines.append(f"Project: {event['project_id']}")
  if _meta(event).get("message"):
    lines.append(f"Message: {_meta(event)['message']}")
  if _meta(event).get("note"):
    lines.append(str(_meta(event)["note"]))
  link = link_of(event)
  if link:
    lines.append(link)
  return '\n'.join(lines)


# Channels: each raises when it fails

class NotConfigured(RuntimeError):
  """A channel the server can't use, e.g. emails without an SMTP server: logged without a traceback"""


def admin_emails() -> List[str]:
  """The active human admins' emails (or <user name>@email.domain)"""
  from .mail import recipient_for, email_settings
  from ..sign_in.access import reviewers
  settings = email_settings()
  return [r for r in (recipient_for(u.user_name, u.email, settings) for u in reviewers()) if r]


def email_recipients(rule: dict) -> List[str]:
  """`admins`, user names and emails => emails"""
  from .mail import recipient_for, email_settings, is_email
  settings = email_settings()
  to = []
  for who in rule.get('emails') or []:
    if who == 'admins':
      to += admin_emails()
    else:
      to.append(who.strip() if is_email(who) else recipient_for(who, None, settings))
  return [t for t in dict.fromkeys(to) if t]


def send_email(rule: dict, name: str, event: dict, text: str, test: bool = False):
  """One email per recipient: they don't see each other's address"""
  from .mail import send_email as send, email_settings
  settings = email_settings()
  if not settings.enabled:
    raise NotConfigured("Emails are not configured: set the SMTP server in Admin → Settings → Email")
  to = email_recipients(rule)
  if not to:
    raise RuntimeError(f"No email address for {', '.join(rule.get('emails') or [])}")
  # feedback: answering the email answers who wrote, when they said the admins can (backend/feedback.py)
  reply_to = _meta(event).get("email") if event.get("action") == 'feedback.send' else None
  if reply_to:
    text = f"{text}\n\nReply to this email to answer them."
  html = '<p>' + escape(text).replace('\n', '<br>') + '</p>'
  failed = []
  for address in to:
    try:
      send(address, text.splitlines()[0], html, text, settings=settings,
           headers={'X-QABoard-Notification': name, 'X-QABoard-Project': event.get("project_id"), 'Reply-To': reply_to})
    except Exception as e:
      failed.append(f"{address}: {type(e).__name__}: {e}")
  if failed:
    raise RuntimeError(f"Not sent to {len(failed)} of {len(to)}: {'; '.join(failed)}")


TELEGRAM_MAX = 4096


def send_telegram(rule: dict, name: str, event: dict, text: str, test: bool = False):
  import requests
  # Telegram refuses longer messages, e.g. long feedback
  if len(text) > TELEGRAM_MAX:
    text = text[:TELEGRAM_MAX - 1] + '…'
  for chat_id in rule.get('chat_ids') or []:
    response = requests.post(f"https://api.telegram.org/bot{rule['bot_token']}/sendMessage", timeout=TIMEOUT,
                             json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True})
    if not response.ok:
      # the URL has the token: say what Telegram answered, not the request
      raise RuntimeError(f"Telegram refused the message to {chat_id}: {response.status_code} {response.text[:300]}")


def send_webhook(rule: dict, name: str, event: dict, text: str, test: bool = False):
  """POSTs {"text", "event", "label", "audit": the audit event, "test"}: `text` is what Slack, Mattermost or Teams' incoming webhooks show"""
  import requests
  headers = {"Authorization": f"Bearer {rule['bearer_token']}"} if rule.get('bearer_token') else {}
  response = requests.post(rule['url'], timeout=TIMEOUT, headers=headers,
                           json={"text": text, "event": name, "label": label_of(name), "audit": event, **({"test": True} if test else {})})
  response.raise_for_status()


SENDERS = {'email': send_email, 'telegram': send_telegram, 'webhook': send_webhook}


def send(rule: dict, name: str, event: dict, test: bool = False):
  """Sends one event with one rule. Raises when it fails."""
  SENDERS[rule['channel']](rule, name, event, text_of(name, event, test), test)


def sample(rule: dict, actor_label: str):
  """(name, event) to test a rule with: the latest of the last 1000 audit events it matches, else a made-up one"""
  from ..audit import serialize
  from ..models import AuditEvent
  patterns = rule.get('events') or []
  for row in AuditEvent.query.order_by(AuditEvent.id.desc()).limit(1000):
    event = serialize(row)
    name = next((n for n in reversed(names_of(event)) if matches(patterns, n)), None)
    if name is not None:
      return name, event
  name = next((n for n in event_names() if matches(patterns, n)), 'project.create')
  return name, {"id": None, "created_at": None, "actor_kind": 'user', "actor_label": actor_label, "action": name,
                "target_type": None, "target_id": None, "target_label": "(an example)", "project_id": None, "changes": {}, "meta": {}}


def send_test(rule: dict, actor_label: str) -> dict:
  """Sends a rule's test now, in the request: raises when it fails. What was sent: {event, text}"""
  name, event = sample(rule, actor_label)
  send(rule, name, event, test=True)
  return {"event": name, "label": label_of(name), "text": text_of(name, event, test=True)}


def deliveries(events: List[dict], all_rules: List[dict]):
  """(rule, name, event) to send: an event matched by several of its names (auth.login, auth.first_login) is sent once per rule"""
  for event in events:
    for rule in all_rules:
      name = next((n for n in reversed(names_of(event)) if matches(rule.get('events') or [], n)), None)
      if name is not None:
        yield rule, name, event


def send_all(events: List[dict]):
  """Sends the events with the rules that match them. A rule that fails is logged: the others are still sent."""
  for rule, name, event in deliveries(events, rules()):
    try:
      send(rule, name, event)
    except NotConfigured as e:
      logger.warning("Notification %r of %s not sent: %s", rule.get('name'), name, e)
    except Exception:
      logger.exception("Notification %r (%s) of %s failed", rule.get('name'), rule.get('channel'), name,
                       extra={"notification": rule.get('name'), "event": name})


def _in_thread(events: List[dict]):
  from backend.database import db_session
  try:
    send_all(events)
  finally:
    # this thread's session (scoped per greenlet/thread), used to read the settings
    db_session.remove()


def dispatch(events: List[dict]):
  """Called after commits (audit.on_commit) with the audit events created by the transaction"""
  if not events:
    return
  # Not a daemon: scripts (qaboard-admin) wait for their notifications before they exit. Requests are bounded by TIMEOUT.
  threading.Thread(target=_in_thread, args=(events,), name='notifications').start()
