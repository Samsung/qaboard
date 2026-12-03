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
  # one day for the whole test, whenever it runs
  monkeypatch.setattr(limits, '_today', lambda now=None: '2027-02-01')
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


@pytest.mark.real_ingest_default
def test_requests_per_person_and_minute(client, logged_in, make_client, monkeypatch):
  from backend import limits
  # one minute for the whole test: the count starts again with each minute of the clock
  monkeypatch.setattr(limits, '_minute', lambda now=None: '2027-02-01T10:00')
  set_limit(monkeypatch, 'QABOARD_LIMIT_REQUESTS_PER_MINUTE', 3)
  alice = logged_in('alice')
  token = bearer(new_token(alice)['token'])   # a request
  assert alice.get('/api/v1/projects').status_code == 200
  assert alice.get('/api/v1/projects').status_code == 200
  refused = alice.get('/api/v1/projects')
  assert refused.status_code == 429, refused.get_json()
  body = refused.get_json()
  assert (body['reason'], body['limit'], body['per']) == ('rate_limited', 3, 'minute')
  assert 1 <= int(refused.headers['Retry-After']) <= 60 and body['retry_after'] == int(refused.headers['Retry-After'])
  # her tokens are hers: the same count
  assert make_client().get('/api/v1/projects', headers=token).status_code == 429
  # what nginx asks for each file, and what clients poll, isn't counted
  assert alice.get('/api/v1/config').status_code == 200
  assert alice.get('/api/v1/health').status_code == 200
  assert alice.get('/api/v1/files/authorize', headers={"X-Original-URI": "/s/nothing"}).status_code != 429
  # other people, and admins, go on; anonymous clients share their address's count
  assert logged_in('bob').get('/api/v1/projects').status_code == 200
  root = logged_in('root', is_admin=True)
  assert [root.get('/api/v1/projects').status_code for _ in range(5)] == [200] * 5
  limits.reset()  # signing in was counted for the address
  anonymous = [make_client().get('/api/v1/projects').status_code for _ in range(4)]
  assert anonymous[:3] == [200, 200, 200] and anonymous[3] == 429
  # the next minute
  limits.reset()
  assert alice.get('/api/v1/projects').status_code == 200


def test_the_admin_checklist_says_what_is_not_limited(logged_in, monkeypatch):
  root = logged_in('root', is_admin=True)
  def items():
    return {i['id']: i for i in root.get('/api/v1/admin/overview').get_json()['value_checklist']}
  found = items()
  assert found['limits']['ok'] is False and "Nothing limits" in found['limits']['title']
  assert found['storage_quotas']['ok'] is False and found['storage_quotas']['title'] == "No storage quota is set"
  set_limit(monkeypatch, 'QABOARD_LIMIT_RUNS_PER_DAY', 500)
  found = items()
  assert found['limits']['ok'] is True and found['limits']['detail'] == "Set: limits.runs_per_day."
