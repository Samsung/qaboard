"""
Storage quotas (backend/quotas.py, docs/design/storage-quotas.md): admins and owners set limits, runs' files are
refused over them, people ask for more and those who decide answer.
"""
import pytest

from .conftest import new_token, bearer
from .test_access import team, ingest, PROJECT  # noqa: F401 (fixtures)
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
  assert received(run["id"]) is None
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
