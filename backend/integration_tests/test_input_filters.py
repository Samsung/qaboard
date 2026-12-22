"""
`only` and `exclude` on GET /api/v1/inputs (input_collections.match_sql): PostgreSQL finds the inputs that
qaboard.iterators.match finds, the filters of batch files. One engine for scripts (qaboard.inputs.find) and batches.
"""
import json

import pytest

PROJECT = 'group/repo'
INPUTS = [
  ('day/a.raw', {"iso": 100, "sensor": "imx-a", "location": "outdoor", "hdr": False, "wb": {"r": 2.1, "mode": "auto"}}),
  ('night/b.raw', {"iso": 800, "sensor": "imx-a", "location": "Indoor", "hdr": True, "wb": {"r": 1.9, "mode": "manual"}}),
  ('night/c.raw', {"iso": 3200, "sensor": "imx-b", "location": "outdoor", "gain": 1.5, "wb": {}}),
  ('night/d[1].raw', {"iso": "800", "sensor": "IMX-B", "note": "a+b (c)", "location": None}),
  ('night/e.raw', {}),
  ('night/f.raw', None),
  ('text/a.raw', {"iso": " 1e3\n", "gain": "-.5", "wb": {"r": "2."}}),
  ('text/b.raw', {"iso": "1,000", "gain": "0x10", "wb": {"r": "nan"}}),
  ('text/c.raw', {"iso": "", "gain": "Infinity", "wb": {"r": ["2"]}}),
  ('text/d.raw', {"iso": "1_000", "gain": "+1.5", "wb": {"r": "1e9999"}}),
  ('text/e.raw', {"iso": "٨٠٠", "gain": "1e400", "wb": {"r": "2 1"}}),
]
# every form batch files take, and what could go wrong in SQL: text among numbers, missing keys, nulls, regex characters
FILTERS = [
  {"iso": ">=800"}, {"iso": ">800"}, {"iso": "<800"}, {"iso": "<=800"}, {"iso": "==800"}, {"iso": "=100"}, {"gain": ">1"},
  {"iso": ">= 1000"}, {"iso": "==1000"}, {"gain": "<0"}, {"gain": "=1.5"}, {"gain": ">1000"}, {"wb": {"r": "=2"}}, {"rel_input_path": ">0"},
  {"iso": 800}, {"iso": 800.0}, {"hdr": True}, {"hdr": False}, {"gain": 1.5}, {"hdr": ">=1"}, {"hdr": "==1"}, {"hdr": "<1"},
  {"sensor": "imx-a"}, {"sensor": "IMX-*"}, {"sensor": "imx-?"}, {"sensor": ["imx-a", "imx-x"]}, {"sensor": []},
  {"sensor": "imx-[ab]"}, {"sensor": "imx-[!a]"}, {"note": "a+b (c)"}, {"note": "*(c)"}, {"note": "a.b*"},
  {"location": "in*"}, {"location": "*"}, {"missing": "*"}, {"missing": ""}, {"missing": "?*"},
  {"iso": "8*"}, {"iso": ["<200", ">=3200"]}, {"iso": ">=800", "sensor": "imx-a"},
  {"rel_input_path": "night/*"}, {"rel_input_path": "night/d[[]1].raw"}, {"input_path": "/mnt/data/day/*"}, {"input_path": "*.RAW"},
  {"wb": {"mode": "auto"}}, {"wb": {"r": ">=2"}}, {"wb": {"mode": ["auto", "manual"], "r": "<2"}},
]


@pytest.fixture
def inputs(app):
  from sqlalchemy import text
  from backend.database import db_session
  db_session.execute(text("INSERT INTO projects (id, data) VALUES (:id, '{}')"), {"id": PROJECT})
  ids = {}
  for path, metadata in INPUTS:
    data = {} if metadata is None else {"metadata": metadata}
    ids[path] = db_session.execute(text("INSERT INTO test_inputs (database, path, data) VALUES ('/mnt/data', :path, :data) RETURNING id"),
                                   {"path": path, "data": json.dumps(data)}).scalar()
    db_session.execute(text("INSERT INTO input_projects (test_input_id, project_id, first_run_at, last_run_at, runs) VALUES (:id, :project, now(), now(), 0)"),
                       {"id": ids[path], "project": PROJECT})
  db_session.commit()
  return ids


def python_matches(only=None, exclude=None):
  """What batches would keep: qaboard.iterators.match on the metadata, with the input's paths"""
  from qaboard.iterators import match
  kept = []
  for path, metadata in INPUTS:
    searched = {**(metadata or {}), "input_path": f"/mnt/data/{path}", "rel_input_path": path}
    if only and not match(searched, only): continue
    if exclude and match(searched, exclude): continue
    kept.append(path)
  return kept


def sql_matches(inputs, only=None, exclude=None):
  from backend import input_catalog as catalog
  filters = catalog.InputFilters(live=False, only=only, exclude=exclude)
  found = catalog.list_input_ids([PROJECT], filters, sort='path')
  paths = {id: path for path, id in inputs.items()}
  return [paths[id] for id in found['ids']]


def test_sql_matches_like_batches(inputs):
  # one test: every test empties the database
  different = []
  for wanted in FILTERS:
    for kind in ('only', 'exclude'):
      sql, python = sql_matches(inputs, **{kind: wanted}), python_matches(**{kind: wanted})
      if sql != python:
        different.append(f"{kind}={json.dumps(wanted)}: SQL {sql}, batches {python}")
  assert not different, '\n'.join(different)


def test_comparisons_read_numbers_written_as_text(inputs):
  assert sql_matches(inputs, only={"iso": ">=800"}) == ['night/b.raw', 'night/c.raw', 'night/d[1].raw', 'text/a.raw']
  # the other filters don't: "800" isn't 800
  assert sql_matches(inputs, only={"iso": 800}) == ['night/b.raw']


def test_only_minus_exclude(inputs):
  only, exclude = {"rel_input_path": "night/*"}, {"location": "outdoor"}
  assert sql_matches(inputs, only=only, exclude=exclude) == python_matches(only=only, exclude=exclude) == ['night/b.raw', 'night/d[1].raw', 'night/e.raw', 'night/f.raw']


def test_the_api(inputs, client):
  def get(**params):
    return client.get('/api/v1/inputs', query_string={"project": PROJECT, "live": "0", "sort": "path", **params})
  response = get(only=json.dumps({"iso": ">=800"}), exclude=json.dumps({"sensor": "imx-b"}))
  assert [i['path'] for i in response.get_json()['inputs']] == ['night/b.raw', 'text/a.raw']
  assert response.get_json()['matched'] == ['only', 'exclude']
  assert get().get_json()['matched'] == []
  # with the page's own filters, and its facets
  response = get(only=json.dumps({"iso": ">=800"}), meta=json.dumps({"sensor": ["imx-b"]}))
  body = response.get_json()
  assert [i['path'] for i in body['inputs']] == ['night/c.raw']
  assert {f['key'] for f in body['metadata']} >= {'iso', 'sensor'}
  for bad in ('[1]', '{"iso": "<abc"}', 'not json', json.dumps({"a": {"b": {"c": {"d": {"e": 1}}}}})):
    response = get(only=bad)
    assert response.status_code == 400, bad
    assert 'only' in response.get_json()['error']
