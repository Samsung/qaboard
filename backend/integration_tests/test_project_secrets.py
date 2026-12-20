"""
Secrets of projects and folders for their integrations (api/project_secrets.py, backend/project_secrets.py): owners
set them, developers see their names, nobody reads a value back. How they're sent: tests/test_project_secrets.py.
"""
from .test_access import team, PROJECT  # noqa: F401 (fixture)
from .conftest import new_token, bearer

FOLDER = PROJECT.split('/')[0]


def put(client, project=PROJECT, **body):
  return client.put('/api/v1/project/secrets', query_string={"project": project}, json=body)


def listed(client, project=PROJECT):
  response = client.get('/api/v1/project/secrets', query_string={"project": project})
  assert response.status_code == 200, response.get_json()
  return response.get_json()


def test_owners_set_secrets_and_developers_see_their_names(team, make_client):
  from backend.models import ProjectSecret, AuditEvent
  alice, bob, carol = team['alice'], team['bob'], team['carol']
  saved = put(alice, name='BENCH_TOKEN', value='s3cr3t-bench', hosts=['Bench.example.com'], note='The bench API')
  assert saved.status_code == 201, saved.get_json()
  assert saved.get_json()["secret"]["hosts"] == ["bench.example.com"]
  row = ProjectSecret.query.one()
  assert 's3cr3t' not in row.value_encrypted

  # developers write the integrations: they see names and hosts, never values
  shown = listed(bob)
  assert not shown["can_manage"]
  assert [(s["name"], s["hosts"], s["note"], s["inherited"], s["updated_by"]) for s in shown["secrets"]] == [
    ("BENCH_TOKEN", ["bench.example.com"], "The bench API", False, "alice")]
  assert 's3cr3t' not in str(shown) and 's3cr3t' not in str(saved.get_json())
  assert listed(alice)["can_manage"]
  # viewers don't, nor do developers change them
  assert carol.get('/api/v1/project/secrets', query_string={"project": PROJECT}).status_code == 403
  assert put(bob, name='BENCH_TOKEN', value='mine-now', hosts=['evil.example.com']).status_code == 403
  assert bob.delete('/api/v1/project/secrets/BENCH_TOKEN', query_string={"project": PROJECT}).status_code == 403
  # secrets are set by people in the browser, not with tokens
  token = new_token(alice)["token"]
  with_token = make_client()
  assert with_token.put('/api/v1/project/secrets', query_string={"project": PROJECT}, headers=bearer(token),
                        json={"name": "OTHER", "value": "abcdef", "hosts": ["x.example.com"]}).status_code in (401, 403)

  # what's wrong is said
  for body in [{"name": "lower", "value": "abcdef", "hosts": ["a.example.com"]}, {"name": "NEW", "hosts": ["a.example.com"]},
               {"name": "NEW", "value": "abcdef", "hosts": ["https://a.example.com/x"]}, {"name": "NEW", "value": "abcdef"}]:
    refused = put(alice, **body)
    assert refused.status_code == 400 and refused.get_json()["reason"] == "invalid_secret", body

  # without a value, a secret keeps its own
  assert put(alice, name='BENCH_TOKEN', hosts=['bench.example.com', 'bench2.example.com']).status_code == 200
  from backend import encryption
  assert encryption.decrypt(ProjectSecret.query.one().value_encrypted) == 's3cr3t-bench'
  assert put(alice, name='BENCH_TOKEN', value='n3w-bench', hosts=['bench.example.com']).status_code == 200
  assert encryption.decrypt(ProjectSecret.query.one().value_encrypted) == 'n3w-bench'

  # their key can be rotated
  assert [s.kind for s in encryption.stored_secrets()].count('project_secret') == 1

  assert alice.delete('/api/v1/project/secrets/BENCH_TOKEN', query_string={"project": PROJECT}).status_code == 200
  assert alice.delete('/api/v1/project/secrets/BENCH_TOKEN', query_string={"project": PROJECT}).status_code == 404
  assert ProjectSecret.query.count() == 0

  events = [e.action for e in AuditEvent.query.order_by(AuditEvent.id).all() if e.action.startswith('project_secret.')]
  assert events == ['project_secret.create', 'project_secret.update', 'project_secret.update', 'project_secret.delete']
  update = [e for e in AuditEvent.query.all() if e.action == 'project_secret.update'][-1]
  assert update.project_id == PROJECT and 'n3w' not in str(update.meta) and update.meta["changes"]["value"] == "changed"


def test_folders_secrets_are_their_projects(team):
  from backend import project_secrets
  root, alice = team['root'], team['alice']
  # alice owns the project, not its folder
  assert put(alice, project=FOLDER, name='JENKINS_JOB', value='folder-token', hosts=['jenkins.example.com']).status_code == 403
  assert put(root, project=FOLDER, name='JENKINS_JOB', value='folder-token', hosts=['jenkins.example.com']).status_code == 201
  assert put(root, project=FOLDER, name='BENCH_TOKEN', value='folder-bench', hosts=['bench.example.com']).status_code == 201
  assert put(alice, name='BENCH_TOKEN', value='project-bench', hosts=['bench.example.com']).status_code == 201

  shown = {(s["name"], s["scope"]): s for s in listed(alice)["secrets"]}
  assert shown[("JENKINS_JOB", FOLDER)]["inherited"] and not shown[("JENKINS_JOB", FOLDER)]["overridden"]
  # the project's own wins over its folder's
  assert shown[("BENCH_TOKEN", FOLDER)]["overridden"] and not shown[(("BENCH_TOKEN", PROJECT))]["inherited"]
  used = project_secrets.rows_for(PROJECT)
  assert {name: row.scope for name, row in used.items()} == {"JENKINS_JOB": FOLDER, "BENCH_TOKEN": PROJECT}
  # each says whether who asks can change it: a folder's, its owners
  assert not shown[("JENKINS_JOB", FOLDER)]["can_manage"] and shown[("BENCH_TOKEN", PROJECT)]["can_manage"]
  assert {(s["name"], s["scope"]): s["can_manage"] for s in listed(root)["secrets"]}[("JENKINS_JOB", FOLDER)]
  # what the folder's owners can't change, the project's can't delete
  assert alice.delete('/api/v1/project/secrets/JENKINS_JOB', query_string={"project": PROJECT}).status_code == 404
