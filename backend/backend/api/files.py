"""
The file browser's API, and who can read files under /s/.

nginx serves the files (services/nginx/snippets/qaboard-files.conf). It asks us:
- for folder listings: when the file browser asks for /s/some/folder/ with "Accept: application/json"
- whether the user can read a file, with auth_request, if the deployment enables it (snippets/qaboard-files-auth.conf)
The file browser also asks which run a folder belongs to, to redo or delete it (with the outputs API).

Who can read files:
- the outputs and artifacts folders of projects (from their storage settings in qaboard.yaml): whoever can see the
  projects stored there (backend/access/: visibility, roles, QABOARD_LOGIN_RESTRICTED_YAML's projects), with tokens'
  project restrictions
- the files runs sent over HTTP (backend/uploads.py): whoever can see their project
- QABOARD_LOGIN_RESTRICTED_YAML's "paths" (optional): any folder, e.g. "/algo/secret: {user_name: [john.doe]}",
  with the same rules as the YAML's projects; with empty rules anyone can read it.
The most specific folder decides.
And in the folders listed in QABOARD_FILES_UNIX_PERMISSIONS (e.g. /home), users only read what their Unix account can read.
"""
import logging
import os
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from flask import Response, request, jsonify, g, has_request_context

from backend.flask_app import app
from backend.database import db_session
from ..models import Project, Output, User
from ..config import files_unix_permissions_roots
from ..files import normalize, path_from_url, path_from_nginx, is_image_server_url, image_server_path, is_readable, not_readable, longest_prefix, FolderIndex, folder_and_parents, list_directory, unix_account, unix_can_read, USER_PLACEHOLDER
from .auth import get_current_user, restrictions, matches_rules, is_authorized_user
from ..access import authorize, current_actor, effective_visibility, regained, groups_hint, hides_projects, to_decide
from ..settings import setting
from .. import bucket_files, bucket_inputs, buckets, data_folders, files_host, image_server, locations, uploads
from ..storage import shared_folders
from .. import tokens as tokens_lib
from ..files import MAX_ENTRIES

logger = logging.getLogger(__name__)

NOT_READABLE = "QA-Board only reads the files in its storage and in the data folders admins add (Admin → Storage → Data folders)."


# The projects (and their storage settings) change rarely, we don't want a database query for each file
PROJECT_DIRS_TTL = 300 # seconds
_project_dirs: dict = {"expires": 0.0, "dirs": {}}


def invalidate_project_dirs():
  _project_dirs["expires"] = 0.0


def storage_settings():
  """
  (project id, what Project.storage_roots reads of its data), for every project. Not whole projects: with their
  configurations and metrics, 800 took each server process 85 MB, that it kept.
  """
  config = Project.data['qatools_config']
  rows = db_session.query(Project.id, Project.data['git']['path_with_namespace'], config['storage'], config['ci_root'], config.has_key('ci_root'))
  for project_id, repository, storage, ci_root, has_ci_root in rows:
    # `ci_root:` without a value isn't read like no ci_root
    settings = {"storage": storage, **({"ci_root": ci_root} if has_ci_root else {})}
    yield project_id, {"git": {"path_with_namespace": repository}, "qatools_config": settings}


def project_dirs() -> dict:
  """
  {folder: {project ids}} for the outputs and artifacts of every project.
  Storage settings often have a folder per user (e.g. /algo/outputs/{user}): those folders keep {user}, see FolderIndex.
  Sub-projects share the storage of their git repository: a folder lists all the projects stored there.
  """
  if not shared_folders():
    # no storage shared with runs (storage.shared_folders): qaboard.yaml's folders, written by clients, name nothing
    return {}
  now = time.monotonic()
  if now < _project_dirs["expires"]:
    return _project_dirs["dirs"]
  dirs = {}
  for project_id, data in storage_settings():
    try:
      roots = Project(id=project_id, data=data).storage_roots(user_name=USER_PLACEHOLDER)
    except Exception as e:
      logger.warning("Could not get the storage of %s: %s", project_id, e)
      continue
    for kind in ('outputs', 'artifacts'):
      if roots[kind].is_absolute():
        dirs.setdefault(normalize(str(roots[kind])), set()).add(project_id)
  _project_dirs.update(expires=now + PROJECT_DIRS_TTL, dirs=dirs)
  return dirs


_dirs_index: tuple = (None, FolderIndex({}))


def project_dirs_index() -> FolderIndex:
  """project_dirs(), to find a path's folder without going through every project's"""
  global _dirs_index
  dirs = project_dirs()
  known, index = _dirs_index
  if known is not dirs:
    index = FolderIndex(dirs)
    _dirs_index = (dirs, index)
  return index


def file_restriction(path: str):
  """
  What decides who can read a path: ("paths", description, rules) from QABOARD_LOGIN_RESTRICTED_YAML,
  ("projects", description, project ids) for the storage of projects, or None if anyone can read it.
  The most specific folder decides; with equal folders, the YAML's paths win.
  """
  rules = {}
  for prefix, perms_data in restrictions('paths').items():
    rules[normalize(prefix)] = ("paths", f"the folder {prefix}", perms_data)
  # the files runs uploaded: their path says their project (backend/uploads.py). The server chose those folders: no
  # project's qaboard.yaml decides who reads them by naming them, or a folder inside them, as its storage.
  uploaded = uploads.project_of(path)
  if uploaded:
    folder, project_id = uploaded
    rules.setdefault(folder, ("projects", f"the project {project_id}", {project_id}))
  elif found := project_dirs_index().find(path):
    folder, project_ids = found
    rules.setdefault(folder, ("projects", f"the project {sorted(project_ids)[0]}", project_ids))
  restriction = longest_prefix(path, rules)
  if restriction is None or not restriction[2]:
    return None
  return restriction


# The refusals of a project the user can't see at all: with projects.hide_from_outsiders, answered like a path of no project
HIDDEN_REASONS = ('sign_in_required', 'missing_role', 'token_project')


def check_read_access(path: str, missing=None):
  """
  None if the current user can read the path, else an error response.
  `missing`: what the caller answers for a path that doesn't exist. With projects.hide_from_outsiders, the answer for
  the paths of projects the user can't see, which must not tell that the project exists.
  """
  if setting('auth.require_sign_in') and not get_current_user(to_jsonify=False).get('is_authenticated'):
    return jsonify({"error": "Sign in to see these files.", "reason": "login"}), 401
  if bucket_inputs.is_virtual(path):
    return check_bucket_input_access(path, missing)
  # Through symlinks users could reach restricted files from public folders
  real_path = os.path.realpath(path)
  applicable = []
  for restriction in (file_restriction(path), file_restriction(real_path)):
    # nearly always the same: nginx asks for each file, and a folder can belong to hundreds of projects
    if restriction and restriction not in applicable:
      applicable.append(restriction)
  unix_root = longest_prefix(real_path, {root: root for root in files_unix_permissions_roots})
  if not applicable and not unix_root:
    # Without a storage shared with runs (storage.shared_folders), every file the server stored has its project:
    # the rest is the data folders admins added, read like before.
    if not shared_folders() and not data_folders.contains(Path(real_path)):
      return jsonify({"error": "These files don't belong to a project of this server.", "reason": "forbidden"}), 403
    return None

  user_info = get_current_user(to_jsonify=False)
  is_authenticated = bool(user_info.get('is_authenticated'))
  if unix_root:
    account = unix_account(user_info.get('user_name') if is_authenticated else None)
    if not unix_can_read(real_path, unix_root, account):
      if not is_authenticated:
        return jsonify({"error": "These files are private. Log in to see the files your account can read.", "reason": "login"}), 401
      return jsonify({"error": f"Your account ({user_info.get('user_name')}) doesn't have the permissions to read these files.", "reason": "forbidden"}), 403
  for kind, description, rules in applicable:
    if kind == "projects":
      # project roles (backend/access/), and tokens' projects. Folders shared by sub-projects: all of them.
      actor = current_actor()
      for project_id in sorted(to_decide(actor, 'project.read', rules)):
        # nginx asks for each file: public projects don't need the user's grants
        if (actor is None or actor.token is None) and effective_visibility(project_id)['effective'] == 'public':
          continue
        decision = authorize(actor, 'project.read', project_id)
        # they may have joined a group since we last read theirs: read them again, at most every few minutes
        if decision.allowed or regained(actor, decision):
          continue
        if missing is not None and hides_projects() and decision.reason in HIDDEN_REASONS:
          return missing
        if decision.reason == 'sign_in_required':
          return jsonify({"error": f"Only some users can see the project {project_id}. Log in to see these files.", "reason": "login"}), 401
        return jsonify({"error": f"Only some users can see the project {project_id}.{groups_hint(decision.groups)}", "reason": "forbidden", "project": project_id,
                        **({"groups": decision.groups.as_json()} if decision.groups is not None else {})}), 403
      continue
    if not is_authenticated:
      return jsonify({"error": f"Only some users can see {description}. Log in to see these files.", "reason": "login"}), 401
    if not matches_rules(user_info, rules):
      return jsonify({"error": f"Only some users can see {description}.", "reason": "forbidden"}), 403
  return None


_scope_projects: dict = {"expires": 0.0, "ids": ()}


def project_ids(fresh: bool = False) -> tuple:
  now = time.monotonic()
  if fresh or now >= _scope_projects["expires"]:
    _scope_projects.update(expires=now + PROJECT_DIRS_TTL, ids=tuple(sorted(id_ for (id_,) in Project.query.with_entities(Project.id).all())))
  return _scope_projects["ids"]


def reads_scope(scope: str) -> bool:
  """
  Whether the current user reads what a bucket's scope is for: a project the scope covers (a project and its
  subprojects, a group's projects), with the rules of the projects' own files (public projects: anyone who isn't a
  token). "*": who is signed in. Only projects that exist count: a group isn't public because the server's default is.
  """
  decided = g.setdefault('reads_scope', {}) if has_request_context() else {}
  if scope not in decided:
    decided[scope] = _reads_scope(scope)
  return decided[scope]


def _reads_scope(scope: str) -> bool:
  if scope == '*':
    return bool(get_current_user(to_jsonify=False).get('is_authenticated'))
  actor, seen = current_actor(), set()
  # not readable from the projects we know: from those made since we read them? People connect buckets to new projects
  for fresh in (False, True):
    for project_id in project_ids(fresh):
      if project_id in seen or not buckets.covers(scope, project_id):
        continue
      seen.add(project_id)
      if (actor is None or actor.token is None) and effective_visibility(project_id)['effective'] == 'public':
        return True
      decision = authorize(actor, 'project.read', project_id)
      if decision.allowed or regained(actor, decision):
        return True
  return False


def check_bucket_input_access(path: str, missing=None):
  """
  Who reads an input in a bucket (a path under bucket_inputs.VIRTUAL_ROOT): who reads a project that one of the
  buckets that reach it is for (`reads_scope`); the file is then read with that bucket's credentials
  (bucket_inputs.bucket_for), not another project's.
  The owners who connect a folder of a bucket for inputs show all of it to their project's readers.
  """
  not_found = missing if missing is not None else missing_file(path)
  if not bucket_inputs.connected_for(path):
    return not_found
  if bucket_inputs.find(path) is not None:
    return None
  if hides_projects():
    return not_found
  if not get_current_user(to_jsonify=False).get('is_authenticated'):
    return jsonify({"error": "Only some users can see these inputs. Log in to see them.", "reason": "login"}), 401
  return jsonify({"error": "Only the people who read the projects this bucket of inputs is connected for can see these files.", "reason": "forbidden"}), 403


def readable_file(url, *parts, explain=True):
  """
  For the API endpoints that read files the client names, like the image and video viewers': (path, None) if the
  current user can read the file `url` (/s/some/folder, then the `parts` under it: names, not encoded like URLs), else
  (None, an error response).
  Like the file browser: only files in the storage ($QABOARD_STORAGE_ROOTS, the storage locations) or in the data
  folders admins added (files.is_readable), not the server's own, and with the
  access rules of QABOARD_LOGIN_RESTRICTED_YAML. Paths are normalized first: ".." can't leave the storage.
  `explain=False`: for those that only want the path, of many files. Finding why the server doesn't read one takes most of the time.
  """
  if not url or not isinstance(url, str) or not all(isinstance(part, str) and part for part in parts):
    return None, (jsonify({"error": "Which file? Its URL is missing"}), 400)
  path = path_from_url("/".join([url.rstrip("/"), *map(quote, parts)]))
  if path is None:
    return None, (jsonify({"error": "File URLs start with /s/"}), 400)
  if not is_readable(path):
    return None, (jsonify(not_readable(path) if explain else {"error": "The server doesn't read this file", "reason": "not-listable"}), 403)
  denied = check_read_access(path)
  if denied:
    return None, denied
  if not os.path.exists(path):
    # a file its run sent to its project's bucket: the server reads a copy (backend/bucket_files.py)
    try:
      copy = bucket_files.local_copy(path)
    except buckets.BucketError as e:
      return None, (jsonify({"error": str(e), "reason": e.reason}), e.status)
    if copy is not None:
      return copy, None
  return Path(path), None


def nginx_path():
  """
  The path nginx serves, when it asks: QABOARD_ORIGINAL_PATH, its $uri (snippets/qaboard-files-auth.conf), else None.
  Like every WSGI variable, its bytes come as latin-1: file names are UTF-8, or kept as they are (surrogateescape).
  """
  uri = request.environ.get('QABOARD_ORIGINAL_PATH')
  return uri.encode('latin-1').decode('utf-8', 'surrogateescape') if uri is not None else None


def missing_file(path: str):
  """The 404 of a file or folder that doesn't exist, the same everywhere: projects.hide_from_outsiders answers it too"""
  return jsonify({"error": f"{path} doesn't exist (yet, or anymore).", "reason": "not-found"}), 404


# On our refusal, nginx answers like for a file that doesn't exist (@qaboard_files_refused, and @qaboard_image_refused for
# the image server's, in snippets/qaboard-files-server.conf)
HIDDEN_HEADER = 'X-QABoard-Hidden'


@app.route('/api/v1/files/authorize')
def authorize_files():
  """
  Whether the user can read a file: 204 if yes, else 401 (log in) or 403.
  nginx asks before serving files (auth_request): for files under /s/, with the path it serves in QABOARD_ORIGINAL_PATH
  (its $uri: decoded, `..` resolved); for the image server, with the URL in QABOARD_ORIGINAL_URI.
  With projects.hide_from_outsiders, the files of projects the user can't see are refused with X-QABoard-Hidden: nginx
  answers like for files that don't exist. Images that don't exist too: the image server isn't asked for them.
  Others can ask with ?path=/algo/some/file. With projects.hide_from_outsiders: 404 for paths that don't exist, the
  answer for those of projects the user can't see.
  """
  original_path = nginx_path()
  if files_host.on_files_host(request):
    return authorize_on_files_host(original_path)
  original_uri = request.environ.get('QABOARD_ORIGINAL_URI') if original_path is None else None
  actor = current_actor()
  images_token = actor.token if actor is not None and tokens_lib.is_images_token(actor.token) else None
  if images_token is not None and not (original_uri and is_image_server_url(original_uri)):
    # a token for images (tokens.mint_for_images): not for the files under /s/, nor for whoever asks with ?path=
    return jsonify({"error": "This token only reads the images it was made for, from the image server.", "reason": "images_token"}), 403
  if original_path is not None or (original_uri and not is_image_server_url(original_uri)):
    # files under /s/ (snippets/qaboard-files-auth.conf). nginx configurations older than QABOARD_ORIGINAL_PATH send
    # the URL as the client sent it: read like nginx does
    path = path_from_nginx(original_path) if original_path is not None else path_from_url(original_uri or '')
    if path is None:
      return jsonify({"error": "This URL isn't a file QA-Board serves.", "reason": "forbidden"}), 403
    hidden = (missing_file(path)[0], 403, {HIDDEN_HEADER: '1'})
    denied = check_read_access(path, missing=hidden)
    return denied if denied else ('', 204, {'Cache-Control': cache_control(actor)})
  if original_uri:
    # the image server's tiles: snippets/qaboard-iiif-auth.conf. nginx keeps our answer for a minute per image and user
    path = image_server_path(original_uri)
    if path is None:
      return jsonify({"error": "This image's URL can't be read.", "reason": "forbidden"}), 403
    if images_token is not None and not tokens_lib.images_allow(images_token, path):
      return jsonify({"error": "This token only reads the images it was made for.", "reason": "images_token"}), 403
    if not path:
      return '', 204
    hidden = (missing_file(path)[0], 403, {HIDDEN_HEADER: '1'})
    denied = check_read_access(path, missing=hidden)
    if denied:
      return denied
    # An image that doesn't exist gets the hidden ones' answer, before the image server: its own aren't all 404s (a
    # redirect to info.json, 400 for a bad region, 501 for a folder), they'd tell which images are hidden
    if hides_projects() and (os.path.isdir(path) or not exists(path)):
      return hidden
    return '', 204
  path = request.args.get('path')
  if not path:
    return jsonify({"error": "Missing ?path="}), 400
  path = normalize(path)
  denied = check_read_access(path, missing=missing_file(path))
  if denied:
    return denied
  if hides_projects() and not exists(path):
    return missing_file(path)
  return '', 204


def cache_control(actor) -> str:
  """
  How caches may keep a file nginx serves after our check (snippets/qaboard-files-auth.conf sends it on): answered with
  someone's credentials (a session, a token, a files host's cookie), only their browser keeps it; else anyone may, after
  asking whether it changed (no-cache: runs' files can be replaced). Private files are only served with credentials.
  """
  with_credentials = actor is not None and (actor.user is not None or getattr(actor, 'token', None) is not None)
  return 'private, no-cache' if with_credentials else 'no-cache'


def exists(path: str) -> bool:
  """Whether the server has the file, or its project's bucket"""
  return os.path.lexists(path) or bucket_files.find(path) is not None


def authorize_on_files_host(original_path):
  """
  authorize_files on a host of users' files (QABOARD_FILES_URL, backend/files_host.py), where who reads is the user of
  the host's cookie (files_host.resolve_actor). 204 if they can read the file, with the cookie renewed when it's old.
  Else 401, and nginx sends the browser to the file's URL on the app's host (snippets/qaboard-files-host.conf), which
  checks the session and sends it to the file's host with a new cookie:
  - files of another host than this one: a page of a project never reads another's in its origin
  - without a cookie: private files, and with projects.hide_from_outsiders those that don't exist (else this answer
    would say which ones do)
  With a cookie, refusals are answered like files that don't exist: never back to the app, which would send them here
  """
  path = path_from_nginx(original_path) if original_path is not None else None
  if path is None:
    return jsonify({"error": "This URL isn't a file QA-Board serves.", "reason": "forbidden"}), 403
  go_to_the_app = jsonify({"error": "Open this file from QA-Board.", "reason": "login"}), 401
  if files_host.label_of(path) != files_host.host_label(request):
    return go_to_the_app
  hidden = (missing_file(path)[0], 403, {HIDDEN_HEADER: '1'})
  denied = check_read_access(path, missing=hidden)
  if g.actor.user is not None:
    if denied:
      return hidden
    return '', 204, {'Cache-Control': cache_control(g.actor), **({'Set-Cookie': g.files_cookie} if g.files_cookie else {})}
  if denied or (hides_projects() and not exists(path)):
    return go_to_the_app
  return '', 204, {'Cache-Control': cache_control(None)}


def output_of_folder(path: str):
  """The run whose output folder is `path` or contains it (the most specific folder, else the latest run), or None"""
  # Results store the folder their client used, maybe through a symlink
  folders = {*folder_and_parents(path), *folder_and_parents(os.path.realpath(path))}
  # runs in a storage location store its URL (backend/locations.py)
  folders |= {locations.location_of(folder) for folder in folders}
  outputs = Output.query.filter(Output.output_dir_override.in_(folders)).all()
  if not outputs:
    return None
  return max(outputs, key=lambda o: (len(str(locations.local_path(o.output_dir_override))), o.id))


@app.route('/api/v1/files/open')
def open_file():
  """
  Where a file under /s/ opens, on servers with hosts for users' files (QABOARD_FILES_URL): a 302 to its project's
  host, through its /_auth that signs the user in there (backend/files_host.py), or to the file there for anonymous
  users. nginx asks when browsers open a file in a tab (snippets/qaboard-files-host.conf), with the path it serves in
  QABOARD_ORIGINAL_PATH; others ask with ?path=/algo/some/file. Refusals like the files': 401 to sign in, 403, and
  404 for the files of projects the user can't see with projects.hide_from_outsiders.
  """
  if files_host.files_url() is None:
    return jsonify({"error": "This server has no hosts of their own for users' files (QABOARD_FILES_URL).", "reason": "not-found"}), 404
  original_path = nginx_path()
  if original_path is not None:
    path = path_from_nginx(original_path)
    query = urlsplit(request.environ.get('QABOARD_ORIGINAL_URI') or '').query
  else:
    path = normalize(request.args['path']) if request.args.get('path') else None
    query = ''
  if path is None:
    return jsonify({"error": "Which file? ?path= is missing", "reason": "invalid"}), 400
  missing = missing_file(path)
  denied = check_read_access(path, missing=missing)
  if denied:
    return denied
  if hides_projects() and not exists(path):
    return missing
  actor = current_actor()
  user = actor.user if actor is not None else None
  session = g.get('session_row')
  if user is not None and session is None:
    # signed in some other way than a browser session (the files hosts' cookies end with it): sign in again
    return jsonify({"error": "Sign in to QA-Board in this browser to open this file.", "reason": "login"}), 401
  location = files_host.link(path, user.id if user is not None else None, session.id if session is not None else None, query)
  # the token signs the user in on the files host for a minute: no cache keeps it, no page learns it
  return '', 302, {'Location': location, 'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'}


@app.route('/api/v1/files/host-auth')
def files_host_sign_in():
  """
  /_auth on a host of users' files (nginx, snippets/qaboard-files-host.conf): ?token= from open_file signs the user
  in on this host, with its own cookie, then the browser goes to ?next=, the file, without the token in the address.
  An expired token (the link from the history): back to the file on the app's host, which makes a new one.
  """
  label = files_host.host_label(request)
  if not label:
    return jsonify({"error": "Not found", "reason": "not-found"}), 404
  target = request.args.get('next', '')
  if not target.startswith('/s/') or any(c in target for c in '\\\r\n\t'):
    return jsonify({"error": "Which file? ?next= must be a file's URL, /s/...", "reason": "invalid"}), 400
  headers = {'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'}
  found = files_host.read_sign_in(request.args.get('token'), label)
  if found is None:
    return jsonify({"error": "This link isn't valid here: open the file again from QA-Board.", "reason": "forbidden"}), 403, headers
  if found.expires < time.time():
    app_url = os.environ.get('QABOARD_URL', '').strip().rstrip('/')
    if app_url.startswith(('http://', 'https://')):
      return '', 302, {**headers, 'Location': app_url + target}
    return jsonify({"error": "This link expired: open the file again from QA-Board.", "reason": "login"}), 403, headers
  # the app session it was made in: signed out since (or ended), the file asks QA-Board again
  session = files_host.app_session(found.user_id, found.session_id)
  user = db_session.get(User, found.user_id) if session is not None else None
  if user is None or not user.is_active or user.status == 'pending':
    return jsonify({"error": "This account isn't signed in to QA-Board anymore: open the file again from QA-Board.", "reason": "login"}), 403, headers
  return '', 302, {**headers, 'Location': target, 'Set-Cookie': files_host.set_cookie(user.id, session, label)}


OBJECT_REDIRECT = '/__qaboard/object'
# The web app's file page (snippets/qaboard-files-server.conf), which frames users' HTML opened in a tab
FILE_PAGE = '/__qaboard/files.html'


def frames_file(content_type: str, download: bool) -> bool:
  """
  Whether nginx answers with the file page rather than the file: users' HTML, SVG and XML opened in a tab, when nginx
  says QABOARD_FRAME_HTML is on (conf.d/qaboard-files.conf). nginx decides for the extensions it knows; we do for the
  types only Python's mimetypes gives (e.g. .xht, .xsl in a project's bucket). Not for ?download, nor for what pages
  fetch, frames or images: their Sec-Fetch-Dest isn't "document". Clients that don't send it get the file.
  """
  if download or request.environ.get('QABOARD_FRAME_HTML') != 'on':
    return False
  return request.headers.get('Sec-Fetch-Dest', '').lower() == 'document' and buckets.is_active_type(content_type)


@app.route('/api/v1/files/object', methods=['GET', 'HEAD'])
def object_location():
  """
  Where a file under /s/ is when the server's storage doesn't have it: in its project's bucket, for runs that sent
  their big files there (backend/buckets.py).
  - nginx asks when it finds no file (snippets/qaboard-files.conf, with the URL in QABOARD_ORIGINAL_URI and the
    method in QABOARD_ORIGINAL_METHOD): we answer with X-Accel-Redirect to its internal location that proxies
    X-QABoard-Object-URL, a URL signed for this one file, for a few minutes. The browser never sees it: same
    origin, same headers as the server's files.
    Large downloads of buckets whose owners turned it on (bucket_files.browser_redirect: links opened in a tab or
    downloaded, ?download): a 302 to a URL signed for the file instead, with its Content-Disposition. The bytes go
    from the bucket to the browser, not through the server.
    HTML, SVG and XML opened in a tab, with QABOARD_FRAME_HTML: X-Accel-Redirect to the file page (frames_file).
  - others ask with ?path=/the/run/folder/file: a redirect to the signed URL. With X-QABoard-Redirect: browser when
    nginx would send the browser there (the dev server's relay, docs-media/demo/local-stack/fileserver.py, reads it).
  404 when the file isn't in a bucket. Same access checks as the server's files, made here again: nginx's check was
  for the path, this gives out the file.
  """
  original_uri = request.environ.get('QABOARD_ORIGINAL_URI')
  if original_uri:
    # the file nginx looked for ($uri), and the query the client sent (configurations from before: the URL alone)
    original_path = nginx_path()
    path = path_from_nginx(original_path) if original_path is not None else path_from_url(original_uri)
    download = 'download' in parse_qs(urlsplit(original_uri).query, keep_blank_values=True)
  else:
    path = normalize(request.args['path']) if request.args.get('path') else None
    download = 'download' in request.args
  if path is None:
    return jsonify({"error": "Which file? ?path= is missing"}), 400
  missing = missing_file(path)
  if not buckets.buckets():
    # most servers: nginx asks for every missing file. Said to anyone, it says nothing: no file is in a bucket
    return missing
  # projects.hide_from_outsiders: nginx also asks for the files of projects the user can't see (@qaboard_files_refused)
  denied = check_read_access(path, missing=missing)
  if denied:
    return denied
  found = bucket_files.find(path)
  if found is None or not found.relative or found.relative.split('/')[-1].startswith(uploads.TEMPORARY_PREFIX):
    return missing
  method = request.environ.get('QABOARD_ORIGINAL_METHOD') or request.method
  if original_uri and frames_file(buckets.content_type_of(found.key), download=download):
    # nginx keeps the type for the page; its location sets the rest (Cache-Control, Vary)
    return '', 200, {'X-Accel-Redirect': FILE_PAGE, 'Content-Type': 'text/html; charset=utf-8'}
  disposition = bucket_files.browser_redirect(found, method=method, download=download, fetch_mode=request.headers.get('Sec-Fetch-Mode', ''),
                                              fetch_dest=request.headers.get('Sec-Fetch-Dest', ''))
  proxied = original_uri and disposition is None
  try:
    url = buckets.sign_download(found.bucket, found.key, method='HEAD' if method == 'HEAD' else 'GET', disposition=disposition)
    # where nginx connects (for endpoints that `*` allows, an address checked now), and the Host the URL was signed for
    target, host = buckets.proxy_target(found.bucket, url) if proxied else (url, '')
  except Exception as e:
    logger.warning("Could not sign a URL for %s in %s: %s", found.key, found.bucket.url, buckets.describe(e))
    return jsonify({"error": f"The project's bucket ({found.bucket.url}) can't be reached: {e if isinstance(e, buckets.BucketError) else buckets.describe(e)}", "reason": "bucket_refused"}), 502
  # the bucket needn't know which page linked to the file
  redirect = {'Location': url, 'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'}
  if proxied:
    # nginx keeps some of this answer's headers for the file (Content-Type, Cache-Control...): nothing to keep
    return '', 200, {'X-Accel-Redirect': OBJECT_REDIRECT, 'X-QABoard-Object-URL': target, 'X-QABoard-Object-Host': host,
                     'Content-Type': buckets.content_type_of(found.key)}
  return '', 302, {**redirect, **({'X-QABoard-Redirect': 'browser'} if disposition and not original_uri else {})}


@app.route('/api/v1/files/image-server', methods=['GET', 'HEAD'])
def image_server_object():
  """
  For the image server only (backend/image_server.py): where ?path=/the/run/folder/image.tiff is, when its run keeps
  it in its project's bucket. A redirect to a URL signed for this file and this method (Cantaloupe sends HEAD, then
  ranged GETs, and follows redirects), 404 when it isn't in a bucket.
  Buckets whose endpoint `*` allows (buckets.address_checks): the file itself, read here (`relay_object`). Cantaloupe
  would look their host up itself and follow any redirect it answers, wherever it points: our connections check both.
  No user check: the request has no user. nginx checked who asks for the image on /iiif/ before the image server
  asked us, and only the image server can sign the request (&expires=&signature=, with its secret).
  """
  path = request.args.get('path')
  if not path or not image_server.verify(path, request.args.get('expires'), request.args.get('signature')):
    return jsonify({"error": "Only the image server can ask this, signed with $QABOARD_IMAGE_SERVER_SECRET.", "reason": "forbidden"}), 403
  if not path.startswith('/'):
    return jsonify({"error": "Which file? ?path=/its/absolute/path is missing"}), 400
  path = normalize(path)
  # no user here: nginx checked who asks (inputs in buckets: any bucket that reaches the file gives it)
  with bucket_inputs.for_any_reader():
    found = bucket_files.find(path)
  if found is None or not found.relative or found.relative.split('/')[-1].startswith(uploads.TEMPORARY_PREFIX):
    return jsonify({"error": f"{path} isn't in a project's bucket.", "reason": "not-found"}), 404
  if buckets.address_checks(found.bucket.options) is not None:
    return relay_object(found)
  try:
    url = buckets.sign_download(found.bucket, found.key, method='HEAD' if request.method == 'HEAD' else 'GET')
  except Exception as e:
    logger.warning("Could not sign a URL for %s in %s: %s", found.key, found.bucket.url, buckets.describe(e))
    return jsonify({"error": "The project's bucket can't be reached.", "reason": "bucket_refused"}), 502
  return '', 302, {'Location': url, 'Cache-Control': 'no-store'}


def relay_object(found):
  """A file of a bucket, read with the server's client and answered like the bucket does: HEAD, GET with a Range"""
  s3, name, key = buckets.client(found.bucket), found.bucket.name, found.key
  asked = request.headers.get('Range')
  try:
    if request.method == 'HEAD':
      answer = s3.head_object(Bucket=name, Key=key)
    else:
      answer = s3.get_object(Bucket=name, Key=key, **({"Range": asked} if asked else {}))
  except Exception as e:
    code = buckets.error_code(e)
    if code in ('404', 'NoSuchKey', 'NotFound'):
      return jsonify({"error": "The file isn't in the project's bucket.", "reason": "not-found"}), 404
    if code in ('403', 'AccessDenied'):
      # as the bucket says it: storages answer 403 for missing keys to credentials that can't list
      return jsonify({"error": "The project's bucket refused the file.", "reason": "bucket_refused"}), 403
    if code == 'InvalidRange':
      return jsonify({"error": "Range not satisfiable"}), 416
    logger.warning("Could not read %s in %s: %s", key, found.bucket.url, buckets.describe(e))
    return jsonify({"error": "The project's bucket can't be reached.", "reason": "bucket_refused"}), 502
  headers = {'Content-Length': str(answer['ContentLength']), 'Accept-Ranges': 'bytes', 'Cache-Control': 'no-store',
             'Content-Type': buckets.content_type_of(key)}
  if answer.get('ContentRange'):
    headers['Content-Range'] = answer['ContentRange']
  status = 206 if answer.get('ContentRange') else 200
  if request.method == 'HEAD':
    return Response(status=status, headers=headers)  # no body: Response('') would say Content-Length: 0
  def chunks():
    try:
      yield from answer['Body'].iter_chunks(1024 * 1024)
    finally:
      answer['Body'].close()
  return Response(chunks(), status=status, headers=headers, direct_passthrough=True)


def describe_run(output) -> dict:
  """What the file browser shows about a run, and the link to its results in QA-Board"""
  batch = output.batch
  ci_commit = batch.ci_commit
  project_id = ci_commit.project_id
  input_path = str(output.test_input.path)
  params = {"batch": batch.label} if batch.label != 'default' else {}
  params.update({"filter": input_path, "selected_views": "logs"})
  return {
    "id": output.id,
    "public_id": output.public_id,
    "folder": normalize(str(locations.local_path(output.output_dir_override))),
    "is_failed": bool(output.is_failed),
    "missed": output.missed,
    "is_pending": bool(output.is_pending),
    "is_running": bool(output.is_running),
    "deleted": bool(output.deleted),
    "input": input_path,
    "platform": output.platform,
    "configurations": output.configurations,
    "user": (output.data or {}).get('user'),
    # who really sent it (their token's account), when it was sent with one: `user` is who it says it is
    "sent_by": ((output.data or {}).get('submitted_by') or {}).get('user_name'),
    "project": project_id,
    "commit": ci_commit.hexsha,
    "batch": batch.label,
    "url": f"/{quote(project_id)}/commit/{ci_commit.hexsha}?{urlencode(params)}",
  }


@app.route('/api/v1/files/run')
def run_of_folder():
  """
  The run whose output folder is ?path=, or contains it, for the file browser's run actions: {"run": {...}}.
  {"run": null} if it's not in a run's folder.
  """
  path = request.args.get('path')
  if not path:
    return jsonify({"error": "Missing ?path="}), 400
  path = normalize(path)
  # projects.hide_from_outsiders: a folder of a project the user can't see is in no run they can see
  denied = check_read_access(path, missing=jsonify({"run": None}))
  if denied:
    return denied
  output = output_of_folder(path)
  if output is None:
    return jsonify({"run": None})
  if not is_authorized_user(None, output.batch.ci_commit.project_id):
    return jsonify({"run": None})
  return jsonify({"run": describe_run(output)})


@app.route('/s/')
@app.route('/s/<path:url_path>')
def list_files(url_path=''):
  """
  The content of a folder, as JSON. nginx sends us /s/some/folder/ when browsers ask for JSON.
  """
  path = normalize(url_path)
  denied = check_read_access(path, missing=missing_file(path))
  if denied:
    return denied
  if not is_readable(path):
    return jsonify({"error": NOT_READABLE, "reason": "not-listable"}), 403
  try:
    listing = list_directory(path)
  except NotADirectoryError:
    listing = False
  except FileNotFoundError:
    listing = None
  except PermissionError:
    return jsonify({"error": f"The QA-Board server doesn't have the permissions to read {path}.", "reason": "permissions"}), 403
  # with what the run keeps in its project's bucket (backend/bucket_files.py)
  if listing is not False:
    listing = bucket_files.merge_listing(path, listing, MAX_ENTRIES)
  if listing is False:
    return jsonify({"error": f"{path} is not a folder.", "reason": "not-found"}), 404
  if not listing:
    return missing_file(path)
  response = jsonify(listing)
  # Browsers get the file browser's page at this same URL. With Back, they show what they cached for the URL
  # (even with no-cache): if it's this JSON, users see it instead of the file browser.
  response.headers['Cache-Control'] = 'no-store'
  response.headers['Vary'] = 'Accept'
  return response
