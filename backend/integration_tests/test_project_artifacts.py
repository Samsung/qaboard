"""Finding the artifacts of a branch, a milestone or a commit, for scripts: GET /api/v1/project/artifacts (api/commit_artifacts.py)"""
import datetime
import hashlib
import json

from .test_jobs import admin, storage, world  # noqa: F401 (fixtures)

A, B, C = 'a' * 40, 'b' * 40, 'c' * 40


def saved_commit(world, hexsha, days, files=None, branch='main', project='proj'):  # noqa: F811
  """A commit authored `days` ago, with these artifacts as `qa save-artifacts` saves them in a shared storage"""
  from backend.models import CiCommit
  world.batch(project, hexsha=hexsha, branch=branch)
  commit = world.db.query(CiCommit).filter(CiCommit.project_id == project, CiCommit.hexsha == hexsha).one()
  commit.authored_datetime = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
  folder = world.storage / 'artifacts' / project / hexsha
  commit.commit_dir_override = str(folder)
  if files:
    for path, content in files.items():
      file = commit.repo_artifacts_dir / path
      file.parent.mkdir(parents=True, exist_ok=True)
      file.write_bytes(content)
    manifests = commit.artifacts_dir / 'manifests'
    manifests.mkdir(parents=True, exist_ok=True)
    (manifests / 'models.json').write_text(json.dumps({path: {"md5": hashlib.md5(content).hexdigest(), "st_size": len(content)} for path, content in files.items()}))
  world.commit()
  return commit


def find(client, commit=None, project='proj'):
  return client.get('/api/v1/project/artifacts', query_string={"project": project, **({"commit": commit} if commit else {})})


def test_finds_by_branch_sha_and_milestone(admin, world):  # noqa: F811
  from backend.models import CiCommit, Milestone
  saved_commit(world, A, 3, {'net.onnx': b'v1'})
  saved_commit(world, B, 2, {'net.onnx': b'v2'})
  # its CI is still building
  saved_commit(world, C, 1)
  world.db.add(Milestone(project_id='proj', commit_hexsha=A, batch='default', label='v1.0', shared=True))
  world.commit()

  latest = find(admin, 'main').get_json()
  assert (latest["commit"], latest["branch"], latest["project"]) == (B, 'main', 'proj')
  assert list(latest["files"]) == ['net.onnx'] and latest["files"]["net.onnx"]["st_size"] == 2 and latest["hash"]
  assert latest["url"].startswith('/s/') and latest["url"].endswith(B)
  # the project's reference branch
  assert find(admin).get_json()["commit"] == B
  assert [find(admin, name).get_json()["commit"] for name in (A, A[:8], 'v1.0')] == [A] * 3
  assert find(admin, 'v1.0').get_json()["hash"] != latest["hash"]

  for name, reason in ((C, 'not_uploaded'), ('nope', 'unknown_commit'), ('1' * 40, 'unknown_commit')):
    refused = find(admin, name)
    assert (refused.status_code, refused.get_json()["reason"]) == (404, reason), name
  world.db.query(CiCommit).filter(CiCommit.hexsha == B).one().artifacts_deleted = True
  world.commit()
  assert find(admin, B).get_json()["reason"] == 'deleted'
  assert find(admin, 'main').get_json()["commit"] == A


def test_ambiguous_ids(admin, world):  # noqa: F811
  saved_commit(world, 'a' * 39 + '1', 1, {'net.onnx': b'1'})
  saved_commit(world, 'a' * 39 + '2', 1, {'net.onnx': b'2'})
  assert find(admin, 'a' * 10).status_code == 400


def test_only_for_who_reads_the_project(admin, world, logged_in):  # noqa: F811
  from backend.models import Milestone
  saved_commit(world, A, 3, {'net.onnx': b'v1'})
  saved_commit(world, B, 3, {'net.onnx': b'secret'}, project='secret')
  # a milestone of a project people read, on another's commit
  world.db.add(Milestone(project_id='proj', commit_project_id='secret', commit_hexsha=B, batch='default', label='theirs', shared=True))
  world.commit()
  assert admin.post('/api/v1/project/access/visibility', json={"project": 'secret', "visibility": 'private'}).status_code == 200
  bob = logged_in('bob')
  assert find(bob, 'main').status_code == 200
  assert find(bob, 'main', project='secret').status_code == 403
  assert find(bob, 'theirs').status_code == 403
  assert find(admin, 'theirs').get_json()["project"] == 'secret'
