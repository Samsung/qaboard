"""Admin > Storage > Database: what takes space in the database, and the job that deletes old scans and jobs (clean_history)"""
import datetime

import pytest

from .test_jobs import World, admin, job, now, run_jobs, start, storage  # noqa: F401 (fixtures)
from .test_storage_scan import write


@pytest.fixture
def world(storage):
  return World(storage)


def add_scan(status='done', rows=3, days_ago=0, job_id=None) -> int:
  from backend.database import db_session
  from backend.models import StorageScan, StorageScanEntry
  at = now() - datetime.timedelta(days=days_ago)
  scan = StorageScan(status=status, roots=['/x'], created_at=at, finished_at=at if status != 'running' else None, totals={}, job_id=job_id)
  db_session.add(scan)
  db_session.flush()
  for n in range(rows):
    db_session.add(StorageScanEntry(scan_id=scan.id, path=f'/x/{n}', parent='/x', name=str(n), depth=1, kind='untracked_run', bytes=1))
  db_session.commit()
  return scan.id


def add_job(kind='hard_delete', status='done', days_ago=200, errors=0, progress=None, params=None) -> int:
  from backend.database import db_session
  from backend.models import Job, JobError
  at = now() - datetime.timedelta(days=days_ago)
  finished = status not in ('queued', 'running')
  row = Job(kind=kind, status=status, created_at=at, finished_at=at if finished else None, params=params or {}, progress=progress or {},
            heartbeat_at=now() if status == 'running' else None)
  db_session.add(row)
  db_session.flush()
  for n in range(errors):
    db_session.add(JobError(job_id=row.id, kind='other', message=f'error {n}'))
  db_session.commit()
  return row.id


def ids(model) -> set:
  from backend.database import db_session
  db_session.rollback()
  db_session.expire_all()
  return {i for (i,) in db_session.query(model.id)}


def nb_entries(scan_id) -> int:
  from backend.models import StorageScanEntry
  return StorageScanEntry.query.filter(StorageScanEntry.scan_id == scan_id).count()


def test_old_scans_are_deleted_but_the_latest(admin):
  from backend.models import StorageScan
  oldest, failed, older, latest = add_scan(days_ago=30), add_scan('failed', days_ago=20), add_scan(days_ago=10), add_scan(days_ago=1)
  failed_since = add_scan('cancelled')
  dry = start(admin, kind='clean_history', delete_jobs=False, dry_run=True)
  run_jobs()
  dry = job(admin, dry['id'])
  assert dry['status'] == 'done', dry
  assert dry['progress']['scans_deleted'] == 3 and dry['progress']['scan_rows'] == 9
  assert ids(StorageScan) == {oldest, failed, older, latest, failed_since}

  answer = start(admin, kind='clean_history', delete_jobs=False)
  assert answer['description'] == "Delete the results of old scans (all but the latest)"
  run_jobs()
  done = job(admin, answer['id'])
  assert done['status'] == 'done', done
  assert done['progress']['scans_deleted'] == 3 and done['progress']['scan_rows'] == 9 and done['progress']['bytes_after'] > 0
  assert ids(StorageScan) == {latest, failed_since}
  assert nb_entries(latest) == 3 and nb_entries(oldest) == 0


def test_how_many_scans_to_keep(admin):
  from backend.models import StorageScan
  scans = [add_scan(days_ago=days) for days in (4, 3, 2, 1)]
  start(admin, kind='clean_history', delete_jobs=False, keep_scans=2)
  run_jobs()
  assert ids(StorageScan) == set(scans[2:])


def test_scans_in_use_are_kept(admin):
  from backend.models import StorageScan
  from backend.jobs.clean_history import scans_to_delete
  running = add_job('scan_storage', status='running')
  scanning = add_scan('running', job_id=running)
  deleting_from = add_scan(days_ago=5)
  add_job('delete_paths', status='queued', params={"scan_id": deleting_from, "paths": ['/x/1']})
  interrupted = add_scan('deleting', days_ago=4)
  latest = add_scan(days_ago=1)
  assert scans_to_delete(1) == [interrupted]
  listed = {s['id'] for s in admin.get('/api/v1/admin/scans').get_json()['scans']}
  assert listed == {scanning, deleting_from, latest} and ids(StorageScan) == {*listed, interrupted}
  assert admin.get(f'/api/v1/admin/scans/{interrupted}').status_code == 404


def test_without_a_finished_scan_the_latest_is_kept():
  from backend.jobs.clean_history import scans_to_delete
  first, _ = add_scan('failed'), add_scan('cancelled')
  assert scans_to_delete(1) == [first]


def test_old_jobs_are_deleted_but_those_still_used(admin):
  from backend.database import db_session
  from backend.models import Export, Job, JobError, JobSchedule
  old = add_job(errors=3, days_ago=60)  # errors over 90 days old are purged anyway
  old_failed = add_job(status='failed', days_ago=250)
  latest_failed = add_job(status='failed', days_ago=240)   # monitoring says when a kind last failed
  latest = add_job(days_ago=40)
  first_start = add_job('storage_usage', days_ago=900)     # without one, the worker starts another
  recent = add_job('scan_storage', days_ago=3)
  scheduled = add_job('garbage_collect', days_ago=290)
  add_job('garbage_collect', days_ago=280)
  db_session.add(JobSchedule(name='s', kind='garbage_collect', cron='0 1 * * *', timezone='UTC', params={}, enabled=False, last_job_id=scheduled))
  exporting = add_job('export', days_ago=290)
  add_job('export', days_ago=280)
  db_session.add(Export(path='/x/export', job_id=exporting))
  scan_job, _ = add_job('scan_storage', days_ago=295), add_job('scan_storage', days_ago=294)
  add_scan(job_id=scan_job)
  db_session.commit()
  before = ids(Job)

  answer = start(admin, kind='clean_history', delete_scans=False, jobs_older_than='1month')
  run_jobs()
  done = job(admin, answer['id'])
  assert done['status'] == 'done', done
  deleted = before - ids(Job)
  assert {old, old_failed} <= deleted
  assert not deleted & {latest, latest_failed, first_start, recent, scheduled, exporting, scan_job}
  assert done['progress']['jobs_deleted'] == len(deleted) and done['progress']['job_errors'] == 3
  assert ids(JobError) == set()


def test_what_jobs_needed_to_resume_goes_once_they_ended(admin, storage):
  from backend.database import db_session
  from backend.models import Job
  write(storage / 'a')
  ended = add_job(progress={"done": ['/a', '/b'], "runs_deleted": 2}, days_ago=1)
  queued = add_job('delete_runs', status='running', progress={"resume": {"output_id": 3}})
  scan = start(admin, kind='scan_storage', roots=[str(storage)], min_size_mb=0)
  start(admin, kind='clean_history')
  run_jobs()
  db_session.expire_all()
  assert db_session.get(Job, ended).progress == {"runs_deleted": 2}
  assert db_session.get(Job, queued).progress == {"resume": {"output_id": 3}}
  progress = db_session.get(Job, scan['id']).progress
  assert 'done' not in progress and progress['scan_id'] and progress['folders_done'] == 1


def test_giving_the_space_back(admin):
  from backend.database import db_session
  from backend.database_size import table_bytes
  add_scan(rows=5000, days_ago=2)
  latest = add_scan(rows=10)
  before = table_bytes(['storage_scan_entries'])
  db_session.rollback()
  answer = start(admin, kind='clean_history', compact=True)
  run_jobs()
  done = job(admin, answer['id'])
  assert done['status'] == 'done', done
  assert table_bytes(['storage_scan_entries']) < before / 5
  assert done['progress']['database_bytes_freed'] > 0
  assert nb_entries(latest) == 10


def test_the_space_is_only_given_back_once_older_transactions_ended(admin, monkeypatch):
  # VACUUM FULL keeps the deleted rows they could see, whatever their database: the tests' other processes have some
  import threading
  from sqlalchemy import text
  from backend.database import engine
  from backend.jobs import clean_history
  monkeypatch.setattr(clean_history, 'MAX_WAIT', 0.2)
  monkeypatch.setattr(clean_history, 'POLL', 0.05)
  add_scan(rows=5000, days_ago=2)
  add_scan(rows=10)
  with engine.connect() as connection:
    connection.execute(text("SELECT txid_current()"))
    answer = start(admin, kind='clean_history', compact=True)
    run_jobs()
    refused = job(admin, answer['id'])
    assert refused['status'] == 'done_with_errors' and refused['progress']['scans_deleted'] == 1
    assert refused['progress']['database_bytes_freed'] == 0
    # it ends while the next job waits
    monkeypatch.setattr(clean_history, 'MAX_WAIT', 60)
    ends = threading.Timer(0.5, connection.rollback)
    ends.start()
    answer = start(admin, kind='clean_history', compact=True)
    run_jobs()
    ends.join()
  done = job(admin, answer['id'])
  assert done['status'] == 'done' and done['progress']['database_bytes_freed'] > 0, done
  assert any('Waiting for transactions' in line['message'] for line in done['log'])


def test_compacting_never_waits_for_a_table_in_use(admin, monkeypatch):
  from sqlalchemy import text
  from backend.database import engine
  from backend.jobs import clean_history
  monkeypatch.setattr(clean_history, 'LOCK_TIMEOUT', '100ms')
  with engine.connect() as connection:
    connection.execute(text("SELECT 1 FROM job_errors LIMIT 1"))
    answer = start(admin, kind='clean_history', compact=True)
    run_jobs()
    connection.rollback()
  done = job(admin, answer['id'])
  assert done['status'] == 'done_with_errors'
  assert any('Could not compact job_errors' in line['message'] for line in done['log'])


def test_params_and_estimates(admin):
  add_scan(days_ago=3)
  add_scan()
  add_job(errors=2, days_ago=200)
  add_job(days_ago=100)
  def estimate(**params):
    return admin.post('/api/v1/admin/jobs/estimate', json={"kind": 'clean_history', "params": params})
  answer = estimate().get_json()
  assert (answer['scans'], answer['jobs'], answer['job_errors'], answer['timeout']) == (1, 1, 2, False)
  assert estimate(delete_scans=False, jobs_older_than='1year').get_json()['jobs'] == 0
  for wrong in [{"keep_scans": 0}, {"keep_scans": True}, {"jobs_older_than": 'soon'}, {"delete_scans": False, "delete_jobs": False}, {"nope": 1}]:
    assert estimate(**wrong).status_code == 400, wrong


def test_the_database_page(admin, logged_in):
  from sqlalchemy import text
  from backend.database import db_session
  scan_id = add_scan(rows=30)
  add_scan(rows=10)
  db_session.execute(text("ANALYZE storage_scan_entries"))
  db_session.commit()
  answer = admin.get('/api/v1/admin/database').get_json()
  tables = {t['name']: t for t in answer['tables']}
  assert answer['bytes'] > 0 and tables['storage_scan_entries']['area'] == 'scans' and tables['storage_scan_entries']['rows'] >= 40
  assert answer['areas']['scans'] == tables['storage_scan_entries']['bytes'] + tables['storage_scans']['bytes']
  assert answer['schedule'] is None and answer['last_job'] is None
  sizes = {s['id']: s['database'] for s in admin.get('/api/v1/admin/scans').get_json()['scans']}
  assert sizes[scan_id]['rows'] == 30 and sizes[scan_id]['bytes'] > 0
  assert logged_in('alice').get('/api/v1/admin/database').status_code == 403


def test_deleting_a_job(logged_in):
  from backend.models import AuditEvent, Job, JobError
  finished, running = add_job(errors=2, days_ago=0), add_job(status='running')
  assert logged_in('alice').delete(f'/api/v1/admin/jobs/{finished}').status_code == 403
  admin = logged_in('root', is_admin=True)
  assert admin.delete(f'/api/v1/admin/jobs/{running}').status_code == 400
  assert admin.delete(f'/api/v1/admin/jobs/{finished}').status_code == 200
  assert ids(Job) == {running} and ids(JobError) == set()
  event = AuditEvent.query.filter(AuditEvent.action == 'job.delete').one()
  assert event.meta['kind'] == 'hard_delete' and event.meta['errors'] == 2
  assert admin.delete(f'/api/v1/admin/jobs/{finished}').status_code == 404


def test_small_runs_have_no_entry_of_their_own(admin, world, storage):
  """One row per run of the server, for each scan, is what filled databases: only what admins can delete is listed"""
  batch = world.batch('proj')
  live, gone = world.run(batch, deleted=False, files=True), world.run(batch, deleted=True, files=True)
  world.commit()
  root = storage
  answer = start(admin, kind='scan_storage', roots=[str(root)], min_size_mb=1)
  run_jobs()
  scan_id = job(admin, answer['id'])['progress']['scan_id']
  from backend.models import StorageScanEntry
  entries = {e.path: e for e in StorageScanEntry.query.filter(StorageScanEntry.scan_id == scan_id)}
  assert str(gone.output_dir) in entries and str(live.output_dir) not in entries
  # it still counts in the folder above
  top = next(e for e in entries.values() if e.depth == 1)
  assert set(top.kinds) == {'run', 'deleted_run'}
