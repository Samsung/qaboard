"""
A project's settings, from its Admin pages (docs/rfcs/project-admin.md): the quality gate's project rules,
and how long its batches wait for an agent.
Reading needs project.read: the rules a project is held to are not a secret for those who see its results.
Changing them needs project.access, like its Access page: owners, and the server's admins.
"""
from flask import request, jsonify, g

from backend import app, db_session
from ..audit import audit
from ..access import authorize, can, denied
from ..project_settings import SettingsError, clean_agents, clean_gate, describe_yaml_gate, gate_changes, get_settings, save_section
from .access import project_param, may_manage
from .auth import login_required
from ..reference_branch import reference_branch_of
from ..settings import setting


def reference_gate(project_id):
  """The gate of the project's qaboard.yaml, as its reference branch last sent it"""
  from ..models import Project
  project = db_session.get(Project, project_id)
  config = (project.data or {}).get('qatools_config') if project is not None else None
  described = describe_yaml_gate(config)
  return {**described, 'branch': reference_branch_of(project.data if project is not None else None), 'exists': project is not None}


def serialize(project_id):
  settings = get_settings(db_session, project_id)
  data = (settings.data or {}) if settings is not None else {}
  updated = (settings.updated or {}) if settings is not None else {}

  def last_change(section):
    change = updated.get(section)
    return {"at": change.get('at'), "by": change.get('by')} if isinstance(change, dict) else None

  return {
    "project": project_id,
    "can_manage": can('project.access', project_id),
    "gate": data.get('gate'),
    "gate_updated": last_change('gate'),
    # null: the server's applies
    "agents": {"wait_minutes": (data.get('agents') or {}).get('wait_minutes'), "server_wait_minutes": setting('agents.wait_minutes')},
    "agents_updated": last_change('agents'),
    "reference": reference_gate(project_id),
  }


@app.route('/api/v1/project/settings', methods=['GET'])
@app.route('/api/v1/project/settings/', methods=['GET'])
def project_settings():
  project_id, error = project_param(request.args.get('project'))
  if error:
    return error
  decision = authorize(g.actor, 'project.read', project_id)
  if not decision.allowed:
    return denied(decision)
  return jsonify(serialize(project_id))


@app.route('/api/v1/project/settings/gate', methods=['POST'])
@app.route('/api/v1/project/settings/gate/', methods=['POST'])
@login_required
def set_project_gate():
  body = request.get_json(silent=True) or {}
  project_id, error = project_param(body.get('project'))
  if error:
    return error
  if forbidden := may_manage(project_id):
    return forbidden
  if 'gate' not in body:
    return jsonify({"error": "`gate` is required: the settings, or null to remove them"}), 400
  try:
    gate = clean_gate(body['gate'])
  except SettingsError as e:
    return jsonify({"error": str(e)}), 400
  before, after = save_section(db_session, project_id, 'gate', gate, user=g.actor.user)
  changes = gate_changes(before, after)
  if changes:
    audit('project_settings.update', 'project', project_id, project_id, project_id=project_id, changes=changes, meta={"section": "gate"})
  db_session.commit()
  return jsonify(serialize(project_id))


@app.route('/api/v1/project/settings/agents', methods=['POST'])
@app.route('/api/v1/project/settings/agents/', methods=['POST'])
@login_required
def set_project_agents():
  """How long the project's batches wait when no agent can take them (agents.wait_minutes), null for the server's"""
  body = request.get_json(silent=True) or {}
  project_id, error = project_param(body.get('project'))
  if error:
    return error
  if forbidden := may_manage(project_id):
    return forbidden
  if 'wait_minutes' not in body:
    return jsonify({"error": "`wait_minutes` is required: a number of minutes, or null for the server's"}), 400
  try:
    agents = clean_agents(body['wait_minutes'])
  except SettingsError as e:
    return jsonify({"error": str(e)}), 400
  before, after = save_section(db_session, project_id, 'agents', agents, user=g.actor.user)
  if before != after:
    changes = {"wait_minutes": {"from": (before or {}).get('wait_minutes'), "to": (after or {}).get('wait_minutes')}}
    audit('project_settings.update', 'project', project_id, project_id, project_id=project_id, changes=changes, meta={"section": "agents"})
  db_session.commit()
  return jsonify(serialize(project_id))
