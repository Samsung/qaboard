"""
"Forgot your password?" for local accounts (`auth.password_reset`).

People type their user name or email on the sign-in page; if a local account matches, we email it a link to
/reset-password?token=<token>, where they choose a new password. The answer is the same whether or not an account
matches, is local or is disabled: nobody learns which accounts exist.

- **Tokens** are signed with the server's SECRET_KEY (itsdangerous, like email_verification), for an account, and
  expire after LINK_MAX_AGE. They aren't stored: they carry a fingerprint (an HMAC with the SECRET_KEY) of the
  account's email and of its password hash. Setting a password makes a new hash (a new salt, even for the same
  password), so a link works once, and stops working when the password changes in any other way (Settings, an admin,
  another link) or the account's email does.
- **Links** use QABOARD_URL, never the request's Host header: else whoever asks could have the link point to their
  own host, and read the token when its owner opens it.
- **Who gets what**: local accounts with an email, active or waiting for an admin, get the link. Accounts that sign
  in with LDAP, SAML or single sign-on (or whose password sign-in was unlinked) get an email saying QA-Board has no
  password for them: people often don't remember how they sign in, and it tells them where to go. Accounts without an
  email, disabled ones, those whose email isn't confirmed yet (auth.signup_verify_email: they sign up again once their
  link expired), service accounts and unknown names get nothing.
- **Limits**: requests per client address and day (PER_ADDRESS_PER_DAY, beyond: 429, which says nothing about
  accounts), emails per account and day (PER_ACCOUNT_PER_DAY, beyond: the same answer, no email). Counted with
  limits.count. nginx also limits these routes like sign-in (qaboard_sign_in, under /api/v1/user/auth).
- **Resetting** sets the password (first_admin.password_problem, the same hashing as everywhere), and signs the
  account out of every browser. It doesn't sign in: people sign in with the new password, which checks everything
  sign-in checks. API tokens keep working, as when an admin resets a password: revoke them apart.
"""
import datetime
import hashlib
import hmac
import logging
import threading
from html import escape
from typing import Any, List, Optional

from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

from .. import limits
from ..settings import setting
from .email_verification import public_url, unavailable_reason as email_unavailable_reason, UNVERIFIED

logger = logging.getLogger(__name__)


LINK_MAX_AGE = datetime.timedelta(hours=1)
SALT = 'qaboard-password-reset'
# requests from one client address per day (UTC), whatever they ask for
PER_ADDRESS_PER_DAY = 30
# emails to one account per day (UTC)
PER_ACCOUNT_PER_DAY = 3
# accounts that share an email: at most this many get one
MAX_ACCOUNTS = 3
# the counters' names in limits.count
COUNT_ADDRESS = 'password_resets_by_address'
COUNT_ACCOUNT = 'password_resets_by_account'
COUNT_REFUSED = 'password_resets_refused'

# What people see after asking, whatever happened
SENT_MESSAGE = ("If an account matches, we emailed it a link to choose a new password. The link works for 1 hour. "
                "Nothing after a few minutes? Check your spam folder, or ask an admin.")


def enabled() -> bool:
  return bool(setting('auth.password_reset'))


def unavailable_reason() -> Optional[str]:
  """Why reset links can't be sent, or None"""
  return email_unavailable_reason()


def offered() -> bool:
  """Whether the sign-in page offers "Forgot your password?" with an email"""
  return enabled() and unavailable_reason() is None


# ——— Tokens ———

def _serializer():
  from backend.flask_app import app
  secret: Any = app.secret_key  # always set (backend/flask_app.py)
  return URLSafeTimedSerializer(secret, salt=SALT)


def fingerprint(user) -> str:
  """Changes when the account's password or email does"""
  from backend.flask_app import app
  secret: Any = app.secret_key  # always set (backend/flask_app.py)
  key = secret.encode() if isinstance(secret, str) else secret
  message = f"{user.id}\n{(user.email or '').lower()}\n{user.password or ''}".encode()
  return hmac.new(key, message, hashlib.sha256).hexdigest()[:32]


def make_token(user) -> str:
  return _serializer().dumps({"u": user.id, "f": fingerprint(user)})


def link(user) -> str:
  return f"{public_url()}/reset-password?token={make_token(user)}"


class ResetError(Exception):
  def __init__(self, reason: str, message: str):
    super().__init__(message)
    self.reason = reason
    self.message = message


MESSAGES = {
  'link_expired': "This link expired: links work for 1 hour. Ask for a new one on the sign-in page.",
  'link_invalid': "This link isn't valid: copy the whole link from the email, or ask for a new one on the sign-in page.",
  'link_used': "This link was already used, or the password changed since: ask for a new one on the sign-in page.",
  'user_disabled': "This account is disabled. Ask a QA-Board admin if you need it back.",
}


def _error(reason: str) -> ResetError:
  return ResetError(reason, MESSAGES[reason])


def account_for(token):
  """The account a token resets the password of. Raises ResetError."""
  from backend.database import db_session
  from ..models import User
  try:
    data = _serializer().loads(token if isinstance(token, str) else '', max_age=int(LINK_MAX_AGE.total_seconds()))
  except SignatureExpired:
    raise _error('link_expired')
  except BadSignature:
    raise _error('link_invalid')
  user_id = data.get('u') if isinstance(data, dict) else None
  user = db_session.get(User, user_id) if isinstance(user_id, int) else None
  if user is None or not is_local(user) or user.status == UNVERIFIED:
    raise _error('link_invalid')
  if not isinstance(data.get('f'), str) or not hmac.compare_digest(data['f'], fingerprint(user)):
    raise _error('link_used')
  if user.status == 'disabled':
    raise _error('user_disabled')
  return user


def reset(token, password) -> tuple:
  """
  Sets the password of the token's account, and signs it out of every browser. => (user, sessions revoked).
  Raises ResetError, or ValueError(problem) for a password that isn't good enough. Doesn't commit.
  """
  from ..first_admin import password_problem
  from ..api.auth import generate_password_hash
  from .sessions import revoke_all
  user = account_for(token)
  if problem := password_problem(password):
    raise ValueError(problem)
  user.password = generate_password_hash(password)
  return user, revoke_all(user.id)


# ——— Requests ———

def is_local(user) -> bool:
  """Accounts whose password QA-Board knows, and that sign in with it"""
  from .identities import is_unlinked
  return (getattr(user, 'kind', 'human') == 'human' and (user.login_type or '').upper() == 'LOCAL'
          and bool(user.password) and not is_unlinked(user, 'local'))


def matching_accounts(login: str) -> List:
  """The people's accounts with this user name, or else this email"""
  from sqlalchemy import func
  from ..models import User
  login = (login or '').strip()
  if not login or len(login) > 320:
    return []
  user = User.query.filter(User.user_name == login, User.kind == 'human').one_or_none()
  if user is not None:
    return [user]
  if '@' not in login:
    return []
  return User.query.filter(func.lower(User.email) == login.lower(), User.kind == 'human').order_by(User.id).limit(MAX_ACCOUNTS).all()


def what_to_send(user) -> Optional[str]:
  """'link', 'sign_in_method' (accounts without a password in QA-Board) or None"""
  if not user.email or user.status in ('disabled', UNVERIFIED):
    return None
  return 'link' if is_local(user) else 'sign_in_method'


def address_refusal(address):
  """None, or the 429 response when this address asked PER_ADDRESS_PER_DAY times today. Counts this request."""
  if limits.count(COUNT_ADDRESS, address or 'unknown') <= PER_ADDRESS_PER_DAY:
    return None
  from flask import jsonify
  retry_after = limits.seconds_to_tomorrow()
  response = jsonify({
    "error": "Too many requests to reset passwords came from your network today. Try again tomorrow, or ask an admin.",
    "reason": limits.REASON, "limit": PER_ADDRESS_PER_DAY, "per": "day", "retry_after": retry_after,
  })
  response.headers['Retry-After'] = str(retry_after)
  return response, 429


def account_allowed(user) -> bool:
  """Whether the account can get one more email today. Counts it."""
  return limits.count(COUNT_ACCOUNT, str(user.id)) <= PER_ACCOUNT_PER_DAY


def first_refusal_today(user) -> bool:
  """The refusals of an account over its limit are audited once a day, not each request"""
  return limits.count(COUNT_REFUSED, str(user.id)) == 1


def request_reset(login: str) -> List[tuple]:
  """
  Emails the accounts that match `login`. => [(user, what was sent: 'link', 'sign_in_method', or 'rate_limited' when
  the account got its emails for the day)], for the audit log. Doesn't commit.
  """
  done = []
  for user in matching_accounts(login):
    what = what_to_send(user)
    if what is None:
      continue
    if not account_allowed(user):
      done.append((user, 'rate_limited'))
      continue
    if what == 'link':
      send_link(user)
    else:
      send_sign_in_method(user)
    done.append((user, what))
  return done


# ——— Emails ———

def _hello(user) -> str:
  return user.full_name or user.user_name


def send_link(user):
  from ..settings import app_name
  url = link(user)
  name = app_name()
  minutes = int(LINK_MAX_AGE.total_seconds() // 60)
  expiry = "1 hour" if minutes == 60 else f"{minutes} minutes"
  ignore = "If you didn't ask, ignore this email: your password stays the same."
  text = (f"Hi {_hello(user)},\n\n"
          f"Someone asked to reset the password of your {name} account ({user.user_name}). To choose a new one, open:\n{url}\n\n"
          f"The link works once, for {expiry}. Your browsers are then signed out.\n\n{ignore}")
  html = (f"<p>Hi {escape(_hello(user))},</p>"
          f"<p>Someone asked to reset the password of your {escape(name)} account (<strong>{escape(user.user_name)}</strong>).</p>"
          f"<p><a href=\"{escape(url)}\">Choose a new password</a></p>"
          f"<p>The link works once, for {expiry}. Your browsers are then signed out.</p>"
          f"<p>{escape(ignore)}</p>")
  deliver(user.email, f"{name}: reset your password", html, text)


SIGN_IN_METHODS = {
  'LDAP': "your company's directory (LDAP)",
  'SAML': "single sign-on (SAML)",
  'OIDC': "single sign-on",
}


def send_sign_in_method(user):
  from ..settings import app_name
  name = app_name()
  method = SIGN_IN_METHODS.get((user.login_type or '').upper(), "single sign-on")
  where = f"{public_url()}/login"
  text = (f"Hi {_hello(user)},\n\n"
          f"Someone asked to reset the password of your {name} account ({user.user_name}). It has no password in {name}: "
          f"you sign in with {method}, at {where}. If you forgot that password, change it where your company manages it.\n\n"
          f"If you didn't ask, ignore this email.")
  html = (f"<p>Hi {escape(_hello(user))},</p>"
          f"<p>Someone asked to reset the password of your {escape(name)} account (<strong>{escape(user.user_name)}</strong>). "
          f"It has no password in {escape(name)}: you sign in with {escape(method)}, "
          f"<a href=\"{escape(where)}\">on the sign-in page</a>. If you forgot that password, change it where your company manages it.</p>"
          f"<p>If you didn't ask, ignore this email.</p>")
  deliver(user.email, f"{name}: about your password", html, text)


def deliver(to, subject, html, text):
  """In the background: SMTP servers can take seconds, and the answer must not tell whether we sent one. Tests replace it."""
  threading.Thread(target=_send, args=(to, subject, html, text), name='password-reset', daemon=True).start()


def _send(to, subject, html, text):
  from ..notifications.mail import send_email
  try:
    send_email(to, subject, html, text, headers={'X-QABoard-Notification': 'password-reset'})
  except Exception as e:
    logger.warning("Could not send the email to reset a password to %s: %s: %s", to, type(e).__name__, e)
