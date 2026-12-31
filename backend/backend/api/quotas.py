"""
Storage quotas, for the people they limit, the projects' owners and the admins: see them, set them, ask for more.
A thin layer over backend/quotas.py (what a quota is, how limits combine). Design: docs/design/storage-quotas.md.

Who decides:
- admins: any limit, and the requests of projects and of users for all their projects
- a project's owners (project.access): its members' limits, the limit of the bucket they connected, and their
  members' requests
"""
from flask import request, jsonify, g
from sqlalchemy import text

from backend.flask_app import app
from backend.database import db_session
from ..audit import audit
from .. import buckets, quotas
from ..access import authorize, can, denied
from ..quotas import QuotaError, ANYONE, EVERYTHING, is_group
from ..search import escape_like
from ..sign_in.access import notify
from ..settings import app_name
from ..tokens import utcnow
from .access import may_manage, managers_of, project_exists
from .auth import login_required, hidden_refusal
from .storage import me, others_projects, is_admin
from ..public_ids import resolves, ref_of
from ..models import QuotaRequest


MAX_ROWS = 500


def refused(e: QuotaError):
  return jsonify({"error": str(e), **({"reason": e.reason} if e.reason else {})}), e.status


def own_bucket_of(project_id: str):
  """The bucket the project connected itself for its runs, if it has one: its second place for quotas"""
  bucket = buckets.for_project(project_id)
  return bucket if quotas.is_own_bucket(bucket) else None


def places_of(project_id: str, rows) -> list:
  has_bucket = own_bucket_of(project_id) is not None or any(
    row.place == 'bucket' and row.scope == project_id for row in rows)
  return ['server', 'bucket'] if has_bucket else ['server']


def settings() -> dict:
  return {"mode": quotas.mode(), "warn_at": quotas.warn_at(), "currency": quotas.currency()}


def costs(project_id: str, meters: dict) -> dict:
  """What the project's files cost per month, where a price is known: an estimate of storage alone"""
  answer = {}
  for place, measured in meters.items():
    price = quotas.price_of(own_bucket_of(project_id) if place == 'bucket' else buckets.for_project(project_id))
    if place == 'server' and quotas.is_own_bucket(buckets.for_project(project_id)):
      price = quotas.price_of(None)
    if price is not None:
      answer[place] = {"price_per_tb_month": price, "monthly": quotas.monthly_cost(measured["used"], price)}
  return answer


def serialize_request(row, with_meter=False) -> dict:
  from ..models import User
  decided_by = db_session.get(User, row.decided_by_id) if row.decided_by_id else None
  answer = {
    "id": row.id, "public_id": row.public_id, "subject": row.subject, "scope": row.scope, "user_name": row.user_name, "place": row.place,
    "about": quotas.describe(row.subject, row.scope, row.user_name, row.place),
    "requested": row.requested_bytes, "granted": row.granted_bytes, "message": row.message, "answer": row.answer, "status": row.status,
    "created_at": row.created_at.isoformat() + 'Z' if row.created_at else None,
    "decided_at": row.decided_at.isoformat() + 'Z' if row.decided_at else None,
    "decided_by": decided_by.user_name if decided_by else None,
    "user": {"id": row.user.id, "public_id": row.user.public_id, "user_name": row.user.user_name, "full_name": row.user.full_name} if row.user else None,
    # who decides: the project's owners, or the admins
    "decided_by_owners": row.subject == 'member',
  }
  if with_meter and row.status == 'pending':
    answer["now"] = subject_meter(row.subject, row.scope, row.user_name, row.place)
  return answer


def subject_meter(subject, scope, user_name, place) -> dict:
  if subject == 'member':
    return quotas.member_meter(scope, user_name, place)
  if subject == 'user':
    return quotas.user_meter(user_name)
  if subject == 'project':
    return quotas.project_meter(scope, place)
  row = next((r for r in quotas.quotas() if r.subject == 'group' and r.scope == scope and r.place == place), None)
  return quotas.meter('group', scope, place, quotas.used('group', scope).of(place), row)


def requests_query(status='pending'):
  from sqlalchemy.orm import joinedload
  from ..models import QuotaRequest
  query = QuotaRequest.query.options(joinedload(QuotaRequest.user))
  if status:
    query = query.filter(QuotaRequest.status == status)
  return query.order_by(QuotaRequest.created_at.desc())


def asked(requests) -> list:
  """What the pending requests are about, for quotas.look_at: serialize_request shows their meters"""
  return [(row.subject, '' if row.subject == 'user' else row.scope, row.user_name if row.subject in ('user', 'member') else '')
          for row in requests if row.status == 'pending']


def project_block(project_id: str, user_name: str, rows) -> dict:
  """What limits a user's runs in a project"""
  places = places_of(project_id, rows)
  return {
    "project": project_id,
    "member": {place: quotas.member_meter(project_id, user_name, place, rows) for place in places},
    "limits": {place: quotas.project_meter(project_id, place, rows) for place in places},
    "groups": quotas.group_meters(project_id, rows),
    "can_manage": can('project.access', project_id),
  }


@app.route('/api/v1/storage/quotas', methods=['GET'])
@app.route('/api/v1/storage/quotas/', methods=['GET'])
@login_required
def my_storage_quotas():
  """The limits on the signed-in user's storage: theirs, and in the projects where they store the most (or ?project=)"""
  from ..models import QuotaRequest
  quotas.invalidate()
  user_name = me()
  rows = quotas.quotas()
  wanted = request.args.get('project')
  mine = quotas.usage_by('project_id', "user_name = :user", {"user": user_name}, limit=30)
  projects = [project_id for project_id, _ in mine if can('project.read', project_id)]
  if wanted and wanted not in projects and can('project.read', wanted) and project_exists(wanted):
    projects.insert(0, wanted)
  quotas.look_at([
    ('user', '', user_name), *(('project', project_id, '') for project_id in projects), *(('member', project_id, user_name) for project_id in projects),
    *{('group', row.scope, '') for project_id in projects for row in quotas.groups_of(project_id, rows)},
  ])
  recent = (QuotaRequest.query.filter(QuotaRequest.user_id == g.actor.user.id).order_by(QuotaRequest.created_at.desc()).limit(10).all())
  return jsonify({
    **settings(),
    "me": user_name,
    "limited": bool(rows),
    "user": quotas.user_meter(user_name, rows),
    "projects": [project_block(project_id, user_name, rows) for project_id in projects],
    "requests": [serialize_request(row) for row in recent],
  })


@app.route('/api/v1/storage/quotas/project', methods=['GET'])
@app.route('/api/v1/storage/quotas/project/', methods=['GET'])
@login_required
def project_storage_quotas():
  """A project's limits and who uses what there. Its members' usage: for who may see others' (owners, members, admins)."""
  project_id = (request.args.get('project') or '').strip('/')
  decision = authorize(g.actor, 'project.read', project_id)
  if not decision.allowed:
    return denied(decision)
  quotas.invalidate()
  rows = quotas.quotas()
  can_manage = can('project.access', project_id)
  places = places_of(project_id, rows)
  quotas.flush(force=True)
  # everyone's: the project's usage is their sum
  everyone = quotas.usage_by('user_name', "project_id = :project", {"project": project_id}, limit=None)
  pending = [row for row in requests_query().filter_by(scope=project_id).limit(100)
             if can_manage or (row.user is not None and row.user.user_name == me())]
  quotas.look_at([*(('group', row.scope, '') for row in quotas.groups_of(project_id, rows)), *asked(pending)],
                 known={('project', project_id, ''): quotas.total(usage for _, usage in everyone)})
  meters = {place: quotas.project_meter(project_id, place, rows) for place in places}
  visible = others_projects()
  sees_members = can_manage or visible is None or project_id in visible
  usage = everyone[:MAX_ROWS]
  names = [name for name, _ in usage]
  # people with a limit of their own are listed even before they store anything
  names += [row.user_name for row in rows if row.subject == 'member' and row.scope == project_id and row.user_name not in (ANYONE, *names)]
  by_name = dict(usage)
  members = [{
    "user_name": name,
    **{place: quotas.member_meter(project_id, name, place, rows, usage=by_name.get(name, quotas.Usage()).of(place)) for place in places},
  } for name in names if name and (sees_members or name == me())]
  unknown = by_name.get('')
  bucket = own_bucket_of(project_id)
  return jsonify({
    **settings(),
    "project": project_id,
    "can_manage": can_manage,
    "is_admin": is_admin(),
    "places": places,
    "own_bucket": {"url": bucket.url, "price_per_tb_month": bucket.options.get('price_per_tb_month')} if bucket else None,
    "limits": meters,
    "groups": quotas.group_meters(project_id, rows),
    # what a member without a limit of their own gets
    "member_default": {place: quotas.member_meter(project_id, ANYONE, place, rows, usage=0)["source"] and
                       (default := quotas.effective('member', project_id, ANYONE, place, rows)) and
                       {"limit": default.limit, "own": quotas.is_own(default, 'member', project_id, ANYONE)}
                       for place in places},
    "members": members,
    "sees_members": sees_members,
    "unknown": {place: unknown.of(place) for place in places} if unknown else None,
    "costs": costs(project_id, meters),
    "requests": [serialize_request(row, with_meter=True) for row in pending],
  })


def named(search: str, usages: list) -> list:
  """Those whose name has the text, as PostgreSQL matches it"""
  found = set(db_session.execute(text("SELECT name FROM unnest(CAST(:names AS text[])) name WHERE name ILIKE :q ESCAPE '\\'"),
                                 {"names": [name for name, _ in usages], "q": f"%{escape_like(search)}%"}).scalars())
  return [(name, usage) for name, usage in usages if name in found]


@app.route('/api/v1/admin/storage/quotas', methods=['GET'])
@app.route('/api/v1/admin/storage/quotas/', methods=['GET'])
@login_required
def admin_storage_quotas():
  """
  Everything about quotas, for admins: defaults, every limit with its usage, the biggest projects and users.
  `q`: only the projects and users with this text in their name, to find those that aren't among the biggest
  """
  if not is_admin():
    return jsonify({"error": "Only administrators see all the storage quotas.", "reason": "not_admin"}), 403
  quotas.invalidate()
  rows = quotas.quotas()
  default_of = lambda subject, user: next((r for r in rows if r.subject == subject and r.place == 'server' and r.user_name == user
                                           and r.scope == ('' if subject == 'user' else EVERYTHING)), None)
  search = (request.args.get('q') or '').strip()[:100]
  requests = requests_query().limit(200).all()
  # what every project and person stores, read once: the lists, and the usage of the groups and of who has a limit
  quotas.flush(force=True)
  by_project, by_user = quotas.usage_by('project_id', "TRUE", {}, limit=None), quotas.usage_by('user_name', "TRUE", {}, limit=None)
  projects, users = dict(by_project), dict(by_user)
  own = [(row.subject, row.scope, row.user_name) for row in rows if not row.is_default] + asked(requests)
  quotas.look_at(own, known={
    ('group', EVERYTHING, ''): quotas.group_total(EVERYTHING, projects),
    **{key: quotas.group_total(key[1], projects) if key[0] == 'group' else projects.get(key[1], quotas.Usage()) if key[0] == 'project' else users.get(key[2], quotas.Usage())
       for key in own if key[0] != 'member'},
  })
  if search:
    by_project, by_user = named(search, by_project), named(search, by_user)
  by_project, by_user = by_project[:MAX_ROWS], by_user[:MAX_ROWS]
  server_row = next((r for r in rows if r.subject == 'group' and r.scope == EVERYTHING), None)
  server = quotas.meter('group', EVERYTHING, 'server', quotas.used('group', EVERYTHING).server, server_row)
  price = quotas.price_of(None)
  listed = lambda row: {
    "id": row.id, "public_id": row.public_id, "subject": row.subject, "scope": row.scope, "user_name": row.user_name, "place": row.place, "limit": row.limit,
    "default": row.is_default, "about": quotas.describe(row.subject, row.scope, row.user_name, row.place),
    "note": row.note, "updated_by": row.updated_by, "updated_at": row.updated_at,
    # defaults limit each of many: only limits on one subject have a usage
    "used": None if row.is_default else subject_meter(row.subject, row.scope, row.user_name, row.place)["used"],
  }
  return jsonify({
    **settings(),
    "price_per_tb_month": price,
    "server": {**server, "monthly": quotas.monthly_cost(server["used"], price)},
    "defaults": {
      "project": (lambda r: r and {"limit": r.limit})(default_of('project', '')),
      "user": (lambda r: r and {"limit": r.limit})(default_of('user', ANYONE)),
      "member": (lambda r: r and {"limit": r.limit})(default_of('member', ANYONE)),
    },
    "rows": sorted((listed(row) for row in rows), key=lambda r: (r["subject"], r["scope"], r["user_name"], r["place"])),
    "projects": [{"project": project_id, "bucket_used": usage.bucket,
                  "server": quotas.meter('project', project_id, 'server', usage.server, (row := quotas.effective('project', project_id, '', 'server', rows)),
                                         quotas.is_own(row, 'project', project_id))}
                 for project_id, usage in by_project],
    "users": [{"user_name": name, **quotas.user_meter(name, rows, usage=usage.server)} for name, usage in by_user if name],
    "requests": [serialize_request(row, with_meter=True) for row in requests],
  })


def owners_set(subject: str, scope: str, place: str) -> bool:
  """The limits a project's owners set themselves: its members', and the limit of the bucket they connected"""
  return not is_group(scope) and (subject == 'member' or (subject == 'project' and place == 'bucket'))


@app.route('/api/v1/storage/quotas', methods=['POST'])
@app.route('/api/v1/storage/quotas/', methods=['POST'])
@login_required
def set_storage_quota():
  """
  Sets one limit: {subject, scope, user_name, place, limit} with `limit` in bytes (null: no limit, whatever the
  defaults say), or removes it with {..., remove: true}: the default applies again.
  """
  body = request.get_json(silent=True) or {}
  try:
    subject, scope, user_name, place = quotas.clean_subject(body.get('subject'), body.get('scope'), body.get('user_name'), body.get('place'))
    remove = body.get('remove') is True
    limit = None if remove else quotas.parse_limit(body.get('limit'))
  except QuotaError as e:
    return refused(e)
  if not is_admin():
    if not owners_set(subject, scope, place):
      return jsonify({"error": "Only QA-Board's administrators set this limit. A project's owners set its members' limits, and the limit of the bucket they connected.",
                      "reason": "not_admin"}), 403
    if forbidden := may_manage(scope):
      return forbidden
  if subject in ('project', 'member') and not is_group(scope) and not project_exists(scope):
    return jsonify({"error": f"There is no project {scope}."}), 404
  before, after = quotas.set_quota(db_session, subject, scope, user_name, place, limit, by=me(), note=body.get('note'), remove=remove)
  if before != after:
    project_id = scope if subject in ('project', 'member') and not is_group(scope) else None
    audit('quota.remove' if remove else 'quota.set', 'quota', f"{subject}:{scope}:{user_name}:{place}", quotas.describe(subject, scope, user_name, place),
          project_id=project_id, changes={"limit": {"from": (before or {}).get('limit'), "to": (after or {}).get('limit')}},
          meta={"subject": subject, "scope": scope, "user": user_name, "place": place,
                "limit": quotas.human(limit) if limit is not None else ('default' if remove else 'no limit')})
  db_session.commit()
  quotas.invalidate()
  return jsonify({"subject": subject, "scope": scope, "user_name": user_name, "place": place, "quota": after,
                  "now": subject_meter(subject, scope, user_name, place) if not quotas.Quota(None, subject, scope, user_name, place, None).is_default else None})




@app.route('/api/v1/storage/quotas/requests', methods=['POST'])
@app.route('/api/v1/storage/quotas/requests/', methods=['POST'])
@login_required
def request_storage_quota():
  """
  Asks for a bigger quota: {subject, scope, place, limit, message}, with the `limit` wanted in bytes.
  - member: for oneself in the project `scope`: its owners decide
  - user: for oneself, all projects together: admins decide
  - project: for the project `scope`, by its owners: admins decide
  """
  from ..models import QuotaRequest
  body = request.get_json(silent=True) or {}
  user = g.actor.user
  subject = body.get('subject')
  if subject not in ('member', 'user', 'project'):
    return jsonify({"error": "`subject` is member (you in a project), user (you, all projects together) or project."}), 400
  try:
    subject, scope, user_name, place = quotas.clean_subject(subject, body.get('scope'), '' if subject == 'project' else user.user_name, body.get('place'))
    wanted = quotas.parse_limit(body.get('limit'))
  except QuotaError as e:
    return refused(e)
  if subject != 'user' and is_group(scope):
    return jsonify({"error": "Ask for one project at a time."}), 400
  if subject == 'member':
    decision = authorize(g.actor, 'runs.ingest', scope)
    if not decision.allowed:
      return denied(decision)
  elif subject == 'project':
    if forbidden := may_manage(scope):
      return forbidden
    if place == 'bucket':
      return jsonify({"error": "The limit of the bucket your project connected is yours to set: Admin → Storage."}), 400
  now = subject_meter(subject, scope, user_name, place)
  if now["limit"] is None:
    return jsonify({"error": "Nothing limits this yet: there is nothing to ask for.", "reason": "no_limit"}), 400
  if wanted is None or wanted <= now["limit"]:
    return jsonify({"error": f"Ask for more than the current limit ({quotas.human(now['limit'])})."}), 400
  message = value if isinstance(value := body.get('message'), str) else ''
  existing = QuotaRequest.query.filter_by(user_id=user.id, subject=subject, scope=scope, user_name=user_name, place=place, status='pending').first()
  row = existing or QuotaRequest(user_id=user.id, subject=subject, scope=scope, user_name=user_name, place=place, status='pending', created_at=utcnow())
  row.requested_bytes, row.message = wanted, message.strip()[:2000]
  db_session.add(row)
  about = quotas.describe(subject, scope, user_name, place)
  audit('quota_request.create', 'quota', f"{subject}:{scope}:{user_name}:{place}", about, project_id=scope or None,
        meta={"subject": subject, "wanted": quotas.human(wanted), "limit": quotas.human(now["limit"]), "used": quotas.human(now["used"]),
              **({"message": row.message} if row.message else {})})
  db_session.commit()
  who = f"{user.full_name} ({user.user_name})" if user.full_name else user.user_name
  page = f"{quotas.public_url() or 'QA-Board'}/{scope}/admin/storage" if subject == 'member' else f"{quotas.public_url() or 'QA-Board'}/admin/storage/quotas"
  text = (f"{who} asks for a storage quota of {quotas.human(wanted)} for {about}: it is {quotas.human(now['limit'])}, {quotas.human(now['used'])} used."
          + (f"\nTheir message: {row.message}" if row.message else '') + f"\nApprove or deny: {page}")
  # a member's request: the project's owners decide. Admins decide the others: notifications tell them (quota_request.to_admins)
  if subject == 'member':
    notify(text, subject=f"{app_name()}: {who} asks for more storage ({about})", to_users=managers_of(row.scope))
  return jsonify(serialize_request(row)), 200 if existing else 201


@app.route('/api/v1/storage/quotas/requests/<ref:request_id>', methods=['POST'])
@app.route('/api/v1/storage/quotas/requests/<ref:request_id>/', methods=['POST'])
@login_required
@resolves(QuotaRequest, 'request_id')
def decide_storage_quota(request_id):
  """{decision: approve | deny | cancel, limit?, answer?}: approving sets the limit asked for, or `limit` instead"""
  from ..models import QuotaRequest
  row = db_session.get(QuotaRequest, request_id)
  not_found = (jsonify({"error": "This request doesn't exist, or you can't see it.", "reason": "not_found"}), 404)
  if row is None:
    return not_found
  # who didn't ask and can't decide doesn't learn that the request exists, nor its project
  if row.user_id != g.actor.user.id and not is_admin():
    if row.subject != 'member':
      return not_found
    if refused := hidden_refusal(row.scope, not_found):
      return refused
  body = request.get_json(silent=True) or {}
  decision = body.get('decision')
  if decision not in ('approve', 'deny', 'cancel'):
    return jsonify({"error": "decision is approve, deny or cancel."}), 400
  if decision == 'cancel':
    if row.user_id != g.actor.user.id and not is_admin():
      return jsonify({"error": "Only who asked cancels a request."}), 403
  elif row.subject == 'member':
    if forbidden := may_manage(row.scope):
      return forbidden
  elif not is_admin():
    return jsonify({"error": "QA-Board's administrators decide this request.", "reason": "not_admin"}), 403
  if row.status != 'pending':
    return jsonify({"error": f"This request was already {row.status}."}), 400
  about = quotas.describe(row.subject, row.scope, row.user_name, row.place)
  target = f"{row.subject}:{row.scope}:{row.user_name}:{row.place}"
  project_id = row.scope if row.subject in ('member', 'project') else None
  if decision == 'approve':
    try:
      granted = quotas.parse_limit(body['limit']) if body.get('limit') is not None else row.requested_bytes
    except QuotaError as e:
      return refused(e)
    before, after = quotas.set_quota(db_session, row.subject, row.scope, row.user_name, row.place, granted, by=me(), note=f"request #{ref_of(row)}")
    row.granted_bytes = granted
    audit('quota.set', 'quota', target, about, project_id=project_id, changes={"limit": {"from": (before or {}).get('limit'), "to": granted}},
          meta={"subject": row.subject, "scope": row.scope, "user": row.user_name, "place": row.place, "limit": quotas.human(granted), "request": row.id})
  row.status = {'approve': 'approved', 'deny': 'denied', 'cancel': 'cancelled'}[decision]
  row.answer = (value if isinstance(value := body.get('answer'), str) else '').strip()[:2000]
  row.decided_at, row.decided_by_id = utcnow(), g.actor.user.id
  audit(f'quota_request.{row.status}', 'quota', target, about, project_id=project_id,
        meta={"user": row.user.user_name if row.user else None, "wanted": quotas.human(row.requested_bytes),
              **({"granted": quotas.human(row.granted_bytes)} if row.granted_bytes is not None else {})})
  db_session.commit()
  quotas.invalidate()
  if row.status != 'cancelled' and row.user is not None:
    answer = f"\n{me()} says: {row.answer}" if row.answer else ''
    if row.status == 'approved':
      text = f"Your storage quota for {about} is now {quotas.human(row.granted_bytes)}.{answer}"
    else:
      text = f"Your request for a storage quota of {quotas.human(row.requested_bytes)} for {about} was denied.{answer}\nFree space from Storage usage: {quotas.public_url() or 'QA-Board'}/storage"
    notify(text, subject=f"{app_name()}: your storage quota ({about})", to_user=row.user)
  return jsonify(serialize_request(row))
