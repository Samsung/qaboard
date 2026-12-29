"""
What users manage about themselves: their preferences (they follow them from browser to browser),
their own security events (sign-ins, tokens, devices), and their groups, which they can have read again from the
directory or the IdP when they were just added to one (backend/access/refresh.py).
"""
import json

from flask import request, jsonify, g
from sqlalchemy import or_
from sqlalchemy.orm.attributes import flag_modified

from backend.flask_app import app
from backend.database import db_session
from ..models import AuditEvent
from .. import tokens as tokens_lib
from .auth import login_required
from .audit_log import page_of_events
from ..public_ids import resolves
from ..models import User


MAX_PREFERENCES_BYTES = 64 * 1024


def preferences_answer(user):
  return jsonify({"preferences": user.preferences or {}, "updated_at": tokens_lib.iso(user.preferences_updated_at)})


@app.route('/api/v1/user/preferences', methods=['GET'])
@app.route('/api/v1/user/preferences/', methods=['GET'])
@login_required
def get_preferences():
  return preferences_answer(g.actor.user)


@app.route('/api/v1/user/preferences', methods=['POST'])
@app.route('/api/v1/user/preferences/', methods=['POST'])
@login_required
def update_preferences():
  """Merges the top-level keys it gets, `null` removes one"""
  body = request.get_json(silent=True) or {}
  changes = body.get('preferences')
  if not isinstance(changes, dict):
    return jsonify({"error": "Send {\"preferences\": {\"key\": value}}"}), 400
  user = g.actor.user
  preferences = {**(user.preferences or {})}
  for key, value in changes.items():
    if value is None:
      preferences.pop(key, None)
    else:
      preferences[key] = value
  if len(json.dumps(preferences)) > MAX_PREFERENCES_BYTES:
    return jsonify({"error": f"Preferences are limited to {MAX_PREFERENCES_BYTES // 1024} KiB."}), 413
  user.preferences = preferences
  flag_modified(user, 'preferences')
  user.preferences_updated_at = tokens_lib.utcnow()
  db_session.commit()
  return preferences_answer(user)


@app.route('/api/v1/user/audit', methods=['GET'])
@app.route('/api/v1/user/audit/', methods=['GET'])
@login_required
def my_audit_events():
  if g.actor.limited_to_projects:
    return jsonify({"error": "This token is limited to some projects: it can't read your activity in all of them.", "reason": "limited_token"}), 403
  user = g.actor.user
  query = AuditEvent.query.filter(or_(
    AuditEvent.actor_user_id == user.id,
    (AuditEvent.target_type == 'user') & (AuditEvent.target_id == str(user.id)),
  ))
  answer, error = page_of_events(query)
  return error or jsonify(answer)


def groups_answer(user, refreshed=None):
  from ..models import Group, GroupMember
  from ..access import refresh
  rows = (db_session.query(Group, GroupMember).join(GroupMember, GroupMember.group_id == Group.id)
          .filter(GroupMember.user_id == user.id).order_by(Group.name).all())
  return {
    "groups": [{"id": group.id, "public_id": group.public_id, "name": group.name, "source": member.source} for group, member in rows],
    # where we read them from, when: nothing for local and SAML accounts (admins add them, or they sign in again)
    "sources": refresh.source_names(user) if refresh.refreshable_user(g.actor) else [],
    "refreshed_at": tokens_lib.iso(user.groups_refreshed_at),
    **({"refresh": refreshed.as_json()} if refreshed is not None else {}),
  }


@app.route('/api/v1/user/groups', methods=['GET'])
@app.route('/api/v1/user/groups/', methods=['GET'])
@login_required
def my_groups():
  return jsonify(groups_answer(g.actor.user))


@app.route('/api/v1/user/groups/refresh', methods=['POST'])
@app.route('/api/v1/user/groups/refresh/', methods=['POST'])
@login_required
def refresh_my_groups():
  """Reads the user's groups again from LDAP and the IdPs that refresh groups, without signing out and in"""
  from ..access import refresh
  user = refresh.refreshable_user(g.actor)
  if user is None:
    return jsonify({"error": "Only people's accounts have groups to refresh.", "reason": "not_refreshable"}), 400
  refreshed = refresh.refresh(user, refresh.ASKED_EVERY, 'asked')
  if refreshed is None:
    return jsonify({"error": "Your groups don't come from a directory QA-Board can read again: admins add you to groups, or sign out and in again.",
                    "reason": "not_refreshable", **groups_answer(user)}), 400
  if refreshed.throttled:
    return jsonify({"error": "Your groups were read again a moment ago: try again in a minute.", "reason": "throttled", **groups_answer(user, refreshed)}), 429
  return jsonify(groups_answer(user, refreshed))


@app.route('/api/v1/users/<ref:user_id>/picture', methods=['GET'])
@app.route('/api/v1/users/<ref:user_id>/picture/', methods=['GET'])
@login_required
@resolves(User, 'user_id')
def user_picture(user_id):
  """
  Users' pictures, from their sign-in method (backend/sign_in/profiles.py), for signed-in users. The web app links them
  with ?v=<hash>, so browsers keep them a day and ask again with the ETag.
  """
  from flask import make_response
  from ..models import UserPicture
  row = db_session.get(UserPicture, user_id)
  # only with the ?v= of the URLs answers give (avatar_url): user ids are sequential, and enumerating them must not
  # list everyone's pictures (users.directory)
  version = request.args.get('v') or ''
  if row is None or len(version) < 12 or not row.sha256.startswith(version):
    return jsonify({"error": "This user has no picture."}), 404
  etag = f'"{row.sha256[:32]}"'
  if request.if_none_match and etag.strip('"') in request.if_none_match:
    response = make_response('', 304)
  else:
    response = make_response(row.data)
    response.headers['Content-Type'] = row.content_type
  response.headers['ETag'] = etag
  response.headers['Cache-Control'] = 'private, max-age=86400'
  response.headers['X-Content-Type-Options'] = 'nosniff'
  response.headers['Content-Security-Policy'] = "default-src 'none'; sandbox"
  return response
