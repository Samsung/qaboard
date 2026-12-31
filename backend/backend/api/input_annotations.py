"""
Annotations of inputs, in sets, with their history (docs/rfcs/input-annotations.md): step 1, boxes with labels, a description and a color.
The rules are in backend/inputs/annotations.py, the SQL in backend/inputs/annotation_catalog.py. Annotations of other apps (read-only
sources a site installs) are api/annotations.py's.

GET          /api/v1/annotation-sets?project=&archived=0&counts=0      the sets listed in the project
POST         /api/v1/annotation-sets                           create one (seen by everyone unless `kind` says otherwise)
GET          /api/v1/annotation-sets/<id>?project=             a set, and who annotated in it
PATCH        /api/v1/annotation-sets/<id>                      rename, describe, archive, who sees it, who edits it (POST works too)
GET          /api/v1/annotation-sets/<id>/labels?q=&project=   its labels, for autocomplete
GET          /api/v1/inputs/annotated?project=           the inputs that have annotations the user sees
GET          /api/v1/inputs/<id>/annotations?project=&sets=    an input's annotations, in the sets seen from the project
POST         /api/v1/inputs/<id>/annotations                   add one: its region, labels, description, color, attributes
POST         /api/v1/annotations/find                          those of several sets, with some labels, on some files or all the project's inputs
POST         /api/v1/annotations/import                        many at once from a file or a script, as often as it changes (backend/inputs/annotation_imports.py)
PATCH        /api/v1/annotations/<id>                          move, resize, relabel (POST works too): with the version seen
DELETE       /api/v1/annotations/<id>?version=&project=        hides it
POST         /api/v1/annotations/<id>/restore                  undoes a delete
GET          /api/v1/annotations/<id>/history?project=         its changes, the latest first

Ids are integer or public ids (backend/public_ids.py). `project` (query string or body) is the project the client looks
from. By default, the one the set is restricted to: sets seen from everywhere need it.
Annotations are shared like the inputs they're about (backend/inputs/annotations.py `sees`, `can_edit`, `can_share`): who reads the
project looked from sees its inputs' annotations, whichever project they were made in, unless their set is restricted to
another project or personal. Anyone signed in makes sets. Who created a set edits it, and says whether everyone who sees
it edits its annotations; the set's name, color and archiving stay theirs. Server admins do all of it too. Every change is audited, and kept in the annotation's history.
"""
from typing import Any, Dict, Optional

from flask import request, jsonify
from sqlalchemy.exc import IntegrityError

from backend.flask_app import app
from backend.database import db_session
from ..inputs import catalog, annotation_catalog
from ..inputs.scopes import is_relative, scope_of
from ..inputs.collections import CollectionError, clean_project, clean_text, flag, iso, user_of
from ..inputs.annotation_imports import clean_import, plan_import, AUTO
from ..inputs.annotations import (
  AnnotationError, clean_strings, clean_asked_inputs, choose_sets, name_and_date, names_of_file, MAX_SETS_ASKED, MAX_LABELS_ASKED, MAX_ANNOTATIONS_FOUND,
  normalize_set_name, clean_ref, clean_refs, clean_region, with_input_size, clean_said, clean_method,
  clean_version, clean_label_query, clean_visibility, clean_editors, refuse_renamed, clean_path, clean_color, sees, is_owner, can_edit, can_share, own_set_name, serialize_set, serialize_annotation,
  serialize_change, stale_error, snapshot, scope_of as scope_of_sets, MAX_ANNOTATIONS, MAX_DESCRIPTION, DEFAULT_LABELS, MAX_LABELS_LISTED, REGION_COORDINATES,
)
from ..access import can, current_actor
from ..access.policy import prefixes
from ..audit import audit, capped, diff
from ..public_ids import resolves, id_of, ids_of, is_public_id, MISSING
from ..models import AnnotationSet, Annotation, TestInput
from .auth import login_required, reads_only, require_project_access, hidden_refusal
from .inputs import error_response, current_user_info, readable_scope, input_seen_from, known_image_size, probe_image_size, record_image_size, size_for

# more annotated inputs than that in a project: the viewers ask for each input's annotations
MAX_ANNOTATED_INPUTS = 10_000
# annotations an import says it left as people changed them
MAX_KEPT_LISTED = 100


def not_found(message="This set doesn't exist.", reason='annotation_set_not_found'):
  return jsonify({"error": message, "reason": reason}), 404


def annotation_not_found(project_id: Optional[str]):
  hint = "" if project_id else " Or the request must say which project it's seen from: `project`."
  return not_found(f"This annotation doesn't exist.{hint}", 'annotation_not_found')


def sign_in_error():
  return jsonify({"error": "Sign in to do this: sets and their boxes record who changed them.", "reason": "sign_in_required"}), 401


def token_scope_error():
  """Tokens change annotations with the "act" scope, whoever's set it is"""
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
    raise AnnotationError("Expected a JSON object")
  return body


def looked_from(body: Optional[dict] = None) -> Optional[str]:
  """The project the client looks from: ?project=, else the body's `project`, else None (the set's own)"""
  project_id = request.args.get('project') or ((body or {}).get('project') if isinstance(body, dict) else None)
  return clean_project(project_id) if project_id else None


def clean_flag(value, name: str) -> bool:
  if not isinstance(value, bool):
    raise AnnotationError(f"`{name}` must be true or false")
  return value


class Viewer:
  """Who asks"""
  def __init__(self):
    self.user_info, self.user_id = current_user_info()
    self.is_admin = bool(self.user_info.get('is_admin'))

  def can_edit(self, annotation_set) -> bool:
    return can_edit(annotation_set, self.user_id, self.is_admin)

  def set(self, row, project_id: Optional[str] = None, count: Optional[int] = None) -> dict:
    return serialize_set(row, project_id, self.user_id, self.is_admin, count)


def creator(annotation_set) -> str:
  user = user_of(annotation_set) or {}
  return user.get('full_name') or user.get('user_name') or 'someone who left'


def not_yours(annotation_set):
  """403: who can't write in a set is told who can"""
  return jsonify({"error": f"Only {creator(annotation_set)} edits {annotation_set['name']}. Draw in a set of yours, or ask them to let others edit it.", "reason": "not_allowed"}), 403


def archived_error(annotation_set):
  return jsonify({"error": f"{annotation_set['name']} is archived: unarchive it to add annotations.", "reason": "archived_set"}), 409


def is_known(annotation_set, project_id: str, viewer: Viewer) -> bool:
  """
  Whether who looks from the project learns about a set it sees (annotations.sees). A set that everyone sees is shown by its annotations: without any on
  the project's inputs, only its creator, and people it invites to write in it, know its name and its labels. They can be another project's, private
  """
  return (viewer.can_edit(annotation_set) or annotation_set['visibility'] != 'everyone'
          or annotation_catalog.is_used_by(annotation_set['id'], readable_scope(project_id)))


def get_annotation_set(set_id: int, viewer: Viewer, project_id: Optional[str] = None, of_an_input: bool = False):
  """
  (set, the project it's seen from, None) or (None, None, an error response): a set the user sees from `project_id`, by
  default the project it's restricted to. Who can't read the project looked from gets the answer of sets that don't exist.
  `of_an_input`: the caller checks that the project sees the input it's asked about.
  """
  if project_id and (refused := hidden_refusal(project_id, not_found())):
    return None, None, refused
  annotation_set = annotation_catalog.set_by_id(set_id) if set_id != MISSING else None
  if annotation_set is None:
    return None, None, not_found()
  project_id = project_id or annotation_set['project_id']
  if not project_id:
    # the same whoever asks: they could be someone who reads no project
    return None, None, not_found("This set doesn't exist, or the request must say which project it's seen from: `project`.")
  if not sees(annotation_set, project_id, viewer.user_id):
    return None, None, not_found()
  if refused := hidden_refusal(project_id, not_found()):
    return None, None, refused
  if not of_an_input and not is_known(annotation_set, project_id, viewer):
    return None, None, not_found()
  return annotation_set, project_id, None


def input_is_visible(input_id: int, project_id: str) -> bool:
  """Whether the project sees the input: its runs (or its readable subprojects') used it, or its collections have it"""
  row, _ = input_seen_from(input_id, project_id, readable_scope(project_id))
  return row is not None


def name_taken_response(name: str, taken: Optional[dict], viewer: Viewer, project_id: str):
  """409, with the set that has the name (`set`) when who asks sees it: names are unique whoever sees the sets"""
  if taken is None:
    return jsonify({"error": "Try again.", "reason": "conflict"}), 409
  if not sees(taken, project_id, viewer.user_id) or not is_known(taken, project_id, viewer):
    return jsonify({"error": f"A set that you don't see is already named {name}: pick another name.", "reason": "name_taken"}), 409
  answer = viewer.set(taken, project_id)
  if taken['name'] != name and taken['name'].lower() == name.lower():
    return jsonify({"error": f"There is already a set named {taken['name']}: with only other capitals, people would take one for the other. Use it, or pick another name.",
                    "reason": "name_taken", "set": answer}), 409
  if taken['name'] != name:
    return jsonify({"error": f"{name} was the name of {taken['name']}, {'your set' if answer['mine'] else f'a set of {creator(taken)}'}: batches that name it still use that one. Pick another name.",
                    "reason": "name_taken", "set": answer}), 409
  archived = " (archived)" if answer['archived'] else ""
  if answer['mine']:
    error = f"You already have a set named {name}{archived}."
  elif answer['can_edit'] and not archived:
    error = f"{creator(taken)} already has a set named {name}, that you can edit: use it, or pick another name."
  else:
    error = f"{creator(taken)} already has a set named {name}{archived}: pick another name, or ask them to {'bring it back' if archived else 'let others edit it'}."
  return jsonify({"error": error, "reason": "name_taken", "set": answer}), 409


# Sets

@app.route("/api/v1/annotation-sets", methods=['GET'])
@app.route("/api/v1/annotation-sets/", methods=['GET'])
def list_annotation_sets():
  """
  {sets: [Set], can_create, own_set_name}, by name: the user's own sets, those restricted to the project or a parent, and
  of those seen from everywhere, the ones with annotations about the project's inputs. ?archived=1 lists the archived ones too.
  `own_set_name`: the set boxes go to when they don't name one (POST /inputs/<id>/annotations), made the first time.
  ?counts=1: each with `count`, its annotations on the project's inputs, `inputs`, how many of these, `elsewhere`, its annotations on other
  inputs, and `changed_at`, the last change of its annotations. It reads them all: for the page that manages sets. An input's are in GET /inputs/<id>/annotations.
  """
  try:
    project_id = clean_project(request.args.get('project'))
  except CollectionError as e:
    return error_response(e)
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  viewer = Viewer()
  rows = annotation_catalog.sets_of(prefixes(project_id), readable_scope(project_id), viewer.user_id, archived=flag(request.args.get('archived'), False))
  sets = [viewer.set(row, project_id) for row in rows]
  if flag(request.args.get('counts'), False):
    counts = annotation_catalog.counts_of_sets([row['id'] for row in rows], readable_scope(project_id))
    for row, answer in zip(rows, sets, strict=True):
      of_set = counts.get(row['id']) or {"count": 0, "inputs": 0, "elsewhere": 0, "changed_at": None}
      answer.update({**of_set, "changed_at": iso(of_set['changed_at'])})
  return jsonify({
    "sets": sets,
    "can_create": bool(viewer.user_id),
    "own_set_name": own_set_name(viewer.user_info.get('user_name'), viewer.user_id) if viewer.user_id else None,
  })


def who_asks(body: dict) -> tuple:
  """(visibility, editors) of a new set, as the request says"""
  refuse_renamed(body)
  visibility, editors = clean_visibility(body.get('visibility', 'everyone')), clean_editors(body.get('editors', 'creator'))
  return visibility, 'creator' if visibility == 'personal' else editors


def is_taken(taken: Optional[dict], name: str, viewer: Viewer) -> bool:
  """Whether another set has the name, or had it: who made that one gives its old name to another"""
  return taken is not None and not (taken['name'] != name and can_share(taken, viewer.user_id, viewer.is_admin))


def save_new_set(viewer: Viewer, project_id: str, name: str, description: str = '', visibility: str = 'everyone', editors: str = 'creator', color: Optional[str] = None) -> int:
  """Raises IntegrityError when someone just took the name"""
  set_id = annotation_catalog.create_set(name, description, visibility, project_id if visibility == 'project' else None, editors, viewer.user_id, color=color, scope=scope_of_sets(project_id))
  audit('annotation_set.create', 'annotation_set', set_id, name, project_id=project_id, meta={"visibility": visibility, "editors": editors})
  db_session.commit()
  return set_id


@app.route("/api/v1/annotation-sets", methods=['POST'])
@app.route("/api/v1/annotation-sets/", methods=['POST'])
@login_required
def create_annotation_set():
  """
  {project, name, description?, color?, visibility?, editors?} => the Set, 201. 409 if the name is taken, whoever sees the set that has
  it (also in other capitals), with this `set` when the caller sees it. A name that a set had before it was renamed is taken too, but for who made that set.
  `visibility`: who sees it, `everyone` (default), `project` (`project` and those under it) or `personal`.
  `editors`: who writes annotations in it, its `creator` (default) or `everyone` who sees it. Made by anyone signed in who reads the project.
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
    color = clean_color(body.get('color'))
    visibility, editors = who_asks(body)
  except CollectionError as e:
    return error_response(e)
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  if not catalog.project_exists(project_id):
    return jsonify({"error": f"The project {project_id} doesn't exist.", "reason": "project_not_found"}), 404
  if is_taken(taken := annotation_catalog.set_named(name, scope_of_sets(project_id)), name, viewer):
    return name_taken_response(name, taken, viewer, project_id)
  if (alike := annotation_catalog.set_with_case(name, scope_of_sets(project_id))) is not None:
    return name_taken_response(name, alike, viewer, project_id)
  try:
    set_id = save_new_set(viewer, project_id, name, description, visibility, editors, color)
  except IntegrityError:
    db_session.rollback()
    return name_taken_response(name, annotation_catalog.set_named(name, scope_of_sets(project_id)), viewer, project_id)
  return jsonify(viewer.set(annotation_catalog.set_by_id(set_id), project_id)), 201


def own_set(viewer: Viewer, project_id: str):
  """The set someone's boxes go to when they don't name one: alice/annotations, seen by everyone. Made the first time."""
  base = own_set_name(viewer.user_info.get('user_name'), viewer.user_id)
  for attempt in range(1, 100):
    name = base if attempt == 1 else f"{base}-{attempt}"
    row = annotation_catalog.set_named(name, scope_of_sets(project_id))
    if row is None:
      try:
        return annotation_catalog.set_by_id(save_new_set(viewer, project_id, name))
      except IntegrityError:
        # made meanwhile, e.g. by their other tab
        db_session.rollback()
        row = annotation_catalog.set_named(name, scope_of_sets(project_id))
    # as they left it: restricted or not. Not one they archived, nor one that isn't seen from here
    if row is not None and row['created_by_id'] == viewer.user_id and row['archived_at'] is None and sees(row, project_id, viewer.user_id):
      return row
  raise AnnotationError("Pick a set to add it to: `set`", reason='set_required')


@app.route("/api/v1/annotation-sets/<ref:set_id>", methods=['GET'])
@app.route("/api/v1/annotation-sets/<ref:set_id>/", methods=['GET'])
@resolves(AnnotationSet, 'set_id')
def get_one_annotation_set(set_id):
  """The Set, with `annotators`: [{user, count}], who made its annotations, the most first (e.g. before restricting who sees it)"""
  viewer = Viewer()
  try:
    project_id = looked_from()
  except CollectionError as e:
    return error_response(e)
  annotation_set, project_id, error = get_annotation_set(set_id, viewer, project_id)
  if error:
    return error
  return jsonify({**viewer.set(annotation_set, project_id),
                  "annotators": [{"user": user_of(row), "count": int(row['count'])} for row in annotation_catalog.annotators(set_id, shown_scope(annotation_set, project_id, viewer))]})


def shown_scope(annotation_set, project_id: str, viewer: Viewer):
  """The projects whose inputs we count a set's annotations on: all of them (None) for who writes in it, else only those looked from"""
  return None if viewer.can_edit(annotation_set) else readable_scope(project_id)


@app.route("/api/v1/annotation-sets/<ref:set_id>", methods=['PATCH', 'POST'])
@app.route("/api/v1/annotation-sets/<ref:set_id>/", methods=['PATCH', 'POST'])
@login_required
@resolves(AnnotationSet, 'set_id')
def edit_annotation_set(set_id):
  """
  {name?, description?, color?, archived?, visibility?, editors?, project?} => the Set. By its creator, or a server admin.
  `name`: the one it had still leads to it. `visibility`: who sees it (`project`: the one looked from and those under it).
  `editors`: who writes annotations in it, its `creator` or `everyone` who sees it. The set itself stays its creator's.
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
  annotation_set, project_id, error = get_annotation_set(set_id, viewer, project_id)
  if error:
    return error
  if not viewer.can_edit(annotation_set):
    return not_yours(annotation_set)
  if not can_share(annotation_set, viewer.user_id, viewer.is_admin):
    return jsonify({"error": f"Only {creator(annotation_set)}, who made {annotation_set['name']}, renames, describes, colors, shares or archives it. You can edit its annotations.", "reason": "not_the_owner"}), 403
  fields: Dict[str, Any] = {}
  try:
    if 'name' in body:
      name = normalize_set_name(body['name'])
      if name != annotation_set['name']:
        fields['name'] = name
    if 'description' in body:
      fields['description'] = clean_text(body['description'], MAX_DESCRIPTION, 'description')
    if 'color' in body:
      fields['color'] = clean_color(body['color'])
    if 'archived' in body:
      fields['archived'] = clean_flag(body['archived'], 'archived')
    refuse_renamed(body)
    if 'visibility' in body and clean_visibility(body['visibility']) != annotation_set['visibility']:
      fields['visibility'] = body['visibility']
      fields['project_id'] = project_id if body['visibility'] == 'project' else None
    if 'editors' in body and clean_editors(body['editors']) != annotation_set['editors']:
      fields['editors'] = body['editors']
  except CollectionError as e:
    return error_response(e)
  if fields.get('visibility') == 'personal' and not is_owner(annotation_set, viewer.user_id):
    return jsonify({"error": f"Only {creator(annotation_set)}, who created this set, makes it personal: nobody else would see it.", "reason": "not_the_owner"}), 403
  if fields.get('visibility', annotation_set['visibility']) == 'personal' and 'everyone' in (annotation_set['editors'], fields.get('editors')):
    # others don't see it: sharing it again asks again
    fields['editors'] = 'creator'
  name = fields.get('name', annotation_set['name'])
  if 'name' in fields and is_taken(taken := annotation_catalog.set_named(name, annotation_set['scope'], except_id=set_id), name, viewer):
    return name_taken_response(name, taken, viewer, project_id)
  if fields.get('name', annotation_set['name']) != annotation_set['name'] and (alike := annotation_catalog.set_with_case(name, annotation_set['scope'], except_id=set_id)) is not None:
    return name_taken_response(name, alike, viewer, project_id)
  try:
    annotation_catalog.update_set(set_id, fields, scope=annotation_set['scope'])
    before = {k: annotation_set.get('archived_at') is not None if k == 'archived' else annotation_set.get(k) for k in fields}
    if changes := capped(diff(before, fields)):
      audit('annotation_set.update', 'annotation_set', set_id, name, project_id=annotation_set['project_id'] or project_id, changes=changes)
    db_session.commit()
  except IntegrityError:
    db_session.rollback()
    return name_taken_response(name, annotation_catalog.set_named(name, annotation_set['scope'], except_id=set_id), viewer, project_id)
  if 'visibility' in fields or 'archived' in fields:
    # who sees its annotations changed: the Inputs page's counts by set
    catalog.annotations_changed()
  return jsonify(viewer.set(annotation_catalog.set_by_id(set_id), project_id))


@app.route("/api/v1/annotation-sets/<ref:set_id>/labels", methods=['GET'])
@resolves(AnnotationSet, 'set_id')
def annotation_set_labels(set_id):
  """
  {labels: [{label, count}]}: the set's labels containing ?q= (those starting with it first), the most used first. On all inputs for who writes in the
  set, else only on the project's
  """
  viewer = Viewer()
  try:
    project_id = looked_from()
    limit = int(request.args.get('limit') or DEFAULT_LABELS)
  except CollectionError as e:
    return error_response(e)
  except ValueError:
    return error_response(AnnotationError("`limit` must be a number"))
  annotation_set, project_id, error = get_annotation_set(set_id, viewer, project_id)
  if error:
    return error
  labels = annotation_catalog.labels_of_set(set_id, clean_label_query(request.args.get('q')), max(1, min(limit, MAX_LABELS_LISTED)), scope=shown_scope(annotation_set, project_id, viewer))
  return jsonify({"labels": labels})


# Annotations of an input

def region_to_edit(annotation: dict, sent) -> dict:
  """
  The annotation's region, for an edit of it. Its size stays the one it was drawn on, except on a video whose size was recorded sideways
  (size_for): when `sent` says the input's size as it is now, the saved one with its width and height swapped, it's this one.
  """
  region = annotation['region']
  saved = (region.get('image_width'), region.get('image_height'))
  if not isinstance(sent, dict) or None in saved or (sent.get('image_width'), sent.get('image_height')) != saved[::-1]:
    return region
  turned = {**region, 'image_width': saved[1], 'image_height': saved[0]}
  return turned if size_for(annotation['input_id'], turned) == saved[::-1] else region


@app.route("/api/v1/inputs/<ref:input_id>/annotations", methods=['GET'])
@app.route("/api/v1/inputs/<ref:input_id>/annotations/", methods=['GET'])
@resolves(TestInput, 'input_id')
def input_annotations(input_id):
  """
  {annotations: [Annotation], sets: [Set], image_width, image_height}: the input's annotations (not deleted) in the sets seen from the
  project (?sets=: only those). `sets`: those with annotations of the input, archived ones too, each with `count`, its annotations
  of the input. `image_width`, `image_height`: the input's size, when the server knows it (boxes are in its pixels).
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
  sets = annotation_catalog.sets_on_input(input_id, prefixes(project_id), viewer.user_id)
  width, height = known_image_size(input_id)
  if not sets and not viewer.user_id:
    # nothing to show, nor anyone to draw: the input's file isn't read for its size
    return jsonify({"annotations": [], "sets": [], "image_width": width, "image_height": height})
  wanted = None if only is None else {id_of(AnnotationSet, ref) for ref in only}
  editable = {s['id']: viewer.can_edit(s) for s in sets}
  found = annotation_catalog.annotations_of_input(input_id, [set_id for set_id in editable if wanted is None or set_id in wanted])
  if width is None and (row := catalog.input_by_id(input_id)) is not None and (size := probe_image_size(row)) is not None:
    # inputs decoded before sizes were recorded: their header says it (failures are remembered: probe_image_size)
    record_image_size(input_id, size)
    width, height = size
  return jsonify({
    "annotations": [serialize_annotation(f, editable[f['set_id']]) for f in found],
    "sets": [viewer.set(s, project_id, s['count']) for s in sets],
    "image_width": width, "image_height": height,
  })


def asked_input_ids(names, project_id: str, scope, viewer: Viewer):
  """
  The ids of the inputs that these (database, path) name, however each run split the file's path. Those the project sees, and for who
  sends its results or registers its inputs, those it never ran on too: either would make it see them. Not files of a repository:
  the ones the project never ran on are likely another repository's.
  """
  relative = [name for name in names if is_relative(name[0])]
  others = [name for name in names if not is_relative(name[0])]
  found = annotation_catalog.inputs_named(relative, [scope_of(project_id, '.')]) if relative else []
  files = annotation_catalog.inputs_named(list(dict.fromkeys(same for name in others for same in names_of_file(*name))), [scope_of(project_id, '/')]) if others else []
  if can('runs.ingest', project_id) or can('collections.write', project_id):
    return [*files, *annotation_catalog.inputs_seen(found, scope, prefixes(project_id), viewer.user_id)]
  return annotation_catalog.inputs_seen([*files, *found], scope, prefixes(project_id), viewer.user_id)


@app.route("/api/v1/annotations/find", methods=['POST'])
@app.route("/api/v1/annotations/find/", methods=['POST'])
@reads_only
def find_annotations():
  """
  {project, sets?, labels?, inputs?, after?, limit?} => {annotations: [Annotation], sets: [Set], inputs: [{id, database, path, metadata}], missing, renamed, at, next}
  The annotations seen from the project, by input. It only reads: a POST because `inputs` can be long. As open as an input's annotations (GET).
  `sets`: names (also those that sets had before they were renamed), public ids, or patterns like `noise/*`, by default all but the archived. With a date, `labels/cars@2027-09-01`,
  their annotations as they were then (annotations.name_and_date). `labels`: the annotations with one of them. `inputs`:
  [{database, path}], as runs name them, by default all those the project sees. In the answer, `sets` and `inputs` are those of the
  page's annotations, `missing` the `sets` asked that don't exist, `renamed` {name asked: name now} of the sets asked by a name they had, `at` the server's time (UTC) of the answer, and `next` what to send as `after` for the next page.
  """
  try:
    found, error = annotations_found(json_body())
  except CollectionError as e:
    return error_response(e)
  return error if error else jsonify(found)


def in_process_finder(project_id: str):
  """
  For qaboard.run_annotations.asking_annotations_with, when the server lists a batch's runs itself (api/tuning.py): answers what
  qaboard.annotations.find() asks, as the current user, instead of a request to our own API.
  From `project_id`, the project whose batches are listed, whatever its qaboard.yaml says
  """
  def ask(body: dict) -> dict:
    from qaboard.input_collections import CollectionError as ClientError
    try:
      found, error = annotations_found({**body, 'project': project_id})
    except CollectionError as e:
      raise ClientError(str(e))
    if error:
      response, status = error
      raise ClientError((response.get_json(silent=True) or {}).get('error') or f"HTTP {status}", status=status)
    return found
  return ask


def annotations_found(body: dict):
  """What find_annotations answers, as (body, None), or (None, an error response)"""
  project_id = clean_project(body.get('project'))
  names = clean_strings(body.get('sets'), 'sets', MAX_SETS_ASKED)
  labels = clean_strings(body.get('labels'), 'labels', MAX_LABELS_ASKED)
  asked = clean_asked_inputs(body.get('inputs'))
  after = clean_ref(body['after'], 'after') if body.get('after') is not None else None
  limit = body.get('limit', MAX_ANNOTATIONS_FOUND)
  if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_ANNOTATIONS_FOUND:
    raise AnnotationError(f"`limit` must be between 1 and {MAX_ANNOTATIONS_FOUND:,}")
  personal_sets = body.get('personal_sets', 'all')
  if personal_sets not in ('all', 'named'):
    raise AnnotationError("`personal_sets` is all or named")
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return None, forbidden
  viewer, scope, at = Viewer(), readable_scope(project_id), annotation_catalog.utcnow()
  input_ids = None if asked is None else asked_input_ids(asked, project_id, scope, viewer)
  bare_names = [(name, *name_and_date(name, at)) for name in names or []]
  dated = any(date is not None for _, _, date in bare_names)
  known = {} if input_ids is None else {row['id']: row for row in annotation_catalog.sets_on_inputs(input_ids, prefixes(project_id), viewer.user_id, emptied=dated)}
  if input_ids is None or names is not None:
    # a set the project lists exists, even without annotations on these inputs
    known.update((row['id'], row) for row in annotation_catalog.sets_of(prefixes(project_id), scope, viewer.user_id, archived=True, emptied=dated))
  old_names = annotation_catalog.names_of_before([name for _, name, _ in bare_names], scope_of_sets(project_id))
  names_ever = annotation_catalog.names_ever(list(known), [name for _, name, _ in bare_names], scope_of_sets(project_id)) if dated else []
  chosen, missing = choose_sets(list(known.values()), names, personal_sets, old_names, names_ever, at)
  # an empty list of labels asks for none
  found = [] if labels == [] else annotation_catalog.find_annotations(
    [row['id'] for row in chosen], scope, prefixes(project_id), viewer.user_id, input_ids=input_ids, labels=labels,
    after=None if after is None else id_of(Annotation, after) or MISSING, limit=limit + 1,
    **({"at": dates} if (dates := {row['id']: row['at'] for row in chosen if row.get('at') is not None}) else {}))
  if found is None:
    return None, (jsonify({"error": "`after` must be the `next` of the page before, for the same request: start again from the first page.", "reason": "invalid_after"}), 400)
  page = found[:limit]
  editable, on_page = {row['id']: viewer.can_edit(row) for row in chosen}, {f['set_id'] for f in page}
  return {
    "annotations": [serialize_annotation(f, editable[f['set_id']]) for f in page],
    "sets": [viewer.set(row, project_id) for row in chosen if row['id'] in on_page],
    "inputs": list({f['input_id']: {"id": f['input_id'], "public_id": f['input_public_id'], "database": f['input_database'], "path": f['input_path'],
                                    "metadata": f['input_metadata']} for f in page}.values()),
    "missing": missing,
    "renamed": {asked: known[old_names[name]]['name'] for asked, name, _ in bare_names if asked not in missing and old_names.get(name) in known},
    "at": iso(at),
    "next": (page[-1]['public_id'] or page[-1]['id']) if len(found) > limit else None,
  }, None


def set_to_import_in(body: dict, viewer: Viewer, project_id: str):
  """(set, whether it was made, None) or (None, False, an error response): the set the request names (`set`), made if there's none"""
  name = normalize_set_name(body.get('set'))
  annotation_set, made = annotation_catalog.set_named(name, scope_of_sets(project_id)) or set_with_id(name), False
  description, color = clean_text(body.get('description'), MAX_DESCRIPTION, 'description'), clean_color(body.get('color'))
  visibility, editors = who_asks(body)
  if annotation_set is None and (alike := annotation_catalog.set_with_case(name, scope_of_sets(project_id))) is not None:
    return None, False, name_taken_response(name, alike, viewer, project_id)
  if annotation_set is None:
    try:
      annotation_set, made = annotation_catalog.set_by_id(save_new_set(viewer, project_id, name, description, visibility, editors, color)), True
    except IntegrityError:
      # made meanwhile, e.g. by another import
      db_session.rollback()
      annotation_set = annotation_catalog.set_named(name, scope_of_sets(project_id))
  if annotation_set is not None:
    # one import at a time. As it is once the others are done: someone could have archived it meanwhile
    annotation_catalog.lock_set(annotation_set['id'])
    annotation_set = annotation_catalog.set_by_id(annotation_set['id'])
  if annotation_set is None or not sees(annotation_set, project_id, viewer.user_id) or not is_known(annotation_set, project_id, viewer):
    return None, False, name_taken_response(name, annotation_set, viewer, project_id)
  if not viewer.can_edit(annotation_set):
    return None, False, not_yours(annotation_set)
  if annotation_set.get('archived_at') is not None:
    return None, False, archived_error(annotation_set)
  return annotation_set, made, None


def set_with_id(ref: str) -> Optional[dict]:
  """The set with this public id. Names come first: some look like one"""
  set_id = id_of(AnnotationSet, ref) if is_public_id(ref) else None
  return None if set_id is None or set_id == MISSING else annotation_catalog.set_by_id(set_id)


@app.route("/api/v1/annotations/import", methods=['POST'])
@app.route("/api/v1/annotations/import/", methods=['POST'])
@login_required
def import_annotations():
  """
  {project, set, inputs: [{input, annotations: [{id?, region, labels?, description?, color?, attributes?}]}], method?,
  description?, color?, visibility?, editors?} => {set, created, added, updated, deleted, unchanged, kept, kept_annotations, refused}
  `set`: its name, one it had, or its public id. Made if there's none, with this description, color, visibility and editors: those of an existing set don't change.
  `input`: an id (POST /inputs registers files, and answers their ids). Each comes with all its annotations: those that earlier imports made
  and that aren't there anymore are deleted. `id`: what the file or tool calls the annotation, unique for its input. It can give new ones at each export:
  an annotation that says the same is the same (annotation_imports.pair).
  What people drew, changed or deleted stays as it is: `kept`, how many, and `kept_annotations`, the first 100: [{input, id, annotation: its public id}]. `refused`: [{input, id, index, error}], those that aren't valid; the others are saved.
  """
  viewer = Viewer()
  if not viewer.user_id:
    return sign_in_error()
  if error := token_scope_error():
    return error
  try:
    body = json_body()
    project_id = clean_project(body.get('project'))
    if forbidden := require_project_access(None, project_id, 'project.read'):
      return forbidden
    if not catalog.project_exists(project_id):
      return jsonify({"error": f"The project {project_id} doesn't exist.", "reason": "project_not_found"}), 404
    asked, method = clean_import(body)
    ids = ids_of(TestInput, [of_input.input_ref for of_input in asked])
    seen = set(annotation_catalog.inputs_seen([i for i in ids.values() if i is not None], readable_scope(project_id), prefixes(project_id), viewer.user_id))
    if unseen := [of_input.input_ref for of_input in asked if ids.get(of_input.input_ref) not in seen]:
      return jsonify({"error": f"{project_id} doesn't have these inputs: {', '.join(map(str, unseen[:5]))}{'...' if len(unseen) > 5 else ''}. Register them first: POST /inputs, or qaboard.inputs.add().",
                      "reason": "input_not_found", "inputs": unseen[:100]}), 404
    by_id = {ids[of_input.input_ref]: of_input for of_input in asked}
    if len(by_id) < len(asked):
      raise AnnotationError("An input is there twice: send all its annotations together", reason='invalid_inputs')
    # before the locks: reading a video's size again ends the transaction (size_for)
    fit_inputs(by_id)
    if not any(of_input.annotations for of_input in asked) and any(of_input.refused for of_input in asked) and annotation_catalog.set_named(normalize_set_name(body.get('set')), scope_of_sets(project_id)) is None:
      # not an empty set for a file that's all wrong
      return jsonify({"set": None, "created": False, "added": 0, "updated": 0, "deleted": 0, "unchanged": 0, "kept": 0, "kept_annotations": [], "refused": all_refused(asked)})
    annotation_set, created, error = set_to_import_in(body, viewer, project_id)
  except CollectionError as e:
    return error_response(e)
  if error:
    # the set was locked
    db_session.rollback()
    return error
  set_id = annotation_set['id']
  plan = plan_import(by_id, annotation_catalog.imported_annotations(set_id, list(by_id)))
  if grows := {input_id: n for input_id, n in plan.grows().items() if n > 0}:
    counts = annotation_catalog.live_counts(set_id, list(grows))
    if full := [by_id[input_id].input_ref for input_id, n in grows.items() if counts.get(input_id, 0) + n > MAX_ANNOTATIONS]:
      db_session.rollback()
      return jsonify({"error": f"An input has at most {MAX_ANNOTATIONS:,} annotations per set: too many for {', '.join(map(str, full[:5]))}. Nothing was imported.", "reason": "too_many_annotations"}), 413
  try:
    annotation_catalog.renumber_imported(plan.new_ids)
    annotation_catalog.add_imported(set_id, plan.add, method, viewer.user_id)
    annotation_catalog.change_imported('update', plan.update, method, viewer.user_id)
    annotation_catalog.change_imported('restore', plan.restore, method, viewer.user_id)
    annotation_catalog.change_imported('delete', [(annotation, {}) for annotation in plan.delete], method, viewer.user_id)
    annotation_catalog.follow_source([annotation['id'] for annotation in plan.follow])
    done = {"added": len(plan.add) + len(plan.restore), "updated": len(plan.update), "deleted": len(plan.delete)}
    if any(done.values()):
      audit('annotation_set.import', 'annotation_set', set_id, annotation_set['name'], project_id=annotation_set['project_id'] or project_id,
            meta={**done, "kept": len(plan.kept), "inputs": len(asked), "method": method})
    db_session.commit()
  except IntegrityError:
    # an input was deleted meanwhile
    db_session.rollback()
    return jsonify({"error": "The project's inputs changed meanwhile: nothing was imported. Try again.", "reason": "conflict"}), 409
  if any(done.values()):
    catalog.annotations_changed()
  return jsonify({"set": viewer.set(annotation_set, project_id), "created": created, **done, "unchanged": plan.unchanged, "kept": len(plan.kept),
                  "kept_annotations": [{"input": by_id[a['input_id']].input_ref, "id": None if a['external_id'].startswith(AUTO) else a['external_id'], "annotation": a['public_id'] or a['id']}
                                       for a in plan.kept[:MAX_KEPT_LISTED]],
                  "refused": all_refused(asked)})


def all_refused(asked) -> list:
  return [refused for of_input in asked for refused in of_input.refused]


def fit_inputs(by_id: dict):
  """The regions checked against their input's size, and with it, like those people draw (with_input_size): what goes out of it is refused"""
  sizes = {row['id']: (row['image_width'], row['image_height']) for row in catalog.image_sizes_of(list(by_id))}
  for input_id, of_input in by_id.items():
    known, checked = sizes.get(input_id, (None, None)), False
    for external_id, values in list(of_input.annotations.items()):
      try:
        values['region'] = with_input_size(values['region'], *known)
      except AnnotationError as e:
        if not checked:
          # once per input: a video's size may have been recorded sideways
          known, checked = size_for(input_id, values['region'], known), True
          try:
            values['region'] = with_input_size(values['region'], *known)
            continue
          except AnnotationError:
            pass
        of_input.refuse_annotation(external_id, str(e))


@app.route("/api/v1/inputs/annotated", methods=['GET'])
@app.route("/api/v1/inputs/annotated/", methods=['GET'])
def inputs_with_annotations():
  """
  {inputs: [public id]}: the project's inputs with annotations the user sees, so that a page of runs only asks for those of
  the inputs that have some. `inputs` is null over MAX_ANNOTATED_INPUTS: any could have some.
  """
  try:
    project_id = clean_project(request.args.get('project'))
  except CollectionError as e:
    return error_response(e)
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  found = annotation_catalog.annotated_inputs(prefixes(project_id), readable_scope(project_id), Viewer().user_id, limit=MAX_ANNOTATED_INPUTS + 1)
  return jsonify({"inputs": found if len(found) <= MAX_ANNOTATED_INPUTS else None})


def set_to_draw_in(value, project_id: Optional[str]):
  """The id of the set, from its name or an id"""
  if isinstance(value, str) and project_id and (named := annotation_catalog.set_named(clean_path(value), scope_of_sets(project_id))) is not None:
    return named['id']
  try:
    return clean_ref(value, 'set')
  except AnnotationError:
    if not isinstance(value, str):
      raise
    raise AnnotationError("`set` is the id of a set, or its name with the `project` it's seen from: there's none with this one", reason='annotation_set_not_found', status=404)


@app.route("/api/v1/inputs/<ref:input_id>/annotations", methods=['POST'])
@app.route("/api/v1/inputs/<ref:input_id>/annotations/", methods=['POST'])
@login_required
@resolves(TestInput, 'input_id')
def create_annotation(input_id):
  """
  {set?, region: {x, y, w, h, image_width?, image_height?}, labels?, description?, color?, attributes?, method?, project?} => the
  Annotation, 201. `set`: its id, or its name (`project` is then required). In the input's pixels; inside the image
  when its size is known (sent, or recorded by the server: then they must be the same).
  Of a sound or a video, `region` can be {type: 'interval', start, end} in seconds, with a box or not (annotations.clean_region).
  Without `set` (`project` is then required), it goes to the user's own set (own_set), made if it's their first box.
  """
  viewer = Viewer()
  if not viewer.user_id:
    return sign_in_error()
  if error := token_scope_error():
    return error
  try:
    body = json_body()
    project_id = looked_from(body)
    set_ref = None if body.get('set') is None else set_to_draw_in(body['set'], project_id)
  except CollectionError as e:
    return error_response(e)
  annotation_set = None
  if set_ref is not None:
    set_id = id_of(AnnotationSet, set_ref)
    annotation_set, project_id, error = get_annotation_set(MISSING if set_id is None else set_id, viewer, project_id)
    if error:
      return error
    if not viewer.can_edit(annotation_set):
      return not_yours(annotation_set)
  elif not project_id:
    return error_response(AnnotationError("Say which set to add it to (`set`), or which project you're in (`project`) for a set of your own", reason='set_required'))
  elif forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  try:
    if body.get('region') is None:
      raise AnnotationError("`region` is required: annotations are the only annotations written here for now", reason='invalid_region')
    values = {'region': clean_region(body.get('region')), 'labels': [], **clean_said(body), 'method': clean_method(body.get('method'))}
  except CollectionError as e:
    return error_response(e)
  if annotation_set is not None and annotation_set.get('archived_at') is not None:
    return archived_error(annotation_set)
  if input_id == MISSING or catalog.input_by_id(input_id) is None or not input_is_visible(input_id, project_id):
    return jsonify({"error": f"No run of {project_id} used this input.", "reason": "input_not_found"}), 404
  try:
    values['region'] = with_input_size(values['region'], *size_for(input_id, values['region']))
    annotation_set = annotation_set or own_set(viewer, project_id)
  except CollectionError as e:
    return error_response(e)
  if annotation_catalog.count_live(annotation_set['id'], input_id) >= MAX_ANNOTATIONS:
    return jsonify({"error": f"An input has at most {MAX_ANNOTATIONS:,} annotations per set.", "reason": "too_many_annotations"}), 413
  annotation_id = annotation_catalog.create_annotation(annotation_set['id'], input_id, values, viewer.user_id)
  audit('annotation.create', 'annotation', annotation_id, annotation_set['name'], project_id=annotation_set['project_id'] or project_id,
        meta=capped({"annotation_set_id": annotation_set['id'], "input_id": input_id, "region": values['region'], "labels": values['labels'], "method": values['method']}))
  db_session.commit()
  catalog.annotations_changed()
  return jsonify(serialize_annotation(annotation_catalog.annotation_by_id(annotation_id), True)), 201


# One annotation

def get_annotation(annotation_id: int, viewer: Viewer, project_id: Optional[str] = None, for_update: bool = False):
  """(annotation, set, None) or (None, None, an error response): an annotation the user sees, from `project_id`"""
  annotation = annotation_catalog.annotation_by_id(annotation_id, for_update=for_update) if annotation_id != MISSING else None
  if annotation is None:
    return None, None, annotation_not_found(project_id)
  annotation_set, seen_from, error = get_annotation_set(annotation['set_id'], viewer, project_id, of_an_input=True)
  if error:
    status = error[1] if isinstance(error, tuple) else 404
    return None, None, (annotation_not_found(project_id) if status == 404 else error)
  if not input_is_visible(annotation['input_id'], seen_from):
    return None, None, annotation_not_found(project_id)
  return annotation, annotation_set, None


def editable_annotation(annotation_id: int, viewer: Viewer, project_id: Optional[str]):
  """(annotation locked, set, None) or (None, None, an error response): an annotation the user changes"""
  if not viewer.user_id:
    return None, None, sign_in_error()
  if error := token_scope_error():
    return None, None, error
  annotation, annotation_set, error = get_annotation(annotation_id, viewer, project_id, for_update=True)
  if error:
    return None, None, error
  if not viewer.can_edit(annotation_set):
    return None, None, not_yours(annotation_set)
  return annotation, annotation_set, None


@app.route("/api/v1/annotations/<ref:annotation_id>", methods=['PATCH', 'POST'])
@app.route("/api/v1/annotations/<ref:annotation_id>/", methods=['PATCH', 'POST'])
@login_required
@resolves(Annotation, 'annotation_id')
def edit_annotation(annotation_id):
  """
  {version, region?: {x?, y?, w?, h?, start?, end?}, labels?, description?, color?, attributes?, project?} => the Annotation. `version`: the one the change starts from,
  else 409 `stale_version` with the current `annotation`. A moved box is checked like a new one: in the input's pixels,
  inside its size (as drawn, and as the server recorded it). `region` can say the size, `image_width` and `image_height`: it's only
  used when it's the input's and the box was saved with width and height swapped (region_to_edit). An interval's x, y, w, h all null take its box off.
  What isn't sent stays as it is.
  """
  viewer = Viewer()
  try:
    body = json_body()
    project_id = looked_from(body)
  except CollectionError as e:
    return error_response(e)
  # who can't write in it is refused before being told what's wrong with the request
  annotation, annotation_set, error = editable_annotation(annotation_id, viewer, project_id)
  if error:
    return error
  try:
    version = clean_version(body.get('version'))
  except CollectionError as e:
    return error_response(e)
  if annotation.get('deleted_at') is not None:
    return jsonify({"error": "This annotation was deleted: restore it first.", "reason": "deleted"}), 409
  if annotation['version'] != version:
    return jsonify(stale_error(annotation, True)), 409
  values: Dict[str, Any] = {}
  try:
    if body.get('region') is not None:
      if annotation.get('region') is None:
        raise AnnotationError("This annotation is about the whole input: it has no region to move", reason='invalid_region')
      # like when it was drawn: in the input's pixels, as the server recorded its size (a box drawn on another
      # size, or without one, is checked against it), and inside the size it was drawn on
      region = clean_region(body['region'], region_to_edit(annotation, body['region']))
      # new times leave its box where it is: nothing to check
      moved = any(key in body['region'] for key in REGION_COORDINATES)
      values['region'] = with_input_size(region, *size_for(annotation['input_id'], region)) if moved else region
    values.update(clean_said(body))
  except CollectionError as e:
    return error_response(e)
  before = snapshot(annotation)
  values = {k: v for k, v in values.items() if before.get(k) != v}
  if values:
    try:
      annotation_catalog.change_annotation(annotation, 'update', values, viewer.user_id)
    except LookupError:
      # recording the input's size (size_for) ended the transaction, and its lock: someone changed the annotation since
      return jsonify(stale_error(annotation_catalog.annotation_by_id(annotation_id), True)), 409
    audit('annotation.update', 'annotation', annotation_id, annotation_set['name'], project_id=annotation_set['project_id'] or project_id,
          changes=capped(diff({k: before[k] for k in values}, values)),
          meta={"annotation_set_id": annotation_set['id'], "input_id": annotation['input_id'], "version": annotation['version'] + 1})
    db_session.commit()
    if 'labels' in values:
      catalog.annotations_changed()
  return jsonify(serialize_annotation(annotation_catalog.annotation_by_id(annotation_id), True))


@app.route("/api/v1/annotations/<ref:annotation_id>", methods=['DELETE'])
@app.route("/api/v1/annotations/<ref:annotation_id>/", methods=['DELETE'])
@login_required
@resolves(Annotation, 'annotation_id')
def delete_annotation(annotation_id):
  """?version=&project= (or {version, project}): hides it, with its history. POST /annotations/<id>/restore undoes it. => the Annotation"""
  viewer = Viewer()
  try:
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    project_id = looked_from(body)
  except CollectionError as e:
    return error_response(e)
  annotation, annotation_set, error = editable_annotation(annotation_id, viewer, project_id)
  if error:
    return error
  try:
    version = clean_version(request.args.get('version') or body.get('version'))
  except CollectionError as e:
    return error_response(e)
  if annotation.get('deleted_at') is not None:
    return jsonify({"error": "This annotation is already deleted.", "reason": "already_deleted", "annotation": serialize_annotation(annotation, True)}), 409
  if annotation['version'] != version:
    return jsonify(stale_error(annotation, True)), 409
  annotation_catalog.change_annotation(annotation, 'delete', {}, viewer.user_id)
  audit('annotation.delete', 'annotation', annotation_id, annotation_set['name'], project_id=annotation_set['project_id'] or project_id,
        meta=capped({"annotation_set_id": annotation_set['id'], "input_id": annotation['input_id'], "version": annotation['version'] + 1,
                     "region": annotation.get('region'), "labels": list(annotation.get('labels') or [])}))
  db_session.commit()
  catalog.annotations_changed()
  return jsonify(serialize_annotation(annotation_catalog.annotation_by_id(annotation_id), True))


@app.route("/api/v1/annotations/<ref:annotation_id>/restore", methods=['POST'])
@app.route("/api/v1/annotations/<ref:annotation_id>/restore/", methods=['POST'])
@login_required
@resolves(Annotation, 'annotation_id')
def restore_annotation(annotation_id):
  """{version?, project?}: undoes a delete. => the Annotation"""
  viewer = Viewer()
  try:
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    version = clean_version(body.get('version') or request.args.get('version'), required=False)
    project_id = looked_from(body)
  except CollectionError as e:
    return error_response(e)
  annotation, annotation_set, error = editable_annotation(annotation_id, viewer, project_id)
  if error:
    return error
  if annotation.get('deleted_at') is None:
    return jsonify({"error": "This annotation isn't deleted.", "reason": "not_deleted", "annotation": serialize_annotation(annotation, True)}), 409
  if version is not None and annotation['version'] != version:
    return jsonify(stale_error(annotation, True)), 409
  if annotation_catalog.count_live(annotation_set['id'], annotation['input_id']) >= MAX_ANNOTATIONS:
    return jsonify({"error": f"An input has at most {MAX_ANNOTATIONS:,} annotations per set.", "reason": "too_many_annotations"}), 413
  annotation_catalog.change_annotation(annotation, 'restore', {}, viewer.user_id)
  audit('annotation.restore', 'annotation', annotation_id, annotation_set['name'], project_id=annotation_set['project_id'] or project_id,
        meta={"annotation_set_id": annotation_set['id'], "input_id": annotation['input_id'], "version": annotation['version'] + 1})
  db_session.commit()
  catalog.annotations_changed()
  return jsonify(serialize_annotation(annotation_catalog.annotation_by_id(annotation_id), True))


@app.route("/api/v1/annotations/<ref:annotation_id>/history", methods=['GET'])
@resolves(Annotation, 'annotation_id')
def annotation_history(annotation_id):
  """{changes: [{version, action, changed_by, changed_at, before, after}]}, the latest first. Deleted annotations too."""
  viewer = Viewer()
  try:
    project_id = looked_from()
  except CollectionError as e:
    return error_response(e)
  annotation, annotation_set, error = get_annotation(annotation_id, viewer, project_id)
  if error:
    return error
  return jsonify({"changes": [serialize_change(row) for row in annotation_catalog.history(annotation_id)]})
