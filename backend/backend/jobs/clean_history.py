"""
Cleans what the server's own jobs leave in the database, which nothing else deletes: the entries of old scans of the
storage (millions of rows each on big servers), and old jobs with their logs and errors. Never files, runs or results.

- Scans: the latest finished ones are kept (`keep_scans`, at least 1: users find their untracked files in the latest).
- Jobs that ended over `jobs_older_than` ago, but for what QA-Board still uses: the latest job of each kind and status
  (monitoring, the first start's), the last one of each schedule, those of the scans we keep and of exports that exist.
- What finished jobs only needed to resume is deleted too.

Rows PostgreSQL deletes leave free space in the tables' files: new rows reuse it, but the disk doesn't get it back.
`compact` rewrites the tables (VACUUM FULL). They can't be read nor written meanwhile (minutes, for millions of rows),
and the disk needs free space for the rows we keep. It waits for nobody: a table in use is left as it is.
"""
import logging
import time

from sqlalchemy import text

from .. import database_size
from ..database import db_session, end_transaction, engine, rows_changed
from ..models import Export, Job, JobError, JobSchedule, StorageScan
from . import params as p
from .report import Reporter, utcnow

logger = logging.getLogger(__name__)


PARAMS = ('delete_scans', 'keep_scans', 'delete_jobs', 'jobs_older_than', 'compact', 'dry_run')
# they're reported as compacted in this order: the biggest first
TABLES = ('storage_scan_entries', 'job_errors', 'jobs')
ROWS_PER_DELETE = 20_000
JOBS_PER_DELETE = 200
LOCK_TIMEOUT = '10s'
# seconds: how long `compact` waits for the transactions that started before the deletions
MAX_WAIT = 300
POLL = 0.5


def validate(params: dict) -> dict:
  p.known_keys(params, PARAMS)
  keep = params.get('keep_scans')
  keep = 1 if keep is None else keep
  if isinstance(keep, bool) or not isinstance(keep, int) or not 1 <= keep <= 1000:
    raise p.ParamsError("`keep_scans` must be a number of scans, at least 1: users find their untracked files in the latest")
  valid = {
    "delete_scans": p.boolean(params.get('delete_scans'), 'delete_scans', default=True),
    "keep_scans": keep,
    "delete_jobs": p.boolean(params.get('delete_jobs'), 'delete_jobs', default=True),
    "jobs_older_than": p.duration(params.get('jobs_older_than'), 'jobs_older_than') or '3months',
    "compact": p.boolean(params.get('compact'), 'compact'),
    "dry_run": p.boolean(params.get('dry_run'), 'dry_run'),
  }
  if not (valid['delete_scans'] or valid['delete_jobs'] or valid['compact']):
    raise p.ParamsError("Choose what to clean: `delete_scans`, `delete_jobs` or `compact`")
  return valid


def describe(params: dict) -> str:
  what = []
  if params['delete_scans']:
    keep = params['keep_scans']
    what.append(f"the results of old scans (all but the latest {keep})" if keep > 1 else "the results of old scans (all but the latest)")
  if params['delete_jobs']:
    what.append(f"the jobs, logs and errors older than {params['jobs_older_than']}")
  compact = "give the space back to the disk" if params['compact'] else ''
  if not what:
    return compact.capitalize()
  return f"Delete {' and '.join(what)}{f', and {compact}' if compact else ''}"


def scans_to_delete(keep: int) -> list:
  """The ids of the scans we'd delete, the oldest first"""
  from .queue import ACTIVE
  scans = db_session.query(StorageScan.id, StorageScan.job_id, StorageScan.status, StorageScan.finished_at).all()
  active = db_session.query(Job.id, Job.kind, Job.params).filter(Job.status.in_(ACTIVE)).all()
  active_jobs = {job_id for job_id, _, _ in active}
  # someone's deleting or importing what it found
  used = {(params or {}).get('scan_id') for _, kind, params in active if kind in ('delete_paths', 'import_runs')}
  finished = sorted((s for s in scans if s.status == 'done'), key=lambda s: (s.finished_at is not None, s.finished_at, s.id), reverse=True)
  latest = finished or sorted(scans, key=lambda s: -s.id)
  kept = {s.id for s in latest[:keep]}
  # scans that failed or were cancelled after the latest: admins may be looking at why
  after = max(kept, default=0)
  return sorted(s.id for s in scans if s.status == 'deleting' or (
    s.id not in kept and s.id < after and s.id not in used and s.job_id not in active_jobs))


def jobs_to_delete(older_than: str, deleted_scans=(), own_id=None):
  """A query of the ids of the jobs we'd delete"""
  from .queue import FINISHED
  before = p.to_datetime(older_than, utcnow())
  kept = {i for (i,) in db_session.execute(text("""
    SELECT DISTINCT ON (kind, status) id FROM jobs WHERE status = ANY(:finished)
    ORDER BY kind, status, finished_at DESC NULLS LAST, id DESC"""), {"finished": list(FINISHED)})}
  kept |= {i for (i,) in db_session.query(JobSchedule.last_job_id).filter(JobSchedule.last_job_id.isnot(None))}
  kept |= {i for (i,) in db_session.query(Export.job_id).filter(Export.job_id.isnot(None), Export.deleted_at.is_(None))}
  kept |= {i for i, scan_id in db_session.query(StorageScan.job_id, StorageScan.id).filter(StorageScan.job_id.isnot(None)) if scan_id not in set(deleted_scans)}
  if own_id is not None:
    kept.add(own_id)
  return db_session.query(Job.id).filter(Job.status.in_(FINISHED), Job.finished_at < before, Job.id != text("ALL(CAST(:kept AS bigint[]))").bindparams(kept=sorted(kept)))


def estimate(params: dict, timeout_seconds=20) -> dict:
  """What a job would delete. The rows of scans are PostgreSQL's estimate. Raises on timeout."""
  try:
    db_session.execute(text(f"SET LOCAL statement_timeout = {int(timeout_seconds * 1000)}"))
    scans = scans_to_delete(params['keep_scans']) if params['delete_scans'] else []
    sizes = database_size.scan_sizes()
    jobs = jobs_to_delete(params['jobs_older_than'], scans) if params['delete_jobs'] else None
    return {
      "scans": len(scans),
      "scan_rows": sum(sizes.get(scan_id, {}).get('rows', 0) for scan_id in scans),
      "scan_bytes": sum(sizes.get(scan_id, {}).get('bytes', 0) for scan_id in scans),
      "jobs": jobs.count() if jobs is not None else 0,
      "job_errors": db_session.query(JobError.id).filter(JobError.job_id.in_(jobs)).count() if jobs is not None else 0,
    }
  finally:
    db_session.rollback()


def delete_scan(scan_id: int, report=None) -> bool:
  """Deletes a scan, in small transactions: one could take minutes, and bloat every table. False if it was stopped."""
  # hidden from now on: if we're interrupted, nobody sees half a scan, and the next job deletes the rest
  StorageScan.query.filter(StorageScan.id == scan_id).update({"status": 'deleting'}, synchronize_session=False)
  db_session.commit()
  while True:
    if report is not None and report.should_stop():
      return False
    count = rows_changed(db_session.execute(text("""
      DELETE FROM storage_scan_entries WHERE ctid = ANY(ARRAY(
        SELECT ctid FROM storage_scan_entries WHERE scan_id = :scan LIMIT :limit))
    """), {"scan": scan_id, "limit": ROWS_PER_DELETE}))
    db_session.commit()
    if not count:
      break
    if report is not None:
      report.add(scan_rows=count)
  StorageScan.query.filter(StorageScan.id == scan_id).delete(synchronize_session=False)
  db_session.commit()
  return True


def delete_jobs(ids: list) -> int:
  """Deletes finished jobs, with their logs and errors (cascade). Returns how many errors they had."""
  from .queue import FINISHED
  errors = db_session.query(JobError.id).filter(JobError.job_id.in_(ids)).count()
  Job.query.filter(Job.id.in_(ids), Job.status.in_(FINISHED)).delete(synchronize_session=False)
  return errors


def trim_resume_state() -> int:
  """What jobs that ended before QA-Board trimmed it (queue.without_resume_state) needed to resume"""
  from .queue import FINISHED, RESUME_KEYS
  count = rows_changed(db_session.execute(text("""
    UPDATE jobs SET progress = progress - CAST(:keys AS text[])
    WHERE status = ANY(:finished) AND jsonb_exists_any(progress, CAST(:keys AS text[]))
  """), {"keys": list(RESUME_KEYS), "finished": list(FINISHED)}))
  db_session.commit()
  return count


def wait_for_older_transactions(connection, report: Reporter) -> bool:
  """
  VACUUM FULL copies the deleted rows that an open transaction could still see: it would lock the tables, and free nothing.
  Those are the transactions from before the deletions that write, in any database of the PostgreSQL server (our snapshots
  start at the oldest), and the snapshots of this database's other sessions. False when they don't end in time.
  """
  marker = connection.execute(text("SELECT txid_current()")).scalar()
  deadline = time.monotonic() + MAX_WAIT
  waiting = False
  while not connection.execute(text("""
    SELECT txid_snapshot_xmin(txid_current_snapshot()) > :marker AND NOT EXISTS (
      SELECT 1 FROM pg_stat_activity
      WHERE datname = current_database() AND pid <> pg_backend_pid() AND backend_xmin IS NOT NULL
        AND age(backend_xmin) >= age(CAST(CAST(:xid AS text) AS xid))
    )"""), {"marker": marker, "xid": marker % 2**32}).scalar():
    if report.should_stop() or time.monotonic() > deadline:
      return False
    if not waiting:
      report.log("Waiting for transactions that started before the deletions: until they end, the space can't be given back")
      waiting = True
    time.sleep(POLL)
  return True


def vacuum(tables, full: bool, report: Reporter):
  """VACUUM runs outside of transactions, on a connection of its own"""
  end_transaction(db_session)  # our own locks on those tables
  with engine.connect().execution_options(isolation_level='AUTOCOMMIT') as connection:
    if full and not wait_for_older_transactions(connection, report):
      if report.should_stop():
        return
      report.error('other', "Could not give the space back to the disk: a transaction from before the deletions is still open, in this database or another one of the same PostgreSQL server. Start this job again later.")
      full = False
    connection.execute(text(f"SET lock_timeout = '{LOCK_TIMEOUT}'"))
    try:
      for table in tables:
        assert table in TABLES
        if report.should_stop():
          return
        try:
          connection.execute(text(f"VACUUM ({'FULL, ' if full else ''}ANALYZE) {table}"))
        except Exception as e:
          reason = str(getattr(e, 'orig', e)).strip().splitlines()[0]
          if full:
            report.error('other', f"Could not compact {table}, it's unchanged: {reason}")
          else:
            report.log(f"Could not vacuum {table}, PostgreSQL will do it later: {reason}", level='warning')
    finally:
      connection.execute(text("RESET lock_timeout"))


def run(params: dict, report: Reporter):
  from ..quotas import human
  dry_run = params['dry_run']
  own_id = getattr(report, 'job_id', None)
  if 'bytes_before' not in report.progress:
    report.set(bytes_before=database_size.table_bytes(TABLES))
  scans = scans_to_delete(params['keep_scans']) if params['delete_scans'] else []
  if dry_run:
    rows = db_session.execute(text("SELECT count(*) FROM storage_scan_entries WHERE scan_id = ANY(:scans)"), {"scans": scans}).scalar() if scans else 0
    report.set(scans_deleted=len(scans), scan_rows=rows)
  for scan_id in scans if not dry_run else []:
    if not delete_scan(scan_id, report):
      return
    report.add(scans_deleted=1)
  if params['delete_scans']:
    report.log(f"{len(scans)} old scans {'to delete' if dry_run else 'deleted'}, with {report.progress.get('scan_rows', 0):,} rows")

  if params['delete_jobs']:
    ids = [i for (i,) in jobs_to_delete(params['jobs_older_than'], scans, own_id).order_by(Job.id)]
    end_transaction(db_session)
    if dry_run:
      errors = db_session.query(JobError.id).filter(JobError.job_id.in_(jobs_to_delete(params['jobs_older_than'], scans, own_id))).count()
      report.set(jobs_deleted=len(ids), job_errors=errors)
    else:
      for start in range(0, len(ids), JOBS_PER_DELETE):
        if report.should_stop():
          return
        chunk = ids[start:start + JOBS_PER_DELETE]
        errors = delete_jobs(chunk)
        db_session.commit()
        report.add(jobs_deleted=len(chunk), job_errors=errors)
      trim_resume_state()
    report.log(f"{len(ids)} old jobs {'to delete' if dry_run else 'deleted'}, with {report.progress.get('job_errors', 0):,} errors")
  if dry_run or report.should_stop():
    db_session.rollback()
    return

  tables = list(TABLES)
  full = params['compact']
  if full:
    report.log("Giving the space back to the disk: scans' results and jobs can't be read while their tables are rewritten")
    if Job.query.filter(Job.kind == 'scan_storage', Job.status == 'running').first():
      report.log("A scan of the storage is running: its table isn't compacted, start this job again after it", level='warning')
      tables.remove('storage_scan_entries')
  vacuum(tables, full, report)
  after = database_size.table_bytes(TABLES)
  db_session.commit()
  freed = max(0, report.progress['bytes_before'] - after)
  report.set(bytes_after=after, database_bytes_freed=freed)
  report.log(f"The database's files are {human(freed)} smaller: scans and jobs take {human(after)}")
  if not full and (report.progress.get('scan_rows') or report.progress.get('job_errors')):
    report.log("The space of what was deleted is reused by new rows. To give it back to the disk, start this job with \"Give the space back to the disk\".")
