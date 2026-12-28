"""
The limits on what a person does (backend/limits.py), as they and admins see them:
- GET /api/v1/limits/me: the signed-in user's new runs this month, and their limits
- GET /api/v1/admin/users/<id>/limits: a person's limits, what admins set for them, their runs this month
- PUT /api/v1/admin/users/<id>/limits {"limits": {"runs_per_person_month": 5000, "requests_per_minute": null}}: what
  admins set for them instead of the server's settings, all at once (null: no limit; a limit left out: the server's)
"""
from flask import request, jsonify, g
from sqlalchemy.orm.attributes import flag_modified

from backend.flask_app import app
from backend.database import db_session
from ..models import User
from ..audit import audit, diff
from ..public_ids import resolves
from .auth import admin_required, login_required
from .. import limits


@app.route('/api/v1/limits/me', methods=['GET'])
@app.route('/api/v1/limits/me/', methods=['GET'])
@login_required
def my_limits():
  user = g.actor.user
  return jsonify({
    "runs": limits.month_usage(user),
    "requests_per_minute": None if limits.accountable(user)[1] == 'admin' else limits.person_limit(user, 'requests_per_minute'),
  })


def _user_or_404(user_id):
  user = User.query.filter(User.id == user_id).one_or_none()
  if user is None:
    return None, (jsonify({"error": "This user doesn't exist."}), 404)
  return user, None


def _view(user) -> dict:
  return {"limits": limits.overrides_of(user), "runs": limits.month_usage(user)}


@app.route('/api/v1/admin/users/<ref:user_id>/limits', methods=['GET'])
@app.route('/api/v1/admin/users/<ref:user_id>/limits/', methods=['GET'])
@admin_required
@resolves(User, 'user_id')
def admin_user_limits(user_id):
  user, error = _user_or_404(user_id)
  if error:
    return error
  return jsonify(_view(user))


@app.route('/api/v1/admin/users/<ref:user_id>/limits', methods=['PUT'])
@app.route('/api/v1/admin/users/<ref:user_id>/limits/', methods=['PUT'])
@admin_required
@resolves(User, 'user_id')
def admin_set_user_limits(user_id):
  user, error = _user_or_404(user_id)
  if error:
    return error
  body = request.get_json(silent=True)
  try:
    overrides = limits.checked_overrides(body.get('limits') if isinstance(body, dict) else None)
  except ValueError as e:
    return jsonify({"error": str(e)}), 400
  before = dict(user.limits) if isinstance(user.limits, dict) else {}
  # "default": the server's setting, in what the audit log shows
  changes = diff({k: before.get(k, 'default') for k in limits.PERSON_LIMITS}, {k: overrides.get(k, 'default') for k in limits.PERSON_LIMITS})
  if changes:
    user.limits = overrides
    flag_modified(user, 'limits')
    audit('user.limits', 'user', user.id, user.user_name, changes=changes)
    db_session.commit()
  return jsonify(_view(user))
