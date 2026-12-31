"""
The admin panel's groups (members and the sign-in rules that fill them) and roles on all projects (Appendix D.5).
"""
from flask import request, jsonify, g
from sqlalchemy import func
from sqlalchemy.orm import selectinload

from backend.flask_app import app
from backend.database import db_session
from ..audit import audit, diff
from ..access.grants import AccessError, parse_expiry, set_grant, serialize as serialize_grant, serialize_many as serialize_grants, changed
from ..tokens import iso, utcnow
from ..sign_in.profiles import avatar_url
from .auth import admin_required
from ..public_ids import resolves, find
from ..models import Group, RoleGrant, User
from .access import access_error


def count_per_group(model, group_ids) -> dict:
  """{group id: how many rows of `model` (members, rules) it has}, in one query. Groups without any are missing"""
  return dict(db_session.query(model.group_id, func.count(model.id)).filter(model.group_id.in_(group_ids)).group_by(model.group_id).all())


def serialize_groups(groups: list) -> list:
  from ..models import GroupMember, GroupRule
  ids = [group.id for group in groups]
  members, rules = count_per_group(GroupMember, ids), count_per_group(GroupRule, ids)
  return [serialize_group(group, member_count=members.get(group.id, 0), rule_count=rules.get(group.id, 0)) for group in groups]


def serialize_group(group, members=None, rules=None, member_count: int = 0, rule_count: int = 0) -> dict:
  """With its `members` and `rules` (all of them: they say how many it has), or only their counts"""
  body = {
    "id": group.id, "public_id": group.public_id, "name": group.name, "description": group.description, "created_at": iso(group.created_at),
    "member_count": member_count if members is None else len(members),
    "rule_count": rule_count if rules is None else len(rules),
  }
  if members is not None:
    body["members"] = [{
      "user": {"id": m.user.id, "public_id": m.user.public_id, "user_name": m.user.user_name, "full_name": m.user.full_name, "email": m.user.email, "avatar_url": avatar_url(m.user)} if m.user else None,
      "source": m.source, "added_at": iso(m.added_at),
    } for m in members]
  if rules is not None:
    body["rules"] = [{"id": r.id, "provider_id": r.provider_id, "claim": r.claim, "values": r.values, "created_at": iso(r.created_at)} for r in rules]
  return body


def get_group(group_id):
  from ..models import Group
  group = Group.query.filter(Group.id == group_id).one_or_none()
  return group, (None if group else (jsonify({"error": "This group doesn't exist."}), 404))


def apply_rules():
  """Rules changed: a job updates everyone's groups now (backend/jobs/groups.py). The job, or None if one is already queued."""
  from ..jobs import queue
  try:
    job = queue.create('sync_groups', {}, user=g.actor.user, label='rules changed')
    db_session.commit()
    return queue.serialize_job(job)
  except queue.Busy:
    db_session.rollback()
    return None


def groups_sync() -> dict:
  """The last update of users' groups, and when the next one runs"""
  from ..models import Job, JobSchedule
  from ..jobs import queue
  job = Job.query.filter(Job.kind == 'sync_groups').order_by(Job.id.desc()).first()
  schedule = JobSchedule.query.filter(JobSchedule.kind == 'sync_groups').order_by(JobSchedule.id).first()
  return {
    "last_job": queue.serialize_job(job) if job else None,
    "schedule": {"id": schedule.id, "enabled": schedule.enabled, "cron": schedule.cron, "timezone": schedule.timezone,
                 "next_run_at": iso(schedule.next_run_at)} if schedule else None,
  }


def clean_name(value):
  name = value.strip() if isinstance(value, str) else ''
  if not name or len(name) > 100:
    return None
  return name


@app.route('/api/v1/admin/groups', methods=['GET', 'POST'])
@app.route('/api/v1/admin/groups/', methods=['GET', 'POST'])
@admin_required
def admin_groups():
  from ..models import Group
  if request.method == 'GET':
    return jsonify({"groups": serialize_groups(Group.query.order_by(Group.name).all()), "sync": groups_sync()})
  body = request.get_json(silent=True) or {}
  name = clean_name(body.get('name'))
  if not name:
    return jsonify({"error": "Name the group, e.g. camera-team."}), 400
  if Group.query.filter(Group.name.ilike(name)).one_or_none():
    return jsonify({"error": f"There is already a group {name}."}), 409
  group = Group(name=name, description=(body.get('description') or '').strip()[:1000], created_at=utcnow())
  db_session.add(group)
  db_session.flush()
  audit('group.create', 'group', group.id, group.name)
  db_session.commit()
  return jsonify(serialize_group(group, [], [])), 201


@app.route('/api/v1/admin/groups/<ref:group_id>', methods=['GET', 'POST', 'DELETE'])
@app.route('/api/v1/admin/groups/<ref:group_id>/', methods=['GET', 'POST', 'DELETE'])
@admin_required
@resolves(Group, 'group_id')
def admin_group(group_id):
  from ..models import Group, GroupMember, GroupRule, RoleGrant
  group, error = get_group(group_id)
  if error:
    return error
  if request.method == 'DELETE':
    # its grants go with it
    grants = RoleGrant.query.filter(RoleGrant.subject_type == 'group', RoleGrant.subject_id == group.id).all()
    for grant in grants:
      db_session.delete(grant)
    db_session.delete(group)
    audit('group.delete', 'group', group.id, group.name, meta={"grants": len(grants)})
    db_session.commit()
    changed()
    return jsonify({"status": "OK"})
  if request.method == 'POST':
    body = request.get_json(silent=True) or {}
    before = {"name": group.name, "description": group.description}
    if 'name' in body:
      name = clean_name(body['name'])
      if not name:
        return jsonify({"error": "Name the group, e.g. camera-team."}), 400
      if Group.query.filter(Group.name.ilike(name), Group.id != group.id).one_or_none():
        return jsonify({"error": f"There is already a group {name}."}), 409
      group.name = name
    if 'description' in body:
      group.description = (body.get('description') or '').strip()[:1000]
    if changes := diff(before, {"name": group.name, "description": group.description}):
      audit('group.update', 'group', group.id, group.name, changes=changes)
    db_session.commit()
  # their users in one query, not one per member, and without `data`, everything the directory knows about them
  shown = selectinload(GroupMember.user).load_only(User.public_id, User.user_name, User.full_name, User.email, User.profile)
  members = GroupMember.query.options(shown).filter(GroupMember.group_id == group.id).order_by(GroupMember.added_at).all()
  rules = GroupRule.query.filter(GroupRule.group_id == group.id).order_by(GroupRule.id).all()
  return jsonify(serialize_group(group, members, rules))


@app.route('/api/v1/admin/groups/<ref:group_id>/members', methods=['POST'])
@app.route('/api/v1/admin/groups/<ref:group_id>/members/', methods=['POST'])
@admin_required
@resolves(Group, 'group_id')
def admin_add_group_member(group_id):
  from ..models import GroupMember, User
  group, error = get_group(group_id)
  if error:
    return error
  body = request.get_json(silent=True) or {}
  # its integer or public id
  user_ref = body.get('user_id')
  user = find(User, str(user_ref)) if isinstance(user_ref, (int, str)) and not isinstance(user_ref, bool) else None
  if user is None:
    return jsonify({"error": "Which user? Send `user_id`."}), 400
  member = GroupMember.query.filter(GroupMember.group_id == group.id, GroupMember.user_id == user.id).one_or_none()
  if member is None:
    member = GroupMember(group_id=group.id, user_id=user.id, added_at=utcnow())
    db_session.add(member)
  # adding again who an admin added changes nothing
  if member.source != 'manual':
    # an admin's choice: the next sign-in won't remove them
    member.source, member.added_by_id = 'manual', g.actor.user.id
    audit('group_member.add', 'group', group.id, group.name, meta={"user": user.user_name})
  db_session.commit()
  changed()
  return jsonify({"status": "OK"}), 201


@app.route('/api/v1/admin/groups/<ref:group_id>/members/<ref:user_id>', methods=['DELETE'])
@app.route('/api/v1/admin/groups/<ref:group_id>/members/<ref:user_id>/', methods=['DELETE'])
@admin_required
@resolves(Group, 'group_id')
@resolves(User, 'user_id')
def admin_remove_group_member(group_id, user_id):
  from ..models import GroupMember
  group, error = get_group(group_id)
  if error:
    return error
  member = GroupMember.query.filter(GroupMember.group_id == group.id, GroupMember.user_id == user_id).one_or_none()
  if member is None:
    return jsonify({"error": "This user isn't in the group."}), 404
  user_name = member.user.user_name if member.user else user_id
  db_session.delete(member)
  audit('group_member.remove', 'group', group.id, group.name, meta={"user": user_name, "source": member.source})
  db_session.commit()
  changed()
  # rules add users back at their next sign-in, or the daily sync
  return jsonify({"status": "OK"})


@app.route('/api/v1/admin/groups/<ref:group_id>/rules', methods=['POST'])
@app.route('/api/v1/admin/groups/<ref:group_id>/rules/', methods=['POST'])
@admin_required
@resolves(Group, 'group_id')
def admin_add_group_rule(group_id):
  from ..models import GroupRule
  from ..sign_in import providers
  group, error = get_group(group_id)
  if error:
    return error
  body = request.get_json(silent=True) or {}
  claim = value.strip() if isinstance(value := body.get('claim'), str) else ''
  values = body.get('values')
  if isinstance(values, str):
    values = [v.strip() for v in values.split(',')]
  if not claim or len(claim) > 200:
    return jsonify({"error": "Which claim? e.g. groups, memberOf or email_domain."}), 400
  if not isinstance(values, list) or not [v for v in values if isinstance(v, str) and v.strip()]:
    return jsonify({"error": "Which values? e.g. [\"camera-team\"]."}), 400
  provider_id = body.get('provider_id') or None
  if provider_id is not None and providers.get(provider_id) is None:
    return jsonify({"error": f"There is no sign-in method {provider_id}."}), 400
  rule = GroupRule(group_id=group.id, provider_id=provider_id, claim=claim, values=[v.strip() for v in values if isinstance(v, str) and v.strip()][:100], created_at=utcnow())
  db_session.add(rule)
  db_session.flush()
  audit('group_rule.create', 'group', group.id, group.name, meta={"provider": provider_id, "claim": claim, "values": rule.values})
  db_session.commit()
  return jsonify({"id": rule.id, "provider_id": rule.provider_id, "claim": rule.claim, "values": rule.values, "created_at": iso(rule.created_at),
                  "sync_job": apply_rules()}), 201


@app.route('/api/v1/admin/groups/<ref:group_id>/rules/<int:rule_id>', methods=['DELETE'])
@app.route('/api/v1/admin/groups/<ref:group_id>/rules/<int:rule_id>/', methods=['DELETE'])
@admin_required
@resolves(Group, 'group_id')
def admin_delete_group_rule(group_id, rule_id):
  from ..models import GroupRule
  group, error = get_group(group_id)
  if error:
    return error
  rule = GroupRule.query.filter(GroupRule.id == rule_id, GroupRule.group_id == group.id).one_or_none()
  if rule is None:
    return jsonify({"error": "This rule doesn't exist."}), 404
  db_session.delete(rule)
  audit('group_rule.delete', 'group', group.id, group.name, meta={"claim": rule.claim, "values": rule.values})
  db_session.commit()
  return jsonify({"status": "OK", "sync_job": apply_rules()})


@app.route('/api/v1/admin/grants', methods=['GET', 'POST'])
@app.route('/api/v1/admin/grants/', methods=['GET', 'POST'])
@admin_required
def admin_grants():
  """Roles on all projects (resource_type=instance), or every project grant (resource_type=project)"""
  from ..models import RoleGrant
  if request.method == 'GET':
    resource_type = request.args.get('resource_type', 'instance')
    if resource_type not in ('instance', 'project'):
      return jsonify({"error": "resource_type is instance or project."}), 400
    rows = RoleGrant.query.filter(RoleGrant.resource_type == resource_type).order_by(RoleGrant.resource_id, RoleGrant.id).limit(1000).all()
    return jsonify({"grants": serialize_grants(rows)})
  body = request.get_json(silent=True) or {}
  try:
    expires_at = parse_expiry(body.get('expires_at'))
    grant, created = set_grant(g.actor, body.get('subject'), body.get('role'), 'instance', '', expires_at)
  except AccessError as e:
    db_session.rollback()
    return access_error(e)
  db_session.flush()
  serialized = serialize_grant(grant)
  audit('grant.create' if created else 'grant.update', 'instance', None, "all projects",
        meta={"subject": serialized["subject"], "role": grant.role, "expires_at": serialized["expires_at"]})
  db_session.commit()
  changed()
  return jsonify(serialized), 201 if created else 200


@app.route('/api/v1/admin/grants/<ref:grant_id>', methods=['DELETE'])
@app.route('/api/v1/admin/grants/<ref:grant_id>/', methods=['DELETE'])
@admin_required
@resolves(RoleGrant, 'grant_id')
def admin_delete_grant(grant_id):
  from ..models import RoleGrant
  grant = RoleGrant.query.filter(RoleGrant.id == grant_id).one_or_none()
  if grant is None:
    return jsonify({"error": "This grant doesn't exist."}), 404
  serialized = serialize_grant(grant)
  db_session.delete(grant)
  audit('grant.delete', grant.resource_type, grant.resource_id or None, grant.resource_id or "all projects",
        project_id=grant.resource_id or None, meta={"subject": serialized["subject"], "role": grant.role})
  db_session.commit()
  changed()
  return jsonify({"status": "OK"})
