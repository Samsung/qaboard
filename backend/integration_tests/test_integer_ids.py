"""
api.hide_integer_ids (backend/integer_ids.py): no answer names a row that has a public id by its integer id.

The rows of every table with public ids get ids from their own range (1010000001, 1020000001...), told apart from
any other number in an answer: the walk calls every GET route of the API with what the seed created, and fails on
any of those ids in a body (JSON, CSV, text) or a header. Requests still take integer ids.
"""
import re
import json
from types import SimpleNamespace

import pytest

from .test_access import ingest, team, PROJECT, SHA  # noqa: F401 (fixture)
from .test_jobs import run_jobs, start

BASE = 1_000_000_000
STEP = 10_000_000
# commits are named by their sha, or `project@sha` where pages named them by their id (backend/public_ids.py)
NAMED_OTHERWISE = ('ci_commits',)
DIGITS = re.compile(r'(?<![0-9])[0-9]{10}(?![0-9])')


@pytest.fixture
def distinct_ids(app):
  """Each table's ids from its own range: integers in answers tell which table they're the id of"""
  from sqlalchemy import text
  from backend.database import db_session
  from backend.public_ids import TABLES
  for index, table in enumerate((*TABLES, *NAMED_OTHERWISE)):
    db_session.execute(text(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), {BASE + (index + 1) * STEP}, false)"))
  db_session.commit()
  yield
  # empty_tables (conftest.py) only restarts the sequences that gave ids: the next tests would start from here in the other tables
  db_session.remove()
  for table in (*TABLES, *NAMED_OTHERWISE):
    db_session.execute(text(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), 1, false)"))
  db_session.commit()


@pytest.fixture
def hidden(monkeypatch):
  monkeypatch.setenv('QABOARD_HIDE_INTEGER_IDS', '1')


def known_ids() -> dict:
  """{integer id: table} of every row of the tables with public ids"""
  from sqlalchemy import text
  from backend.database import db_session
  from backend.public_ids import TABLES
  db_session.remove()
  return {id: table for table in (*TABLES, *NAMED_OTHERWISE) for (id,) in db_session.execute(text(f'SELECT id FROM "{table}"'))}


def leaks(response, ids: dict, sent=()) -> list:
  """The integer ids of rows with public ids in a response: its body, its headers and the session it sets"""
  found = []
  texts = [('body', response.get_data().decode('latin-1'))]
  texts += [(f'header {k}', v) for k, v in response.headers.items() if k.lower() not in ('date', 'set-cookie')]
  for where, value in texts:
    for match in DIGITS.findall(value):
      if int(match) in ids and match not in sent:
        found.append(f"{where}: {ids[int(match)]} {match} in …{value[max(0, value.find(match) - 80):value.find(match) + 30]}…")
  return found


def seed(team, logged_in):
  """Rows in most of the tables with public ids, by their endpoints. Returns the public ids routes are called with."""
  from backend.models import User, Batch, Output
  root, alice, bob, dave = team['root'], team['alice'], team['bob'], team['dave']
  run = SimpleNamespace(public_id=Output.query.first().public_id)
  refs = {'output_id': run.public_id, 'batch_id': Batch.query.first().public_id}
  milestone = bob.post('/api/v1/milestones', json={"project": PROJECT, "label": "v1", "commit": SHA, "shared": True})
  assert milestone.status_code == 201, milestone.get_json()
  refs['milestone_id'] = milestone.get_json()['public_id']
  inputs = bob.get('/api/v1/inputs', query_string={"project": PROJECT, "live": "0"}).get_json()["inputs"]
  refs['input_id'] = inputs[0]['public_id']
  collection = bob.post('/api/v1/collections', json={"project": PROJECT, "name": "night", "inputs": [inputs[0]['public_id']], "shared": True})
  assert collection.status_code == 201, collection.get_json()
  refs['collection_id'] = collection.get_json()['public_id']
  token = alice.post('/api/v1/user/tokens', json={"name": "ci", "scopes": ["read"]}).get_json()
  refs['token_id'] = token['public_id']
  group = root.post('/api/v1/admin/groups', json={"name": "camera-team"}).get_json()
  group = group.get("group", group)
  refs['group_id'] = group['public_id']
  dave_user = SimpleNamespace(public_id=User.query.filter(User.user_name == 'dave').one().public_id)
  refs['user_id'] = refs['account_id'] = dave_user.public_id
  assert root.post(f'/api/v1/admin/groups/{group["public_id"]}/members', json={"user_id": dave_user.public_id}).status_code in (200, 201)
  grant = alice.post('/api/v1/project/access/grants', json={"project": PROJECT, "subject": {"type": "group", "id": group["public_id"]}, "role": "viewer"})
  assert grant.status_code == 201, grant.get_json()
  refs['grant_id'] = grant.get_json().get('public_id') or grant.get_json().get('grant', {}).get('public_id')
  erin = logged_in('erin')
  assert erin.post('/api/v1/project/access/requests', json={"project": PROJECT, "role": "viewer"}).status_code == 201
  refs['request_id'] = alice.get(f'/api/v1/project/access?project={PROJECT}').get_json()["requests"][0]["public_id"]
  # a run that failed and was redone, renamed batches, a milestone changed: audit events with ids in their meta
  assert bob.put(f'/api/v1/output/{run.public_id}', json={"is_failed": True}).status_code == 200
  assert bob.post('/api/v1/batch/rename/', json={"id": refs['batch_id'], "label": "renamed"}).status_code == 200
  refs['job_id'] = start(root, kind='public_ids', page=2)['public_id']
  run_jobs()
  return SimpleNamespace(**refs)


def url_for(url: str, rule: str, refs) -> str:
  """The route's URL with the seed's public ids for its <ref:...>, the project and commit for the others"""
  def value(match):
    converter, name = match.group(1), match.group(2)
    if converter == 'ref':
      return getattr(refs, name, 'abcdefghijklmnop') or 'abcdefghijklmnop'
    if name in ('commit_id', 'hexsha'):
      return SHA
    if name == 'project_id':
      return PROJECT
    if converter == 'path':
      return 'a/b'
    return '1' if converter == 'int' else 'x'
  return re.sub(r'<(?:([^:<>]+):)?([^<>]+)>', value, rule)


# Routes the walk calls with more arguments
EXTRA = (
  f'/api/v1/commits?project={PROJECT}&with_outputs=true&only_ci_batches=false',
  f'/api/v1/commits/master?project={PROJECT}&with_outputs=true',
  f'/api/v1/commit/{SHA}?project={PROJECT}&batch=renamed&with_outputs=true',
  f'/api/v1/commit/?project={PROJECT}&commit={SHA}&with_outputs=true',
  f'/api/v1/commit/{SHA}/compare?project={PROJECT}&batch=renamed&reference={SHA}',
  f'/api/v1/batches?project={PROJECT}&scope=all',
  f'/api/v1/batches?projects={PROJECT}&scope=all&status=failed',
  '/api/v1/activity/items?group=commit&window=7d', '/api/v1/activity/items?group=batch&window=7d',
  '/api/v1/activity/overview?window=7d', '/api/v1/activity/runs?window=7d',
  '/api/v1/storage/items?group=commit', '/api/v1/storage/items?group=branch',
  '/api/v1/admin/audit?format=jsonl', '/api/v1/admin/audit?limit=500',
  f'/api/v1/runs?project={PROJECT}&origin=webapp,local,ci&since_days=90',
  f'/api/v1/experiments?project={PROJECT}&origin=webapp,local,ci&since_days=90',
)


def test_answers_name_rows_by_their_public_id_only(app, distinct_ids, team, logged_in, hidden):
  from flask import request_finished
  answers = []
  def record(sender, response, **extra):
    from flask import request
    answers.append((f"{request.method} {request.full_path}", response))
  request_finished.connect(record, app)
  try:
    refs = seed(team, logged_in)
  finally:
    request_finished.disconnect(record, app)
  ids = known_ids()
  # what the seed's requests answered (POST, PUT...)
  found = [f"{call}: {leak}" for call, response in answers for leak in leaks(response, ids)]
  assert len({table for table in ids.values()}) >= 12, ids
  rules = {}
  for rule in app.url_map.iter_rules():
    if rule.rule.startswith('/api/') and 'GET' in rule.methods:
      rules.setdefault(rule.rule, rule)
  called = 0
  for user in ('root', 'alice'):
    urls = [f"{url}{'&' if '?' in url else '?'}{query}" for url in (url_for(rule, rule, refs) for rule in sorted(rules))
            for query in (f'project={PROJECT}', f'project={PROJECT}&batch=renamed&format=csv')]
    for url in (*urls, *EXTRA):
      response = team[user].get(url)
      called += 1
      found += [f"{user} GET {url}: {leak}" for leak in leaks(response, ids)]
  assert called > 300
  assert not found, "\n".join(sorted(set(found)))


def test_requests_take_integer_ids_too(distinct_ids, team, hidden):
  from backend.models import Batch, Output
  run, batch = Output.query.first(), Batch.query.first()
  for ref in (run.id, run.public_id):
    answer = team['bob'].get(f'/api/v1/output/{ref}')
    assert answer.status_code == 200, answer.get_json()
    assert answer.get_json()["id"] == answer.get_json()["public_id"] == run.public_id
  response = team['bob'].post('/api/v1/batch/rename/', json={"id": batch.id, "label": "renamed"})
  assert response.status_code == 200, response.get_json()


def test_off_by_default(distinct_ids, team):
  from backend.models import Output
  run = Output.query.first()
  answer = team['bob'].get(f'/api/v1/output/{run.public_id}').get_json()
  assert answer["id"] == run.id and answer["public_id"] == run.public_id


def test_older_qa_are_told_to_upgrade(team, hidden, make_client):
  from backend.models import Output
  run = Output.query.first()
  bob = team['bob']
  older = bob.get(f'/api/v1/output/{run.public_id}', headers={'User-Agent': 'qaboard/1.1.2'})
  assert older.status_code == 409 and older.get_json()["reason"] == "client_outdated"
  assert 'pip install -U qaboard' in older.headers['X-QABoard-Warning']
  newer = bob.get(f'/api/v1/output/{run.public_id}', headers={'User-Agent': 'qaboard/1.3.0', 'X-QABoard-Ids': 'public'})
  assert newer.status_code == 200
  # results too: older versions would lose the files of runs from code (they wait for an integer id)
  refused = ingest(make_client(), headers={'User-Agent': 'qaboard/1.1.2'})
  assert refused.status_code == 409 and refused.get_json()["reason"] == "client_outdated"


def test_older_qa_without_the_setting(team):
  from backend.models import Output
  run = Output.query.first()
  answer = team['bob'].get(f'/api/v1/output/{run.public_id}', headers={'User-Agent': 'qaboard/1.1.2'})
  assert answer.status_code == 200 and answer.get_json()["id"] == run.id


def test_the_setting_waits_for_the_backfill(team, logged_in, monkeypatch):
  from sqlalchemy import text
  from backend.database import db_session
  root = team['root']
  db_session.execute(text("UPDATE batches SET public_id = NULL"))
  db_session.commit()
  refused = root.post('/api/v1/admin/settings', json={"api.hide_integer_ids": True})
  assert refused.status_code == 400, refused.get_json()
  assert 'public_ids' in json.dumps(refused.get_json())
  # set in the environment anyway: those rows keep their integer id, the overview says to start the job
  monkeypatch.setenv('QABOARD_HIDE_INTEGER_IDS', '1')
  checklist = root.get('/api/v1/admin/overview').get_json()["checklist"]
  assert any(item["id"] == "integer_ids" and not item["ok"] for item in checklist)
  from backend.models import Output
  run = Output.query.first()
  answer = root.get(f'/api/v1/output/{run.public_id}').get_json()
  assert answer["id"] == answer["public_id"] == run.public_id and answer["batch_id"] == run.batch_id
  start(root, kind='public_ids', page=100)
  run_jobs()
  monkeypatch.delenv('QABOARD_HIDE_INTEGER_IDS')
  allowed = root.post('/api/v1/admin/settings', json={"api.hide_integer_ids": True})
  assert allowed.status_code == 200, allowed.get_json()
