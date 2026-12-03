"""Limits admins set on what projects create (backend/limits.py): new runs per project and day, projects per namespace"""
import pytest

from .conftest import new_token, bearer
from .test_ingest import send


@pytest.fixture(autouse=True)
def counters(monkeypatch):
  """Counted in this process: the tests' Redis, if any, is shared with other runs"""
  from backend import limits, hybrid_cache, settings
  monkeypatch.setattr(hybrid_cache, 'redis_available', lambda: False)
  limits.reset()
  yield
  limits.reset()
  settings.invalidate_cache()


def set_limit(monkeypatch, name, value):
  from backend import settings
  monkeypatch.setenv(name, str(value))
  settings.invalidate_cache()


def run(client, path, **extra):
  return send(client, 'output', rel_input_path=path, **extra)


def test_no_limit_by_default(client):
  for i in range(5):
    assert run(client, f'{i}.png').status_code == 200


def test_new_runs_per_project_and_day(client, monkeypatch):
  from backend import limits
  from backend.models import Output
  set_limit(monkeypatch, 'QABOARD_LIMIT_RUNS_PER_DAY', 2)
  assert run(client, 'a.png').status_code == 200
  assert run(client, 'b.png').status_code == 200
  refused = run(client, 'c.png')
  assert refused.status_code == 429, refused.get_json()
  body = refused.get_json()
  assert (body['reason'], body['limit'], body['per']) == ('rate_limited', 2, 'day')
  assert "2 runs today" in body['error'] and 0 < int(refused.headers['Retry-After']) <= 24 * 3600
  assert Output.query.count() == 2
  # runs that exist are updated: their metrics, their end
  assert run(client, 'a.png', metrics={"loss": 0.1}).status_code == 200
  # each project its count
  assert run(client, 'c.png', project='other/repo').status_code == 200
  # the next day
  limits.reset()
  assert run(client, 'c.png').status_code == 200
  # admins lift it
  set_limit(monkeypatch, 'QABOARD_LIMIT_RUNS_PER_DAY', 0)
  assert run(client, 'd.png').status_code == 200 and run(client, 'e.png').status_code == 200


def test_counters_are_per_day():
  import datetime
  from backend import limits
  day = datetime.datetime(2027, 2, 1, 23, 59, tzinfo=datetime.timezone.utc)
  assert [limits.count('runs', 'a/b', now=day) for _ in range(3)] == [1, 2, 3]
  assert limits.count('runs', 'a/c', now=day) == 1
  assert limits.count('runs', 'a/b', now=day + datetime.timedelta(minutes=2)) == 1
  assert limits.seconds_to_tomorrow(day) == 60


@pytest.mark.real_ingest_default
def test_projects_per_namespace(client, logged_in, monkeypatch):
  set_limit(monkeypatch, 'QABOARD_LIMIT_PROJECTS_PER_NAMESPACE', 2)
  alice = logged_in('alice')
  token = bearer(new_token(alice)['token'])
  # her own namespace: two projects (a sub-project counts)
  assert send(client, 'output', headers=token, project='alice/first').status_code == 200
  assert send(client, 'output', headers=token, project='alice/first/sub').status_code == 200
  refused = send(client, 'output', headers=token, project='alice/third')
  assert refused.status_code == 403, refused.get_json()
  body = refused.get_json()
  assert body['reason'] == 'project_create_denied' and "2 projects" in body['error'] and "raise the limit" in body['hint']
  # the projects that exist take results
  assert send(client, 'output', headers=token, project='alice/first', rel_input_path='b.png').status_code == 200
  # admins create more
  root = bearer(new_token(logged_in('root', is_admin=True))['token'])
  assert send(client, 'output', headers=root, project='alice/third').status_code == 200
