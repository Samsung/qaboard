"""
The lists of commits (api.py commit_is_listed): those with batches, and those that had runs, e.g. after people deleted
their batches to run tests on them again. Not those that never had runs: what `qa save-artifacts` sent, or what older
servers created for each push.
"""
import datetime

import pytest

from .test_jobs import World, storage  # noqa: F401 (fixtures)
from .test_ingest import send, set_ingest_auth, PROJECT, SHA


SINCE = {"from": "2020-01-01T00:00:00.000Z"}
RAN = 'd' * 40


@pytest.fixture
def world(storage):
  return World(storage)


def listed(client):
  response = client.get('/api/v1/commits', query_string={"project": PROJECT, **SINCE})
  assert response.status_code == 200, response.get_json()
  return {commit["id"]: commit for commit in response.get_json()}


def counted(client):
  response = client.get('/api/v1/commit-counts', query_string={"project": PROJECT, **SINCE})
  assert response.status_code == 200, response.get_json()
  return response.get_json()["all"]


def test_commits_whose_batches_were_deleted_stay_listed(logged_in, world, monkeypatch):
  from backend.models import CiCommit
  set_ingest_auth(monkeypatch, 'off')
  alice = logged_in('alice')
  batch = world.batch(PROJECT, hexsha=RAN)
  world.run(batch, deleted=False, files=True)
  # as when its runs were sent (api/outputs.py)
  batch.ci_commit.latest_output_datetime = datetime.datetime.now(datetime.timezone.utc)
  world.commit()
  # a commit without runs, like `qa save-artifacts` sends
  assert send(alice, 'commit').status_code == 200
  assert world.db.query(CiCommit).filter(CiCommit.hexsha == SHA).one().latest_output_datetime is None

  commits = listed(alice)
  assert list(commits) == [RAN] and counted(alice) == 1
  batch_id = commits[RAN]["batches"]["default"]["id"]
  assert alice.delete(f'/api/v1/batch/{batch_id}').status_code == 200

  commits = listed(alice)
  assert list(commits) == [RAN] and counted(alice) == 1
  assert commits[RAN]["batches"] == {} and commits[RAN]["latest_output_datetime"]


def test_deleted_batches_are_remembered(logged_in, world, monkeypatch):
  """
  Commits whose batches were deleted stay in "Yours" and without the CI's (backend/models/DeletedBatch.py), and lists
  of batches say which were deleted, until one with the same name runs again
  """
  set_ingest_auth(monkeypatch, 'off')
  alice, bob = logged_in('alice'), logged_in('bob')
  ci = world.batch(PROJECT, hexsha=RAN)
  world.run(ci, deleted=False, files=True)
  tried = world.batch(PROJECT, hexsha=RAN, label='@alice| try')
  tried.origin, tried.user_name = 'local', 'alice'
  world.run(tried, deleted=False, files=True)
  tried.latest_output_datetime = datetime.datetime.now()
  ci.ci_commit.latest_output_datetime = datetime.datetime.now(datetime.timezone.utc)
  world.commit()
  tried_id = tried.id

  def commits(client, **params):
    response = client.get('/api/v1/commits', query_string={"project": PROJECT, **SINCE, **params})
    assert response.status_code == 200, response.get_json()
    return {c["id"]: sorted(c["batches"]) for c in response.get_json()}

  def batches(client, **params):
    response = client.get('/api/v1/batches', query_string={"project": PROJECT, "with_deleted": "true", **params})
    assert response.status_code == 200, response.get_json()
    return [(b["label"], (b.get("deleted") or {}).get("by"), (b.get("deleted") or {}).get("runs")) for b in response.get_json()]

  assert commits(alice, scope='mine') == {RAN: ['@alice| try', 'default']}
  assert bob.delete(f'/api/v1/batch/{tried_id}').status_code == 200
  # still mine, and without the CI's, with no batch left
  assert commits(alice, scope='mine') == {RAN: ['default']}
  assert commits(alice, origin='webapp,local') == {RAN: []}
  counts = alice.get('/api/v1/commit-counts', query_string={"project": PROJECT, **SINCE}).get_json()
  assert (counts["without_ci"], counts["mine_without_ci"]) == (1, 1)
  assert batches(alice, scope='mine') == [('@alice| try', 'bob', 1)]
  assert ('@alice| try', 'bob', 1) in batches(alice)
  assert batches(alice, origin='ci') == [('default', None, None)]
  # as before without ?with_deleted
  assert alice.get('/api/v1/batches', query_string={"project": PROJECT, "scope": "mine"}).get_json() == []

  # all the commit's batches
  assert bob.delete(f'/api/v1/commit/{PROJECT}/{RAN}/batches/').status_code == 200
  assert commits(alice) == {RAN: []}
  assert [label for label, *_ in batches(alice)] == ['@alice| try', 'default']

  # the same batch runs again: it's listed once, not deleted
  again = world.batch(PROJECT, hexsha=RAN, label='@alice| try')
  again.origin, again.user_name = 'local', 'alice'
  world.run(again, deleted=False, files=True)
  world.commit()
  assert batches(alice, scope='mine') == [('@alice| try', None, None)]
