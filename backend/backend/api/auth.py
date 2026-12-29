"""
Authentication for qaboard - LOCAL, LDAP and SAML.
"""
import logging
import os
from functools import wraps, lru_cache
from typing import Any, Optional

import yaml
import ldap
import ldap.filter
import simplejson
from flask import request, jsonify, redirect, session, g, has_request_context
from flask_login import LoginManager, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash

logger = logging.getLogger(__name__)

try:
  # FIXME: Unfortunately we run often into libxml mismatch version issues
  from onelogin.saml2.auth import OneLogin_Saml2_Auth
except Exception as e:
  logger.warning("SAML sign-in is unavailable: could not import onelogin.saml2: %s", e)
from backend.flask_app import app
from backend.database import db_session
from ..models import User
from ..settings import setting, env_list
from ..audit import audit
from ..admins import is_admin
from ..actor import unauthenticated
from ..sign_in import sessions, identities
from ..sign_in.accounts import finish as finish_sign_in, new_user_status
from ..sign_in import email_verification, captcha, signup_limits
from ..sign_in.email_verification import UNVERIFIED, discard_unconfirmed
from ..sign_in.profiles import avatar_url, public as public_profile
from .. import tokens as tokens_lib
from ..access import can, authorize, regained, groups_hint
from ..access.policy import is_valid_project_id


login_manager = LoginManager(app)

def env_flag(name: str) -> bool:
  """
  Whether a boolean environment variable is set: "false", "0", "no", "off" or empty mean False,
  any other value (e.g. "true", "True", "1") means True.
  """
  return os.getenv(name, "").strip().lower() not in ("", "0", "false", "no", "off")

is_login_restricted = env_flag("QABOARD_LOGIN_RESTRICTED")
if is_login_restricted:
  users_restrict_yaml = os.getenv("QABOARD_LOGIN_RESTRICTED_YAML", "")
  try:
    with open(users_restrict_yaml, 'r') as f:
      users_restrict_config = yaml.load(f, Loader=yaml.SafeLoader)
  except:
    users_restrict_config = {}
else:
  users_restrict_config = {}

login_type = os.getenv("QABOARD_LOGIN_TYPE") # LOCAL/LDAP/SAML
if login_type == "LDAP":
  # Server hostname (including port)
  ldap_host = os.environ['QABOARD_LDAP_HOST']
  # Server port, usually 389 or 636 if SSL is used.
  ldap_port = os.environ.get('QABOARD_LDAP_PORT', 389)
  # Search base for users. (Will not be searched recursively)
  ldap_user_base = os.environ['QABOARD_LDAP_USER_BASE']
  # The Distinguished Name to bind as, this user will be used to lookup information about other users.
  ldap_bind_dn = os.environ['QABOARD_LDAP_BIND_DN']
  # The password to bind with for the lookup user.
  ldap_password = os.environ['QABOARD_LDAP_PASSWORD']
  # "User lookup filter, the placeholder {login} will be replaced by the user supplied login. (e.g. `(&(objectClass=inetOrgPerson)(|(uid={login})(mail={login})))`, or `(&(objectClass=user)(|(sAMAccountName={login})))`)
  ldap_user_filter = os.environ['QABOARD_LDAP_USER_FILTER']
  # User attributes
  ldap_attr_email = os.environ.get('QABOARD_LDAP_ATTRIBUTE_EMAIL', "mail")
  ldap_attr_common_name = os.environ.get('QABOARD_LDAP_ATTRIBUTE_COMMON_NAME', "cn")
  # What group rules can read (Admin → Groups), e.g. memberOf,department
  ldap_group_attributes = [a.strip() for a in os.environ.get('QABOARD_LDAP_GROUP_ATTRIBUTES', 'memberOf').split(',') if a.strip()]

elif login_type == "SAML":
  # the directory that contains the settings files and certs
  app.config['SAML_PATH'] = os.path.abspath(os.environ['QABOARD_SAML_DIR'])
  # User attributes
  saml_attr_email = os.environ.get('QABOARD_SAML_ATTRIBUTE_EMAIL')
  saml_attr_user_name = os.environ.get('QABOARD_SAML_ATTRIBUTE_USER_NAME')
  saml_attr_common_name = os.environ.get('QABOARD_SAML_ATTRIBUTE_COMMON_NAME')
  # saml_attr_id = os.environ.get('QABOARD_SAML_ATTRIBUTE_ID')


# The attributes with the user's profile (backend/sign_in/profiles.py): the first of each list that the user has.
# SAML pictures are an URL, a data: URI or base64.
PROFILE_ATTRIBUTES = {
  "LDAP": {"picture": 'thumbnailPhoto,jpegPhoto', "title": 'title', "department": 'department', "organization": 'company,o'},
  "SAML": {"picture": 'picture,thumbnailPhoto', "title": 'title,jobtitle', "department": 'department', "organization": 'organization,company'},
}

def profile_attributes(kind: str) -> dict:
  """{field: [attribute names]}, from QABOARD_LDAP_ATTRIBUTE_PICTURE, QABOARD_SAML_ATTRIBUTE_TITLE..."""
  return {field: env_list(os.environ.get(f'QABOARD_{kind}_ATTRIBUTE_{field.upper()}') or default)
          for field, default in PROFILE_ATTRIBUTES[kind].items()}


# Don't add the user's info: with LDAP and SAML it holds everything the directory knows about them
not_authorized_error = "The user is not authorized, please contact QA-Board admins."

# FIXME: Today User.data is a bunch of LDAP info stuffed directly.
#        Needs to be namespaced under "ldap". 


def cross_site_refusal():
  """None, or the refusal of an anonymous form that another website sent. actor.py refuses those of signed-in users"""
  from ..actor import is_cross_site
  if is_cross_site():
    return jsonify({"error": "This change was sent from another website: QA-Board refused it.", "reason": "cross_site_write"}), 403
  return None


@app.route('/api/v1/user/signup/', methods=['POST'])
def signup():
  """
  Local accounts (auth.local_signup). With auth.captcha, the form sends the widget's answer as `captcha`. With
  auth.signup_verify_email, the email is required, the account is `unverified` and we email a link to confirm it
  (backend/sign_in/email_verification.py): it signs in once confirmed. Passwords follow first_admin.password_problem.
  Limits for servers open to sign-up (backend/sign_in/signup_limits.py): sign-ups per address and day, blocked email
  domains, and new accounts per day, beyond which they wait for an admin.
  """
  from ..first_admin import setup_open, password_problem, user_name_format_problem, is_namespace
  from ..audit import client_ip
  from ..notifications.mail import is_email
  if refused := cross_site_refusal():
    return refused
  if setup_open():
    return jsonify({"error": "QA-Board isn't set up yet: its first account is the admin's, created on the setup page.", "reason": "setup_required"}), 403
  if not setting('auth.local_signup'):
    return jsonify({"error": "Signing up is disabled on this server: sign in with your usual account, or ask an admin.", "reason": "signup_disabled"}), 403
  verify_email = email_verification.required()
  if verify_email and email_verification.unavailable_reason():
    logger.warning("Sign-ups must confirm their email, but %s", email_verification.unavailable_reason())
    return jsonify({"error": "Signing up is unavailable: this server can't send the email that confirms your address. Ask an admin.", "reason": "signup_unavailable"}), 503
  user_name = (request.form.get('user_name') or '').strip()
  email = (request.form.get('email') or '').strip() or None
  if not user_name or not request.form.get('password'):
    return jsonify({"error": "Both user_name and password are required"}), 400
  # spaces, [ ] / (service accounts' names)...: the user name is also the namespace of their projects
  if problem := user_name_format_problem(user_name):
    return jsonify({"error": problem, "reason": "user_name_invalid", "field": "user_name"}), 400
  if problem := password_problem(request.form.get('password')):
    return jsonify({"error": problem, "reason": "password_invalid", "field": "password"}), 400
  if verify_email and not email:
    return jsonify({"error": "Enter your email: we send you a link to confirm it.", "reason": "email_required"}), 400
  if email and not is_email(email):
    return jsonify({"error": "This email doesn't look valid.", "reason": "email_invalid"}), 400
  address = client_ip()
  if refused := signup_limits.address_refusal(address):
    # once per address and day, not each retry
    if signup_limits.first_refusal_today('rate_limited', address):
      audit('auth.signup_refused', 'user', None, user_name, meta={"reason": "rate_limited", "limit": setting('auth.signups_per_address_per_day')})
      db_session.commit()
    return refused
  # twice auth.signups_per_day today, held ones included: no more accounts
  if refused := signup_limits.cap_refusal():
    if signup_limits.first_refusal_today('cap', 'server'):
      audit('auth.signup_refused', 'user', None, user_name, meta={"reason": "cap", "limit": signup_limits.cap()})
      db_session.commit()
    return refused
  # before looking at the name: bots don't learn which are taken
  try:
    captcha.verify(request.form.get('captcha'), address)
  except captcha.CaptchaError as e:
    return jsonify({"error": e.message, "reason": e.reason}), 503 if e.reason == 'captcha_unavailable' else 400
  if signup_limits.is_blocked(email):
    audit('auth.signup_refused', 'user', None, user_name, meta={"reason": "email_blocked", "email": email})
    db_session.commit()
    return jsonify({"error": signup_limits.BLOCKED_MESSAGE, "reason": "email_blocked", "field": "email"}), 400
  # the names and emails of sign-ups that never confirmed them, once their link expired
  email_verification.release_stale(user_name, email)
  # "ALICE" next to "alice" would be confusing, and look like an admin from $QABOARD_ADMINS
  from ..search import escape_like
  if User.query.filter(User.user_name.ilike(escape_like(user_name), escape='\\')).first() or is_namespace(user_name):
    return jsonify({"error": "This user name is already taken: choose another one.", "reason": "user_name_taken", "field": "user_name"}), 409
  # admins whatever the database says: they sign in with the directory, or get an account from `qaboard-admin create-admin`
  from ..admins import env_admins
  # admin, support... and the names admins keep for organizations (projects.is_reserved)
  from ..projects import is_reserved
  if user_name.casefold() in {a.casefold() for a in env_admins()} or is_reserved(user_name):
    return jsonify({"error": "This user name is reserved: choose another one, or sign in with your usual account.", "reason": "user_name_reserved", "field": "user_name"}), 409
  # An email that has an account: the same answer as for a new one, and we tell its owner (email_verification.send).
  # Without confirmed emails there's no one to tell: the account isn't created, and the answer says why.
  taken = verify_email and email_verification.account_with_email(email) is not None
  # Never log or return the form or the exception: they contain the password, its hash, or the SQL query
  try:
    user = create_user({
      "email": None if taken else email,
      "user_name": user_name,
      "full_name": request.form.get('full_name'),
      "password": request.form.get('password'),
      "login_type": "LOCAL",
      "data": {email_verification.TYPED_EMAIL: email} if taken else {},
      **({"status": UNVERIFIED} if verify_email else {}),
    })
  except Exception as e:
    db_session.rollback()
    logger.warning("Could not create the user %s: %s", user_name, type(e).__name__)
    if type(e).__name__ == "IntegrityError": # sqlalchemy.exc, e.g. the email is already used
      if verify_email:
        # someone took the name or the email since we looked: say nothing about which
        return jsonify({"error": "Could not create the account: try again."}), 409
      return jsonify({"error": "This user name or email is already used"}), 409
    return jsonify({"error": "Could not create the user"}), 500
  signup_limits.count_address(address)
  audit('auth.signup', 'user', user.id, user.user_name, user=user,
        meta={"verify_email": True, **({"email_taken": True} if taken else {})} if verify_email else None)
  if verify_email:
    # the link brings them back to the page they were signing in to, e.g. `qa auth login`'s
    email_verification.send(user, request.form.get('next'))
    # this browser continues signed in once the email is confirmed, here or on a phone (continue_signup)
    email_verification.remember(user)
  db_session.commit()
  return jsonify({
    "id": user.id, "public_id": user.public_id,
    "email": email_verification.email_of(user),
    "user_name": user.user_name,
    "full_name": user.full_name,
    "login_type": user.login_type,
    "status": user.status,
  })


@app.route('/api/v1/user/verify-email', methods=['POST'])
@app.route('/api/v1/user/verify-email/', methods=['POST'])
def verify_email():
  """
  {token}, from the link we emailed (/verify-email?token=...) => {user_name, status, signed_in}. Signs in only the
  browser that signed up (it sent the password): others, e.g. a phone's mail app, only confirm the email.
  """
  body = request.get_json(silent=True) or {}
  try:
    user, changed = email_verification.confirm(token if isinstance(token := body.get('token'), str) else '')
  except email_verification.VerificationError as e:
    return jsonify({"error": e.message, "reason": e.reason}), 400
  if changed:
    audit('auth.email_verify', 'user', user.id, user.user_name, user=user, meta={"email": user.email, "status": user.status})
  db_session.commit()
  actor = g.get('actor')
  # (already signed in: the page sent it twice)
  signed_in = (actor is not None and actor.user is not None and actor.token is None and actor.user.id == user.id) or \
              (email_verification.signed_up_here() is user and sign_in_signed_up(user))
  return jsonify({"user_name": user.user_name, "status": user.status, "signed_in": bool(signed_in)})


def sign_in_signed_up(user) -> bool:
  """Signs in the account this browser signed up, once its email is confirmed. Whether it did. Commits."""
  if user.status == UNVERIFIED:
    return False
  email_verification.forget()
  if user.status not in ('active', 'pending') or user.kind == 'service' or identities.is_unlinked(user, 'local'):
    return False
  finish_sign_in(user, 'local')
  logger.info("Signed in after confirming their email: %s", user.user_name)
  return True


@app.route('/api/v1/user/signup/continue', methods=['POST'])
def continue_signup():
  """
  The sign-up form asks while it waits for the email to be confirmed, maybe on another device: once it is, this
  browser, which signed up with the password, is signed in. => {status, signed_in, ...what signing in answers}
  """
  user = email_verification.signed_up_here()
  if user is None:
    email_verification.forget()
    return jsonify({"error": "This browser has no sign-up waiting for its email: sign in.", "reason": "no_signup"}), 404
  if user.status == UNVERIFIED:
    return jsonify({"status": user.status, "signed_in": False})
  if not sign_in_signed_up(user):
    return jsonify({"status": user.status, "signed_in": False})
  info = {"login_success": True, "user_name": user.user_name, "full_name": user.full_name, "email": user.email, "login_type": user.login_type}
  return jsonify({**sign_in_response(info, user), "signed_in": True})


@app.route('/api/v1/user/verify-email/resend', methods=['POST'])
@app.route('/api/v1/user/verify-email/resend/', methods=['POST'])
def resend_verification_email():
  """
  {username, password, next}: the sign-in form asks for the link again, for accounts that didn't confirm their email. Only
  with the password, so that nobody learns which accounts exist or sends emails to others; at most every few minutes.
  """
  body = request.get_json(silent=True) or {}
  username, password = body.get('username'), body.get('password')
  user = User.query.filter_by(user_name=username).one_or_none() if isinstance(username, str) and username else None
  if user is None or user.kind == 'service' or not user.password or not isinstance(password, str) or not check_password_hash(user.password, password):
    return jsonify({"error": LOGIN_ERRORS["invalid-password"], "reason": "invalid_credentials"}), 403
  if user.status != UNVERIFIED:
    return jsonify({"error": "This account's email is already confirmed: sign in.", "reason": "already_verified"}), 409
  if email_verification.unavailable_reason():
    return jsonify({"error": "This server can't send emails right now. Ask an admin.", "reason": "signup_unavailable"}), 503
  if not email_verification.can_resend(user):
    return jsonify({"error": "We just sent it: check your spam folder, or try again in a few minutes.", "reason": "rate_limited"}), 429
  email_verification.send(user, body.get('next'))
  audit('auth.email_verify_resend', 'user', user.id, user.user_name, user=user)
  db_session.commit()
  return jsonify({"email": email_verification.email_of(user)})


def password_reset_refusal():
  """None, or why "Forgot your password?" isn't available (auth.password_reset, emails)"""
  from ..sign_in import password_reset
  if not password_reset.enabled():
    return jsonify({"error": "This server doesn't reset passwords by email: ask a QA-Board admin for a new one.", "reason": "password_reset_disabled"}), 403
  if password_reset.unavailable_reason():
    logger.warning("Passwords can be reset by email, but %s", password_reset.unavailable_reason())
    return jsonify({"error": "This server can't send emails right now: ask a QA-Board admin for a new password.", "reason": "password_reset_unavailable"}), 503
  return None


@app.route('/api/v1/user/auth/password-reset', methods=['POST'])
def request_password_reset():
  """
  {login: user name or email}: "Forgot your password?" (backend/sign_in/password_reset.py). Local accounts that match
  get a link by email. Always the same answer, whether or not an account matches: nobody learns which exist.
  """
  from ..sign_in import password_reset
  from ..audit import client_ip
  if refused := password_reset_refusal():
    return refused
  body = request.get_json(silent=True) or {}
  login = body.get('login')
  if not isinstance(login, str) or not login.strip():
    return jsonify({"error": "Enter your user name or your email.", "reason": "login_required", "field": "login"}), 400
  if refused := password_reset.address_refusal(client_ip()):
    return refused
  for user, sent in password_reset.request_reset(login):
    # over the account's limit: audited once a day, not each request
    if sent != 'rate_limited' or password_reset.first_refusal_today(user):
      audit('auth.password_reset_request', 'user', user.id, user.user_name, meta={"sent": sent, "email": user.email})
  db_session.commit()
  return jsonify({"message": password_reset.SENT_MESSAGE})


@app.route('/api/v1/user/auth/password-reset/check', methods=['POST'])
def check_password_reset():
  """{token}: whether the link we emailed still works, before people type a new password => {user_name}. Changes nothing."""
  from ..sign_in import password_reset
  if refused := password_reset_refusal():
    return refused
  body = request.get_json(silent=True) or {}
  try:
    user = password_reset.account_for(body.get('token'))
  except password_reset.ResetError as e:
    return jsonify({"error": e.message, "reason": e.reason}), 400
  return jsonify({"user_name": user.user_name})


@app.route('/api/v1/user/auth/password-reset/confirm', methods=['POST'])
def reset_password():
  """
  {token, password}: the link we emailed sets a new password, and signs the account out of every browser.
  Doesn't sign in, nor revoke tokens. => {user_name, signed_out}
  """
  from ..sign_in import password_reset
  if refused := password_reset_refusal():
    return refused
  body = request.get_json(silent=True) or {}
  try:
    user, signed_out = password_reset.reset(body.get('token'), body.get('password'))
  except password_reset.ResetError as e:
    return jsonify({"error": e.message, "reason": e.reason}), 400
  except ValueError as e:
    return jsonify({"error": str(e), "reason": "password_invalid", "field": "password"}), 400
  audit('auth.password_reset_complete', 'user', user.id, user.user_name, user=user, meta={"sessions_revoked": signed_out})
  db_session.commit()
  logger.info("Password reset by email: %s", user.user_name)
  return jsonify({"user_name": user.user_name, "signed_out": signed_out})


# What users see when they can't sign in. We don't say whether the user name exists.
LOGIN_ERRORS = {
  "invalid-username": "Wrong user name or password.",
  "invalid-password": "Wrong user name or password.",
  "disabled": "This account is disabled. Ask a QA-Board admin if you need it back.",
  "pending": "This account is waiting for an admin's approval.",
  "unlinked": "This sign-in method was unlinked from this account: sign in another way, or ask a QA-Board admin.",
  "unverified": "Confirm your email first: open the link we emailed you.",
}

@app.route('/api/v1/user/auth/', methods=['POST'])
def auth_post():
  # another website could sign its visitors in as an account of its own, that then gets their work
  if refused := cross_site_refusal():
    return refused
  if current_user.is_authenticated:
    logout_user()
  username = request.form.get('username')
  password = request.form.get('password')
  # LDAP servers can treat a bind with an empty password as an anonymous bind, that succeeds
  if not username or not password:
    return jsonify({"error": "Enter your user name and your password.", "reason": "invalid_credentials"}), 403
  user_info = auth(username, password)
  user = User.query.filter_by(user_name=username).one_or_none() if user_info["login_success"] else None
  if user_info["login_success"]:
    # service accounts only use tokens
    if user is None or user.kind == 'service':
      user_info = {"login_success": False, "error": "invalid-username"}
    elif user.status in ('disabled', UNVERIFIED):
      user_info = {"login_success": False, "error": user.status}
    elif identities.is_unlinked(user, sign_in_provider(user)):
      user_info = {"login_success": False, "error": "unlinked"}
  if not user_info["login_success"]:
    logger.info("Sign-in failed: %s (%s)", username, user_info.get("error"))
    error = user_info.get("error")
    # linked to the account if it exists, so its owner sees the attempts
    known = user or User.query.filter_by(user_name=username).one_or_none()
    audit('auth.login_failed', 'user', known.id if known else None, username, meta={"reason": error, "login_type": login_type or "LOCAL"})
    db_session.commit()
    if error in ("disabled", "pending"):
      reason = f"user_{error}"
    elif error == UNVERIFIED:
      # only once the password is right: the form offers to send the link again
      reason = "email_unverified"
    elif error == "unlinked":
      reason = "unlinked"
    elif error in LOGIN_ERRORS or not error:
      reason = "invalid_credentials"
    else:
      reason = "not_allowed"
    return jsonify({"error": LOGIN_ERRORS.get(error) or error or LOGIN_ERRORS["invalid-password"], "reason": reason,
                    **({"email": email_verification.email_of(user)} if error == UNVERIFIED and user is not None else {})}), 403

  finish_sign_in(user, sign_in_provider(user))
  logger.info("Signed in: %s", username)
  return jsonify(sign_in_response(user_info, user))


def sign_in_provider(user) -> str:
  """The provider a user name and password sign in with"""
  return 'ldap' if (user.login_type or '').upper() == 'LDAP' else 'local'


def sign_in_response(user_info: dict, user) -> dict:
  """
  What the web app learns when signing in. Only these fields: with LDAP, user_info also holds everything
  the directory knows about the user (data, profile), and their picture as bytes, that JSON can't serialize.
  """
  return {
    **{key: user_info.get(key) for key in ("login_success", "user_name", "full_name", "email", "login_type")},
    "status": user.status,
    "is_admin": is_admin(user),
    "user_id": user.id,
    "user_public_id": user.public_id,
  }


@app.route('/api/v1/user/me/', methods=['GET'])
def get_current_user(to_jsonify=True):
  """
  Who is calling (see backend/actor.py). With a token, also which one: its scopes and projects.
  """
  actor = g.get('actor')
  user = actor.user if actor is not None else (current_user if current_user and current_user.is_authenticated else None)
  info = {
    "is_authenticated": user is not None,
    "is_anonymous": user is None,
    "is_active": user is not None,
  }
  if user is None:
    auth_error = g.get('auth_error')
    if auth_error:
      info["reason"], info["error"] = auth_error
    pending_user = g.get('pending_user')
    if pending_user is not None and to_jsonify:
      # what the "waiting for an admin" page shows
      from ..sign_in.access import pending_request, reviewers, serialize as serialize_request
      request_row = pending_request(pending_user)
      info["pending"] = {
        "user_name": pending_user.user_name,
        "full_name": pending_user.full_name,
        "email": pending_user.email,
        "avatar_url": avatar_url(pending_user),
        "request": serialize_request(request_row) if request_row else None,
        "reviewers": [u.full_name or u.user_name for u in reviewers()][:5],
      }
  else:
    info.update({
      "user_id": user.id,
      # what links use (backend/public_ids.py): null for users from before public ids
      "user_public_id": getattr(user, "public_id", None),
      "user_name": user.user_name,
      "full_name": user.full_name,
      "email": user.email,
      "login_type": user.login_type,
      "kind": getattr(user, 'kind', 'human'),
      "status": getattr(user, 'status', 'active'),
      "is_admin": is_admin(user),
      "avatar_url": avatar_url(user),
    })
    if to_jsonify:
      # what the sign-in methods say about them (backend/sign_in/profiles.py)
      info["profile"] = public_profile(user)
    if login_type == "SAML" and to_jsonify is False:
      # the SAML attributes are used by the restrictions of QABOARD_LOGIN_RESTRICTED_YAML. Never sent to clients.
      # Not LDAP's: it's a list of [dn, attributes] that matches_rules can't read (they're checked at login).
      info["data"] = user.data
    if actor is not None and actor.token is not None:
      token = actor.token
      info["token"] = {
        "id": token.id, "public_id": token.public_id,
        "name": token.name,
        "prefix": token.prefix,
        "kind": token.kind,
        "scopes": tokens_lib.scopes_of(token),
        "projects": token.projects or [],
        "expires_at": tokens_lib.iso(token.expires_at),
        "idle_expiry_days": token.idle_expiry_days,
        # before this request
        "last_used_at": tokens_lib.iso(g.get('token_previous_use', token.last_used_at)),
      }
  if to_jsonify:
    return jsonify(info)
  else:
    return info


def saml_session_user():
  """The user of a SAML session opened before SAML sign-ins were also flask-login sessions"""
  if login_type != "SAML":
    return None
  user_data = session.get('samlUserdata') or {}
  user_name = (user_data.get(saml_attr_user_name) or [None])[0]
  if not user_name:
    return None
  return User.query.filter_by(user_name=user_name).one_or_none()


def login_required(f):
  """
  Decorator for endpoints that need a logged-in user (session cookie, SAML session or API token).
  The user's info is available as `flask.g.user` (see get_current_user).
  With a token, writes need the "act" scope, and the token must allow `?project=`. POSTs that only read and compute
  (marked with @reads_only, below @login_required) need the "read" scope.
  With `?project=`, the user must be able to see it. Endpoints that change a project check more with
  require_project_access (e.g. runs.act), on the project of the object they load.
  """
  @wraps(f)
  def wrapper(*args, **kwargs):
    user_info = get_current_user(to_jsonify=False)
    if not user_info.get('is_authenticated') or not user_info.get('user_name'):
      return unauthenticated()
    project = request.args.get('project')
    actor = g.get('actor')
    if actor is not None and actor.token is not None:
      scope = 'read' if request.method in ('GET', 'HEAD') or getattr(f, 'reads_only', False) is True else 'act'
      if not actor.has_scope(scope):
        return jsonify({"error": f"This token can't do this: it needs the \"{scope}\" scope.", "reason": "missing_scope", "required": scope}), 403
      if project and not actor.allows_project(project):
        return jsonify({"error": f"This token can't access {project}.", "reason": "token_project"}), 403
    if project:
      if forbidden := require_project_access(user_info, project, 'project.read'):
        return forbidden
    elif is_login_restricted and not is_authorized_user(user_info, None):
      return forbidden_project(None)
    g.user = user_info
    return f(*args, **kwargs)
  return wrapper


def reads_only(f):
  """
  For POST endpoints that change nothing, e.g. those that compare two images with a JSON body: a token with the
  "read" scope can call them. Put it below @login_required.
  """
  f.reads_only = True
  return f


def authenticated(f):
  """Endpoints that need a user, whatever the credential and its scopes: they check what they allow themselves"""
  @wraps(f)
  def wrapper(*args, **kwargs):
    actor = g.get('actor')
    if actor is None or actor.user is None:
      return unauthenticated()
    g.user = get_current_user(to_jsonify=False)
    return f(*args, **kwargs)
  return wrapper


def session_required(f):
  """
  For actions that create credentials (tokens, device approvals, projects' secrets): a token can't create tokens,
  else one leaked token could keep minting new ones after it's revoked.
  """
  @wraps(f)
  def wrapper(*args, **kwargs):
    actor = g.get('actor')
    if actor is None or actor.user is None:
      return unauthenticated()
    if actor.token is not None:
      return jsonify({"error": "Do this from the web app: tokens can't create or change credentials.", "reason": "session_required"}), 403
    g.user = get_current_user(to_jsonify=False)
    return f(*args, **kwargs)
  return wrapper


def admin_required(f):
  """Admin endpoints: an admin's session, or a token of an admin with the "admin" scope"""
  @wraps(f)
  def wrapper(*args, **kwargs):
    actor = g.get('actor')
    if actor is None or actor.user is None:
      return unauthenticated()
    if not actor.is_admin:
      return jsonify({"error": "Only QA-Board admins can do this.", "reason": "not_admin"}), 403
    if not actor.has_scope('admin'):
      return jsonify({"error": "This token can't use the admin API: it needs the \"admin\" scope.", "reason": "missing_scope", "required": "admin"}), 403
    g.user = get_current_user(to_jsonify=False)
    return f(*args, **kwargs)
  return wrapper


def require_project_access(user_info: Optional[dict], project_id: Optional[str], permission: str = 'runs.act'):
  """
  None if the current user (or token) has the permission on the project (backend/access/policy.py), else the
  response to return: 401 to sign in, 403 with whom to ask.
  Endpoints that change a batch, run or commit must check the project of the object they loaded:
  `login_required` only checks the `?project=` the client chose.
  `user_info` is unused: the check is always about who is calling (g.actor).
  """
  from ..access import authorize, denied
  decision = authorize(g.get('actor') if has_request_context() else None, permission, project_id)
  return None if decision.allowed else denied(decision)


def forbidden_project(project_id=None, permission: str = 'project.read'):
  """The response for a project the current user can't see (or act on), e.g. after is_authorized_user"""
  if project_id and (forbidden := require_project_access(None, project_id, permission)):
    return forbidden
  return jsonify({"error": "Forbidden: You don't have permission to access this project", "reason": "forbidden_project"}), 403


def hidden_refusal(project_id: str, not_found):
  """
  For an object found by its id (a run, a batch...): None if the caller can read its project, else `not_found`, the
  answer ids that don't exist get. Who can't see the project doesn't learn that the object exists, nor its project's
  name or owners (sequential ids would list every private project). Only a token's missing scope is said: it says
  nothing about the project.
  """
  from ..access import authorize, regained, current_actor, denied
  actor = current_actor()
  decision = authorize(actor, 'project.read', project_id)
  if decision.allowed or regained(actor, decision) is not None:
    return None
  if decision.reason == 'missing_scope':
    return denied(decision)
  return not_found


def ingest_access(project_id: Optional[str], require_token: bool = False):
  """
  For the endpoints where `qa` sends results: (submitted_by, None) or (None, an error response).
  `submitted_by` says who really sent them (a token's user), None for unverified results.
  With ingest.auth "off" or "warn" we accept unverified results, and the X-QABoard-Warning header tells the CLI why.
  `require_token`: for endpoints without legacy anonymous clients, a token with the ingest scope is needed whatever ingest.auth says.
  The same when inputs are shared per namespace (inputs.shared_by, backend/inputs/scopes.py).
  Results for a project that doesn't exist create it, if projects.create allows the sender (backend/projects.py):
  else they're refused, whatever ingest.auth says. Archived projects refuse results.
  """
  from .. import projects
  from ..inputs import scopes as input_scopes
  # inputs shared per namespace: anonymous results could name any project, hence any namespace's inputs
  mode = 'token' if require_token or input_scopes.per_namespace() else setting('ingest.auth')
  actor = g.get('actor')
  # kept for the request: the session forgets objects nobody refers to, and the endpoints would read it again
  project = g.ingest_project = _existing_project(project_id)
  # projects.hide_from_outsiders: who can't see the project is refused like for a project that doesn't exist
  hidden = project is not None and projects.hidden_from(actor, project_id)
  if project is not None and project.archived_at is not None and not hidden:
    return None, projects.archived_refusal(project_id)
  new = project is None and is_valid_project_id(project_id, new=True)
  if actor is None or actor.user is None:
    if mode == 'token':
      return None, (jsonify({
        "error": "This server only accepts results sent with a token." if not require_token else "Sign in to do this: run `qa auth login`, or send a token with the ingest scope.",
        "reason": "ingest_token_required" if not require_token else "login_required",
      }), 401 if require_token else 403)
  if hidden:
    check = projects.check_create(actor, project_id, root=_project_root())
    if check.reason != 'exists':
      return None, projects.refusal(check)
    # they could create it if it didn't exist: refusing that can't hide it
    if project.archived_at is not None:
      return None, projects.archived_refusal(project_id)
  if actor is None or actor.user is None:
    if new and (refused := _create_for_ingest(None, project_id)):
      return None, refused
    if mode == 'warn':
      g.qaboard_warning = "Your results were saved as unverified, without a token. This server will soon require one: run `qa auth login`, or set QABOARD_TOKEN in CI."
    return None, None
  problem = None
  if not actor.has_scope('ingest'):
    problem = ("missing_scope", "This token can't send results: it needs the \"ingest\" scope.")
  elif not actor.allows_project(project_id):
    problem = ("token_project", f"This token can't send results to {project_id}.")
  elif new and (refused := _create_for_ingest(actor, project_id)):
    return None, refused
  elif not (decision := authorize(actor, 'runs.ingest', project_id)).allowed and not regained(actor, decision):
    # (they may have joined a group since we last read theirs: regained reads them again)
    problem = ("missing_role", f"You need the developer role to send results to {project_id}.{groups_hint(decision.groups)}")
  if problem:
    reason, message = problem
    # unverified results don't create projects
    if mode == 'token' or (new and projects.check_create(None, project_id).allowed is False):
      return None, (jsonify({"error": message, "reason": reason, **({"required": "ingest"} if reason == "missing_scope" else {})}), 403)
    if new:
      _create_for_ingest(None, project_id)
    g.qaboard_warning = f"{message} Your results were saved as unverified."
    return None, None
  return actor.submitted_by(), None


def _existing_project(project_id):
  from ..models import Project
  if not is_valid_project_id(project_id):
    return None
  return db_session.get(Project, project_id)


def _project_root():
  """The project.name of the sender's qaboard.yaml, for sub-projects: what refusals suggest to change"""
  body = request.get_json(silent=True) if request.is_json else None
  root = body.get('project_root') if isinstance(body, dict) else None
  return root if isinstance(root, str) else None


def _create_for_ingest(actor, project_id):
  """Creates the project of the first results it gets, if the policy allows the sender: None, or the refusal"""
  from .. import projects
  body = request.get_json(silent=True) if request.is_json else None
  check = projects.check_create(actor, project_id, root=_project_root())
  if check.reason == 'exists':
    return None
  if not check.allowed:
    return projects.refusal(check)
  config = (body or {}).get('qaboard_config') if isinstance(body, dict) else None
  project_config = (config or {}).get('project') if isinstance(config, dict) else None
  url = project_config.get('url') if isinstance(project_config, dict) else None
  repository = projects.repo_from_url(url)
  if repository is not None:
    root = (body.get('project_root') or (project_config or {}).get('name') or '') if isinstance(body, dict) else ''
    root = root if isinstance(root, str) else ''
    repository['subdir'] = project_id[len(root):].strip('/') if root and (project_id == root or project_id.startswith(root.rstrip('/') + '/')) else ''
  projects.create(actor, project_id, via='ingest', repository=repository, check=check)
  return None


@app.route('/api/v1/user/logout/', methods=['POST'])
def logout():
  actor = g.get('actor')
  if actor is not None and actor.user is not None and actor.token is None:
    audit('auth.logout', 'user', actor.user.id, actor.user.user_name)
    db_session.commit()
  sessions.end()
  db_session.commit()
  if current_user.is_authenticated:
    logout_user()
  session.pop('samlUserdata', None)
  return jsonify({"status": "OK"})


@login_manager.user_loader
def load_user(user_id):
  return db_session.get(User, user_id)


def create_user(info, sign_up: bool = True):
  """
  A new account, committed. `sign_up`: someone signs up or signs in for the first time, rather than an admin creating
  it: counted by auth.signups_per_day, beyond which it waits for an admin (backend/sign_in/signup_limits.py).
  """
  if not info["user_name"]:
    raise Exception("ERROR: cannot create a new user, missing user_name\n")

  user = User(
    user_name=info["user_name"],
    full_name=info["full_name"],
    email=info["email"],
    login_type=info["login_type"],
    # is_ldap=info["is_ldap"],
    # is_sso=info["is_sso"],
    data=info["data"],
    # werkzeug's default (scrypt). Older hashes are upgraded when their users sign in: upgrade_password_hash
    password=generate_password_hash(info["password"]) if "password" in info else None,
    # active, or waiting for an admin (auth.access_policy). Sign-ups confirming their email: unverified until they do.
    status=info.get("status") or new_user_status(info.get("email"), verified=info["login_type"] != "LOCAL"),
  )
  db_session.add(user)
  db_session.flush()
  if sign_up:
    signup_limits.hold(user, (info["login_type"] or 'local').lower())
  apply_profile(user, info)
  # the `qa` commands they ran before signing in, as this name, are theirs (backend/usage.py). Once they confirmed
  # their email for sign-ups that must: anyone can sign up with any free name
  if user.status != UNVERIFIED:
    from ..usage import claim_events
    claim_events(user)
  db_session.commit()
  logger.info("Created the user %s%s", user.user_name, " (waiting for an admin)" if user.status == 'pending' else "")
  return user


def update_user(user, info):
  if not info["user_name"]:
    raise Exception("ERROR: cannot create a new user, missing user_name\n")

  user_info = {
    "user_name":info["user_name"],
    "full_name":info["full_name"],
    "email":info["email"],
    "login_type":info["login_type"],
    "data":info["data"],
    "password": generate_password_hash(info["password"]) if "password" in info else None,
  }
  user.update(**user_info)
  apply_profile(user, info)
  db_session.add(user)
  db_session.commit()
  return user


def apply_profile(user, info: dict):
  """The title, department, organization and picture a directory gave (LDAP, SAML), see backend/sign_in/profiles.py"""
  if info.get("profile") or info.get("picture") is not None:
    from ..sign_in import profiles
    profiles.apply(user, info.get("profile"), info.get("picture"), 'saml' if (info.get("login_type") or '').upper() == 'SAML' else 'ldap')


def restrictions(section: str) -> dict:
  """
  The rules of a section of QABOARD_LOGIN_RESTRICTED_YAML: "login", "projects" or "paths".
  Empty if QABOARD_LOGIN_RESTRICTED is not set.
  """
  return users_restrict_config.get(section) or {}


def restricted_project_key(project: str):
  """
  The key of QABOARD_LOGIN_RESTRICTED_YAML's "projects" that applies to a project:
  the project itself, else the longest key the project starts with (e.g. its namespace).
  None if the project is public.
  """
  projects = restrictions('projects')
  if project in projects:
    return project
  matching_keys = [key for key in projects if project.startswith(key)]
  if not matching_keys:
    return None
  return max(matching_keys, key=len)


def matches_rules(user_info: dict, perms_data: dict) -> bool:
  """
  Whether the user matches one of the rules from QABOARD_LOGIN_RESTRICTED_YAML,
  e.g. {"user_name": ["john.doe"], "email": [...], "data": {"<SAML/LDAP attribute>": [...]}}.
  """
  is_authorized = False
  for key, value in user_info.items():
    if is_authorized: break
    if key in perms_data.keys():
      if isinstance(value, str):
        is_authorized = value in perms_data[key]
      elif isinstance(value, list):
        is_authorized = any([v for v in value if v in perms_data[key]])
      elif isinstance(value, dict):
          for inner_key, inner_value in value.items():
            if is_authorized: break
            if inner_key in perms_data[key].keys():
              is_authorized = any([v for v in inner_value if v in perms_data[key][inner_key]])
  return is_authorized


def is_authorized_user(user_info: Optional[dict], project=None):
  """
  Check if the given user is authorized to access the server or to a specified project.

  This function determines if a user is authorized by verifying their information 
  and optionally checking their access rights to a particular project. If no
  `user_info` is provided, the current user's information is retrieved and used.

  Args:
      user_info (dict): A dictionary containing information about the user.
      project (optional): The project to check authorization for.
                          If `None`, the function only checks general user authorization to the server.

  Returns:
      bool: True if the user is authorized to access the project (or authorized in general 
            if no project is provided), False otherwise.
  """
  if project:
    # the current user (or token) can see it: backend/access/
    return can('project.read', project)
  if not user_info:
    user_info = get_current_user(to_jsonify=False)
  perms_data = restrictions('login')
  if not perms_data:
    return True
  return matches_rules(user_info, perms_data)


def auth(username, password):
  user = User.query.filter_by(user_name=username).first() # if this returns a user, then the user_name already exists in database
  # FIXME: check we render the error field in JS, not invalid_password=True..
  # sign-ups that never confirmed their email don't keep a directory user out (email_verification.discard_unconfirmed)
  if login_type == "LDAP" and (not user or user.login_type == 'LDAP'):
    return auth_ldap(username, password)
  if login_type == "LDAP" and user.status == UNVERIFIED:
    info = auth_ldap(username, password)
    return auth_local(username, password) if info.get("error") == "invalid-username" else info
  # elif login_type == "SAML" and (not user or (user.login_type == 'SAML')):
  #   return auth_sso(username, password)
  else:
    return auth_local(username, password)


def auth_local(username, password):
  info = {
    "user_name": username,
    "login_type": "LOCAL",
    "login_success": False,
  }

  if is_login_restricted and not is_authorized_user(info):
    logger.info("Sign-in refused by the login rules: %s", username)
    info["error"] = not_authorized_error
    session.clear()
    return info
  user = User.query.filter_by(user_name=username).one_or_none()
  # service accounts have no password, they only use tokens
  if not user or user.kind == 'service':
    info["error"] = "invalid-username"
  # accounts made by LDAP/SAML/OIDC or invitations may have no password
  elif not user.password or not isinstance(password, str) or not check_password_hash(user.password, password):
    info["error"] = "invalid-password"
  else:
    info["login_success"] = True
    upgrade_password_hash(user, password)
    info["id"] = user.id
    info["full_name"] = user.full_name
    info["user_name"] = user.user_name
    info["email"] = user.email
    info["data"] = user.data
  return info

@lru_cache(maxsize=1)
def password_hash_method() -> str:
  """werkzeug's default method for new hashes, with its parameters, e.g. scrypt:32768:8:1"""
  return generate_password_hash('qaboard').split('$', 1)[0]


def upgrade_password_hash(user, password: str):
  """
  After a successful sign-in, replaces a hash made with an older method (e.g. pbkdf2:sha256 with fewer iterations, the
  default before werkzeug 2.3) by one with werkzeug's current default. The sign-in commits it.
  """
  if user.password and user.password.split('$', 1)[0] != password_hash_method():
    user.password = generate_password_hash(password)
    logger.info("Upgraded the password hash of %s", user.user_name)


def ldap_connection(timeout: Optional[float] = None):
  """
  Bound with the service account. QABOARD_LDAP_HOST can be ldaps://host, or set QABOARD_LDAP_START_TLS=true.
  `timeout` (seconds): to connect, and for each search, when a request waits for the answer.
  """
  if ldap_host.startswith(('ldap://', 'ldaps://')):
    ldap_uri = ldap_host if not os.environ.get('QABOARD_LDAP_PORT') else f"{ldap_host}:{ldap_port}"
  else:
    ldap_uri = f"ldap://{ldap_host}" if not ldap_port else f"ldap://{ldap_host}:{ldap_port}"
  ldap_connect = ldap.initialize(ldap_uri)
  ldap_connect.set_option(ldap.OPT_REFERRALS, 0)
  if timeout is not None:
    ldap_connect.set_option(ldap.OPT_NETWORK_TIMEOUT, timeout)
    ldap_connect.set_option(ldap.OPT_TIMEOUT, timeout)
  if env_flag('QABOARD_LDAP_START_TLS'):
    ldap_connect.start_tls_s()
  ldap_connect.simple_bind_s(ldap_bind_dn, ldap_password)
  return ldap_connect


def ldap_search(user_name: str) -> str:
  return ldap_user_filter.replace("{login}", ldap.filter.escape_filter_chars(user_name))


def ldap_attributes() -> list:
  profile = [name for names in profile_attributes('LDAP').values() for name in names]
  return list(dict.fromkeys([ldap_attr_common_name, ldap_attr_email, *ldap_group_attributes, *profile]))


def directory_profile(attributes: dict, names: dict):
  """
  ({title, department, organization}, picture) from a directory's attributes. Removes the picture's attributes:
  they're binary (LDAP) or big, and users.data and the session cookie (SAML) keep the others.
  """
  from ..sign_in.profiles import first_value
  values = {key: first_value(attributes, names[key])[1] for key in names if key != 'picture'}
  picture = first_value(attributes, names['picture'])[1]
  lower = {name.lower() for name in names['picture']}
  for key in [k for k in attributes if k.lower() in lower]:
    del attributes[key]
  return values, picture


# Active Directory's LDAP_MATCHING_RULE_IN_CHAIN: the groups that contain the user, also through other groups
IN_CHAIN = '1.2.840.113556.1.4.1941'


def ldap_details(ldap_connect, user_name: str) -> list:
  """[[dn, {attribute: [values]}]], or [] if the directory doesn't know the user. Referrals come as entries without a DN."""
  details = [d for d in ldap_connect.search_s(ldap_user_base, ldap.SCOPE_SUBTREE, ldap_search(user_name), ldap_attributes()) if d[0]]
  if details and env_flag('QABOARD_LDAP_NESTED_GROUPS') and 'memberOf' in ldap_group_attributes:
    dn, attributes = details[0]
    base = os.environ.get('QABOARD_LDAP_GROUP_BASE') or ldap_user_base
    groups = ldap_connect.search_s(base, ldap.SCOPE_SUBTREE, f"(member:{IN_CHAIN}:={ldap.filter.escape_filter_chars(dn)})", ['cn'])
    direct = list(attributes.get('memberOf') or [])
    seen = {(v.decode() if isinstance(v, bytes) else v).casefold() for v in direct}
    attributes['memberOf'] = direct + [group_dn.encode() for group_dn, _ in groups if group_dn and group_dn.casefold() not in seen]
  return details


def ldap_user_info(details, user_info):
  """Fills user_info from the directory's answer"""
  user_ldap = details[0][1]
  user_info["profile"], user_info["picture"] = directory_profile(user_ldap, profile_attributes('LDAP'))
  user_info["full_name"] = str(user_ldap[ldap_attr_common_name][0], 'utf-8') if ldap_attr_common_name in user_ldap else None
  if ldap_attr_email not in user_ldap:
    user_info["email"] = None
  else:
    user_info["email"] = str(user_ldap[ldap_attr_email][0], 'utf-8')
  # serialize and deserialize to str-json, to avoid dealing with bytes-type errors. # FIXME: any better solution?
  user_info["data"] = simplejson.loads(simplejson.dumps(details))
  return user_info


def ldap_lookups(user_names, timeout: Optional[float] = None):
  """
  (user_name, user_info or None if the directory doesn't know them), with one connection of the service account.
  `timeout`: see ldap_connection.
  """
  ldap_connect = ldap_connection(timeout=timeout)
  try:
    for user_name in user_names:
      details = ldap_details(ldap_connect, user_name)
      yield user_name, (ldap_user_info(details, {"user_name": user_name, "login_type": login_type}) if details else None)
  finally:
    ldap_connect.unbind_s()


def ldap_lookup(user_name: str):
  """
  What the directory knows about a user, with the service account: after an SSO sign-in, it keeps the accounts'
  attributes up to date (group rules and QABOARD_LOGIN_RESTRICTED_YAML's rules read them). None if unknown, or without LDAP.
  The daily group sync looks up every LDAP account (backend/jobs/groups.py).
  """
  if login_type != "LDAP":
    return None
  return next(ldap_lookups([user_name]))[1]


def auth_ldap(user_name, password):
  if login_type != "LDAP":
    raise Exception("LDAP authentication is disabled")
  user_info = {
    "user_name": user_name,
    "login_type": login_type,
    "login_success": False,
  }
  # A bind with an empty password is an anonymous bind, that many LDAP servers accept
  if not password:
    user_info["error"] = "invalid-password"
    return user_info
  ldap_connect = ldap_connection()
  # check if the user exists. Referrals come as entries without a DN.
  found = [entry for entry in ldap_connect.search_s(ldap_user_base, ldap.SCOPE_SUBTREE, ldap_search(user_name), ['distinguishedName']) if entry[0]]
  certificate = found[0][0] if found else None

  if certificate:
    # check the password and get the full user info
    try:
      ldap_connect.set_option(ldap.OPT_REFERRALS, 0)
      ldap_connect.simple_bind_s(certificate, password)
      details = ldap_details(ldap_connect, user_name)
      user_info["login_success"] = True
      ldap_user_info(details, user_info)
      if user_info["email"] is None:
        user_info["error"] = f"missing-email-({ldap_attr_email} LDAP attribute)"
    except (ldap.INVALID_CREDENTIALS, ldap.OPERATIONS_ERROR):
      user_info["error"] = "invalid-password"
  else:
    user_info["error"] = "invalid-username"
  ldap_connect.unbind_s()

  if user_info["login_success"]:
    if is_login_restricted and not is_authorized_user(user_info):
      user_info["login_success"] = False
      logger.info("Sign-in refused by the login rules: %s", user_name)
      user_info["error"] = not_authorized_error
      session.clear()
      # return user_info
    else:
      user = discard_unconfirmed(User.query.filter_by(user_name=user_name).one_or_none())
      if user:
        user = update_user(user, user_info)
      elif signup_limits.is_blocked(user_info.get("email")):
        # auth.blocked_email_domains: no new account. auth_post audits the failure.
        user_info["login_success"] = False
        user_info["error"] = signup_limits.DIRECTORY_BLOCKED_MESSAGE
        return user_info
      else:
        user = create_user(user_info)
      user_info["id"] = user.id
  return user_info

@app.route('/api/auth/saml20/login/', methods=['GET', 'POST'])
def saml_auth():
    """ SAML Authentication """
    if 'SAML_PATH' not in app.config:
        return jsonify({"error": "This server doesn't sign people in with SAML.", "reason": "not_configured"}), 404
    req = prepare_flask_request(request)
    auth = init_saml_auth(req)
    errors = []


    if 'sso' in request.args:
        return redirect(auth.login(return_to=request.referrer))
        # If AuthNRequest ID need to be stored in order to later validate it, do instead
        # sso_built_url = auth.login()
        # session['AuthNRequestID'] = auth.get_last_request_id()
        # return redirect(sso_built_url)
    elif 'slo' in request.args:
        name_id = session_index = name_id_format = name_id_nq = name_id_spnq = None
        if 'samlNameId' in session:
            name_id = session['samlNameId']
        if 'samlSessionIndex' in session:
            session_index = session['samlSessionIndex']
        if 'samlNameIdFormat' in session:
            name_id_format = session['samlNameIdFormat']
        if 'samlNameIdNameQualifier' in session:
            name_id_nq = session['samlNameIdNameQualifier']
        if 'samlNameIdSPNameQualifier' in session:
            name_id_spnq = session['samlNameIdSPNameQualifier']
        session.clear()
        return redirect(auth.logout(name_id=name_id, session_index=session_index, nq=name_id_nq, name_id_format=name_id_format, spnq=name_id_spnq))
    elif 'acs' in request.args:
        request_id = None
        if 'AuthNRequestID' in session:
            request_id = session['AuthNRequestID']

        auth.process_response(request_id=request_id)
        errors = auth.get_errors()
        if len(errors) == 0:
            if 'AuthNRequestID' in session:
                del session['AuthNRequestID']

            saml_attributes = dict(auth.get_attributes())
            saml_profile, saml_picture = directory_profile(saml_attributes, profile_attributes('SAML'))
            session['samlUserdata'] = saml_attributes
            session['samlNameId'] = auth.get_nameid()
            session['samlNameIdFormat'] = auth.get_nameid_format()
            session['samlNameIdNameQualifier'] = auth.get_nameid_nq()
            session['samlNameIdSPNameQualifier'] = auth.get_nameid_spnq()
            session['samlSessionIndex'] = auth.get_session_index()

            if not session['samlUserdata']:
              errors.append(f"samlUserdata is empty.")
              return " ".join(errors), 403
            else: 
            # if len(session['samlUserdata']) > 0:
              samlUserdata = session['samlUserdata']
              user_info: dict[str, Any] = {
              "login_type": login_type,
              # "is_ldap": False,
              # "is_sso": True,
              "user_name": samlUserdata.get(saml_attr_user_name, [])[0],
              "full_name": samlUserdata.get(saml_attr_common_name, [])[0],
              "email": samlUserdata.get(saml_attr_email, [])[0],
              "data": dict(samlUserdata),
              "profile": saml_profile,
              "picture": saml_picture,
              }
              if is_login_restricted and not is_authorized_user(user_info):
                logger.info("Sign-in refused by the login rules: %s", user_info['user_name'])
                errors.append(not_authorized_error)
                session.clear()
                return " ".join(errors), 403

            user = discard_unconfirmed(User.query.filter_by(user_name=user_info.get("user_name")).one_or_none())
            # a name chosen at a public provider (GitHub, Google...) by whoever signed in first isn't this person's
            from ..sign_in.presets import public_account
            if user is not None and public_account(user):
              session.clear()
              audit('auth.login_failed', 'user', user.id, user.user_name, meta={"reason": "account_exists", "login_type": "SAML"})
              db_session.commit()
              return redirect("/login?error=account_exists")
            if user is None and signup_limits.is_blocked(user_info.get("email")):
              # auth.blocked_email_domains: no new account
              session.clear()
              audit('auth.login_failed', 'user', None, user_info.get("user_name"), meta={"reason": "email_blocked", "login_type": "SAML", "email": user_info.get("email")})
              db_session.commit()
              return redirect("/login?error=not_allowed")
            if user:
              user = update_user(user, user_info)
            else:
              user = create_user(user_info)
            if user.status == 'disabled' or identities.is_unlinked(user, 'saml'):
              reason = user.status if user.status == 'disabled' else 'unlinked'
              session.clear()
              audit('auth.login_failed', 'user', user.id, user.user_name, meta={"reason": reason, "login_type": "SAML"})
              db_session.commit()
              return redirect(f"/login?error={'user_disabled' if reason == 'disabled' else 'unlinked'}")
            finish_sign_in(user, 'saml', subject=session.get('samlNameId') or user.user_name, claims={k: v for k, v in (session.get('samlUserdata') or {}).items()})
            return redirect(safe_redirect_url(request.form.get('RelayState')))
    elif 'sls' in request.args:
        request_id = None
        if 'LogoutRequestID' in session:
            request_id = session['LogoutRequestID']
        dscb = lambda: session.clear()
        url = auth.process_slo(request_id=request_id, delete_session_cb=dscb)
        errors = auth.get_errors()
        if len(errors) == 0:
            if url is not None:
                # our answer to the IdP's logout request: to its SLO URL, from our SAML settings
                return redirect(url)
            # the IdP's answer to our logout
            return redirect(safe_redirect_url(request.args.get('RelayState')))

    # Handle bad requests:
    # raise Exception(" ".join(errors))
    logger.warning("SAML sign-in failed: %s", " ".join(errors))
    return " ".join(errors), 403


def safe_redirect_url(url) -> str:
  """Where to send users after they sign in: only our own pages, to avoid open redirects"""
  from urllib.parse import urlparse
  from ..actor import own_origins
  if not url or not isinstance(url, str):
    return '/'
  # Browsers drop tabs and newlines from URLs: "/<tab>/host" goes to another website
  if any(ord(c) < 0x20 or ord(c) == 0x7f for c in url):
    return '/'
  parsed = urlparse(url)
  if not parsed.scheme and not parsed.netloc and url.startswith('/') and not url.startswith('//') and '\\' not in url:
    return url
  if parsed.scheme in ('http', 'https') and (parsed.hostname or '').lower() in own_origins() and 'saml20' not in parsed.path:
    return url
  return '/'


def init_saml_auth(req):
    auth = OneLogin_Saml2_Auth(req, custom_base_path=app.config['SAML_PATH'])
    return auth

def prepare_flask_request(request):
    # If server is behind proxies or balancers use the HTTP_X_FORWARDED fields
    return {
        'https': 'on' if request.environ.get('HTTP_X_FORWARDED_PROTO') == 'https' else 'off',
        'http_host': request.environ.get('HTTP_X_FORWARDED_HOST'),
        'server_port': request.environ.get('HTTP_X_FORWARDED_PORT'),
        'script_name': request.path,
        'get_data': request.args.copy(),
        # Uncomment if using ADFS as IdP, https://github.com/onelogin/python-saml/pull/144
        # 'lowercase_urlencoding': True,
        'post_data': request.form.copy()
    }


@app.route('/api/v1/user/password', methods=['POST'])
@app.route('/api/v1/user/password/', methods=['POST'])
@session_required
def change_password():
  """{current_password, new_password}: local accounts change their password, from the web app. Their other browsers are signed out."""
  from ..first_admin import password_problem
  user = g.actor.user
  if (user.login_type or '').upper() != 'LOCAL' or not user.password:
    return jsonify({"error": "You don't have a local account: change your password where your company manages it.", "reason": "not_local"}), 400
  body = request.get_json(silent=True) or {}
  current_password, new_password = body.get('current_password'), body.get('new_password')
  if not isinstance(current_password, str) or not current_password or not check_password_hash(user.password, current_password):
    audit('user.password_change_failed', 'user', user.id, user.user_name)
    db_session.commit()
    return jsonify({"error": "Your current password is wrong.", "reason": "invalid_credentials", "field": "current_password"}), 403
  if problem := password_problem(new_password):
    return jsonify({"error": problem, "field": "new_password"}), 400
  user.password = generate_password_hash(str(new_password))
  current = g.get('session_row')
  signed_out = sessions.revoke_all(user.id, except_id=current.id if current is not None else None)
  audit('user.password_change', 'user', user.id, user.user_name, meta={"sessions_revoked": signed_out})
  db_session.commit()
  return jsonify({"signed_out": signed_out})
