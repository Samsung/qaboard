"""
Every route of the app against a private project and its objects, as people who must not read or change them.

Walks `app.url_map` (every rule, every method), fills the URLs with the ids of what the fixture created in
`group/secret` (a run, its batch and commit, an input, a milestone, a collection, a service account, a grant, an access
request, a token...), and calls them as:
- anonymous visitors, and dave, signed in with no role on the project: every route that isn't public must refuse
  (401, 403 or 404), whatever the method
- carol, a viewer of the project: the same for every route that changes something, and for the admin and the
  owners' ones
- a token of alice, who owns the project, restricted to other projects: refused like an outsider
- a read-only token of alice: refused on the routes that change things
The answers, refused or not, never carry what the project holds (its runs' names, inputs, messages, members' emails...).
Run with two server setups: the defaults, and the one for servers shared by several organizations
(projects.hide_from_outsiders, users.directory shared, api.hide_integer_ids): there, what outsiders are told about
the project and its objects is what they're told about names and ids that don't exist.

A route nobody classified is a "project" one: it must refuse who has no role on what it names. A new route that is
meant for others (public, or about the caller only) fails here until it's listed in the tables below, with a reason.
The owner's own GETs are called first, to check that the generic requests reach the endpoints, and at the end nothing
the project holds has changed. tests/test_security.py checks from the code that routes that change things need a login.
Not covered, for lack of objects to name: routes of runs started by agents, commit artifacts, storage jobs and exports,
videos, and project buckets (their ids).
"""
import json
import re

import pytest

from .conftest import new_token, bearer
from .test_access import ingest, team, PROJECT, SHA, STORAGE  # noqa: F401 (fixture)
from .test_public_ids import setting  # noqa: F401 (fixture)


MISSING = 'group/absent'
MISSING_SHA = 'd' * 40
MISSING_ID = '99999'

# Who may call each route, by endpoint name. Anything not listed is "project": the project's, or one of its objects.
#   public  answers to anyone and has nothing of the projects: signing in, the API's description, hooks with their own secret
#   self    needs a signed-in user and answers about them only (preferences, their tokens, their audit events...)
#   project needs a role on the project of what it reads or changes: outsiders are refused; viewers can't change things
#   owned   the same, and viewers can't read either: owners', admins', or only the objects' creator's
#   reads   the same, and viewers can call it too: POSTs that don't change what the project holds
#   admin   admins only
PUBLIC = {
  'get_site_config': "what the web app needs before signing in",
  'health': "liveness probe",
  'openapi_json': "describes the API, not the data",
  'api_docs': "the API's docs page",
  'api_docs_redirect': "the API's docs page",
  'get_current_user': "who am I: anonymous or the caller",
  'auth_post': "signing in",
  'signup': "signing up, if the server allows it",
  'logout': "ends the caller's own session",
  'saml_auth': "signing in with SAML",
  'sign_in_providers': "the sign-in page's buttons",
  'oidc_start': "signing in",
  'oidc_callback': "signing in",
  'pending_signup_info': "a first sign-in's choice of user name, for the browser that signed in",
  'check_pending_signup_name': "a first sign-in's choice of user name, for the browser that signed in",
  'create_pending_signup': "a first sign-in's choice of user name, for the browser that signed in",
  'device_code': "`qa auth login`: the device asks for a code",
  'device_token': "`qa auth login`: the device exchanges its code",
  'token_exchange': "CI exchanges its own signed identity for a token (backend/ci_trust.py)",
  'my_access_request': "the pending user's request for access to the server",
  'verify_email': "confirming an email address, with the emailed code",
  'resend_verification_email': "sign-up: sends to the address the account has",
  'request_password_reset': "sends to the address the account has, answers the same for any",
  'check_password_reset': "the emailed code's",
  'reset_password': "the emailed code's",
  'oauth_metadata': "the OAuth server's description",
  'oauth_authorize': "the apps' consent flow, sends to sign in",
  'oauth_token': "apps authenticate themselves (client id, code verifier)",
  'oauth_revoke': "apps authenticate themselves",
  'setup_status': "a new server's first admin",
  'setup_first_admin': "a new server's first admin, with its setup token",
  'static': "the web app's static files",
  'metrics': "Prometheus, with its own token or network allow-list",
  'image_server_object': "the image server, signed with its secret",
  'usage_events': "usage events of the web app and `qa`: they name no project data (ingest.auth)",
  'github_webhook': "git hosts' push hooks, with their own secret",
  'gitlab_webhook': "git hosts' push hooks, with their own secret",
  'gitea_webhook': "git hosts' push hooks, with their own secret",
  'bitbucket_webhook': "git hosts' push hooks, with their own secret",
}
SELF = {
  'get_preferences': "the caller's", 'update_preferences': "the caller's",
  'my_audit_events': "the caller's own events", 'my_groups': "the caller's", 'refresh_my_groups': "the caller's",
  'my_limits': "the caller's", 'my_usage': "the caller's", 'my_sessions': "the caller's", 'revoke_my_other_sessions': "the caller's",
  'my_identities': "the caller's", 'change_password': "the caller's", 'list_tokens': "the caller's", 'new_token': "the caller's",
  'create_token': "the caller's", 'list_my_apps': "the caller's", 'get_oauth_consent': "the caller's", 'answer_oauth_consent': "the caller's",
  'get_device': "the caller's", 'approve_device': "the caller's", 'send_feedback': "written by the caller",
  'directory': "member pickers: users.directory says whom the caller finds",
  'get_projects': "the projects the caller can see",
  'get_commit_projects': "the projects the caller can see, with a commit's runs",
  'create_project': "anyone the namespace lets create one (projects.create): their own project",
  'check_new_project': "the New project dialog: says what the caller may know about a name",
  'storage_overview': "the caller's storage usage", 'storage_users': "storage usage of those the caller may see (storage.others_visible_to)",
  'storage_items': "the caller's", 'storage_folders': "the caller's", 'storage_exports': "the caller's",
  'storage_jobs': "the caller's", 'storage_rules': "the rules of projects the caller can read",
  'my_storage_quotas': "the caller's", 'storage_untracked': "admins' (answers the caller's own: none)",
  'activity_overview': "the runs the caller can see", 'activity_items': "the runs the caller can see", 'activity_runs': "the runs the caller can see",
  'activity_fail': "marks the caller's own runs as failed, and refuses projects they can't change",
  'task_celery': "an SSH session on a Celery worker (WebCDE), for any signed-in user: no project. Off here, as on new servers",
  'audit_actions': "the labels of audit events: no data", 'storage_delete_exports': "the caller's own", 'storage_delete': "deletes the caller's own runs",
  'storage_delete_untracked': "deletes files only their owners may, from the latest scan",
  'authorize_upload': "nginx's check before a file's body: a token that can send results. The file's endpoint checks the project",
  'get_person': "people's pages: who someone is, never their email", 'get_person_projects': "someone's work in the projects the caller can read",
}
# POSTs that don't change what the project holds, and what viewers and read-only tokens may call
READS = {
  'check_tuning': "dry run: says what starting a batch would do",
  'storage_preview': "dry run of a delete",
  'favorite_collection': "the caller's favorites", 'favorite_milestone': "the caller's favorites",
  'request_project_access': "outsiders ask the owners for a role",
  'post_project_view': "recently viewed: signed-out visitors aren't counted (204, nothing saved)",
  'favorite_group': "the caller's favorites",
  'image_access': "tokens to read the images the caller can read",
  'find_annotations': "annotations of many inputs: a POST for the list of inputs",
  'import_milestones': "answers 200, with what it refused in `skipped`",
  'create_annotation_set': "anyone who reads the project makes sets of annotations: annotations are shared like the inputs",
  'import_annotations': "the same, with their annotations",
}
# the project's owners' (or the objects' creator's), and admins'
OWNED = {
  'create_service_account', 'get_service_account', 'update_service_account', 'delete_service_account',
  'create_service_account_token', 'revoke_service_account_token', 'create_ci_trust', 'delete_ci_trust',
  'revoke_token', 'revoke_my_session', 'revoke_my_app', 'unlink_my_identity',
  'project_audit', 'decide_project_access', 'decide_storage_quota', 'set_agent_dispatch', 'delete_agent_dispatch',
  'project_storage', 'save_project_bucket', 'change_project_bucket', 'preview_project_bucket',
}
ADMIN_ENDPOINTS = {'admin_buckets'}
# Routes that can't be called with a generic request: the reason, and where they're checked
SKIPPED: dict = {}

# self routes that anonymous visitors may call: they answer what a visitor can see
SELF_FOR_ANONYMOUS = {'get_projects', 'get_commit_projects', 'directory', 'check_new_project', 'audit_actions'}
# Objects found by their id: sequential ids must not list private projects, so outsiders get the 404 of ids that don't exist,
# without the project's name or its owners, even when the server doesn't hide projects (access/__init__.py hidden_refusal)
OBJECT_IDS = {'output_id', 'batch_id', 'collection_id', 'milestone_id', 'request_id', 'account_id', 'grant_id', 'set_id', 'annotation_id'}
BODY_IDS = {'stop_batch', 'redo_batch', 'rename_batch', 'move_batch'}
# What outsiders can tell with projects.hide_from_outsiders, because it is what the request names, not who has what.
# (The files under /s/ and the image server's images answer like paths of no project since December 2026:
# authorize_files, run_of_folder, list_files. What nginx asks about images: test_images_of_hidden_projects_are_refused_like_missing_ones)
HIDDEN_DIFFERS = {}
# With projects.hide_from_outsiders, they answer what they answer for what doesn't exist, which isn't a refusal
ANSWERED_LIKE_ABSENT = {'run_of_folder': '{"run": null}, as for folders in no run'}
# Answers "done" to callers who can't see what they delete, and deletes nothing (checked at the end)
IDEMPOTENT = {('update_output', 'DELETE'): "deleting a run that isn't there (anymore) is done: the same for runs the caller can't see"}
# Routes the owner's GET can't reach with the fixture's objects: they're refused to the others by the same checks as their siblings
UNCHECKED_CONTROL = {
  'agent_request_log': "needs a batch run by an agent",
  'get_commit_artifacts': "needs artifacts sent with `qa save-artifacts`",
  'get_project_artifacts': "needs artifacts saved with `qa save-artifacts`",
  'export_to_folder': "deprecated: GET is refused to everyone, POST is walked",
  'proxy_gitlab': "proxies to the hosts admins list (QABOARD_PROXY_HOSTS)",
  'input_file_content': "the input is a text file: not shown (415)",
  'input_thumbnail': "the input's database isn't mounted here",
  'get_annotations': "needs an annotation source",
  'get_video_info': "needs a video the server can decode", 'get_video_pixels': "needs a video the server can decode",
  'storage_job': "needs a deletion job", 'storage_job_errors': "needs a deletion job",
  'user_picture': "needs a picture",
  'object_location': "needs a project's bucket",
  'list_input_bucket_files': "needs a bucket connected for inputs (integration_tests/test_bucket_inputs.py)",
  'sign_input_bucket_files': "needs a bucket connected for inputs (integration_tests/test_bucket_inputs.py)",
  'files_host_sign_in': "answers on the hosts of users' files only (QABOARD_FILES_URL, their /_auth): 404 here",
  'get_export': "needs an export made later (integration_tests/test_exports.py: 404 to others)",
  'download_export': "needs an export made later (integration_tests/test_exports.py: 404 to others)",
  'agent_export_file': "needs an agent's claim and its token (integration_tests/test_export_agents.py)",
}
# They're sent a project's name and say what they know about it (only what outsiders may know: compared in the shared-server setup)
ECHOES_THE_NAME = {
  'check_new_project': "sent the name", 'create_project': "sent the name",
  'my_audit_events': "dave's own access request names it",
  'metrics': "the backend's own port, inside the deployment: nginx doesn't route it, the admin checklist says so (monitoring.py)",
}
SAFE = {'GET', 'HEAD'}
# redirects to another host, that the test client can't follow: who can read gets a 302 there, the others a refusal
LEAVES_THE_APP = {'open_file': 'links to the host of users\' files (QABOARD_FILES_URL)'}


def kind_of(rule, endpoint: str) -> str:
  if endpoint in SKIPPED:
    return 'skipped'
  if endpoint in PUBLIC:
    return 'public'
  if endpoint in SELF:
    return 'self'
  if endpoint in READS:
    return 'reads'
  if rule.rule.startswith('/api/v1/admin/') or endpoint in ADMIN_ENDPOINTS or endpoint.startswith('admin_'):
    return 'admin'
  return 'owned' if endpoint in OWNED else 'project'


@pytest.fixture
def world(team, setting, make_client):
  """What group/secret holds, and who can reach it. team: alice owns it, bob develops, carol views, dave has nothing, root is an admin"""
  from backend.database import db_session
  from backend.models import Project, Output, Batch, UserSession, User
  from backend.api.files import invalidate_project_dirs
  alice, bob, carol, dave, root = (team[name] for name in ('alice', 'bob', 'carol', 'dave', 'root'))
  # the run's folders are the project's storage: the files browser tells who reads them
  project = Project.query.filter(Project.id == PROJECT).one()
  project.data = {**project.data, "qatools_config": {"storage": str(STORAGE)}}
  db_session.commit()
  invalidate_project_dirs()
  folder = STORAGE / PROJECT / 'output'
  folder.mkdir(parents=True, exist_ok=True)
  from PIL import Image, PngImagePlugin
  info = PngImagePlugin.PngInfo()
  info.add_text('comment', 'secret-file-content')
  Image.new('RGB', (4, 4), (255, 0, 0)).save(folder / 'secret-image.png', pnginfo=info)
  # what the project holds, with texts the answers to outsiders must never carry
  assert ingest(make_client(), batch_label='secret-batch', rel_input_path='inputs/secret-input.txt').status_code == 200
  output = Output.query.join(Batch).filter(Batch.label == 'secret-batch').one()
  batch_id, output_id = output.batch_id, output.id
  input_id = output.test_input_id
  milestone = alice.post('/api/v1/milestones', json={"project": PROJECT, "label": "secret-milestone", "commit": SHA, "shared": True})
  assert milestone.status_code == 201, milestone.get_json()
  collection = alice.post('/api/v1/collections', json={"project": PROJECT, "name": "secret-collection", "inputs": [input_id]})
  assert collection.status_code == 201, collection.get_json()
  annotation_set = alice.post('/api/v1/annotation-sets', json={"project": PROJECT, "name": "secret-set", "visibility": "project"})
  assert annotation_set.status_code == 201, annotation_set.get_json()
  annotation = alice.post(f'/api/v1/inputs/{input_id}/annotations', json={"set": annotation_set.get_json()["id"], "region": {"x": 0, "y": 0, "w": 1, "h": 1}, "labels": ["secret-label"]})
  assert annotation.status_code == 201, annotation.get_json()
  account = alice.post('/api/v1/service-accounts', json={"name": "secret-bot", "project": PROJECT, "role": "developer"})
  assert account.status_code == 201, account.get_json()
  request_ = dave.post('/api/v1/project/access/requests', json={"project": PROJECT, "role": "viewer"})
  assert request_.status_code == 201, request_.get_json()
  grants = alice.get(f'/api/v1/project/access?project={PROJECT}').get_json()["grants"]
  alice_token = new_token(alice)
  alice_session = UserSession.query.join(User).filter(User.user_name == 'alice').first()
  values = {
    "output_id": output_id, "batch_id": batch_id, "input_id": input_id, "milestone_id": milestone.get_json()["id"],
    "collection_id": collection.get_json()["id"], "set_id": annotation_set.get_json()["id"], "annotation_id": annotation.get_json()["id"], "account_id": account.get_json()["id"], "grant_id": grants[0]["id"],
    "request_id": request_.get_json()["id"], "token_id": alice_token["id"], "session_id": alice_session.id if alice_session else 1,
    "commit_id": SHA, "hexsha": SHA, "project_id": PROJECT, "path": 'output/secret-image.png', "branch": 'master', "user_id": team['ids']['alice'],
    "policy_id": 1, "bucket_id": 1, "job_id": 1, "export_id": 1, "identity_id": 1, "command_id": 1, "source_id": 'x',
    "provider_id": 'x', "group_id": 1, "id": 'x', "name": 'alice', "url_path": str(STORAGE / PROJECT / 'output').lstrip('/') + '/', "filename": 'x', "issuer_path": 'x',
  }
  db_session.remove()
  # the way `qa` sends results: with a token (ingest.auth's default), not anonymously
  setting('QABOARD_INGEST_AUTH', 'token')
  # as on new servers: the signed-in users of the walk don't start SSH sessions on Celery workers (task_celery)
  setting('QABOARD_ACTIONS_SSH_SESSIONS', 'false')
  return {"values": values, "folder": str(STORAGE / PROJECT / 'output'), "team": team, "tokens": {
    # alice owns the project: tokens that can't use it
    "other_projects": new_token(alice, projects=['other/*'])["token"],
    "read_only": new_token(alice, scopes=['read'])["token"],
  }}


def missing_world(world) -> dict:
  """The same values, for a project and objects that don't exist"""
  values = {k: (MISSING_ID if isinstance(v, int) else v) for k, v in world["values"].items()}
  values.update(commit_id=MISSING_SHA, hexsha=MISSING_SHA, project_id=MISSING, path='output/absent.txt',
                url_path=values["url_path"].replace(PROJECT, MISSING))
  return values


def by_id(rule) -> bool:
  if rule.endpoint == 'delete_commit':
    # a commit's id alone, in any project
    return 'project_id' not in rule.arguments
  return rule.endpoint not in ('agent_report', 'agent_request_log') and (bool(OBJECT_IDS & set(rule.arguments)) or rule.endpoint in BODY_IDS)


def request_for(rule, kind: str, values: dict, project: str, folder: str, commit: str):
  """(url, query, json body) of a call: the route's parameters, and what endpoints commonly read from `?` and from the body"""
  url = re.sub(r'<(?:[^:<>]+:)?([^<>]+)>', lambda m: str(values.get(m.group(1), '1')), rule.rule)
  if kind in ('public', 'self'):
    # they read nothing of a project: what they answer can't echo its name
    query, body = {}, {}
    if rule.endpoint == 'directory':
      query = {"q": "caro"}
    if rule.endpoint == 'check_new_project':
      query = {"project": project}
    if rule.endpoint == 'create_project':
      body = {"project": project}
    if rule.endpoint == 'activity_fail':
      body = {"ids": [values["output_id"]]}
    return url, query, body
  file = f"{folder}/secret-image.png"
  query = {
    "project": project, "commit": commit, "branch": 'master', "batch": 'default', "name": 'extra-batches', "q": 'secret',
    "path": file, "image_url": f"/s{file}", "image_url_ref": f"/s{file}", "video_url": f"/s{file}", "url": f"/s{file}",
    "x": 0, "y": 0, "w": 1, "h": 1, "scale": 1,
    "frame": 0, "lo": 0, "hi": 1, "new_commit_id": commit, "database": str(STORAGE / "database"),
    "scope": "all", "shared": 1, "group": 'batch', "ref": 'secret-collection',
  }
  body = {
    "project": project, "commit_sha": commit, "commit": commit, "hexsha": commit, "commit_hexsha": commit, "commit_project_id": project,
    "batch": 'default', "batch_label": 'default', "label": 'x', "id": values["batch_id"], "batch_id": values["batch_id"],
    "output_id": values["output_id"], "ids": [values["output_id"]], "name": 'x', "role": 'viewer',
    "subject": {"type": "user", "id": values["account_id"]}, "visibility": 'private', "archived": True, "is_failed": True,
    "metrics": {"a": 1}, "gate": {"rules": []}, "groups": {}, "filters": {}, "to": project, "new_commit_id": commit,
    "database": str(STORAGE / "database"), "rel_input_path": 'inputs/x.txt', "configurations": ['base'], "size": 1,
    # collections and inputs; annotations, in a set of the project
    "set": values["set_id"], "region": {"x": 0, "y": 0, "w": 1, "h": 1},
    "inputs": [{"database": str(STORAGE / "database"), "path": "inputs/x.txt"}], "group": None,
    # the image and video viewers name files by their run's folder and their path in it
    "output_dir_url_new": f"/s{folder}", "output_dir_url_ref": f"/s{folder}", "path": 'secret-image.png',
    "images": [{"output_dir_url": f"/s{folder}", "path": 'secret-image.png'}],
    # exports, milestones, storage
    "runs": [{"id": values["output_id"], "side": "a", "fields": [], "regions": []}], "section": 'shared',
    "milestones": {project: {"k": {"label": "x", "commit": commit}}}, "paths": [file],
    "subject_": 'project', "scope": project, "limit": 1000, "message": "more", "place": None,
  }
  body["subject"] = {"type": "user", "id": values["account_id"]}
  if rule.endpoint in ('set_storage_quota', 'request_storage_quota'):
    body["subject"] = 'project'
  if by_id(rule):
    # not told which project: what's asked for is found by its id alone
    query.pop("project")
    body.pop("project")
    body.pop("scope")
  if rule.endpoint == 'favorite_group':
    body["group"] = 'x'
  if rule.endpoint in ('project_storage', 'project_storage_destination'):
    query["scope"] = project
  if rule.endpoint == 'list_metadata_values':
    query["key"] = 'k'
  if rule.endpoint == 'get_inputs_by_path':
    # the secret run's
    query["path"] = 'inputs/secret-input.txt'
    query.pop("database")
  return url, query, body


def snapshot(values: dict) -> dict:
  """What the walk must not change"""
  from backend.database import db_session
  from backend.models import Output, Batch, CiCommit, Milestone, RoleGrant, Project, User
  from backend.models import Collection, Annotation
  db_session.remove()
  output = Output.query.filter(Output.id == values["output_id"]).one()
  project = Project.query.filter(Project.id == PROJECT).one()
  return {
    "runs": Output.query.count(), "batches": Batch.query.count(), "commits": CiCommit.query.count(), "milestones": Milestone.query.count(),
    "collections": Collection.query.count(), "annotations": Annotation.query.count(), "grants": RoleGrant.query.count(), "users": User.query.count(),
    "run": [output.is_failed, output.is_pending, output.metrics, output.data.get('batch') if output.data else None],
    "batch": output.batch.label, "project": project.data, "archived": project.archived_at is not None,
  }


class Verdict:
  """What a response shows"""
  def __init__(self, response):
    self.status = response.status_code
    self.text = response.get_data(as_text=True)
    try:
      self.json = json.loads(self.text)
    except ValueError:
      self.json = None

  def refused(self) -> bool:
    return self.status in (401, 403, 404)


# What nobody outside the project may read, whatever the answer is. user names appear in the strict setup only: the
# default server lets people find each other (users.directory "everyone")
LEAKS = ['secret-batch', 'secret-input', 'secret-commit-message', 'secret-file-content', 'secret-milestone', 'secret-collection', 'secret-bot',
         'alice@example.com', 'bob@example.com', 'carol@example.com', 'root@example.com']
MEMBERS = ['alice', 'bob', 'carol']


def leaked(text: str, strict: bool, allowed=()):
  found = [leak for leak in LEAKS if leak in text]
  if strict:
    found += [name for name in MEMBERS if re.search(rf'\b{name}\b', text) and name not in allowed]
  return found


def same(verdict, replacements: dict) -> str:
  """The answer with what names the project and its objects replaced: what must be the same for hidden things and absent ones"""
  text = verdict.text
  try:
    text = json.dumps(json.loads(text), sort_keys=True)
  except ValueError:
    pass
  for value, placeholder in replacements.items():
    text = re.sub(rf'(?<![\w.-]){re.escape(str(value))}(?![\w-])', placeholder, text)
  return f"{verdict.status} {text}"


def walk(app):
  """(rule, method, endpoint) of every route: the trailing-slash twins are one"""
  seen = set()
  for rule in sorted(app.url_map.iter_rules(), key=lambda r: r.rule):
    path = rule.rule.rstrip('/') or '/'
    for method in sorted(rule.methods - {'OPTIONS', 'HEAD'}):
      if (path, method) in seen:
        continue
      seen.add((path, method))
      yield rule, method, rule.endpoint


@pytest.mark.parametrize('strict', [False, True], ids=['defaults', 'shared-server'])
def test_every_route_refuses_who_has_no_role(world, app, make_client, setting, strict, monkeypatch):
  # users' files on a host of their own (api/files.py open_file): links there are made for who can read
  monkeypatch.setenv('QABOARD_FILES_URL', 'https://qaboard-files.example.net')
  if strict:
    setting('QABOARD_HIDE_FROM_OUTSIDERS', '1')
    setting('QABOARD_USERS_DIRECTORY', 'shared')
    setting('QABOARD_HIDE_INTEGER_IDS', '1')
    # where anyone may create projects, a name that's taken can't be hidden from who could create it (test_hidden_projects.py)
    setting('QABOARD_PROJECTS_CREATE', 'namespace-members')
  team = world["team"]
  values, folder = world["values"], world["folder"]
  absent = missing_world(world)
  # ids and names to replace when comparing what hidden objects and absent ones answer
  replacements = {PROJECT: '<project>', MISSING: '<project>', SHA: '<sha>', MISSING_SHA: '<sha>', 'secret': '<name>', 'absent': '<name>',
                  **{str(v): '<id>' for v in values.values() if isinstance(v, int)}, MISSING_ID: '<id>'}
  callers = {
    "anonymous": make_client(),
    "alice": team['alice'],
    "dave (no role)": team['dave'],
    "carol (viewer)": team['carol'],
    "alice's token for other projects": make_client(),
    "alice's read-only token": make_client(),
  }
  headers = {"alice's token for other projects": bearer(world["tokens"]["other_projects"]),
             "alice's read-only token": bearer(world["tokens"]["read_only"])}
  problems, calls = [], 0
  endpoints = set()
  before = snapshot(values)
  # control: the generic requests are valid, or the refusals below could be answers to bad parameters. The owner reads what they refuse
  for rule, method, endpoint in walk(app):
    kind = kind_of(rule, endpoint)
    if method in SAFE and kind in ('project', 'owned') and endpoint not in UNCHECKED_CONTROL and not (rule.endpoint == 'list_files' and rule.rule == '/s/'):
      url, query, body = request_for(rule, kind, values, PROJECT, folder, SHA)
      response = callers["alice"].open(url, method=method, query_string=query, follow_redirects=endpoint not in LEAVES_THE_APP)
      if response.status_code >= 400:
        problems.append(f"control: alice, who owns the project, gets {response.status_code} on {method} {rule.rule} ({endpoint}): {response.get_data(as_text=True)[:120]}")
  for rule, method, endpoint in walk(app):
    endpoints.add(endpoint)
    kind = kind_of(rule, endpoint)
    if kind == 'skipped':
      continue
    writes = method not in SAFE
    # POSTs that only read (the image viewers' comparisons) are for tokens that read
    reads_only = getattr(app.view_functions[endpoint], 'reads_only', False) is True
    for who, client in callers.items():
      if who == "alice":
        continue
      if who == "carol (viewer)" and (not (writes or kind in ('admin', 'owned')) or kind == 'reads' or reads_only):
        continue
      if who == "alice's token for other projects" and kind in ('public', 'self'):
        continue
      if who == "alice's read-only token" and (not writes or kind not in ('project', 'owned') or reads_only):
        continue
      url, query, body = request_for(rule, kind, values, PROJECT, folder, SHA)
      response = client.open(url, method=method, query_string=query, json=body if writes else None, headers=headers.get(who, {}), follow_redirects=endpoint not in LEAVES_THE_APP)
      calls += 1
      verdict = Verdict(response)
      label = f"{method} {rule.rule} ({endpoint}) as {who}"
      if verdict.status >= 500:
        problems.append(f"{label}: {verdict.status} {verdict.text[:150]}")
        continue
      # nobody gets the project's data, whatever the answer is
      # members know each other: viewers see the project's members
      own = ['dave'] if who.startswith('dave') else MEMBERS if who.startswith('carol') else []
      if found := leaked(verdict.text, strict and kind != 'public', own):
        problems.append(f"{label}: the answer has {found}: {verdict.text[:150]}")
      if kind in ('public', 'self') and who in ("anonymous", "dave (no role)") and PROJECT in verdict.text and endpoint not in ECHOES_THE_NAME:
        problems.append(f"{label}: the answer names the private project: {verdict.text[:150]}")
      if kind == 'public':
        continue
      if kind == 'self':
        if who == "anonymous" and verdict.status != 401 and endpoint not in SELF_FOR_ANONYMOUS:
          problems.append(f"{label}: {verdict.status}, expected 401: {verdict.text[:150]}")
        continue
      if kind == 'admin':
        if verdict.status not in (401, 403):
          problems.append(f"{label}: {verdict.status}, expected 401/403: {verdict.text[:150]}")
        continue
      if kind == 'reads' and ((who == "anonymous" and endpoint == 'post_project_view') or (who.startswith('dave') and endpoint == 'request_project_access')):
        continue
      if (endpoint, method) in IDEMPOTENT and verdict.status == 200:
        continue
      if not verdict.refused() and not (strict and endpoint in ANSWERED_LIKE_ABSENT):
        problems.append(f"{label}: {verdict.status}, expected a refusal (401/403/404): {verdict.text[:150]}")
        continue
      if by_id(rule) and who in ("anonymous", "dave (no role)"):
        if PROJECT in verdict.text or (who != "anonymous" and verdict.status != 404):
          problems.append(f"{label}: found by id, it must answer like ids that don't exist (404, no project name): {verdict.status} {verdict.text[:150]}")
          continue
      # servers shared by several organizations: what outsiders are told is what they're told about what doesn't exist
      if strict and who in ("anonymous", "dave (no role)") and endpoint not in HIDDEN_DIFFERS:
        url_, query_, body_ = request_for(rule, kind, absent, MISSING, folder.replace(PROJECT, MISSING), MISSING_SHA)
        twin = Verdict(client.open(url_, method=method, query_string=query_, json=body_ if writes else None, follow_redirects=endpoint not in LEAVES_THE_APP))
        if same(verdict, replacements) != same(twin, replacements):
          problems.append(f"{label}: hidden and absent differ:\n      {same(verdict, replacements)[:200]}\n      {same(twin, replacements)[:200]}")
  # nothing was changed
  after = snapshot(values)
  if after != before:
    problems.append(f"the walk changed what the project holds: {before} -> {after}")
  # a new route is "project" by default: it must refuse. The table's entries must exist
  stale = sorted((set(PUBLIC) | set(SELF) | set(READS) | OWNED | ADMIN_ENDPOINTS | set(SKIPPED)) - endpoints)
  assert not stale, f"The tables name endpoints that don't exist: {stale}"
  assert calls > 700, calls
  assert not problems, f"{len(problems)} problems:\n" + "\n".join(problems)


def test_images_of_hidden_projects_are_refused_like_missing_ones(world, make_client, setting):
  """
  What the backend answers when nginx asks who reads an image of the image server (snippets/qaboard-iiif-auth.conf).
  nginx reads the status and X-QABoard-Hidden: tests/test_nginx_files.py checks what it does of them
  """
  from urllib.parse import quote
  folder, team = world["folder"], world["team"]
  image, others = f"{folder}/secret-image.png", {
    "of the same project": f"{folder}/absent.png",
    "of no project": f"{folder.replace(PROJECT, MISSING)}/secret-image.png",
    "in the files runs send, of no project": f"{STORAGE}/{MISSING}/runs/1/secret-image.png",
  }

  def asks(client, path, rest, headers=None):
    uri = f"/iiif/2/{quote(path.lstrip('/'), safe='')}{rest}"
    response = client.get('/api/v1/files/authorize', headers=headers or {}, environ_overrides={"QABOARD_ORIGINAL_URI": uri})
    return response.status_code, response.headers.get('X-QABoard-Hidden')

  outsiders = {"anonymous": (make_client(), None, 401), "dave (no role)": (team['dave'], None, 403),
               "alice's token for other projects": (make_client(), bearer(world["tokens"]["other_projects"]), 403)}
  # the default server: the refusals say that there's something, the image server says what doesn't exist
  for who, (client, headers, refusal) in outsiders.items():
    assert asks(client, image, '/info.json', headers) == (refusal, None), who
    assert asks(client, others["of no project"], '/info.json', headers) == (204, None), who
  setting('QABOARD_HIDE_FROM_OUTSIDERS', '1')
  for rest in ('/info.json', '/full/max/0/default.jpg', '', '/bad/max/0/default.jpg'):
    for who, (client, headers, _) in outsiders.items():
      for path in (image, *others.values(), folder, folder.replace(PROJECT, MISSING)):
        assert asks(client, path, rest, headers) == (403, '1'), (who, path, rest)
    # who reads the project
    assert asks(team['carol'], image, rest) == (204, None)
    assert asks(team['carol'], others["of the same project"], rest) == (403, '1')
