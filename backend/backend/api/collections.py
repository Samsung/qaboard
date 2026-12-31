"""
Collections: named, versioned lists of inputs of a project (docs/design/inputs-and-collections.md).
The rules are in backend/inputs/collections.py, the SQL in backend/inputs/catalog.py.

GET          /api/v1/collections?project=&archived=0     the project's and its ancestors'
POST         /api/v1/collections                          create one, with its version 1
GET          /api/v1/collections/resolve?project=&ref=    for the CLI: night/hard@2 => its inputs
GET          /api/v1/collections/name-check?project=&name=   whether a name is free (the export dialog)
GET          /api/v1/collections/<id>?version=&project=   one, with a version and the list of versions
PATCH        /api/v1/collections/<id>                     rename, describe, archive (POST works too)
GET          /api/v1/collections/<id>/inputs              a version's inputs, in their order
GET          /api/v1/collections/<id>/changed-regions     its regions whose annotation changed since they were saved
POST         /api/v1/collections/<id>/versions            save a new version
PUT, DELETE  /api/v1/collections/<id>/favorite
PUT, DELETE  /api/v1/collections/<id>/pins                {group: id | null (everyone)}
GET          /api/v1/collections/<id>/export.yaml         a batch on it, for a batch file

Reading needs project.read on the project asked about (?project=, by default the collection's): a collection is
seen from its project and its subprojects. Writing needs collections.write on the collection's project.
Personal collections (`shared` false) are seen and edited by their creator only: anyone who reads the project makes
them. Sharing one with the project (its creator only) needs collections.write; pins are for shared ones.
"""
from typing import Optional

from flask import request, jsonify, Response, g, has_request_context
from sqlalchemy.exc import IntegrityError

from backend.flask_app import app
from backend.database import db_session
from ..inputs import catalog
from ..inputs.collections import (
  CollectionError, clean_project, normalize_name, clean_text, clean_members, clean_version, clean_group_id, parse_ref, lookup_projects,
  is_visible_from, ref_of, search_tokens, clean_page, flag, serialize_collection, serialize_version, serialize_input, export_yaml, stale_error,
  is_shared, is_owner, is_visible_to, name_taken_message, region_key, annotation_id, goes_out, MAX_DESCRIPTION, MAX_NOTES,
)
from ..access import can
from ..audit import audit, capped, diff
from ..access.policy import prefixes
from .auth import login_required, require_project_access, hidden_refusal
from .inputs import error_response, current_user_info, readable_scope, shown_annotation_sets, size_for, with_annotation_counts
from ..public_ids import resolves
from ..models import Collection


def not_found(message="This collection doesn't exist.", reason='collection_not_found'):
  return jsonify({"error": message, "reason": reason}), 404


def sign_in_error():
  return jsonify({"error": "Sign in to do this: collections record who changed them.", "reason": "sign_in_required"}), 401


def can_edit(row, user_id: Optional[int], writable: Optional[bool] = None) -> bool:
  """Developers edit shared collections, their creator personal ones. `writable`: collections.write, if known"""
  if not is_shared(row):
    return is_owner(row, user_id)
  return can('collections.write', row['project_id']) if writable is None else writable


def answer(row, project_id: Optional[str], user_id: Optional[int], **extra) -> dict:
  return {
    **serialize_collection(
      row, project_id,
      favorite=row['id'] in catalog.favorite_ids(user_id, [row['id']]),
      pins=catalog.pins_of([row['id']]).get(row['id'], []),
      user_group_ids=catalog.group_ids_of(user_id),
      can_edit=can_edit(row, user_id),
      can_pin_everyone=is_shared(row) and can('project.access', row['project_id']),
      user_id=user_id,
    ),
    **extra,
  }


def viewing_project():
  """The ?project= the client looks from, checked, or None (then: the collection's own project)"""
  project_id = request.args.get('project')
  if not project_id:
    return None
  return clean_project(project_id)


def get_collection(collection_id: int, permission: Optional[str] = None, for_update: bool = False):
  """
  (collection row, the project it's seen from, None) or (None, None, an error response).
  `permission` 'collections.write': to edit it, which for a personal collection is its creator's only.
  """
  try:
    project_id = viewing_project()
  except CollectionError as e:
    return None, None, error_response(e)
  if project_id and (forbidden := require_project_access(None, project_id, 'project.read')):
    return None, None, forbidden
  row = catalog.collection_by_id(collection_id, for_update=for_update)
  if row is None or not is_visible_to(row, current_user_info()[1]):
    # someone else's personal collection: as if it didn't exist
    return None, None, not_found()
  if project_id and not is_visible_from(row['project_id'], project_id):
    # only from its project and the projects under it
    return None, None, not_found()
  project_id = project_id or row['project_id']
  # who can't see its project gets the same answer as for collections that don't exist
  if refused := hidden_refusal(project_id, not_found()):
    return None, None, refused
  if permission == 'collections.write' and not is_shared(row):
    # personal: its creator's, whatever their role
    return row, project_id, None
  if permission and (forbidden := require_project_access(None, row['project_id'], permission)):
    return None, None, forbidden
  return row, project_id, None


def version_param(row, name='version'):
  """The version asked (?version=, by default the latest): (row, None) or (None, error response)"""
  try:
    number = clean_version(request.args.get(name))
  except CollectionError as e:
    return None, error_response(e)
  version = catalog.version_of(row['id'], number or row['latest_version'])
  if version is None:
    return None, not_found(f"{row['name']} has no version {number}: its latest is {row['latest_version']}.", 'version_not_found')
  return version, None


def json_body() -> dict:
  body = request.get_json(silent=True)
  if not isinstance(body, dict):
    raise CollectionError("Expected a JSON object")
  return body


def check_inputs(project_id: str, input_ids, allowed=frozenset()):
  """The inputs must be inputs of the project's runs (or of its subprojects the user can read), or in `allowed`"""
  input_ids = list(dict.fromkeys(input_ids))
  outside = [i for i in catalog.inputs_outside(input_ids, readable_scope(project_id)) if i not in allowed]
  if outside:
    raise CollectionError(
      f"{len(outside)} input{'s are' if len(outside) > 1 else ' is'} not among the inputs of {project_id}'s runs: {', '.join(map(str, outside[:20]))}"
      + ('...' if len(outside) > 20 else ''),
      reason='unknown_inputs')


def check_regions(members, project_id: str, user_id: Optional[int], kept: Optional[dict] = None):
  """
  Members about a region of their input (crops) are in the input's pixels: when the server knows the input's size, a
  region of another size is refused (a client that sent a preview's pixels), and one without a size gets the input's.
  The box a region came from (`annotation`) must be one the user sees from the project, on that input: it is stored
  with its public id, labels, description, color, set and version as they are now: the version of the collection
  keeps them, whatever the box becomes. `kept`: {(input id, region_key): region} of the version the new one starts
  from: those members are kept as they were saved, unchecked (an input whose size changed since doesn't block new versions).
  The members, with their regions' sizes. Raises CollectionError.
  """
  from ..inputs.annotations import said_of_box
  kept = kept or {}
  added = [(index, input_id, region) for index, (input_id, region) in enumerate(members)
           if region is not None and (input_id, region_key(region)) not in kept]
  if not added and not kept:
    return members
  sizes = {row['id']: (row['image_width'], row['image_height']) for row in catalog.image_sizes_of([i for _, i, _ in added])} if added else {}
  annotations = boxes_of([ref for _, _, region in added if (ref := annotation_id(region)) is not None], project_id, user_id)
  checked = {}
  for index, input_id, region in added:
    width, height = sizes.get(input_id, (None, None))
    if width is not None and height is not None and region.get('x') is not None:
      width, height = sizes[input_id] = size_for(input_id, region, (width, height))
      sent = (region.get('image_width'), region.get('image_height'))
      if sent != (None, None) and sent != (width, height):
        raise CollectionError(f"inputs[{index}].region is in a {sent[0]}x{sent[1]} image, the input is {width}x{height}:"
                              " send regions in the input's own pixels", reason='image_size_mismatch')
      region = {**region, 'image_width': width, 'image_height': height}
      if goes_out(region, width, height):
        raise CollectionError(f"inputs[{index}].region goes out of the image ({width}x{height})", reason='invalid_region')
    if (ref := annotation_id(region)) is not None:
      annotation = annotations.get(ref)
      if annotation is None or annotation['input_id'] != input_id:
        raise CollectionError(f"inputs[{index}].region.annotation: no annotation {ref} on this input", reason='annotation_not_found')
      region = {**region, 'annotation': {**said_of_box(annotation, annotation['set']), 'set': annotation['set']['name'],
                                         **({'project': annotation['set']['project_id']} if annotation['set']['project_id'] else {})}}
    checked[index] = region
  def saved(index, input_id, region):
    if region is None:
      return None
    return checked[index] if index in checked else kept[(input_id, region_key(region))]
  return [(input_id, saved(index, input_id, region)) for index, (input_id, region) in enumerate(members)]


def boxes_of(refs, project_id: str, user_id: Optional[int]) -> dict:
  """{ref: annotation, with its `set`} of the annotations named by `refs` (integer or public ids) whose set the user sees from the project"""
  if not refs:
    return {}
  from ..inputs import annotation_catalog
  from ..inputs.annotations import sees
  sets: dict = {}
  found = {}
  for annotation in annotation_catalog.annotations_by_ref(refs):
    if annotation['set_id'] not in sets:
      annotation_set = annotation_catalog.set_by_id(annotation['set_id'])
      seen = annotation_set is not None and sees(annotation_set, project_id, user_id)
      sets[annotation['set_id']] = annotation_set if seen else None
    if annotation_set := sets[annotation['set_id']]:
      annotation = {**annotation, 'set': annotation_set}
      found[annotation['id']] = annotation
      if annotation.get('public_id'):
        found[annotation['public_id']] = annotation
  return found


def regions_as_they_are(members, kept: dict, only: Optional[set], project_id: str, user_id: Optional[int]):
  """
  (members, kept, counts): the members whose box changed since their region was saved (annotations.changes_since), with the box as it is
  now, without those whose box was deleted. `only`: the public ids of the boxes to look at, None for all. `kept` without
  them: check_regions saves what's said of these boxes now. `counts`: {moved: 1, relabeled: 2...}, of regions `kept` had.
  Two members that become the same are one.
  """
  from ..inputs.annotations import changes_since
  refs = [ref for _, region in members if (ref := annotation_id(region)) is not None]
  boxes = {ref: annotation for ref, annotation in boxes_of(refs, project_id, user_id).items() if only is None or annotation.get('public_id') in only}
  counts: dict = {}
  updated, seen, kept = [], set(), dict(kept)
  for input_id, region in members:
    annotation = boxes.get(annotation_id(region))
    if annotation is not None and annotation['input_id'] == input_id:
      saved = kept.get((input_id, region_key(region)))
      changes = changes_since(saved or region, annotation)
      if saved is not None:
        for change in changes:
          counts[change] = counts.get(change, 0) + 1
      if 'deleted' in changes:
        continue
      if changes:
        kept.pop((input_id, region_key(region)), None)
        region = {**annotation['region'], 'annotation': {'id': annotation.get('public_id') or annotation['id']}}
    if (input_id, region_key(region)) not in seen:
      seen.add((input_id, region_key(region)))
      updated.append((input_id, region))
  return updated, kept, counts


CHANGES_IN_WORDS = {'moved': 'moved', 'relabeled': 'relabeled', 'described': 'with a new description', 'deleted': 'deleted'}


def updated_notes(counts: dict) -> str:
  """The notes of a version that updates regions, when people write none: "Regions updated as their annotations are now: 2 moved, 1 deleted\""""
  return "Regions updated as their annotations are now: " + ", ".join(f"{counts[key]} {words}" for key, words in CHANGES_IN_WORDS.items() if counts.get(key))


def clean_update_regions(value) -> Optional[set]:
  """`update_regions`: true for every region (None), or the ids of the annotations to look at, a set of public ids"""
  from ..inputs.annotations import clean_refs
  from ..inputs import annotation_catalog
  if value is True:
    return None
  if not isinstance(value, list) or not value:
    raise CollectionError("`update_regions` is true, or a list of annotations' ids")
  return {annotation['public_id'] for annotation in annotation_catalog.annotations_by_ref(clean_refs(value, 'update_regions') or [])}


def kept_regions(version_id: Optional[int]) -> dict:
  """{(input id, region_key): region} of a version's crops"""
  if version_id is None:
    return {}
  return {(row['test_input_id'], region_key(row['region'])): row['region'] for row in catalog.member_regions(version_id)}


@app.route("/api/v1/collections", methods=['GET'])
@app.route("/api/v1/collections/", methods=['GET'])
def list_collections():
  """{collections}: the project's and its ancestors', by name. ?archived=1 lists the archived ones too."""
  try:
    project_id = clean_project(request.args.get('project'))
  except CollectionError as e:
    return error_response(e)
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  _, user_id = current_user_info()
  rows = catalog.collections_of(prefixes(project_id), archived=flag(request.args.get('archived'), False), user_id=user_id)
  ids = [row['id'] for row in rows]
  favorites = catalog.favorite_ids(user_id, ids)
  pins = catalog.pins_of(ids)
  regions = catalog.region_counts(ids)
  my_groups = [{"id": g['id'], "public_id": g.get('public_id'), "name": g['name']} for g in catalog.groups_of(user_id)]
  group_ids: list = [g['id'] for g in my_groups]
  projects = {row['project_id'] for row in rows} | {project_id}
  writable = {p: can('collections.write', p) for p in projects}
  owned = {p: can('project.access', p) for p in projects}
  return jsonify({
    "collections": [
      {**serialize_collection(row, project_id, row['id'] in favorites, pins.get(row['id'], []), group_ids,
                              can_edit(row, user_id, writable[row['project_id']]), is_shared(row) and owned[row['project_id']], user_id=user_id),
       **regions.get(row['id'], {})}
      for row in rows
    ],
    # for the pin menu: the groups the user can pin for (with can_edit), and pinning for everyone (the project's owners)
    "my_groups": my_groups,
    "can_pin_everyone": owned[project_id],
    # whether to offer showing the archived ones
    "archived_count": catalog.archived_count(prefixes(project_id), user_id=user_id),
    # anyone signed in makes personal collections; developers share them with the project
    "can_create": bool(user_id),
    "can_share": writable[project_id],
  })


@app.route("/api/v1/collections", methods=['POST'])
@app.route("/api/v1/collections/", methods=['POST'])
@login_required
def create_collection():
  """
  {project, name, description?, inputs: [id or {input, region}], notes?, shared?} => the Collection, 201. 409 if the
  name is taken. `shared` (default true): with the project, needs collections.write. false: personal, anyone who
  reads the project. A `region` ({x, y, w, h} in the input's pixels, or an interval's {type, start, end} in seconds): the member is about that region of the input.
  """
  _, user_id = current_user_info()
  if not user_id:
    return sign_in_error()
  try:
    body = json_body()
    project_id = clean_project(body.get('project'))
  except CollectionError as e:
    return error_response(e)
  shared = body.get('shared', True)
  if not isinstance(shared, bool):
    return error_response(CollectionError("`shared` must be true or false"))
  if forbidden := require_project_access(None, project_id, 'collections.write' if shared else 'project.read'):
    return forbidden
  if not catalog.project_exists(project_id):
    return jsonify({"error": f"The project {project_id} doesn't exist.", "reason": "project_not_found"}), 404
  try:
    name = normalize_name(body.get('name'))
    description = clean_text(body.get('description'), MAX_DESCRIPTION, 'description')
    notes = clean_text(body.get('notes'), MAX_NOTES, 'notes')
    members = clean_members(body.get('inputs', []))
    taken = catalog.name_taken(project_id, name)
    if taken is None:
      check_inputs(project_id, [input_id for input_id, _ in members])
      members = check_regions(members, project_id, user_id)
  except CollectionError as e:
    return error_response(e)
  if taken is not None:
    return name_taken_response(project_id, name, taken, user_id)
  try:
    collection_id = catalog.create_collection(project_id, name, description, members, notes, user_id, shared=shared)
    audit('collection.create', 'collection', collection_id, name, project_id=project_id,
          meta={"version": 1, "size": len(members), "shared": shared, **regions_meta(members)})
    db_session.commit()
  except IntegrityError:
    # saved by someone else meanwhile
    db_session.rollback()
    return name_taken_response(project_id, name, catalog.name_taken(project_id, name), user_id)
  row = catalog.collection_by_id(collection_id)
  return jsonify(answer(row, project_id, user_id)), 201


def regions_meta(members) -> dict:
  """For the audit log: how many members are regions of their input (crops), when some are"""
  regions = sum(1 for _, region in members if region is not None)
  return {"regions": regions} if regions else {}


def name_taken_response(project_id: str, name: str, taken_id: Optional[int], user_id: Optional[int]):
  """
  409: names are unique per project, personal collections included. Someone else's personal one: we don't say
  which (no id: the web app then only asks for another name).
  """
  taken = catalog.collection_by_id(taken_id) if taken_id is not None else None
  message, visible = name_taken_message(project_id, name, taken, user_id)
  return jsonify({"error": message, "reason": "name_taken", **({"id": taken_id} if visible else {})}), 409


@app.route("/api/v1/collections/name-check", methods=['GET'])
def check_collection_name():
  """
  ?project=&name= => {name, ref, available, error, reason}: whether the name is free, as the export dialog's
  "Save as a collection" asks while people type it (POST /exports/preview plans the export, and doesn't check it).
  Someone else's personal collection: taken, without saying which.
  """
  try:
    project_id = clean_project(request.args.get('project'))
    name = normalize_name(request.args.get('name'))
  except CollectionError as e:
    return error_response(e)
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  _, user_id = current_user_info()
  taken_id = catalog.name_taken(project_id, name)
  error = name_taken_message(project_id, name, catalog.collection_by_id(taken_id), user_id)[0] if taken_id is not None else None
  return jsonify({"name": name, "ref": ref_of(name, project_id, project_id), "available": taken_id is None, "error": error,
                  "reason": "name_taken" if error else None})


def resolved(ref_text, project_id, with_metadata=False):
  """
  What GET /collections/resolve answers, as (body, None), or (None, an error response). `project_id`: where the
  reference is made from, None if the reference names its project. Also used in-process (in_process_resolver).
  `with_metadata`: each input with its `metadata` (scripts ask for it, `qa batch` doesn't).
  """
  try:
    ref = parse_ref(ref_text)
    project_id = clean_project(project_id) if project_id else ref.project
    if not project_id:
      raise CollectionError("Which project? Send ?project=, or name it in the reference: group/repo:night/hard-cases", reason='invalid_project')
  except CollectionError as e:
    return None, error_response(e)
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return None, forbidden
  # another project, not an ancestor: its own readers only
  if ref.project and not is_visible_from(ref.project, project_id) and (forbidden := require_project_access(None, ref.project, 'project.read')):
    return None, forbidden
  looked_in = lookup_projects(project_id, ref)
  _, user_id = current_user_info()
  # personal collections resolve for their creator only, e.g. in their own `qa batch`
  row = catalog.find_collection(looked_in, ref.name, user_id=user_id)
  if row is None:
    return None, not_found(f"No collection named {ref.name} in {', '.join(looked_in)}.")
  number = ref.version or row['latest_version']
  version = catalog.version_of(row['id'], number)
  if version is None:
    return None, not_found(f"{ref.name} has no version {number}: its latest is {row['latest_version']}.", 'version_not_found')
  return {
    "collection": answer(row, project_id, user_id),
    "name": row['name'],
    "ref": ref_of(row['name'], row['project_id'], project_id, version['version']),
    "version": version['version'],
    "project": row['project_id'],
    "inputs": [
      {"id": r['id'], "public_id": r.get('public_id'), "database": r['database'], "path": r['path'],
       # a member about a region of its input (a crop): `qa batch` gives it to the run (RunContext.annotation)
       **({"region": r['region']} if r.get('region') is not None else {}),
       **({"metadata": r.get('metadata') or {}} if with_metadata else {})}
      for r in (catalog.member_refs(version['id'], with_metadata=True) if with_metadata else catalog.member_refs(version['id']))
    ],
  }, None


@app.route("/api/v1/collections/resolve", methods=['GET'])
def resolve_collection():
  """
  For the CLI: ?project=a/b/c&ref=night/hard@2 looks in a/b/c, then a/b, then a; `a/b:night/hard` names the project.
  {collection: Collection, name, ref, version, project, inputs: [{id, database, path}]}. Archived collections resolve.
  ?metadata=1: each input with its `metadata` ({} when it has none), for scripts (qaboard.collections.get).
  """
  body, error = resolved(request.args.get('ref'), request.args.get('project'), with_metadata=flag(request.args.get('metadata'), False))  # personal ones: their creator's
  return error if error else jsonify(body)


def in_process_resolver(project_id: str):
  """
  For qaboard.iterators.resolving_collections_with, when the server lists a batch's runs itself (api/tuning.py):
  batches' `collections` resolve here, as the current user, instead of with a request to our own API.
  References are made from `project_id`, the project whose batches are listed, whatever its qaboard.yaml says.
  """
  def resolve(ref, project=None):
    from qaboard.input_collections import CollectionError as ClientError, CollectionNotFound, from_api
    body, error = resolved(ref, project_id)
    if error:
      response, status = error
      message = (response.get_json(silent=True) or {}).get('error') or f"HTTP {status}"
      raise (CollectionNotFound if status == 404 else ClientError)(message, ref=ref, project=project_id, status=status)
    return from_api(body, ref, project_id)
  return resolve


@app.route("/api/v1/collections/<ref:collection_id>", methods=['GET'])
@app.route("/api/v1/collections/<ref:collection_id>/", methods=['GET'])
@resolves(Collection, 'collection_id')
def read_collection(collection_id):
  """The Collection, with `version` (?version=, by default the latest) and `versions`, the latest first"""
  row, project_id, error = get_collection(collection_id)
  if error:
    return error
  version, error = version_param(row)
  if error:
    return error
  _, user_id = current_user_info()
  changes = catalog.version_changes(collection_id)
  return jsonify(answer(row, project_id, user_id,
                        version=serialize_version(version, changes),
                        versions=[serialize_version(v, changes) for v in catalog.versions_of(collection_id)]))


# Edits also take POST: some proxies drop the body of other methods
@app.route("/api/v1/collections/<ref:collection_id>", methods=['PATCH', 'POST'])
@app.route("/api/v1/collections/<ref:collection_id>/", methods=['PATCH', 'POST'])
@login_required
@resolves(Collection, 'collection_id')
def edit_collection(collection_id):
  """{name?, description?, archived?, shared?}: `shared` by its creator only, and sharing needs collections.write"""
  _, user_id = current_user_info()
  if not user_id:
    return sign_in_error()
  row, project_id, error = get_collection(collection_id, 'collections.write')
  if error:
    return error
  fields = {}
  try:
    body = json_body()
    if 'name' in body:
      fields['name'] = normalize_name(body['name'])
    if 'description' in body:
      fields['description'] = clean_text(body['description'], MAX_DESCRIPTION, 'description')
    if 'archived' in body:
      if not isinstance(body['archived'], bool):
        raise CollectionError("`archived` must be true or false")
      fields['archived'] = body['archived']
    if 'shared' in body:
      if not isinstance(body['shared'], bool):
        raise CollectionError("`shared` must be true or false")
      if body['shared'] != is_shared(row):
        fields['shared'] = body['shared']
  except CollectionError as e:
    return error_response(e)
  if 'shared' in fields:
    # its creator decides who sees it: a developer can't make someone else's shared collection theirs only
    if not is_owner(row, user_id):
      return jsonify({"error": "Only who created a collection can share it, or make it personal again.", "reason": "not_the_owner"}), 403
    if forbidden := require_project_access(None, row['project_id'], 'collections.write'):
      return forbidden
  if fields.get('name') and fields['name'] != row['name'] and (taken := catalog.name_taken(row['project_id'], fields['name'], except_id=collection_id)):
    return name_taken_response(row['project_id'], fields['name'], taken, user_id)
  try:
    catalog.update_collection(collection_id, fields)
    if fields.get('shared') is False:
      # pins are for shared collections: they'd come back if it's shared again
      catalog.clear_pins(collection_id)
    before = {k: (row.get('archived_at') is not None if k == 'archived' else row.get(k)) for k in fields}
    if changes := capped(diff(before, fields)):
      audit('collection.update', 'collection', collection_id, fields.get('name') or row['name'], project_id=row['project_id'], changes=changes)
    db_session.commit()
  except IntegrityError:
    db_session.rollback()
    return jsonify({"error": f"{row['project_id']} already has a collection named {fields.get('name')}.", "reason": "name_taken"}), 409
  return jsonify(answer(catalog.collection_by_id(collection_id), project_id, user_id))


@app.route("/api/v1/collections/<ref:collection_id>/inputs", methods=['GET'])
@resolves(Collection, 'collection_id')
def collection_inputs(collection_id):
  """
  {inputs: [Input with position], total, version, limit, offset}: a version's inputs, in their order. ?q= filters by
  path. Members about a region of their input (crops) have its `region`. Inputs have `annotations` like on the Inputs page.
  """
  row, project_id, error = get_collection(collection_id)
  if error:
    return error
  version, error = version_param(row)
  if error:
    return error
  try:
    limit, offset = clean_page(request.args.get('limit'), request.args.get('offset'))
  except CollectionError as e:
    return error_response(e)
  found = catalog.members(version['id'], readable_scope(project_id), search_tokens(request.args.get('q')), limit, offset)
  # how many annotations each has, in the sets seen from the project, like on the Inputs page
  sets = shown_annotation_sets(project_id, current_user_info()[1]) or []
  inputs = with_annotation_counts([serialize_input(r, project_id) for r in found['inputs']], [s['id'] for s in sets])
  return jsonify({
    "inputs": inputs, "total": found['total'],
    # how many of its inputs have a missing file: batches on it would fail on them (first page only)
    "missing": found.get('missing'),
    "version": version['version'], "limit": limit, "offset": offset,
  })


# regions listed with what changed of them: the others are counted
MAX_CHANGED_LISTED = 200


@app.route("/api/v1/collections/<ref:collection_id>/changed-regions", methods=['GET'])
@resolves(Collection, 'collection_id')
def changed_regions(collection_id):
  """
  {total, counts: {moved, relabeled, described, deleted}, regions: [{input: {id, public_id, database, path}, region, changes, now}]}: the regions
  of a version (the latest by default) whose annotation changed since they were saved, as saved and as it is `now` ({region, labels,
  description}, null when it was deleted). The versions never change: POST /versions with `update_regions` saves a new one.
  """
  from ..inputs.annotations import changes_since, said_of_box
  row, project_id, error = get_collection(collection_id)
  if error:
    return error
  version, error = version_param(row)
  if error:
    return error
  members = [m for m in catalog.member_refs(version['id']) if annotation_id(m.get('region')) is not None]
  # like a new version: what the collection's project sees
  boxes = boxes_of([annotation_id(m['region']) for m in members], row['project_id'], current_user_info()[1])
  counts: dict = {}
  regions = []
  total = 0
  for member in members:
    annotation = boxes.get(annotation_id(member['region']))
    if annotation is None or not (changes := changes_since(member['region'], annotation)):
      continue
    total += 1
    for change in changes:
      counts[change] = counts.get(change, 0) + 1
    if len(regions) < MAX_CHANGED_LISTED:
      said = said_of_box(annotation, {})
      regions.append({
        "input": {"id": member['id'], "public_id": member.get('public_id'), "database": member['database'], "path": member['path']},
        "region": member['region'], "changes": changes,
        "now": None if 'deleted' in changes else {"region": annotation['region'], "labels": said['labels'], "description": said.get('description') or ''},
      })
  return jsonify({"version": version['version'], "total": total, "counts": counts, "regions": regions})


@app.route("/api/v1/collections/<ref:collection_id>/versions", methods=['POST'])
@app.route("/api/v1/collections/<ref:collection_id>/versions/", methods=['POST'])
@login_required
@resolves(Collection, 'collection_id')
def save_version(collection_id):
  """
  {inputs: [id or {input, region}], base_version, notes?, update_regions?} => the Collection with its new `version`, 201. 409 if
  base_version isn't the latest. Members are given in full, regions included: a member left out is removed.
  `update_regions`: the regions whose annotation changed since they were saved are saved as it is now, those whose annotation was
  deleted leave: true for all of them (`inputs` can then be left out: the latest version's), or a list of annotations' ids.
  """
  _, user_id = current_user_info()
  if not user_id:
    return sign_in_error()
  row, project_id, error = get_collection(collection_id, 'collections.write')
  if error:
    return error
  try:
    body = json_body()
    base_version = clean_version(body.get('base_version'), 'base_version')
    if base_version is None:
      raise CollectionError("`base_version` is required: the version your changes start from")
    notes = clean_text(body.get('notes'), MAX_NOTES, 'notes')
    updates = body.get('update_regions') not in (None, False)
    only = clean_update_regions(body['update_regions']) if updates else None
    members = None if updates and 'inputs' not in body else clean_members(body.get('inputs'))
    if base_version != row['latest_version']:
      return jsonify(stale_error(base_version, row['latest_version'])), 409
    # inputs already in the collection stay allowed, e.g. if their runs were deleted with their project
    latest = catalog.version_of(collection_id, row['latest_version'])
    kept = kept_regions(latest['id'] if latest else None)
    if members is None:
      members = [(m['id'], m.get('region')) for m in catalog.member_refs(latest['id'])] if latest else []
    counts: dict = {}
    if updates:
      members, kept, counts = regions_as_they_are(members, kept, only, row['project_id'], user_id)
      if 'inputs' not in body and not counts:
        raise CollectionError("No region changed since this version was saved.", reason='nothing_changed')
      notes = notes or (updated_notes(counts) if counts else notes)
    check_inputs(row['project_id'], [input_id for input_id, _ in members], allowed=catalog.member_ids(latest['id']) if latest else frozenset())
    members = check_regions(members, row['project_id'], user_id, kept=kept)
  except CollectionError as e:
    return error_response(e)
  try:
    number = catalog.add_version(collection_id, base_version, members, notes, user_id)
    audit('collection.version', 'collection', collection_id, f"{row['name']}@{number}", project_id=row['project_id'],
          meta={"version": number, "size": len(members), **regions_meta(members), **({"updated": counts} if counts else {})})
    db_session.commit()
  except catalog.StaleVersion as e:
    db_session.rollback()
    return jsonify(stale_error(base_version, e.latest_version)), 409
  except IntegrityError:
    db_session.rollback()
    latest = catalog.collection_by_id(collection_id)
    return jsonify(stale_error(base_version, latest['latest_version'] if latest else base_version + 1)), 409
  row = catalog.collection_by_id(collection_id)
  return jsonify(answer(row, project_id, user_id, version=serialize_version(catalog.version_of(collection_id, number)))), 201


@app.route("/api/v1/collections/<ref:collection_id>/favorite", methods=['PUT', 'DELETE'])
@app.route("/api/v1/collections/<ref:collection_id>/favorite/", methods=['PUT', 'DELETE'])
@login_required
@resolves(Collection, 'collection_id')
def favorite_collection(collection_id):
  """{id, favorite}: anyone who sees it adds it to their favorites"""
  _, user_id = current_user_info()
  if not user_id:
    return jsonify({"error": "Sign in to add collections to your favorites.", "reason": "sign_in_required"}), 401
  row, project_id, error = get_collection(collection_id)
  if error:
    return error
  favorite = request.method == 'PUT'
  catalog.set_favorite(user_id, collection_id, favorite)
  db_session.commit()
  return jsonify({"id": collection_id, "favorite": favorite})


def is_instance_admin() -> bool:
  actor = g.get('actor') if has_request_context() else None
  try:
    return bool(actor is not None and actor.acts_as_admin)
  except Exception:
    return False


@app.route("/api/v1/collections/<ref:collection_id>/pins", methods=['PUT', 'DELETE'])
@app.route("/api/v1/collections/<ref:collection_id>/pins/", methods=['PUT', 'DELETE'])
@login_required
@resolves(Collection, 'collection_id')
def pin_collection(collection_id):
  """
  Pins for a group ({group: id}: developers of the project who are in the group) or for everyone ({group: null}:
  owners). The group can also be in the query string (?group=12, ?group= for everyone): some proxies drop DELETE bodies.
  => the Collection
  """
  _, user_id = current_user_info()
  if not user_id:
    return sign_in_error()
  try:
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    if 'group' in body:
      group_id = clean_group_id(body['group'])
    elif 'group' in request.args:
      group_id = clean_group_id(request.args.get('group'))
    else:
      raise CollectionError("Which group? {\"group\": id}, or {\"group\": null} for everyone")
  except CollectionError as e:
    return error_response(e)
  row, project_id, error = get_collection(collection_id)
  if error:
    return error
  if not is_shared(row):
    return jsonify({"error": "This collection is personal: share it with the project to pin it.", "reason": "personal_collection"}), 400
  if group_id is None:
    if forbidden := require_project_access(None, row['project_id'], 'project.access'):
      return forbidden
  else:
    if forbidden := require_project_access(None, row['project_id'], 'collections.write'):
      return forbidden
    if not catalog.group_exists(group_id):
      return jsonify({"error": "This group doesn't exist.", "reason": "group_not_found"}), 404
    if group_id not in catalog.group_ids_of(user_id) and not is_instance_admin():
      return jsonify({"error": "You can only pin collections for your own groups.", "reason": "not_a_member"}), 403
  # audited only when it changed something: pinning twice, or unpinning what isn't, is no event
  if catalog.set_pin(collection_id, group_id, request.method == 'PUT', user_id):
    audit('collection.pin' if request.method == 'PUT' else 'collection.unpin', 'collection', collection_id, row['name'], project_id=row['project_id'], meta={"group_id": group_id})
  db_session.commit()
  return jsonify(answer(catalog.collection_by_id(collection_id), project_id, user_id))


@app.route("/api/v1/collections/<ref:collection_id>/export.yaml", methods=['GET'])
@resolves(Collection, 'collection_id')
def export_collection(collection_id):
  """qaboard.yaml for a batch on the collection: with ?version=, that version, else the latest when the batch starts"""
  row, project_id, error = get_collection(collection_id)
  if error:
    return error
  version, error = version_param(row)
  if error:
    return error
  pinned = version['version'] if request.args.get('version') not in (None, '', 'latest') else None
  text = export_yaml(row['name'], row['project_id'], project_id, pinned, int(version.get('size') or 0), row['latest_version'])
  response = Response(text, mimetype='text/yaml')
  response.headers['Cache-Control'] = 'no-store'
  return response
