"""
The Inputs page's live filter (input_catalog.LIVE): inputs whose runs in the project were all deleted are hidden. It is
kept in input_projects.hidden_runs: runs deleted, restored or removed through the ORM have it refreshed after their
commit, a new run shows its input at once.
"""
from .test_ingest import send, PROJECT


def listed(client, **params):
  answer = client.get('/api/v1/inputs', query_string={"project": PROJECT, "sort": "path", **params})
  assert answer.status_code == 200, answer.get_json()
  return [i['path'] for i in answer.get_json()['inputs']]


def facets_total(client):
  return client.get('/api/v1/inputs', query_string={"project": PROJECT, "facets": "folders", "limit": 1}).get_json()['total']


def run_on(client, path, **extra):
  response = send(client, 'output', rel_input_path=path, **extra)
  assert response.status_code == 200, response.get_json()


def runs_of(path):
  from backend.database import db_session
  from backend.models import Output, TestInput
  db_session.remove()
  return Output.query.join(TestInput).filter(TestInput.path == path).order_by(Output.id).all()


def test_deleted_runs_hide_their_inputs(client, logged_in):
  from backend.database import db_session
  from backend.models import Output
  run_on(client, 'inputs/a.txt')
  run_on(client, 'inputs/b.txt')
  alice = logged_in('alice')
  assert listed(alice) == ['inputs/a.txt', 'inputs/b.txt']
  assert facets_total(alice) == 2

  # deleted: hidden at once (the request above refreshed the live filter)
  for output in runs_of('inputs/b.txt'):
    output.deleted = True
  db_session.commit()
  assert listed(alice) == ['inputs/a.txt']
  assert facets_total(alice) == 1
  assert listed(alice, live=0) == ['inputs/a.txt', 'inputs/b.txt']

  # restored
  for output in runs_of('inputs/b.txt'):
    output.deleted = False
  db_session.commit()
  assert listed(alice) == ['inputs/a.txt', 'inputs/b.txt']

  # removed with a bulk DELETE (jobs/hard_delete.py)
  ids = [o.id for o in runs_of('inputs/b.txt')]
  Output.query.filter(Output.id.in_(ids)).delete(synchronize_session=False)
  db_session.commit()
  assert listed(alice) == ['inputs/a.txt']

  # a new run shows it again
  run_on(client, 'inputs/b.txt', configurations=["other"])
  assert listed(alice) == ['inputs/a.txt', 'inputs/b.txt']


def test_a_rollback_keeps_the_list(client, logged_in, monkeypatch):
  from backend.database import db_session
  from backend.inputs import catalog as input_catalog
  run_on(client, 'inputs/a.txt')
  alice = logged_in('alice')
  assert listed(alice) == ['inputs/a.txt']
  # what this session changes, not the shared generation: the other test workers change it in the same Redis
  changes = []
  monkeypatch.setattr(input_catalog, 'live_changed', lambda restored=True: changes.append(restored))
  for output in runs_of('inputs/a.txt'):
    output.deleted = True
  db_session.flush()
  assert db_session.info.get(input_catalog.LIVE_CHANGED) == 'deleted'
  db_session.rollback()
  assert input_catalog.LIVE_CHANGED not in db_session.info
  # nothing left to count at the session's next commit
  db_session.commit()
  assert changes == []
  assert listed(alice) == ['inputs/a.txt']


def test_a_run_on_the_database_itself(client):
  """`qa run --input .`: its folder is named like `qa` does, it isn't its configuration's, that has the runs on the other inputs"""
  from pathlib import Path
  from qaboard.conventions import output_dirs_for_input_part
  run_on(client, '.')
  run, = runs_of('.')
  assert Path(run.output_folder).name == '_database' == str(output_dirs_for_input_part(Path('.'), Path('/data'), {}))
  assert '.' in listed(client)
