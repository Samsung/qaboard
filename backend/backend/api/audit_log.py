"""
Reading the audit log: what its actions mean, a project's history for its members, and the filters and exports the
admin panel shares with it (api/admin.py). Recording events is backend/audit.py, the actions backend/audit_actions.py.
"""
import io
import csv
import json
import datetime
from typing import Optional

from flask import request, jsonify, g, Response
from sqlalchemy import or_, text

from backend.flask_app import app
from backend.database import db_session
from ..models import AuditEvent
from ..audit import serialize as serialize_event, with_public_refs, target_id_of
from ..public_ids import parse_ref, id_of, ref_of, MISSING
from .. import integer_ids
from ..audit_actions import ACTIONS, CATEGORIES, PROJECT_ACTIONS
from ..access import authorize, denied
from ..access.grants import AccessError, clean_path
from ..search import escape_like
from .auth import login_required


# Rows in a CSV or JSON Lines export: older events need narrower dates
MAX_EXPORT = 100_000
# the exports read, and send, this many events at a time
EXPORT_BATCH = 2000
EXPORT_COLUMNS = ('id', 'public_id', 'created_at', 'action', 'actor_kind', 'actor_label', 'actor_user_id', 'actor_user_public_id',
                  'actor_token_id', 'actor_token_public_id', 'ip', 'user_agent', 'target_type', 'target_id', 'target_public_id',
                  'target_label', 'project_id', 'changes', 'meta')
# What projects' members don't see: where admins' and users' requests come from
PRIVATE_FIELDS = ('ip', 'user_agent')


# Over this many matching names, we compare events' actor with what's asked instead of listing them
MAX_ACTORS = 200


class FilterError(ValueError):
  pass


def distinct(column: str, prefix: Optional[str] = None, containing: Optional[str] = None, limit: Optional[int] = None) -> list:
  """
  The values of a column of the log, sorted. The log grows forever and has few of them: we jump from a value to the next
  in the column's index, SELECT DISTINCT reads every event.
  `prefix`: only those that start with it. For project_id, whose index (text_pattern_ops) has its own order.
  `containing`: only those that contain it, any case.
  """
  after, order, among = '>', '', ''
  matching = "AND value ILIKE :containing ESCAPE '\\'" if containing is not None else ''
  if prefix is not None:
    after, order, among = '~>~', 'USING ~<~', f"AND e.{column} LIKE :prefix ESCAPE '\\'"
  rows = db_session.execute(text(f"""
    WITH RECURSIVE found(value) AS (
      (SELECT e.{column} FROM audit_events e WHERE e.{column} IS NOT NULL {among} ORDER BY e.{column} {order} LIMIT 1)
      UNION ALL
      SELECT (SELECT e.{column} FROM audit_events e WHERE e.{column} {after} found.value {among} ORDER BY e.{column} {order} LIMIT 1)
      FROM found WHERE found.value IS NOT NULL
    )
    SELECT value FROM found WHERE value IS NOT NULL {matching}
    ORDER BY value LIMIT :limit"""), {
      "limit": limit,
      **({"prefix": f"{escape_like(prefix)}%"} if prefix is not None else {}),
      **({"containing": f"%{escape_like(containing)}%"} if containing is not None else {}),
    })
  return [value for (value,) in rows]


def by_actor(name: str):
  """Events by those who have `name` in their user name, any case: "alic" finds alice"""
  # we look for it in the names, there are few, not in every event
  labels = distinct('actor_label', containing=name, limit=MAX_ACTORS + 1)
  if len(labels) > MAX_ACTORS:
    return AuditEvent.actor_label.ilike(f"%{escape_like(name)}%", escape='\\')
  return AuditEvent.actor_label.in_(labels)


def parse_date(name):
  value = request.args.get(name)
  if not value:
    return None
  try:
    date = datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))
  except ValueError:
    raise FilterError(f"`{name}` is an ISO 8601 date, like 2026-11-21 or 2026-11-21T08:00:00Z")
  # events are stored in naive UTC
  if date.tzinfo is not None:
    date = date.astimezone(datetime.timezone.utc).replace(tzinfo=None)
  return date


def filtered(query, actions=None):
  """
  The filters in the request's arguments: action (or its prefix, e.g. "token"), category, actor, target, dates.
  `actions`: only those, whatever is asked (projects' history).
  """
  args = request.args
  action = args.get('action')
  if action and actions is not None:
    # none left: the database doesn't look for them
    actions = [name for name in actions if name == action or name.startswith(f"{action}.")]
  elif action:
    query = query.filter(or_(AuditEvent.action == action, AuditEvent.action.like(f"{escape_like(action)}.%", escape='\\')))
  if args.get('category'):
    in_category = [name for name, a in ACTIONS.items() if a.category == args['category']]
    actions = in_category if actions is None else [name for name in actions if name in in_category]
  if actions is not None:
    query = query.filter(AuditEvent.action.in_(actions))
  if args.get('actor'):
    query = query.filter(by_actor(args['actor']))
  # targets named by their public id (backend/public_ids.py): events record integer ids
  target_id = target_id_of(args.get('target_type') or '', args['target_id']) if args.get('target_id') else None
  if args.get('target_type') == 'batch' and target_id:
    # a batch's events include those about its runs (run.update, run.delete)
    query = query.filter(or_(
      (AuditEvent.target_type == 'batch') & (AuditEvent.target_id == target_id),
      (AuditEvent.target_type == 'run') & (AuditEvent.meta['batch_id'].astext == target_id),
    ))
  else:
    if args.get('target_type'):
      query = query.filter(AuditEvent.target_type == args['target_type'])
    elif target_id:
      # every type, in the index on (target_type, target_id)
      query = query.filter(or_(AuditEvent.target_type.in_(distinct('target_type')), AuditEvent.target_type.is_(None)))
    if target_id:
      query = query.filter(AuditEvent.target_id == target_id)
  since, until = parse_date('since'), parse_date('until')
  if since is not None:
    query = query.filter(AuditEvent.created_at >= since)
  if until is not None:
    # a day includes its events: until=2026-11-21 means until the end of that day
    if len(request.args['until']) == 10:
      until = until + datetime.timedelta(days=1)
      query = query.filter(AuditEvent.created_at < until)
    else:
      query = query.filter(AuditEvent.created_at <= until)
  return query


def without_private(event: dict) -> dict:
  return {k: v for k, v in event.items() if k not in PRIVATE_FIELDS}


def page_of_events(query, default_limit=50, redact=False):
  """
  (answer, error): a page of events, newest first, `?limit=` `?before_id=` (the `next_before_id` of the page before:
  the public id of its last event, or an integer id)
  """
  try:
    limit = max(1, min(int(request.args.get('limit', default_limit)), 500))
  except ValueError:
    return None, (jsonify({"error": "limit must be a number"}), 400)
  if request.args.get('before_id'):
    if parse_ref(request.args['before_id']) is None:
      return None, (jsonify({"error": "before_id is the next_before_id of the page before"}), 400)
    before_id = id_of(AuditEvent, request.args['before_id'])
    query = query.filter(AuditEvent.id < (before_id if before_id is not None else MISSING))
  events = query.order_by(AuditEvent.id.desc()).limit(limit + 1).all()
  more = len(events) > limit
  events = events[:limit]
  serialized = with_public_refs([serialize_event(e) for e in events])
  if redact:
    serialized = [without_private(e) for e in serialized]
  return {"events": serialized, "next_before_id": ref_of(events[-1]) if more else None}, None


# how the exports write `changes` and `meta`: json.dumps would make an encoder per value
to_json = json.JSONEncoder(default=str).encode


def spreadsheet_safe(value):
  """Spreadsheets run cells starting with = + - @ as formulas: labels are written by users, we make them text"""
  if isinstance(value, str) and value[:1] in ('=', '+', '-', '@', '\t', '\r'):
    return "'" + value
  return value


def export(query, name: str, redact=False):
  """`?format=csv` or `jsonl`: every matching event, newest first, as a download"""
  fmt = request.args.get('format')
  columns = [c for c in EXPORT_COLUMNS if not (redact and c in PRIVATE_FIELDS)]
  count = query.count()
  if count > MAX_EXPORT:
    return jsonify({"error": f"That's {count} events: export at most {MAX_EXPORT} at once, with narrower dates (since, until)."}), 400
  # read now: the response streams after the request ended
  hide_ids = integer_ids.hidden()
  # columns only: making a model's object of each of 100 000 events takes longer than reading them
  query = query.with_entities(*AuditEvent.__table__.columns)
  def batches():
    # The response streams after the request ended: each batch is read in its own short session, always closed
    from sqlalchemy.orm import Session
    from ..database import engine
    before_id = None
    while True:
      with Session(engine) as session:
        batch = query.with_session(session)
        if before_id is not None:
          batch = batch.filter(AuditEvent.id < before_id)
        events = batch.order_by(AuditEvent.id.desc()).limit(EXPORT_BATCH).all()
        serialized = with_public_refs([serialize_event(e) for e in events], session)
        if hide_ids:
          serialized = integer_ids.scrub(serialized, session)
      yield serialized
      if len(events) < EXPORT_BATCH:
        return
      before_id = events[-1].id
  if fmt == 'jsonl':
    body = (''.join(to_json({c: data[c] for c in columns}) + '\n' for data in batch) for batch in batches())
    mimetype, extension = 'application/x-ndjson', 'jsonl'
  else:
    def body_csv():
      buffer = io.StringIO()
      writer = csv.writer(buffer)
      writer.writerow(columns)
      for batch in batches():
        writer.writerows([spreadsheet_safe(to_json(v) if isinstance(v, (dict, list)) else v) for v in map(data.__getitem__, columns)] for data in batch)
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate(0)
    body, mimetype, extension = body_csv(), 'text/csv', 'csv'
  filename = f"{name}-{datetime.date.today().isoformat()}.{extension}"
  return Response(body, mimetype=mimetype, headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def answer(query, name: str, default_limit=50, redact=False, actions=None):
  """A page of the events, or their export with `?format=`. `actions`: only those"""
  try:
    query = filtered(query, actions)
  except FilterError as e:
    return jsonify({"error": str(e)}), 400
  if request.args.get('format'):
    if request.args['format'] not in ('csv', 'jsonl'):
      return jsonify({"error": "`format` is csv or jsonl"}), 400
    return export(query, name, redact=redact)
  body, error = page_of_events(query, default_limit=default_limit, redact=redact)
  return error or jsonify(body)


@app.route('/api/v1/audit/actions', methods=['GET'])
@app.route('/api/v1/audit/actions/', methods=['GET'])
@login_required
def audit_actions():
  """What the audit log's actions mean: their label, category (with its icon), and whether projects see them"""
  return jsonify({
    "categories": {key: {"label": c.label, "icon": c.icon} for key, c in CATEGORIES.items()},
    "actions": {name: {"label": a.label, "category": a.category, "project": a.project} for name, a in ACTIONS.items()},
  })


@app.route('/api/v1/project/audit', methods=['GET'])
@app.route('/api/v1/project/audit/', methods=['GET'])
@login_required
def project_audit():
  """
  A project's history, for its members with the developer role: who ran, deleted or changed what in it, and in its
  subprojects. Only the actions about projects (audit_actions.Action.project), without addresses.
  """
  try:
    project_id = clean_path(request.args.get('project'))
  except AccessError as e:
    return jsonify({"error": e.message}), e.status
  decision = authorize(g.actor, 'project.history', project_id)
  if not decision.allowed:
    return denied(decision)
  # Subprojects can be more private than their parent (visibility, per-project rules): only those the caller may see
  from ..access import can
  projects = [project_id, *[p for p in distinct('project_id', prefix=f"{project_id}/") if can('project.history', p)]]
  query = AuditEvent.query.filter(AuditEvent.project_id.in_(projects))
  return answer(query, f"{project_id.replace('/', '-')}-history", redact=True, actions=PROJECT_ACTIONS)
