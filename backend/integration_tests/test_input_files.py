"""
Inputs whose files were deleted (backend/inputs/files.py): "Check files" marks them, the Inputs page hides them, and
they come back when their file does (a thumbnail, a check) or when a run records them. Unmounted folders aren't marked.
"""
import os
import time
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


def test_viewers_dont_check_files(inputs, data, logged_in, monkeypatch):
  """It hides inputs, also in the projects that share them, and reads the disk at length: developers only"""
  monkeypatch.setenv('QABOARD_SIGNED_IN_ROLE', 'viewer')
  carol = logged_in('carol')
  response = carol.post('/api/v1/inputs/check-files', query_string={"project": PROJECT}, json={})
  assert response.status_code == 403 and response.get_json()['reason'] == 'missing_role'
  assert listed(carol, missing='only') == ([], 0)


def test_inputs_out_of_the_servers_reach_are_hidden(inputs, data, logged_in, monkeypatch):
  """
  Folders the server doesn't see (an empty mount point here, users' homes on an automounter) are remembered: the web
  app hides their inputs (`unreachable=hide`), scripts see them (the default). The viewer's own home stays shown.
  """
  from backend import hybrid_cache
  from backend.inputs import files as input_files
  # each process checks the folders itself: parallel tests share Redis
  monkeypatch.setattr(hybrid_cache, 'redis_available', lambda: False)
  input_files.reset_caches()
  alice = logged_in('alice')
  hidden = dict(unreachable='hide')
  assert listed(alice, **hidden)[0] == ['night/1.raw', 'night/2.raw', 'night/3.raw', 'usb/1.raw']
  # its thumbnail finds the folder unmounted, and says so
  thumbnail = alice.get(f"/api/v1/inputs/{inputs['usb/1.raw']}/thumbnail", query_string={"project": PROJECT})
  assert (thumbnail.status_code, thumbnail.get_json()['reason'], thumbnail.get_json()['folder']) == (404, 'unreachable', str(data / 'usb'))
  answer = alice.get('/api/v1/inputs', query_string={"project": PROJECT, "sort": "path", **hidden}).get_json()
  assert ([i['path'] for i in answer['inputs']], answer['total'], answer['offline']) == (['night/1.raw', 'night/2.raw', 'night/3.raw'], 3, 1)
  assert listed(alice, unreachable='only')[0] == ['usb/1.raw']
  # scripts, and older web apps, see every input
  assert listed(alice)[0] == ['night/1.raw', 'night/2.raw', 'night/3.raw', 'usb/1.raw']
  assert alice.get('/api/v1/inputs', query_string={"project": PROJECT, "unreachable": "maybe"}).status_code == 400

  # in the viewer's home: shown to them, even without thumbnails
  from backend.api import inputs as api
  monkeypatch.setattr(api, 'HOME_FOLDERS', [str(data / 'usb') + '-{user}', str(data / 'usb')])
  assert listed(alice, **hidden)[0] == ['night/1.raw', 'night/2.raw', 'night/3.raw', 'usb/1.raw']
  monkeypatch.setattr(api, 'HOME_FOLDERS', [str(data / '{user}')])
  assert listed(alice, **hidden)[0] == ['night/1.raw', 'night/2.raw', 'night/3.raw']

  # mounted again: a request has it checked in the background, without waiting for the disk, and the next ones show it
  (data / 'usb' / '1.raw').write_bytes(b'raw')
  monkeypatch.setattr(input_files, 'RECHECK_S', -1)
  assert listed(alice, **hidden)[0] == ['night/1.raw', 'night/2.raw', 'night/3.raw']
  assert listed(alice, **hidden)[0] == ['night/1.raw', 'night/2.raw', 'night/3.raw', 'usb/1.raw']
  assert input_files.known_unreachable() == []
  # ..."Check files" doesn't wait for that
  monkeypatch.setattr(input_files, 'RECHECK_S', 3600)
  input_files.remember_unreachable([str(data / 'usb')])
  input_files._rechecked["at"] = time.monotonic()
  assert check(alice)['folders_back'] == 1 and input_files.known_unreachable() == []


def test_inputs_outside_the_servers_folders_are_out_of_reach(inputs, data, logged_in, monkeypatch):
  """Not in the storage nor in a data folder: the server can't read them, they're hidden like unmounted ones"""
  from sqlalchemy import text
  from backend.database import db_session
  outside = db_session.execute(text("INSERT INTO test_inputs (database, path, data) VALUES ('/nowhere/qaboard-test', 'x.raw', '{}') RETURNING id")).scalar()
  repository = db_session.execute(text("INSERT INTO test_inputs (database, path, data) VALUES ('.', 'tests/x.raw', '{}') RETURNING id")).scalar()
  for input_id in (outside, repository):
    db_session.execute(text("INSERT INTO input_projects (test_input_id, project_id, first_run_at, last_run_at, runs) VALUES (:id, :project, now(), now(), 0)"),
                       {"id": input_id, "project": PROJECT})
  db_session.commit()
  alice = logged_in('alice')
  answer = alice.get('/api/v1/inputs', query_string={"project": PROJECT, "sort": "path", "unreachable": "hide"}).get_json()
  # inputs of the repository (relative paths) aren't files the server should read: never out of reach
  assert [i['path'] for i in answer['inputs']] == ['night/1.raw', 'night/2.raw', 'night/3.raw', 'usb/1.raw', 'tests/x.raw']
  assert answer['offline'] == 1
  thumbnail = alice.get(f"/api/v1/inputs/{outside}/thumbnail", query_string={"project": PROJECT})
  assert (thumbnail.status_code, thumbnail.get_json()['reason']) == (403, 'not-listable')

  # in alice's home: shown to her, and its thumbnail isn't a setup problem to fix
  from backend.api import inputs as api
  monkeypatch.setattr(api, 'HOME_FOLDERS', ['/nowhere/qaboard-test'])
  answer = alice.get('/api/v1/inputs', query_string={"project": PROJECT, "sort": "path", "unreachable": "hide"}).get_json()
  assert 'x.raw' in [i['path'] for i in answer['inputs']] and answer['offline'] == 0
  thumbnail = alice.get(f"/api/v1/inputs/{outside}/thumbnail", query_string={"project": PROJECT})
  assert (thumbnail.status_code, thumbnail.get_json()['reason']) == (404, 'unreachable')
