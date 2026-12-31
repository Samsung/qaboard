"""Runs that stop reporting, against PostgreSQL: backend/heartbeats.py, and the endpoints that lock a run"""
import datetime
import re
from backend import clock

from .conftest import new_token, bearer


def make_run(**fields):
  from backend.database import db_session
  from backend.models import Project, CiCommit, Batch, Output, TestInput
  project = Project(id="group/repo", data={})
  commit = CiCommit("a" * 40, project=project, branch="master")
  batch = Batch(ci_commit=commit, label="default")
  test_input = TestInput(path="input", database="/")
  output = Output(batch=batch, test_input=test_input, platform="linux", configurations=[], extra_parameters={}, **fields)
  db_session.add_all([project, commit, batch, test_input, output])
  db_session.commit()
  return output.id


def test_silent_runs_are_failed():
  from backend import heartbeats
  from backend.database import db_session
  from backend.models import Output
  long_ago = clock.utcnow() - datetime.timedelta(hours=1)
  silent = make_run(is_pending=True, is_running=True, reported_at=long_ago, data={"heartbeat": True})
  assert heartbeats.fail_silent_runs() == 1
  db_session.remove()
  output = Output.query.get(silent)
  assert output.is_failed and not output.is_running and "Stopped reporting" in output.data["failed_reason"]
  # nothing left to fail
  assert heartbeats.fail_silent_runs() == 0


def test_runs_report_progress(logged_in):
  alice = logged_in('alice', is_admin=True)
  token = new_token(alice)["token"]
  run = make_run(is_pending=True, is_running=True, data={"heartbeat": True})
  response = alice.application.test_client().patch(f'/api/v1/output/{run}/progress', json={"metrics": {"loss": 0.5}}, headers=bearer(token))
  assert response.status_code == 200, response.get_json()


def test_reporting_progress_doesnt_read_the_commits_configuration(logged_in):
  """Runs send it every few seconds: it stays light, whatever the size of qaboard.yaml"""
  from sqlalchemy import event
  from backend.database import db_session, engine
  alice = logged_in('alice', is_admin=True)
  token = new_token(alice)["token"]
  run = make_run(is_pending=True, is_running=True, output_dir_override='/storage/run', data={"heartbeat": True})
  db_session.remove()
  statements = []
  listen = lambda conn, cursor, statement, *args: statements.append(statement)
  event.listen(engine, 'before_cursor_execute', listen)
  try:
    response = alice.application.test_client().patch(f'/api/v1/output/{run}/progress', json={"metrics": {"loss": 0.5}}, headers=bearer(token))
  finally:
    event.remove(engine, 'before_cursor_execute', listen)
  assert response.status_code == 200 and response.get_json()["metrics"] == {"loss": 0.5}
  from_commits = [statement for statement in statements if 'ci_commits' in statement]
  assert len(from_commits) == 1 and 'authored_datetime' in from_commits[0]
  assert not re.search(r'ci_commits(_\d+)?\.data\b', from_commits[0])


def test_a_silent_run_that_reports_again_keeps_when_it_started(logged_in):
  """It wasn't dead: the same attempt goes on (Activity's durations)"""
  from backend import heartbeats
  from backend.database import db_session
  from backend.models import Output
  alice = logged_in('alice', is_admin=True)
  token = new_token(alice)["token"]
  long_ago = clock.utcnow() - datetime.timedelta(hours=1)
  run = make_run(is_pending=True, is_running=True, queued_at=long_ago, started_at=long_ago, reported_at=long_ago, data={"heartbeat": True})
  assert heartbeats.fail_silent_runs() == 1
  response = alice.application.test_client().patch(f'/api/v1/output/{run}/progress', json={"metrics": {"loss": 0.5}}, headers=bearer(token))
  assert response.status_code == 200, response.get_json()
  db_session.remove()
  output = db_session.get(Output, run)
  assert (output.is_running, output.is_failed) == (True, False)
  assert (output.queued_at, output.started_at, output.finished_at) == (long_ago, long_ago, None)


def test_scripts_add_metrics_to_finished_runs(logged_in):
  alice = logged_in('alice', is_admin=True)
  token = new_token(alice)["token"]
  run = make_run(is_pending=False, is_running=False, metrics={"accuracy": 0.5})
  response = alice.application.test_client().patch(f'/api/v1/output/{run}/metrics', json={"metrics": {"recall": 0.75}}, headers=bearer(token))
  assert response.status_code == 200, response.get_json()
  # a script that only gives a unit: we don't know which way is better, and leaving it out means "smaller is better"
  response = alice.application.test_client().patch(f'/api/v1/output/{run}/metrics', headers=bearer(token),
                                                   json={"metrics": {"frames": 3}, "metrics_definitions": {"frames": {"suffix": " f"}}})
  assert response.status_code == 200, response.get_json()
  from backend.database import db_session
  from backend.models import Output
  db_session.remove()
  assert db_session.get(Output, run).batch.ci_commit.data["metrics_definitions"] == {"frames": {"suffix": " f", "smaller_is_better": None}}
