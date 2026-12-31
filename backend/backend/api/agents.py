"""
Agents (`qa agent run`, backend/agents.py, docs/design/batch-agents.md).

POST /api/v1/agents/claim                    an agent asks for work: {request} or {request: null}. Its token only.
POST /api/v1/agents/requests/<id>/report     what it says of the request it claimed. Its token only.
POST /api/v1/agents/params/<id>/report       its answer to the tuning form's question it claimed (backend/params_agents.py)
POST /api/v1/agents/exports/<id>/...         the exports it claimed (api/export_agents.py)
GET  /api/v1/agents?project=                 a project's agents and its latest requests, for who reads the project
GET  /api/v1/agents/requests/<id>/log.txt    the end of the output of the batch an agent ran, for the logs page
GET, PUT, DELETE /api/v1/agents/dispatch?project=   the CI workflow that runs a project's (or a folder's) batches
                                             when none of its agents is online, for its owners (backend/agent_dispatch.py)
"""
from flask import request, jsonify, g, make_response

from backend.flask_app import app
from backend.database import db_session
from .. import agents, agent_dispatch, export_agents, params_agents
from ..access import authorize, denied
from ..access.grants import AccessError, clean_path
from ..audit import audit
from .auth import authenticated, session_required
from ..inputs.collections import clean_project, CollectionError
from .auth import require_project_access


def agent_token():
  """(the agent's token, None) or (None, the refusal)"""
  token = g.actor.token if g.get('actor') is not None else None
  if not agents.is_agent_token(token):
    return None, (jsonify({"error": "Only an agent's token does this: a service account's token with the \"agent\" scope.", "reason": "agent_token_required"}), 403)
  return token, None


def info_of(body: dict) -> dict:
  """What an agent says of itself, shown to its projects' people: short texts only"""
  def texts(value):
    return [str(v)[:200] for v in value[:20]] if isinstance(value, list) else None
  return {
    "version": str(body['version'])[:50] if body.get('version') else None,
    "refs": texts(body.get('refs')), "repositories": texts(body.get('repositories')),
    "busy": body.get('busy') is True, "server_batches": body.get('server_batches') is True,
    # the folders it writes exports into (backend/export_agents.py), by name; whether it runs batches (default: yes)
    "export_roots": export_agents.clean_roots(body.get('export_roots')), "batches": body.get('batches') is not False,
    # whether it describes parameters for the tuning form (backend/params_agents.py): older agents don't say
    "params": body.get('params') is True,
  }


@app.route('/api/v1/agents/claim', methods=['POST'])
def agent_claim():
  """
  {version, refs, repositories, busy, export_roots?, batches?, params?} => {request}: the next batch to run, export to
  write (`kind`: "export", backend/export_agents.py) or parameters to describe (`kind`: "params",
  backend/params_agents.py), or null. Asked every few seconds.
  With `check_access: true` (once, when the agent starts), also `not_allowed`: {account, projects} the agent reads but
  whose batches it doesn't get, as its account isn't a developer there, or null (agents.not_allowed).
  """
  token, refused = agent_token()
  if refused:
    return refused
  body = request.get_json(silent=True)
  body = body if isinstance(body, dict) else {}
  # before the claim, which can't be given again if this fails
  access = {"not_allowed": agents.not_allowed(token)} if body.get('check_access') is True else {}
  # what someone waits for in the tuning form and batches, in turns, then the exports to write in its folders
  first, others = (params_agents.claim,), (export_agents.claim,)
  if params_agents.batches_turn(token):
    first, others = (), (*first, *others)
  claimed = agents.claim(token, info_of(body), others=others, first=first)
  return jsonify({"request": claimed, "interval": 5, **access})


def reported(report, id):
  """The answer to an agent's report on what it claimed: `report(its token, id, body)` => {status, stop}"""
  token, refused = agent_token()
  if refused:
    return refused
  body = request.get_json(silent=True)
  try:
    return jsonify(report(token, id, body if isinstance(body, dict) else {}))
  except agents.ReportError as e:
    db_session.rollback()
    return jsonify({"error": str(e), **({"reason": e.reason} if e.reason else {})}), e.status


@app.route('/api/v1/agents/requests/<request_id>/report', methods=['POST'])
def agent_report(request_id):
  """{claim_id, status: running|done|failed|stopped, exit_code?, message?, log?} => {status, stop}"""
  return reported(agents.report, request_id)


@app.route('/api/v1/agents/params/<question_id>/report', methods=['POST'])
def agent_params_report(question_id):
  """{claim_id, status: running|done|failed|stopped|declined, answer?, message?} => {status, stop}. `answer`: what `qa batch --list-params` printed"""
  return reported(params_agents.report, question_id)


@app.route('/api/v1/agents/requests/<request_id>/log.txt', methods=['GET'])
def agent_request_log(request_id):
  """The end of the output of the `qa batch` an agent ran for a request, for who reads its project: the logs page reads it like a batch's log file"""
  found = agents.log_of(request_id)
  if found is None:
    return jsonify({"error": "This batch wasn't run by an agent."}), 404
  project_id, log = found
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  if not log:
    # like a log file that doesn't exist yet
    return jsonify({"error": "The agent sent no output yet."}), 404
  response = make_response(log.encode('utf-8'))
  response.mimetype = 'text/plain'
  response.headers['X-Content-Type-Options'] = 'nosniff'
  response.headers['Cache-Control'] = 'no-store'
  # the logs page asks for the end of the file (Range: bytes=-N)
  return response.make_conditional(request, accept_ranges=True, complete_length=response.content_length)


@app.route('/api/v1/agents', methods=['GET'])
@app.route('/api/v1/agents/', methods=['GET'])
def list_agents():
  try:
    project_id = clean_project(request.args.get('project'))
  except CollectionError as e:
    return jsonify({"error": str(e)}), 400
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  return jsonify({"enabled": True,
                  # false where the server starts batches too: agents then run the batches that ask for them (run_on)
                  "exclusive": agents.exclusive(),
                  # how long a batch waits when none can take it (0: until one comes)
                  "wait_minutes": agents.wait_minutes(project_id), "agents": agents.serving(project_id), "requests": agents.of_project(project_id),
                  # the CI workflow that runs batches when no agent is online, if it can
                  "dispatch": agent_dispatch.available(project_id)})


def dispatch_owner():
  """(the project or folder of ?project=, None) or (None, the refusal): for who manages its access, like its service accounts"""
  try:
    project = clean_path(request.args.get('project'))
  except AccessError as e:
    return None, (jsonify({"error": e.message}), e.status)
  decision = authorize(g.actor, 'project.access', project)
  if not decision.allowed:
    return None, denied(decision)
  return project, None


@app.route('/api/v1/agents/dispatch', methods=['GET'])
@authenticated
def get_agent_dispatch():
  """The CI workflow set for exactly this project or folder: {dispatch} or {dispatch: null}. Never its token."""
  project, refused = dispatch_owner()
  if refused:
    return refused
  from ..models import AgentDispatch
  row = AgentDispatch.query.filter(AgentDispatch.project == project).one_or_none()
  usable = row is not None and agent_dispatch.host_of(row)[0] is not None
  return jsonify({"dispatch": {**agent_dispatch.describe(row), "usable": usable, "problem": agent_dispatch.host_of(row)[1]} if row is not None else None})


@app.route('/api/v1/agents/dispatch', methods=['PUT'])
@session_required
def set_agent_dispatch():
  """
  {repo, workflow, ref?, host?, token?}: the GitHub Actions workflow QA-Board starts when a batch of the project (or
  of the folder's projects) waits and none of its agents is online. Checked with GitHub before it is saved.
  """
  project, refused = dispatch_owner()
  if refused:
    return refused
  body = request.get_json(silent=True)
  try:
    row, created = agent_dispatch.save(project, body if isinstance(body, dict) else {}, g.actor.user)
  except agent_dispatch.DispatchError as e:
    db_session.rollback()
    return jsonify({"error": str(e)}), e.status
  audit('agent_dispatch.set', 'project', project, project, project_id=project, meta={
    "provider": row.provider, "repo": row.repo, "workflow": row.workflow, "ref": row.ref, "host": row.host, "uses": "project" if row.secret_encrypted else "server", "created": created,
  })
  db_session.commit()
  return jsonify({"dispatch": agent_dispatch.describe(row)}), 201 if created else 200


@app.route('/api/v1/agents/dispatch', methods=['DELETE'])
@session_required
def delete_agent_dispatch():
  project, refused = dispatch_owner()
  if refused:
    return refused
  if not agent_dispatch.delete(project):
    return jsonify({"error": f"No CI workflow is set for {project}."}), 404
  audit('agent_dispatch.delete', 'project', project, project, project_id=project)
  db_session.commit()
  return jsonify({"deleted": True})
