"""
Facts about inputs, in sets, with their history (docs/rfcs/input-facts.md): step 1, boxes with labels and a note.
The rules are in backend/inputs/facts.py, the SQL in backend/inputs/fact_catalog.py. Annotations of other apps (read-only
sources a site installs) are api/annotations.py's.

GET          /api/v1/fact-sets?project=&archived=0      the project's and its ancestors' shared sets, and the user's personal ones
POST         /api/v1/fact-sets                           create one (personal unless `shared`)
PATCH        /api/v1/fact-sets/<id>                      rename, describe, share, archive (POST works too)
GET          /api/v1/fact-sets/<id>/labels?q=&project=   its labels, for autocomplete
GET          /api/v1/inputs/<id>/facts?project=&sets=    an input's facts, in the sets seen from the project
POST         /api/v1/inputs/<id>/facts                   add one (a box: region, key, value)
PATCH        /api/v1/facts/<id>                          move, resize, relabel (POST works too): with the version seen
DELETE       /api/v1/facts/<id>?version=&project=        hides it
POST         /api/v1/facts/<id>/restore                  undoes a delete
GET          /api/v1/facts/<id>/history?project=         its changes, the latest first

Ids are integer or public ids (backend/public_ids.py). `project` (query string or body) is the project the client
looks from: a set is seen from its project and the projects under it, so a team that works in a subproject writes in
a set of the parent project without reading the parent. By default, the set's own project.
Permissions are collections': seeing a shared set needs project.read on the project looked from, a personal one is
its creator's only, and an input's facts are only shown to who sees the input from it. Writing in a shared set, and
renaming, describing or archiving it, needs collections.write on its project; sharing a set (or making it personal
again) is its creator's, and sharing needs collections.write. Every change is audited, and kept in the fact's history.
"""
from typing import Any, Dict, Optional

from flask import request, jsonify
from sqlalchemy.exc import IntegrityError

from backend.flask_app import app
from backend.database import db_session
from ..inputs import catalog, fact_catalog as facts
from ..inputs.collections import CollectionError, clean_project, clean_text, flag
from ..inputs.facts import (
  FactError, normalize_set_name, clean_ref, clean_refs, clean_region, with_input_size, clean_key_value, clean_method,
  clean_version, clean_label_query, is_visible_to, is_owner, is_shared, can_edit, serialize_set, serialize_fact,
  serialize_change, stale_error, snapshot, labels_of, MAX_FACTS, MAX_DESCRIPTION, DEFAULT_LABELS, MAX_LABELS_LISTED,
)
from ..access import can, current_actor
from ..access.policy import prefixes
from ..audit import audit, capped, diff
from ..public_ids import resolves, id_of, MISSING
from ..models import FactSet, Fact, TestInput
from .auth import login_required, require_project_access, hidden_refusal
from .inputs import error_response, current_user_info, readable_scope, input_seen_from, known_image_size, probe_image_size, record_image_size

# writing in shared sets: collections' permission (the project's developers)
WRITE = 'collections.write'


def not_found(message="This set doesn't exist.", reason='fact_set_not_found'):
  return jsonify({"error": message, "reason": reason}), 404


def fact_not_found():
  return not_found("This box doesn't exist.", 'fact_not_found')


def sign_in_error():
  return jsonify({"error": "Sign in to do this: sets and their boxes record who changed them.", "reason": "sign_in_required"}), 401


def token_scope_error():
  """Tokens change facts with the "act" scope, whoever's set it is"""
  actor = current_actor()
  try:
    if actor is not None and actor.token is not None and not actor.has_scope('act'):
      return jsonify({"error": "This token can't do this: it needs the \"act\" scope.", "reason": "missing_scope", "required": "act"}), 403
  except Exception:
    return None
  return None


def json_body() -> dict:
  body = request.get_json(silent=True)
  if not isinstance(body, dict):
    raise FactError("Expected a JSON object")
  return body


def looked_from(body: Optional[dict] = None) -> Optional[str]:
  """The project the client looks from: ?project=, else the body's `project`, else None (the set's own)"""
  project_id = request.args.get('project') or ((body or {}).get('project') if isinstance(body, dict) else None)
  return clean_project(project_id) if project_id else None


def clean_shared(value) -> bool:
  if not isinstance(value, bool):
    raise FactError("`shared` must be true or false")
  return value


class Viewer:
  """Who asks, and what they may do on the sets' projects, each computed once per request"""
  def __init__(self):
    self.user_info, self.user_id = current_user_info()
    self._writable = {}

  def writable(self, project_id: str) -> bool:
    if project_id not in self._writable:
      self._writable[project_id] = can(WRITE, project_id)
    return self._writable[project_id]

  def can_edit(self, fact_set) -> bool:
    # writable only matters for shared sets: not computed for personal ones
    return can_edit(fact_set, self.user_id, self.writable(fact_set['project_id']) if is_shared(fact_set) else False)

  def set(self, row, project_id: Optional[str] = None, count: Optional[int] = None, editable: Optional[bool] = None) -> dict:
    return serialize_set(row, project_id, self.can_edit(row) if editable is None else editable, self.user_id, count)


def get_fact_set(set_id: int, viewer: Viewer, project_id: Optional[str] = None):
  """
  (set, the project it's seen from, None) or (None, None, an error response): a set the user sees, from `project_id`
  (a project the set is seen from: its own or one under it), by default its own project. Who can't read the project
  looked from gets the answer of sets that don't exist.
  """
  if project_id and (refused := hidden_refusal(project_id, not_found())):
    return None, None, refused
  fact_set = facts.set_by_id(set_id) if set_id != MISSING else None
  if fact_set is None or not is_visible_to(fact_set, viewer.user_id):
    return None, None, not_found()
  if project_id and fact_set['project_id'] not in prefixes(project_id):
    # seen from its project and the projects under it
    return None, None, not_found()
  project_id = project_id or fact_set['project_id']
  if refused := hidden_refusal(project_id, not_found()):
    return None, None, refused
  return fact_set, project_id, None


def input_is_visible(input_id: int, project_id: str) -> bool:
  """Whether the project sees the input: its runs (or its readable subprojects') used it, or its collections have it"""
  row, _ = input_seen_from(input_id, project_id, readable_scope(project_id))
  return row is not None


def name_taken_response(project_id: str, name: str, taken_id: int, user_id: Optional[int]):
  """409: names are unique per project, personal sets included. Someone else's personal set: we don't say which (no id)."""
  taken = facts.set_by_id(taken_id)
  if taken is not None and not is_visible_to(taken, user_id):
    return jsonify({"error": f"The name {name} is taken in {project_id}: pick another.", "reason": "name_taken"}), 409
  return jsonify({"error": f"{project_id} already has a set named {name}.", "reason": "name_taken",
                  "id": taken_id, "public_id": (taken or {}).get('public_id')}), 409


# Sets

@app.route("/api/v1/fact-sets", methods=['GET'])
@app.route("/api/v1/fact-sets/", methods=['GET'])
def list_fact_sets():
  """
  {sets: [Set], can_create, can_share}: the shared sets of the project and of its ancestors, and the user's personal
  ones, by name. ?archived=1 lists the archived ones too. No counts: an input's are in GET /inputs/<id>/facts.
  """
  try:
    project_id = clean_project(request.args.get('project'))
  except CollectionError as e:
    return error_response(e)
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  viewer = Viewer()
  rows = facts.sets_of(prefixes(project_id), viewer.user_id, archived=flag(request.args.get('archived'), False))
  return jsonify({
    "sets": [viewer.set(row, project_id) for row in rows],
    # anyone signed in makes personal sets; sharing one with the project needs collections.write
    "can_create": bool(viewer.user_id),
    "can_share": bool(viewer.user_id) and viewer.writable(project_id),
  })


@app.route("/api/v1/fact-sets", methods=['POST'])
@app.route("/api/v1/fact-sets/", methods=['POST'])
@login_required
def create_fact_set():
  """
  {project, name, description?, shared?} => the Set, 201. 409 if the name is taken in the project. `shared` (default
  false): with the project, needs collections.write; personal sets are made by anyone who reads the project.
  """
  viewer = Viewer()
  if not viewer.user_id:
    return sign_in_error()
  if error := token_scope_error():
    return error
  try:
    body = json_body()
    project_id = clean_project(body.get('project'))
    name = normalize_set_name(body.get('name'))
    description = clean_text(body.get('description'), MAX_DESCRIPTION, 'description')
    shared = clean_shared(body.get('shared', False))
  except CollectionError as e:
    return error_response(e)
  if forbidden := require_project_access(None, project_id, WRITE if shared else 'project.read'):
    return forbidden
  if not catalog.project_exists(project_id):
    return jsonify({"error": f"The project {project_id} doesn't exist.", "reason": "project_not_found"}), 404
  if (taken := facts.set_name_taken(project_id, name)) is not None:
    return name_taken_response(project_id, name, taken, viewer.user_id)
  try:
    set_id = facts.create_set(project_id, name, description, shared, viewer.user_id)
    audit('fact_set.create', 'fact_set', set_id, name, project_id=project_id, meta={"shared": shared})
    db_session.commit()
  except IntegrityError:
    db_session.rollback()
    taken = facts.set_name_taken(project_id, name)
    return name_taken_response(project_id, name, taken, viewer.user_id) if taken is not None else (jsonify({"error": "Try again.", "reason": "conflict"}), 409)
  return jsonify(viewer.set(facts.set_by_id(set_id), project_id)), 201


@app.route("/api/v1/fact-sets/<ref:set_id>", methods=['PATCH', 'POST'])
@app.route("/api/v1/fact-sets/<ref:set_id>/", methods=['PATCH', 'POST'])
@login_required
@resolves(FactSet, 'set_id')
def edit_fact_set(set_id):
  """
  {name?, description?, archived?, shared?, project?} => the Set. Who writes in it renames, describes and archives
  it; its creator shares it (needs collections.write) or makes it personal again.
  """
  viewer = Viewer()
  if not viewer.user_id:
    return sign_in_error()
  if error := token_scope_error():
    return error
  try:
    body = json_body()
    project_id = looked_from(body)
  except CollectionError as e:
    return error_response(e)
  fact_set, project_id, error = get_fact_set(set_id, viewer, project_id)
  if error:
    return error
  if not viewer.can_edit(fact_set):
    return jsonify({"error": f"You can't change {fact_set['name']}: the project's developers change its shared sets.", "reason": "not_allowed"}), 403
  fields = {}
  try:
    if 'name' in body:
      name = normalize_set_name(body['name'])
      if name != fact_set['name']:
        fields['name'] = name
    if 'description' in body:
      fields['description'] = clean_text(body['description'], MAX_DESCRIPTION, 'description')
    if 'archived' in body:
      if not isinstance(body['archived'], bool):
        raise FactError("`archived` must be true or false")
      fields['archived'] = body['archived']
    if 'shared' in body and clean_shared(body['shared']) != is_shared(fact_set):
      fields['shared'] = body['shared']
  except CollectionError as e:
    return error_response(e)
  if 'shared' in fields:
    # its creator decides who sees it: a developer can't make someone else's shared set theirs only
    if not is_owner(fact_set, viewer.user_id):
      return jsonify({"error": "Only who created a set can share it, or make it personal again.", "reason": "not_the_owner"}), 403
    if fields['shared'] and (forbidden := require_project_access(None, fact_set['project_id'], WRITE)):
      return forbidden
  if 'name' in fields and (taken := facts.set_name_taken(fact_set['project_id'], fields['name'], except_id=set_id)) is not None:
    return name_taken_response(fact_set['project_id'], fields['name'], taken, viewer.user_id)
  try:
    facts.update_set(set_id, fields)
    before = {k: (fact_set.get('archived_at') is not None if k == 'archived' else is_shared(fact_set) if k == 'shared' else fact_set.get(k)) for k in fields}
    if changes := capped(diff(before, fields)):
      audit('fact_set.update', 'fact_set', set_id, fields.get('name') or fact_set['name'], project_id=fact_set['project_id'], changes=changes)
    db_session.commit()
  except IntegrityError:
    db_session.rollback()
    return jsonify({"error": f"{fact_set['project_id']} already has a set named {fields.get('name')}.", "reason": "name_taken"}), 409
  if 'shared' in fields or 'archived' in fields:
    # who sees its facts changed: the Inputs page's counts by set
    catalog.facts_changed(fact_set['project_id'])
  return jsonify(viewer.set(facts.set_by_id(set_id), project_id))


@app.route("/api/v1/fact-sets/<ref:set_id>/labels", methods=['GET'])
@resolves(FactSet, 'set_id')
def fact_set_labels(set_id):
  """{labels: [{label, count}]}: the set's labels containing ?q= (those starting with it first), the most used first"""
  viewer = Viewer()
  try:
    project_id = looked_from()
    limit = int(request.args.get('limit') or DEFAULT_LABELS)
  except CollectionError as e:
    return error_response(e)
  except ValueError:
    return error_response(FactError("`limit` must be a number"))
  fact_set, project_id, error = get_fact_set(set_id, viewer, project_id)
  if error:
    return error
  labels = facts.labels_of_set(set_id, clean_label_query(request.args.get('q')), max(1, min(limit, MAX_LABELS_LISTED)))
  return jsonify({"labels": labels})


# Facts of an input

@app.route("/api/v1/inputs/<ref:input_id>/facts", methods=['GET'])
@app.route("/api/v1/inputs/<ref:input_id>/facts/", methods=['GET'])
@resolves(TestInput, 'input_id')
def input_facts(input_id):
  """
  {facts: [Fact], sets: [Set], image_width, image_height}: the input's facts (not deleted) in the sets seen from the
  project (?sets=: only those). `sets`: the sets seen from the project (not archived, and archived ones that have
  facts of the input), each with `count`, its facts of the input. `image_width`, `image_height`: the input's size,
  when the server knows it (boxes are in its pixels).
  """
  try:
    project_id = clean_project(request.args.get('project'))
    only = clean_refs(request.args.get('sets'))
  except CollectionError as e:
    return error_response(e)
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  viewer = Viewer()
  if input_id == MISSING or not input_is_visible(input_id, project_id):
    return jsonify({"error": f"No run of {project_id} used this input.", "reason": "input_not_found"}), 404
  rows = facts.sets_of(prefixes(project_id), viewer.user_id, archived=True)
  width, height = known_image_size(input_id)
  if not rows:
    # nothing to show nor to draw in: the input's file isn't read for its size
    return jsonify({"facts": [], "sets": [], "image_width": width, "image_height": height})
  counts = facts.counts_on_input(input_id, [s['id'] for s in rows])
  # archived sets: hidden from pickers, their facts stay readable
  sets = [s for s in rows if s.get('archived_at') is None or counts.get(s['id'])]
  wanted = None if only is None else {id_of(FactSet, ref) for ref in only}
  shown = [s['id'] for s in sets if wanted is None or s['id'] in wanted]
  by_id = {s['id']: s for s in sets}
  editable = {s['id']: viewer.can_edit(s) for s in sets}
  found = facts.facts_of_input(input_id, shown)
  if width is None and (row := catalog.input_by_id(input_id)) is not None and (size := probe_image_size(row)) is not None:
    # inputs decoded before sizes were recorded: their header says it (failures are remembered: probe_image_size)
    record_image_size(input_id, size)
    width, height = size
  return jsonify({
    "facts": [serialize_fact(f, editable.get(f['set_id'], False)) for f in found if f['set_id'] in by_id],
    "sets": [viewer.set(s, project_id, counts.get(s['id'], 0), editable[s['id']]) for s in sets],
    "image_width": width, "image_height": height,
  })


@app.route("/api/v1/inputs/<ref:input_id>/facts", methods=['POST'])
@app.route("/api/v1/inputs/<ref:input_id>/facts/", methods=['POST'])
@login_required
@resolves(TestInput, 'input_id')
def create_fact(input_id):
  """
  {set, region: {x, y, w, h, image_width?, image_height?}, key?, value?: {labels?, note?}, method?, project?} => the
  Fact, 201. A box: its main label in `key`, the others and a note in `value`. In the input's pixels; inside the image
  when its size is known (sent, or recorded by the server: then they must be the same).
  """
  viewer = Viewer()
  if not viewer.user_id:
    return sign_in_error()
  if error := token_scope_error():
    return error
  try:
    body = json_body()
    project_id = looked_from(body)
    set_ref = body.get('set')
    if set_ref is None:
      raise FactError("`set` is required: the id of the set to add it to", reason='set_required')
    set_ref = clean_ref(set_ref, 'set')
  except CollectionError as e:
    return error_response(e)
  set_id = id_of(FactSet, set_ref)
  fact_set, project_id, error = get_fact_set(MISSING if set_id is None else set_id, viewer, project_id)
  if error:
    return error
  if not viewer.can_edit(fact_set):
    return jsonify({"error": f"You can't write in {fact_set['name']}: the project's developers write in its shared sets.", "reason": "not_allowed"}), 403
  try:
    if body.get('region') is None:
      raise FactError("`region` is required: boxes are the only facts written here for now", reason='invalid_region')
    key, value = clean_key_value(body.get('key'), body.get('value'))
    values = {'region': clean_region(body.get('region')), 'key': key, 'value': value, 'method': clean_method(body.get('method'))}
  except CollectionError as e:
    return error_response(e)
  if fact_set.get('archived_at') is not None:
    return jsonify({"error": f"{fact_set['name']} is archived: unarchive it to add boxes.", "reason": "archived_set"}), 409
  if input_id == MISSING or catalog.input_by_id(input_id) is None or not input_is_visible(input_id, project_id):
    return jsonify({"error": f"No run of {project_id} used this input.", "reason": "input_not_found"}), 404
  try:
    values['region'] = with_input_size(values['region'], *known_image_size(input_id))
  except CollectionError as e:
    return error_response(e)
  if facts.count_live(fact_set['id'], input_id) >= MAX_FACTS:
    return jsonify({"error": f"An input has at most {MAX_FACTS:,} boxes per set.", "reason": "too_many_facts"}), 413
  fact_id = facts.create_fact(fact_set['id'], input_id, values, viewer.user_id)
  audit('fact.create', 'fact', fact_id, fact_set['name'], project_id=fact_set['project_id'],
        meta=capped({"fact_set_id": fact_set['id'], "input_id": input_id, "region": values['region'], "labels": labels_of(values), "method": values['method']}))
  db_session.commit()
  catalog.facts_changed(fact_set['project_id'])
  return jsonify(serialize_fact(facts.fact_by_id(fact_id), True)), 201


# One fact

def get_fact(fact_id: int, viewer: Viewer, project_id: Optional[str] = None, for_update: bool = False):
  """(fact, set, None) or (None, None, an error response): a fact the user sees, from `project_id`"""
  fact = facts.fact_by_id(fact_id, for_update=for_update) if fact_id != MISSING else None
  if fact is None:
    return None, None, fact_not_found()
  fact_set, project_id, error = get_fact_set(fact['set_id'], viewer, project_id)
  if error:
    status = error[1] if isinstance(error, tuple) else 404
    return None, None, (fact_not_found() if status == 404 else error)
  if not input_is_visible(fact['input_id'], project_id):
    return None, None, fact_not_found()
  return fact, fact_set, None


def editable_fact(fact_id: int, viewer: Viewer, project_id: Optional[str]):
  """(fact locked, set, None) or (None, None, an error response): a fact the user changes"""
  if not viewer.user_id:
    return None, None, sign_in_error()
  if error := token_scope_error():
    return None, None, error
  fact, fact_set, error = get_fact(fact_id, viewer, project_id, for_update=True)
  if error:
    return None, None, error
  if not viewer.can_edit(fact_set):
    return None, None, (jsonify({"error": f"You can't write in {fact_set['name']}.", "reason": "not_allowed"}), 403)
  return fact, fact_set, None


@app.route("/api/v1/facts/<ref:fact_id>", methods=['PATCH', 'POST'])
@app.route("/api/v1/facts/<ref:fact_id>/", methods=['PATCH', 'POST'])
@login_required
@resolves(Fact, 'fact_id')
def edit_fact(fact_id):
  """
  {version, region?: {x?, y?, w?, h?}, key?, value?, project?} => the Fact. `version`: the one the change starts from,
  else 409 `stale_version` with the current `fact`. A moved box is checked like a new one: in the input's pixels,
  inside its size (as drawn, and as the server recorded it). `key` or `value` alone keeps the other.
  """
  viewer = Viewer()
  try:
    body = json_body()
    project_id = looked_from(body)
  except CollectionError as e:
    return error_response(e)
  # who can't write in it is refused before being told what's wrong with the request
  fact, fact_set, error = editable_fact(fact_id, viewer, project_id)
  if error:
    return error
  try:
    version = clean_version(body.get('version'))
  except CollectionError as e:
    return error_response(e)
  if fact.get('deleted_at') is not None:
    return jsonify({"error": "This box was deleted: restore it first.", "reason": "deleted"}), 409
  if fact['version'] != version:
    return jsonify(stale_error(fact, True)), 409
  values: Dict[str, Any] = {}
  try:
    if body.get('region') is not None:
      if fact.get('region') is None:
        raise FactError("This fact is about the whole input: it has no region to move", reason='invalid_region')
      # like when it was drawn: in the input's pixels, as the server recorded its size (a box drawn on another
      # size, or without one, is checked against it), and inside the size it was drawn on
      values['region'] = with_input_size(clean_region(body['region'], fact['region']), *known_image_size(fact['input_id']))
    if 'key' in body or 'value' in body:
      values['key'], values['value'] = clean_key_value(body.get('key', fact.get('key')), body.get('value', fact.get('value')))
  except CollectionError as e:
    return error_response(e)
  before = snapshot(fact)
  values = {k: v for k, v in values.items() if before.get(k) != v}
  if values:
    facts.change_fact(fact, 'update', values, viewer.user_id)
    audit('fact.update', 'fact', fact_id, fact_set['name'], project_id=fact_set['project_id'],
          changes=capped(diff({k: before[k] for k in values}, values)),
          meta={"fact_set_id": fact_set['id'], "input_id": fact['input_id'], "version": fact['version'] + 1})
    db_session.commit()
    if 'key' in values or 'value' in values:
      catalog.facts_changed(fact_set['project_id'])
  return jsonify(serialize_fact(facts.fact_by_id(fact_id), True))


@app.route("/api/v1/facts/<ref:fact_id>", methods=['DELETE'])
@app.route("/api/v1/facts/<ref:fact_id>/", methods=['DELETE'])
@login_required
@resolves(Fact, 'fact_id')
def delete_fact(fact_id):
  """?version=&project= (or {version, project}): hides it, with its history. POST /facts/<id>/restore undoes it. => the Fact"""
  viewer = Viewer()
  try:
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    project_id = looked_from(body)
  except CollectionError as e:
    return error_response(e)
  fact, fact_set, error = editable_fact(fact_id, viewer, project_id)
  if error:
    return error
  try:
    version = clean_version(request.args.get('version') or body.get('version'))
  except CollectionError as e:
    return error_response(e)
  if fact.get('deleted_at') is not None:
    return jsonify({"error": "This box is already deleted.", "reason": "already_deleted", "fact": serialize_fact(fact, True)}), 409
  if fact['version'] != version:
    return jsonify(stale_error(fact, True)), 409
  facts.change_fact(fact, 'delete', {}, viewer.user_id)
  audit('fact.delete', 'fact', fact_id, fact_set['name'], project_id=fact_set['project_id'],
        meta=capped({"fact_set_id": fact_set['id'], "input_id": fact['input_id'], "version": fact['version'] + 1,
                     "region": fact.get('region'), "labels": labels_of(fact)}))
  db_session.commit()
  catalog.facts_changed(fact_set['project_id'])
  return jsonify(serialize_fact(facts.fact_by_id(fact_id), True))


@app.route("/api/v1/facts/<ref:fact_id>/restore", methods=['POST'])
@app.route("/api/v1/facts/<ref:fact_id>/restore/", methods=['POST'])
@login_required
@resolves(Fact, 'fact_id')
def restore_fact(fact_id):
  """{version?, project?}: undoes a delete. => the Fact"""
  viewer = Viewer()
  try:
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    version = clean_version(body.get('version') or request.args.get('version'), required=False)
    project_id = looked_from(body)
  except CollectionError as e:
    return error_response(e)
  fact, fact_set, error = editable_fact(fact_id, viewer, project_id)
  if error:
    return error
  if fact.get('deleted_at') is None:
    return jsonify({"error": "This box isn't deleted.", "reason": "not_deleted", "fact": serialize_fact(fact, True)}), 409
  if version is not None and fact['version'] != version:
    return jsonify(stale_error(fact, True)), 409
  if facts.count_live(fact_set['id'], fact['input_id']) >= MAX_FACTS:
    return jsonify({"error": f"An input has at most {MAX_FACTS:,} boxes per set.", "reason": "too_many_facts"}), 413
  facts.change_fact(fact, 'restore', {}, viewer.user_id)
  audit('fact.restore', 'fact', fact_id, fact_set['name'], project_id=fact_set['project_id'],
        meta={"fact_set_id": fact_set['id'], "input_id": fact['input_id'], "version": fact['version'] + 1})
  db_session.commit()
  catalog.facts_changed(fact_set['project_id'])
  return jsonify(serialize_fact(facts.fact_by_id(fact_id), True))


@app.route("/api/v1/facts/<ref:fact_id>/history", methods=['GET'])
@resolves(Fact, 'fact_id')
def fact_history(fact_id):
  """{changes: [{version, action, changed_by, changed_at, before, after}]}, the latest first. Deleted facts too."""
  viewer = Viewer()
  try:
    project_id = looked_from()
  except CollectionError as e:
    return error_response(e)
  fact, fact_set, error = get_fact(fact_id, viewer, project_id)
  if error:
    return error
  return jsonify({"changes": [serialize_change(row) for row in facts.history(fact_id)]})
