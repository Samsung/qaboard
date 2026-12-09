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
