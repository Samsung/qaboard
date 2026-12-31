"""
Roles on projects (docs/design/user-management.md, Appendix D): visibility, grants, groups, access requests, and every
project endpoint as an outsider, a viewer and a developer of a private project.
"""
import os
import datetime
from backend import clock
from pathlib import Path

import pytest

from .conftest import login, new_token, bearer, make_projects, queries_of


PROJECT = 'group/secret'
SHA = 'c' * 40
STORAGE = Path(os.environ.get('QABOARD_STORAGE_ROOTS', '/tmp').split(':')[0])


def ingest(client, project=PROJECT, headers=None, **extra):
  payload = {
    "project": project, "commit_sha": SHA, "commit_branch": "master", "commit_authored_datetime": "2026-10-01T12:00:00+00:00",
    "commit_message": "a commit", "commit_committer_name": "Alice", "commit_parents": [],
    "batch_label": "default", "job_type": "local", "platform": "linux", "user": "alice", "configurations": ["base"],
    "extra_parameters": {}, "database": str(STORAGE / "database"), "rel_input_path": "inputs/a.txt", "input_type": "",
    "is_pending": False, "metrics": {"loss": 1.0}, **extra,
  }
  return client.post('/api/v1/output/', json=payload, headers=headers or {})


def ids(project=PROJECT):
  from backend.database import db_session
  from backend.models import Output, Batch, CiCommit
  db_session.remove()
  output = Output.query.join(Batch).join(CiCommit).filter(CiCommit.project_id == project).first()
  return output.batch.id, output.id


@pytest.fixture
def team(client, logged_in, monkeypatch):
  """group/secret, private: alice owns it, bob is a developer, carol a viewer, dave nothing. root is an admin."""
  monkeypatch.setenv('QABOARD_ADMINS', 'root')
  assert ingest(client).status_code == 200
  users = {name: logged_in(name) for name in ('root', 'alice', 'bob', 'carol', 'dave')}
  from backend.models import User
  user_ids = {u.user_name: u.id for u in User.query.all()}
  root = users['root']
  for name, role in [('alice', 'owner'), ('bob', 'developer'), ('carol', 'viewer')]:
    response = root.post('/api/v1/project/access/grants', json={"project": PROJECT, "subject": {"type": "user", "id": user_ids[name]}, "role": role})
    assert response.status_code == 201, response.get_json()
  assert users['alice'].post('/api/v1/project/access/visibility', json={"project": PROJECT, "visibility": "private"}).status_code == 200
  users['ids'] = user_ids
  return users


def test_defaults_keep_todays_behaviour(client, logged_in):
  """Public projects, and signed-in users are developers: as before roles"""
  assert ingest(client).status_code == 200
  batch_id, _ = ids()
  assert client.get(f'/api/v1/commits?project={PROJECT}').status_code == 200
  dave = logged_in('dave')
  assert dave.post('/api/v1/batch/rename/', json={"id": batch_id, "label": "renamed"}).status_code == 200
  access = dave.get(f'/api/v1/project/access?project={PROJECT}').get_json()
  assert (access["my_role"], access["via"], access["can_manage"]) == ("developer", "signed_in", False)
  assert access["visibility"] == {"effective": "public", "own": None, "inherited_from": None, "default": "public", "parent": "public"}
  assert client.get(f'/api/v1/project/access?project={PROJECT}').get_json()["my_role"] == "viewer"


def test_signed_in_users_as_viewers(client, logged_in, monkeypatch):
  monkeypatch.setenv('QABOARD_SIGNED_IN_ROLE', 'viewer')
  assert ingest(client).status_code == 200
  batch_id, _ = ids()
  dave = logged_in('dave')
  assert dave.get(f'/api/v1/commits?project={PROJECT}').status_code == 200
  response = dave.post('/api/v1/batch/rename/', json={"id": batch_id, "label": "renamed"})
  assert response.status_code == 403
  body = response.get_json()
  assert (body["reason"], body["required"], body["role"], body["project"]) == ("missing_role", "developer", "viewer", PROJECT)
  assert body["error"] == f"You need the developer role to change the runs of {PROJECT}: you're a viewer."


# endpoint: (method, url, json), expected for (outsider, viewer, developer): "ok" (not 401/403), or the status.
# 404: objects found by their id (runs, batches) answer outsiders like ids that don't exist
def endpoints(batch_id, output_id):
  return {
    "commits": (("GET", f'/api/v1/commits?project={PROJECT}', None), (403, "ok", "ok")),
    "project": (("GET", f'/api/v1/project?project={PROJECT}', None), (403, "ok", "ok")),
    "commit": (("GET", f'/api/v1/commit/{SHA}?project={PROJECT}', None), (403, "ok", "ok")),
    "branches": (("GET", f'/api/v1/project/branches?project={PROJECT}', None), (403, "ok", "ok")),
    "output": (("GET", f'/api/v1/output/{output_id}', None), (404, "ok", "ok")),
    "manifest": (("GET", f'/api/v1/output/{output_id}/manifest', None), (404, "ok", "ok")),
    "milestones": (("GET", f'/api/v1/milestones?project={PROJECT}', None), (403, "ok", "ok")),
    "compare": (("GET", f'/api/v1/commit/{SHA}/compare?project={PROJECT}', None), (403, "ok", "ok")),
    "groups": (("GET", f'/api/v1/tests/groups?project={PROJECT}&name=extra-batches', None), (403, "ok", "ok")),
    "access": (("GET", f'/api/v1/project/access?project={PROJECT}', None), (403, "ok", "ok")),
    "rename": (("POST", '/api/v1/batch/rename/', {"id": batch_id, "label": "renamed"}), (404, 403, "ok")),
    "update run": (("PUT", f'/api/v1/output/{output_id}', {"is_failed": True}), (404, 403, "ok")),
    "save groups": (("POST", f'/api/v1/tests/groups?project={PROJECT}&name=extra-batches', {"groups": {}}), (403, 403, "ok")),
    "export": (("POST", f'/api/v1/export?project={PROJECT}&new_commit_id={SHA}', None), (403, 403, "ok")),
    "milestone": (("POST", '/api/v1/milestones', {"project": PROJECT, "label": "m", "commit_hexsha": SHA, "commit_project_id": PROJECT, "batch": "default"}), (403, 403, "ok")),
    "visibility": (("POST", '/api/v1/project/access/visibility', {"project": PROJECT, "visibility": "private"}), (403, 403, 403)),
    "settings": (("GET", f'/api/v1/project/settings?project={PROJECT}', None), (403, "ok", "ok")),
    "metrics recap": (("GET", f'/api/v1/project/metrics?project={PROJECT}', None), (403, "ok", "ok")),
    "metrics settings": (("POST", '/api/v1/project/settings/metrics', {"project": PROJECT, "metrics": {"key": ["loss"]}}), (403, 403, 403)),
    "agents settings": (("POST", '/api/v1/project/settings/agents', {"project": PROJECT, "wait_minutes": 60}), (403, 403, 403)),
    "gate settings": (("POST", '/api/v1/project/settings/gate', {"project": PROJECT, "gate": {"rules": []}}), (403, 403, 403)),
  }


def call(client, method, url, body):
  return client.open(url, method=method, json=body) if body is not None else client.open(url, method=method)


ACCESS_REASONS = {"sign_in_required", "missing_role", "token_project", "missing_scope"}

def refused(response) -> bool:
  """Refused because of who's calling (not, e.g., a missing storage folder)"""
  if response.status_code == 404:
    return (response.get_json(silent=True) or {}).get("reason") == "not_found"
  if response.status_code not in (401, 403):
    return False
  return (response.get_json(silent=True) or {}).get("reason") in ACCESS_REASONS


def test_every_endpoint_follows_the_role(team):
  batch_id, output_id = ids()
  failures = []
  for name, ((method, url, body), expected) in endpoints(batch_id, output_id).items():
    for user, want in zip(('dave', 'carol', 'bob'), expected):
      response = call(team[user], method, url, body)
      ok = not refused(response) if want == "ok" else (response.status_code == want and refused(response))
      if not ok:
        failures.append(f"{name} as {user}: {response.status_code} {response.get_data(as_text=True)[:100]}, expected {want}")
  assert not failures, failures


def test_anonymous_users_are_asked_to_sign_in(team, client):
  response = client.get(f'/api/v1/commits?project={PROJECT}')
  assert response.status_code == 401
  assert response.get_json() == {"error": f"Sign in to see {PROJECT}.", "reason": "sign_in_required"}
  assert PROJECT not in client.get('/api/v1/projects').get_json()


def test_refusals_say_whom_to_ask(team):
  response = team['dave'].get(f'/api/v1/commits?project={PROJECT}')
  body = response.get_json()
  assert body["reason"] == "missing_role" and body["can_request"] is True and body["role"] is None
  assert [o["name"] for o in body["owners"]] == ["alice"]
  assert body["error"] == f"You don't have access to {PROJECT}."
  assert PROJECT not in team['dave'].get('/api/v1/projects').get_json()
  assert PROJECT in team['carol'].get('/api/v1/projects').get_json()


def test_admins_are_owners_everywhere(team):
  access = team['root'].get(f'/api/v1/project/access?project={PROJECT}').get_json()
  assert (access["my_role"], access["via"], access["can_manage"]) == ("owner", "admin", True)


def test_the_access_page(team):
  owner = team['alice'].get(f'/api/v1/project/access?project={PROJECT}').get_json()
  assert owner["can_manage"] and owner["visibility"]["effective"] == "private" and owner["visibility"]["own"] == "private"
  assert sorted((g["subject"]["name"], g["role"], g["inherited"]) for g in owner["grants"]) == [
    ("alice", "owner", False), ("bob", "developer", False), ("carol", "viewer", False)]
  viewer = team['carol'].get(f'/api/v1/project/access?project={PROJECT}').get_json()
  assert viewer["my_role"] == "viewer" and viewer["via"] == "grant" and not viewer["can_manage"]
  assert "grants" not in viewer and [o["name"] for o in viewer["owners"]] == ["alice"]


def test_visibility_and_grants_apply_to_the_projects_under_a_prefix(client, logged_in, monkeypatch):
  monkeypatch.setenv('QABOARD_ADMINS', 'root')
  for project in ('group/a', 'group/a/sub', 'groupie/x'):
    assert ingest(client, project=project).status_code == 200
  root, bob = logged_in('root'), logged_in('bob')
  from backend.models import User
  bob_id = User.query.filter(User.user_name == 'bob').one().id
  # a private group makes its projects private, they can't be more public
  root.post('/api/v1/project/access/visibility', json={"project": "group", "visibility": "private"})
  root.post('/api/v1/project/access/visibility', json={"project": "group/a/sub", "visibility": "public"})
  visibility = root.get('/api/v1/project/access?project=group/a/sub').get_json()["visibility"]
  assert visibility == {"effective": "private", "own": "public", "inherited_from": "group", "default": "public", "parent": "private"}
  assert bob.get('/api/v1/commits?project=group/a/sub').status_code == 403
  # a grant on the group: its projects, by path segments
  root.post('/api/v1/project/access/grants', json={"project": "group", "subject": {"type": "user", "id": bob_id}, "role": "viewer"})
  assert bob.get('/api/v1/commits?project=group/a/sub').status_code == 200
  assert bob.get('/api/v1/commits?project=groupie/x').status_code == 200 # public
  root.post('/api/v1/project/access/visibility', json={"project": "groupie", "visibility": "private"})
  assert bob.get('/api/v1/commits?project=groupie/x').status_code == 403
  grants = root.get('/api/v1/project/access?project=group/a').get_json()["grants"]
  assert [(g["subject"]["name"], g["resource_id"], g["inherited"]) for g in grants] == [("bob", "group", True)]


def test_project_ids_with_dots_dont_get_around_access(team, client):
  """pub/../group/secret would get pub's access (public, or a grant on pub), and reach group/secret's files"""
  from backend.api.tuning import get_groups_path
  get_groups_path(PROJECT, name='extra-batches').write_text("secret: {}")
  dave = team['dave']
  assert dave.get(f'/api/v1/tests/groups?project={PROJECT}&name=extra-batches').status_code == 403
  for project in ['pub/../group/secret', 'group/./secret', 'group//secret', 'pub/..', '..']:
    for response in [dave.get(f'/api/v1/tests/groups?project={project}&name=extra-batches'),
                     dave.post(f'/api/v1/tests/groups?project={project}&name=extra-batches', json={"groups": "x: {}"}),
                     dave.get(f'/api/v1/commits?project={project}'),
                     client.get(f'/api/v1/project?project={project}')]:
      assert response.status_code == 400 and response.get_json()["reason"] == "invalid_project", (project, response.request.path)
  assert get_groups_path(PROJECT, name='extra-batches').read_text() == "secret: {}"
  # qa can't create such projects
  for project in ['pub/../group/secret', 'a//b', '/a/b', 'a/b/', '']:
    response = ingest(client, project=project)
    assert response.status_code == 400 and response.get_json()["reason"] == "invalid_project", project
  from backend.models import Project
  assert [p.id for p in Project.query.all()] == [PROJECT]
  # slashes around are tolerated to read, like before
  assert team['carol'].get(f'/api/v1/commits?project=/{PROJECT}/').status_code == 200
  assert team['dave'].get(f'/api/v1/commits?project=/{PROJECT}/').status_code == 403


def test_owners_edit_their_milestones_while_they_can_save_some(team):
  """Milestones keep results from being deleted, and are what others compare with: a role that was removed counts"""
  bob = team['bob']
  saved = {"project": PROJECT, "label": "m", "commit": SHA, "batch": "default", "shared": True}
  url = f"/api/v1/milestones/{bob.post('/api/v1/milestones', json=saved).get_json()['id']}"
  assert bob.post(url, json={"label": "best"}).status_code == 200
  def make(role):
    body = {"project": PROJECT, "subject": {"type": "user", "id": team['ids']['bob']}, "role": role}
    assert team['alice'].post('/api/v1/project/access/grants', json=body).status_code == 200
  make('viewer')
  for response in (bob.post(url, json={"commit": "f" * 40}), bob.delete(url)):
    assert response.status_code == 403 and response.get_json()["reason"] == "missing_role"
  assert bob.get(url).get_json()["label"] == "best"
  make('developer')
  assert bob.delete(url).status_code == 200


def test_imported_milestones_need_access_to_their_results(team, client):
  """Milestones protect their results from deletion, and describe their runs: like when saving one"""
  from backend.database import db_session
  from backend.models import Milestone
  assert ingest(client, project='pub').status_code == 200
  legacy = {"milestones": {"pub": {f"group/secret/{SHA}/default": {"commit": SHA, "project": PROJECT, "label": "theirs"}}}}
  answer = team['dave'].post('/api/v1/milestones/import', json=legacy).get_json()
  assert answer["imported"] == 0 and answer["done"] == [] and "group/secret" in answer["skipped"][0]["reason"]
  answer = team['carol'].post('/api/v1/milestones/import', json=legacy).get_json()
  assert answer["imported"] == 1 and answer["done"] == ["pub"]
  # viewers don't save milestones
  answer = team['carol'].post('/api/v1/milestones/import', json={"milestones": {PROJECT: {f"{PROJECT}/{SHA}/default": {"commit": SHA}}}}).get_json()
  assert answer["imported"] == 0 and answer["done"] == [] and answer["skipped"][0]["project"] == PROJECT
  assert [m.label for m in Milestone.query.all()] == ["theirs"]
  # milestones from before, listed by users who can't see their results, aren't described with them
  db_session.add(Milestone(project_id='pub', commit_project_id=PROJECT, commit_hexsha=SHA, batch='default', shared=True, label='old', data={}))
  db_session.commit()
  assert team['dave'].get('/api/v1/milestones?project=pub').status_code == 200
  db_session.remove()
  assert 'runs' not in Milestone.query.filter(Milestone.label == 'old').one().data
  team['carol'].get('/api/v1/milestones?project=pub')
  db_session.remove()
  assert Milestone.query.filter(Milestone.label == 'old').one().data['runs']


def test_expired_grants_are_ignored(team):
  from backend.database import db_session
  from backend.models import RoleGrant
  RoleGrant.query.filter(RoleGrant.subject_id == team['ids']['carol']).update({"expires_at": clock.utcnow() - datetime.timedelta(minutes=1)})
  db_session.commit()
  assert team['carol'].get(f'/api/v1/commits?project={PROJECT}').status_code == 403
  response = team['alice'].post('/api/v1/project/access/grants', json={"project": PROJECT, "subject": {"type": "user", "id": team['ids']['carol']}, "role": "viewer", "expires_at": "2020-01-01"})
  assert response.status_code == 400 and "future" in response.get_json()["error"]


def test_projects_keep_an_owner(team):
  owner_grant = next(g for g in team['alice'].get(f'/api/v1/project/access?project={PROJECT}').get_json()["grants"] if g["role"] == "owner")
  response = team['alice'].delete(f'/api/v1/project/access/grants/{owner_grant["id"]}')
  assert response.status_code == 400 and "last owner" in response.get_json()["error"]
  # demoting yourself is the same
  response = team['alice'].post('/api/v1/project/access/grants', json={"project": PROJECT, "subject": {"type": "user", "id": team['ids']['alice']}, "role": "developer"})
  assert response.status_code == 400
  # with another owner, it's fine
  team['alice'].post('/api/v1/project/access/grants', json={"project": PROJECT, "subject": {"type": "user", "id": team['ids']['bob']}, "role": "owner"})
  assert team['alice'].delete(f'/api/v1/project/access/grants/{owner_grant["id"]}').status_code == 200
  # the project is private: without a grant, she can't see it anymore
  assert team['alice'].get(f'/api/v1/project/access?project={PROJECT}').status_code == 403


def test_expired_owners_dont_count_as_owners(team):
  from backend.database import db_session
  from backend.models import RoleGrant
  alice, bob = team['alice'], team['ids']['bob']
  in_a_month = (clock.utcnow() + datetime.timedelta(days=30)).isoformat()
  response = alice.post('/api/v1/project/access/grants', json={"project": PROJECT, "subject": {"type": "user", "id": bob}, "role": "owner", "expires_at": in_a_month})
  assert response.status_code == 200, response.get_json()
  RoleGrant.query.filter(RoleGrant.subject_id == bob).update({"expires_at": clock.utcnow() - datetime.timedelta(minutes=1)})
  db_session.commit()
  owner_grant = next(g for g in alice.get(f'/api/v1/project/access?project={PROJECT}').get_json()["grants"] if g["subject"]["id"] == team['ids']['alice'])
  response = alice.delete(f'/api/v1/project/access/grants/{owner_grant["id"]}')
  assert response.status_code == 400 and "last owner" in response.get_json()["error"]


def test_access_requests(team):
  dave, alice = team['dave'], team['alice']
  assert dave.post('/api/v1/project/access/requests', json={"project": "nope/nope", "role": "viewer"}).status_code == 404
  response = dave.post('/api/v1/project/access/requests', json={"project": PROJECT, "role": "developer", "message": "camera team"})
  assert response.status_code == 201
  # one pending request per user and project
  assert dave.post('/api/v1/project/access/requests', json={"project": PROJECT, "role": "viewer", "message": "just looking"}).status_code == 200
  requests = alice.get(f'/api/v1/project/access?project={PROJECT}').get_json()["requests"]
  assert [(r["user"]["user_name"], r["role"], r["message"]) for r in requests] == [("dave", "viewer", "just looking")]
  # only managers decide
  assert team['bob'].post(f'/api/v1/project/access/requests/{requests[0]["id"]}', json={"decision": "approve"}).status_code == 403
  response = alice.post(f'/api/v1/project/access/requests/{requests[0]["id"]}', json={"decision": "approve", "role": "developer"})
  assert response.status_code == 200 and response.get_json()["status"] == "approved"
  batch_id, _ = ids()
  assert dave.post('/api/v1/batch/rename/', json={"id": batch_id, "label": "renamed"}).status_code == 200
  assert alice.get(f'/api/v1/project/access?project={PROJECT}').get_json()["requests"] == []
  # no request for a role you have
  response = team['bob'].post('/api/v1/project/access/requests', json={"project": PROJECT, "role": "viewer"})
  assert response.status_code == 400 and "already a developer" in response.get_json()["error"]
  # denied
  team['carol'].post('/api/v1/project/access/requests', json={"project": PROJECT, "role": "developer"})
  request_id = alice.get(f'/api/v1/project/access?project={PROJECT}').get_json()["requests"][0]["id"]
  assert alice.post(f'/api/v1/project/access/requests/{request_id}', json={"decision": "deny"}).get_json()["status"] == "denied"
  assert team['carol'].get(f'/api/v1/project/access?project={PROJECT}').get_json()["my_role"] == "viewer"


def test_stale_requests_dont_overwrite_the_current_role(team):
  """A request older than the user's role: approving it would demote them, or make a temporary grant permanent"""
  from backend.models import RoleGrant
  dave, alice, dave_id = team['dave'], team['alice'], team['ids']['dave']
  dave.post('/api/v1/project/access/requests', json={"project": PROJECT, "role": "developer"})
  request_id = alice.get(f'/api/v1/project/access?project={PROJECT}').get_json()["requests"][0]["id"]
  # meanwhile, dave is made an owner for a month
  in_a_month = (clock.utcnow() + datetime.timedelta(days=30)).isoformat()
  response = alice.post('/api/v1/project/access/grants', json={"project": PROJECT, "subject": {"type": "user", "id": dave_id}, "role": "owner", "expires_at": in_a_month})
  assert response.status_code == 201, response.get_json()
  for role in ("developer", "owner"):
    response = alice.post(f'/api/v1/project/access/requests/{request_id}', json={"decision": "approve", "role": role})
    assert response.status_code == 409 and "already has the owner role" in response.get_json()["error"]
  grant = RoleGrant.query.filter(RoleGrant.subject_type == 'user', RoleGrant.subject_id == dave_id).one()
  assert grant.role == 'owner' and grant.expires_at is not None
  assert alice.post(f'/api/v1/project/access/requests/{request_id}', json={"decision": "deny"}).get_json()["status"] == "denied"


def test_admins_decide_project_requests(team):
  """Admin → Access requests lists project requests too: admins decide them with the project's endpoint, and they leave the list"""
  dave, root = team['dave'], team['root']
  dave.post('/api/v1/project/access/requests', json={"project": PROJECT, "role": "viewer"})
  pending = root.get('/api/v1/admin/access-requests').get_json()["requests"]
  assert [(r["kind"], r["project"], r["role"], r["user"]["user_name"]) for r in pending] == [("project", PROJECT, "viewer", "dave")]
  # changing dave's account status, already active, doesn't decide it
  assert root.post(f'/api/v1/admin/users/{team["ids"]["dave"]}', json={"status": "active"}).status_code == 200
  assert len(root.get('/api/v1/admin/access-requests').get_json()["requests"]) == 1
  assert root.post(f'/api/v1/project/access/requests/{pending[0]["id"]}', json={"decision": "approve"}).get_json()["status"] == "approved"
  assert root.get('/api/v1/admin/access-requests').get_json()["requests"] == []


def test_ingest_follows_roles(team, monkeypatch, make_client):
  """With ingest.auth=token, a developer's token can send results, a viewer's can't. Otherwise: saved, unverified."""
  carol_token = new_token(team['carol'])["token"]
  bob_token = new_token(team['bob'])["token"]
  monkeypatch.setenv('QABOARD_INGEST_AUTH', 'token')
  response = ingest(make_client(), headers=bearer(carol_token))
  assert response.status_code == 403 and response.get_json()["reason"] == "missing_role"
  assert ingest(make_client(), headers=bearer(bob_token)).status_code == 200
  monkeypatch.setenv('QABOARD_INGEST_AUTH', 'warn')
  response = ingest(make_client(), headers=bearer(carol_token))
  assert response.status_code == 200 and "developer role" in response.headers['X-QABoard-Warning']


def test_tokens_restricted_to_other_projects(team, make_client):
  token = new_token(team['bob'], projects=["other/*"])["token"]
  response = make_client().get(f'/api/v1/commits?project={PROJECT}', headers=bearer(token))
  assert response.status_code == 403 and response.get_json()["reason"] == "token_project"


def test_tokens_limited_to_projects_do_not_change_access(team, make_client):
  """What a CI's token can do ends with it: it can't give anyone a role, nor open the project"""
  client = make_client()
  grants = '/api/v1/project/access/grants'
  dave = {"project": PROJECT, "subject": {"type": "user", "id": team['ids']['dave']}, "role": "owner"}
  own = team['root'].post(grants, json={**dave, "subject": {"type": "user", "id": team['ids']['bob']}}).get_json()
  assert own["role"] == "owner"
  limited = bearer(new_token(team['bob'], scopes=["read", "act"], projects=[PROJECT])["token"])
  # it reads who has access, and does the rest of what an owner does
  assert client.get(f'/api/v1/project/access?project={PROJECT}', headers=limited).get_json()["grants"]
  asked = team['dave'].post('/api/v1/project/access/requests', json={"project": PROJECT, "role": "viewer"}).get_json()
  for method, url, body in (
    ('POST', grants, dave),
    ('DELETE', f'{grants}/{own["id"]}', None),
    ('POST', '/api/v1/project/access/visibility', {"project": PROJECT, "visibility": "public"}),
    ('POST', f'/api/v1/project/access/requests/{asked["id"]}', {"decision": "approve"}),
  ):
    response = client.open(url, method=method, json=body, headers=limited)
    assert response.status_code == 403 and response.get_json()["reason"] == "limited_token", url
  # their own token does
  unlimited = bearer(new_token(team['bob'], scopes=["read", "act"])["token"])
  assert client.post(grants, json={**dave, "role": "viewer"}, headers=unlimited).status_code == 201


def test_files_of_private_projects(team, client):
  from backend.database import db_session
  from backend.models import Project
  from backend.api.files import invalidate_project_dirs
  project = Project.query.filter(Project.id == PROJECT).one()
  project.data = {**project.data, "qatools_config": {"storage": str(STORAGE)}}
  db_session.commit()
  invalidate_project_dirs()
  path = STORAGE / PROJECT / 'output' / 'log.txt'
  assert client.get(f'/api/v1/files/authorize?path={path}').status_code == 401
  assert team['dave'].get(f'/api/v1/files/authorize?path={path}').status_code == 403
  assert team['carol'].get(f'/api/v1/files/authorize?path={path}').status_code == 204
  # a public project's files are public
  assert client.get(f'/api/v1/files/authorize?path={STORAGE / "other" / "x"}').status_code == 204
  # tokens restricted to other projects can't read them
  token = new_token(team['bob'], projects=["other/*"])["token"]
  assert client.get(f'/api/v1/files/authorize?path={path}', headers=bearer(token)).status_code == 403


def test_folders_of_projects(app):
  """The map of who reads which folder is made from a few values of the projects' data: the same as from whole projects"""
  from backend.database import db_session
  from backend.models import Project
  from backend.api.files import invalidate_project_dirs, project_dirs, normalize, USER_PLACEHOLDER
  configurations = {
    'nothing': {},
    'no-storage': {"qatools_config": {"project": {}}},
    'text': {"qatools_config": {"storage": "/s1", "project": {}}},
    'folders': {"git": {"path_with_namespace": "dirs/folders"}, "qatools_config": {"storage": {"outputs": "/s2/{user}", "artifacts": "/s3"}}},
    'folders/sub': {"git": {"path_with_namespace": "dirs/folders"}, "qatools_config": {"storage": {"outputs": "/s2/{user}", "artifacts": "/s3"}}},
    'old-name': {"qatools_config": {"storage": "/s4", "ci_root": "/s5"}},
    'only-old-name': {"qatools_config": {"ci_root": "/s5"}},
    'empty-old-name': {"qatools_config": {"storage": "/s4", "ci_root": None}},
    'upload': {"git": None, "qatools_config": {"storage": "upload"}},
    'relative': {"qatools_config": {"storage": "results"}},
    'outside': {"git": {"path_with_namespace": "../secret"}, "qatools_config": {"storage": "/s6"}},
  }
  try:
    db_session.add_all([Project(id=f"dirs/{name}", data=data) for name, data in configurations.items()])
    db_session.commit()
    expected = {}
    for project in Project.query.all():
      roots = project.storage_roots(user_name=USER_PLACEHOLDER)
      for kind in ('outputs', 'artifacts'):
        expected.setdefault(normalize(str(roots[kind])), set()).add(project.id)
    invalidate_project_dirs()
    assert project_dirs() == expected
    assert expected['/s2/{user}/dirs/folders'] == {'dirs/folders', 'dirs/folders/sub'}
  finally:
    Project.query.filter(Project.id.startswith('dirs/')).delete(synchronize_session=False)
    db_session.commit()
    invalidate_project_dirs()


def test_groups_from_sign_in_claims(team, make_client):
  root = team['root']
  group = root.post('/api/v1/admin/groups', json={"name": "camera-team", "description": "The camera algorithms team"}).get_json()
  assert root.post('/api/v1/admin/groups', json={"name": "Camera-Team"}).status_code == 409
  # the domain of verified emails: not local accounts', anyone can sign up with any email
  rule = root.post(f'/api/v1/admin/groups/{group["id"]}/rules', json={"claim": "email_domain", "values": ["EXAMPLE.com"]}).get_json()
  root.post('/api/v1/project/access/grants', json={"project": PROJECT, "subject": {"type": "group", "id": group["id"]}, "role": "viewer"})
  dave = make_client()
  assert dave.get(f'/api/v1/commits?project={PROJECT}').status_code == 401
  login(dave, 'dave')
  assert dave.get(f'/api/v1/commits?project={PROJECT}').status_code == 403
  # the directory's (e.g. an account LDAP knows)
  from backend.database import db_session
  from backend.models import User
  User.query.filter(User.user_name == 'dave').one().data = [["CN=dave,DC=example,DC=com", {"mail": ["dave@example.com"]}]]
  db_session.commit()
  login(dave, 'dave')
  assert dave.get(f'/api/v1/commits?project={PROJECT}').status_code == 200
  details = root.get(f'/api/v1/admin/groups/{group["id"]}').get_json()
  assert ("dave", "rule") in [(m["user"]["user_name"], m["source"]) for m in details["members"]]
  # without the rule, the next sign-in removes them, but not the members admins added
  root.post(f'/api/v1/admin/groups/{group["id"]}/members', json={"user_id": team['ids']['carol']})
  root.delete(f'/api/v1/admin/groups/{group["id"]}/rules/{rule["id"]}')
  login(make_client(), 'dave')
  login(make_client(), 'carol')
  members = root.get(f'/api/v1/admin/groups/{group["id"]}').get_json()["members"]
  assert [(m["user"]["user_name"], m["source"]) for m in members] == [("carol", "manual")]
  # deleting the group deletes its grants
  assert root.delete(f'/api/v1/admin/groups/{group["id"]}').status_code == 200
  from backend.models import RoleGrant
  assert RoleGrant.query.filter(RoleGrant.subject_type == 'group').count() == 0


def test_roles_on_all_projects(team):
  root = team['root']
  group = root.post('/api/v1/admin/groups', json={"name": "qa"}).get_json()
  root.post(f'/api/v1/admin/groups/{group["id"]}/members', json={"user_id": team['ids']['dave']})
  grant = root.post('/api/v1/admin/grants', json={"subject": {"type": "group", "id": group["id"]}, "role": "viewer"}).get_json()
  # private projects included
  assert team['dave'].get(f'/api/v1/commits?project={PROJECT}').status_code == 200
  assert [g["id"] for g in root.get('/api/v1/admin/grants?resource_type=instance').get_json()["grants"]] == [grant["id"]]
  assert team['alice'].get('/api/v1/admin/grants').status_code == 403
  root.delete(f'/api/v1/admin/grants/{grant["id"]}')
  assert team['dave'].get(f'/api/v1/commits?project={PROJECT}').status_code == 403


def test_roles_on_all_projects_expire(team):
  """`expires_at` was ignored: scripts asking for a temporary role gave a permanent one"""
  from backend.models import AuditEvent, RoleGrant
  root, subject = team['root'], {"type": "user", "id": team['ids']['dave']}
  give = lambda **body: root.post('/api/v1/admin/grants', json={"subject": subject, "role": "viewer", **body})
  for wrong in ('soon', '2020-01-01'):
    response = give(expires_at=wrong)
    assert response.status_code == 400 and 'expires_at' in response.get_json()["error"]
  assert RoleGrant.query.filter(RoleGrant.resource_type == 'instance').count() == 0
  in_a_month = (clock.utcnow() + datetime.timedelta(days=30)).replace(microsecond=0)
  expected = in_a_month.isoformat() + '+00:00'
  response = give(expires_at=in_a_month.isoformat() + 'Z')
  assert response.status_code == 201 and response.get_json()["expires_at"] == expected
  assert AuditEvent.query.filter(AuditEvent.action == 'grant.create', AuditEvent.target_type == 'instance').one().meta["expires_at"] == expected
  assert team['dave'].get(f'/api/v1/commits?project={PROJECT}').status_code == 200
  RoleGrant.query.filter(RoleGrant.resource_type == 'instance').update({"expires_at": clock.utcnow() - datetime.timedelta(minutes=1)})
  from backend.database import db_session
  db_session.commit()
  assert team['dave'].get(f'/api/v1/commits?project={PROJECT}').status_code == 403
  # without it, forever, as on a project
  assert give().get_json()["expires_at"] is None


def test_group_changes_are_audited_once(team):
  """Saving a group as it is, or adding someone who is in it already, records nothing"""
  from backend.models import AuditEvent, GroupMember
  root, carol_id = team['root'], team['ids']['carol']
  group = root.post('/api/v1/admin/groups', json={"name": "qa", "description": "Testers"}).get_json()
  url = f'/api/v1/admin/groups/{group["id"]}'
  events = lambda action: AuditEvent.query.filter(AuditEvent.action == action).count()
  assert root.post(url, json={"name": "qa", "description": "Testers "}).status_code == 200
  assert events('group.update') == 0
  assert root.post(url, json={"name": "qa-team"}).get_json()["name"] == "qa-team"
  assert events('group.update') == 1
  for _ in range(2):
    assert root.post(f'{url}/members', json={"user_id": carol_id}).status_code == 201
  assert events('group_member.add') == 1
  # a member a rule added: an admin's choice from now on, which is a change
  GroupMember.query.update({"source": "rule"})
  from backend.database import db_session
  db_session.commit()
  assert root.post(f'{url}/members', json={"user_id": carol_id}).status_code == 201
  assert events('group_member.add') == 2 and GroupMember.query.one().source == 'manual'


def test_access_requests_by_status(team):
  root = team['root']
  for status in ('pending', 'approved', 'denied', 'all'):
    assert root.get(f'/api/v1/admin/access-requests?status={status}').get_json()["requests"] == []
  response = root.get('/api/v1/admin/access-requests?status=open')
  assert response.status_code == 400 and "pending, approved, denied, all" in response.get_json()["error"]


def test_the_directory(team):
  found = team['dave'].get('/api/v1/directory?q=car').get_json()
  assert [u["user_name"] for u in found["users"]] == ["carol"]
  assert team['dave'].get('/api/v1/directory?q=%25').get_json()["users"] == []


def test_the_yaml_restrictions_still_apply(client, logged_in, monkeypatch):
  """Projects in QABOARD_LOGIN_RESTRICTED_YAML are private, the users its rules match are developers"""
  import backend.api.auth as auth
  monkeypatch.setattr(auth, 'is_login_restricted', True)
  monkeypatch.setattr(auth, 'users_restrict_config', {"projects": {"group/secret": {"user_name": ["bob"]}}})
  assert ingest(client).status_code == 200
  batch_id, _ = ids()
  bob, dave = logged_in('bob'), logged_in('dave')
  assert dave.get(f'/api/v1/commits?project={PROJECT}').status_code == 403
  assert bob.post('/api/v1/batch/rename/', json={"id": batch_id, "label": "renamed"}).status_code == 200
  access = bob.get(f'/api/v1/project/access?project={PROJECT}').get_json()
  assert (access["my_role"], access["via"]) == ("developer", "yaml")
  assert access["visibility"]["effective"] == "private" and access["visibility"]["inherited_from"] == "QABOARD_LOGIN_RESTRICTED_YAML"


def test_changes_are_audited(team):
  actions = [e["action"] for e in team['root'].get(f'/api/v1/admin/audit?project={PROJECT}').get_json()["events"]]
  assert "visibility.update" in actions and actions.count("grant.create") == 3


def test_projects_no_rule_names_are_decided_once(app, make_user, monkeypatch):
  """role_of decides once per request for them: it must say what deciding for each project says"""
  from backend import access, settings
  from backend.access.grants import changed, set_visibility
  from backend.actor import Actor
  from backend.api import auth
  from backend.database import db_session
  from backend.models import Group, GroupMember, RoleGrant, Token, User
  make_projects('open/a', 'open/a/sub', 'open/ab', 'team/x', 'team/y/z', 'hidden/p', 'inside/q')
  alice, bob = make_user('alice'), make_user('bob')
  admin = make_user('root', is_admin=True)
  group = Group(name='team')
  db_session.add(group)
  db_session.flush()
  db_session.add_all([
    GroupMember(group_id=group.id, user_id=alice.id),
    RoleGrant(subject_type='group', subject_id=group.id, resource_type='project', resource_id='team', role='developer'),
    RoleGrant(subject_type='user', subject_id=bob.id, resource_type='project', resource_id='open/a', role='owner'),
  ])
  set_visibility(Actor(user=admin), 'hidden', 'private')
  set_visibility(Actor(user=admin), 'inside', 'internal')
  db_session.commit()
  projects = [None, '', 'open/a', 'open/a/sub', 'open/ab', 'open', 'team', 'team/x', 'team/y/z', 'teams', 'hidden/p', 'hidden', 'inside/q', 'nowhere/b', 'a/../b', 'open/a/']

  def check():
    with app.test_request_context('/'):
      changed()
      decided = {(user and user.user_name, project): access.role_of(user, project) for user in (None, alice, bob, admin) for project in projects}
      for (name, project), role in decided.items():
        user = {None: None, 'alice': alice, 'bob': bob, 'root': admin}[name]
        expected = (None, None) if project in ('', 'a/../b') else access._role_of(user, project)
        assert role == expected, (name, project)
      # the same for many projects at once: those it leaves out are allowed, and it doesn't leave it to us to decide the rest
      for actor in actors:
        for permission in ('project.read', 'runs.ingest', 'project.access'):
          for ids in (valid, [*valid, 'a/../b']):
            left = set(access.to_decide(actor, permission, ids))
            assert left <= set(ids)
            for project in set(ids) - left:
              assert access.authorize(actor, permission, project).allowed, (actor, permission, project)
      return decided

  valid = [project for project in projects if project and project != 'a/../b']
  bot = User(user_name='bot', kind='service', owner_type='project', owner_id='open/a', data={})
  db_session.add(bot)
  db_session.commit()
  token = lambda user, scopes=('read', 'ingest', 'act'), **limits: Actor(user, Token(user=user, scopes=list(scopes), **limits))
  actors = [
    None, Actor(), *(Actor(user) for user in (alice, bob, admin, bot)),
    token(alice), token(alice, ['ingest']), token(admin, projects=['open/a']), token(admin), token(bot),
  ]

  roles = check()
  with app.test_request_context('/'):
    # one decision for all the projects no rule names, one for each of the others
    assert set(access.to_decide(Actor(bob), 'project.read', valid)) == {'open/a', 'open/a/sub', 'open/a/', 'hidden/p', 'hidden', 'inside/q'}
    assert not access.to_decide(Actor(bob), 'project.read', ['open/ab', 'team/x'])
    # nothing is taken for granted for tokens limited to some projects, without the scope, or of a project's service account
    for actor in (token(admin, projects=['open/a']), token(alice, ['ingest']), token(bot)):
      assert set(access.to_decide(actor, 'project.read', valid)) == set(valid)
  assert roles['alice', 'team/x'] == ('developer', 'group') and roles['alice', 'teams'] != roles['alice', 'team/x']
  assert roles['bob', 'open/a/sub'] == ('owner', 'grant') and roles['bob', 'open/ab'][0] != 'owner'
  assert roles[None, 'open/ab'] == ('viewer', 'visibility') and roles[None, 'hidden/p'] == (None, None)
  # projects that don't exist are then private, and the YAML's keys match the start of ids
  with monkeypatch.context() as patch:
    patch.setitem(settings.DEFINITIONS, 'projects.hide_from_outsiders', settings.DEFINITIONS['projects.hide_from_outsiders']._replace(default=True))
    assert check()[None, 'nowhere/b'] == (None, None)
  monkeypatch.setattr(auth, 'is_login_restricted', True)
  monkeypatch.setitem(auth.users_restrict_config, 'projects', {'open/a': {'user_name': ['alice']}})
  assert check()[None, 'open/ab'] == (None, None)


def test_access_pages_queries_dont_grow_with_members(team, make_user):
  """Projects' members, all the grants, requests, groups and their members: whose they are comes together"""
  from backend.database import db_session
  from backend.models import AccessRequest, Group, GroupMember, RoleGrant
  root = team['root']
  group = Group(name='team')
  db_session.add(group)
  db_session.flush()
  group_id = group.id
  def add(names):
    for name in names:
      user, other = make_user(name), Group(name=f"{name}'s")
      db_session.add(other)
      db_session.flush()
      db_session.add_all([
        GroupMember(group_id=group_id, user_id=user.id), GroupMember(group_id=other.id, user_id=user.id),
        AccessRequest(user_id=user.id, kind='project', resource_id=PROJECT, status='pending'),
        RoleGrant(subject_type='user', subject_id=user.id, role='viewer', resource_type='project', resource_id=PROJECT, granted_by_id=user.id),
        RoleGrant(subject_type='group', subject_id=other.id, role='viewer', resource_type='project', resource_id=PROJECT),
      ])
    db_session.commit()
  urls = [f'/api/v1/project/access?project={PROJECT}', '/api/v1/admin/grants?resource_type=project', '/api/v1/admin/access-requests',
          '/api/v1/admin/groups', f'/api/v1/admin/groups/{group_id}']
  add(['erin'])
  few = [queries_of(root, url) for url in urls]
  add(['frank', 'grace', 'henry'])
  assert [queries_of(root, url) for url in urls] == few
  grants = root.get(urls[0]).get_json()["grants"]
  assert {(g["subject"]["type"], g["subject"]["name"], (g["granted_by"] or {}).get("name")) for g in grants} >= {("user", "henry", "henry"), ("group", "henry's", None)}
  groups = {g["name"]: g for g in root.get('/api/v1/admin/groups').get_json()["groups"]}
  assert groups["team"]["member_count"] == 4 and groups["erin's"]["member_count"] == 1 and groups["team"]["rule_count"] == 0
  # a user and a group with the same id aren't mixed up, and those deleted say so
  db_session.add_all([RoleGrant(subject_type=type, subject_id=99999, role='viewer', resource_type='project', resource_id=PROJECT) for type in ('user', 'group')])
  db_session.commit()
  subjects = [g["subject"] for g in root.get(urls[0]).get_json()["grants"] if g["subject"]["id"] == 99999]
  assert {(s["type"], s["name"], s["public_id"]) for s in subjects} == {("user", "a deleted user", None), ("group", "a deleted group", None)}
