"""
Inputs whose files were deleted (backend/input_files.py): "Check files" marks them, the Inputs page hides them, and
they come back when their file does (a thumbnail, a check) or when a run records them. Unmounted folders aren't marked.
"""
import os
from pathlib import Path

import pytest

from .test_ingest import output_payload, PROJECT


STORAGE = Path(os.environ.get('QABOARD_STORAGE_ROOTS', '/tmp').split(':')[0])


@pytest.fixture
def data():
  """A database in the storage, with night/1.raw and night/2.raw, and an empty mount point `usb`"""
  database = STORAGE / 'captures'
  (database / 'night').mkdir(parents=True, exist_ok=True)
  for name in ('1.raw', '2.raw'):
    (database / 'night' / name).write_bytes(b'raw')
  (database / 'usb').mkdir(exist_ok=True)
  yield database
  import shutil
  shutil.rmtree(database, ignore_errors=True)


@pytest.fixture
def inputs(app, data):
  from sqlalchemy import text
  from backend.database import db_session
  db_session.execute(text("INSERT INTO projects (id, data) VALUES (:id, '{}')"), {"id": PROJECT})
  ids = {}
  for path in ('night/1.raw', 'night/2.raw', 'night/3.raw', 'usb/1.raw'):
    ids[path] = db_session.execute(text("INSERT INTO test_inputs (database, path, data) VALUES (:database, :path, '{}') RETURNING id"),
                                   {"database": str(data), "path": path}).scalar()
    db_session.execute(text("INSERT INTO input_projects (test_input_id, project_id, first_run_at, last_run_at, runs) VALUES (:id, :project, now(), now(), 0)"),
                       {"id": ids[path], "project": PROJECT})
  db_session.commit()
  return ids


def listed(client, **params):
  answer = client.get('/api/v1/inputs', query_string={"project": PROJECT, "sort": "path", **params}).get_json()
  return [i['path'] for i in answer['inputs']], answer['missing']


def check(client, **params):
  response = client.post('/api/v1/inputs/check-files', query_string={"project": PROJECT, **params}, json={})
  assert response.status_code == 200, response.get_json()
  return response.get_json()


def test_deleted_files_are_hidden_until_they_are_back(inputs, data, logged_in):
  alice = logged_in('alice')
  assert listed(alice) == (['night/1.raw', 'night/2.raw', 'night/3.raw', 'usb/1.raw'], 0)
  answer = check(alice)
  assert (answer['checked'], answer['found'], answer['missing'], answer['unknown'], answer['marked'], answer['done']) == (4, 2, 1, 1, 1, True)
  # the empty mount point: not checked, and said why
  assert answer['unreachable'] == [{"folder": str(data / 'usb'), "count": 1}]
  assert listed(alice) == (['night/1.raw', 'night/2.raw', 'usb/1.raw'], 1)
  assert listed(alice, missing='only') == (['night/3.raw'], 1)
  shown = alice.get('/api/v1/inputs', query_string={"project": PROJECT, "missing": "show", "sort": "path"}).get_json()['inputs']
  assert [i['file_missing_since'] is not None for i in shown] == [False, False, True, False]
  assert alice.get('/api/v1/inputs', query_string={"project": PROJECT, "missing": "maybe"}).status_code == 400
  # recorded in the project's audit log
  from backend.models import AuditEvent
  event = AuditEvent.query.filter(AuditEvent.action == 'input.check_files').one()
  assert event.meta['marked'] == 1

  # deleted too: its thumbnail marks it
  (data / 'night' / '2.raw').unlink()
  thumbnail = alice.get(f"/api/v1/inputs/{inputs['night/2.raw']}/thumbnail", query_string={"project": PROJECT})
  assert thumbnail.get_json()['reason'] == 'missing_file'
  assert listed(alice) == (['night/1.raw', 'usb/1.raw'], 2)

  # back: its thumbnail clears it (whether a decoder reads it or not)
  (data / 'night' / '2.raw').write_bytes(b'raw')
  alice.get(f"/api/v1/inputs/{inputs['night/2.raw']}/thumbnail", query_string={"project": PROJECT})
  assert listed(alice) == (['night/1.raw', 'night/2.raw', 'usb/1.raw'], 1)

  # a new run on it: back too
  response = alice.post('/api/v1/output/', json=output_payload(database=str(data), rel_input_path='night/3.raw'))
  assert response.status_code == 200, response.get_json()
  assert listed(alice, live=0)[1] == 0


def test_checks_in_chunks(inputs, logged_in, monkeypatch):
  from backend.api import inputs as api
  monkeypatch.setattr(api, 'CHECK_CHUNK', 3)
  alice = logged_in('alice')
  first = alice.post('/api/v1/inputs/check-files', query_string={"project": PROJECT}, json={}).get_json()
  assert (first['checked'], first['done']) == (3, False)
  rest = alice.post('/api/v1/inputs/check-files', query_string={"project": PROJECT}, json={"after": first['after']}).get_json()
  assert (rest['checked'], rest['done']) == (1, True)
  assert alice.post('/api/v1/inputs/check-files', query_string={"project": PROJECT}, json={"after": -1}).status_code == 400


def test_needs_to_sign_in(inputs, client):
  assert client.post('/api/v1/inputs/check-files', query_string={"project": PROJECT}, json={}).status_code == 401
