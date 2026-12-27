"""Activity: what runs now and what ran recently, the batches that start soon, and marking stuck runs as failed"""
import datetime
from backend import clock
from types import SimpleNamespace

import pytest

from .test_jobs import World, run_jobs, storage, admin, start, job  # noqa: F401 (fixtures)
from .test_ingest import output_payload, STORAGE


@pytest.fixture
def world(storage):
  return World(storage)


@pytest.fixture
def alice(logged_in):
  return logged_in('alice')


def ago(**delta):
  return clock.utcnow() - datetime.timedelta(**delta)


def add_run(world, batch, status, user='alice', queued=None, started=None, finished=None, created=None, job_options=None, root_command_id=None):
  from backend.models import Output, TestInput
  world.inputs += 1
  data = {"user": user, **({"job_options": job_options} if job_options else {}), **({"root_command_id": root_command_id} if root_command_id else {})}
  output = Output(batch=batch, test_input=TestInput('/db', f'input-{world.inputs}.bin'), platform='linux', configurations=['base'],
                  extra_parameters={}, deleted=False, data=data, created_date=created or queued or ago(days=1),
                  is_pending=status in ('waiting', 'running'), is_running=status == 'running', is_failed=status == 'failed',
                  queued_at=queued, started_at=started, finished_at=finished)
  world.db.add(output)
  world.db.flush()
  return output.id


def setup_runs(world):
  """In proj/a: alice's batch with runs waiting, running and done; bob's runs, and an old one. In proj/b: alice's failed run."""
  lsf = {"type": "lsf", "queue": "gpu", "command_id": "x", "project": "isp"}
  tuning = world.batch('proj/a', hexsha='a' * 40, label='tuning')
  ids = {"tuning": tuning.id}
  ids['waiting'] = add_run(world, tuning, 'waiting', queued=ago(minutes=30), job_options=lsf, root_command_id='cmd-1')
  ids['running'] = add_run(world, tuning, 'running', queued=ago(hours=2), started=ago(hours=1), job_options=lsf, root_command_id='cmd-1')
  ids['done'] = add_run(world, tuning, 'done', queued=ago(hours=3), started=ago(hours=2, minutes=30), finished=ago(hours=2), job_options=lsf, root_command_id='cmd-1')
  # ended before the window: not shown
  add_run(world, tuning, 'done', queued=ago(days=3), started=ago(days=3), finished=ago(days=2, hours=23))
  # from before QA-Board saved dates: still pending, only with its creation date
  ids['stuck'] = add_run(world, tuning, 'running', user='bob', created=ago(days=20))
  ci = world.batch('proj/a', hexsha='a' * 40, label='default')
  ids['ci'] = ci.id
  ids['bob'] = add_run(world, ci, 'running', user='bob', queued=ago(minutes=10), started=ago(minutes=5), job_options={"type": "local"})
  other = world.batch('proj/b', hexsha='b' * 40, label='default', branch='master')
  ids['failed'] = add_run(world, other, 'failed', queued=ago(hours=5), started=ago(hours=5), finished=ago(hours=4))
  world.commit()
  return ids


def test_overview(alice, world):
  setup_runs(world)
  answer = alice.get('/api/v1/activity/overview').get_json()
  assert answer["scope"] == 'me' and answer["window"] == '24h'
  assert {k: answer["totals"][k] for k in ('waiting', 'running', 'done', 'failed', 'active_projects', 'active_batches', 'long_active')} == {
    'waiting': 1, 'running': 1, 'done': 1, 'failed': 1, 'active_projects': 1, 'active_batches': 1, 'long_active': 0}
  assert [(p["key"], p["waiting"], p["running"], p["ended"], p["failed"]) for p in answer["projects"]] == [('proj/a', 1, 1, 1, 0), ('proj/b', 0, 0, 1, 1)]
  assert answer["queues"][0]["key"] == 'gpu'
  assert "users" not in answer

  everyone = alice.get('/api/v1/activity/overview?scope=all').get_json()
  assert (everyone["totals"]["running"], everyone["totals"]["long_active"]) == (3, 1)
  # the most active runs first, then the most runs
  assert [(u["key"], u["waiting"], u["running"]) for u in everyone["users"]] == [('alice', 1, 1), ('bob', 0, 2)]
  assert everyone["stuck"]["runs"] == 1 and "schedule" not in everyone["stuck"]

  # the timeline: 24 bars of an hour. The latest has the runs that wait and run now.
  bars = everyone["timeline"]["bars"]
  assert len(bars) == 24 and everyone["timeline"]["step_seconds"] == 3600
  # runs that waited or ran at some point during the bar: alice's run waits, and bob's run waited until it started
  # 5 minutes ago. Bars start on the hour: in the first 5 minutes of an hour, bob's run waited during the previous bar.
  minute = datetime.datetime.fromisoformat(everyone["now"].replace('Z', '+00:00')).minute
  assert bars[-1]["running"] == 3
  assert bars[-1]["waiting"] in ([2] if minute > 5 else [1] if minute < 5 else [1, 2])
  # the run pending for 20 days runs in every bar
  assert all(bar["running"] >= 1 for bar in bars)
  assert sum(bar["done"] for bar in bars) == 1 and sum(bar["failed"] for bar in bars) == 1
  # a week back: the run that ended 3 days ago
  week = alice.get('/api/v1/activity/overview?window=7d').get_json()
  assert week["totals"]["done"] == 2 and len(week["timeline"]["bars"]) == 28
  assert alice.get('/api/v1/activity/overview?window=1y').status_code == 400


def test_groups(alice, world):
  ids = setup_runs(world)
  batches = alice.get('/api/v1/activity/items?group=batch&scope=all').get_json()
  assert batches["total"] == 3
  first = batches["items"][0]
  assert (first["batch_id"], first["waiting"], first["running"], first["done"], first["batch_label"], first["nb_users"]) == (ids["tuning"], 1, 2, 1, 'tuning', 2)
  # batches are keyed by their public id, which filters take back (and their integer id, from older links)
  assert first["key"] == first["batch_public_id"] and len(first["key"]) == 16
  for batch in (first["key"], ids["tuning"]):
    assert len(alice.get(f'/api/v1/activity/runs?scope=all&batch={batch}').get_json()["runs"]) == 4
    assert len(alice.get(f'/api/v1/activity/runs?scope=all&group=batch&key={batch}').get_json()["runs"]) == 4
  # commits by their project and sha
  commits = alice.get('/api/v1/activity/items?group=commit&scope=all').get_json()["items"]
  assert all(c["key"] == f'{c["project_id"]}@{c["hexsha"]}' for c in commits)
  for commit in commits:
    for key in (commit["key"], commit["ci_commit_id"]):
      assert len(alice.get(f'/api/v1/activity/runs?scope=all&commit={key}').get_json()["runs"]) == commit["runs"]
  assert alice.get('/api/v1/activity/runs?scope=all&commit=proj/a@' + 'f' * 40).get_json()["runs"] == []
  assert first["queues"] == ['gpu'] and first["runners"] == ['lsf']
  assert first["run_seconds"] == 1800 and first["wait_seconds"] is not None
  # the run pending for 20 days
  oldest = alice.get('/api/v1/activity/items?group=batch&scope=all&sort=oldest').get_json()["items"][0]
  assert oldest["batch_id"] == ids["tuning"] and oldest["active_since"] < first["latest"]

  def keys(**params):
    query = '&'.join(f"{k}={v}" for k, v in params.items())
    return [(i["key"], i["runs"]) for i in alice.get(f'/api/v1/activity/items?scope=all&{query}').get_json()["items"]]
  assert keys(group='project') == [('proj/a', 5), ('proj/b', 1)]
  assert keys(group='user') == [('bob', 2), ('alice', 4)]
  # the most active first, then the latest news
  assert keys(group='runner', status='active') == [('lsf', 2), ('local', 1), ('', 1)]
  assert keys(group='queue', status='ended') == [('gpu', 1), ('', 1)]
  assert keys(group='option', option='project', status='active') == [('', 2), ('isp', 2)]
  assert keys(group='status') == [('running', 3), ('waiting', 1), ('done', 1), ('failed', 1)]
  assert keys(group='project', search='bbbb') == [('proj/b', 1)]
  assert keys(group='batch', search='tun') == [(first["key"], 4)]
  assert alice.get('/api/v1/activity/items?group=nope').status_code == 400
  assert alice.get('/api/v1/activity/items?group=option').status_code == 400


def test_filters(alice, world):
  """Users click a batch, a queue, a branch...: only its runs"""
  ids = setup_runs(world)

  def runs(**params):
    query = '&'.join(f"{k}={v}" for k, v in params.items())
    answer = alice.get(f'/api/v1/activity/runs?scope=all&{query}')
    assert answer.status_code == 200, answer.get_json()
    return sorted(r["id"] for r in answer.get_json()["runs"])
  assert runs(batch=ids["ci"]) == [ids["bob"]]
  assert runs(queue='gpu', status='active') == sorted([ids["waiting"], ids["running"]])
  assert runs(runner='local') == [ids["bob"]]
  assert runs(branch='master') == [ids["failed"]]
  assert runs(option='project', option_value='isp', status='active') == sorted([ids["waiting"], ids["running"]])
  assert runs(command='cmd-1', status='ended') == [ids["done"]]
  assert runs(platform='nope') == []
  # pending for over a day: the run pending for 20 days
  assert runs(status='long') == [ids["stuck"]]
  # the runs pending the longest first
  oldest = alice.get('/api/v1/activity/runs?scope=all&sort=oldest').get_json()["runs"]
  assert [r["id"] for r in oldest[:2]] == [ids["stuck"], ids["running"]]
  assert alice.get('/api/v1/activity/items?scope=all&group=branch').get_json()["total"] == 2
  assert alice.get('/api/v1/activity/runs?batch=nope').status_code == 400
  assert alice.get('/api/v1/activity/runs?option_value=isp').status_code == 400

  # the overview's numbers follow the filters, and name the batch
  overview = alice.get(f'/api/v1/activity/overview?scope=all&batch={ids["tuning"]}').get_json()
  assert (overview["totals"]["waiting"], overview["totals"]["running"]) == (1, 2)
  assert overview["matched"]["batch"]["batch_label"] == 'tuning'
  assert alice.get(f'/api/v1/activity/overview?scope=all&queue=gpu').get_json()["totals"]["running"] == 1

  # marking as failed what's pending for long leaves the rest: alice's runs of the batch are pending for an hour
  def failing(**filters):
    return alice.post('/api/v1/activity/fail', json={"group": 'batch', "key": ids["tuning"], "filters": filters, "dry_run": True}).get_json()["runs"]
  assert (failing(), failing(status='long'), failing(queue='gpu'), failing(queue='cpu')) == (2, 0, 2, 0)


def test_commands(alice, world):
  from sqlalchemy.orm.attributes import flag_modified
  ids = setup_runs(world)
  from backend.models import Batch
  batch = world.db.get(Batch, ids["tuning"])
  batch.data = {"commands": {"cmd-1": {"argv": ["qa", "batch", "tuning"], "command_created_at_datetime": "2026-10-22T08:00:00", "job_url": "https://ci/1", "user": "alice"}}}
  flag_modified(batch, "data")
  world.commit()
  items = alice.get('/api/v1/activity/items?group=command').get_json()["items"]
  command = next(i for i in items if i["key"] == 'cmd-1')
  assert command["command"] == {"argv": "qa batch tuning", "created_at": "2026-10-22T08:00:00", "job_url": "https://ci/1", "runner": None, "user": "alice"}


def test_runs(alice, world):
  ids = setup_runs(world)
  answer = alice.get(f'/api/v1/activity/runs?group=batch&key={ids["tuning"]}&scope=all').get_json()
  assert answer["total"] == 4
  # running first, then waiting, then what ended
  assert [r["status"] for r in answer["runs"]] == ['running', 'running', 'waiting', 'done']
  run = next(r for r in answer["runs"] if r["id"] == ids["waiting"])
  assert run["input_path"].startswith('input-') and run["configurations"] == ['base'] and run["batch_label"] == 'tuning'
  # what users chose, not what qa sets
  assert run["job_options"] == {"type": "lsf", "queue": "gpu", "project": "isp"}
  assert run["output_dir_url"] and run["queued_at"].endswith('Z') and run["started_at"] is None
  [failed] = alice.get('/api/v1/activity/runs?status=failed').get_json()["runs"]
  assert failed["id"] == ids["failed"]
  # "done" isn't always good news
  from backend.models import Output
  missed = [{"reason": "too dark"}]
  world.db.query(Output).filter(Output.id.in_([ids["done"], ids["failed"]])).update({"missed": missed})
  world.db.commit()
  assert [r["missed"] for r in alice.get('/api/v1/activity/runs?status=done').get_json()["runs"]] == [missed]
  assert [r["missed"] for r in alice.get('/api/v1/activity/runs?status=failed').get_json()["runs"]] == [None]
  assert alice.get('/api/v1/activity/runs?group=batch&key=nope').status_code == 400


def test_runs_pages(alice, world):
  """The page's runs are read after sorting all of them: pages follow each other, in both orders"""
  setup_runs(world)
  for sort in ('status', 'oldest'):
    everything = alice.get(f'/api/v1/activity/runs?scope=all&sort={sort}').get_json()
    assert everything["total"] == len(everything["runs"]) > 3
    pages = [alice.get(f'/api/v1/activity/runs?scope=all&sort={sort}&limit=2&offset={offset}').get_json() for offset in range(0, everything["total"], 2)]
    assert all(page["total"] == everything["total"] for page in pages)
    assert [run for page in pages for run in page["runs"]] == everything["runs"]


def test_private_projects_are_hidden(alice, logged_in, world):
  from backend.models import ProjectVisibility
  setup_runs(world)
  world.db.add(ProjectVisibility(path='proj/b', visibility='private'))
  world.commit()
  bob = logged_in('bob')
  everyone = bob.get('/api/v1/activity/overview?scope=all').get_json()
  assert [p["key"] for p in everyone["projects"]] == ['proj/a']
  assert bob.get('/api/v1/activity/items?scope=all&group=project').get_json()["total"] == 1
  assert bob.get('/api/v1/activity/runs?project=proj/b&scope=all').status_code == 403


def test_starting_soon(alice, world):
  """Batches started from QA-Board whose `qa batch` didn't start yet"""
  from sqlalchemy.orm.attributes import flag_modified
  ids = setup_runs(world)
  from backend.models import Batch
  batch = world.db.get(Batch, ids["ci"])
  created = lambda **delta: ago(**delta).isoformat() + 'Z'
  batch.data = {
    "submissions": {
      "queued": {"id": "queued", "status": "submitted", "runner": "lsf", "user": "alice", "created_at": created(minutes=5), "lsf_job_id": "123", "log_dir": str(STORAGE / "logs")},
      "started": {"id": "started", "status": "submitted", "runner": "lsf", "user": "alice", "created_at": created(minutes=20)},
      "failed": {"id": "failed", "status": "failed", "runner": "lsf", "user": "alice", "created_at": created(minutes=5)},
      "lost": {"id": "lost", "status": "submitted", "runner": "lsf", "user": "alice", "created_at": created(days=10)},
      "bobs": {"id": "bobs", "status": "submitting", "runner": "local", "user": "bob", "created_at": created(minutes=1)},
    },
    # `qa batch` started: it saved its command
    "commands": {"started": {"argv": ["qa", "batch"]}},
  }
  flag_modified(batch, "data")
  world.commit()
  soon = alice.get('/api/v1/activity/overview').get_json()["starting_soon"]
  assert [(s["id"], s["lsf_job_id"], s["batch_label"], s["project_id"]) for s in soon] == [('queued', '123', 'default', 'proj/a')]
  assert soon[0]["log_dir_url"]
  everyone = alice.get('/api/v1/activity/overview?scope=all').get_json()["starting_soon"]
  assert [s["id"] for s in everyone] == ['bobs', 'queued']


def test_users_mark_their_runs_as_failed(alice, world, monkeypatch):
  from backend import monitoring
  from backend.database import db_session
  from backend.models import Output, BatchNotification, Batch
  counted = []
  monkeypatch.setattr(monitoring, 'runs_failed', lambda by_project: counted.append(dict(by_project)))
  ids = setup_runs(world)
  batch = world.db.get(Batch, ids["tuning"])
  world.db.add(BatchNotification(command_id='cmd-1', ci_commit_id=batch.ci_commit_id, batch_id=batch.id, user_name='alice', status='waiting'))
  world.commit()
  # a preview first: only alice's own runs, bob's stuck run in the same batch isn't hers
  body = {"group": "batch", "key": ids["tuning"], "scope": "all", "dry_run": True}
  preview = alice.post('/api/v1/activity/fail', json=body).get_json()
  assert preview == {"runs": 2, "batches": 1, "projects": {"proj/a": 2}, "dry_run": True}
  # never everything by mistake
  assert alice.post('/api/v1/activity/fail', json={"scope": "all"}).status_code == 400
  done = alice.post('/api/v1/activity/fail', json={**body, "dry_run": False}).get_json()
  assert done["runs"] == 2
  db_session.expire_all()
  waiting = db_session.get(Output, ids["waiting"])
  assert (waiting.is_pending, waiting.is_running, waiting.is_failed) == (False, False, True)
  assert waiting.finished_at is not None and 'Marked as failed by alice' in waiting.data["failed_reason"]
  assert db_session.get(Output, ids["stuck"]).is_pending
  # counted for Prometheus, like the runs that end through Output.set_status
  assert counted == [{"proj/a": 2}]
  # no run of the command is pending: the email it waited for won't come
  assert db_session.query(BatchNotification).filter_by(command_id='cmd-1').one().status == 'cancelled'
  # it's audited
  assert db_session.execute(__import__('sqlalchemy').text("SELECT count(*) FROM audit_events WHERE action = 'runs.fail'")).scalar() == 1


def test_users_need_access_to_fail_runs(alice, world, monkeypatch):
  ids = setup_runs(world)
  monkeypatch.setenv('QABOARD_SIGNED_IN_ROLE', 'viewer')
  answer = alice.post('/api/v1/activity/fail', json={"group": "batch", "key": ids["tuning"]})
  assert answer.status_code == 403 and answer.get_json()["reason"] == 'forbidden_project'


def test_fail_stuck_runs_job(admin, world):
  from backend.database import db_session
  from backend.models import Output
  ids = setup_runs(world)
  # a dry run first: nothing changes
  dry = start(admin, kind='fail_stuck_runs', older_than='1week', dry_run=True)
  run_jobs()
  answer = job(admin, dry["id"])
  assert answer["status"] == 'done' and answer["progress"]["runs_failed"] == 1
  db_session.expire_all()
  assert db_session.get(Output, ids["stuck"]).is_pending
  # then for real
  real = start(admin, kind='fail_stuck_runs', older_than='1week')
  run_jobs()
  assert job(admin, real["id"])["progress"]["runs_failed"] == 1
  db_session.expire_all()
  stuck = db_session.get(Output, ids["stuck"])
  assert (stuck.is_pending, stuck.is_running, stuck.is_failed) == (False, False, True)
  assert 'after 1week' in stuck.data["failed_reason"]
  # the others are untouched
  assert db_session.get(Output, ids["running"]).is_pending and db_session.get(Output, ids["waiting"]).is_pending
  # admins see the schedule that does it
  assert admin.post('/api/v1/admin/job-schedules', json={"name": "Stuck runs", "kind": "fail_stuck_runs", "params": {"older_than": "1week"}, "cron": "0 3 * * *", "timezone": "UTC"}).status_code == 201
  stuck = admin.get('/api/v1/activity/overview?scope=all').get_json()["stuck"]
  assert stuck["runs"] == 0 and stuck["schedule"]["name"] == 'Stuck runs' and stuck["schedule"]["older_than"] == '1week'
  assert admin.post('/api/v1/admin/jobs', json={"kind": "fail_stuck_runs", "params": {"older_than": "soon"}}).status_code == 400


def sent(client, **status):
  """What the server saved of a run after `qa` sent its status"""
  from backend.database import db_session
  from backend.models import Output
  response = client.post('/api/v1/output/', json=output_payload(**status))
  assert response.status_code == 200, response.get_json()
  db_session.remove()
  output = db_session.get(Output, response.get_json()["id"])
  # the app uses the same session: a copy, so that the next requests don't change it
  return SimpleNamespace(id=output.id, queued_at=output.queued_at, started_at=output.started_at, finished_at=output.finished_at,
                         is_failed=output.is_failed, data=dict(output.data))


def test_runs_say_when_they_were_queued_started_and_ended(client):
  """What `qa batch` and `qa run` send: queued, running, then ended"""
  def send(**status):
    return sent(client, **status)
  queued = send(is_pending=True)
  assert queued.queued_at and not queued.started_at and not queued.finished_at
  running = send(is_pending=True, is_running=True)
  assert running.queued_at == queued.queued_at and running.started_at >= running.queued_at and not running.finished_at
  ended = send(is_pending=False)
  assert (ended.queued_at, ended.started_at) == (running.queued_at, running.started_at) and ended.finished_at >= ended.started_at
  # a redo is a new attempt
  again = send(is_pending=True)
  assert again.queued_at > ended.queued_at and not again.started_at and not again.finished_at
  # `qa run` alone: it runs right away
  direct = send(is_pending=True, is_running=True, rel_input_path='inputs/b.txt')
  assert direct.queued_at == direct.started_at


def test_a_run_the_server_ended_says_when_it_really_ended(client):
  """Failed as stuck, or its batch stopped, but it went on: what it says when it ends replaces the server's guess"""
  from backend.database import db_session
  from backend.models import Output
  running = sent(client, is_pending=True, is_running=True)
  output = db_session.get(Output, running.id)
  output.is_failed = True
  output.set_status(False, False)
  output.data = {**output.data, "failed_reason": "Its batch was stopped."}
  db_session.commit()
  failed_at = output.finished_at
  # clients can't say why it failed: only the server does
  ended = sent(client, is_pending=False, data={"failed_reason": "made up"})
  assert (ended.queued_at, ended.started_at) == (running.queued_at, running.started_at)
  assert ended.finished_at > failed_at and not ended.is_failed and "failed_reason" not in ended.data
  # a run that ended by itself and sends its results again keeps when it ended
  assert sent(client, is_pending=False).finished_at == ended.finished_at


def test_a_run_says_why_it_was_stopped(client, alice):
  """`data.stopped` (qaboard/stopped.py), for its card and Runs activity: only of the end that says it"""
  why = "stopped by SIGTERM after 3 min 5 s (Slurm job 1234_7)"
  killed = sent(client, is_pending=False, is_failed=True, data={"stopped": why})
  assert killed.is_failed and killed.data["stopped"] == why
  runs = alice.get("/api/v1/activity/runs?scope=all").get_json()["runs"]
  assert [run["failed_reason"] for run in runs if run["id"] == killed.id] == [why]
  # done again, it isn't anymore. Nor is a run that worked, or that says something else than a text
  assert "stopped" not in sent(client, is_pending=True, is_running=True).data
  assert "stopped" not in sent(client, is_pending=False, data={"stopped": why}).data
  assert "stopped" not in sent(client, is_pending=False, is_failed=True, data={"stopped": {"why": "?"}}).data


def test_runs_marked_failed_in_the_web_app_end_their_batch(alice, world):
  """Like in Activity: the email users asked for when the batch ends is cancelled, instead of waiting forever"""
  from backend.database import db_session
  from backend.models import BatchNotification, Batch
  ids = setup_runs(world)
  batch = world.db.get(Batch, ids["tuning"])
  world.db.add(BatchNotification(command_id='cmd-1', ci_commit_id=batch.ci_commit_id, batch_id=batch.id, user_name='alice', status='waiting'))
  world.commit()
  def status():
    db_session.expire_all()
    return db_session.query(BatchNotification).filter_by(command_id='cmd-1').one().status
  mark_failed = {"is_pending": False, "is_running": False, "is_failed": True}
  assert alice.put(f'/api/v1/output/{ids["waiting"]}/', json=mark_failed).status_code == 200
  # a run of the command still runs
  assert status() == 'waiting'
  assert alice.put(f'/api/v1/output/{ids["running"]}/', json=mark_failed).status_code == 200
  # the user knows: no "batch ended" email
  assert status() == 'cancelled'


def test_notifications_left_sending_fail(world):
  """Their process died after it claimed them: not `sending` forever"""
  from backend.database import db_session
  from backend.models import BatchNotification
  from backend.notifications.batches import fail_stale_sending
  batch = world.batch('proj/a')
  for command_id, claimed in (('dead', ago(hours=2)), ('now', ago(seconds=5))):
    world.db.add(BatchNotification(command_id=command_id, ci_commit_id=batch.ci_commit_id, batch_id=batch.id, status='sending', finished_at=claimed))
  world.commit()
  assert fail_stale_sending(db_session) == 1
  db_session.expire_all()
  statuses = {n.command_id: (n.status, n.error) for n in db_session.query(BatchNotification)}
  assert statuses == {'dead': ('failed', "The server stopped while sending it."), 'now': ('sending', None)}


def test_older_runs_count_from_when_they_were_created(alice, world):
  """Runs from before QA-Board recorded when runs end: they started when created, and ended compute_time later"""
  from backend.models import Output
  batch = world.batch('proj/a', hexsha='a' * 40, label='old')
  recent = add_run(world, batch, 'done', created=ago(hours=2))
  world.db.get(Output, recent).metrics = {"compute_time": 1500, "loss": 1}
  unknown = add_run(world, batch, 'done', created=ago(hours=1))
  add_run(world, batch, 'failed', created=ago(days=3))
  # started before the window, ended in it
  long = add_run(world, batch, 'done', created=ago(hours=25))
  world.db.get(Output, long).metrics = {"compute_time": 7200}
  # nonsense compute times are ignored
  world.db.get(Output, add_run(world, batch, 'done', created=ago(hours=3))).metrics = {"compute_time": "slow"}
  world.commit()
  answer = alice.get('/api/v1/activity/overview').get_json()
  assert (answer["totals"]["done"], answer["totals"]["failed"]) == (4, 0)
  assert sum(bar["done"] for bar in answer["timeline"]["bars"]) == 4
  assert any(bar["running"] for bar in answer["timeline"]["bars"])
  runs = {r["id"]: r for r in alice.get('/api/v1/activity/runs').get_json()["runs"]}
  assert runs[recent]["estimated"] and runs[recent]["started_at"] == runs[recent]["created_date"]
  assert runs[recent]["finished_at"] > runs[recent]["started_at"]
  assert (runs[unknown]["started_at"], runs[unknown]["finished_at"]) == (None, runs[unknown]["created_date"])
  assert long in runs
  week = alice.get('/api/v1/activity/items?group=batch&window=7d').get_json()["items"][0]
  assert (week["done"], week["failed"], week["run_seconds"]) == (4, 1, (1500 + 7200) / 2)
