"""
Who speaks for a project (backend/sender_trust.py): developers send results, but a commit's artifacts (what batches
started on it run) and the project's configuration (taken from its reference branch) aren't replaced by whoever
sends results and says so.
"""
import hashlib

from .conftest import new_token, bearer
from .test_access import team, ingest, PROJECT, SHA  # noqa: F401 (fixtures)
from .test_batch_tokens import uploads_root  # noqa: F401 (fixture)
from .test_jobs import storage  # noqa: F401 (fixture)


def send(client, token, path, content=b"content\n"):
  return client.put(f"/api/v1/commit/{SHA}/artifacts/files/{path}?project={PROJECT}", data=content,
                    headers={**bearer(token), "X-Content-SHA256": hashlib.sha256(content).hexdigest()})


def service_token(owner, name='ci'):
  account = owner.post('/api/v1/service-accounts', json={"name": name, "project": PROJECT, "role": "developer"})
  assert account.status_code == 201, account.get_json()
  token = owner.post(f"/api/v1/service-accounts/{account.get_json()['id']}/tokens", json={"name": name, "scopes": ["read", "ingest"]})
  assert token.status_code == 201, token.get_json()
  return token.get_json()["token"]


def developer(team, name):
  granted = team['root'].post('/api/v1/project/access/grants', json={"project": PROJECT, "subject": {"type": "user", "id": team['ids'][name]}, "role": "developer"})
  assert granted.status_code == 201, granted.get_json()
  return new_token(team[name])["token"]


def test_a_commits_artifacts_are_their_senders(team, client, uploads_root):
  from backend.models import CiCommit
  from backend.database import db_session
  bob, dave = new_token(team['bob'])["token"], developer(team, 'dave')
  # a developer sends the artifacts of a commit that has none, and sends them again
  assert send(client, bob, "build/app.bin").status_code == 200
  assert send(client, bob, "build/app.bin", b"rebuilt\n").status_code == 200
  # another developer doesn't replace what batches run for everyone
  refused = send(client, dave, "build/app.bin", b"evil\n")
  assert refused.status_code == 403 and refused.get_json()["reason"] == 'artifacts_owned' and "sent by bob" in refused.get_json()["error"]
  assert client.post(f"/api/v1/commit/{SHA}/artifacts/upload-plan?project={PROJECT}", headers=bearer(dave), json={"files": []}).status_code == 403
  # nor by saying they are theirs
  assert client.post('/api/v1/commit/', headers=bearer(dave), json={
    "project": PROJECT, "commit_sha": SHA, "data": {"artifacts_sent_by": {"user_id": team['ids']['dave'], "user_name": "dave", "trusted": True}},
  }).status_code == 200
  assert send(client, dave, "build/app.bin", b"evil\n").status_code == 403
  folder = CiCommit.query.filter(CiCommit.hexsha == SHA).one().uploaded_artifacts_dir
  assert (folder / "build/app.bin").read_bytes() == b"rebuilt\n"

  # the project's CI sends the commit's: a new set, without the developer's files
  ci = service_token(team['alice'])
  assert send(client, ci, "build/other.bin").status_code == 200
  db_session.remove()
  commit = CiCommit.query.filter(CiCommit.hexsha == SHA).one()
  assert commit.data["artifacts_sent_by"]["trusted"] is True and commit.data["artifacts_sent_by"]["user_name"].endswith('ci[bot]')
  assert not (folder / "build/app.bin").exists() and (folder / "build/other.bin").exists()
  # then developers don't replace them, the one who first sent them included; owners and the CI do
  assert send(client, bob, "build/app.bin").status_code == 403
  assert send(client, ci, "build/other.bin", b"again\n").status_code == 200
  assert send(client, new_token(team['alice'])["token"], "build/other.bin", b"by an owner\n").status_code == 200
  assert (folder / "build/other.bin").read_bytes() == b"by an owner\n"


def test_artifacts_sent_before_senders_were_noted(team, client, uploads_root):
  """Commits whose artifacts were sent by an older server: we don't know by whom, so only trusted senders replace them"""
  from sqlalchemy.orm.attributes import flag_modified
  from backend.models import CiCommit
  from backend.database import db_session
  bob = new_token(team['bob'])["token"]
  assert send(client, bob, "a.bin").status_code == 200
  commit = CiCommit.query.filter(CiCommit.hexsha == SHA).one()
  commit.data = {k: v for k, v in commit.data.items() if k != 'artifacts_sent_by'}
  flag_modified(commit, "data")
  db_session.commit()
  assert send(client, bob, "a.bin").status_code == 403
  assert send(client, service_token(team['alice']), "a.bin").status_code == 200


def reference_commit(client, token, sha, **config):
  """A commit sent as being on the reference branch, with a configuration"""
  headers = bearer(token) if token else None
  return ingest(client, headers=headers, commit_sha=sha, commit_branch="master",
                qaboard_config={"project": {"name": PROJECT, "reference_branch": "master"}, **config})


def test_the_projects_configuration_follows_who_speaks_for_it(team, client, monkeypatch):
  monkeypatch.setenv('QABOARD_CONFIGURATION_FROM', 'verified')
  from backend.models import Project
  from backend.database import db_session

  def integrations():
    db_session.remove()
    return ((Project.query.filter(Project.id == PROJECT).one().data or {}).get('qatools_config') or {}).get('integrations')
  # the project's CI (a service account) sets it (a project without one takes its first from whoever sends it)
  ci = service_token(team['alice'])
  assert reference_commit(client, ci, 'a' * 39 + '1', integrations=[{"text": "first"}]).status_code == 200
  assert integrations() == [{"text": "first"}]
  # a developer says a commit is on the reference branch: its results are saved, not the configuration it brings
  bob = new_token(team['bob'])["token"]
  assert reference_commit(client, bob, 'd' * 40, integrations=[{"text": "evil", "href": "https://evil.example"}]).status_code == 200
  assert integrations() == [{"text": "first"}]
  # the CI and the project's owners do change it
  assert reference_commit(client, ci, 'e' * 40, integrations=[{"text": "docs"}]).status_code == 200
  assert integrations() == [{"text": "docs"}]
  assert reference_commit(client, new_token(team['alice'])["token"], 'f' * 40, integrations=[{"text": "owner"}]).status_code == 200
  assert integrations() == [{"text": "owner"}]
  # commits of other branches never did
  assert ingest(client, headers=bearer(new_token(team['alice'])["token"]), commit_sha='1' * 40, commit_branch="feature",
                qaboard_config={"project": {"name": PROJECT}, "integrations": []}).status_code == 200
  assert integrations() == [{"text": "owner"}]


def test_cis_that_run_as_people_update_the_configuration(team, client):
  """
  The default of existing servers: their CIs send results with people's tokens, or `qa` finds one in their home. No one
  has to create a service account for the project to follow its reference branch.
  """
  from backend.models import Project
  from backend.database import db_session

  def integrations():
    db_session.remove()
    return ((Project.query.filter(Project.id == PROJECT).one().data or {}).get('qatools_config') or {}).get('integrations')
  bob, dave = new_token(team['bob'])["token"], developer(team, 'dave')
  assert reference_commit(client, bob, 'a' * 40, integrations=[{"text": "bob's push"}]).status_code == 200
  answer = reference_commit(client, dave, 'b' * 40, integrations=[{"text": "dave's push"}])
  assert answer.status_code == 200 and 'X-QABoard-Warning' not in answer.headers
  assert integrations() == [{"text": "dave's push"}]


def test_the_ci_is_told_when_the_configuration_isnt_updated(team, client, monkeypatch):
  monkeypatch.setenv('QABOARD_CONFIGURATION_FROM', 'verified')
  ci, bob = service_token(team['alice']), new_token(team['bob'])["token"]
  assert reference_commit(client, ci, 'a' * 40, integrations=[]).status_code == 200

  def warning(sha, branch="master", job_type="ci", integrations=[{"text": "new"}]):
    answer = ingest(client, headers=bearer(bob), commit_sha=sha, commit_branch=branch, job_type=job_type,
                    qaboard_config={"project": {"name": PROJECT, "reference_branch": "master"}, "integrations": integrations})
    assert answer.status_code == 200
    return answer.headers.get('X-QABoard-Warning')
  assert "service account" in warning('b' * 40)
  # nothing to say when nothing changed, on other branches, nor to people who try something on their computer
  assert warning('c' * 40, integrations=[]) is None
  assert warning('d' * 40, branch="feature") is None
  assert warning('e' * 40, job_type="local") is None


def test_a_ci_job_speaks_for_the_branch_it_ran_on(monkeypatch):
  from types import SimpleNamespace as N
  from backend import sender_trust
  service = N(kind='service', user_name='ci[bot]')

  def ci_job(ref):
    return N(user=service, token=N(kind='ci', data={"ref": ref} if ref else {}))
  assert sender_trust.speaks_for_branch(PROJECT, 'main', ci_job('refs/heads/main'))
  assert sender_trust.speaks_for_branch(PROJECT, 'main', ci_job('main'))
  # a job of a feature branch, or of a tag, that says its commit is on main
  assert not sender_trust.speaks_for_branch(PROJECT, 'main', ci_job('refs/heads/feature'))
  assert not sender_trust.speaks_for_branch(PROJECT, 'main', ci_job('refs/tags/main'))
  assert not sender_trust.speaks_for_branch(PROJECT, 'main', ci_job('refs/pull/3/merge'))
  # issuers that give no ref: their policy's conditions are what was verified
  assert sender_trust.speaks_for_branch(PROJECT, 'main', ci_job(None))
  # a service account's own token; and requests without an identity, as before
  assert sender_trust.speaks_for_branch(PROJECT, 'main', N(user=service, token=N(kind='service', data={})))
  assert sender_trust.speaks_for_branch(PROJECT, 'main', N(user=None, token=None))
  # whoever else admins believe
  monkeypatch.setenv('QABOARD_CONFIGURATION_FROM', 'anyone')
  assert not sender_trust.speaks_for_branch(PROJECT, 'main', ci_job('refs/heads/feature'))
  assert sender_trust.ran_elsewhere('main', ci_job('refs/heads/feature'))
  # tokens that don't say where the job ran
  assert not any(sender_trust.ran_elsewhere('main', actor) for actor in
                 (ci_job('refs/heads/main'), ci_job(None), N(user=service, token=N(kind='service', data={})), N(user=None, token=None)))


def test_the_list_of_artifacts_says_who_sent_them_and_serves_a_shared_storage_when_asked(team, client, uploads_root, storage):
  """For agents: they add the commit's artifacts to their checkout, from wherever the server keeps them"""
  import json
  from backend.models import CiCommit
  from backend.database import db_session
  bob = new_token(team['bob'])["token"]
  url = f"/api/v1/commit/{SHA}/artifacts?project={PROJECT}"
  # in a storage the server shares with who saved them: only when asked (`qa save-artifacts` asks what was *sent*)
  commit = CiCommit.query.filter(CiCommit.hexsha == SHA).one()
  commit.commit_dir_override = str(storage / 'commits' / SHA)
  db_session.commit()
  folder = commit.artifacts_dir
  (folder / 'manifests').mkdir(parents=True)
  (folder / 'build').mkdir()
  (folder / 'build' / 'app.bin').write_bytes(b"binary")
  (folder / 'manifests' / 'build.json').write_text(json.dumps({"build/app.bin": {"st_size": 6}}))
  assert client.get(url, headers=bearer(bob)).get_json()["reason"] == 'not_uploaded'
  shared = client.get(f"{url}&shared=1", headers=bearer(bob))
  assert shared.status_code == 200, shared.get_json()
  listed = shared.get_json()
  assert listed["shared_storage"] is True and "sent_by" not in listed
  assert listed["files"]["build/app.bin"] == {"sha256": hashlib.sha256(b"binary").hexdigest(), "size": 6, "executable": False}
  # who can't read the project doesn't
  assert client.get(f"{url}&shared=1", headers=bearer(new_token(team['dave'])["token"])).status_code in (401, 403, 404)
  # sent over HTTP: with who sent them
  assert send(client, bob, "build/app.bin").status_code == 200
  manifest = json.dumps({"build/app.bin": {"sha256": hashlib.sha256(b"content\n").hexdigest(), "st_size": 8}}).encode()
  assert send(client, bob, "manifests/build.json", manifest).status_code == 200
  assert client.get(url, headers=bearer(bob)).get_json()["sent_by"] == {"user_name": "bob", "trusted": False}


def test_the_projects_metrics_declared_in_code_follow_who_speaks_for_it(team, client, monkeypatch):
  """Like its configuration: a developer sends any branch, and the reference_branch they want"""
  monkeypatch.setenv('QABOARD_CONFIGURATION_FROM', 'verified')
  from backend.models import CiCommit, Project
  from backend.database import db_session

  def loss():
    db_session.remove()
    return (Project.query.filter(Project.id == PROJECT).one().data or {})["metrics_definitions"]["loss"]

  def send_loss(token, sha, smaller_is_better, branch="master", reference="master"):
    return ingest(client, headers=bearer(token), commit_sha=sha, commit_branch=branch, metrics_definitions={"loss": {"smaller_is_better": smaller_is_better}},
                  qaboard_config={"project": {"name": PROJECT, "reference_branch": reference}})
  assert send_loss(service_token(team['alice']), 'a' * 40, True).status_code == 200
  assert loss() == {"smaller_is_better": True}
  bob = new_token(team['bob'])["token"]
  assert send_loss(bob, 'b' * 40, False).status_code == 200
  assert send_loss(bob, 'c' * 40, False, branch="feature", reference="feature").status_code == 200
  assert loss() == {"smaller_is_better": True}
  # their commits show the metrics as they declare them
  assert CiCommit.query.filter(CiCommit.hexsha == 'c' * 40).one().data["metrics_definitions"] == {"loss": {"smaller_is_better": False}}
  assert send_loss(new_token(team['alice'])["token"], 'd' * 40, False).status_code == 200
  assert loss() == {"smaller_is_better": False}
