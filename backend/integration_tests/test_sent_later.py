"""
Runs `qa sync` sends after they ended (POST /api/v1/output/ with `sent_later`, qaboard/unsent.py): they don't replace
an attempt of the same run that started since (backend/attempts.py newer_attempt).
"""
import datetime

import pytest

from .test_access import ingest
from .test_client_public_ids import CHOSEN, runs


def ago(**delta):
  return (datetime.datetime.now(datetime.UTC) - datetime.timedelta(**delta)).isoformat()


def later(started, ended, **known):
  """What `qa sync` says of a run that started and ended that many hours ago"""
  return {"started_at": ago(hours=started), "ended_at": ago(hours=ended), **known}


def saved():
  run, = runs()
  return run


def test_a_newer_attempt_is_left_alone(client):
  newer = ingest(client, is_pending=True, is_running=True).get_json()
  # while it runs, and once it ended
  for status in ({}, {"is_pending": False, "metrics": {"loss": 1.0}}):
    if status:
      ingest(client, **status)
    # how the older one ended, and, for runs that send their files, that it exists
    for sent in ({"metrics": {"loss": 9.0}}, {"is_pending": True, "is_running": True}):
      refused = ingest(client, sent_later=later(5, 4), **sent)
      assert (refused.status_code, refused.get_json()["reason"]) == (409, "newer_attempt")
      assert "newer attempt" in refused.get_json()["error"]
  run = saved()
  assert (run.id, run.is_pending, run.metrics["loss"]) == (newer["id"], False, 1.0)
  assert "previous_attempts" not in run.data and "sent_later" not in run.data


def test_an_attempt_that_started_while_it_ran_is_newer(client):
  # e.g. a training on a machine without network, started again elsewhere before it ended
  ingest(client, is_pending=True, is_running=True)
  assert ingest(client, sent_later={"started_at": ago(hours=5), "ended_at": ago(hours=-1)}).status_code == 409


def test_a_queued_attempt_is_newer(client):
  ingest(client, is_pending=True)
  assert ingest(client, sent_later=later(5, 4)).status_code == 409


def test_older_attempts_are_replaced(client):
  ingest(client, is_pending=True, is_running=True)
  ingest(client, metrics={"loss": 9.0})
  sent = {"started_at": ago(seconds=-5), "ended_at": ago(seconds=-60)}
  assert ingest(client, sent_later=sent, metrics={"loss": 1.0}).status_code == 200
  assert saved().metrics["loss"] == 1.0


def test_runs_sent_later_are_compared_by_when_they_really_ran(client):
  # both sent today, the older one first, then the newer; then the older again
  older, newer = later(9, 8), later(5, 4)
  assert ingest(client, sent_later=older, metrics={"loss": 3.0}).status_code == 200
  assert ingest(client, sent_later=newer, metrics={"loss": 2.0}).status_code == 200
  assert ingest(client, sent_later=older, metrics={"loss": 3.0}).status_code == 409
  assert saved().metrics["loss"] == 2.0
  # a new attempt forgets it: its start is the one we saw
  ingest(client, is_pending=True, is_running=True)
  assert "sent_later" not in saved().data
  assert ingest(client, sent_later=newer).status_code == 409


def test_a_run_is_sent_in_several_requests_and_again(client):
  sent = later(5, 4)
  for _ in range(2):  # the second time: some of its files were missing
    assert ingest(client, sent_later=sent, is_pending=True, is_running=True).status_code == 200
    assert ingest(client, sent_later=sent, metrics={"loss": 1.0}).status_code == 200
  # an attempt that starts between the two requests wins
  assert ingest(client, sent_later=sent, is_pending=True, is_running=True).status_code == 200
  ingest(client, is_pending=True, is_running=True)
  assert ingest(client, sent_later=sent).status_code == 409


def test_a_run_we_knew_isnt_newer_than_itself(client):
  # we saw it start, not end. Its machine's clock is late: by it, the run ended before we saw it start
  started = ingest(client, is_pending=True, is_running=True).get_json()
  sent = later(2, 1, known_started_at=started["started_at"])
  assert ingest(client, sent_later=sent, metrics={"loss": 1.0}).status_code == 200
  # started again after that
  again = ingest(client, is_pending=True, is_running=True).get_json()
  assert again["started_at"] > started["started_at"]
  assert ingest(client, sent_later=sent).status_code == 409


def test_a_run_that_missed_our_answer_isnt_newer_than_itself(client):
  # it doesn't know that we know it, but it chose its public id. We heard of it a bit after it started
  assert ingest(client, public_id=CHOSEN, is_pending=True, is_running=True).status_code == 200
  sent = {"started_at": ago(minutes=1), "ended_at": ago(minutes=-5)}
  assert ingest(client, public_id=CHOSEN, sent_later=sent).status_code == 200


def silent(run_id):
  """The server gave up on the run: it didn't report for too long (backend/heartbeats.py)"""
  from backend.database import db_session
  from backend.models import Output
  output = Output.query.filter(Output.id == run_id).one()
  output.set_status(False, False)
  output.is_failed, output.data = True, {**output.data, "failed_reason": "silent"}
  db_session.commit()


@pytest.mark.parametrize("knows", [True, False])
def test_a_run_that_went_silent_isnt_an_attempt_of_its_own(client, knows):
  # we saw it start, then failed it. `qa sync` says that it runs, to send its files, then how it ended
  started = ingest(client, public_id=CHOSEN, is_pending=True, is_running=True).get_json()
  silent(started["id"])
  sent = {"started_at": ago(minutes=1), "ended_at": ago(minutes=-5), **({"known_started_at": started["started_at"]} if knows else {})}
  for status in ({"is_pending": True, "is_running": True}, {"metrics": {"loss": 1.0}}):
    assert ingest(client, public_id=CHOSEN, sent_later=sent, **status).status_code == 200
  run = saved()
  assert (run.is_pending, run.is_failed, run.metrics["loss"]) == (False, False, 1.0)
  assert "previous_attempts" not in run.data


def test_a_run_that_replaces_an_older_attempt_keeps_its_trace(client):
  ingest(client, metrics={"loss": 9.0})
  sent = {"started_at": ago(seconds=-5), "ended_at": ago(seconds=-60)}
  for status in ({"is_pending": True, "is_running": True}, {"metrics": {"loss": 1.0}}):
    assert ingest(client, sent_later=sent, **status).status_code == 200
  previous, = saved().data["previous_attempts"]
  assert previous["metrics"] == {"loss": 9.0}


def test_a_run_from_before_public_ids_isnt_the_attempt_that_brings_one(client):
  # it takes the id of the one `qa sync` sends: that doesn't make them the same attempt
  from backend.database import db_session
  from backend.models import Output
  ingest(client, metrics={"loss": 9.0})
  Output.query.update({"public_id": None})
  db_session.commit()
  sent = {"started_at": ago(seconds=-5), "ended_at": ago(seconds=-60)}
  assert ingest(client, public_id=CHOSEN, sent_later=sent, is_pending=True, is_running=True).status_code == 200
  run = saved()
  assert run.public_id == CHOSEN
  assert [attempt["metrics"] for attempt in run.data["previous_attempts"]] == [{"loss": 9.0}]


@pytest.mark.parametrize("sent", [None, "yesterday", {}, {"started_at": "yesterday"}, {"started_at": 12}, {"started_at": "0001-01-01T00:00:00+14:00"}])
def test_dates_we_cant_read_are_ignored(client, sent):
  ingest(client)
  assert ingest(client, sent_later=sent, metrics={"loss": 1.0}).status_code == 200
  assert saved().metrics["loss"] == 1.0 and "sent_later" not in saved().data
