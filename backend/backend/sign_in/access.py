"""
Who gets an account (`auth.access_policy`), and the requests of users waiting for an admin.
Admins hear about new requests through notifications (backend/notifications/events.py: the event
access_request.to_admins, emailed to the admins by default). Requesters get an email when an admin decides.
"""
import logging
import threading
from html import escape
from typing import Optional

from ..settings import setting
from ..tokens import utcnow, iso
from .profiles import avatar_url

logger = logging.getLogger(__name__)


def initial_status(email: Optional[str]) -> str:
  """active or pending, for a user signing in for the first time"""
  policy = setting('auth.access_policy')
  if policy == 'open':
    return 'active'
  if policy == 'domains' and email and '@' in email:
    domain = email.rsplit('@', 1)[1].strip().lower()
    allowed = {d.strip().lower().lstrip('@') for d in setting('auth.allowed_email_domains') or []}
    if domain in allowed:
      return 'active'
  return 'pending'


def pending_request(user):
  from ..models import AccessRequest
  return (AccessRequest.query
          .filter(AccessRequest.user_id == user.id, AccessRequest.kind == 'instance', AccessRequest.status == 'pending')
          .order_by(AccessRequest.id.desc()).first())


def request_access(user, message: str = ''):
  """
  The user's pending request, created if needed. Added to the database session: the caller commits.
  Audited when new, or when the user says why: the admins are told (notifications' access_request.to_admins).
  """
  from backend.database import db_session
  from ..audit import audit
  from ..models import AccessRequest
  request_row = pending_request(user)
  is_new = request_row is None
  if is_new:
    request_row = AccessRequest(user_id=user.id, kind='instance', message='', status='pending', created_at=utcnow())
    db_session.add(request_row)
  if message:
    request_row.message = message[:2000]
  if is_new or message:
    from .signup_limits import request_meta
    who = f"{user.full_name} ({user.user_name})" if user.full_name and user.full_name != user.user_name else user.user_name
    audit('access_request.create' if is_new else 'access_request.update', 'user', user.id, who, user=user, meta={
      "kind": 'instance', **({"email": user.email} if user.email else {}), **({"message": request_row.message} if request_row.message else {}),
      # accounts held by auth.signups_per_day: one notification a day, not one each
      **request_meta(user, is_new),
    })
  return request_row


def decide(user, status: str, by=None):
  """
  When an admin sets a user's status to active or disabled: their pending requests to use QA-Board are approved or
  denied, and they're told. Also those left pending while the account was already active, so none stays listed.
  """
  from ..models import AccessRequest
  rows = (AccessRequest.query
          .filter(AccessRequest.user_id == user.id, AccessRequest.kind == 'instance', AccessRequest.status == 'pending')
          .order_by(AccessRequest.id.desc()).all())
  if not rows:
    return None
  for row in rows:
    row.status = 'approved' if status == 'active' else 'denied'
    row.decided_at = utcnow()
    row.decided_by_id = by.id if by is not None else None
  request_row = rows[0]
  text, html = decision_email(user, request_row.status == 'approved')
  from ..settings import app_name
  notify(text, subject=f"{app_name()}: your access request", to_user=user, html=html)
  return request_row


def decision_email(user, approved: bool) -> tuple:
  """What users read when an admin decides on their account: (text, html). Approved, where to sign in and what next."""
  from ..settings import app_name
  name = app_name()
  hello = f"Hi {user.full_name or user.user_name},"
  if not approved:
    text = f"{hello}\n\nYour request to use {name} was denied. Ask an admin of {name} if you think it's a mistake."
    return text, '<p>' + escape(text).replace('\n', '<br>') + '</p>'
  url = server_url()
  where = f"Sign in at {url}" if url else f"Sign in to {name}"
  cli = f"qa auth login --server {url}" if url else "qa auth login"
  # with the site's packages, like the web app's snippets (web.cli_requirements)
  install = "pip install " + " ".join(['qaboard', *[r for r in setting('web.cli_requirements') or [] if r != 'qaboard']])
  text = (f"{hello}\n\nAn admin approved your {name} account ({user.user_name}). {where}: your home page says how to send your first results.\n\n"
          f"To send results from your computer, install qa ({install}), then sign in from your terminal: {cli}")
  html = (f"<p>{escape(hello)}</p>"
          f"<p>An admin approved your {escape(name)} account (<strong>{escape(user.user_name)}</strong>). "
          + (f"<a href=\"{escape(url)}\">Sign in</a>: your home page says how to send your first results.</p>" if url else f"{escape(where)}: your home page says how to send your first results.</p>")
          + f"<p>To send results from your computer, install <code>qa</code> (<code>{escape(install)}</code>), then sign in from your terminal: <code>{escape(cli)}</code></p>")
  return text, html


def reviewers():
  """The admins who review requests: active, human"""
  from ..models import User
  from ..admins import active_admins
  return active_admins(User.kind == 'human')


def server_url() -> Optional[str]:
  """The web app's address, for links in emails (QABOARD_URL), else None"""
  import os
  return (os.environ.get('QABOARD_URL') or '').strip().rstrip('/') or None


def public_url() -> str:
  return server_url() or 'QA-Board'


def notify(text: str, subject: str, to_user=None, to_users=(), html: Optional[str] = None):
  """
  Emails people about their requests, or those they decide (not the admins: notifications do), in the background.
  `html`: the email's HTML, else the text's.
  """
  from ..notifications.mail import email_enabled, is_email
  if not email_enabled():
    return
  recipients = []
  for user in [to_user, *to_users]:
    if user is not None and is_email(user.email) and user.email not in recipients:
      recipients.append(user.email)
  if recipients:
    threading.Thread(target=_send, args=(text, subject, recipients, html), name='access-notify', daemon=True).start()


def _send(text, subject, recipients, html=None):
  from ..notifications.mail import send_email
  html = html or '<p>' + escape(text).replace('\n', '<br>') + '</p>'
  for to in recipients:
    try:
      send_email(to, subject, html, text, headers={'X-QABoard-Notification': 'access-request'})
    except Exception as e:
      logger.warning("Could not email %s about a request: %s: %s", to, type(e).__name__, e)


def with_users(query):
  """A query of access requests, with what `serialize` says of their users: in one more query, not one per request"""
  from sqlalchemy.orm import selectinload
  from ..models import AccessRequest, User
  # not their `data`, everything the directory knows about them
  return query.options(selectinload(AccessRequest.user).load_only(User.public_id, User.user_name, User.full_name, User.email, User.profile))


def serialize(request_row) -> dict:
  user = request_row.user
  return {
    "id": request_row.id, "public_id": request_row.public_id,
    "kind": request_row.kind,
    "message": request_row.message,
    "status": request_row.status,
    "created_at": iso(request_row.created_at),
    "decided_at": iso(request_row.decided_at),
    # project requests: which project, which role
    "project": request_row.resource_id,
    "role": request_row.role,
    "user": {"id": user.id, "public_id": user.public_id, "user_name": user.user_name, "full_name": user.full_name, "email": user.email, "avatar_url": avatar_url(user)} if user else None,
  }
