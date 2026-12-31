"""
What the commit page and the history page get about runs: /api/v1/commit/<id> and /api/v1/commits?with_outputs=true.
Outputs are serialized from SQL rows (models/Output.py outputs_of_batches), like Output.to_dict() does from ORM objects.
The commit page polls while runs wait: an ETag tells it when nothing changed.
"""
from .test_ingest import PROJECT, SHA, send


# what the web app reads about runs (src/api/normalize.js and the viewers)
OUTPUT_KEYS = {
  'id', 'public_id', 'output_type', 'platform', 'configurations', 'extra_parameters', 'metrics', 'is_failed', 'missed', 'is_pending',
  'is_running', 'data', 'deleted', 'created_date', 'queued_at', 'started_at', 'finished_at', 'output_dir_url',
  'test_input_id', 'test_input_public_id', 'test_input_database', 'test_input_path', 'test_input_metadata',
}


def send_runs(client, monkeypatch, tmp_path):
  import backend.storage
  monkeypatch.setattr(backend.storage, 'storage_roots', [tmp_path])
  # saved where `qa` says, or where the server expects them
  for extra in (
    {"output_directory": str(tmp_path / "outputs" / "run 1"), "metrics": {"loss": 1.0, "status": "ok"}},
    {"rel_input_path": "inputs/b.txt", "configurations": ["base", {"threshold": 2}], "is_pending": True},
    {"rel_input_path": "inputs/c.txt", "platform": "lsf", "metrics": {"loss": 3.0, "is_failed": True}},
  ):
    response = send(client, 'output', **extra)
    assert response.status_code == 200, response.get_data(as_text=True)


def orm_outputs():
  from backend.database import db_session
  from backend.models import Output
  db_session.remove()
  return {str(o.id): o.to_dict() for o in Output.query.all()}


def test_commit_outputs_are_those_of_the_orm(client, monkeypatch, tmp_path):
  send_runs(client, monkeypatch, tmp_path)
  expected = orm_outputs()
  assert len(expected) == 3 and all(set(o) == OUTPUT_KEYS for o in expected.values())

  response = client.get(f'/api/v1/commit/{SHA}?project={PROJECT}')
  assert response.status_code == 200
  outputs = response.get_json()['batches']['default']['outputs']
  assert outputs == expected
  by_path = {o['test_input_path']: o for o in outputs.values()}
  assert by_path['inputs/a.txt']['output_dir_url'].endswith('/outputs/run%201')
  assert by_path['inputs/b.txt']['configurations'] == ['base', {'threshold': 2}] and by_path['inputs/b.txt']['is_pending']
  assert by_path['inputs/c.txt']['is_failed'] and by_path['inputs/c.txt']['metrics'] == {'loss': 3.0, 'is_failed': True}

  # the latest commit on a branch
  response = client.get(f'/api/v1/commit/?project={PROJECT}&branch=master')
  assert response.status_code == 200 and response.get_json()['batches']['default']['outputs'] == expected

  # the history page
  response = client.get(f'/api/v1/commits/master?project={PROJECT}&with_outputs=true&only_ci_batches=true&from=2026-09-01T00:00:00.000Z&to=2026-10-02T00:00:00.000Z')
  assert response.status_code == 200
  commit, = response.get_json()
  assert commit['batches']['default']['outputs'] == expected
  assert commit['batches']['default']['valid_outputs'] == 1 and commit['batches']['default']['pending_outputs'] == 1

  # without outputs
  response = client.get(f'/api/v1/commit/{SHA}?project={PROJECT}&with_outputs=false')
  assert 'outputs' not in response.get_json()['batches']['default']


def test_the_runs_page_has_those_of_the_orm(client, monkeypatch, tmp_path):
  """/api/v1/runs reads rows too, with a number of queries that doesn't depend on the runs, nor on their batches"""
  from sqlalchemy import event
  from backend.database import engine, db_session
  from backend.models import Output
  send_runs(client, monkeypatch, tmp_path)
  def runs(**query):
    statements = []
    listen = lambda conn, cursor, statement, *args: statements.append(statement)  # noqa: E731
    db_session.remove()
    event.listen(engine, 'before_cursor_execute', listen)
    try:
      response = client.get('/api/v1/runs', query_string={"project": PROJECT, "since_days": 90, **query})
    finally:
      event.remove(engine, 'before_cursor_execute', listen)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json(), len(statements)
  def expected():
    db_session.remove()
    return {o.id: {**o.to_dict(), "batch": {"id": o.batch.id, "public_id": o.batch.public_id, "label": o.batch.label, "experiment": o.batch.label, "origin": o.batch.origin, "user_name": o.batch.user_name},
                   "commit": {"id": SHA, "branch": o.batch.ci_commit.branch, "message": o.batch.ci_commit.message, "committer_name": o.batch.ci_commit.committer_name,
                              "authored_datetime": o.batch.ci_commit.authored_datetime.isoformat()}} for o in Output.query.all()}
  few, queries = runs()
  assert {run["id"]: run for run in few} == expected() and len(few) == 3
  # without folders of their own, theirs depends on their batch, its commit and its project
  for i in range(4):
    assert send(client, 'output', batch_label=f'other-{i}', rel_input_path=f'inputs/{i}.txt').status_code == 200
  with engine.begin() as connection:
    connection.exec_driver_sql("UPDATE outputs SET output_dir_override = NULL")
    connection.exec_driver_sql("UPDATE batches SET batch_dir_override = NULL")
  many, more_queries = runs()
  assert {run["id"]: run for run in many} == expected() and len(many) == 7
  # the batches and the project, once each
  assert more_queries <= queries + 2
  found, _ = runs(q='inputs/b.txt')
  assert [run["test_input_path"] for run in found] == ['inputs/b.txt']


def test_commits_without_outputs_have_none(client):
  assert send(client, 'batch').status_code == 200
  response = client.get(f'/api/v1/commit/{SHA}?project={PROJECT}')
  assert response.get_json()['batches']['default']['outputs'] == {}
  response = client.get(f'/api/v1/commits?project={PROJECT}&with_outputs=true&from=2026-09-01T00:00:00.000Z&to=2026-10-02T00:00:00.000Z')
  assert response.get_json()[0]['batches']['default']['outputs'] == {}


def test_commit_etag(client, monkeypatch, tmp_path):
  send_runs(client, monkeypatch, tmp_path)
  url = f'/api/v1/commit/{SHA}?project={PROJECT}'
  first = client.get(url)
  etag = first.headers['ETag']
  assert etag.startswith('W/"') and first.headers['Cache-Control'] == 'private, no-cache'
  # nothing changed: no body
  again = client.get(url, headers={'If-None-Match': etag})
  assert again.status_code == 304 and again.data == b'' and again.headers['ETag'] == etag
  # nginx may send a strong ETag back, without W/
  assert client.get(url, headers={'If-None-Match': etag[2:]}).status_code == 304
  assert client.get(url, headers={'If-None-Match': 'W/"other"'}).status_code == 200
  # a run ended
  response = send(client, 'output', rel_input_path="inputs/b.txt", configurations=["base", {"threshold": 2}], metrics={"loss": 2.0})
  assert response.status_code == 200
  changed = client.get(url, headers={'If-None-Match': etag})
  assert changed.status_code == 200 and changed.headers['ETag'] != etag
  assert changed.get_json()['batches']['default']['pending_outputs'] == 0
