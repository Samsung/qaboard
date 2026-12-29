"""
The inputs' dates (backend/inputs/dates.py): the input_dates job reads them from their metadata, EXIF and files, and
GET /inputs filters by them.
"""
import os
import datetime
from pathlib import Path

import pytest

from .test_ingest import PROJECT


STORAGE = Path(os.environ.get('QABOARD_STORAGE_ROOTS', '/tmp').split(':')[0])
MODIFIED = datetime.datetime(2025, 3, 1, 23, 30, tzinfo=datetime.timezone.utc)


def photo(path, taken=None):
  from PIL import Image
  exif = Image.Exif()
  exif[271] = 'A camera'
  if taken:
    exif.get_ifd(0x8769)[36867] = taken
  path.parent.mkdir(parents=True, exist_ok=True)
  Image.new('RGB', (8, 8)).save(path, exif=exif)
  os.utime(path, (MODIFIED.timestamp(), MODIFIED.timestamp()))


class Report:
  def __init__(self):
    self.progress, self.lines = {}, []
  def add(self, **counters):
    for key, value in counters.items():
      self.progress[key] = self.progress.get(key, 0) + value
  def set(self, **values):
    self.progress.update(values)
  def log(self, line, level='info'):
    self.lines.append(line)
  def should_stop(self):
    return False


def run_job(**params):
  from backend.jobs import input_dates
  report = Report()
  input_dates.run(input_dates.validate(params), report)
  return report.progress


@pytest.fixture
def data(app):
  import shutil
  database = STORAGE / 'dated'
  photo(database / 'last-year.jpg', '2024:12:20 23:30:00')
  photo(database / 'sequence' / '1.jpg', '2025:06:01 10:00:00')
  photo(database / 'no-exif.png')
  (database / 'a.raw').write_bytes(b'raw')
  os.utime(database / 'a.raw', (MODIFIED.timestamp(), MODIFIED.timestamp()))
  yield database
  shutil.rmtree(database, ignore_errors=True)


@pytest.fixture
def inputs(data):
  import json
  from sqlalchemy import text
  from backend.database import db_session
  db_session.execute(text("INSERT INTO projects (id, data) VALUES (:id, '{}')"), {"id": PROJECT})
  ids = {}
  for database, path, metadata in ((str(data), 'last-year.jpg', None), (str(data), 'sequence', None), (str(data), 'no-exif.png', None),
                                   (str(data), 'a.raw', {"recorded_at": "2025-01-05"}), ('inputs', 'in-the-repo.png', {"date": "2025-01-06"}),
                                   (str(data), 'gone.jpg', None)):
    ids[path] = db_session.execute(text("INSERT INTO test_inputs (database, path, data) VALUES (:database, :path, :data) RETURNING id"),
                                   {"database": database, "path": path, "data": json.dumps({"metadata": metadata} if metadata else {})}).scalar()
    db_session.execute(text("INSERT INTO input_projects (test_input_id, project_id, first_run_at, last_run_at, runs) VALUES (:id, :project, now(), now(), 0)"),
                       {"id": ids[path], "project": PROJECT})
  db_session.commit()
  return ids


def dates_of(client):
  answer = client.get('/api/v1/inputs', query_string={"project": PROJECT}).get_json()
  return {i['path']: (i['recorded_at'], i['file_modified_at']) for i in answer['inputs']}


def listed(client, **params):
  response = client.get('/api/v1/inputs', query_string={"project": PROJECT, "sort": "path", **params})
  assert response.status_code == 200, response.get_json()
  return sorted(i['path'] for i in response.get_json()['inputs'])


def test_the_job_reads_dates_and_the_page_filters_by_them(inputs, data, logged_in):
  alice = logged_in('alice')
  # cached before the job
  assert alice.get('/api/v1/inputs', query_string={"project": PROJECT}).get_json()['dates']['recorded']['estimated'] == {"file": 0, "run": 6}
  progress = run_job(batch=4)
  assert (progress['inputs_checked'], progress['inputs_changed'], progress['inputs_not_read'], progress['inputs_left']) == (6, 5, 2, 0)
  modified = '2025-03-01T23:30:00Z'
  assert dates_of(alice) == {
    'last-year.jpg': ('2024-12-20T23:30:00', modified), 'sequence': ('2025-06-01T10:00:00', modified), 'no-exif.png': (None, modified),
    'a.raw': ('2025-01-05T00:00:00', modified), 'in-the-repo.png': ('2025-01-06T00:00:00', None), 'gone.jpg': (None, None),
  }
  facets = alice.get('/api/v1/inputs', query_string={"project": PROJECT, "facets": "metadata", "tz": "Asia/Jerusalem"}).get_json()['dates']
  # without EXIF: when the file was made, in the time zone; the file that's gone: its first run
  assert facets['recorded']['days'][:-1] == [['2024-12-20', 1], ['2025-01-05', 1], ['2025-01-06', 1], ['2025-03-02', 1], ['2025-06-01', 1]]
  assert (facets['recorded']['count'], facets['recorded']['unknown'], facets['recorded']['estimated']) == (6, 0, {"file": 1, "run": 1})
  assert facets['modified'] == {"count": 4, "unknown": 2, "days": [['2025-03-02', 4]]}

  assert listed(alice, recorded='2024-12-01..2024-12-31') == ['last-year.jpg']
  assert listed(alice, recorded='2025-01-06..2025-12-31') == ['in-the-repo.png', 'no-exif.png', 'sequence']
  assert len(listed(alice, modified='2025-03-01')) == 4
  assert listed(alice, modified='2025-03-01', tz='Asia/Jerusalem') == []
  assert alice.get('/api/v1/inputs', query_string={"project": PROJECT, "fields": "id", "recorded": "2024-12-20"}).get_json()['total'] == 1
  for wrong in ({"recorded": "last year"}, {"modified": "2025-13-01"}, {"tz": "Mars/Olympus"}):
    assert alice.get('/api/v1/inputs', query_string={"project": PROJECT, **wrong}).status_code == 400

  # nothing new: nothing to do
  assert 'inputs_checked' not in run_job()


def test_dates_are_read_again_when_they_may_have_changed(inputs, data, logged_in):
  from sqlalchemy import text
  from backend.database import db_session
  alice = logged_in('alice')
  run_job()
  photo(data / 'no-exif.png', '2025:02:02 02:02:02')
  os.utime(data / 'no-exif.png')
  (data / 'last-year.jpg').unlink()
  db_session.execute(text("UPDATE test_inputs SET dates_checked_at = now() - interval '30 days'"))
  db_session.commit()
  progress = run_job()
  assert progress['inputs_checked'] == 6 and progress['inputs_changed'] == 1
  dates = dates_of(alice)
  assert dates['no-exif.png'][0] == '2025-02-02T02:02:02'
  # can't be read now: keeps the dates it had
  assert dates['last-year.jpg'] == ('2024-12-20T23:30:00', '2025-03-01T23:30:00Z')

  # metadata sent since wins over the EXIF, at the next run: no need to wait for the next check
  from backend.inputs.catalog import add_inputs
  add_inputs(PROJECT, [{"database": str(data), "path": "sequence", "metadata": {"recorded_at": "2020-01-01"}}])
  db_session.commit()
  assert run_job()['inputs_checked'] == 1
  assert dates_of(alice)['sequence'][0] == '2020-01-01T00:00:00'


def test_owners_are_read_and_sorted_by(inputs, data, logged_in, monkeypatch):
  from sqlalchemy import text
  from backend import accounts
  from backend.database import db_session
  alice = logged_in('alice')
  def owners(**params):
    answer = alice.get('/api/v1/inputs', query_string={"project": PROJECT, "sort": "owner", **params}).get_json()
    return [(i['path'], i['file_owner']) for i in answer['inputs']]
  me = 'alice'
  monkeypatch.setattr(accounts, 'user_name', lambda uid: me)
  run_job()
  # the files the server doesn't read are last: the one in the repository, and the one that's gone
  assert dict(owners()) == {'last-year.jpg': me, 'sequence': me, 'no-exif.png': me, 'a.raw': me, 'in-the-repo.png': None, 'gone.jpg': None}
  assert [owner for _, owner in owners()] == [me] * 4 + [None] * 2
  # an input's own page says it too
  assert alice.get(f"/api/v1/inputs/{inputs['a.raw']}", query_string={"project": PROJECT}).get_json()['file_owner'] == me

  # inputs checked before owners were read: at the next run, once, without waiting for their next check
  db_session.execute(text("UPDATE test_inputs SET file_owner = NULL, dates_checked_at = now() - interval '2 days'"))
  db_session.commit()
  progress = run_job(batch=4)
  assert (progress['inputs_checked'], progress['inputs_changed']) == (6, 0)
  assert 'inputs_checked' not in run_job()

  # it changed hands, and another can't be read now: it keeps its owner
  (data / 'last-year.jpg').unlink()
  monkeypatch.setattr(accounts, 'user_name', lambda uid: 'aaron')
  db_session.execute(text("UPDATE test_inputs SET dates_checked_at = now() - interval '30 days'"))
  db_session.commit()
  run_job()
  assert dict(owners())['last-year.jpg'] == me and dict(owners())['a.raw'] == 'aaron'

  # an account the server doesn't know: no owner rather than a uid, and tried again the next day, not at each run
  monkeypatch.setattr(accounts, 'user_name', lambda uid: None)
  db_session.execute(text("UPDATE test_inputs SET file_owner = NULL, dates_checked_at = now() - interval '2 days' WHERE path = 'a.raw'"))
  db_session.commit()
  assert run_job()['inputs_checked'] == 1 and dict(owners())['a.raw'] is None
  monkeypatch.setattr(accounts, 'user_name', lambda uid: me)
  assert 'inputs_checked' not in run_job()
  db_session.execute(text("UPDATE test_inputs SET dates_checked_at = now() - interval '2 days'"))
  db_session.commit()
  assert run_job()['inputs_checked'] == 1 and dict(owners())['a.raw'] == me


def test_the_worker_schedules_it(inputs, logged_in, monkeypatch):
  from backend.jobs.worker import Worker
  from backend.models import JobSchedule
  monkeypatch.setenv('QABOARD_INPUT_DATES_AUTO', '1')
  worker = Worker(poll_seconds=0, echo=False)
  worker.defaults()
  worker.defaults()
  assert [(s.kind, s.cron) for s in JobSchedule.query.all()] == [('input_dates', '*/15 * * * *')]
