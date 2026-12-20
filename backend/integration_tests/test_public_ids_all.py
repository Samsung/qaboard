"""
Public ids of what isn't a run (backend/public_ids.py, docs/design/public-ids.md): batches, milestones, collections,
inputs, users, groups, grants, access requests, tokens, jobs... Answers carry them next to `id`, routes take both ids,
and what a caller can't see answers like what doesn't exist.
"""
from types import SimpleNamespace

from .test_access import ingest, team, PROJECT, SHA  # noqa: F401 (fixture)
from .test_jobs import run_jobs, start, job

# a well-formed public id no row has
NOBODY = 'abcdefghijklmnop'


def is_public_id(value):
  return isinstance(value, str) and len(value) == 16 and not value.isdigit()


def batch_of(project=PROJECT):
  from backend.database import db_session
  from backend.models import Batch, CiCommit
  db_session.remove()
  batch = Batch.query.join(CiCommit).filter(CiCommit.project_id == project).first()
  return SimpleNamespace(id=batch.id, public_id=batch.public_id)


def test_batches(team):
  run = team['alice'].get(f'/api/v1/output/{ingest(team["root"]).get_json()["public_id"]}/').get_json()
  batch = batch_of()
  assert is_public_id(batch.public_id) and run['batch_public_id'] == batch.public_id
  for ref in (batch.id, batch.public_id):
    response = team['bob'].post('/api/v1/batch/rename/', json={"id": ref, "label": f"renamed-{ref}"})
    assert response.status_code == 200, response.get_json()
  # can't see it: like a batch that doesn't exist
  rename = lambda ref: team['dave'].post('/api/v1/batch/rename/', json={"id": ref, "label": "x"})  # noqa: E731
  hidden, missing = rename(batch.public_id), rename(NOBODY)
  assert hidden.status_code == missing.status_code == 404
  assert hidden.get_json()["error"].replace(batch.public_id, 'X') == missing.get_json()["error"].replace(NOBODY, 'X')
  assert PROJECT not in hidden.get_data(as_text=True)


def test_milestones(team):
  bob = team['bob']
  answer = bob.post('/api/v1/milestones', json={"project": PROJECT, "label": "v1", "commit": SHA, "shared": True})
  assert answer.status_code == 201, answer.get_json()
  milestone = answer.get_json()
  assert is_public_id(milestone["public_id"])
  for ref in (milestone["id"], milestone["public_id"]):
    response = team['carol'].get(f'/api/v1/milestones/{ref}')
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["public_id"] == milestone["public_id"]
  listed = team['carol'].get(f'/api/v1/milestones?project={PROJECT}').get_json()["milestones"]
  assert [m["public_id"] for m in listed] == [milestone["public_id"]]
  assert bob.put(f'/api/v1/milestones/{milestone["public_id"]}/favorite').status_code == 200
  hidden, missing = (team['dave'].get(f'/api/v1/milestones/{ref}') for ref in (milestone["public_id"], NOBODY))
  assert hidden.status_code == missing.status_code == 404
  assert PROJECT not in hidden.get_data(as_text=True)
  assert bob.delete(f'/api/v1/milestones/{milestone["public_id"]}').status_code == 200
  assert team['carol'].get(f'/api/v1/milestones/{milestone["public_id"]}').status_code == 404


def test_inputs_and_collections(team):
  bob = team['bob']
  inputs = bob.get('/api/v1/inputs', query_string={"project": PROJECT, "live": "0"}).get_json()["inputs"]
  assert inputs and all(is_public_id(i["public_id"]) for i in inputs)
  item = inputs[0]
  for ref in (item["id"], item["public_id"]):
    response = bob.get(f'/api/v1/inputs/{ref}', query_string={"project": PROJECT})
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["public_id"] == item["public_id"]
  # added before any run (raw SQL): with one too
  added = bob.post('/api/v1/inputs', json={"project": PROJECT, "inputs": [{"database": "/mnt/data", "path": "night/new.raw"}]})
  assert added.status_code == 200, added.get_json()
  assert all(is_public_id(i["public_id"]) for i in added.get_json()["inputs"])
  # inputs given by either id
  answer = bob.post('/api/v1/collections', json={"project": PROJECT, "name": "night", "inputs": [item["public_id"]], "shared": True})
  assert answer.status_code == 201, answer.get_json()
  collection = answer.get_json()
  assert is_public_id(collection["public_id"])
  for ref in (collection["id"], collection["public_id"]):
    response = team['carol'].get(f'/api/v1/collections/{ref}', query_string={"project": PROJECT})
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["public_id"] == collection["public_id"]
  members = team['carol'].get(f'/api/v1/collections/{collection["public_id"]}/inputs', query_string={"project": PROJECT}).get_json()["inputs"]
  assert [m["public_id"] for m in members] == [item["public_id"]]
  saved = bob.post(f'/api/v1/collections/{collection["public_id"]}/versions', json={"inputs": [item["id"]], "base_version": 1})
  assert saved.status_code == 201, saved.get_json()
  # dave can't see the project: its collections answer like collections that don't exist
  hidden, missing = (team['dave'].get(f'/api/v1/collections/{ref}') for ref in (collection["public_id"], NOBODY))
  assert hidden.status_code == missing.status_code == 404
  assert hidden.get_json() == missing.get_json()
  assert team['carol'].get(f'/api/v1/collections/{NOBODY}', query_string={"project": PROJECT}).status_code == 404
  hidden = team['dave'].get(f'/api/v1/inputs/{item["public_id"]}', query_string={"project": PROJECT})
  missing = team['dave'].get(f'/api/v1/inputs/{NOBODY}', query_string={"project": PROJECT})
  assert hidden.status_code == missing.status_code
  assert item["path"] not in hidden.get_data(as_text=True)


def test_users_groups_and_grants(team):
  root, alice, ids = team['root'], team['alice'], team['ids']
  from backend.models import User
  dave = User.query.filter(User.user_name == 'dave').one()
  dave = SimpleNamespace(id=dave.id, public_id=dave.public_id)
  assert is_public_id(dave.public_id)
  for ref in (dave.id, dave.public_id):
    response = root.get(f'/api/v1/admin/users/{ref}')
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["user"]["public_id"] == dave.public_id
  assert root.get(f'/api/v1/admin/users/{NOBODY}').status_code == 404
  me = team['dave'].get('/api/v1/user/me/').get_json()
  assert me["user_public_id"] == dave.public_id
  group = root.post('/api/v1/admin/groups', json={"name": "camera-team"}).get_json()
  group = group.get("group", group)
  assert is_public_id(group["public_id"])
  for ref in (group["id"], group["public_id"]):
    assert root.get(f'/api/v1/admin/groups/{ref}').status_code == 200
  assert root.post(f'/api/v1/admin/groups/{group["public_id"]}/members', json={"user_id": dave.public_id}).status_code in (200, 201)
  assert root.delete(f'/api/v1/admin/groups/{group["public_id"]}/members/{dave.public_id}').status_code == 200
  # grants: given to a subject named by either id
  response = alice.post('/api/v1/project/access/grants', json={"project": PROJECT, "subject": {"type": "group", "id": group["public_id"]}, "role": "viewer"})
  assert response.status_code == 201, response.get_json()
  access = alice.get(f'/api/v1/project/access?project={PROJECT}').get_json()
  grant = next(g for g in access["grants"] if g["subject"]["type"] == "group")
  assert is_public_id(grant["public_id"]) and grant["subject"]["public_id"] == group["public_id"]
  assert all(is_public_id(g["subject"].get("public_id")) for g in access["grants"])
  # dave can't see the project: its grants are like grants that don't exist
  hidden, missing = (team['dave'].delete(f'/api/v1/project/access/grants/{ref}') for ref in (grant["public_id"], NOBODY))
  assert hidden.status_code == missing.status_code == 404
  assert PROJECT not in hidden.get_data(as_text=True)
  assert alice.delete(f'/api/v1/project/access/grants/{grant["public_id"]}').status_code == 200
  assert ids['dave'] == dave.id


def test_access_requests(team, logged_in):
  dave, alice = team['dave'], team['alice']
  assert dave.post('/api/v1/project/access/requests', json={"project": PROJECT, "role": "viewer"}).status_code == 201
  pending, = alice.get(f'/api/v1/project/access?project={PROJECT}').get_json()["requests"]
  assert is_public_id(pending["public_id"]) and is_public_id(pending["user"]["public_id"])
  # someone else who can't see the project: like a request that doesn't exist
  erin = logged_in('erin')
  hidden, missing = (erin.post(f'/api/v1/project/access/requests/{ref}', json={"decision": "approve"}) for ref in (pending["public_id"], NOBODY))
  assert hidden.status_code == missing.status_code == 404
  assert PROJECT not in hidden.get_data(as_text=True)
  response = alice.post(f'/api/v1/project/access/requests/{pending["public_id"]}', json={"decision": "approve"})
  assert response.status_code == 200 and response.get_json()["status"] == "approved"


def test_tokens(team):
  carol, dave = team['carol'], team['dave']
  token = carol.post('/api/v1/user/tokens', json={"name": "ci", "scopes": ["read"]}).get_json()
  assert is_public_id(token["public_id"])
  listed = carol.get('/api/v1/user/tokens').get_json()["tokens"]
  assert token["public_id"] in [t["public_id"] for t in listed]
  # someone else's token: like a token that doesn't exist
  hidden, missing = (dave.delete(f'/api/v1/user/tokens/{ref}') for ref in (token["public_id"], NOBODY))
  assert hidden.status_code == missing.status_code == 404
  assert carol.delete(f'/api/v1/user/tokens/{token["public_id"]}').status_code == 200
  other = carol.post('/api/v1/user/tokens', json={"name": "old", "scopes": ["read"]}).get_json()
  assert carol.delete(f'/api/v1/user/tokens/{other["id"]}').status_code == 200


def test_jobs_and_audit_events(team):
  root = team['root']
  started = start(root, kind='public_ids', page=2)
  assert is_public_id(started["public_id"])
  for ref in (started["id"], started["public_id"]):
    assert job(root, ref)["public_id"] == started["public_id"]
  assert team['alice'].get(f'/api/v1/admin/jobs/{started["public_id"]}').status_code == 403
  run_jobs()
  events = root.get('/api/v1/admin/audit', query_string={"limit": 2}).get_json()
  assert all(is_public_id(e["public_id"]) for e in events["events"])
  assert is_public_id(events["next_before_id"])
  older = root.get('/api/v1/admin/audit', query_string={"limit": 2, "before_id": events["next_before_id"]}).get_json()["events"]
  assert older and not {e["public_id"] for e in older} & {e["public_id"] for e in events["events"]}
  # events about something with a public id name it by its public id too
  grants = [e for e in root.get('/api/v1/admin/audit', query_string={"limit": 200}).get_json()["events"] if e.get("actor_user_id")]
  assert grants and all(is_public_id(e["actor_user_public_id"]) for e in grants)


def test_the_job_gives_public_ids_to_older_rows_of_every_table(team):
  from sqlalchemy import text
  from backend.database import db_session
  from backend.public_ids import TABLES
  root = team['root']
  root.post('/api/v1/milestones', json={"project": PROJECT, "label": "v1", "commit": SHA, "shared": True})
  for table in TABLES:
    db_session.execute(text(f"UPDATE {table} SET public_id = NULL"))
  db_session.commit()
  # some tables only: the others are left alone
  started = start(root, kind='public_ids', page=1, tables=['batches', 'users'])
  run_jobs()
  done = job(root, started["id"])
  assert done["status"] == "done", done
  db_session.remove()
  count = lambda table: db_session.execute(text(f"SELECT count(*) FROM {table} WHERE public_id IS NULL")).scalar()  # noqa: E731
  assert count('batches') == count('users') == 0
  assert count('milestones') == 1
  # then everything, a row at a time: resumable from any table and row
  started = start(root, kind='public_ids', page=1)
  run_jobs()
  done = job(root, started["id"])
  assert done["status"] == "done", done
  db_session.remove()
  # the job's own row was created with one; audit events of its start too
  assert {table: count(table) for table in TABLES if count(table)} == {}
  assert done["progress"]["runs_left"] == 0 and not done["progress"].get("left")
  for table in TABLES:
    ids = [i for (i,) in db_session.execute(text(f"SELECT public_id FROM {table}"))]
    assert len(set(ids)) == len(ids)
  bad = root.post('/api/v1/admin/jobs', json={"kind": "public_ids", "params": {"tables": ["projects"]}})
  assert bad.status_code == 400
