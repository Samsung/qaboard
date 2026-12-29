"""
What people tell the admins from the web app's Feedback button: a problem, an idea, anything else.

It is an audit event, `feedback.send` (backend/audit_actions.py), with the message and what the web app knew of the page
in its `meta`: the notifications admins configure (backend/notifications/events.py) send it like any other event. By
default, and since the migration that added it on servers with saved rules, the admins are emailed (DEFAULT_RULES
there): the email answers to who wrote, when they said the admins can.

The web app sends what it knew, the server keeps the fields it knows, cut to a size: a message isn't a place for logs.
Feedback stays as long as the audit log does (audit.retention_days).
"""
from typing import Optional

from .audit import capped, without_secrets

KINDS = {
  'problem': "Reported a problem",
  'idea': "Suggested an idea",
  'other': "Sent feedback",
}

MAX_MESSAGE = 5000
# a person, per hour: feedback is emailed to every admin
MAX_PER_HOUR = 10

# What the web app sends about the page, and its size: {field: max length}. Other fields are dropped.
CONTEXT_FIELDS = {
  'title': 200,
  'version': 100,
  'viewport': 50,
  'theme': 20,
  'timezone': 60,
  'language': 30,
}
MAX_ERRORS = 5


class FeedbackError(ValueError):
  """A sentence for people"""


def clean_page(page) -> Optional[str]:
  """The path of the page people were on, on this server: never another site's URL, so that links in emails stay here"""
  if not isinstance(page, str) or not page.startswith('/') or page.startswith('//') or '\\' in page:
    return None
  return page[:1000]


def clean_errors(errors) -> list:
  """The last errors the page saw: [{message, at}]"""
  if not isinstance(errors, list):
    return []
  kept = []
  for error in errors[-MAX_ERRORS:]:
    if isinstance(error, dict) and isinstance(error.get('message'), str) and error['message'].strip():
      at = error.get('at')
      kept.append({"message": error['message'][:500], **({"at": at[:40]} if isinstance(at, str) else {})})
  return kept


def clean(body: Optional[dict]) -> dict:
  """What the web app sent => the event's meta. Raises FeedbackError."""
  if not isinstance(body, dict):
    raise FeedbackError("Send JSON: {kind, message}.")
  kind = body.get('kind') or 'other'
  if kind not in KINDS:
    raise FeedbackError(f"kind is one of {', '.join(KINDS)}.")
  message = body.get('message')
  if not isinstance(message, str) or not message.strip():
    raise FeedbackError("Write a few words: what happened, or what you would like.")
  message = message.strip()
  if len(message) > MAX_MESSAGE:
    raise FeedbackError(f"Keep it under {MAX_MESSAGE} characters: the admins can ask you for more.")
  raw_context = value if isinstance(value := body.get('context'), dict) else {}
  context: dict = {key: value[:size] for key, size in CONTEXT_FIELDS.items() if isinstance(value := raw_context.get(key), str) and value}
  errors = clean_errors(raw_context.get('errors'))
  if errors:
    context['errors'] = errors
  project = body.get('project')
  return without_secrets({
    "kind": kind,
    "message": message,
    "contact": body.get('contact') is not False,
    **({"page": page} if (page := clean_page(body.get('page'))) else {}),
    **({"project": capped(project, text=200)} if isinstance(project, str) and project else {}),
    **({"context": context} if context else {}),
  })


def sent_recently(user) -> int:
  """How much feedback the user sent in the last hour"""
  import datetime
  from .models import AuditEvent
  from .tokens import utcnow
  since = utcnow() - datetime.timedelta(hours=1)
  return (AuditEvent.query
          .filter(AuditEvent.actor_user_id == user.id, AuditEvent.action == 'feedback.send', AuditEvent.created_at >= since)
          .count())


def who(user) -> str:
  return f"{user.full_name} ({user.user_name})" if user.full_name and user.full_name != user.user_name else user.user_name


def send(user, body: Optional[dict]):
  """Records the feedback: the caller commits, then the notifications are sent. Raises FeedbackError."""
  from .audit import audit
  meta = clean(body)
  if meta["contact"] and user.email:
    meta["email"] = user.email
  # with the project it was about: the admins filter the audit log by project. Its members don't see it (not project=True)
  return audit('feedback.send', 'user', user.id, who(user), project_id=meta.get('project'), meta=meta)
