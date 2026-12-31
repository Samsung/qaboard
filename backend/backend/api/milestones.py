"""
Milestones: results saved to compare with later. See models/Milestone.py, and backend/milestones.py for the rules.

GET    /api/v1/milestones?project=     the milestones the user sees: shared ones, and their own
POST   /api/v1/milestones              save a milestone
GET    /api/v1/milestones/<id>?project=  one milestone, e.g. to open its link. <id>: with `project`, its number in
                                       the project (backend/milestone_numbers.py); its public id; else its integer id
POST   /api/v1/milestones/<id>         edit it (its owner, while they can save milestones in the project)
DELETE /api/v1/milestones/<id>         delete it (the same)
PUT    /api/v1/milestones/<id>/favorite, DELETE: add to / remove from the user's favorites
POST   /api/v1/milestones/groups/favorite  the same for a group: {project, section: mine|shared, group, is_favorite}
POST   /api/v1/milestones/import       move the milestones older versions saved in browsers to the user's account
"""
import logging
from types import SimpleNamespace
from typing import List

from flask import request, jsonify
from sqlalchemy import or_

from backend.flask_app import app
from backend.database import db_session
from backend.models import Project, Milestone, MilestoneFavorite, MilestoneGroupFavorite, CiCommit, Batch, Output, TestInput, User
from backend.milestones import summarize_runs, normalize_group, clean_fields, from_legacy, same_results, can_edit, serialize
from backend.audit import audit, capped, diff
from backend.commit_ids import id_filter
from backend.milestone_numbers import find, next_number, link_ref
from .auth import require_project_access, is_authorized_user, login_required, forbidden_project, hidden_refusal
from .inputs import current_user_info

logger = logging.getLogger(__name__)


def answer(milestone, user_info, favorites=None):
  user_id = user_info.get('user_id') if user_info.get('is_authenticated') else None
  if favorites is None:
    favorites = favorite_ids(user_id, [milestone.id])
  return serialize(milestone, user_id, favorites, user_info.get('user_name'))


# What milestone events show: what results it points to, and how it's named
AUDITED_FIELDS = ('label', 'group', 'notes', 'shared', 'commit_hexsha', 'commit_project_id', 'batch', 'filter')

def audited_fields(milestone) -> dict:
  return {k: getattr(milestone, k) for k in AUDITED_FIELDS}


def audit_milestone(action, milestone, **kwargs):
  audit(action, 'milestone', milestone.id, capped(milestone.label or f"#{link_ref(milestone)}"), project_id=milestone.project_id, **kwargs)


def login_error():
  return jsonify({"error": "Sign in to save milestones: they are saved in your account.", "reason": "sign_in_required"}), 401


def favorite_ids(user_id, milestone_ids=None):
  if not user_id:
    return set()
  query = db_session.query(MilestoneFavorite.milestone_id).filter(MilestoneFavorite.user_id == user_id)
  if milestone_ids is not None:
    query = query.filter(MilestoneFavorite.milestone_id.in_(milestone_ids))
  return {milestone_id for milestone_id, in query}


def get_milestone(milestone_id):
  """The milestone, or an error response. Anyone who can see its project can see it: links work."""
  user_info, user_id = current_user_info()
  milestone = find(milestone_id, request.args.get('project'))
  # who can't see its project gets the same answer as for milestones that don't exist
  not_found = (jsonify({"error": "This milestone doesn't exist, or you can't see it: it may have been deleted.", "reason": "not_found"}), 404)
  if milestone is None:
    return None, user_info, not_found
  if refused := hidden_refusal(milestone.project_id, not_found):
    return None, user_info, refused
  return milestone, user_info, None


def compute_runs(milestone):
  """Saves in the milestone what its runs used (datasets, qa batches, platforms), see summarize_runs"""
  # shown to whoever sees the milestone's project: only from results the current user can see too
  if not is_authorized_user(None, milestone.results_project_id):
    return
  hexsha = milestone.commit_hexsha
  commit_filter = id_filter(CiCommit.hexsha, hexsha)
  rows = (db_session
          .query(Output.id, Output.output_type, Output.platform, Output.configurations, Output.extra_parameters, Output.data,
                 Output.is_failed, Output.is_pending, Output.is_running, Output.missed, TestInput.path, TestInput.database, TestInput.data)
          .join(Batch, Output.batch_id == Batch.id)
          .join(CiCommit, Batch.ci_commit_id == CiCommit.id)
          .outerjoin(TestInput, Output.test_input_id == TestInput.id)
          .filter(CiCommit.project_id == milestone.results_project_id, commit_filter, Batch.label == (milestone.batch or 'default'))
          .filter(or_(Output.deleted == False, Output.deleted == None))
          .all())
  runs = [{
    'id': id, 'output_type': output_type, 'platform': platform, 'configurations': configurations,
    # the web app shows the parameters a run reported over its tuning parameters: filters see them too
    'extra_parameters': {**(extra_parameters or {}), **(params if isinstance(params := (data or {}).get('params'), dict) else {})},
    'batch': (data or {}).get('batch'), 'is_failed': is_failed, 'is_pending': is_pending, 'is_running': is_running, 'missed': missed,
    'path': path, 'database': database, 'metadata': (input_data or {}).get('metadata') or {},
  } for id, output_type, platform, configurations, extra_parameters, data, is_failed, is_pending, is_running, missed, path, database, input_data in rows]
  milestone.data = {**(milestone.data or {}), 'runs': summarize_runs(runs, milestone.filter)}


def try_compute_runs(milestone):
  # milestones are saved even if we can't describe their runs
  try:
    compute_runs(milestone)
  except Exception as e:
    logger.warning("Could not describe the runs of %s: %s", milestone, e)


# milestones from before we described their runs get described when they're listed, a few at a time
BACKFILL_PER_REQUEST = 10


def set_commit_info(milestone, commit_info):
  if commit_info:
    milestone.data = {**(milestone.data or {}), **commit_info}


# what serialize() reads of a milestone, except its owner
LISTED = ('id', 'public_id', 'number', 'project_id', 'user_id', 'shared', 'label', 'group', 'notes', 'commit_hexsha', 'commit_project_id',
          'batch', 'filter', 'data', 'created_at', 'updated_at')


class Listed:
  """A milestone as serialize() reads it. Projects have thousands: as ORM objects, making and reading them took most of the time"""
  __slots__ = (*LISTED, 'user')

  def __init__(self, row):
    *values, owner_id, user_name, full_name = row
    for name, value in zip(LISTED, values):
      setattr(self, name, value)
    self.user = None if owner_id is None else SimpleNamespace(user_name=user_name, full_name=full_name)


def listed(*filters) -> List[Listed]:
  """The milestones, the last updated first"""
  rows = (db_session.query(*(getattr(Milestone, name) for name in LISTED), User.id, User.user_name, User.full_name)
          .outerjoin(User, User.id == Milestone.user_id).filter(*filters).order_by(Milestone.updated_at.desc()))
  return [Listed(row) for row in rows]


@app.route("/api/v1/milestones", methods=['GET'])
@app.route("/api/v1/milestones/", methods=['GET'])
def list_milestones():
  project_id = request.args.get('project')
  if not project_id:
    return jsonify({"error": "Missing ?project="}), 400
  user_info, user_id = current_user_info()
  if not is_authorized_user(user_info, project_id):
    return forbidden_project(project_id)
  # shared milestones, and the user's own. Personal milestones are only listed for their owner,
  # even after their owner is deleted (user_id becomes NULL): their links still work.
  visible = [Milestone.shared == True]
  if user_id:
    visible.append(Milestone.user_id == user_id)
  milestones = listed(Milestone.project_id == project_id, or_(*visible))
  favorites = favorite_ids(user_id)
  # Favorites can be other users' personal milestones, opened from their link
  missing_runs = [m.id for m in milestones if 'runs' not in (m.data or {})][:BACKFILL_PER_REQUEST]
  if missing_runs:
    for m in Milestone.query.filter(Milestone.id.in_(missing_runs)).all():
      try_compute_runs(m)
      db_session.add(m)
    db_session.commit()
    described = {m.id: m for m in listed(Milestone.id.in_(missing_runs))}
    milestones = [described.get(m.id, m) for m in milestones]
  ids = {m.id for m in milestones}
  others = [i for i in favorites if i not in ids]
  if others:
    milestones += listed(Milestone.project_id == project_id, Milestone.id.in_(others))
  favorite_groups = [] if not user_id else [
    {"section": f.section, "group": f.group}
    for f in MilestoneGroupFavorite.query.filter_by(user_id=user_id, project_id=project_id).order_by(MilestoneGroupFavorite.created_at)
  ]
  return jsonify({"milestones": [answer(m, user_info, favorites) for m in milestones], "favorite_groups": favorite_groups})


@app.route("/api/v1/milestones", methods=['POST'])
@app.route("/api/v1/milestones/", methods=['POST'])
@login_required
def create_milestone():
  user_info, user_id = current_user_info()
  if not user_id:
    return login_error()
  body = request.get_json(silent=True) or {}
  project_id = body.get('project')
  if not project_id:
    return jsonify({"error": "Which project? Send `project`."}), 400
  # access first: who can't see a project doesn't learn whether it exists
  if forbidden := require_project_access(user_info, project_id, 'milestones.write'):
    return forbidden
  if not Project.query.filter(Project.id == project_id).one_or_none():
    return jsonify({"error": "Project not found"}), 404
  fields, error = clean_fields(body)
  if error:
    return jsonify({"error": error}), 400
  # milestones protect their batch from deletion: only in projects the user can see
  if fields['commit_project_id'] and (forbidden := require_project_access(user_info, fields['commit_project_id'], 'project.read')):
    return forbidden
  commit_info = fields.pop('commit_info', None)
  milestone = Milestone(project_id=project_id, user_id=user_id, data={}, **fields)
  set_commit_info(milestone, commit_info)
  try_compute_runs(milestone)
  # last: it waits for other milestones saved in the project at the same time
  milestone.number = next_number(db_session, project_id)
  db_session.add(milestone)
  # its id
  db_session.flush()
  audit_milestone('milestone.create', milestone, meta=capped(audited_fields(milestone)))
  db_session.commit()
  return jsonify(answer(milestone, user_info, set())), 201


@app.route("/api/v1/milestones/<ref:milestone_id>", methods=['GET'])
@app.route("/api/v1/milestones/<ref:milestone_id>/", methods=['GET'])
def read_milestone(milestone_id):
  milestone, user_info, error = get_milestone(milestone_id)
  if error:
    return error
  return jsonify(answer(milestone, user_info))


# Edits use POST: some proxies drop the body of other methods
@app.route("/api/v1/milestones/<ref:milestone_id>", methods=['POST', 'DELETE'])
@app.route("/api/v1/milestones/<ref:milestone_id>/", methods=['POST', 'DELETE'])
@login_required
def edit_milestone(milestone_id):
  milestone, user_info, error = get_milestone(milestone_id)
  if error:
    return error
  user_id = user_info.get('user_id') if user_info.get('is_authenticated') else None
  if not user_id:
    return login_error()
  if not can_edit(milestone.user_id, user_id, milestone.data, user_info.get('user_name')):
    owner = milestone.user.full_name or milestone.user.user_name if milestone.user else None
    return jsonify({"error": f"Only {owner or 'its owner'} can edit or delete this milestone. Add it to your favorites, or save your own."}), 403
  # owners too: they may have lost the role that let them save it. Without an owner: whoever can save milestones
  if forbidden := require_project_access(user_info, milestone.project_id, 'milestones.write'):
    return forbidden

  if request.method == 'DELETE':
    audit_milestone('milestone.delete', milestone, meta=capped({**audited_fields(milestone), "owner_id": milestone.user_id}))
    ids = {"id": milestone.id, "public_id": milestone.public_id, "number": milestone.number}
    db_session.delete(milestone)
    db_session.commit()
    return jsonify({"status": "OK", **ids})

  fields, error = clean_fields(request.get_json(silent=True) or {}, partial=True)
  if error:
    return jsonify({"error": error}), 400
  if fields.get('commit_project_id') and (forbidden := require_project_access(user_info, fields['commit_project_id'], 'project.read')):
    return forbidden
  set_commit_info(milestone, fields.pop('commit_info', None))
  before, previous_owner = audited_fields(milestone), milestone.user_id
  for name, value in fields.items():
    setattr(milestone, name, value)
  # other results, or asked to look again (e.g. runs finished since it was saved)
  if {'commit_hexsha', 'batch', 'filter', 'commit_project_id'} & set(fields) or (request.get_json(silent=True) or {}).get('refresh_runs'):
    try_compute_runs(milestone)
  # Whoever edits a milestone without owner becomes its owner
  if milestone.user_id is None:
    milestone.user_id = user_id
  changes = capped(diff(before, audited_fields(milestone)))
  if previous_owner != milestone.user_id:
    changes["owner_id"] = {"from": previous_owner, "to": milestone.user_id}
  if changes:
    audit_milestone('milestone.update', milestone, changes=changes)
  db_session.add(milestone)
  db_session.commit()
  return jsonify(answer(milestone, user_info))


@app.route("/api/v1/milestones/<ref:milestone_id>/favorite", methods=['PUT', 'DELETE'])
@app.route("/api/v1/milestones/<ref:milestone_id>/favorite/", methods=['PUT', 'DELETE'])
@login_required
def favorite_milestone(milestone_id):
  milestone, user_info, error = get_milestone(milestone_id)
  if error:
    return error
  user_id = user_info.get('user_id') if user_info.get('is_authenticated') else None
  if not user_id:
    return jsonify({"error": "Log in to add milestones to your favorites."}), 401
  favorite = MilestoneFavorite.query.filter_by(user_id=user_id, milestone_id=milestone.id).one_or_none()
  if request.method == 'PUT' and favorite is None:
    db_session.add(MilestoneFavorite(user_id=user_id, milestone_id=milestone.id))
  if request.method == 'DELETE' and favorite is not None:
    db_session.delete(favorite)
  db_session.commit()
  return jsonify({"id": milestone.id, "public_id": milestone.public_id, "number": milestone.number, "is_favorite": request.method == 'PUT'})


# POST: some proxies drop the body of DELETE requests
@app.route("/api/v1/milestones/groups/favorite", methods=['POST'])
@app.route("/api/v1/milestones/groups/favorite/", methods=['POST'])
@login_required
def favorite_group():
  user_info, user_id = current_user_info()
  if not user_id:
    return jsonify({"error": "Log in to add groups of milestones to your favorites."}), 401
  body = request.get_json(silent=True) or {}
  project_id, section = body.get('project'), body.get('section')
  group = normalize_group(body.get('group') or '') if isinstance(body.get('group'), str) else ''
  if not project_id or section not in ('mine', 'shared') or not group or len(group) > 200:
    return jsonify({"error": "Expected {project, section: mine|shared, group}"}), 400
  # favorites are personal: seeing the project is enough. Checked first: who can't see a project doesn't learn whether it exists
  if forbidden := require_project_access(user_info, project_id, 'project.read'):
    return forbidden
  if not Project.query.filter(Project.id == project_id).one_or_none():
    return jsonify({"error": "Project not found"}), 404
  is_favorite = body.get('is_favorite', True) in (True, 'true')
  key = dict(user_id=user_id, project_id=project_id, section=section, group=group)
  favorite = MilestoneGroupFavorite.query.filter_by(**key).one_or_none()
  if is_favorite and favorite is None:
    db_session.add(MilestoneGroupFavorite(**key))
  if not is_favorite and favorite is not None:
    db_session.delete(favorite)
  db_session.commit()
  return jsonify({"section": section, "group": group, "is_favorite": is_favorite})


@app.route("/api/v1/milestones/import", methods=['POST'])
@app.route("/api/v1/milestones/import/", methods=['POST'])
@login_required
def import_milestones():
  """
  Until October 2026, "private" milestones were saved in browsers. When their users log in, the web app moves them
  to their account, as personal milestones. Importing twice doesn't create duplicates.
  Body: {"milestones": {project: {key: milestone}}}, like they were saved.
  Answers which projects are done (the browser can forget their milestones), and what was skipped.
  """
  user_info, user_id = current_user_info()
  if not user_id:
    return login_error()
  body = request.get_json(silent=True) or {}
  by_project = body.get('milestones')
  if not isinstance(by_project, dict):
    return jsonify({"error": "Expected {\"milestones\": {project: {key: milestone}}}"}), 400

  imported, done, skipped = 0, [], []
  for project_id, milestones in by_project.items():
    if not isinstance(milestones, dict):
      done.append(project_id)
      continue
    if not Project.query.filter(Project.id == project_id).one_or_none():
      # e.g. a project that was deleted or renamed: nothing to keep
      skipped.append({"project": project_id, "reason": "The project doesn't exist"})
      done.append(project_id)
      continue
    if require_project_access(user_info, project_id, 'milestones.write'):
      skipped.append({"project": project_id, "reason": "You can't save milestones in this project"})
      continue
    existing = [
      {'project_id': m.project_id, 'commit_hexsha': m.commit_hexsha, 'commit_project_id': m.commit_project_id, 'batch': m.batch, 'filter': m.filter, 'label': m.label}
      for m in Milestone.query.filter(Milestone.project_id == project_id).filter(Milestone.user_id == user_id)
    ]
    kept, imported_here = False, []
    for key, legacy in milestones.items():
      fields = from_legacy(key, legacy, project_id)
      if fields is None:
        skipped.append({"project": project_id, "key": key, "reason": "Not a milestone"})
        continue
      # like when saving one: milestones protect their results from deletion, and describe them
      if fields['commit_project_id'] and not is_authorized_user(user_info, fields['commit_project_id']):
        skipped.append({"project": project_id, "key": key, "reason": f"You don't have access to {fields['commit_project_id']}"})
        kept = True # the browser keeps it, e.g. until they get access
        continue
      if any(same_results(fields, e) for e in existing):
        continue
      existing.append(fields)
      db_session.add(Milestone(user_id=user_id, shared=False, number=next_number(db_session, project_id), **fields))
      # the next number sees it
      db_session.flush()
      imported += 1
      imported_here.append(fields.get('label') or fields.get('commit_hexsha'))
    if imported_here:
      # one event per project: personal milestones, from the user's browser
      audit('milestone.import', 'project', project_id, project_id, project_id=project_id, meta={"imported": len(imported_here), "labels": capped(imported_here)})
    if not kept:
      done.append(project_id)
  db_session.commit()
  return jsonify({"imported": imported, "done": done, "skipped": skipped})
