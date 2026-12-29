"""
The setup page of a new server (/setup in the web app): whoever has the setup token creates the first admin.
See backend/first_admin.py.
"""
import logging
from flask import request, jsonify

from backend.flask_app import app
from backend.database import db_session
from ..audit import audit
from .. import first_admin

logger = logging.getLogger(__name__)


@app.route('/api/v1/setup', methods=['GET'])
@app.route('/api/v1/setup/', methods=['GET'])
def setup_status():
  return jsonify({
    "open": first_admin.setup_open(),
    "default_user_name": first_admin.DEFAULT_ADMIN_USER,
    "min_password_length": first_admin.MIN_PASSWORD_LENGTH,
    "recommended_settings": first_admin.RECOMMENDED_SETTINGS,
    # who uses the server: what each answer saves, and the answer chosen by default (QABOARD_SETUP_PROFILE)
    "profiles": first_admin.PROFILES,
    "profile": first_admin.env_profile()[0],
  })


@app.route('/api/v1/setup', methods=['POST'])
@app.route('/api/v1/setup/', methods=['POST'])
def setup_first_admin():
  """
  {token, user_name, password, full_name?, email?, defaults?: recommended (default) | open, profile?}: creates the
  first admin, and signs them in. "recommended" saves first_admin.RECOMMENDED_SETTINGS: projects are created by the
  members of their namespace, and are internal, with signed-in users as viewers. "open" keeps the defaults, what servers
  did before. Either way, first_admin.NEW_SERVER_SETTINGS are saved, then the settings of `profile`, who uses the
  server (first_admin.PROFILES; by default QABOARD_SETUP_PROFILE's, else one-organization).
  """
  body = request.get_json(silent=True) or {}
  if not first_admin.setup_open():
    return jsonify({"error": "QA-Board is already set up: sign in, or ask an admin for an account.", "reason": "setup_done"}), 409
  if not first_admin.check_setup_token(body.get('token')):
    # never the token they sent: it's a secret, maybe a typo of the real one
    audit('setup.token_rejected', meta={"user_name": str(body.get('user_name') or '')[:100]})
    db_session.commit()
    return jsonify({"error": "This isn't the setup token. Copy it from the server's logs, or run `qaboard-admin setup-token` on the server.", "reason": "invalid_setup_token", "field": "token"}), 403

  user_name = body.get('user_name')
  user_name = user_name.strip() if isinstance(user_name, str) else user_name
  email = (body.get('email') or '').strip() or None
  full_name = (body.get('full_name') or '').strip() or None
  password = body.get('password')
  from sqlalchemy import text
  # two people setting up at once: only one becomes the first admin
  db_session.execute(text("SELECT pg_advisory_xact_lock(hashtext('qaboard-first-admin'))"))
  if not first_admin.setup_open():
    db_session.rollback()
    return jsonify({"error": "Someone just set up QA-Board: sign in, or ask them for an account.", "reason": "setup_done"}), 409
  for field, problem in [('user_name', first_admin.user_name_problem(user_name)), ('email', first_admin.email_problem(email)),
                         ('password', first_admin.password_problem(password))]:
    if problem:
      db_session.rollback()
      return jsonify({"error": problem, "reason": "invalid", "field": field}), 400

  defaults = body.get('defaults') or 'recommended'
  if defaults not in ('recommended', 'open'):
    db_session.rollback()
    return jsonify({"error": "defaults is \"recommended\" or \"open\".", "reason": "invalid", "field": "defaults"}), 400
  profile = body.get('profile') or first_admin.env_profile()[0]
  if profile not in first_admin.PROFILES:
    db_session.rollback()
    return jsonify({"error": f"profile is {' or '.join(first_admin.PROFILES)}.", "reason": "invalid", "field": "profile"}), 400

  user = first_admin.new_local_user(str(user_name), str(password), full_name=full_name, email=email, is_admin=True)
  audit('setup.first_admin', 'user', user.id, user.user_name, user=user, meta={"login_type": "LOCAL", "defaults": defaults, "profile": profile})
  first_admin.save_new_server_settings(user, recommended=defaults == 'recommended', profile=profile)
  db_session.commit()
  logger.info("%s set up QA-Board: they're its first admin", user.user_name)

  from ..sign_in.accounts import finish as finish_sign_in
  from ..admins import is_admin
  finish_sign_in(user, 'local')
  return jsonify({
    "user_id": user.id,
    "user_name": user.user_name,
    "full_name": user.full_name,
    "email": user.email,
    "status": user.status,
    "is_admin": is_admin(user),
  }), 201
