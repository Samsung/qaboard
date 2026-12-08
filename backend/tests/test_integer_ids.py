"""api.hide_integer_ids: what scrub() replaces in answers (backend/integer_ids.py). End to end: integration_tests/test_integer_ids.py"""
from types import SimpleNamespace

import pytest

from backend import integer_ids
from backend.integer_ids import scrub, outdated_client


class Session:
  """What the database answers: {table: {id: public_id}}"""
  def __init__(self, tables):
    self.tables = tables
    self.queries = []


def fake_public_ids(session, table, ids):
  session.queries.append(table)
  return {i: session.tables[table][i] for i in ids if session.tables.get(table, {}).get(i)}


@pytest.fixture(autouse=True)
def lookups(monkeypatch):
  monkeypatch.setattr(integer_ids, '_public_ids', fake_public_ids)


def test_ids_become_the_public_ids_next_to_them():
  run = {"id": 12, "public_id": "aaaaaaaaaaaaaaaa", "batch_id": 3, "batch_public_id": "bbbbbbbbbbbbbbbb", "label": 4}
  assert scrub(run, Session({})) == {"id": "aaaaaaaaaaaaaaaa", "public_id": "aaaaaaaaaaaaaaaa", "batch_id": "bbbbbbbbbbbbbbbb",
                                     "batch_public_id": "bbbbbbbbbbbbbbbb", "label": 4}
  # rows without a public id (before the job), targets that aren't rows: kept
  assert scrub({"id": 12, "public_id": None}, Session({})) == {"id": 12, "public_id": None}
  event = {"target_type": "project", "target_id": "group/secret", "target_public_id": None}
  assert scrub(dict(event), Session({})) == event
  assert scrub({"target_id": "7", "target_public_id": "cccccccccccccccccc"}, Session({}))["target_id"] == "cccccccccccccccccc"


def test_foreign_keys_are_looked_up_once_per_table():
  session = Session({'batches': {3: 'bbbbbbbbbbbbbbbb', 4: 'dddddddddddddddd'}, 'users': {9: 'uuuuuuuuuuuuuuuu'}})
  events = [{"meta": {"batch_id": 3, "owner_id": 9}}, {"meta": {"batch_ids": [3, 4, 5], "batch_id": "lsf-12"}}]
  assert scrub(events, session) == [{"meta": {"batch_id": 'bbbbbbbbbbbbbbbb', "owner_id": 'uuuuuuuuuuuuuuuu'}},
                                    # unknown ids stay; strings are someone else's ids
                                    {"meta": {"batch_ids": ['bbbbbbbbbbbbbbbb', 'dddddddddddddddd', 5], "batch_id": "lsf-12"}}]
  assert sorted(session.queries) == ['batches', 'users']


def test_dicts_keyed_by_ids():
  outputs = {"12": {"id": 12, "public_id": "aaaaaaaaaaaaaaaa"}, "13": {"id": 13, "public_id": "eeeeeeeeeeeeeeee"}}
  assert scrub({"outputs": outputs}, Session({})) == {"outputs": {
    "aaaaaaaaaaaaaaaa": {"id": "aaaaaaaaaaaaaaaa", "public_id": "aaaaaaaaaaaaaaaa"},
    "eeeeeeeeeeeeeeee": {"id": "eeeeeeeeeeeeeeee", "public_id": "eeeeeeeeeeeeeeee"},
  }}
  # keyed by something else, or rows without public ids: as they are
  for value in ({"12": {"id": 13, "public_id": "a" * 16}}, {"12": {"id": 12, "public_id": None}}, {"12": 4}):
    assert scrub({"x": dict(value)}, Session({})) == {"x": value}


def test_what_clients_sent_is_kept():
  run = {"id": 1, "public_id": "aaaaaaaaaaaaaaaa", "metrics": {"user_id": 3, "id": 4, "public_id": "x"},
         "params": {"batch_id": 3}, "configurations": [{"user_id": 2}]}
  scrubbed = scrub(run, Session({'users': {3: 'u' * 16}, 'batches': {3: 'b' * 16}}))
  assert scrubbed["metrics"] == {"user_id": 3, "id": 4, "public_id": "x"} and scrubbed["params"] == {"batch_id": 3}
  assert scrubbed["configurations"] == [{"user_id": 2}]


def test_commits_ids_are_dropped():
  assert scrub({"ci_commit_id": 3, "hexsha": "c" * 40}, Session({})) == {"hexsha": "c" * 40}


def test_older_qa():
  request = lambda **headers: SimpleNamespace(headers=headers)  # noqa: E731
  assert outdated_client(request(**{'User-Agent': 'qaboard/1.1.2'}))
  assert not outdated_client(request(**{'User-Agent': 'qaboard/1.3.0', integer_ids.CLIENT_HEADER: 'public'}))
  # browsers, scripts: they read what they get
  assert not outdated_client(request(**{'User-Agent': 'Mozilla/5.0'}))
  assert not outdated_client(request())
