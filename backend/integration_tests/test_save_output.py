"""
What happens, in which order, when a run is sent (POST /api/v1/output/, `save_output` in backend/api/outputs.py): which
refusal comes first, what the database is told between two commits, and what follows the commit. The rows it saves,
who can send what and each limit have their own tests (test_ingest.py, test_sender_trust.py, test_sent_later.py...).
"""
import datetime
import re

import pytest

from .conftest import bearer, new_token
from .test_batch_tokens import batch_token, uploads_root, COMMAND_ID  # noqa: F401 (fixture)
from .test_client_public_ids import CHOSEN, runs as runs_of
from .test_ingest import output_payload, PROJECT, STORAGE
from .test_jobs import storage  # noqa: F401 (fixture)
from .test_limits import counters, set_limit  # noqa: F401 (fixture)

WRITE = re.compile(r'\s*(INSERT INTO|UPDATE|DELETE FROM|SAVEPOINT|RELEASE SAVEPOINT|ROLLBACK TO SAVEPOINT)\s+"?(\w+)"?', re.IGNORECASE)
LOCK = re.compile(r'FROM\s+"?(\w+)"?.*\bFOR (NO KEY )?UPDATE', re.IGNORECASE | re.DOTALL)
TABLES = ('projects', 'ci_commits', 'batches', 'test_inputs', 'outputs', 'input_projects')
# what save_output calls once the run is saved, or right before: when it's called matters
CALLED = ('empty_for_new_attempt', 'record_attempt', 'save_missed', 'record_run_in_savepoint', 'input_metadata_changed_in',
          'mark_runs_from_code', 'on_run_ended', 'end_batch_token', 'save_metrics_definitions')


class Events(list):
  of_save_output: list
  answer: dict  # the last request's


@pytest.fixture
def events(app, monkeypatch):
  """What a request writes and locks in the database, its commits and rollbacks, and what save_output calls, in order. Time stops"""
  from sqlalchemy import event
  from backend import clock
  from backend.api import outputs
  from backend.database import engine
  seen = Events()
  def statement(conn, cursor, sql, parameters, context, executemany):
    if match := WRITE.match(sql):
      verb = match.group(1).lower().split()[0]
      if 'SAVEPOINT' in match.group(1).upper():
        seen.append(verb)
      elif match.group(2) in TABLES:
        seen.append(f"{verb} {match.group(2)}")
    elif (match := LOCK.search(sql)) and match.group(1) in TABLES:
      seen.append(f"lock {match.group(1)}")
  listeners = [('before_cursor_execute', statement), ('commit', lambda conn: seen.append('COMMIT')),
               ('rollback', lambda conn: seen.append('ROLLBACK'))]
  def wrapped(name, real):
    def call(*args, **kwargs):
      seen.append(f"{name}()")
      return real(*args, **kwargs)
    return call
  for name in CALLED:
    monkeypatch.setattr(outputs, name, wrapped(name, getattr(outputs, name)))
  now = clock.utcnow()
  monkeypatch.setattr(clock, 'utcnow', lambda: now)
  # last, and it only reads: what it reads is cached for some seconds, so not always the same
  monkeypatch.setattr(outputs, 'storage_quota', lambda *args: seen.append('storage_quota()'))
  # not what the request does around it: the token's last use, closing the session
  save_output, seen.of_save_output = outputs.save_output, []
  def only_its_own(data):
    seen.clear()
    try:
      return save_output(data)
    finally:
      seen.of_save_output = list(seen)
  monkeypatch.setattr(outputs, 'save_output', only_its_own)
  for name, listener in listeners:
    event.listen(engine, name, listener)
  yield seen
  for name, listener in listeners:
    event.remove(engine, name, listener)


def runs():
  return runs_of(PROJECT)


def post(client, headers=None, without=(), **extra):
  payload = {key: value for key, value in output_payload(**extra).items() if key not in without}
  return client.post('/api/v1/output/', json=payload, headers=headers or {})


def happened(events, client, headers=None, status=200, **extra):
  """The events of save_output, for one request"""
  response = post(client, headers=headers, **extra)
  assert response.status_code == status, response.get_json()
  events.answer = response.get_json()
  return events.of_save_output


NEW_RUN_SAVED = ['save_missed()', 'record_run_in_savepoint()', 'update batches', 'insert outputs', 'savepoint', 'insert input_projects', 'release', 'COMMIT']
RUN_ENDED = ['on_run_ended()', 'end_batch_token()']


@pytest.fixture
def token(logged_in):
  return bearer(new_token(logged_in('alice', is_admin=True))["token"])


# ---- What is written, and when

def test_a_run_from_start_to_end(client, events):
  # the commit and the input are saved on their own first: they stay if the run is refused
  assert happened(events, client, is_pending=True) == [
    'insert projects', 'insert ci_commits', 'COMMIT',
    'update projects', 'insert test_inputs', 'update ci_commits', 'COMMIT',
    'insert batches', 'record_attempt()', *NEW_RUN_SAVED,
  ]
  # updates are one transaction, and don't lock the project's, commit's or batch's rows (their dates: at most every 5 s)
  assert happened(events, client, is_pending=True, is_running=True) == ['record_attempt()', 'save_missed()', 'update outputs', 'COMMIT']
  # the metrics scripts add at the same time are read again, locked
  assert happened(events, client) == ['record_attempt()', 'lock outputs', 'save_missed()', 'update outputs', 'COMMIT', *RUN_ENDED, 'storage_quota()']


def test_the_dates_of_the_latest_results_are_written_at_most_every_5_seconds(client, events, monkeypatch):
  from backend import clock
  happened(events, client, is_pending=True)
  for seconds, written in ((5, []), (1, ['update projects', 'update ci_commits', 'update batches']), (0, [])):
    now = clock.utcnow() + datetime.timedelta(seconds=seconds)
    monkeypatch.setattr(clock, 'utcnow', lambda now=now: now)
    seen = happened(events, client, is_pending=True)
    assert [e for e in seen if e.startswith('update ') and e != 'update outputs'] == written


def test_a_run_that_says_everything(client, events, token):
  happened(events, client, is_pending=True)
  assert happened(events, client, token, rel_input_path='b', input_metadata={"a": 1}, data={"sdk": True, "root_command_id": COMMAND_ID},
                  metrics_definitions={"loss": {"suffix": "ms"}}) == [
    'insert test_inputs', 'COMMIT', 'record_attempt()', 'save_missed()', 'record_run_in_savepoint()',
    'update test_inputs', 'update batches', 'insert outputs', 'savepoint', 'insert input_projects', 'release', 'COMMIT',
    # once it's saved, each in its own transaction
    'input_metadata_changed_in()', 'mark_runs_from_code()', 'update batches', 'update projects', 'COMMIT', *RUN_ENDED,
    'save_metrics_definitions()', 'lock ci_commits', 'update ci_commits', 'COMMIT', 'lock projects', 'update projects', 'COMMIT',
    'storage_quota()',
  ]


def test_inputs_are_written_only_when_they_change(client, events):
  from backend.database import db_session
  from backend.models import TestInput
  happened(events, client, input_metadata={"a": 1}, is_pending=True)
  for extra in ({"input_metadata": {"a": 1}}, {"input_metadata": {}}, {}):
    seen = happened(events, client, is_pending=True, **extra)
    assert 'update test_inputs' not in seen and 'input_metadata_changed_in()' not in seen
  test_input = TestInput.query.one()
  test_input.dates_checked_at = test_input.file_missing_since = datetime.datetime(2026, 1, 1)
  db_session.commit()
  # a run on it: its file is back
  seen = happened(events, client, is_pending=True)
  assert seen.count('update test_inputs') == 1 and seen[-1] == 'input_metadata_changed_in()'
  test_input = TestInput.query.one()
  assert test_input.file_missing_since is None and test_input.dates_checked_at is not None
  # its metadata may say when it was recorded: its dates are read again
  assert happened(events, client, input_metadata={"a": 2}, is_pending=True)[-1] == 'input_metadata_changed_in()'
  test_input = TestInput.query.one()
  assert test_input.data["metadata"] == {"a": 2} and test_input.dates_checked_at is None


def test_what_fails_once_the_run_is_saved_doesnt_fail_it(client, monkeypatch):
  from backend.api import outputs
  def fails(*args, **kwargs):
    raise RuntimeError("no")
  for name in ('mark_runs_from_code', 'save_metrics_definitions'):
    monkeypatch.setattr(outputs, name, fails)
  response = post(client, data={"sdk": True}, metrics_definitions={"loss": {"suffix": "ms"}})
  assert response.status_code == 200, response.get_json()
  run, = runs()
  assert response.get_json()["id"] == run.id and response.get_json()["metrics"] == run.metrics == {"loss": 1.0}


# ---- The folder of the runs that send their files

def test_a_run_that_sends_its_files_empties_its_folder_when_it_starts(client, events, token, uploads_root):
  send = dict(headers=token, storage='upload')
  assert happened(events, client, is_pending=True, **send)[-len(NEW_RUN_SAVED) - 1:] == ['record_attempt()', *NEW_RUN_SAVED]
  folder = runs()[0].output_dir_override
  assert folder.startswith(str(uploads_root))
  # it starts: before the attempt it replaces is noted
  assert happened(events, client, is_pending=True, is_running=True, **send)[:2] == ['empty_for_new_attempt()', 'record_attempt()']
  # it goes on, or ends: in the same folder, even when new runs would have another
  for extra in ({"is_pending": True}, {"is_pending": True, "is_running": True, "keep_previous": True}, {}):
    assert 'empty_for_new_attempt()' not in happened(events, client, output_directory='/ignored', artifacts_commit='/ignored', **send, **extra)
    run, = runs()
    assert run.output_dir_override == folder and run.data["uploads_files"] is True
  # the same run, now saved elsewhere, with a token
  happened(events, client, token)
  run, = runs()
  assert run.output_dir_override is None and "uploads_files" not in run.data


# ---- Refusals: which one comes first, and what they leave

def test_requests_wrong_in_several_ways(client, token, uploads_root, monkeypatch):
  """Everything that is checked before the commit is created, in order: each step fixes what the previous one refused"""
  from backend import config
  from backend.models import Project
  monkeypatch.setenv('QABOARD_INGEST_AUTH', 'token')
  _, secret = batch_token('alice', outputs_dir=str(uploads_root.parent / 'batch'))
  existing = Project.query.count()
  inside = str(uploads_root / PROJECT / '-' / 'a')
  payload = {"public_id": "nope", "storage": "upload", "project": "a/-/b", "batch_label": "other", "commit_sha": None,
             "output_directory": inside, "artifacts_commit": "/etc", "rel_input_path": None}
  headers = {}
  def refusal(**fixes):
    payload.update(fixes)
    response = post(client, headers=headers, **payload)
    body = response.get_json()
    return response.status_code, body.get("reason") or body["error"]
  assert refusal() == (400, "the commit (commit_sha) was not provided")
  assert refusal(commit_sha='c' * 40) == (400, "invalid_public_id")
  monkeypatch.setattr(config, 'upload_root', None)
  assert refusal(public_id=CHOSEN) == (400, "uploads_disabled")
  monkeypatch.setattr(config, 'upload_root', uploads_root)
  assert refusal() == (400, "uploads_unsupported_project")
  monkeypatch.setattr('backend.api.outputs.shared_folders', lambda: False)
  assert refusal(storage=None, project="..") == (400, "no_shared_storage")
  monkeypatch.setattr('backend.api.outputs.shared_folders', lambda: True)
  status, error = refusal()
  assert status == 400 and "/etc" in error
  assert refusal(artifacts_commit="some-protocol://etc") == (400, "uploads_folder")
  status, error = refusal(output_directory=str(uploads_root.parent / 'elsewhere'))
  assert status == 400 and "project" in error
  assert refusal(project="group/repo") == (403, "ingest_token_required")
  headers = bearer(secret)
  status, error = refusal()
  assert (status, error) == (403, "batch_token_limited")
  # its commit and batch, outside of its folder; then a commit it can't create
  assert refusal(commit_sha='b' * 40, batch_label='default') == (403, "batch_token_limited")
  assert refusal(output_directory=str(uploads_root.parent / 'batch' / 'run')) == (400, "the input path was not provided")
  assert Project.query.count() == existing and runs() == []


def test_commits_the_server_cant_know(client, events):
  # no date, and no repository to ask
  response = post(client, without=['commit_authored_datetime'])
  assert response.status_code == 404 and response.get_json()["error"].startswith("Could not find your commit (" + "b" * 40)


def test_a_new_run_wrong_in_several_ways(client, events, token, counters, uploads_root, monkeypatch):  # noqa: F811 (fixture)
  """What is checked once we know which run it is: refusals undo the transaction, before anything of the run changes"""
  from backend.models import Batch
  taken = post(client, headers=token, public_id=CHOSEN)
  assert taken.status_code == 200
  _, redo = batch_token('alice', runs=[taken.get_json()["id"]])
  set_limit(monkeypatch, 'QABOARD_LIMIT_RUNS_PER_DAY', 1)
  assert post(client, headers=token, rel_input_path='counted').status_code == 200
  wrong = {"rel_input_path": "new", "public_id": CHOSEN, "storage": "upload"}
  def refusal(headers, status, reason):
    seen = happened(events, client, headers, status=status, **wrong)
    assert seen.pop() == 'ROLLBACK'
    # nothing of the run was even tried
    assert not [e for e in seen if 'outputs' in e or e in ('record_attempt()', 'empty_for_new_attempt()')], seen
    assert events.answer["reason"] == reason
  refusal(bearer(redo), 403, "batch_token_limited")
  refusal(token, 429, "rate_limited")
  set_limit(monkeypatch, 'QABOARD_LIMIT_RUNS_PER_DAY', 0)
  refusal(token, 400, "invalid_public_id")
  wrong["public_id"] = None
  from backend import uploads
  def no_folder(*args, **kwargs):
    raise uploads.UploadError(418, "no", "invalid_run")
  monkeypatch.setattr(uploads, 'run_dir', no_folder)
  refusal(token, 418, "invalid_run")
  # a batch that has no run yet isn't left either
  wrong["batch_label"] = "another"
  refusal(token, 418, "invalid_run")
  assert [b.label for b in Batch.query] == ['default'] and len(runs()) == 2


def test_a_run_that_exists_wrong_in_several_ways(client, events, token, counters, uploads_root, monkeypatch):  # noqa: F811 (fixture)
  other = post(client, headers=token, rel_input_path='other', public_id=CHOSEN).get_json()
  first = post(client, headers=token, storage='upload', is_pending=True, is_running=True).get_json()
  _, redo = batch_token('alice', runs=[other["id"]])
  set_limit(monkeypatch, 'QABOARD_LIMIT_RUNS_PER_DAY', 1)
  wrong = {"public_id": CHOSEN, "sent_later": {"started_at": "2020-01-01T00:00:00+00:00", "ended_at": "2020-01-01T01:00:00+00:00"}, "metrics": {"loss": 9}}
  def refusal(headers, status, reason):
    assert happened(events, client, headers, status=status, **wrong) == ['ROLLBACK']
    assert events.answer["reason"] == reason
  refusal(bearer(redo), 403, "batch_token_limited")
  # anyone can say what identifies a run
  refusal(None, 403, "ingest_token_required")
  refusal(token, 409, "newer_attempt")
  # not a new run: the limits don't count
  del wrong["sent_later"]
  refusal(token, 400, "invalid_public_id")
  del wrong["public_id"]
  assert post(client, headers=token, **wrong).get_json()["id"] == first["id"]


def test_a_persons_last_run_of_the_month_is_counted_with_the_run(client, events, token, counters, monkeypatch):  # noqa: F811 (fixture)
  """Requests at the same time pass the first check: the count, in the run's transaction, refuses the ones too many"""
  from flask import jsonify
  from backend import limits
  assert post(client, headers=token).status_code == 200
  real, senders = limits.count_new_run, []
  def refused(user):
    senders.append(user.user_name)
    events.append('count_new_run()')
    return jsonify({"error": "too many", "reason": "rate_limited"}), 429
  monkeypatch.setattr(limits, 'count_new_run', refused)
  seen = happened(events, client, token, status=429, rel_input_path='b')
  assert seen[-3:] == ['release', 'count_new_run()', 'ROLLBACK'] and 'insert outputs' in seen
  assert len(runs()) == 1 and senders == ['alice']
  # runs that exist don't count
  assert 'count_new_run()' not in happened(events, client, token)
  monkeypatch.setattr(limits, 'count_new_run', real)
  # not data.user, who anyone can claim to be: without a token, no one
  monkeypatch.setattr(limits, 'new_run_refusal', lambda project_id, user: senders.append(user))
  assert post(client, rel_input_path='c').status_code == 200
  assert senders[-1] is None


# ---- What the run says of itself

def saved(client, **extra):
  response = post(client, **extra)
  assert response.status_code == 200, response.get_json()
  return runs()[0]


def test_why_a_run_failed_is_what_its_last_end_says(client):
  why = {"error": "  ValueError: no  ", "stopped": " by SIGTERM ", "not_finite": {"loss": 12, "psnr": True, "ssim": "3"}}
  run = saved(client, is_failed=True, metrics={"loss": None}, data=why)
  assert run.is_failed and {k: run.data[k] for k in why} == {"error": "ValueError: no", "stopped": "by SIGTERM", "not_finite": {"loss": 12}}
  # metrics can say it too
  assert saved(client, metrics={"is_failed": True}, data={"error": "x" * 1000}).data["error"] == "x" * 300
  # a run that works has no error, and one that starts again isn't failed anymore
  run = saved(client, data=why)
  assert not run.is_failed and run.data["not_finite"] == {"loss": 12} and "error" not in run.data and "stopped" not in run.data
  saved(client, is_failed=True, data=why)
  run = saved(client, is_pending=True, metrics={"loss": 5.0})
  assert run.is_failed is False and not [k for k in why if k in run.data]
  # its metrics are those it ended with
  assert run.metrics == {"loss": 1.0}


def test_a_run_the_server_gave_up_on_ends_when_it_says(client):
  from backend.database import db_session
  run = saved(client, is_pending=True, is_running=True, data={"files_missing": 2})
  assert "files_missing" not in run.data
  given_up = datetime.datetime(2026, 1, 1)
  run.is_pending = run.is_running = False
  run.data, run.finished_at, run.deleted = {**run.data, "failed_reason": "silent"}, given_up, True
  db_session.commit()
  run = saved(client, data={"files_missing": 2})
  assert run.finished_at > given_up and "failed_reason" not in run.data and run.deleted is False
  assert run.data["files_missing"] == 2
  # not when the run had ended by itself: sent again, it ended when it did
  run.finished_at = given_up
  db_session.commit()
  assert saved(client).finished_at == given_up


def test_what_older_clients_send(client):
  run = saved(client, without=['commit_sha', 'configurations', 'rel_input_path'], git_commit_sha='b' * 40, configuration='base:fast',
              input_path='inputs/old.txt', platform='lsf', job_type='ci', commit_ci_dir=str(STORAGE / 'old'),
              data={"job_options": {"command_id": COMMAND_ID}, "submitted_by": "me"}, batch={"id": 1})
  assert (run.platform, run.configurations, run.test_input.path) == ('linux', ['base', 'fast'], 'inputs/old.txt')
  assert run.batch.ci_commit.commit_dir_override == str(STORAGE / 'old') and run.batch.data["type"] == 'ci'
  assert run.data["root_command_id"] == COMMAND_ID and run.data["ci"] is True and run.data["user"] == "alice" and run.data["batch"] == {"id": 1}
  assert "submitted_by" not in run.data
