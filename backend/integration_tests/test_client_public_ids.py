"""
Runs whose public id the client chose (POST /api/v1/output/ with `public_id`, docs/design/public-ids.md): new runs
take it, a request sent again finds the run, a run that exists keeps its own, an id we don't take gets one answer.
"""
from .test_access import ingest, PROJECT


def runs(project=PROJECT):
  from backend.database import db_session
  from backend.models import Output, Batch, CiCommit
  db_session.remove()
  return Output.query.join(Batch).join(CiCommit).filter(CiCommit.project_id == project).order_by(Output.id).all()


CHOSEN = 'clientchosenidaa'


def test_new_runs_take_the_clients_public_id(client):
  answer = ingest(client, public_id=CHOSEN, is_pending=True, is_running=True)
  assert answer.status_code == 200, answer.get_json()
  assert answer.get_json()["public_id"] == CHOSEN
  # found by it right away
  assert client.get(f'/api/v1/output/{CHOSEN}/').get_json()["id"] == answer.get_json()["id"]
  # sent again (a retry after a timeout), and when it ends: the same run
  for extra in ({"is_pending": True, "is_running": True}, {"is_pending": False}):
    again = ingest(client, public_id=CHOSEN, **extra)
    assert again.status_code == 200, again.get_json()
    assert (again.get_json()["id"], again.get_json()["public_id"]) == (answer.get_json()["id"], CHOSEN)
  assert [r.public_id for r in runs()] == [CHOSEN]


def test_runs_that_exist_keep_their_public_id(client):
  # created by an older client (or `qa batch` that queued it): the server chose
  first = ingest(client).get_json()
  assert first["public_id"] and first["public_id"] != CHOSEN
  # done again by a client that chose another: it's the same run, with the same links
  again = ingest(client, public_id=CHOSEN)
  assert again.status_code == 200, again.get_json()
  assert (again.get_json()["id"], again.get_json()["public_id"]) == (first["id"], first["public_id"])
  # the id it sent is still free: a new run can take it
  other = ingest(client, public_id=CHOSEN, rel_input_path="inputs/b.txt")
  assert other.get_json()["public_id"] == CHOSEN


def test_runs_from_before_public_ids_take_the_clients(client):
  from sqlalchemy import text
  from backend.database import db_session
  first = ingest(client).get_json()
  db_session.execute(text("UPDATE outputs SET public_id = NULL"))
  db_session.commit()
  again = ingest(client, public_id=CHOSEN).get_json()
  assert (again["id"], again["public_id"]) == (first["id"], CHOSEN)


def test_ids_we_dont_take_get_one_answer(client):
  ingest(client, public_id=CHOSEN)
  answers = [
    ingest(client, public_id=value, rel_input_path=f"inputs/{n}.txt")
    for n, value in enumerate(['2222222222222222', 'ABCDEFGHIJKLMNOP', 'short', 12, '', CHOSEN])
  ]
  # malformed, only digits, or another run's: the same answer, that says nothing about the other run
  assert {a.status_code for a in answers} == {400}
  assert len({a.get_data(as_text=True) for a in answers}) == 1
  assert answers[-1].get_json()["reason"] == "invalid_public_id"
  assert 'inputs/a.txt' not in answers[-1].get_data(as_text=True)
  # and nothing was created
  assert [r.public_id for r in runs()] == [CHOSEN]
  # a run that exists, sent with another run's id: refused too, it keeps its own
  other = ingest(client, rel_input_path="inputs/b.txt").get_json()
  refused = ingest(client, public_id=CHOSEN, rel_input_path="inputs/b.txt")
  assert refused.status_code == 400 and refused.get_data(as_text=True) == answers[0].get_data(as_text=True)
  assert client.get(f'/api/v1/output/{other["id"]}/').get_json()["public_id"] == other["public_id"]


def test_older_clients_send_none(client):
  answer = ingest(client)
  assert answer.status_code == 200
  public_id = answer.get_json()["public_id"]
  assert len(public_id) == 16 and not public_id.isdigit()
  # explicitly none: the same
  assert ingest(client, public_id=None).get_json()["public_id"] == public_id


def test_a_concurrent_request_for_the_same_run(client, monkeypatch):
  # Another request for the same run, with the same id, saved it after we looked it up (a retry after a timeout,
  # while the first is still running): the unique index refuses ours, and we update the run it saved
  from sqlalchemy import text
  from backend.database import db_session, side_engine
  from backend.api import outputs
  first = ingest(client).get_json()
  # the commit, batch and input exist; the run doesn't yet
  row = db_session.execute(text("SELECT batch_id, test_input_id FROM outputs WHERE id = :id"), {"id": first["id"]}).one()
  db_session.execute(text("DELETE FROM outputs WHERE id = :id"), {"id": first["id"]})
  db_session.commit()
  real = outputs.record_attempt
  def racing(*args, **kwargs):
    if not getattr(racing, 'done', False):
      racing.done = True
      with side_engine.begin() as connection:
        connection.execute(text("""
          INSERT INTO outputs (public_id, batch_id, test_input_id, platform, configurations, extra_parameters, output_type, is_pending, is_running, is_failed, created_date)
          VALUES (:public_id, :batch_id, :test_input_id, 'linux', '["base"]', '{}', '', true, true, false, now())
        """), {"public_id": CHOSEN, "batch_id": row.batch_id, "test_input_id": row.test_input_id})
    return real(*args, **kwargs)
  monkeypatch.setattr(outputs, 'record_attempt', racing)
  answer = ingest(client, public_id=CHOSEN, metrics={"loss": 2.0})
  assert answer.status_code == 200, answer.get_json()
  assert answer.get_json()["public_id"] == CHOSEN
  saved = runs()
  assert len(saved) == 1 and saved[0].public_id == CHOSEN and saved[0].metrics["loss"] == 2.0 and not saved[0].is_pending
