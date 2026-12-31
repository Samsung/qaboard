"""
Storage quotas (backend/quotas.py, docs/design/storage-quotas.md): admins and owners set limits, runs' files are
refused over them, people ask for more and those who decide answer.
"""
import pytest

from .conftest import new_token, bearer
from .test_access import team, ingest, PROJECT  # noqa: F401 (fixtures)
from .test_jobs import count_queries
from .test_buckets import s3, connect, start_run, plan, described, BIG  # noqa: F401 (fixtures)

KB = 1000


@pytest.fixture(autouse=True)
def fresh_quotas(monkeypatch):
  """Servers only report until their admins choose to enforce: these tests' server enforces"""
  from backend import quotas, settings
  monkeypatch.setenv('QABOARD_STORAGE_QUOTA_MODE', 'enforce')
  settings.invalidate_cache()
  quotas.invalidate()
  quotas._pending.clear()
  yield
  quotas.invalidate()
  quotas._pending.clear()


def set_quota(client, subject, limit, scope=PROJECT, user_name='', place='server', **body):
  return client.post('/api/v1/storage/quotas', json={"subject": subject, "scope": scope, "user_name": user_name, "place": place, "limit": limit, **body})


def send(client, token, run_id, path='big.bin', content=BIG):
  return client.put(f'/api/v1/output/{run_id}/files/{path}', data=content, headers=bearer(token))


def setting(key, value):
  from backend.database import db_session
  from backend.models import Setting
  from backend import settings
  db_session.merge(Setting(key=key, value={"value": value}))
  db_session.commit()
  settings.invalidate_cache()


def project_quotas(client, project=PROJECT):
  response = client.get('/api/v1/storage/quotas/project', query_string={"project": project})
  assert response.status_code == 200, response.get_json()
  return response.get_json()


def end_run(client, token, size):
  """The run ends and says its size; the jobs worker counts it"""
  from backend import quotas, storage_usage
  assert ingest(client, headers=bearer(token), storage="upload", is_pending=False, data={"storage": size}).status_code == 200
  # what this process admitted is written at most every 2 s: the jobs worker runs later
  quotas.flush(force=True)
  storage_usage.refresh_range(0, storage_usage.max_batch_id() + 1)


def test_files_over_a_members_quota_are_refused_until_an_owner_raises_it(team, s3):
  # admins give everyone 3 KB per project
  assert set_quota(team['root'], 'member', 3 * KB, scope='*', user_name='*').status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  assert send(team['bob'], token, run["id"]).status_code == 200
  response = send(team['bob'], token, run["id"], 'more.bin')
  assert response.status_code == 507, response.get_json()
  refusal = response.get_json()
  assert refusal["reason"] == 'quota_exceeded' and refusal["scope"] == 'member' and refusal["place"] == 'server'
  assert (refusal["limit"], refusal["used"], refusal["needed"]) == (3 * KB, len(BIG), len(BIG))
  # it says who, how much, and the two ways out
  assert "bob can store 3 KB in group/secret" in refusal["error"] and "delete runs" in refusal["error"] and "owners for more" in refusal["error"]

  # only owners and admins raise it; owners don't set what admins give their project
  for name in ('bob', 'carol', 'dave'):
    assert set_quota(team[name], 'member', 10 * KB, user_name='bob').status_code in (403, 404), name
  assert set_quota(team['alice'], 'project', 10 ** 12).status_code == 403
  assert set_quota(team['alice'], 'member', 10 ** 12, scope='*', user_name='*').status_code == 403
  assert set_quota(team['alice'], 'user', 10 ** 12, user_name='bob').status_code == 403
  response = set_quota(team['alice'], 'member', 10 * KB, user_name='bob')
  assert response.status_code == 200 and response.get_json()["now"]["limit"] == 10 * KB
  assert send(team['bob'], token, run["id"], 'more.bin').status_code == 200

  # what the project stores also has a limit, the admins'
  assert set_quota(team['root'], 'project', 5 * KB).status_code == 200
  refusal = send(team['bob'], token, run["id"], 'again.bin').get_json()
  assert refusal["scope"] == 'project' and refusal["id"] == PROJECT and "ask QA-Board's administrators" in refusal["error"]
  # removing a limit brings the default back: here, none for projects
  assert set_quota(team['root'], 'project', None, remove=True).status_code == 200
  assert send(team['bob'], token, run["id"], 'again.bin').status_code == 200


def test_usage_counts_running_runs_then_what_they_say_when_they_end(team, s3):
  from backend.database import db_session
  from sqlalchemy import text
  assert set_quota(team['root'], 'project', 100 * KB).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  assert send(team['bob'], token, run["id"]).status_code == 200
  report = project_quotas(team['alice'])
  assert report["limits"]["server"]["used"] == len(BIG) and report["limits"]["server"]["state"] == 'ok'
  assert [(m["user_name"], m["server"]["used"], m["server"]["limit"]) for m in report["members"]] == [('bob', len(BIG), None)]
  assert db_session.execute(text("SELECT count(*) FROM storage_admissions")).scalar() == 1

  end_run(team['bob'], token, 90 * KB)
  assert db_session.execute(text("SELECT count(*) FROM storage_admissions")).scalar() == 0
  report = project_quotas(team['alice'])
  assert report["limits"]["server"]["used"] == 90 * KB and report["limits"]["server"]["state"] == 'warning'
  # runs count for the account that sent them, whoever they say they are ("user": "alice" in what `qa` sends)
  assert [m["user_name"] for m in report["members"]] == ['bob']
  mine = team['bob'].get('/api/v1/storage/quotas').get_json()
  assert mine["me"] == 'bob' and mine["limited"] is True and mine["user"]["state"] == 'unlimited'
  assert [(p["project"], p["member"]["server"]["used"], p["limits"]["server"]["limit"]) for p in mine["projects"]] == [(PROJECT, 90 * KB, 100 * KB)]
  # viewers see the project's limit, not who uses what
  theirs = project_quotas(team['carol'])
  assert theirs["limits"]["server"]["limit"] == 100 * KB and theirs["members"] == [] and theirs["can_manage"] is False
  assert team['dave'].get('/api/v1/storage/quotas/project', query_string={"project": PROJECT}).status_code in (403, 404)


def received(ref):
  """What storage_received has for a run: what the server let it store"""
  from backend.database import db_session
  from sqlalchemy import text
  db_session.remove()
  output_id = ref if isinstance(ref, int) else db_session.execute(text("SELECT id FROM outputs WHERE public_id = :ref"), {"ref": ref}).scalar()
  return db_session.execute(text("SELECT server_bytes + bucket_bytes FROM storage_received WHERE output_id = :id"), {"id": output_id}).scalar()


def test_runs_count_at_least_what_the_server_received_whatever_size_they_say(team, s3):
  from backend import storage_usage
  from backend.database import db_session
  from sqlalchemy import text
  assert set_quota(team['root'], 'project', 100 * KB).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  assert send(team['bob'], token, run["id"]).status_code == 200
  assert send(team['bob'], token, run["id"], 'more.bin').status_code == 200
  # an upload that fails stores nothing: it doesn't count
  response = team['bob'].put(f'/api/v1/output/{run["id"]}/files/broken.bin', data=BIG, headers={**bearer(token), "X-Content-SHA256": "0" * 64})
  assert response.status_code == 422, response.get_json()
  assert project_quotas(team['alice'])["limits"]["server"]["used"] == 2 * len(BIG)

  # the run says it stores nothing: it counts what it sent
  end_run(team['bob'], token, 0)
  assert db_session.execute(text("SELECT count(*) FROM storage_admissions")).scalar() == 0
  assert received(run["id"]) == 2 * len(BIG)
  report = project_quotas(team['alice'])
  assert report["limits"]["server"]["used"] == 2 * len(BIG)
  assert [(m["user_name"], m["server"]["used"]) for m in report["members"]] == [('bob', 2 * len(BIG))]
  # saying it again, or a size that isn't one, doesn't lower it; the full rebuild and the refresh of a batch agree
  assert ingest(team['bob'], headers=bearer(token), storage="upload", is_pending=False, data={"storage": "none", "storage_left": 0}).status_code == 200
  storage_usage.refresh_batches([batch_id for (batch_id,) in db_session.execute(text("SELECT id FROM batches"))])
  assert project_quotas(team['alice'])["limits"]["server"]["used"] == 2 * len(BIG)
  storage_usage.refresh_range(0, storage_usage.max_batch_id() + 1)
  assert project_quotas(team['alice'])["limits"]["server"]["used"] == 2 * len(BIG)
  # nor can it say what the server measured a deleted run left
  db_session.remove()
  assert all('storage_left' not in data for (data,) in db_session.execute(text("SELECT data FROM outputs")))
  # a run that says more than it sent counts what it says
  end_run(team['bob'], token, 90 * KB)
  assert project_quotas(team['alice'])["limits"]["server"]["used"] == 90 * KB

  # the run starts again: its folder is emptied, what the previous attempt sent doesn't count anymore
  start_run(team['bob'], token)
  assert received(run["id"]) == 0
  assert send(team['bob'], token, run["id"]).status_code == 200
  end_run(team['bob'], token, 0)
  assert received(run["id"]) == len(BIG)
  assert project_quotas(team['alice'])["limits"]["server"]["used"] == len(BIG)

  # deleted, it counts what the server measured it left
  assert team['alice'].delete(f'/api/v1/output/{run["id"]}', query_string={"soft": "true"}).status_code == 200
  storage_usage.refresh_range(0, storage_usage.max_batch_id() + 1)
  assert received(run["id"]) is None
  assert project_quotas(team['alice'])["limits"]["server"]["used"] == 0


def test_people_ask_for_more_and_owners_decide(team, s3):
  assert set_quota(team['alice'], 'member', 3 * KB, user_name='*').status_code == 200
  ask = lambda client, limit, **body: client.post('/api/v1/storage/quotas/requests', json={"subject": "member", "scope": PROJECT, "limit": limit, **body})
  assert ask(team['bob'], 2 * KB).status_code == 400  # not more
  assert ask(team['dave'], 9 * KB).status_code in (403, 404)  # not theirs to store in
  assert ask(team['carol'], 9 * KB).status_code == 403  # viewers send no results
  response = ask(team['bob'], 9 * KB, message="The new sensor's raw files")
  assert response.status_code == 201, response.get_json()
  request_id = response.get_json()["id"]
  # asking again changes the request
  assert ask(team['bob'], 8 * KB).get_json()["id"] == request_id
  pending = project_quotas(team['alice'])["requests"]
  assert [(r["user"]["user_name"], r["requested"], r["now"]["limit"], r["about"]) for r in pending] == [('bob', 8 * KB, 3 * KB, 'bob in group/secret')]
  assert project_quotas(team['carol'])["requests"] == []

  decide = lambda client, decision, **body: client.post(f'/api/v1/storage/quotas/requests/{request_id}', json={"decision": decision, **body})
  assert decide(team['bob'], 'approve').status_code == 403
  # owners can give something else than what was asked
  response = decide(team['alice'], 'approve', limit=6 * KB, answer="Enough until the cleanup")
  assert response.status_code == 200 and response.get_json()["status"] == 'approved' and response.get_json()["granted"] == 6 * KB
  assert decide(team['alice'], 'deny').status_code == 400
  bob = next(m for m in project_quotas(team['alice'])["members"] if m["user_name"] == 'bob')
  assert bob["server"]["limit"] == 6 * KB and bob["server"]["source"]["default"] is False
  mine = team['bob'].get('/api/v1/storage/quotas', query_string={"project": PROJECT}).get_json()
  assert mine["requests"][0]["status"] == 'approved' and mine["projects"][0]["member"]["server"]["limit"] == 6 * KB


def test_owners_ask_admins_for_their_project(team, s3):
  ask = lambda client, subject='project', **body: client.post('/api/v1/storage/quotas/requests', json={"subject": subject, "scope": PROJECT, "limit": 50 * KB, **body})
  assert ask(team['alice']).get_json()["reason"] == 'no_limit'
  assert set_quota(team['root'], 'project', 10 * KB, scope='group/').status_code == 200
  assert set_quota(team['root'], 'user', 10 * KB, user_name='*').status_code == 200
  assert ask(team['bob']).status_code == 403
  request_id = ask(team['alice']).get_json()["id"]
  mine = ask(team['bob'], subject='user').get_json()
  assert mine["about"] == 'bob, all projects together' and mine["decided_by_owners"] is False
  # owners don't decide what admins give
  assert team['alice'].post(f'/api/v1/storage/quotas/requests/{request_id}', json={"decision": "approve"}).status_code == 403
  everything = team['root'].get('/api/v1/admin/storage/quotas').get_json()
  assert sorted(r["subject"] for r in everything["requests"]) == ['project', 'user']
  assert all(row["updated_at"].endswith('Z') for row in everything["rows"])
  # counted next to the access requests, in the admin pages' navigation
  waiting = lambda: team['root'].get('/api/v1/admin/access-requests').get_json()["storage_requests"]
  assert waiting() == 2
  assert everything["defaults"] == {"project": None, "user": {"limit": 10 * KB}, "member": None}
  assert team['alice'].get('/api/v1/admin/storage/quotas').status_code == 403
  assert team['root'].post(f'/api/v1/storage/quotas/requests/{request_id}', json={"decision": "approve"}).status_code == 200
  assert project_quotas(team['alice'])["limits"]["server"]["limit"] == 50 * KB
  # who asked can withdraw
  assert team['bob'].post(f'/api/v1/storage/quotas/requests/{mine["id"]}', json={"decision": "cancel"}).get_json()["status"] == 'cancelled'
  assert waiting() == 0
  # members' requests are their project's owners'
  assert set_quota(team['alice'], 'member', KB, user_name='*').status_code == 200
  assert ask(team['bob'], subject='member').status_code == 201
  assert waiting() == 0
  rows = team['root'].get('/api/v1/admin/storage/quotas').get_json()["rows"]
  assert [(r["subject"], r["scope"], r["default"]) for r in rows] == [('member', PROJECT, True), ('project', 'group/', True), ('project', PROJECT, False), ('user', '', True)]


def test_admins_search_projects_and_people(team, s3):
  """The lists have the biggest ones: `q` finds the others"""
  from backend.database import db_session
  from sqlalchemy import text
  # 10, 5 and 1 bytes: the lists are sorted by size. The team's own project stores nothing
  for project, user, size in [('team_a/camera', 'alice', 10), ('teamXa/lidar', 'bob', 5), ('other', '', 1)]:
    assert ingest(team['root'], project=project).status_code == 200
    db_session.execute(text("""
      INSERT INTO storage_admissions (output_id, project_id, user_name, server_bytes, bucket_bytes, updated_at)
      SELECT max(id), :project, :user, :size, 0, now() FROM outputs"""), {"project": project, "user": user, "size": size})
  db_session.commit()
  def found(q=None):
    answer = team['root'].get('/api/v1/admin/storage/quotas', query_string={"q": q} if q is not None else {}).get_json()
    assert answer["server"]["used"] == 16, "the totals don't follow the search"
    return [p["project"] for p in answer["projects"]], [u["user_name"] for u in answer["users"]]
  everything = (['team_a/camera', 'teamXa/lidar', 'other'], ['alice', 'bob'])
  assert found() == found('') == found(' ') == everything
  assert found('CAMERA') == (['team_a/camera'], [])
  # text, not a pattern
  assert found('team_a') == (['team_a/camera'], [])
  assert found('%') == ([], [])
  assert found('ali') == ([], ['alice'])


def stores(rows):
  """Runs that sent files: [(project, user, bytes on the server, bytes in the project's bucket)]"""
  from backend.database import db_session
  from sqlalchemy import text
  for project, user, server, bucket in rows:
    db_session.execute(text("""
      INSERT INTO outputs (batch_id, test_input_id, platform, configurations, extra_parameters, is_pending, created_date)
      SELECT batch_id, test_input_id, platform, configurations, extra_parameters, true, now() FROM outputs ORDER BY id LIMIT 1"""))
    db_session.execute(text("""
      INSERT INTO storage_admissions (output_id, project_id, user_name, server_bytes, bucket_bytes, updated_at)
      SELECT max(id), :project, :user, :server, :bucket, now() FROM outputs"""), {"project": project, "user": user, "server": server, "bucket": bucket})
  db_session.commit()


def test_many_subjects_are_measured_together_like_each_alone(team, s3):
  from backend import quotas
  from backend.flask_app import app
  stores([('team/a', 'alice', 10, 1), ('team/a', 'bob', 20, 2), ('team/a/sub', 'alice', 40, 0), ('team_b/x', 'bob', 80, 4), ('teamXb/x', 'bob', 160, 0),
          ('team', 'alice', 320, 0), ('team/a', '', 640, 0)])
  subjects = [('project', 'team/a', ''), ('project', 'team', ''), ('project', 'none', ''), ('user', '', 'alice'), ('user', '', 'bob'), ('user', '', 'nobody'),
              ('member', 'team/a', 'alice'), ('member', 'team/a', 'bob'), ('member', 'team_b/x', 'alice'), ('member', 'team/a', ''),
              ('group', 'team/', ''), ('group', 'team/a/', ''), ('group', 'team_b/', ''), ('group', '*', ''), ('group', 'none/', '')]
  alone = {subject: quotas.used(*subject, fresh=True) for subject in subjects}
  assert alone[('project', 'team/a', '')] == (670, 3) and alone[('group', 'team/', '')] == (710, 3), "a project named like the group isn't in it"
  assert alone[('group', 'team_b/', '')] == (80, 4), "names are text, not patterns"
  quotas.invalidate()
  with app.test_request_context():
    quotas.look_at(subjects)
    assert {subject: quotas.used(*subject) for subject in subjects} == alone
    # what pages read isn't what admission goes by: it looks itself
    assert not quotas._usage
    quotas.look_at([('project', 'team/a', '')], known={('project', 'team/a', ''): quotas.Usage(1, 1)})
    assert quotas.used('project', 'team/a') == (1, 1) and quotas.used('project', 'team/a', fresh=True) == (670, 3)
  assert quotas.used('project', 'team/a') == (670, 3)


def test_pages_read_usage_in_as_many_queries_whatever_there_is(team, s3):
  from backend import buckets, quotas
  def add(names):
    for name in names:
      assert ingest(team['root'], project=f'group/{name}').status_code == 200
    stores([(PROJECT, name, 5, 0) for name in names] + [(f'group/{name}', name, 7, 0) for name in names] + [(f'group/{name}', 'bob', 1, 0) for name in names])
    for name in names:
      assert set_quota(team['root'], 'member', 10 * KB, user_name=name).status_code == 200
      assert set_quota(team['root'], 'user', 10 * KB, scope='', user_name=name).status_code == 200
      assert set_quota(team['root'], 'project', 10 * KB, scope=f'group/{name}').status_code == 200
      assert set_quota(team['root'], 'group', 10 * KB, scope=f'{name}/').status_code == 200
  def queries():
    counted = []
    for name, url in [('root', '/api/v1/admin/storage/quotas'), ('bob', '/api/v1/storage/quotas'), ('alice', f'/api/v1/storage/quotas/project?project={PROJECT}')]:
      # both are kept a few seconds
      quotas.invalidate()
      buckets.invalidate()
      counted.append(count_queries(lambda: team[name].get(url)))
    return counted
  assert set_quota(team['root'], 'group', 100 * KB, scope='group/').status_code == 200
  add(['u1', 'u2'])
  few = queries()
  add([f'v{i}' for i in range(8)])
  assert queries() == few
  answer = team['root'].get('/api/v1/admin/storage/quotas').get_json()
  used = {(l["subject"], l["scope"], l["user_name"]): l["used"] for l in answer["rows"]}
  assert used[('member', PROJECT, 'u1')] == 5 and used[('user', '', 'u1')] == 12 and used[('project', 'group/u1', '')] == 8 and used[('group', 'u1/', '')] == 0
  assert used[('group', 'group/', '')] == 10 * (5 + 7 + 1)


def test_servers_only_report_until_admins_enforce(team, s3, monkeypatch):
  from backend import settings
  monkeypatch.delenv('QABOARD_STORAGE_QUOTA_MODE')
  settings.invalidate_cache()
  assert set_quota(team['root'], 'project', 1 * KB).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  assert send(team['bob'], token, run["id"]).status_code == 200
  report = project_quotas(team['alice'])
  assert report["mode"] == 'report' and report["limits"]["server"]["state"] == 'over'
  setting('storage.quota_mode', 'enforce')
  assert send(team['bob'], token, run["id"], 'more.bin').status_code == 507


def test_a_projects_own_bucket_has_its_owners_limits(team, s3):
  assert connect(team['alice'], price_per_tb_month=23).status_code == 200
  # what admins limit is the storage they provide: not the project's bucket
  assert set_quota(team['root'], 'project', 100).status_code == 200
  assert set_quota(team['alice'], 'project', 3 * KB, place='bucket').status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  assert plan(team['bob'], token, run["id"], [described('a.bin', BIG)]).status_code == 200
  response = plan(team['bob'], token, run["id"], [described('b.bin', BIG)])
  assert response.status_code == 507, response.get_json()
  refusal = response.get_json()
  assert refusal["scope"] == 'project' and refusal["place"] == 'bucket' and "its own bucket" in refusal["error"] and "owners can raise the limit" in refusal["error"]
  # small files stay on the server, in its limit
  assert send(team['bob'], token, run["id"], 'small.txt', b'x' * 200).status_code == 507
  report = project_quotas(team['alice'])
  assert report["places"] == ['server', 'bucket'] and report["limits"]["bucket"]["used"] == len(BIG)
  assert report["own_bucket"]["price_per_tb_month"] == 23 and report["costs"]["bucket"]["monthly"] == 0.0


def finish(client, token, size, **extra):
  """What the server answers to `qa` when a run ends: the quota nearly full, if any"""
  response = ingest(client, headers=bearer(token), storage="upload", is_pending=False, data={"storage": size}, **extra)
  assert response.status_code == 200, response.get_json()
  return response.get_json().get("storage_quota")


def test_the_end_of_a_run_says_what_is_left_of_a_nearly_full_quota(team, s3):
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  assert send(team['bob'], token, run["id"]).status_code == 200
  assert "storage_quota" not in run
  # no limit, then under, at and over the threshold (80%)
  assert finish(team['bob'], token, len(BIG)) is None
  said = {}
  for limit in (3000, 2560, 2100, 2048, 2000):
    assert set_quota(team['root'], 'project', limit).status_code == 200
    said[limit] = finish(team['bob'], token, len(BIG))
  assert said[3000] is None
  assert (said[2560]["scope"], said[2560]["id"], said[2560]["place"], said[2560]["state"]) == ('project', PROJECT, 'server', 'warning')
  assert (said[2560]["limit"], said[2560]["used"], said[2560]["left"], said[2560]["mode"]) == (2560, 2048, 512, 'enforce')
  assert f"The project {PROJECT} can store 2.6 KB in QA-Board's storage and uses 2 KB (80%), 512 B left. To make room, delete runs nobody needs" in said[2560]["message"]
  assert "its owners can ask QA-Board's administrators for more" in said[2560]["message"] and "(97%), 52 B left" in said[2100]["message"]
  for limit in (2048, 2000):
    assert said[limit]["left"] == 0 and said[limit]["state"] == 'over' and "it's full, new files will be refused. To make room" in said[limit]["message"]
  # the admins' threshold
  assert set_quota(team['root'], 'project', 3000).status_code == 200
  setting('storage.quota_warn_at', 60)
  assert finish(team['bob'], token, len(BIG))["left"] == 952
  # not while it runs, nor for runs in a shared storage
  assert "storage_quota" not in start_run(team['bob'], token)
  assert "storage_quota" not in ingest(team['bob'], headers=bearer(token), rel_input_path="inputs/shared.txt").get_json()


def test_servers_that_only_report_dont_say_files_will_be_refused(team, s3, monkeypatch):
  from backend import settings
  monkeypatch.delenv('QABOARD_STORAGE_QUOTA_MODE')
  settings.invalidate_cache()
  assert set_quota(team['root'], 'project', 2000).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  assert send(team['bob'], token, run["id"]).status_code == 200
  quota = finish(team['bob'], token, len(BIG))
  assert quota["mode"] == 'report' and "it's 48 B over. This server only reports it, and still takes files." in quota["message"]
  assert "refused" not in quota["message"]


def test_the_limit_with_the_least_room_left_is_said(team, s3):
  for body in (dict(subject='project', limit=2500), dict(subject='member', limit=2200, user_name='bob'), dict(subject='user', limit=2400, scope='', user_name='bob'),
               dict(subject='group', limit=2300, scope='group/')):
    assert set_quota(team['root'], **body).status_code == 200, body
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  assert send(team['bob'], token, run["id"]).status_code == 200
  scopes = []
  for body in (dict(subject='member', user_name='bob'), dict(subject='group', scope='group/'), dict(subject='user', scope='', user_name='bob')):
    scopes.append(finish(team['bob'], token, len(BIG))["scope"])
    assert set_quota(team['root'], limit=1000 * KB, **body).status_code == 200
  assert [*scopes, finish(team['bob'], token, len(BIG))["scope"]] == ['member', 'group', 'user', 'project']


def test_what_is_left_counts_what_other_processes_received_and_each_run_once(team, s3):
  from backend import quotas
  assert set_quota(team['root'], 'project', 100 * KB).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  assert send(team['bob'], token, run["id"]).status_code == 200
  # another process received the files, and didn't write it yet; this one read the usage before them
  quotas._pending.clear()
  quotas.used('project', PROJECT)
  assert finish(team['bob'], token, 85 * KB)["used"] == 85 * KB
  end_run(team['bob'], token, 85 * KB)
  assert finish(team['bob'], token, 85 * KB)["used"] == 85 * KB
  # the run is done again: what its previous attempt stored was deleted, also before the jobs worker counts it
  start_run(team['bob'], token)
  assert send(team['bob'], token, run["id"]).status_code == 200
  assert finish(team['bob'], token, 82 * KB)["used"] == 82 * KB
  start_run(team['bob'], token)
  assert finish(team['bob'], token, 40 * KB) is None
  # and it agrees with what the jobs worker then counts
  end_run(team['bob'], token, 90 * KB)
  assert project_quotas(team['alice'])["limits"]["server"]["used"] == 90 * KB == finish(team['bob'], token, 90 * KB)["used"]


def test_other_processes_fill_the_same_quota(team, s3):
  """A process counts what it admits, and looks again at what the others did before it fills its share of the room"""
  from backend import quotas
  from backend.database import db_session
  from sqlalchemy import text
  assert set_quota(team['root'], 'project', 100 * KB).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  assert send(team['bob'], token, run["id"], 'a.bin', b'x' * 5 * KB).status_code == 200
  quotas.flush(force=True)
  # another process admits the rest of the room, and wrote it
  db_session.execute(text("UPDATE storage_admissions SET server_bytes = server_bytes + 94000"))
  db_session.commit()
  # this one still sees 5 KB of 100 KB used, read less than a minute ago
  assert quotas.used('project', PROJECT).server == 5 * KB
  assert send(team['bob'], token, run["id"], 'b.bin', b'x' * 5 * KB).status_code == 507
  assert send(team['bob'], token, run["id"], 'c.bin', b'x' * 500).status_code == 200


def count_batches():
  """What the jobs worker does every few minutes. What this process admitted is written at most every 2 s: it runs later"""
  from backend import quotas, storage_usage
  quotas.flush(force=True)
  storage_usage.refresh_range(0, storage_usage.max_batch_id() + 1)


def project_used(client, place='server'):
  return project_quotas(client)["limits"][place]["used"]


def test_a_run_done_again_isnt_refused_for_what_its_previous_attempt_stored(team, s3):
  assert set_quota(team['root'], 'project', 3 * KB).status_code == 200
  assert set_quota(team['root'], 'user', 3 * KB, scope='', user_name='*').status_code == 200
  setting('storage.quota_warn_at', 50)
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  assert send(team['bob'], token, run["id"]).status_code == 200
  end_run(team['bob'], token, len(BIG))
  # again, and again: the files of the attempt before were deleted, the jobs worker didn't count the batch since
  for attempt in (2, 3):
    start_run(team['bob'], token)
    assert project_used(team['alice']) == 0, attempt
    response = send(team['bob'], token, run["id"])
    assert response.status_code == 200, (attempt, response.get_json())
    assert project_used(team['alice']) == len(BIG), attempt
    # it stores as much as any other run: no more
    response = send(team['bob'], token, run["id"], 'more.bin')
    assert response.status_code == 507 and response.get_json()["used"] == len(BIG), attempt
    # the jobs worker counts the batch while the run runs: nothing changes
    count_batches()
    assert project_used(team['alice']) == len(BIG), attempt
    assert send(team['bob'], token, run["id"], 'more.bin').status_code == 507, attempt
    # nor once it ended, before and after it's counted
    assert finish(team['bob'], token, len(BIG))["used"] == len(BIG)
    assert project_used(team['alice']) == len(BIG), attempt
    if attempt == 3:
      count_batches()
      assert project_used(team['alice']) == len(BIG)


def on_disk():
  """What the runs' folders have on the server's disk: {who sent the run: {run id: bytes}}"""
  from backend.database import db_session
  from backend.fs_utils import measure
  from backend.models import Output
  db_session.remove()
  found = {}
  for output in Output.query.all():
    if sender := (output.data.get('submitted_by') or {}).get('user_name'):
      found.setdefault(sender, {})[output.id] = measure(output.output_dir)["bytes"]
  return found


@pytest.mark.parametrize("seed", range(3))
def test_quotas_count_what_is_on_disk_whatever_runs_do(team, s3, seed):
  """Runs of two people in two batches start, send, end, go on, start again, are deleted, and are counted in any order"""
  import random
  random = random.Random(seed)
  assert set_quota(team['root'], 'project', 1000 * KB).status_code == 200
  tokens = {name: new_token(team[name])["token"] for name in ('alice', 'bob')}
  runs = {(label, name): None for label in ('default', 'tuning') for name in 'ab'}
  history = []
  for step in range(60):
    key = random.choice(list(runs))
    named, run = dict(batch_label=key[0], rel_input_path=f"inputs/{key[1]}.txt"), runs[key]
    # the last one, going on, isn't for runs whose files were deleted
    choices = ['start', 'count'] if run is None else ['send', 'send', 'send', 'end', 'end', 'start', 'count'] if run["pending"] else ['start', 'start', 'count', 'delete', 'go on']
    action = random.choice(choices[:-1] if run is not None and run.get("deleted") else choices)
    history.append(' '.join([action, *key]))
    if action == 'count':
      count_batches()
    elif action == 'start':
      sender = random.choice(list(tokens))
      runs[key] = {"id": start_run(team[sender], tokens[sender], **named)["id"], "sender": sender, "pending": True}
    elif action == 'go on':
      # before its end was counted, it counts twice until it ends (docs/todo/storage.md)
      count_batches()
      start_run(team[run["sender"]], tokens[run["sender"]], keep_previous=True, **named)
      run["pending"] = True
    elif action == 'send':
      assert send(team[run["sender"]], tokens[run["sender"]], run["id"], f'{step}.bin', b'x' * random.randint(1, 3000)).status_code == 200
    elif action == 'end':
      # the size it says is right, or it says that it stores nothing
      size = 0 if random.random() < 0.3 else on_disk()[run["sender"]][run["id"]]
      finish(team[run["sender"]], tokens[run["sender"]], size, **named)
      run["pending"] = False
    else:
      assert team['alice'].delete(f'/api/v1/output/{run["id"]}', query_string={"soft": "true"}).status_code == 200
      run["deleted"] = True
    report, stored = project_quotas(team['alice']), {name: sum(sizes.values()) for name, sizes in on_disk().items() if any(sizes.values())}
    assert report["limits"]["server"]["used"] == sum(stored.values()), history
    assert {m["user_name"]: m["server"]["used"] for m in report["members"] if m["server"]["used"]} == stored, history


def test_a_batch_done_again_while_the_jobs_worker_counts_it_is_counted_once(team, s3, monkeypatch):
  from backend import quotas
  assert set_quota(team['root'], 'project', 100 * KB).status_code == 200
  token = new_token(team['bob'])["token"]
  named = [dict(rel_input_path=f"inputs/{name}.txt") for name in 'abc']
  for run in named:
    assert send(team['bob'], token, start_run(team['bob'], token, **run)["id"]).status_code == 200
    finish(team['bob'], token, len(BIG), **run)
  count_batches()
  assert send(team['bob'], token, start_run(team['bob'], token, **named[0])["id"]).status_code == 200
  finish(team['bob'], token, len(BIG), **named[0])
  # it ended: the jobs worker counts the batch right after we found that it must be counted from its runs
  text, counts = quotas.text, []
  def counted_meanwhile(sql):
    if 'WITH storage_received' in sql and not counts:
      counts.append(True)
      count_batches()
    return text(sql)
  quotas.flush(force=True)
  monkeypatch.setattr(quotas, 'text', counted_meanwhile)
  assert quotas.used('project', PROJECT, fresh=True).server == 3 * len(BIG) and counts
  assert quotas.used('project', PROJECT, fresh=True).server == 3 * len(BIG)


def test_what_couldnt_be_deleted_of_a_previous_attempt_still_counts(team, s3, monkeypatch):
  from backend import buckets, uploads
  assert set_quota(team['root'], 'project', 3 * KB).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  assert send(team['bob'], token, run["id"], 'old.bin').status_code == 200
  end_run(team['bob'], token, len(BIG))
  with monkeypatch.context() as patched:
    patched.setattr(uploads, 'clean_run_dir', lambda *args: None)
    start_run(team['bob'], token)
  for _ in range(2):
    assert project_used(team['alice']) == len(BIG)
    assert send(team['bob'], token, run["id"], 'new.bin').status_code == 507
    count_batches()

  # in a bucket admins provide, where QA-Board may not delete
  assert connect(team['root'], scope='group/', prefix='shared').status_code == 200
  other = dict(rel_input_path="inputs/other.txt")
  assert set_quota(team['root'], 'project', 5 * KB).status_code == 200
  run = start_run(team['bob'], token, **other)
  assert plan(team['bob'], token, run["id"], [described('a.bin', BIG)]).status_code == 200
  finish(team['bob'], token, len(BIG), **other)
  count_batches()
  monkeypatch.setattr(buckets.Bucket, 'deletes', property(lambda self: False))
  start_run(team['bob'], token, **other)
  for _ in range(2):
    assert project_used(team['alice']) == 2 * len(BIG)
    assert plan(team['bob'], token, run["id"], [described('b.bin', BIG)]).status_code == 507
    count_batches()


def test_a_run_done_again_in_the_projects_own_bucket(team, s3):
  assert connect(team['alice']).status_code == 200
  assert set_quota(team['alice'], 'project', 3 * KB, place='bucket').status_code == 200
  assert set_quota(team['root'], 'project', 100 * KB).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  assert plan(team['bob'], token, run["id"], [described('a.bin', BIG)]).status_code == 200
  end_run(team['bob'], token, len(BIG))
  for _ in range(2):
    start_run(team['bob'], token)
    assert project_used(team['alice'], 'bucket') == 0
    assert plan(team['bob'], token, run["id"], [described('a.bin', BIG)]).status_code == 200
    count_batches()
    assert project_used(team['alice'], 'bucket') == len(BIG) and project_used(team['alice']) == 0
    assert plan(team['bob'], token, run["id"], [described('b.bin', BIG)]).status_code == 507
    finish(team['bob'], token, len(BIG))
    assert project_used(team['alice'], 'bucket') == len(BIG) and project_used(team['alice']) == 0


def test_someone_elses_run_done_again_leaves_their_quota(team, s3):
  assert set_quota(team['root'], 'user', 3 * KB, scope='', user_name='*').status_code == 200
  tokens = {name: new_token(team[name])["token"] for name in ('alice', 'bob')}
  run = start_run(team['bob'], tokens['bob'])
  assert send(team['bob'], tokens['bob'], run["id"]).status_code == 200
  end_run(team['bob'], tokens['bob'], len(BIG))
  start_run(team['alice'], tokens['alice'])
  assert send(team['alice'], tokens['alice'], run["id"]).status_code == 200
  # what bob sent was deleted: their other runs have room for it, once
  other = start_run(team['bob'], tokens['bob'], rel_input_path="inputs/other.txt")
  assert send(team['bob'], tokens['bob'], other["id"]).status_code == 200
  assert send(team['bob'], tokens['bob'], other["id"], 'more.bin').status_code == 507
  assert send(team['alice'], tokens['alice'], run["id"], 'more.bin').status_code == 507


def test_qa_batch_asks_once_for_all_its_runs(team, s3):
  from backend import quotas
  assert set_quota(team['root'], 'member', 100 * KB, user_name='bob').status_code == 200
  token = new_token(team['bob'])["token"]
  ids = []
  for name in ('a', 'b', 'c'):
    ids.append(start_run(team['bob'], token, rel_input_path=f"inputs/{name}.txt")["id"])
    finish(team['bob'], token, 30 * KB, rel_input_path=f"inputs/{name}.txt")
  quotas.invalidate()
  asked = lambda client, **headers: client.get(f'/api/v1/output/{ids[0]}', query_string={"storage_quota": 1}, headers=headers)
  quota = asked(team['bob'], **bearer(token)).get_json()["storage_quota"]
  assert (quota["scope"], quota["used"], quota["left"]) == ('member', 90 * KB, 10 * KB) and "bob can store" in quota["message"]
  # only when asked; and each their own limits: not bob's to alice, nothing to those who can't see the project
  assert "storage_quota" not in team['bob'].get(f'/api/v1/output/{ids[0]}').get_json()
  assert "storage_quota" not in asked(team['alice']).get_json()
  assert asked(team['dave']).status_code == 404


def test_what_is_left_in_the_projects_own_bucket(team, s3):
  token = new_token(team['bob'])["token"]
  # a run from before the bucket: in the server's storage
  before = dict(rel_input_path="inputs/before.txt")
  assert send(team['bob'], token, start_run(team['bob'], token, **before)["id"]).status_code == 200
  finish(team['bob'], token, len(BIG), **before)
  assert connect(team['alice']).status_code == 200
  assert set_quota(team['alice'], 'project', 2200, place='bucket').status_code == 200
  run = start_run(team['bob'], token)
  assert plan(team['bob'], token, run["id"], [described('a.bin', BIG)]).status_code == 200
  quota = finish(team['bob'], token, len(BIG))
  assert (quota["scope"], quota["place"], quota["used"]) == ('project', 'bucket', len(BIG))
  assert "in its own bucket" in quota["message"] and "its owners can raise the limit" in quota["message"]
  # runs also send their logs and small files to the server: its limit counts too, and is said with less room left
  assert set_quota(team['root'], 'project', 1000 * KB).status_code == 200
  assert finish(team['bob'], token, len(BIG))["place"] == 'bucket'
  assert set_quota(team['root'], 'project', len(BIG) + 10).status_code == 200
  quota = finish(team['bob'], token, len(BIG))
  assert (quota["place"], quota["used"], quota["left"]) == ('server', len(BIG), 10) and "QA-Board's storage" in quota["message"]


def test_a_bucket_admins_provide_counts_like_the_servers_storage(team, s3):
  assert connect(team['root'], scope='group/', prefix='shared').status_code == 200
  assert set_quota(team['root'], 'project', 2200).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  assert plan(team['bob'], token, run["id"], [described('a.bin', BIG)]).status_code == 200
  quota = finish(team['bob'], token, len(BIG))
  assert (quota["place"], quota["used"]) == ('server', len(BIG)) and "QA-Board's storage" in quota["message"]


def test_a_run_ends_when_its_quota_cant_be_read(team, s3, monkeypatch):
  from backend import quotas
  assert set_quota(team['root'], 'project', 2000).status_code == 200
  token = new_token(team['bob'])["token"]
  start_run(team['bob'], token)
  monkeypatch.setattr(quotas, 'measure', lambda *a, **k: 1 / 0)
  quotas.invalidate()
  assert finish(team['bob'], token, len(BIG)) is None


def test_changes_are_in_the_audit_log(team, s3):
  from backend.models import AuditEvent
  assert set_quota(team['alice'], 'member', 3 * KB, user_name='bob', note="intern").status_code == 200
  assert set_quota(team['alice'], 'member', 3 * KB, user_name='bob', note="intern").status_code == 200  # nothing changed
  assert set_quota(team['alice'], 'member', None, user_name='bob', remove=True).status_code == 200
  events = [(e.action, e.project_id, e.target_label, (e.changes or {}).get('limit')) for e in AuditEvent.query.filter(AuditEvent.action.like('quota.%')).order_by(AuditEvent.id)]
  assert events == [('quota.set', PROJECT, 'bob in group/secret', {"from": None, "to": 3 * KB}),
                    ('quota.remove', PROJECT, 'bob in group/secret', {"from": 3 * KB, "to": None})]
