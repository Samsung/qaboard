"""
The inputs of a project, that runs used or that were added before any run, for a project's Inputs tab (docs/design/inputs-and-collections.md).
The rules are in backend/input_collections.py, the SQL in backend/input_catalog.py, thumbnails in backend/thumbnails.py.

GET /api/v1/inputs?project=&q=&folder=&database=&meta=&live=1&missing=hide|show|only&unreachable=show|hide|only&origin=runs&sort=last_run|first_run|runs|path|path_desc|name|meta:<key>|meta_desc:<key>&limit=100&offset=0&facets=
                  &fact_set=&label=&has_facts=1     filters by facts, e.g. boxes (docs/rfcs/input-facts.md)
GET /api/v1/inputs?...&fields=id         only the ids of every input that matches (up to MAX_INPUTS), for "Select all matching"
GET /api/v1/inputs/metadata-values?...&key=&search=   a key's values that contain the search, for a metadata facet's search
POST /api/v1/inputs {project, inputs: [{database, path, metadata?}]}   adds inputs before any run (`qa inputs add`)
GET /api/v1/inputs/<id>?project=         an input, with the project's latest runs on it, its sidecar files, and its
                                         lineage: what it was made from, what was made from it
GET /api/v1/inputs/<id>/thumbnail?project=&size=  a JPEG, 404 when no decoder reads the input, 422 when one failed on it
                                         (for files the server doesn't read: the preview the project's runs sent)
PUT /api/v1/inputs/<id>/preview?project=          that preview, sent by `qa` and the SDK (backend/input_previews.py)
GET /api/v1/inputs/<id>/file?project=             the input's file, when browsers read its format
POST /api/v1/inputs/check-files {project, filters, after?}   whether the files of the inputs that match are still there,
                                         a chunk per request (backend/input_files.py)
"""
import hashlib
import logging
import os
from pathlib import Path
from typing import List, Optional
from urllib.parse import quote

from flask import request, jsonify, send_file, make_response, g

from qaboard.api import dir_to_url

from backend import app, db_session
from .. import input_catalog as catalog
from .. import fact_catalog
from ..input_collections import (
  CollectionError, clean_project, search_tokens, normalize_folder, clean_page, clean_sort, flag, thumbnail_size,
  serialize_input, thumbnail_url, input_file, iso, clean_new_inputs, clean_metadata_filters, clean_match, MAX_INPUTS, MAX_RUNS,
)
from ..access import can
from ..access.policy import prefixes
from .. import locations, projects, storage
from ..audit import audit
from .. import input_files, input_previews, input_lineage
from .auth import get_current_user, require_project_access, login_required, ingest_access
from .files import readable_file
from ..public_ids import resolves, ref_of, id_of, MISSING
from ..models import TestInput, FactSet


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


def readable_folders() -> List[str]:
  """The folders the server reads (the storage, the data folders): inputs outside are out of its reach"""
  from ..files import is_readable
  return [folder for folder in input_files.server_folders() if is_readable(folder)]


def filters_from_args() -> catalog.InputFilters:
  """
  The Inputs tab's filters, from the query string: q, folder, database, live, meta, missing, unreachable, and scripts'
  only, exclude. `unreachable`: the inputs out of the server's reach (InputFilters' `reach`): shown by default, for
  scripts that run where the files are; the web app hides them.
  """
  database = request.args.get('database') or None
  if database is not None and len(database) > 2000:
    raise CollectionError("`database` is too long")
  reach = request.args.get('unreachable') or 'show'
  if reach not in catalog.REACH_FILTERS:
    raise CollectionError(f"`unreachable` is one of: {', '.join(catalog.REACH_FILTERS)}")
  # where inputs come from: `runs`, those made from runs (exported files saved as a collection, backend/input_lineage.py)
  origin = request.args.get('origin') or None
  if origin is not None and origin not in input_lineage.ORIGINS:
    raise CollectionError(f"`origin` is one of: {', '.join(input_lineage.ORIGINS)}")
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
    readable=readable_folders(),
    unreachable=input_files.unreachable_folders(),
    own=own_folders(),
    origin=origin,
  )


def shown_fact_sets(project_id: str, user_id: Optional[int], selected: Optional[int] = None) -> Optional[List[dict]]:
  """
  The sets whose facts the Inputs page counts and filters by: those the user sees from the project (its and its
  ancestors' shared sets, not archived, and the user's personal ones), and the set `selected` by a filter, even
  archived. None if `selected` isn't one the user sees from the project.
  """
  from ..input_facts import is_visible_to
  sets = fact_catalog.sets_of(prefixes(project_id), user_id)
  if selected is not None and selected not in {s['id'] for s in sets}:
    fact_set = fact_catalog.set_by_id(selected) if selected != MISSING else None
    if fact_set is None or fact_set['project_id'] not in prefixes(project_id) or not is_visible_to(fact_set, user_id):
      return None
    sets = [*sets, fact_set]
  return sets


def with_fact_counts(inputs: List[dict], set_ids: List[int]) -> List[dict]:
  """Adds `facts` to each Input: how many it has in the sets, counted for the page in one query"""
  counts = fact_catalog.fact_counts([i['id'] for i in inputs], set_ids)
  for i in inputs:
    i['facts'] = counts.get(i['id'], 0)
  return inputs


def with_fact_filters(filters: catalog.InputFilters, project_id: str):
  """
  (filters with the facts' filters of the query string, the sets shown, None), or (None, None, an error response):
  ?fact_set= (an integer or public id), ?label=, ?has_facts=1, on the sets the user sees.
  """
  from ..input_facts import clean_ref, clean_label_filter
  try:
    set_ref = request.args.get('fact_set')
    set_id = None
    if set_ref:
      set_id = id_of(FactSet, clean_ref(set_ref, 'fact_set'))
      set_id = MISSING if set_id is None else set_id
    label = clean_label_filter(request.args.get('label'))
    has_facts = flag(request.args.get('has_facts'), False)
  except CollectionError as e:
    return None, None, error_response(e)
  sets = shown_fact_sets(project_id, current_user_info()[1], set_id)
  if sets is None:
    return None, None, (jsonify({"error": f"No set {set_ref} in {project_id}.", "reason": "fact_set_not_found"}), 404)
  filters = filters.but(fact_sets=[s['id'] for s in sets], fact_set=set_id, label=label, has_facts=has_facts)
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
    if fields not in (None, 'id'):
      raise CollectionError("`fields` can only be `id`")
    limit, offset = clean_page(request.args.get('limit'), request.args.get('offset'))
    # total, databases and folders: by default on the first page only (offset=0), null on the next ones
    # facets=folders: the folders only (the web app's tree of folders, for each folder it opens)
    # facets=metadata: all but the folders. The web app asks for the count and folders, fast, apart from the metadata
    only_folders = request.args.get('facets') == 'folders'
    only_metadata = request.args.get('facets') == 'metadata'
    with_facets = only_folders or only_metadata or flag(request.args.get('facets'), offset == 0)
  except CollectionError as e:
    return error_response(e)
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  filters, sets, error = with_fact_filters(filters, project_id)
  if error:
    return error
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
  if found.get('fact_sets') is not None:
    # the sets' names, and their public ids
    by_id = {s['id']: s for s in sets}
    found['fact_sets'] = sorted(
      ({"id": s['id'], "public_id": by_id[s['id']].get('public_id'), "name": by_id[s['id']]['name'], "count": s['count']}
       for s in found['fact_sets'] if s['id'] in by_id),
      key=lambda s: (s['name'] or '', s['id']))
  # how many facts each input has, in the sets shown (the one filtered by, else those the user sees)
  inputs = with_fact_counts([serialize_input(row, project_id) for row in found['inputs']], filters.counted_sets())
  return jsonify({**found, "inputs": inputs, "limit": limit, "offset": offset, "matched": matched})


@app.route("/api/v1/inputs/metadata-values", methods=['GET'])
def list_metadata_values():
  """
  {key, count, distinct, type, values: [{value, count}]}: the values of the metadata key `key` that contain `search`,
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
  filters, _, error = with_fact_filters(filters, project_id)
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
  paths = [p for p in (input_file(row['database'], row['path']) for row in rows) if p and is_listable(p)]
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
    'is_pending': bool(row.get('is_pending')),
    'is_running': bool(row.get('is_running')),
    'output_dir_url': output_dir_url,
    # its input is in the repository, and its commit doesn't have it as it is (qaboard/git.py INPUT_GIT_STATES)
    'input_git': row.get('input_git'),
  }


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
  runs = catalog.input_runs(input_id, scope)
  _, user_id = current_user_info()
  # what uses it, beyond the latest runs: the batches that ran on it, the collections that have it
  batches = [{"batch": b['batch'], "project": b['project'], "runs": int(b['runs']), "last_run_at": iso(b['last_run_at']),
              "commit": b['commit'], "branch": b['branch']} for b in catalog.input_batches(input_id, scope)]
  collections = [{"id": c['id'], "public_id": c.get('public_id'), "name": c['name'], "project": c['project'], "latest_version": c['latest_version'],
                  "versions": int(c['versions']), "in_latest": bool(c['in_latest'])}
                 for c in catalog.input_collections(input_id, prefixes(project_id), user_id)]
  # lineage (backend/input_lineage.py): runs of projects the user doesn't read are hidden
  made_from = input_lineage.made_from(input_id, lambda project: can('project.read', project),
                                      lambda parent_id: input_seen_from(parent_id, project_id, scope)[0] is not None)
  used_to_make = input_lineage.used_to_make(input_id, scope)
  return jsonify({**serialize_input(row, project_id), "runs": [serialize_run(r) for r in runs], "runs_limit": MAX_RUNS,
                  # `runs` is the list here: how many there are in all (Input's `runs`)
                  "runs_count": int(row.get('runs') or 0),
                  "batches": batches, "collections": collections, "sidecars": sidecars_of(row),
                  "made_from": made_from, "used_to_make": used_to_make})


# (path, mtime) of files whose header said no size (formats only site decoders read): not read again for it, by
# GET /inputs/<id>/facts nor by thumbnails (which then decode them once: sizes_unknown). Per process.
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


def sidecars_of(row) -> Optional[List[dict]]:
  """
  The files that come with the input (qaboard.input_collections.sidecars: `0001.metadata.yaml`, a site's `0001.imgprops`),
  [{name, size, url}], when the user can read the input's folder. None when the server can't tell.
  """
  from qaboard.input_collections import sidecars
  absolute = input_file(row['database'], row['path'])
  if absolute is None:
    return None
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
  if absolute is None:
    return None, None, (jsonify({"error": "This input is in the project's repository (its database is relative): the server doesn't read it.", "reason": "not_a_file"}), 404), None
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
  those missing (when their folder is reachable, backend/input_files.py) and clears those found again. One chunk per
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
  filters, _, error = with_fact_filters(filters, project_id)
  if error:
    return error
  import time
  deadline = time.monotonic() + CHECK_SECONDS
  # folders remembered as unreachable that are back: their inputs are shown again
  back = input_files.forget_those_back() if after == 0 else []
  rows = catalog.input_refs_after(readable_scope(project_id), filters, after, CHECK_CHUNK)
  # the file rules, as for thumbnails: we don't tell whether files the user can't read exist
  resolve = input_files.resolver(lambda absolute: readable_file(f"/s{quote(absolute)}")[0])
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
  from ..thumbnails import thumbnail_of, is_cached, Busy, DecodeFailed, THUMBNAILS_VERSION
  path, project_id, error, row = input_path(input_id)
  if error:
    # a file the server doesn't read (in the repository, not in the storage...): what the project's runs sent of it
    return preview_response(input_id) or error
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
  size = thumbnail_size(request.args.get('size'))
  # the input's full size, recorded when it's decoded: annotations drawn on this preview are saved in its pixels
  sizes = []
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
  # thumbnails.THUMBNAILS_VERSION: browsers don't keep thumbnails made differently before (e.g. not rotated by EXIF)
  etag = hashlib.sha1(f"{THUMBNAILS_VERSION}:{path}:{stat.st_mtime_ns}:{size}".encode()).hexdigest()
  if etag in request.if_none_match and not decode:
    response = make_response('', 304)
  else:
    try:
      data = thumbnail_of(str(path), stat.st_mtime_ns, size, on_size=sizes.append, decode=decode)
    except Busy:
      return busy_response()
    except DecodeFailed as e:
      # not "no decoder reads it": one does, and failed on this file (out of memory, a corrupt file...). Tried again
      # alone already; the server tries again in a few minutes (thumbnails.DiskCache.FAILED_TTL_S)
      response = make_response(jsonify({
        "error": f"The thumbnail decoder `{e.decoder}` failed on this file ({e.error}). The server tries again in a few minutes.",
        "reason": "thumbnail_failed", "decoder": e.decoder,
      }), 422)
      response.headers['Cache-Control'] = 'private, max-age=300'
      return response
    if sizes and (row.get('image_width'), row.get('image_height')) != tuple(sizes[-1]):
      record_image_size(input_id, sizes[-1])
    if data is None:
      response = make_response(jsonify({"error": "QA-Board can't make a thumbnail of this file's format.", "reason": "no_thumbnail"}), 404)
      response.headers['Cache-Control'] = 'private, max-age=3600'
      return response
    response = make_response(data)
    response.mimetype = 'image/jpeg'
  response.set_etag(etag)
  # The server doesn't cache the big ones: browsers keep them longer. The ETag changes with the file.
  response.headers['Cache-Control'] = 'private, max-age=86400' if is_cached(size) else 'private, max-age=604800'
  response.headers['X-Content-Type-Options'] = 'nosniff'
  return response


def preview_response(input_id):
  """
  The preview that the project's runs sent of an input (backend/input_previews.py), for who reads the project and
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
    stored = input_previews.store(project_id, input_id, data)
  except input_previews.InvalidPreview as e:
    return jsonify({"error": str(e), "reason": "invalid_preview"}), 400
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
  if not Path(path).is_file():
    return jsonify({"error": "The input's file doesn't exist (anymore?).", "reason": "missing_file"}), 404
  response = send_file(str(path), conditional=True, max_age=3600)
  response.headers['Cache-Control'] = 'private, max-age=3600'
  response.headers['X-Content-Type-Options'] = 'nosniff'
  return response
