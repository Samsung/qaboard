"""Stopping batches (Batch.stop): the runner gets only validated options, and Kubernetes drivers are deleted too"""
from unittest import mock

import pytest

from .test_jobs import World, storage  # noqa: F401 (fixtures)
from .test_ingest import batch_payload, PROJECT, SHA

LSF_ID = "11111111-1111-4111-8111-111111111111"
K8S_ID = "22222222-2222-4222-8222-222222222222"
DRIVER_ID = "33333333-3333-4333-8333-333333333333"


@pytest.fixture
def world(storage):
  return World(storage)


class FakeRunner:
  stopped: list = []

  @classmethod
  def stop_jobs(cls, jobs, job_options):
    cls.stopped.append(job_options)


@pytest.fixture
def runners(monkeypatch):
  from qaboard.runners import runners
  FakeRunner.stopped = []
  monkeypatch.setenv('QABOARD_KUBERNETES_NAMESPACES', 'algo-qa')
  with mock.patch.dict(runners, {'kubernetes': FakeRunner, 'lsf': FakeRunner}):
    yield FakeRunner


def make_batch(world, data):
  from sqlalchemy.orm.attributes import flag_modified
  batch = world.batch('proj/a')
  world.run(batch, deleted=False, pending=True, user='alice')
  batch.data = data
  flag_modified(batch, "data")
  world.db.commit()
  return batch.id


def test_stop_a_kubernetes_batch(logged_in, world, runners):
  from backend.database import db_session
  from backend.models import Batch, Output
  alice = logged_in('alice')
  batch_id = make_batch(world, {
    "commands": {
      LSF_ID: {"runner": "lsf", "user": "alice"},
      K8S_ID: {"runner": "kubernetes", "namespace": "algo-qa", "context": "evil", "image": "x"},
    },
    "submissions": {
      DRIVER_ID: {"id": DRIVER_ID, "runner": "kubernetes", "status": "submitted", "kubernetes_job": "qa-33333333-driver", "namespace": "algo-qa", "user": "alice"},
    },
  })

  # the token of the batch QA-Board started (tokens.mint_for_batch)
  from .test_batch_tokens import batch_token, is_revoked
  token_id, _ = batch_token('alice', command_id=DRIVER_ID)
  other_id, _ = batch_token('alice', command_id=LSF_ID.replace('1', '9'))

  answer = alice.post("/api/v1/batch/stop/", json={"id": batch_id})
  assert answer.status_code == 200, answer.get_json()
  assert is_revoked(token_id) and not is_revoked(other_id)
  # JSONB doesn't keep the order of keys. Kubernetes objects: only those of the batch's project
  assert sorted(runners.stopped, key=lambda options: options["command_id"]) == [
    {"type": "lsf", "command_id": LSF_ID, "bridge": "", "user": "alice"},
    {"type": "kubernetes", "command_id": K8S_ID, "bridge": "", "namespace": "algo-qa", "project": "proj/a", "api_retry_seconds": 15},
    {"type": "kubernetes", "command_id": DRIVER_ID, "bridge": "", "user": "alice", "namespace": "algo-qa", "project": "proj/a", "api_retry_seconds": 15},
  ]
  db_session.expire_all()
  batch = db_session.get(Batch, batch_id)
  assert batch.data["submissions"][DRIVER_ID]["status"] == "stopped"
  assert all(o.is_failed and not o.is_pending for o in db_session.query(Output).filter(Output.batch_id == batch_id))

  # nothing left to stop
  runners.stopped.clear()
  assert alice.post('/api/v1/batch/stop/', json={"id": batch_id}).get_json() == {}
  assert runners.stopped == []


def test_stopped_runs_say_why_and_end_their_batch(logged_in, world, runners):
  """Its runs failed: they say why, and the email users asked for when the batch ends is cancelled, not waiting forever"""
  from backend.database import db_session
  from backend.models import Batch, BatchNotification, Output
  alice = logged_in('alice')
  batch_id = make_batch(world, {"commands": {LSF_ID: {"runner": "lsf", "user": "alice"}}})
  run = world.db.query(Output).filter(Output.batch_id == batch_id).one()
  run.data = {**run.data, "root_command_id": LSF_ID}
  batch = world.db.get(Batch, batch_id)
  world.db.add(BatchNotification(command_id=LSF_ID, ci_commit_id=batch.ci_commit_id, batch_id=batch_id, user_name='alice', status='waiting'))
  world.db.commit()
  assert alice.get(f"/api/v1/output/{run.id}/").get_json()["batch_stopped_at"] is None
  assert alice.post("/api/v1/batch/stop/", json={"id": batch_id}).status_code == 200
  db_session.expire_all()
  run = db_session.query(Output).filter(Output.batch_id == batch_id).one()
  assert run.is_failed and run.data["failed_reason"] == "Its batch was stopped."
  # its `qa batch`, if it waits, learns that it's why its jobs ended
  assert alice.get(f"/api/v1/output/{run.id}/").get_json()["batch_stopped_at"]
  # no "batch ended" email when users stop their batch (user guide)
  assert db_session.query(BatchNotification).filter_by(command_id=LSF_ID).one().status == 'cancelled'


def test_a_run_that_starts_while_the_batch_stops(logged_in, world, runners):
  """Cancelling jobs takes a while: a run can start, and say so, after we read it"""
  from sqlalchemy import text
  from backend.database import db_session, engine
  from backend.models import Batch, Output
  alice = logged_in('alice')
  batch_id = make_batch(world, {"commands": {LSF_ID: {"runner": "lsf", "user": "alice"}}})
  run = world.db.query(Output).filter(Output.batch_id == batch_id).one()
  run.data = {**run.data, "root_command_id": LSF_ID}
  world.db.commit()

  def starts_meanwhile(jobs, job_options):
    with engine.begin() as connection:
      connection.execute(text("""UPDATE outputs SET is_running = true, started_at = now(),
                                 data = (coalesce(data::jsonb, '{}') || '{"heartbeat": true}')::json WHERE batch_id = :id"""), {"id": batch_id})
      connection.execute(text("""UPDATE batches SET data = (coalesce(data::jsonb, '{}') || '{"label_color": "red"}')::json WHERE id = :id"""), {"id": batch_id})
  with mock.patch.object(runners, 'stop_jobs', starts_meanwhile):
    answer = alice.post("/api/v1/batch/stop/", json={"id": batch_id})
  assert answer.status_code == 200, answer.get_json()
  db_session.expire_all()
  run = db_session.query(Output).filter(Output.batch_id == batch_id).one()
  assert run.is_failed and not run.is_pending and not run.is_running
  # what it said stays
  assert run.data["heartbeat"] is True and run.data["failed_reason"] == "Its batch was stopped."
  data = db_session.get(Batch, batch_id).data
  assert data["label_color"] == "red" and list(data["stopped_commands"]) == [LSF_ID]


def test_injected_kubernetes_commands_dont_block_stopping(logged_in, world, runners):
  """Commands are written by unauthenticated calls: one we may not stop is a warning, the LSF jobs are stopped as before"""
  from backend.database import db_session
  from backend.models import Output
  alice = logged_in('alice')
  batch_id = make_batch(world, {"commands": {
    LSF_ID: {"runner": "lsf", "user": "alice"},
    K8S_ID: {"runner": "kubernetes", "namespace": "kube-system"},
    "not-a-uuid": {"runner": "lsf"},
  }})

  answer = alice.post("/api/v1/batch/stop/", json={"id": batch_id})
  assert answer.status_code == 200, answer.get_json()
  assert runners.stopped == [{"type": "lsf", "command_id": LSF_ID, "bridge": "", "user": "alice"}]
  warnings = answer.get_json()["warnings"]
  assert len(warnings) == 2 and any("kube-system" in w for w in warnings)
  db_session.expire_all()
  assert db_session.query(Output).filter(Output.batch_id == batch_id).one().is_failed
  # and the batch can be deleted
  assert alice.delete(f"/api/v1/batch/{batch_id}/").status_code == 200


def test_clients_cant_write_the_servers_batch_data(client, world):
  """POST /api/v1/batch is unauthenticated: it can't make the server stop drivers that don't exist"""
  from backend.database import db_session
  from backend.models import Batch, CiCommit
  forged = {
    "submissions": {DRIVER_ID: {"id": DRIVER_ID, "runner": "kubernetes", "status": "submitted", "kubernetes_job": "x", "namespace": "algo-qa"}},
    "commands": {"replaced": {}},
    "submitted_by": {"user_name": "admin"},
    "best_iter": 3,
    "label_color": "red",
  }
  response = client.post('/api/v1/batch/', json={**batch_payload(), 'data': forged, 'command': {LSF_ID: {"runner": "lsf"}}})
  assert response.status_code == 200, response.get_data(as_text=True)
  db_session.remove()
  data = Batch.query.join(CiCommit).filter(CiCommit.project_id == PROJECT, CiCommit.hexsha == SHA, Batch.label == 'default').one().data
  assert "submissions" not in data and "submitted_by" not in data and "best_iter" not in data
  # commands come from `command`, merged
  assert data["commands"] == {LSF_ID: {"runner": "lsf"}}
  assert data["label_color"] == "red"



def test_stop_a_batch_started_on_the_server(logged_in, world, tmp_path, monkeypatch):
  """With QABOARD_TUNING_RUNNER=local or celery, `qa batch` runs on the server, detached: stopping the batch kills it"""
  import time
  import socket
  import psutil
  from sqlalchemy.orm.attributes import flag_modified
  from backend.database import db_session
  from backend.models import Batch, Output
  from backend.local_jobs import start_detached, qa_environment
  alice = logged_in('alice')
  batch = world.batch('proj/a')
  world.run(batch, deleted=False, pending=True, user='alice')
  log_dir = tmp_path / 'logs'
  log_dir.mkdir()
  script = log_dir / 'qa_batch.sh'
  script.write_text('#!/bin/bash\nsleep 600 & echo $! > child.pid\nwait\n')
  started = start_detached(script, log_dir, qa_environment('local-1'), wait=0.5)
  assert started['status'] == 'submitted'
  # one on another replica of the server
  other = {"id": "other-1", "runner": "celery", "status": "submitted", "pid": 1, "pgid": 1, "host": "other-replica", "log_dir": str(tmp_path / 'other')}
  batch.data = {"submissions": {
    "local-1": {"id": "local-1", "runner": "local", "log_dir": str(log_dir), "created_at": "2026-11-01T00:00:00Z", **started},
    "other-1": other,
  }}
  flag_modified(batch, "data")
  world.db.commit()
  batch_id = batch.id

  # the web app sees it runs
  from backend.models.Batch import with_log_dir_url
  assert with_log_dir_url(batch.data["submissions"]["local-1"])["status"] == "submitted"

  answer = alice.post("/api/v1/batch/stop/", json={"id": batch_id})
  # the one on another replica keeps running: users are told
  assert answer.status_code == 500
  [error] = answer.get_json()["error"]
  assert "other-replica" in error and socket.gethostname() in error
  child = int((log_dir / 'child.pid').read_text())
  for _ in range(50):
    if not psutil.pid_exists(child) or psutil.Process(child).status() == psutil.STATUS_ZOMBIE:
      break
    time.sleep(0.1)
  else:
    raise AssertionError("qa batch's child still runs")
  db_session.expire_all()
  batch = db_session.get(Batch, batch_id)
  assert batch.data["submissions"]["local-1"]["status"] == "stopped"
  assert batch.data["submissions"]["other-1"]["status"] == "submitted"
  # runs may still run on the other replica
  assert db_session.query(Output).filter(Output.batch_id == batch_id).one().is_pending

  # once that one ended, stopping the batch fails its pending runs
  (tmp_path / 'other').mkdir()
  (tmp_path / 'other' / 'exit_code').write_text('0\n')
  answer = alice.post("/api/v1/batch/stop/", json={"id": batch_id})
  assert answer.status_code == 200, answer.get_json()
  db_session.expire_all()
  assert db_session.query(Output).filter(Output.batch_id == batch_id).one().is_failed


def test_the_final_status_of_qa_batch_on_the_server_is_recorded(world, tmp_path):
  """Once `qa batch` ended, its status is read from storage once, then from the database"""
  from sqlalchemy import text
  from sqlalchemy.orm.attributes import flag_modified
  from backend.database import db_session
  from backend.models import Batch
  batch = world.batch('proj/a')
  log_dir = tmp_path / 'logs'
  log_dir.mkdir()
  submission = {"id": "local-1", "runner": "local", "status": "submitted", "pid": 1, "pgid": 1, "host": "other-replica",
                "log_dir": str(log_dir), "created_at": "2026-11-01T00:00:00Z"}
  batch.data = {"label_color": "red", "submissions": {"local-1": submission, "other-1": {**submission, "id": "other-1", "log_dir": str(tmp_path / 'x')}}}
  flag_modified(batch, "data")
  world.db.commit()
  batch_id = batch.id
  (log_dir / 'exit_code').write_text('3\n')

  # while the request's session holds the batch's row, we don't wait for it: next time
  db_session.execute(text("SELECT id FROM batches WHERE id = :id FOR UPDATE"), {"id": batch_id})
  assert db_session.get(Batch, batch_id).to_dict(db_session)["data"]["submissions"]["local-1"]["status"] == "failed"
  db_session.rollback()
  db_session.expire_all()
  assert db_session.get(Batch, batch_id).data["submissions"]["local-1"]["status"] == "submitted"

  serialized = db_session.get(Batch, batch_id).to_dict(db_session)["data"]["submissions"]["local-1"]
  assert (serialized["status"], serialized["exit_code"]) == ("failed", 3)
  db_session.expire_all()
  data = db_session.get(Batch, batch_id).data
  assert data["submissions"]["local-1"] == {**submission, "status": "failed", "exit_code": 3}
  # the rest is as it was
  assert data["submissions"]["other-1"]["status"] == "submitted" and data["label_color"] == "red"
  # we don't read the storage anymore
  (log_dir / 'exit_code').write_text('0\n')
  assert db_session.get(Batch, batch_id).to_dict(db_session)["data"]["submissions"]["local-1"]["exit_code"] == 3


def test_submissions_say_why_qa_batch_waits(world, tmp_path):
  """The runner of a driver that waits (e.g. a pending pod) says why in log.pending.txt: the web app shows it"""
  import datetime
  from sqlalchemy.orm.attributes import flag_modified
  from backend.database import db_session
  from backend.models import Batch
  batch = world.batch('proj/a')
  created_at = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=10)).replace(tzinfo=None).isoformat() + 'Z'
  batch.data = {"submissions": {DRIVER_ID: {"id": DRIVER_ID, "runner": "kubernetes", "status": "submitted", "kubernetes_job": "qa-33333333-driver",
                                            "namespace": "algo-qa", "log_dir": str(tmp_path), "created_at": created_at}}}
  flag_modified(batch, "data")
  world.db.commit()
  (tmp_path / 'log.pending.txt').write_text("The pod waits for a node with a GPU.\n")
  assert batch.to_dict(db_session)["data"]["submissions"][DRIVER_ID]["pending_note"] == "The pod waits for a node with a GPU."
  # after a day, it started or never will: we stop reading the storage
  batch.data["submissions"][DRIVER_ID]["created_at"] = "2026-11-01T00:00:00Z"
  flag_modified(batch, "data")
  world.db.commit()
  assert "pending_note" not in batch.to_dict(db_session)["data"]["submissions"][DRIVER_ID]
  batch.data["submissions"][DRIVER_ID]["created_at"] = created_at
  flag_modified(batch, "data")
  world.db.commit()
  (tmp_path / 'log.txt').write_text("qa batch\n")
  assert "pending_note" not in batch.to_dict(db_session)["data"]["submissions"][DRIVER_ID]


@pytest.mark.parametrize("url", ["/api/v1/batch/redo/", "/api/v1/output/redo/{output_id}/", "/api/v1/commit/{hexsha}/batch/?project=proj/a"])
def test_the_server_starts_no_batches_by_default(logged_in, world, monkeypatch, url):
  """Without QABOARD_TUNING_RUNNER, the server refuses to run `qa batch` (the project's code) in its container"""
  from backend.models import Batch
  monkeypatch.delenv("QABOARD_TUNING_RUNNER", raising=False)
  monkeypatch.delenv("QA_RUNNERS_LSF_BRIDGE", raising=False)
  alice = logged_in('alice')
  batch = world.batch('proj/a')
  run = world.run(batch, deleted=False, user='alice')
  world.commit()
  batch_id, hexsha = batch.id, batch.ci_commit.hexsha
  body = {"id": batch_id} if "batch/redo" in url else {"batch_label": "tuning", "selected_group": "default"}
  response = alice.post(url.format(output_id=run.id, hexsha=hexsha), json=body)
  assert response.status_code == 400, response.get_json()
  answer = response.get_json()
  assert answer["reason"] == "no_server_runner" and "QABOARD_TUNING_RUNNER" in answer["error"] and "`qa batch`" in answer["error"]
  world.db.expire_all()
  assert "submissions" not in (world.db.get(Batch, batch_id).data or {})
