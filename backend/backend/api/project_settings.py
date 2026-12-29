"""
A project's settings, from its Admin pages (docs/rfcs/project-admin.md): the quality gate's project rules, which metrics
come first and how changes are judged (the Quality page), how long its batches wait for an agent, and how long its
results are kept (backend/retention.py).
Reading needs project.read: the rules a project is held to are not a secret for those who see its results.
Changing them needs project.access, like its Access page: owners, and the server's admins. Only admins override the retention.
"""
from flask import request, jsonify, g

from backend.flask_app import app
from backend.database import db_session
from .. import retention
from ..audit import audit, diff
from ..access import authorize, can, denied
from ..project_settings import SettingsError, METRICS_KEYS, clean_agents, clean_gate, clean_metrics, describe_yaml_gate, gate_changes, get_settings, save_section
from ..metrics_recap import metrics_recap
from .access import project_param, may_manage
from .auth import login_required, reads_only
from ..clock import utcnow
from ..jobs.common import SkipProject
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
    "metrics": data.get('metrics'),
    "metrics_updated": last_change('metrics'),
    # null: the server's applies
    "agents": {"wait_minutes": (data.get('agents') or {}).get('wait_minutes'), "server_wait_minutes": setting('agents.wait_minutes')},
    "agents_updated": last_change('agents'),
    "reference": reference_gate(project_id),
    "retention": retention.serialize(db_session, project_id),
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


@app.route('/api/v1/project/settings/metrics', methods=['POST'])
@app.route('/api/v1/project/settings/metrics/', methods=['POST'])
@login_required
def set_project_metrics():
  """The metrics shown first, in order, and which way is better for those the owners decide: null removes them"""
  body = request.get_json(silent=True) or {}
  project_id, error = project_param(body.get('project'))
  if error:
    return error
  if forbidden := may_manage(project_id):
    return forbidden
  if 'metrics' not in body:
    return jsonify({"error": "`metrics` is required: {key, definitions, count_failed_runs}, or null to remove them"}), 400
  try:
    metrics = clean_metrics(body['metrics'])
  except SettingsError as e:
    return jsonify({"error": str(e)}), 400
  before, after = save_section(db_session, project_id, 'metrics', metrics, user=g.actor.user)
  changes = gate_changes(before, after, METRICS_KEYS)
  if changes:
    audit('project_settings.update', 'project', project_id, project_id, project_id=project_id, changes=changes, meta={"section": "metrics"})
  db_session.commit()
  return jsonify(serialize(project_id))


@app.route('/api/v1/project/metrics', methods=['GET'])
@app.route('/api/v1/project/metrics/', methods=['GET'])
def project_metrics():
  """What the project measures, and how its reference branch does: for its Quality page (backend/metrics_recap.py)"""
  project_id, error = project_param(request.args.get('project'))
  if error:
    return error
  decision = authorize(g.actor, 'project.read', project_id)
  if not decision.allowed:
    return denied(decision)
  return jsonify(metrics_recap(db_session, project_id))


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


@app.route('/api/v1/project/settings/retention', methods=['POST'])
@app.route('/api/v1/project/settings/retention/', methods=['POST'])
@login_required
def set_project_retention():
  """How long the project's results and artifacts are kept, null for the parent project's, else the server's default"""
  body = request.get_json(silent=True) or {}
  project_id, error = project_param(body.get('project'))
  if error:
    return error
  if forbidden := may_manage(project_id):
    return forbidden
  if 'retention' not in body:
    return jsonify({"error": "`retention` is required: the settings, or null to inherit them"}), 400
  try:
    value = retention.clean_retention(body['retention'])
    retention.check_max(value, retention.of_server(db_session).max)
  except retention.RetentionError as e:
    return jsonify({"error": str(e)}), 400
  # what applied may still come from qaboard.yaml
  before = retention.serialize(db_session, project_id)["own"]
  save_section(db_session, project_id, retention.SECTION, value, user=g.actor.user)
  audit_retention(project_id, retention.SECTION, before, value)
  db_session.commit()
  return jsonify(serialize(project_id))


@app.route('/api/v1/project/settings/retention/override', methods=['POST'])
@app.route('/api/v1/project/settings/retention/override/', methods=['POST'])
@login_required
def override_project_retention():
  """Admins impose how long a project's results and artifacts are kept, over what its owners set. null removes it"""
  body = request.get_json(silent=True) or {}
  project_id, error = project_param(body.get('project'))
  if error:
    return error
  if forbidden := may_manage(project_id):
    return forbidden
  if not g.actor.acts_as_admin:
    return jsonify({"error": "Only QA-Board admins override how long a project keeps its results.", "reason": "not_admin"}), 403
  if 'override' not in body:
    return jsonify({"error": "`override` is required: `results`, `artifacts` and `reason`, or null to remove it"}), 400
  try:
    value = retention.clean_override(body['override'])
  except retention.RetentionError as e:
    return jsonify({"error": str(e)}), 400
  before, after = save_section(db_session, project_id, retention.OVERRIDE, value, user=g.actor.user)
  audit_retention(project_id, retention.OVERRIDE, before, after)
  db_session.commit()
  return jsonify(serialize(project_id))


def audit_retention(project_id, section, before, after):
  changes = diff(before or {}, after or {})
  if changes or (before is None) != (after is None):
    audit('project_settings.update', 'project', project_id, project_id, project_id=project_id, changes=changes, meta={"section": section})


@app.route('/api/v1/project/settings/retention/preview', methods=['POST'])
@app.route('/api/v1/project/settings/retention/preview/', methods=['POST'])
@login_required
@reads_only
def preview_project_retention():
  """What the next cleanup would delete in the project: as it is, or with other `retention` settings (null: inherited)"""
  from ..clean import preview
  from ..models import Project
  from ..storage_rules import cleans_results
  body = request.get_json(silent=True) or {}
  project_id, error = project_param(body.get('project'))
  if error:
    return error
  decision = authorize(g.actor, 'project.read', project_id)
  if not decision.allowed:
    return denied(decision)
  try:
    if 'retention' in body:
      section = retention.clean_retention(body['retention'])
      keeps = retention.of_project(db_session, project_id, try_section=section)
    else:
      keeps = retention.of_project(db_session, project_id)
  except retention.RetentionError as e:
    return jsonify({"error": str(e)}), 400
  answer = {"project": project_id, "applies": retention.describe(keeps), "cleanup": cleans_results(project_id), "deletes": None, "error": keeps.error}
  if not keeps.error and db_session.get(Project, project_id) is not None:
    try:
      answer["deletes"] = preview(project_id, keeps, utcnow())
    except SkipProject as e:
      # the cleanups skip it too
      answer["error"] = str(e)
  return jsonify(answer)
