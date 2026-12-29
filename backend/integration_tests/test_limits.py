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


# ---- new runs per person and month, the server's per day, and what admins set per person

def limits_module():
  from backend import limits
  return limits


def month_of(monkeypatch, month):
  """One month for the whole test, whenever it runs"""
  monkeypatch.setattr(limits_module(), '_month', lambda now=None: month)


def output_rows():
  from backend.database import db_session
  from backend.models import Output
  db_session.remove()
  return Output.query.count()


def test_new_runs_per_person_and_month(client, logged_in, make_client, monkeypatch):
  from backend.database import db_session
  from backend.models import Output
  month_of(monkeypatch, '2027-02')
  set_limit(monkeypatch, 'QABOARD_LIMIT_RUNS_PER_PERSON_MONTH', 2)
  alice = bearer(new_token(logged_in('alice'))['token'])
  assert run(client, 'a.png', headers=alice, project='alice/one').status_code == 200
  # what qa says the user is doesn't matter: the token's
  second = run(client, 'b.png', headers=alice, project='alice/two', user='bob')
  assert second.status_code == 200
  # her last run of the month: she's told (qa prints the header)
  assert "2 of the 2 new runs this server allows per person this month" in second.headers['X-QABoard-Warning']
  # all projects together: a new project doesn't give more
  refused = run(client, 'c.png', headers=alice, project='alice/three')
  assert refused.status_code == 429, refused.get_json()
  body = refused.get_json()
  assert (body['reason'], body['limit'], body['per'], body['scope']) == ('rate_limited', 2, 'month', 'person')
  assert "alice created 2 new runs this month" in body['error'] and "QA-Board's administrators" in body['error']
  assert 1 <= int(refused.headers['Retry-After']) <= 31 * 24 * 3600 and body['retry_after'] == int(refused.headers['Retry-After'])
  assert output_rows() == 2
  # runs that exist are updated
  assert run(client, 'a.png', headers=alice, project='alice/one', metrics={"loss": 0.1}).status_code == 200
  # the count is in the database: Redis losing its keys, or another process, doesn't reset it
  limits_module().reset()
  assert run(client, 'c.png', headers=alice, project='alice/three').status_code == 429
  # deleting runs gives none back: it limits how many are created
  Output.query.delete()
  db_session.commit()
  assert run(client, 'c.png', headers=alice, project='alice/three').status_code == 429
  # others have their own; admins and results without a token aren't limited per person
  bob = bearer(new_token(logged_in('bob'))['token'])
  assert run(client, 'c.png', headers=bob, project='bob/one').status_code == 200
  root = bearer(new_token(logged_in('root', is_admin=True))['token'])
  assert [run(client, f'{i}.png', headers=root, project='root/one').status_code for i in range(3)] == [200] * 3
  assert run(client, 'anonymous.png', project='group/repo').status_code == 200
  # what she sees
  mine = make_client().get('/api/v1/limits/me', headers=alice).get_json()['runs']
  assert (mine['limit'], mine['used'], mine['period'], mine['exempt']) == (2, 2, '2027-02', None)
  # the next month
  month_of(monkeypatch, '2027-03')
  assert run(client, 'c.png', headers=alice, project='alice/three').status_code == 200


def test_counts_of_past_months_are_deleted(client):
  """By the jobs worker. The last month stays: a request that started before midnight still counts there"""
  import datetime
  from sqlalchemy import text
  from backend import limits
  from backend.database import db_session
  from backend.jobs.worker import Worker
  def periods():
    db_session.remove()
    return [period for period, in db_session.execute(text("SELECT period FROM run_counters ORDER BY period"))]
  def day(year, month):
    return datetime.datetime(year, month, 15, tzinfo=datetime.timezone.utc)
  for counted in (day(2018, 12), day(2019, 11), day(2019, 12), day(2020, 1)):
    limits._add_run(1, counted)
  assert limits.clean_up(day(2020, 1)) == 2
  db_session.commit()
  assert periods() == ['2019-12', '2020-01']
  # the worker, today
  now = datetime.datetime.now(datetime.timezone.utc)
  limits._add_run(1, now)
  db_session.commit()
  Worker(poll_seconds=0, echo=False).housekeeping()
  assert periods() == [f"{now:%Y-%m}"]
  assert limits.runs_this_month(1, now) == 1


def test_requests_at_the_same_time_cant_pass_the_month_together(client, logged_in, monkeypatch):
  # two requests read 1 run of 2 before either saved theirs: the count in the run's transaction refuses the second
  from backend.models import User
  limits = limits_module()
  month_of(monkeypatch, '2027-02')
  set_limit(monkeypatch, 'QABOARD_LIMIT_RUNS_PER_PERSON_MONTH', 1)
  alice = bearer(new_token(logged_in('alice'))['token'])
  assert run(client, 'a.png', headers=alice).status_code == 200
  monkeypatch.setattr(limits, 'person_month_refusal', lambda user, now=None, for_batch=False: None)
  refused = run(client, 'b.png', headers=alice)
  assert refused.status_code == 429 and refused.get_json()['per'] == 'month', refused.get_json()
  # rolled back: no run, and the count didn't move
  assert output_rows() == 1
  assert limits.runs_this_month(User.query.filter(User.user_name == 'alice').one().id) == 1


def test_project_service_accounts_count_for_who_created_them(client, logged_in, monkeypatch):
  month_of(monkeypatch, '2027-02')
  set_limit(monkeypatch, 'QABOARD_LIMIT_RUNS_PER_PERSON_MONTH', 2)
  alice_client = logged_in('alice')
  alice = bearer(new_token(alice_client)['token'])
  assert run(client, 'a.png', headers=alice, project='alice/one').status_code == 200
  account = alice_client.post('/api/v1/service-accounts', json={"name": "ci", "project": 'alice/one', "role": 'developer'})
  assert account.status_code == 201, account.get_json()
  account = account.get_json()
  token = alice_client.post(f'/api/v1/service-accounts/{account["id"]}/tokens', json={"name": "ci", "scopes": ["read", "ingest", "act"]})
  assert token.status_code == 201, token.get_json()
  bot = bearer(token.get_json()['token'])
  assert run(client, 'b.png', headers=bot, project='alice/one').status_code == 200
  refused = run(client, 'c.png', headers=bot, project='alice/one')
  assert refused.status_code == 429, refused.get_json()
  assert "alice (who created alice/one/ci[bot]" in refused.get_json()['error']
  # admins give it a limit of its own: then it counts apart
  root = logged_in('root', is_admin=True)
  response = root.put(f'/api/v1/admin/users/{account["id"]}/limits', json={"limits": {"runs_per_person_month": 10}})
  assert response.status_code == 200, response.get_json()
  assert run(client, 'c.png', headers=bot, project='alice/one').status_code == 200
  assert run(client, 'd.png', headers=alice, project='alice/one').status_code == 429


def test_instance_service_accounts_and_admins_arent_limited(logged_in):
  from backend.models import User
  limits = limits_module()
  logged_in('root', is_admin=True)
  root = User.query.filter(User.user_name == 'root').one()
  assert limits.accountable(root) == (None, 'admin')
  bot = User(user_name='nightly[bot]', kind='service', owner_type='instance', data={"created_by": "root"}, limits={})
  assert limits.accountable(bot) == (None, 'service_account')
  bot.limits = {"runs_per_person_month": 5}
  assert limits.accountable(bot) == (bot, None)
  assert limits.accountable(None) == (None, None)


def test_admins_set_limits_per_person(client, logged_in, make_client, monkeypatch):
  from backend.models import AuditEvent, User
  month_of(monkeypatch, '2027-02')
  monkeypatch.setattr(limits_module(), '_minute', lambda now=None: '2027-02-01T10:00')
  set_limit(monkeypatch, 'QABOARD_LIMIT_RUNS_PER_PERSON_MONTH', 5)
  alice_client = logged_in('alice')
  alice = bearer(new_token(alice_client)['token'])
  alice_id = User.query.filter(User.user_name == 'alice').one().id
  root = logged_in('root', is_admin=True)
  url = f'/api/v1/admin/users/{alice_id}/limits'
  # people don't set their own
  assert alice_client.put(url, json={"limits": {"runs_per_person_month": None}}).status_code == 403
  view = root.get(url).get_json()
  assert view['limits']['runs_per_person_month'] == {"override": False, "value": None, "default": 5, "limit": 5}
  for wrong in ({"runs_per_person_month": 0}, {"runs_per_person_month": "many"}, {"storage": 3}, ["x"]):
    assert root.put(url, json={"limits": wrong}).status_code == 400, wrong
  response = root.put(url, json={"limits": {"runs_per_person_month": 1, "requests_per_minute": 3}})
  assert response.status_code == 200, response.get_json()
  assert response.get_json()['limits']['runs_per_person_month'] == {"override": True, "value": 1, "default": 5, "limit": 1}
  event = AuditEvent.query.filter(AuditEvent.action == 'user.limits').one()
  assert event.changes == {"requests_per_minute": {"from": "default", "to": 3}, "runs_per_person_month": {"from": "default", "to": 1}}
  assert run(client, 'a.png', headers=alice).status_code == 200
  assert run(client, 'b.png', headers=alice).status_code == 429
  # her own requests per minute, while the server has none (her runs were 2 of her 3)
  me = make_client()
  statuses = [me.get('/api/v1/projects', headers=alice).status_code for _ in range(2)]
  assert statuses == [200, 429], statuses
  # no limit for her, whatever the server's
  limits_module().reset()
  assert root.put(url, json={"limits": {"runs_per_person_month": None}}).status_code == 200
  assert run(client, 'b.png', headers=alice).status_code == 200
  runs = root.get(url).get_json()['runs']
  assert (runs['limit'], runs['used']) == (None, 1)
  # back to the server's
  assert root.put(url, json={"limits": {}}).get_json()['limits']['runs_per_person_month']['override'] is False


def test_new_runs_per_day_on_the_server(client, logged_in, monkeypatch):
  set_limit(monkeypatch, 'QABOARD_LIMIT_RUNS_PER_DAY_TOTAL', 2)
  assert run(client, 'a.png').status_code == 200
  assert run(client, 'b.png', project='other/repo').status_code == 200
  refused = run(client, 'c.png', project='third/repo')
  assert refused.status_code == 429, refused.get_json()
  body = refused.get_json()
  assert (body['per'], body['scope'], body['limit']) == ('day', 'server', 2) and "2 new runs today" in body['error']
  assert 0 < int(refused.headers['Retry-After']) <= 24 * 3600
  # the count comes from the database: a process that just started knows it
  limits_module().reset()
  assert run(client, 'c.png', project='third/repo').status_code == 429
  assert run(client, 'a.png', metrics={"loss": 0.2}).status_code == 200
  root = bearer(new_token(logged_in('root', is_admin=True))['token'])
  assert run(client, 'c.png', project='third/repo', headers=root).status_code == 200


def test_batches_arent_started_once_the_month_is_over(client, logged_in, monkeypatch):
  from .test_ingest import SHA
  month_of(monkeypatch, '2027-02')
  set_limit(monkeypatch, 'QABOARD_LIMIT_RUNS_PER_PERSON_MONTH', 1)
  alice_client = logged_in('alice')
  alice = bearer(new_token(alice_client)['token'])
  assert run(client, 'a.png', headers=alice, project='alice/one').status_code == 200
  response = alice_client.post(f'/api/v1/commit/{SHA}/batch?project=alice/one', json={"batch_label": "tuning"})
  assert response.status_code == 429, response.get_json()
  body = response.get_json()
  assert body['per'] == 'month' and body['errors'] == [body['error']]
