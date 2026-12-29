"""
Confirming the emails of local sign-ups (`auth.signup_verify_email`).

With it, sign-up asks for an email, creates the account with the status `unverified`, and emails a link to
/verify-email?token=<token>, with the page they were signing in to (`&next=`, e.g. `qa auth login`'s /device?code=...):
it's opened later, often in another tab, and its "Sign in" goes back there. The account can't sign in until the link
is opened: then `users.verified_email` holds the address, and the account gets the status the access policy gives a
verified email (active, or pending for an admin).
Confirmed emails count like a directory's (identities.verified_emails): for the `domains` access policy,
$QABOARD_ADMINS and groups' email rules. Only while the account's email is still the one confirmed.

- Tokens are signed with the server's SECRET_KEY (itsdangerous), for an account and its email, and expire after
  LINK_MAX_AGE. They're not stored: opening a link again, once confirmed, changes nothing.
- Links use QABOARD_URL, never the request's Host header: someone signing up with another person's email could have
  the link sent to their own host, open it, and own a "verified" account with that email.
- The browser that signed up continues signed in once the email is confirmed, in it or elsewhere (a phone's mail
  app): it sent the password, the link proves the email. The signed session cookie remembers the account
  (`remember`), and the verify page or the sign-up form, which asks while it waits, sign it in (`signed_up_here`).
  Once: a copy of the cookie is worth nothing after the account's first sign-in, or once its password changed.
  Another browser opening the link only confirms the email: it doesn't know the password.
- Users who lost the email sign in: with the right password, they're told to confirm their email and can ask for
  the link again (`resend`), at most every RESEND_EVERY.
- Signing up with an email that has an account answers like any other sign-up, so nobody learns who has an account.
  The email's owner is told instead (`send_taken`). The new account is saved without the email (it's in
  `data.signup_email`, TYPED_EMAIL): it takes the user name, signing in to it says to confirm the email, and nothing
  confirms it, unless the email got free when they ask for the link again.
- Accounts never confirmed don't keep their user name and email forever: a sign-up that wants them deletes them once
  their link expired (`release_stale`). They never signed in: nothing else refers to them.
"""
import datetime
import hmac
import logging
import os
import re
import threading
import time
from html import escape
from typing import Any, Optional
from urllib.parse import urlencode

from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

from ..settings import setting
from ..tokens import utcnow

logger = logging.getLogger(__name__)


UNVERIFIED = 'unverified'
LINK_MAX_AGE = datetime.timedelta(days=2)
RESEND_EVERY = datetime.timedelta(minutes=2)
SALT = 'qaboard-email-verification'
MAX_NEXT_LENGTH = 2000
# users.data: the email they typed, when it had an account
TYPED_EMAIL = 'signup_email'
# emails to one account per day (UTC), saying that someone signed up with its email
TAKEN_PER_DAY = 3
COUNT_TAKEN = 'signups_with_a_taken_email'
# in the session cookie: the account this browser signed up
SESSION_KEY = 'signup'


def public_url() -> Optional[str]:
  return (os.environ.get('QABOARD_URL') or '').strip().rstrip('/') or None


def unavailable_reason() -> Optional[str]:
  """Why emails can't be confirmed, or None"""
  from ..notifications.mail import email_enabled
  if not email_enabled():
    return "this server can't send emails (Admin → Settings → Email)"
  if not public_url():
    return "QABOARD_URL isn't set: links in emails need the server's address"
  return None


def required() -> bool:
  """Whether local sign-ups must confirm their email"""
  return bool(setting('auth.signup_verify_email'))


def _serializer():
  from backend.flask_app import app
  secret: Any = app.secret_key  # always set (backend/flask_app.py)
  return URLSafeTimedSerializer(secret, salt=SALT)


def make_token(user) -> str:
  return _serializer().dumps({"u": user.id, "e": (user.email or '').lower()})


def is_verified(user) -> bool:
  """Whether the account's current email is the one confirmed"""
  verified = getattr(user, 'verified_email', None)
  return bool(verified and user.email and verified.lower() == user.email.lower())


def return_page(next_url) -> Optional[str]:
  """
  The page of the app to sign in to after opening the link, or None: a path of ours (/device?code=...), like the web
  app's safeNext. Never a URL: the link is on QABOARD_URL, and browsers drop tabs and newlines ("/<tab>/host").
  """
  if not isinstance(next_url, str) or len(next_url) > MAX_NEXT_LENGTH:
    return None
  if not next_url.startswith('/') or next_url.startswith('//') or '\\' in next_url or any(ord(c) < 0x20 or ord(c) == 0x7f for c in next_url):
    return None
  if next_url == '/' or re.match(r'^/login(?:[/?#]|$)', next_url):
    return None
  return next_url


def link(user, next_url: Optional[str] = None) -> str:
  url = f"{public_url()}/verify-email?token={make_token(user)}"
  page = return_page(next_url)
  return f"{url}&{urlencode({'next': page})}" if page else url


def account_with_email(email: Optional[str]):
  """An account that has this email, confirmed or not. Emails that only differ by their case are the same mailbox."""
  from sqlalchemy import func
  from ..models import User
  return User.query.filter(func.lower(User.email) == email.lower()).order_by(User.id).first() if email else None


def email_of(user) -> Optional[str]:
  """The email an unconfirmed account signed up with, also when it had an account: answers must not tell"""
  return user.email or (user.data or {}).get(TYPED_EMAIL)


def send(user, next_url: Optional[str] = None):
  """
  Emails the link, in the background, or tells the owner of the email when it has another account. Saves when: the
  caller commits. `next_url`: where to sign in to, after
  """
  from ..settings import app_name
  user.email_verification_sent_at = utcnow()
  if not user.email:
    email = email_of(user)
    owner = account_with_email(email)
    if owner is not None:
      return send_taken(owner)
    # it got free since, e.g. an older sign-up nobody confirmed
    user.email = email
    user.data = {k: v for k, v in (user.data or {}).items() if k != TYPED_EMAIL}
  url = link(user, next_url)
  name = app_name()
  hours = int(LINK_MAX_AGE.total_seconds() // 3600)
  text = (f"Hi {user.full_name or user.user_name},\n\n"
          f"Confirm your email to start using your {name} account ({user.user_name}):\n{url}\n\n"
          f"The link works for {hours} hours. If you didn't create this account, ignore this email.")
  html = (f"<p>Hi {escape(user.full_name or user.user_name)},</p>"
          f"<p>Confirm your email to start using your {escape(name)} account (<strong>{escape(user.user_name)}</strong>):</p>"
          f"<p><a href=\"{escape(url)}\">Confirm my email</a></p>"
          f"<p>Or open this link: {escape(url)}</p>"
          f"<p>The link works for {hours} hours. If you didn't create this account, ignore this email.</p>")
  deliver(user.email, f"{name}: confirm your email", html, text)


def send_taken(owner):
  """
  Tells the owner of an email that someone signed up with it, at most TAKEN_PER_DAY times a day. Nothing that was typed in
  the form is in the email: it would be a way to write to people.
  """
  from .. import limits
  from ..settings import app_name
  if owner.kind != 'human' or limits.count(COUNT_TAKEN, str(owner.id)) > TAKEN_PER_DAY:
    return
  name, url = app_name(), f"{public_url()}/login"
  if owner.status == UNVERIFIED:
    subject = f"{name}: confirm your email"
    what = (f"An account is already waiting for this email to be confirmed: {owner.user_name}. If it's yours, open the link we "
            "sent you then, or sign in with its password to get a new one.")
    otherwise = f"If it isn't, don't open that link: after {LINK_MAX_AGE.days} days you can sign up again."
  else:
    from . import password_reset
    subject = f"{name}: you already have an account"
    what = f"You already have an account with this email: {owner.user_name}. "
    if owner.status == 'disabled':
      what += "It's disabled: ask an admin if you need it back."
    else:
      what += "Sign in with it."
      if password_reset.offered():
        what += " If you don't remember your password, the sign-in page has \"Forgot your password?\"."
    otherwise = "If it wasn't you, ignore this email: nothing changed."
  intro = f"Someone, maybe you, just signed up to {name} with this email."
  text = f"Hi {owner.user_name},\n\n{intro} {what}\n\n{url}\n\n{otherwise}"
  html = (f"<p>Hi {escape(owner.user_name)},</p><p>{escape(intro)} {escape(what)}</p>"
          f"<p><a href=\"{escape(url)}\">Sign in</a>: {escape(url)}</p><p>{escape(otherwise)}</p>")
  deliver(owner.email, subject, html, text)


def deliver(to, subject, html, text):
  """In the background: SMTP servers can take seconds. Tests replace it."""
  threading.Thread(target=_send, args=(to, subject, html, text), name='verify-email', daemon=True).start()


def _send(to, subject, html, text):
  from ..notifications.mail import send_email
  try:
    send_email(to, subject, html, text, headers={'X-QABoard-Notification': 'verify-email'})
  except Exception as e:
    logger.warning("Could not send the email to confirm %s: %s: %s", to, type(e).__name__, e)


def remember(user):
  """This browser signed up the account, with its password: it continues signed in once the email is confirmed"""
  from flask import session
  from .password_reset import fingerprint
  session[SESSION_KEY] = {"u": user.id, "at": int(time.time()), "f": fingerprint(user)}


def signed_up_here():
  """The account this browser signed up, while its link works, if it never signed in and has the same password. Else None"""
  from flask import session
  from backend.database import db_session
  from ..models import User
  from .password_reset import fingerprint
  saved = session.get(SESSION_KEY)
  if not isinstance(saved, dict) or not isinstance(saved.get('u'), int) or not isinstance(saved.get('at'), int):
    return None
  if time.time() - saved['at'] > LINK_MAX_AGE.total_seconds():
    return None
  user = db_session.get(User, saved['u'])
  if user is None or user.last_login_at is not None:
    return None
  if not isinstance(saved.get('f'), str) or not hmac.compare_digest(saved['f'], fingerprint(user)):
    return None
  return user


def forget():
  from flask import session
  session.pop(SESSION_KEY, None)


def can_resend(user, now=None) -> bool:
  sent = getattr(user, 'email_verification_sent_at', None)
  return sent is None or (now or utcnow()) - sent >= RESEND_EVERY


class VerificationError(Exception):
  def __init__(self, reason: str, message: str):
    super().__init__(message)
    self.reason = reason
    self.message = message


def confirm(token: str):
  """
  The account whose email the token confirms, now confirmed, with the status the access policy gives it (pending
  beyond auth.signups_per_day: signup_limits.hold). Raises
  VerificationError. Doesn't commit.
  """
  from backend.database import db_session
  from ..models import User
  from .access import initial_status
  try:
    data = _serializer().loads(token or '', max_age=int(LINK_MAX_AGE.total_seconds()))
  except SignatureExpired:
    raise VerificationError('link_expired', "This link expired: sign in with your user name and password to get a new one.")
  except BadSignature:
    raise VerificationError('link_invalid', "This link isn't valid: copy the whole link from the email, or sign in to get a new one.")
  user = db_session.get(User, data.get('u')) if isinstance(data, dict) and isinstance(data.get('u'), int) else None
  if user is None or not user.email or user.email.lower() != data.get('e'):
    raise VerificationError('link_invalid', "This link is for an account or an email that changed since: sign in to get a new one.")
  if user.status == 'disabled':
    raise VerificationError('user_disabled', "This account is disabled. Ask a QA-Board admin if you need it back.")
  was_unverified = user.status == UNVERIFIED
  user.verified_email = user.email
  if was_unverified:
    user.status = initial_status(user.email)
    # counted by auth.signups_per_day now that it can sign in
    from .signup_limits import hold
    hold(user, 'local')
    # the `qa` commands they ran before signing up, as this name, are theirs (backend/usage.py)
    from ..usage import claim_events
    claim_events(user)
  return user, was_unverified


def release_stale(user_name: Optional[str], email: Optional[str]) -> bool:
  """
  Deletes the accounts never confirmed whose link expired, that have this user name or email, so that a new sign-up
  can take them. Whether any was. Doesn't commit.
  """
  from sqlalchemy import func, or_
  from backend.database import db_session
  from ..models import User
  from ..search import escape_like
  rules = []
  if user_name:
    rules.append(User.user_name.ilike(escape_like(user_name), escape='\\'))
  if email:
    rules.append(func.lower(User.email) == email.lower())
  if not rules:
    return False
  expired = utcnow() - LINK_MAX_AGE
  stale = (User.query
           .filter(User.status == UNVERIFIED, User.kind == 'human', or_(*rules))
           .filter(func.coalesce(User.email_verification_sent_at, User.created_date) < expired)
           .all())
  released = False
  for user in stale:
    try:
      with db_session.begin_nested():
        db_session.delete(user)
        db_session.flush()
      released = True
      logger.info("Deleted the account %s: its email was never confirmed", user.user_name)
    except Exception as e:
      # e.g. an admin added it to a project meanwhile: it stays
      logger.warning("Could not delete the unconfirmed account %s: %s", user.user_name, type(e).__name__)
  return released


def discard_unconfirmed(user):
  """
  For sign-ins that find accounts by user name (LDAP, SAML, OIDC's match_users: username): an account whose email was
  never confirmed is someone's sign-up, not proof of who has the name. It's deleted, and the sign-in creates the
  account as if there were none. Returns the user, or None once deleted. Doesn't commit.
  """
  if user is None or user.status != UNVERIFIED:
    return user
  from backend.database import db_session
  logger.info("Deleted the account %s, whose email was never confirmed: a sign-in method says who has this name", user.user_name)
  db_session.delete(user)
  db_session.flush()
  return None
