"""
The secrets of a project or folder, for its integrations (backend/project_secrets.py):
- GET    /api/v1/project/secrets?project=           their names, hosts and use, never their values: developers
- PUT    /api/v1/project/secrets?project=           {name, value?, hosts, note?}: owners, signed in in the browser
- DELETE /api/v1/project/secrets/<name>?project=    owners, signed in in the browser
`project` can be a folder: its projects use its secrets, unless they have one of the same name.
"""
from flask import request, jsonify, g

from backend.flask_app import app
from backend.database import db_session
from .. import project_secrets
from ..access import authorize, denied
from ..access.grants import AccessError, clean_path
from ..audit import audit
from .auth import authenticated, session_required


def scope_of(permission: str):
  """(the project or folder of ?project=, None), or (None, the refusal)"""
  try:
    scope = clean_path(request.args.get('project'))
  except AccessError as e:
    return None, (jsonify({"error": e.message, "reason": "project_required"}), e.status)
  decision = authorize(g.actor, permission, scope)
  if not decision.allowed:
    return None, denied(decision)
  return scope, None


def error(e: project_secrets.SecretError):
  return jsonify({"error": e.message, "reason": e.reason}), e.status


@app.route('/api/v1/project/secrets', methods=['GET'])
@authenticated
def get_project_secrets():
  """{secrets: [...], can_manage}: what the developers need to write integrations, and who can change them"""
  # developers write the integrations that name them
  scope, refused = scope_of('project.history')
  if refused:
    return refused
  can_manage = authorize(g.actor, 'project.access', scope).allowed
  secrets = project_secrets.listed(scope)
  # a folder's secrets are changed by the folder's owners
  manages = {s["scope"]: authorize(g.actor, 'project.access', s["scope"]).allowed for s in secrets if s["scope"] != scope}
  for secret in secrets:
    secret["can_manage"] = can_manage if secret["scope"] == scope else manages[secret["scope"]]
  return jsonify({"project": scope, "secrets": secrets, "can_manage": can_manage})


@app.route('/api/v1/project/secrets', methods=['PUT'])
@session_required
def put_project_secret():
  scope, refused = scope_of('project.access')
  if refused:
    return refused
  body = request.get_json(silent=True)
  if not isinstance(body, dict):
    return jsonify({"error": "Expected a JSON object: {name, value, hosts, note}", "reason": "invalid_secret"}), 400
  try:
    row, created, changes = project_secrets.save(scope, body, g.actor.user)
  except project_secrets.SecretError as e:
    db_session.rollback()
    return error(e)
  audit('project_secret.create' if created else 'project_secret.update', 'project_secret', row.name, f"{row.name} ({scope})",
        project_id=scope, meta={"scope": scope, "name": row.name, "hosts": list(row.hosts or []), **({} if created else {"changes": changes})})
  db_session.commit()
  return jsonify({"secret": project_secrets.describe(row)}), 201 if created else 200


@app.route('/api/v1/project/secrets/<name>', methods=['DELETE'])
@session_required
def delete_project_secret(name):
  scope, refused = scope_of('project.access')
  if refused:
    return refused
  row = project_secrets.delete(scope, name)
  if row is None:
    return jsonify({"error": f"{scope} has no secret {name}.", "reason": "not_found"}), 404
  audit('project_secret.delete', 'project_secret', name, f"{name} ({scope})", project_id=scope,
        meta={"scope": scope, "name": name, "hosts": list(row.hosts or [])})
  db_session.commit()
  return jsonify({"deleted": True})
