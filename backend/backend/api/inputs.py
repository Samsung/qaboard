"""
The inputs of a project, that runs used or that were added before any run, for a project's Inputs tab (docs/design/inputs-and-collections.md).
The rules are in backend/inputs/collections.py, the SQL in backend/inputs/catalog.py, thumbnails in backend/thumbnails.py.

GET /api/v1/inputs?project=&q=&folder=&database=&meta=&live=1&missing=hide|show|only&unreachable=show|hide|only&recorded=<first day>..<last day>&modified=<..>&tz=&origin=runs&sort=last_run|first_run|runs|path|path_desc|name|recorded|modified|meta:<key>|meta_desc:<key>&limit=100&offset=0&facets=
                  &annotation_set=&label=&has_annotations=1     filters by annotations, e.g. boxes (docs/rfcs/input-annotations.md)
GET /api/v1/inputs?...&ask=<text>|similar=<input id>   smart search (backend/embeddings.py): the inputs that match the
                                         filters, by what they show or by how much they look like an input, the most similar
                                         first, with their `score`; `smart: {model, ranked, matches}`
GET /api/v1/inputs?...&fields=id         only the ids of every input that matches (up to MAX_INPUTS), for "Select all matching"
GET /api/v1/inputs?...&fields=regions    the regions annotated on them, in the set and with the label filtered by, as members of a collection
GET /api/v1/inputs/metadata-values?...&key=&search=   a key's values that contain the search, for a metadata facet's search
POST /api/v1/inputs {project, inputs: [{database, path, metadata?}]}   adds inputs before any run (`qa inputs add`)
GET /api/v1/inputs/by-path?project=&path=&database=   the inputs with this path: several databases can have it
GET /api/v1/inputs/<id>?project=         an input, with the project's latest runs on it, its sidecar files, its lineage
                                         (what it was made from, what was made from it), and where the viewers read it
                                         (`file_url`; a folder input's `files`)
GET /api/v1/inputs/<id>/thumbnail?project=&size=  a JPEG, 404 when no decoder reads the input, 422 when one failed on it
GET /api/v1/inputs/<id>/thumbnail?...&frame=3     of a folder input: one of the few pictures its tile goes through. Without
                                         `frame`, the picture that shows it, or several side by side. What the folder is
                                         (backend/inputs/folders.py) comes with the answer, in X-QABoard-Folder
                                         (for files the server doesn't read: the preview the project's runs sent)
PUT /api/v1/inputs/<id>/preview?project=          that preview, sent by `qa` and the SDK (backend/inputs/previews.py)
GET /api/v1/inputs/<id>/file?project=             the input's file, when browsers read its format
POST /api/v1/inputs/check-files {project, filters, after?}   whether the files of the inputs that match are still there,
                                         a chunk per request (backend/inputs/files.py)
"""
import hashlib
import json
import logging
import os
from pathlib import Path
from typing import List, Optional
from urllib.parse import quote

from flask import request, jsonify, send_file, make_response, g

from qaboard.api import dir_to_url

from backend.flask_app import app
from backend.database import db_session
from ..inputs import catalog, annotation_catalog
from ..inputs.collections import (
  CollectionError, clean_project, search_tokens, normalize_folder, clean_page, clean_sort, flag, thumbnail_size, serialize_input, thumbnail_url,
  input_file, iso, clean_new_inputs, clean_metadata_filters, clean_match, goes_out, MAX_INPUTS, MAX_RUNS,
)
from ..access import can
from ..access.policy import prefixes
from .. import locations, projects, storage
from ..audit import audit
from .. import bucket_inputs, buckets
from ..inputs import dates as input_dates, files as input_files, folders as input_folders, lineage as input_lineage, previews as input_previews
from .auth import get_current_user, require_project_access, login_required, ingest_access
from .files import readable_file, check_read_access
from ..server_timing import timed
from ..public_ids import resolves, ref_of, id_of, MISSING
from ..models import TestInput, AnnotationSet


logger = logging.getLogger(__name__)

# Formats browsers show, served as they are to the image viewer. Not SVG: it can run scripts.
BROWSER_IMAGES = {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.avif'}


def error_response(e: CollectionError):
  body = {"error": str(e)}
  if e.reason:
    body["reason"] = e.reason
  return jsonify(body), e.status


def current_user_info():
  """The user's info, and their id if they are logged in"""
  user_info = get_current_user(to_jsonify=False) or {}
  user_id = user_info.get('user_id') if user_info.get('is_authenticated') else None
  return user_info, user_id


def readable_scope(project_id: str) -> List[str]:
  """The project and its subprojects the user can read: subprojects may be more private than their parent"""
  return [p for p in catalog.scope_projects(project_id) if p == project_id or can('project.read', p)]


# The users' home folders: their inputs there are shown to them even when the server doesn't see the folder (`reach`)
HOME_FOLDERS = [p for p in os.environ.get('QABOARD_HOME_FOLDERS', '/home/{user}').split(':') if p]


def own_folders() -> List[str]:
  """The current user's home folders (QABOARD_HOME_FOLDERS, `{user}`: their user name), none when signed out"""
  user_info, user_id = current_user_info()
  user_name = user_info.get('user_name') if user_id is not None else None
  if not user_name or '/' in user_name or user_name in ('.', '..'):
    return []
  return [folder.replace('{user}', user_name).rstrip('/') for folder in HOME_FOLDERS]


def filters_from_args() -> catalog.InputFilters:
  """
  The Inputs tab's filters, from the query string: q, folder, database, live, meta, missing, unreachable, recorded, modified
  (days: input_dates.clean_days; `tz`: whose days, but for recording dates the metadata or EXIF give), and scripts' only, exclude. `unreachable`: the inputs out of the server's reach (InputFilters' `reach`): shown by default, for
  scripts that run where the files are; the web app hides them.
  """
  database = request.args.get('database') or None
  if database is not None and len(database) > 2000:
    raise CollectionError("`database` is too long")
  reach = request.args.get('unreachable') or 'show'
  if reach not in catalog.REACH_FILTERS:
    raise CollectionError(f"`unreachable` is one of: {', '.join(catalog.REACH_FILTERS)}")
  # where inputs come from: `runs`, those made from runs (exported files saved as a collection, backend/inputs/lineage.py)
  origin = request.args.get('origin') or None
  if origin is not None and origin not in input_lineage.ORIGINS:
    raise CollectionError(f"`origin` is one of: {', '.join(input_lineage.ORIGINS)}")
  with timed('folders'):
    readable, unreachable = input_files.readable_folders(), input_files.unreachable_folders()
  return catalog.InputFilters(
    tokens=search_tokens(request.args.get('q')),
    folder=normalize_folder(request.args.get('folder')),
    database=database,
    live=flag(request.args.get('live'), True),
    metadata=clean_metadata_filters(request.args.get('meta')),
    only=clean_match(request.args.get('only'), 'only'),
    exclude=clean_match(request.args.get('exclude'), 'exclude'),
    missing=clean_missing(request.args.get('missing')),
    reach=reach,
    readable=readable,
    unreachable=unreachable,
    own=own_folders(),
    origin=origin,
    dates={kind: days for kind in input_dates.KINDS if (days := input_dates.clean_days(request.args.get(kind), kind))},
    tz=input_dates.clean_timezone(request.args.get('tz')),
  )


def shown_annotation_sets(project_id: str, user_id: Optional[int], selected: Optional[int] = None) -> Optional[List[dict]]:
  """
  The sets whose annotations the Inputs page counts and filters by: those listed in the project (annotation_catalog.sets_of), not
  archived, and the set `selected` by a filter, even archived. None if `selected` isn't one the user sees from the project.
  """
  from ..inputs.annotations import sees
  sets = annotation_catalog.sets_of(prefixes(project_id), readable_scope(project_id), user_id)
  if selected is not None and selected not in {s['id'] for s in sets}:
    annotation_set = annotation_catalog.set_by_id(selected) if selected != MISSING else None
    if annotation_set is None or not sees(annotation_set, project_id, user_id):
      return None
    sets = [*sets, annotation_set]
  return sets


def with_annotation_counts(inputs: List[dict], set_ids: List[int]) -> List[dict]:
  """Adds `annotations` to each Input: how many it has in the sets, counted for the page in one query"""
  counts = annotation_catalog.annotation_counts([i['id'] for i in inputs], set_ids)
  for i in inputs:
    i['annotations'] = counts.get(i['id'], 0)
  return inputs


def with_annotation_filters(filters: catalog.InputFilters, project_id: str):
  """
  (filters with the annotations' filters of the query string, the sets shown, None), or (None, None, an error response):
  ?annotation_set= (an integer or public id), ?label=, ?has_annotations=1, on the sets the user sees.
  """
  from ..inputs.annotations import clean_ref, clean_label_filter
  try:
    set_ref = request.args.get('annotation_set')
    set_id = None
    if set_ref:
      set_id = id_of(AnnotationSet, clean_ref(set_ref, 'annotation_set'))
      set_id = MISSING if set_id is None else set_id
    label = clean_label_filter(request.args.get('label'))
    has_annotations = flag(request.args.get('has_annotations'), False)
  except CollectionError as e:
    return None, None, error_response(e)
  sets = shown_annotation_sets(project_id, current_user_info()[1], set_id)
  if sets is None:
    return None, None, (jsonify({"error": f"No set {set_ref} in {project_id}.", "reason": "annotation_set_not_found"}), 404)
  filters = filters.but(annotation_sets=[s['id'] for s in sets], annotation_set=set_id, label=label, has_annotations=has_annotations)
  return filters, sets, None


def known_image_size(input_id: int) -> tuple:
  """(width, height) of the input's image as the server recorded it, (None, None) when it doesn't know it"""
  return catalog.image_size_of(input_id)


def record_image_size(input_id: int, size, project_id: Optional[str] = None):
  """
  Records the size of the input's image (thumbnails.image_size, or a decoder's), when it changed. Not audited: what
  the file is, like the missing files' marks; no data of users changes. Best effort, in its own transaction.
  """
  try:
    if size and catalog.record_image_size(input_id, *size):
      db_session.commit()
  except Exception as e:
    db_session.rollback()
    logger.warning("could not record the size of input %s: %s", input_id, e)


def clean_missing(value) -> str:
  """`missing`: what to do with inputs whose file is missing: hide (the default), show, only"""
  value = value or 'hide'
  if value not in catalog.MISSING_FILTERS:
    raise CollectionError(f"`missing` is one of: {', '.join(catalog.MISSING_FILTERS)}")
  return value


@app.route("/api/v1/inputs", methods=['GET'])
@app.route("/api/v1/inputs/", methods=['GET'])
def list_inputs():
  """{inputs, total, databases, folders, limit, offset}, see input_catalog.list_inputs: the facets are null after the first page, unless facets=1"""
  try:
    project_id = clean_project(request.args.get('project'))
    filters = filters_from_args()
    sort = clean_sort(request.args.get('sort'))
    fields = request.args.get('fields') or None
    if fields not in (None, 'id', 'regions'):
      raise CollectionError("`fields` can only be `id` or `regions`")
    limit, offset = clean_page(request.args.get('limit'), request.args.get('offset'))
    # total, databases and folders: by default on the first page only (offset=0), null on the next ones
    # facets=folders: the folders only (the web app's tree of folders, for each folder it opens)
    # facets=metadata: all but the folders. The web app asks for the count and folders, fast, apart from the metadata
    only_folders = request.args.get('facets') == 'folders'
    only_metadata = request.args.get('facets') == 'metadata'
    with_facets = only_folders or only_metadata or flag(request.args.get('facets'), offset == 0)
    ask, similar = smart_query()
  except CollectionError as e:
    return error_response(e)
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  filters, sets, error = with_annotation_filters(filters, project_id)
  if error:
    return error
  from .. import embeddings
  if (ask or similar is not None) and not embeddings.for_project(project_id):
    return jsonify({"error": "Smart search is off for this project: its admins chose others (Admin → Settings → Smart search).",
                    "reason": "smart_search_off"}), 409
  if fields == 'regions':
    # what's annotated on every match, to save them as a collection. Smart search ranks inputs, it doesn't choose them
    return jsonify({**catalog.list_regions(readable_scope(project_id), filters, sort, cap=MAX_INPUTS), "max": MAX_INPUTS})
  # the metadata facets are those of every match: the web app asks for them apart, without ranking
  if (ask or similar is not None) and not only_metadata:
    return smart_search(project_id, filters, sets, ask, similar, limit, offset, with_facets, fields, only_folders)
  if fields == 'id':
    # Every match, not a page: as many as a collection's version can have. More: the web app asks to narrow the filters.
    found = catalog.list_input_ids(readable_scope(project_id), filters, sort, cap=MAX_INPUTS)
    return jsonify({**found, "max": MAX_INPUTS})
  # facets=folders|metadata: the counts only, the web app asks for pages apart
  found = catalog.list_inputs(readable_scope(project_id), filters, sort, limit, offset, with_facets=with_facets,
                              with_metadata=not only_folders, with_folders=not only_metadata,
                              with_page=not (only_folders or only_metadata), cached=True)
  # which batch-file filters were applied: scripts check it, servers before them ignored `only`/`exclude` (qaboard.inputs.find)
  matched = [name for name in ('only', 'exclude') if getattr(filters, name)]
  # how many annotations each input has, in the sets shown (the one filtered by, else those the user sees)
  inputs = with_annotation_counts([serialize_input(row, project_id) for row in found['inputs']], filters.counted_sets())
  return jsonify({**with_set_names(found, sets), "inputs": inputs, "limit": limit, "offset": offset, "matched": matched,
                  # the web app offers smart search where it's on: on the server, for this project (smart_search.projects)
                  "smart_search": embeddings.for_project(project_id)})


def with_set_names(found: dict, sets: List[dict]) -> dict:
  """`found` (catalog.list_inputs) with the names and public ids of the sets its annotations' facet counts, sorted by name"""
  if found.get('annotation_sets') is None:
    return found
  by_id = {s['id']: s for s in sets}
  return {**found, "annotation_sets": sorted(
    ({"id": s['id'], "public_id": by_id[s['id']].get('public_id'), "name": by_id[s['id']]['name'], "count": s['count']}
     for s in found['annotation_sets'] if s['id'] in by_id),
    key=lambda s: (s['name'] or '', s['id']))}


# smart search ranks at most this many inputs that match the filters (the latest run first): ~1 ms per 10k
MAX_SMART_CANDIDATES = 500_000


def smart_query():
  """(ask, similar): the text of a smart search, or the id of the input to find others like. Raises CollectionError."""
  from .. import embeddings
  from ..public_ids import id_of
  ask = (request.args.get('ask') or '').strip()
  similar_ref = (request.args.get('similar') or '').strip()
  if ask and similar_ref:
    raise CollectionError("Search with `ask` or `similar`, not both")
  if len(ask) > embeddings.MAX_QUERY_LENGTH:
    raise CollectionError(f"`ask` has at most {embeddings.MAX_QUERY_LENGTH} characters")
  similar = None
  if similar_ref:
    similar = id_of(TestInput, similar_ref)
    if similar is None:
      raise CollectionError("`similar` is the id of an input", status=404, reason='input_not_found')
  if (ask or similar_ref) and not embeddings.enabled():
    raise CollectionError("Smart search is off on this server: its admins haven't set an embeddings service (QABOARD_EMBEDDINGS_URL), or turned it off.",
                          status=409, reason='smart_search_off')
  return ask, similar


def smart_search(project_id: str, filters, sets: List[dict], ask: str, similar: Optional[int], limit: int, offset: int, with_facets: bool,
                 fields: Optional[str], only_folders: bool = False):
  """
  The inputs that match the filters, the most similar to `ask` (a text) or to the input `similar` first, those with an
  embedding only (the index_inputs job makes them in the background): like GET /inputs, with each input's `score`
  (cosine similarity) and `smart`: {model, ranked (inputs with an embedding), matches (inputs that match)}. `total` is
  the number ranked; the folders (facets=folders: no page) count every match.
  """
  from .. import embeddings
  scope = readable_scope(project_id)
  query = None
  try:
    if only_folders:
      # how many are ranked doesn't depend on what's asked: the text isn't embedded, nor anything ranked, twice per search
      model = embeddings.info()['model']
    elif similar is not None:
      row, _ = input_seen_from(similar, project_id, scope)
      if row is None:
        return input_not_found(project_id)
      model = embeddings.info()['model']
      query = embeddings.vector_of(model, similar)
      if query is None:
        return jsonify({"error": "This input isn't indexed for smart search yet: the server indexes inputs in the background.",
                        "reason": "not_indexed"}), 409
    else:
      with timed('embed'):
        model, query = embeddings.embed_text(ask)
  except embeddings.Unavailable as e:
    logger.warning("smart search: %s", e)
    return jsonify({"error": f"Smart search is unavailable: {e}", "reason": "smart_search_unavailable"}), 503
  with timed('candidates'):
    candidates = catalog.matching_input_ids(scope, filters, MAX_SMART_CANDIDATES)
  smart = {"model": model, "ranked": 0, "matches": len(candidates), "capped": len(candidates) >= MAX_SMART_CANDIDATES}
  if only_folders:
    with timed('rank'):
      smart["ranked"] = embeddings.count(model, candidates)
    found = catalog.list_inputs(scope, filters, with_facets=True, with_metadata=False, with_page=False, cached=True)
    return jsonify({**with_set_names(found, sets), "total": smart["ranked"], "inputs": [], "limit": limit, "offset": offset, "smart": smart})
  assert query is not None  # unless only_folders
  with timed('rank') as span:
    ids, scores, span['desc'] = embeddings.rank(model, candidates, query)
  smart["ranked"] = int(len(ids))
  if fields == 'id':
    from ..integer_ids import hidden
    kept = ids[:MAX_INPUTS]
    if hidden():
      by_id = {row['id']: row for row in catalog.inputs_by_ids(scope, kept.tolist())}
      kept = [by_id[i].get('public_id') or i for i in kept.tolist() if i in by_id]
    else:
      kept = kept.tolist()
    return jsonify({"ids": kept, "total": len(kept), "too_many": False, "max": MAX_INPUTS, "smart": smart})
  page_ids = ids[offset:offset + limit].tolist()
  score_of = dict(zip(page_ids, scores[offset:offset + limit].tolist()))
  rows = catalog.inputs_by_ids(scope, page_ids)
  facets = {"total": None, "databases": None, "folders": None, "root": None, "location": None, "here": None, "metadata": None, "dates": None,
                  "annotation_sets": None, "labels": None}
  if with_facets:
    found = catalog.list_inputs(scope, filters, with_facets=True, with_page=False, cached=True)
    facets = {key: value for key, value in with_set_names(found, sets).items() if key != 'inputs'}
  matched = [name for name in ('only', 'exclude') if getattr(filters, name)]
  inputs = with_annotation_counts([serialize_input(row, project_id) for row in rows], filters.counted_sets())
  return jsonify({
    **facets,
    # the ranked inputs, not every match: those without an embedding aren't in the list
    "total": int(len(ids)),
    "inputs": [{**i, "score": round(float(score_of[int(row['id'])]), 4)} for i, row in zip(inputs, rows)],
    "limit": limit, "offset": offset, "matched": matched, "smart": smart,
  })


@app.route("/api/v1/inputs/metadata-values", methods=['GET'])
def list_metadata_values():
  """
  {key, count, distinct, type, values: [{value, count}]}: the values of the metadata key `key` that have the words of
  `search`, like the filter {key: {text: search}},
  the 20 most common, with the same filters as GET /inputs (but the key's own), for a facet with more values than listed
  """
  try:
    project_id = clean_project(request.args.get('project'))
    filters = filters_from_args()
    key = request.args.get('key') or ''
    search = (request.args.get('search') or '').strip()
    if not key or len(key) > 200 or len(search) > 200:
      raise CollectionError("`key` (1-200 characters) is required, `search` has at most 200")
  except CollectionError as e:
    return error_response(e)
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  filters, _, error = with_annotation_filters(filters, project_id)
  if error:
    return error
  return jsonify(catalog.metadata_values(readable_scope(project_id), filters, key, search))


@app.route("/api/v1/inputs", methods=['POST'])
@app.route("/api/v1/inputs/", methods=['POST'])
@login_required
def add_inputs():
  """
  {project, inputs: [{database, path, metadata?}]} => {inputs: [{id, database, path, new}], added, known}: the
  project has the inputs before any run, to browse them and save collections of them. `path` is relative to
  `database`, like runs send them. Metadata is merged into the input's (data.metadata, where runs write theirs).
  At most 10,000 inputs per request. Needs collections.write, like saving a collection.
  """
  body = request.get_json(silent=True)
  try:
    if not isinstance(body, dict):
      raise CollectionError("Expected a JSON object: {project, inputs: [{database, path, metadata?}]}")
    project_id = clean_project(body.get('project'))
    inputs = clean_new_inputs(body.get('inputs'))
  except CollectionError as e:
    return error_response(e)
  if forbidden := require_project_access(None, project_id, 'collections.write'):
    return forbidden
  if not catalog.project_exists(project_id):
    return jsonify({"error": f"The project {project_id} doesn't exist yet: it does once it has runs.", "reason": "project_not_found"}), 404
  added = catalog.add_inputs(project_id, inputs)
  # added again: their files are back (a file still missing is found missing again by its thumbnail or "Check files")
  back = input_files.unmark(row['id'] for row in added)
  new = [row for row in added if row['new']]
  with_metadata = sum(1 for i in inputs if i.get('metadata'))
  if new or with_metadata:
    audit('input.add', 'project', project_id, project_id, project_id=project_id, meta={
      "added": len(new), "known": len(added) - len(new), "with_metadata": with_metadata,
      "databases": sorted({row['database'] for row in new})[:10], "paths": [row['path'] for row in new[:20]],
    })
  db_session.commit()
  if with_metadata or back:
    # the Inputs page's cached facets: after the commit (input_catalog.metadata_changed)
    catalog.metadata_changed(project_id)
  # their grid thumbnails, in the background: the first visit of their folder doesn't wait for decodes
  warm_thumbnails(new)
  return jsonify({
    "inputs": [{"id": row['id'], "public_id": row.get('public_id'), "database": row['database'], "path": row['path'], "new": row['new']} for row in added],
    "added": len(new), "known": len(added) - len(new),
  })


def warm_thumbnails(rows) -> int:
  """Queues the thumbnails of these inputs, those in the storage (like the file rules): no user sees them yet"""
  from ..thumbnails import warm
  from ..files import is_listable
  # not those in buckets: each would be downloaded, for inputs nobody may look at
  paths = [p for p in (input_file(row['database'], row['path']) for row in rows) if p and not bucket_inputs.is_virtual(p) and is_listable(p)]
  try:
    return warm(paths)
  except Exception as e:
    print(f"WARNING: could not queue thumbnails: {e}")
    return 0


def serialize_run(row) -> dict:
  output_dir_url = None
  if row.get('output_dir_override'):
    try:
      output_dir_url = dir_to_url(locations.local_path(row['output_dir_override']))
    except Exception:
      output_dir_url = None
  return {
    'id': row['id'],
    'public_id': row.get('public_id'),
    'project': row['project'],
    'batch': row['batch'],
    'commit': row['commit'],
    'branch': row['branch'],
    'user': row['user'],
    'origin': row['origin'],
    'platform': row.get('platform'),
    'configurations': row.get('configurations') or [],
    'created_date': iso(row['created_date']),
    'deleted': bool(row['deleted']),
    'is_failed': bool(row['is_failed']),
    # why it misses its targets (backend/missed.py), null when it doesn't: a run that worked can be a bad result
    'missed': row.get('missed'),
    'is_pending': bool(row.get('is_pending')),
    'is_running': bool(row.get('is_running')),
    'output_dir_url': output_dir_url,
    # its input is in the repository, and its commit doesn't have it as it is (qaboard/git.py INPUT_GIT_STATES)
    'input_git': row.get('input_git'),
  }


@app.route("/api/v1/inputs/by-path", methods=['GET'])
@app.route("/api/v1/inputs/by-path/", methods=['GET'])
def get_inputs_by_path():
  """
  {inputs: [Input]}: the project's inputs with ?path= (in ?database=, if said), the latest used first: what the address of
  an opened input names (webapp/src/inputs/address.js). Several databases can have the path. 404 without any, like for ids.
  """
  try:
    project_id = clean_project(request.args.get('project'))
  except CollectionError as e:
    return error_response(e)
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  path, database = request.args.get('path'), request.args.get('database')
  if path is None:
    return error_response(CollectionError("`path` is required: an input's path in its database"))
  if '\x00' in f"{path}{database}":
    # no input has it, and PostgreSQL refuses it
    return input_not_found(project_id)
  rows = catalog.inputs_at(path, database, readable_scope(project_id), prefixes(project_id), current_user_info()[1])
  if not rows:
    return input_not_found(project_id)
  return jsonify({"inputs": [serialize_input(row, project_id) for row in rows]})


def same_path_of(row, project_id: str, scope: List[str], user_id: Optional[int]) -> List[dict]:
  """The other inputs with its path that the project sees: its address then says its database too"""
  return [{"id": other['id'], "public_id": other.get('public_id'), "database": other['database']}
          for other in catalog.inputs_at(row['path'], None, scope, prefixes(project_id), user_id) if other['id'] != row['id']]


@app.route("/api/v1/inputs/<ref:input_id>", methods=['GET'])
@app.route("/api/v1/inputs/<ref:input_id>/", methods=['GET'])
@resolves(TestInput, 'input_id')
def get_input(input_id):
  """
  An input (`Input`) and the latest runs on it (`runs`) of the project and of its subprojects.
  Seen from projects that ran on it, or that see a collection with it (their own or an ancestor's).
  """
  try:
    project_id = clean_project(request.args.get('project'))
  except CollectionError as e:
    return error_response(e)
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  scope = readable_scope(project_id)
  row, in_scope = input_seen_from(input_id, project_id, scope)
  if row is None:
    return input_not_found(project_id)
  if not in_scope:
    row = {**row, **catalog.input_stats(input_id, scope)}
  runs, in_batches = catalog.runs_and_batches(input_id, scope)
  _, user_id = current_user_info()
  # what uses it, beyond the latest runs: the batches that ran on it, the collections that have it
  batches = [{"batch": b['batch'], "project": b['project'], "runs": int(b['runs']), "last_run_at": iso(b['last_run_at']),
              "commit": b['commit'], "branch": b['branch']} for b in in_batches]
  collections = [{"id": c['id'], "public_id": c.get('public_id'), "name": c['name'], "project": c['project'], "latest_version": c['latest_version'],
                  "versions": int(c['versions']), "in_latest": bool(c['in_latest'])}
                 for c in catalog.input_collections(input_id, prefixes(project_id), user_id)]
  # lineage (backend/inputs/lineage.py): runs of projects the user doesn't read are hidden
  made_from = input_lineage.made_from(input_id, lambda project: can('project.read', project),
                                      lambda parent_id: input_seen_from(parent_id, project_id, scope)[0] is not None)
  used_to_make = input_lineage.used_to_make(input_id, scope)
  file = file_of(row)
  not_read = not_read_of(row, file)
  file.pop('bucket_problem', None)
  return jsonify({**serialize_input(row, project_id), "runs": [serialize_run(r) for r in runs], "runs_limit": MAX_RUNS,
                  # `runs` is the list here: how many there are in all (Input's `runs`)
                  "runs_count": int(row.get('runs') or 0),
                  "batches": batches, "collections": collections, "sidecars": sidecars_of(row), **file,
                  "same_path": same_path_of(row, project_id, scope, user_id),
                  "made_from": made_from, "used_to_make": used_to_make,
                  # when the server can't read the file at all: the viewers say it, they show at most what runs sent
                  **({"not_read": not_read} if not_read else {})})


BUCKET_ADVICE = ("To open inputs in the viewers and compare outputs with them, keep them in a bucket: name them s3://bucket/folder in "
                 "qaboard.yaml (inputs.database), and connect the bucket in the project's Admin → Storage, for \"Inputs\".")


def not_read_of(row, file: dict) -> Optional[dict]:
  """
  Why the server can't read an input's file, wherever it looks: {reason, message}. None when it reads it, or when the
  reason is about this file only (missing, not allowed: the thumbnail's answer says those).
  `bucket_not_connected`, `bucket_refused` (connected, and it doesn't answer or refuses us), `repository` (a relative database), `on_runners` (a folder of the machines that run, on a
  server that doesn't share their storage).
  """
  if file.get('file_url'):
    return None
  database = str(row['database'] or '')
  preview = " It shows the preview a run sent, not the file." if input_previews.enabled() else ""
  if file.get('bucket_problem'):
    return {"reason": "bucket_refused", "message": f"QA-Board couldn't read this input in its bucket: {file['bucket_problem']}{preview} "
            "A project owner tests the bucket's connection in the project's Admin → Storage."}
  if bucket_inputs.is_url(database):
    if bucket_inputs.server_reads(database, row['path']):
      return None
    return {"reason": "bucket_not_connected", "message": f"No bucket connected for inputs reaches {database}: QA-Board can't read this input.{preview} "
            "A project owner connects it in the project's Admin → Storage, for \"Inputs\"."}
  if not database.startswith('/'):
    # where the server shares the machines' storage, a folder it mounts does it too
    advice = ("To open inputs in the viewers and compare outputs with them, keep them in a folder the server reads (an absolute inputs.database), or in a bucket."
              if storage.shared_paths() else BUCKET_ADVICE)
    return {"reason": "repository", "message": f"This input is in the project's repository: QA-Board doesn't read it.{preview} {advice}"}
  from ..files import is_readable
  absolute = input_file(database, row['path'])
  if storage.shared_paths() or (absolute and is_readable(absolute)):
    return None
  return {"reason": "on_runners", "message": f"This input is a file of the machines that run, not of QA-Board, which can't read it.{preview} {BUCKET_ADVICE}"}


# (path, mtime) of files whose header said no size (formats only site decoders read): not read again for it, by
# GET /inputs/<id>/annotations nor by thumbnails (which then decode them once: sizes_unknown). Per process.
probes_failed: set = set()


def probe_image_size(row) -> Optional[tuple]:
  """
  The size of the input's image from its file's header (thumbnails.image_size), when the user reads the file. Files
  whose header didn't say it are remembered (probes_failed), so that viewers asking again don't read them again.
  """
  from ..thumbnails import image_size
  absolute = input_file(row['database'], row['path'])
  if absolute is None:
    return None
  path, denied = readable_file(f"/s{quote(absolute)}")
  if denied:
    return None
  try:
    tried = (str(path), os.stat(path).st_mtime_ns)
  except OSError:
    return None
  if tried in probes_failed:
    return None
  size = image_size(str(path))
  if size is None:
    if len(probes_failed) > 10_000:
      probes_failed.clear()
    probes_failed.add(tried)
  return size


def size_for(input_id: int, region: dict, known: Optional[tuple] = None) -> tuple:
  """
  The input's size as the server recorded it (`known`, when the caller has it), to check a region drawn on it. When its box is on
  another size, or without one goes out of it, a video's size is read again: servers used to record it without its rotation
  (phones' videos), and it's only recorded again with its thumbnail.
  """
  from ..thumbnails import is_video
  known = known or known_image_size(input_id)
  if region.get('x') is None or None in known:
    return known
  if region.get('image_width') is not None:
    agrees = known == (region['image_width'], region['image_height'])
  else:
    agrees = not goes_out(region, known[0], known[1])
  if agrees:
    return known
  row = catalog.input_by_id(input_id)
  if row is None or not is_video(row['path']) or (size := probe_image_size(row)) is None:
    return known
  record_image_size(input_id, size)
  return size


def input_seen_from(input_id: int, project_id: str, scope: List[str]):
  """
  (row, in_scope) of an input the project sees, else (None, False): runs of the project (or of its subprojects the
  user reads) used it, or a collection the project sees has it (its own or an ancestor's, shared or the user's).
  `in_scope`: the row comes with the scope's run stats.
  """
  row = catalog.input_in_scope(input_id, scope)
  if row is not None:
    return row, True
  _, user_id = current_user_info()
  if catalog.in_collections_of(input_id, prefixes(project_id), user_id):
    return catalog.input_by_id(input_id), False
  return None, False


def input_not_found(project_id: str):
  # the same answer whether the input exists or not: ids are sequential
  return jsonify({"error": f"No run of {project_id} used this input, and none of its collections has it.", "reason": "input_not_found"}), 404


# sidecars listed with an input
MAX_SIDECARS = 50
# files listed of a folder input
MAX_FOLDER_FILES = 1000


def file_of(row) -> dict:
  """
  Where the web app reads an input's file, when the user can read it: `file_url` (/s/..., the file browser's) and its
  `size`, `tiles` when it's an image QA-Board's image server shows as it is (has_tiles), and for a folder
  input (`is_folder`) its `files` [{name, size?, url}] (`files_truncated` when it has more), that the viewers open: audio,
  video, text..., and what the folder is (`folder`: folder_of). {} when the server doesn't read it.
  """
  absolute = input_file(row['database'], row['path'])
  if absolute is None:
    return {}
  if bucket_inputs.is_virtual(absolute):
    return bucket_file_of(absolute)
  path, denied = readable_file(f"/s{quote(absolute)}")
  if denied or not os.path.exists(path):
    return {}
  answer = {"file_url": quote(f"/s{path}")}
  if not os.path.isdir(path):
    return {**answer, "size": os.path.getsize(path), **({"tiles": True} if has_tiles(path) else {})}
  files, truncated = input_folders.files(input_folders.Disk(str(path)), MAX_FOLDER_FILES)
  folder = folder_of(path)
  # its TIFFs, from the one that shows it: not a header read per frame
  cover = Path(path) / folder['cover'] if folder and folder.get('cover') else None
  tiles = cover is not None and is_tiff(cover) and has_tiles(cover)
  return {**answer, "is_folder": True, "folder": folder, "files_truncated": truncated, **({"tiles": True} if tiles else {}),
          "files": [{"name": name, **({"size": size} if size is not None else {}), "url": quote(f"/s{path}/{name}")} for name, size in files]}


def is_tiff(path) -> bool:
  from ..thumbnails import TIFF_EXTENSIONS
  return Path(path).suffix.lower() in TIFF_EXTENSIONS


def has_tiles(path) -> bool:
  """Whether QA-Board's image server shows the file as it is, with annotations where they were drawn"""
  from ..thumbnails import is_plain_tiff, is_upright
  if is_tiff(path):
    return is_plain_tiff(str(path))
  return Path(path).suffix.lower() in BROWSER_IMAGES and is_upright(str(path))


def folder_of(path) -> Optional[dict]:
  """What a folder input is: {kind, count, frames...} (input_folders.Shown.info), and its `cover`, the file that shows it, or None"""
  from ..thumbnails import Busy
  try:
    found = input_folders.shown(input_folders.source_of(path))
  except input_folders.WithoutPicture as e:
    found = e.shown
  except (Busy, buckets.BucketError):
    return None
  return {**found.info(), "cover": found.cover}


def readable_bucket_input(absolute: str):
  """(the virtual path, None) of an input in a bucket the user can read, else (None, an error response). No copy is made"""
  from ..files import is_readable
  if not is_readable(absolute):
    return None, (jsonify({"error": "No bucket of inputs reaches this input (anymore).", "reason": "bucket_not_connected"}), 404)
  denied = check_read_access(absolute)
  return (None, denied) if denied else (absolute, None)


def bucket_file_of(absolute: str) -> dict:
  """`file_of` for an input in a bucket: the same answer, its files under /s/ like the others (nginx proxies the bucket)"""
  path, denied = readable_bucket_input(absolute)
  if denied:
    return {}
  try:
    info = bucket_inputs.stat(path)
    if info is None:
      return {}
    answer = {"file_url": quote(f"/s{path}"), "storage": "bucket"}
    if not info['is_folder']:
      return {**answer, "size": info['size']}
    files, truncated = input_folders.files(input_folders.Bucket(path), MAX_FOLDER_FILES)
  except Exception as e:
    why = str(e) if isinstance(e, buckets.BucketError) else buckets.describe(e)
    logger.info("could not describe %s in its bucket: %s", absolute, why)
    # not hidden behind a preview: the viewers say the bucket doesn't answer (not_read_of)
    return {"bucket_problem": why}
  return {**answer, "is_folder": True, "folder": folder_of(path), "files_truncated": truncated,
          "files": [{"name": name, **({"size": size} if size is not None else {}), "url": quote(f"/s{path}/{name}")} for name, size in files]}


def bucket_sidecars_of(absolute: str) -> Optional[List[dict]]:
  """`sidecars_of` for an input in a bucket: the files next to it that share its name (0001.raw: 0001.metadata.yaml)"""
  path, denied = readable_bucket_input(absolute)
  found = bucket_inputs.find(path) if not denied else None
  if found is None or not found.key:
    return None
  try:
    objects, is_folder, _ = bucket_inputs.input_objects(found.bucket, found.key, MAX_SIDECARS + 1)
  except Exception:
    return None
  folder = path.rsplit('/', 1)[0]
  key_folder = found.key.rsplit('/', 1)[0] + '/' if '/' in found.key else ''
  return [{"name": item['key'][len(key_folder):], "size": item['size'], "url": quote(f"/s{folder}/{item['key'][len(key_folder):]}")}
          for item in objects if item['key'] != found.key and not item['key'].startswith(f"{found.key}/")][:MAX_SIDECARS]


def sidecars_of(row) -> Optional[List[dict]]:
  """
  The files that come with the input (qaboard.input_collections.sidecars: `0001.metadata.yaml`, a site's `0001.imgprops`),
  [{name, size, url}], when the user can read the input's folder. None when the server can't tell.
  """
  from qaboard.input_collections import sidecars
  absolute = input_file(row['database'], row['path'])
  if absolute is None:
    return None
  if bucket_inputs.is_virtual(absolute):
    return bucket_sidecars_of(absolute)
  path, denied = readable_file(f"/s{quote(absolute)}")
  if denied:
    return None
  answer = []
  for sidecar in sidecars(Path(path), limit=MAX_SIDECARS):
    # the site's rules may point elsewhere (../calibration/{stem}.cal): the file rules apply to each
    if readable_file(f"/s{quote(str(sidecar))}")[1] is not None:
      continue
    try:
      size = sidecar.stat().st_size
    except OSError:
      continue
    # `name`: its path from the input's folder, e.g. 0001/0001.cde
    answer.append({"name": os.path.relpath(sidecar, Path(path).parent), "size": size, "url": quote(f"/s{sidecar}")})
  return answer


def input_path(input_id):
  """
  (Path, project, None, the input's row) of an input's file the user can read, else (None, None, an error response, None).
  The project is required: ids are sequential, so the file rules alone would show any project's inputs. The input must
  be one the project sees, like GET /inputs/<id>, and its file one the user can read (the file browser's rules).
  """
  try:
    project_id = clean_project(request.args.get('project'))
  except CollectionError as e:
    return None, None, error_response(e), None
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return None, None, forbidden, None
  row, _ = input_seen_from(input_id, project_id, readable_scope(project_id))
  if row is None:
    return None, None, input_not_found(project_id), None
  absolute = input_file(row['database'], row['path'])
  if absolute is None and bucket_inputs.is_url(str(row['database'] or '')):
    return None, None, (jsonify({
      "error": f"No bucket connected for inputs reaches {row['database']}: the server doesn't read this input. A project owner connects it in Admin → Storage, for \"Inputs\".",
      "reason": "bucket_not_connected"}), 404), None
  if absolute is None:
    return None, None, (jsonify({"error": "This input is in the project's repository (its database is relative): the server doesn't read it.", "reason": "not_a_file"}), 404), None
  if bucket_inputs.is_virtual(absolute):
    # in a bucket: named, not copied. Callers that read it ask for a copy (bucket_inputs.image_copy)
    path, denied = readable_bucket_input(absolute)
    return (None, None, denied, None) if denied else (path, project_id, None, row)
  # the file browser's rules: only files in the storage, that the user can read
  path, denied = readable_file(f"/s{quote(absolute)}")
  if denied:
    if in_own_home(absolute) and denied[1] == 403 and (denied[0].get_json(silent=True) or {}).get('reason') == 'not-listable':
      # the list shows the user's own home even when the server doesn't read it: expected, not a setup to fix
      return None, None, (jsonify({
        "error": "The server doesn't read your home folder: it can't make previews of files there.",
        "reason": "unreachable", "folder": next(f for f in own_folders() if absolute.startswith(f + '/')),
      }), 404), None
    return None, None, denied, None
  return path, project_id, None, row


def in_own_home(absolute: str) -> bool:
  return any(absolute.startswith(folder + '/') for folder in own_folders())


# "Check files": inputs per request, and how long a request may check (network shares: 1-10 ms per file, 16 at a time)
CHECK_CHUNK = 500
CHECK_SECONDS = 10


@app.route("/api/v1/inputs/check-files", methods=['POST'])
@login_required
def check_files():
  """
  Whether the files of the inputs that match the filters (the query string of GET /inputs) are still there: marks
  those missing (when their folder is reachable, backend/inputs/files.py) and clears those found again. One chunk per
  request, by id: {after} => {checked, found, missing, unknown, marked, cleared, after, done, unreachable}: call again
  with `after` until `done`. `unreachable`: a few folders whose inputs weren't checked, as they look unmounted.
  The `missing` filter is ignored: the inputs already marked are checked too, to find those that are back.
  """
  body = request.get_json(silent=True) or {}
  try:
    project_id = clean_project(request.args.get('project'))
    # the missing ones and those out of reach too: to find those that are back
    filters = filters_from_args().but(missing='show', reach='show')
    after = body.get('after') or 0
    if not isinstance(after, int) or isinstance(after, bool) or after < 0:
      raise CollectionError("`after` is the id of the last input checked, a positive integer")
  except CollectionError as e:
    return error_response(e)
  # it hides inputs, here and in the projects that share them, and reads the disk for up to CHECK_SECONDS: the
  # project's developers, who curate its inputs. Thumbnails still record what they find, one input at a time
  if forbidden := require_project_access(None, project_id, 'collections.write'):
    return forbidden
  filters, _, error = with_annotation_filters(filters, project_id)
  if error:
    return error
  import time
  deadline = time.monotonic() + CHECK_SECONDS
  # folders remembered as unreachable that are back: their inputs are shown again
  back = input_files.forget_those_back() if after == 0 else []
  rows = catalog.input_refs_after(readable_scope(project_id), filters, after, CHECK_CHUNK)
  # the file rules, as for thumbnails: we don't tell whether files the user can't read exist
  # (inputs in buckets are asked about where they are, never copied)
  resolve = input_files.resolver(lambda absolute: readable_bucket_input(absolute)[0] if bucket_inputs.is_virtual(absolute) else readable_file(f"/s{quote(absolute)}", explain=False)[0])
  reach = input_files.Reachability()
  states: dict = {}
  last = after
  for start in range(0, len(rows), 100):
    chunk = rows[start:start + 100]
    states.update(input_files.check(chunk, resolve, reach))
    last = chunk[-1]['id']
    if time.monotonic() > deadline:
      break
  done = len(rows) < CHECK_CHUNK and last == (rows[-1]['id'] if rows else after)
  saved = input_files.save(states)
  counts = input_files.summary(states)
  # the folders the server doesn't see: their inputs are hidden ("not on the server"), until they're back
  new_folders = input_files.remember_unreachable(reach.folders)
  found = [input_file(row['database'], row['path']) for row in rows if states.get(row['id']) == input_files.FOUND]
  forgotten = len(back) + input_files.forget_folders_of(p for p in found if p and input_files.under_unreachable(p))
  unreachable = sorted(reach.folders.items(), key=lambda f: (-f[1], f[0]))[:5]
  if saved['marked'] or saved['cleared'] or new_folders or forgotten:
    audit('input.check_files', 'project', project_id, project_id, project_id=project_id, meta={
      **saved, "checked": len(states), "unknown": counts[input_files.UNKNOWN],
      "unreachable_folders": new_folders, "folders_back": forgotten,
    })
  db_session.commit()
  if saved['marked'] or saved['cleared'] or new_folders or forgotten:
    # the page's cached facets count them (after the commit, input_catalog.metadata_changed)
    catalog.metadata_changed(project_id)
  return jsonify({"checked": len(states), **counts, **saved, "after": last, "done": done,
                  "unreachable": [{"folder": f, "count": n} for f, n in unreachable],
                  "hidden_folders": new_folders, "folders_back": forgotten})


def remember_file_state(row, project_id: str, state: str, folders=(), path: Optional[str] = None):
  """
  What a thumbnail found about the input's file, when it changes what the database says: missing (and its folder
  reachable), found again, its folder unreachable (`folders`), or found in a folder remembered unreachable (`path`).
  Not audited: it records what's on the disk, like a cache, and changes no data of users.
  Best effort: a thumbnail doesn't fail for it.
  """
  missing = row.get('file_missing_since') is not None
  back = state == input_files.FOUND and path is not None and input_files.under_unreachable(path)
  changes_mark = (state == input_files.MISSING) != missing and state in (input_files.MISSING, input_files.FOUND)
  if not (changes_mark or folders or back):
    return
  try:
    if changes_mark:
      input_files.save({row['id']: state})
    if folders:
      input_files.remember_unreachable(folders)
    if back:
      input_files.forget_folders_of([path])
    db_session.commit()
    # the cached facets count them, those of every project that has the input (input_catalog.metadata_changed)
    catalog.metadata_changed(project_id)
  except Exception as e:
    db_session.rollback()
    logger.warning("could not record that the file of input %s is %s: %s", row['id'], state, e)


# previews at least this big (the viewer's) are decoded again once when the input's size is unknown (input_thumbnail)
SIZE_FROM_DECODE = 512
# (path, mtime) of inputs decoded for their size, which the decoder didn't say: not decoded again for it
sizes_unknown: set = set()


def unreachable_inputs() -> str:
  """What happens to the inputs of a folder the server doesn't see: where people don't open its folders, that's all of
  them, and the list shows them all (storage.shared_paths); runs send their previews (input_previews)"""
  if storage.shared_paths():
    return "Its inputs are hidden from the list by default."
  return "Runs send a preview when they use this input." if input_previews.enabled() else "Previews sent by runs are off on this server."


def busy_response():
  """Too many thumbnails are being decoded (thumbnails.Busy): the grid's images try again"""
  response = make_response(jsonify({"error": "The server is busy making thumbnails: try again in a few seconds.", "reason": "busy"}), 503)
  response.headers['Retry-After'] = '2'
  response.headers['Cache-Control'] = 'no-store'
  return response


@app.route("/api/v1/inputs/<ref:input_id>/thumbnail", methods=['GET'])
@resolves(TestInput, 'input_id')
def input_thumbnail(input_id):
  from ..thumbnails import thumbnail_of, version_of
  path, project_id, error, row = input_path(input_id)
  if error:
    # a file the server doesn't read (in the repository, not in the storage...): what the project's runs sent of it
    return preview_response(input_id) or error
  if bucket_inputs.is_virtual(str(path)):
    return bucket_input_thumbnail(input_id, str(path), project_id, row)
  try:
    stat = Path(path).stat()
  except OSError:
    if preview := preview_response(input_id):
      return preview
    # the inputs people scroll past are checked on the way (input_files: not when its folder is unreachable)
    reach = input_files.Reachability()
    state = input_files.file_state(str(path), str(row['database']), reach)
    remember_file_state(row, project_id, state, folders=reach.folders)
    if state == input_files.UNREACHABLE:
      folder = next(iter(reach.folders))
      response = make_response(jsonify({
        "error": f"The server doesn't see {folder}: it isn't mounted in its container. {unreachable_inputs()}",
        "reason": "unreachable", "folder": folder,
      }), 404)
    else:
      response = make_response(jsonify({"error": "The input's file doesn't exist (anymore?).", "reason": "missing_file"}), 404)
    response.headers['Cache-Control'] = 'private, max-age=300'
    return response
  remember_file_state(row, project_id, input_files.FOUND, path=str(path))
  if Path(path).is_dir():
    return folder_thumbnail(input_id, input_folders.Disk(str(path)))
  size = thumbnail_size(request.args.get('size'))
  # the input's full size, recorded when it's decoded: annotations drawn on this preview are saved in its pixels
  sizes: list = []
  # unknown, and the header says nothing (a format only a site decoder reads): the viewer's preview is decoded again
  # once, even if it's kept, to learn it. Not the grid's sizes: scrolling would decode every input.
  decode = False
  tried = (str(path), stat.st_mtime_ns)
  if row.get('image_width') is None and size >= SIZE_FROM_DECODE and tried not in sizes_unknown:
    probed = probe_image_size(row)
    if probed is not None:
      record_image_size(input_id, probed)
    else:
      decode = True
      # its decoder may not say it (site decoders without image.info['qaboard_size']): once per process and version
      if len(sizes_unknown) > 10_000:
        sizes_unknown.clear()
      sizes_unknown.add(tried)
  def make():
    data = thumbnail_of(str(path), stat.st_mtime_ns, size, on_size=sizes.append, decode=decode)
    if sizes and (row.get('image_width'), row.get('image_height')) != tuple(sizes[-1]):
      record_image_size(input_id, sizes[-1])
    return data
  # thumbnails.version_of: browsers don't keep thumbnails made differently before (e.g. not rotated by EXIF)
  etag = hashlib.sha1(f"{version_of(str(path))}:{path}:{stat.st_mtime_ns}:{size}".encode()).hexdigest()
  return send_thumbnail(etag, size, make, always=decode)


def send_thumbnail(etag: str, size: int, make, or_else=lambda: None, always: bool = False):
  """
  The answer to a thumbnail's request: `make()`'s JPEG, 304 when the browser has it (unless `always` made), or why
  there is none. `or_else()`: a response to give when no decoder reads the file, if any.
  """
  from ..thumbnails import is_cached, Busy, DecodeFailed
  if etag in request.if_none_match and not always:
    response = make_response('', 304)
  else:
    try:
      data = make()
    except Busy:
      return busy_response()
    except DecodeFailed as e:
      return thumbnail_failed(e)
    if data is None:
      return or_else() or no_thumbnail("QA-Board can't make a thumbnail of this file's format.")
    response = make_response(data)
    response.mimetype = 'image/jpeg'
  response.set_etag(etag)
  # The server doesn't cache the big ones: browsers keep them longer. The ETag changes with the file.
  response.headers['Cache-Control'] = 'private, max-age=86400' if is_cached(size) else 'private, max-age=604800'
  response.headers['X-Content-Type-Options'] = 'nosniff'
  return response


def no_thumbnail(why: str, **more):
  response = make_response(jsonify({"error": why, "reason": "no_thumbnail", **more}), 404)
  response.headers['Cache-Control'] = 'private, max-age=3600'
  return response


def thumbnail_failed(e, **more):
  """
  Not "no decoder reads it": one does, and failed on this file (out of memory, a corrupt file...). Tried again alone
  already; the server tries again in a few minutes (thumbnails.DiskCache.FAILED_TTL_S)
  """
  response = make_response(jsonify({
    "error": f"The thumbnail decoder `{e.decoder}` failed on this file ({e.error}). The server tries again in a few minutes.",
    "reason": "thumbnail_failed", "decoder": e.decoder, **more,
  }), 422)
  response.headers['Cache-Control'] = 'private, max-age=300'
  return response


# What a folder input is, with its thumbnail (input_folders.Shown.info, as JSON): the web app reads it once the image is
# loaded, from the browser's cache. Asking apart would be one more request per tile
FOLDER_HEADER = 'X-QABoard-Folder'


def frame_asked() -> Optional[int]:
  """?frame=: the place of a picture in the folder's `frames`, -1 (none has it) when it isn't a number"""
  frame = request.args.get('frame')
  if frame in (None, ''):
    return None
  return int(frame) if frame.isascii() and frame.isdigit() and len(frame) < 4 else -1


def folder_thumbnail(input_id, source: input_folders.Disk):
  """
  The thumbnail of a folder input the user can read, on the server's disks or in a bucket: a picture of it, several side by
  side for cameras and sets of images, or with ?frame= one of those its tile goes through (backend/inputs/folders.py).
  Every file served is one the server found in the folder, and is checked like any file: links lead anywhere.
  """
  from ..thumbnails import Busy, DecodeFailed, version_of
  size = thumbnail_size(request.args.get('size'))
  frame = frame_asked()

  def failed(e: "DecodeFailed | buckets.BucketError", info: dict):
    # what runs sent of it, else why
    if frame is None and (preview := preview_response(input_id)):
      return preview
    if isinstance(e, DecodeFailed):
      return thumbnail_failed(e, is_folder=True, folder=info)
    response = make_response(jsonify({"error": str(e), "reason": e.reason, "is_folder": True, "folder": info}), 404 if e.status == 413 else e.status)
    response.headers['Cache-Control'] = 'private, max-age=300'
    return response

  try:
    found = input_folders.shown(source)
  except Busy:
    return busy_response()
  except input_folders.WithoutPicture as e:
    return failed(e.why, e.shown.info())
  except buckets.BucketError as e:
    return failed(e, {})
  info = found.info()
  names = [name for name in found.pictures(frame) if folder_file_allowed(source.path(name))]
  if not names:
    if frame is not None:
      return no_thumbnail("This folder has no such frame.", is_folder=True)
    return preview_response(input_id) or no_thumbnail(
      "The server can't read this folder." if found.folder.kind == 'unreadable' else "This folder has no image to show.", is_folder=True, folder=info)
  try:
    versions = [version for name in names if (version := source.version(name)) is not None]
    if len(versions) < len(names):
      return no_thumbnail("The folder's image doesn't exist (anymore?).", is_folder=True, folder=info)
    etag = hashlib.sha1(":".join([str(version_of(*names)), source.root, *names, *map(str, versions), str(size), json.dumps(info)]).encode()).hexdigest()
    make = (lambda: source.thumbnail(names[0], size)) if len(names) == 1 else (lambda: input_folders.mosaic(source, names, versions, size))
    response = send_thumbnail(etag, size, make, or_else=lambda: no_thumbnail("QA-Board can't make a thumbnail of this folder's images.", is_folder=True, folder=info))
  except buckets.BucketError as e:
    return failed(e, info)
  if response.status_code in (200, 304):
    response.headers[FOLDER_HEADER] = json.dumps(info)
  return response


def folder_file_allowed(path: str) -> bool:
  """Whether the user can read a file of a folder input: the rules for its own path, once links are followed"""
  if bucket_inputs.is_virtual(path):
    return readable_bucket_input(path)[1] is None
  return readable_file(f"/s{quote(path)}")[1] is None


def bucket_input_thumbnail(input_id, path: str, project_id: str, row):
  """
  The thumbnail of an input in a bucket: made from a copy of it (of a folder: of its images), kept like the others.
  A file's version is its ETag: a HEAD answers 304 and cache hits, the file is only copied to make one.
  """
  from ..thumbnails import thumbnail_of_copy, version_of
  from .. import bucket_files
  size = thumbnail_size(request.args.get('size'))

  def refused(e: buckets.BucketError):
    # too big to copy, or the bucket refuses: what runs sent, else why
    if preview := preview_response(input_id):
      return preview
    response = make_response(jsonify({"error": str(e), "reason": e.reason}), 404 if e.status == 413 else e.status)
    response.headers['Cache-Control'] = 'private, max-age=300'
    return response

  try:
    info = bucket_inputs.stat(path)
  except buckets.BucketError as e:
    return refused(e)
  if info is None:
    remember_file_state(row, project_id, input_files.MISSING)
    response = make_response(jsonify({"error": "The input's file isn't in the bucket (anymore?).", "reason": "missing_file"}), 404)
    response.headers['Cache-Control'] = 'private, max-age=300'
    return response
  remember_file_state(row, project_id, input_files.FOUND)
  if info['is_folder']:
    return folder_thumbnail(input_id, input_folders.Bucket(path))
  version = input_folders.bucket_version(info)
  etag = hashlib.sha1(f"{version_of(path)}:{path}:{version}:{size}".encode()).hexdigest()
  try:
    return send_thumbnail(etag, size, lambda: thumbnail_of_copy(path, version, size, lambda: bucket_files.local_copy(path)),
                          or_else=lambda: preview_response(input_id))
  except buckets.BucketError as e:
    return refused(e)


def preview_response(input_id):
  """
  The preview that the project's runs sent of an input (backend/inputs/previews.py), for who reads the project and
  sees the input from it, else None. Not the file: the file rules don't apply, the project's access does.
  """
  try:
    project_id = clean_project(request.args.get('project'))
  except CollectionError:
    return None
  if require_project_access(None, project_id, 'project.read'):
    return None
  row, _ = input_seen_from(input_id, project_id, readable_scope(project_id))
  if row is None:
    return None
  size = thumbnail_size(request.args.get('size'))
  data = input_previews.get(project_id, input_id, size)
  if data is None:
    return None
  etag = hashlib.sha1(data).hexdigest()
  response = make_response('', 304) if etag in request.if_none_match else make_response(data)
  if response.status_code == 200:
    response.mimetype = 'image/jpeg'
  response.set_etag(etag)
  # a new preview replaces it at the same URL
  response.headers['Cache-Control'] = 'private, max-age=3600'
  response.headers['X-Content-Type-Options'] = 'nosniff'
  response.headers['X-QABoard-Preview'] = 'sent-by-runs'
  if folder := input_previews.folder_of(project_id, input_id):
    response.headers[FOLDER_HEADER] = json.dumps(folder)
  return response


@app.route("/api/v1/inputs/<ref:input_id>/preview", methods=['PUT'])
@resolves(TestInput, 'input_id')
def put_input_preview(input_id):
  """
  A small image (JPEG, PNG, WebP) of an input whose file the server doesn't read, sent by the run's side when the
  answer to the run's start asked for it (`input_preview`): ?project= is the run's project, which must have run on
  the input. Kept per project, encoded again by the server. {stored}: false when it had one already.
  """
  try:
    project_id = clean_project(request.args.get('project'))
  except CollectionError as e:
    return error_response(e)
  if not catalog.project_exists(project_id):
    # refused like a project the caller can't see (projects.hide_from_outsiders), and not created like ingest_access would
    actor = g.get('actor')
    if actor is None or actor.user is None:
      _, refused = ingest_access(project_id, require_token=True)
      if refused:
        return refused
    elif projects.hides_projects() and not (check := projects.check_create(actor, project_id)).allowed:
      return projects.refusal(check)
    return input_not_found(project_id)
  # a token that can send results to the project, always: no client from before tokens sends previews
  _, refused = ingest_access(project_id, require_token=True)
  if refused:
    return refused
  if not input_previews.enabled():
    return jsonify({"error": "This server doesn't keep previews of inputs.", "reason": "previews_off"}), 403
  row = catalog.input_in_scope(input_id, [project_id])
  if row is None:
    return input_not_found(project_id)
  if input_previews.server_reads(row['database'], row['path']):
    return jsonify({"stored": False, "reason": "server_reads_the_file"})
  if input_previews.exists(project_id, input_id):
    return jsonify({"stored": False, "reason": "exists"})
  if (request.content_length or 0) > input_previews.MAX_BYTES:
    return jsonify({"error": f"Previews are at most {input_previews.MAX_BYTES // 1024 // 1024} MB.", "reason": "too_large"}), 413
  data = request.stream.read(input_previews.MAX_BYTES + 1)
  try:
    stored = input_previews.store(project_id, input_id, data, input_previews.clean_folder(request.headers.get(FOLDER_HEADER)))
  except input_previews.InvalidPreview as e:
    return jsonify({"error": str(e), "reason": "invalid_preview"}), 400
  if stored:
    # smart search skipped it for lack of an image: the next run of index_inputs embeds the preview
    from .. import embeddings
    embeddings.preview_arrived(input_id)
  return jsonify({"stored": stored})


@app.route("/api/v1/inputs/<ref:input_id>/file", methods=['GET'])
@resolves(TestInput, 'input_id')
def input_file_content(input_id):
  """The file, for the image viewer, when browsers read its format: else 415 (show the thumbnail instead)"""
  path, project_id, error, _ = input_path(input_id)
  if error:
    return error
  suffix = Path(path).suffix.lower()
  if suffix not in BROWSER_IMAGES:
    return jsonify({
      "error": f"Browsers can't show {suffix or 'these'} files: use the thumbnail.", "reason": "unsupported_format",
      "thumbnail_url": thumbnail_url(ref_of(db_session.get(TestInput, input_id)), project_id, 1024),
    }), 415
  if bucket_inputs.is_virtual(str(path)):
    # in a bucket: the file under /s/, where nginx proxies the bucket (same origin, Range)
    response = make_response('', 302)
    response.headers['Location'] = quote(f"/s{path}")
    response.headers['Cache-Control'] = 'private, max-age=300'
    return response
  if not Path(path).is_file():
    return jsonify({"error": "The input's file doesn't exist (anymore?).", "reason": "missing_file"}), 404
  response = send_file(str(path), conditional=True, max_age=3600)
  response.headers['Cache-Control'] = 'private, max-age=3600'
  response.headers['X-Content-Type-Options'] = 'nosniff'
  return response
