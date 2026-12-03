"""
Agents (`qa agent run`, backend/agents.py, docs/design/batch-agents.md).

POST /api/v1/agents/claim                    an agent asks for work: {request} or {request: null}. Its token only.
POST /api/v1/agents/requests/<id>/report     what it says of the request it claimed. Its token only.
GET  /api/v1/agents?project=                 a project's agents and its latest requests, for who reads the project
"""
from flask import request, jsonify, g

from backend import app, db_session
from .. import agents
from ..input_collections import clean_project, CollectionError
from .auth import require_project_access


def agent_token():
  """(the agent's token, None) or (None, the refusal)"""
  token = g.actor.token if g.get('actor') is not None else None
  if not agents.is_agent_token(token):
    return None, (jsonify({"error": "Only an agent's token does this: a service account's token with the \"agent\" scope.", "reason": "agent_token_required"}), 403)
  if not agents.enabled():
    return None, (jsonify({"error": "This server starts batches itself (QABOARD_TUNING_RUNNER): it gives none to agents.", "reason": "agents_disabled"}), 409)
  return token, None


def info_of(body: dict) -> dict:
  """What an agent says of itself, shown to its projects' people: short texts only"""
  def texts(value):
    return [str(v)[:200] for v in value[:20]] if isinstance(value, list) else None
  return {
    "version": str(body['version'])[:50] if body.get('version') else None,
    "refs": texts(body.get('refs')), "repositories": texts(body.get('repositories')),
    "busy": body.get('busy') is True,
  }


@app.route('/api/v1/agents/claim', methods=['POST'])
def agent_claim():
  """{version, refs, repositories, busy} => {request}: the next batch to run, or null. Asked every few seconds."""
  token, refused = agent_token()
  if refused:
    return refused
  body = request.get_json(silent=True)
  claimed = agents.claim(token, info_of(body if isinstance(body, dict) else {}))
  return jsonify({"request": claimed, "interval": 5})


@app.route('/api/v1/agents/requests/<request_id>/report', methods=['POST'])
def agent_report(request_id):
  """{claim_id, status: running|done|failed|stopped, exit_code?, message?, log?} => {status, stop}"""
  token, refused = agent_token()
  if refused:
    return refused
  body = request.get_json(silent=True)
  try:
    return jsonify(agents.report(token, request_id, body if isinstance(body, dict) else {}))
  except agents.ReportError as e:
    db_session.rollback()
    return jsonify({"error": str(e), **({"reason": e.reason} if e.reason else {})}), e.status


@app.route('/api/v1/agents', methods=['GET'])
@app.route('/api/v1/agents/', methods=['GET'])
def list_agents():
  try:
    project_id = clean_project(request.args.get('project'))
  except CollectionError as e:
    return jsonify({"error": str(e)}), 400
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  return jsonify({"enabled": agents.enabled(), "agents": agents.serving(project_id), "requests": agents.of_project(project_id)})
