"""
Runs the jobs: `qaboard-admin jobs worker`, started by the backend's container next to the web server.

- Lanes: maintenance jobs (hard deletes, cleanups... they can take hours) run one at a time, users' jobs
  (kinds.INTERACTIVE, e.g. deleting their runs from "Storage usage") next to them, so users don't wait, and exports
  made later (kinds.EXPORTS), EXPORT_SLOTS at once: a long export doesn't hold back other people's, nor deletions.
- Housekeeping runs in a thread of its own, so long jobs don't hold it back: it queues again the jobs of dead workers,
  fails silent runs, starts the jobs of schedules when they're due, keeps the storage usage up to date
  (backend/storage_usage.py), and sums the batches' counts of runs (backend/run_counts.py)...
- Hourly, deletes old jobs' errors, what connected apps no longer need (oauth.clean_up), temporary tokens that
  expired a while ago (tokens.clean_up: one per image opened in a chat, one per CI job...) and the counts of people's
  runs in past months (limits.clean_up), and queues the deletion of the exports that expired (export_jobs.expire).
- Several workers can run (e.g. one per replica): the database decides who runs what.
- On SIGTERM (deploys), running jobs stop at their next check and are queued again: they resume later.
- A heartbeat says it's alive: if it's killed, its jobs are queued again after a few minutes (queue.STALE_AFTER).
- A thread of its own moves the files of runs that ended to their project's bucket (backend/bucket_moves.py): not
  slowed by long jobs, never slowing them.
- While the server is read-only (maintenance.read_only, backend/maintenance.py) it pauses: no job starts, running jobs
  stop at their next check and are queued again, housekeeping and file moves wait. Runs can't report then: they
  aren't failed for being silent until they could for QABOARD_SILENT_RUN_TIMEOUT_MINUTES.
"""
import os
import time
import signal
import logging
import socket
import datetime
import threading

from sqlalchemy import update, text

from ..database import db_session, engine
from ..models import Job, JobWorker, JobSchedule
from . import queue, alerts
from .. import agents, bucket_moves, git_refs, heartbeats, uploads, oauth, limits, maintenance, run_counts, storage_totals, tokens
from .. import config as server_config
from ..notifications import batches as batch_notifications
from .report import utcnow

logger = logging.getLogger(__name__)


HEARTBEAT_EVERY = 30  # seconds
PURGE_EVERY = 3600
USAGE_EVERY = 300
# the files uploads left when the server was killed: walking runs' folders isn't free
SWEEP_EVERY = 6 * 3600
# How often we check whether the server is read-only (maintenance.read_only)
READ_ONLY_EVERY = 5.0
# exports made later that run at once, in each worker
EXPORT_SLOTS = 3
# After an upgrade, the branches of the commits from before (git_refs.fill): how long at once between the other
# housekeeping, and how often we look for some once they're done
REFS_SECONDS = 10
REFS_EVERY = 60
# The batches' counts of runs (run_counts.compact) and what users store (storage_totals.compact): those that changed, and all of them
COUNTS_EVERY = 10
COUNTS_ALL_EVERY = 3600
USAGE_LOCK = 802_517  # pg_advisory_lock key: one worker at a time updates the storage usage
# Threads that use the database at once (loop()): the maintenance lane (the main thread), the interactive lane, the
# EXPORT_SLOTS export lanes, housekeeping, the file moves and the heartbeats
DB_THREADS = 5 + EXPORT_SLOTS
# `engine`'s pool in `qaboard-admin jobs worker` (scripts/admin.py): a connection per thread, + the one refresh_usage holds for its lock while
# housekeeping works through db_session. uwsgi's 4 + 1 would make threads wait for a connection (pool_timeout), then fail.
# The overflow (QABOARD_DB_MAX_OVERFLOW) still covers the metrics' thread. Count it in max_connections (services/db/qaboard.conf).
DB_POOL_SIZE = DB_THREADS + 1
# The worker schedules a nightly rebuild of the storage usage, and runs one if there was none. QABOARD_STORAGE_USAGE_AUTO=0 to manage it yourself.
USAGE_SCHEDULE = {"name": "Storage usage", "kind": "storage_usage", "cron": "17 3 * * *", "timezone": "UTC", "params": {}}
# And a daily update of users' groups, from LDAP and single sign-on (jobs/groups.py). QABOARD_GROUPS_SYNC_AUTO=0 to manage it yourself.
GROUPS_SCHEDULE = {"name": "Users' groups", "kind": "sync_groups", "cron": "41 4 * * *", "timezone": "UTC", "params": {}}


def storage_usage_auto() -> bool:
  return os.environ.get('QABOARD_STORAGE_USAGE_AUTO', '1') != '0'


def groups_sync_auto() -> bool:
  return os.environ.get('QABOARD_GROUPS_SYNC_AUTO', '1') != '0'


def input_dates_auto() -> bool:
  """The worker schedules the inputs' dates (jobs/input_dates.py). QABOARD_INPUT_DATES_AUTO=0 to manage it yourself"""
  return os.environ.get('QABOARD_INPUT_DATES_AUTO', '1') != '0'


class Worker:
  def __init__(self, poll_seconds: float = 5, echo=True):
    self.id = f"{socket.gethostname()}:{os.getpid()}"
    self.poll_seconds = poll_seconds
    self.echo = echo
    self.stop_event = threading.Event()
    self.running = {}  # lane (exports: "exports:<slot>") => job id
    self.purged_at = None
    self.usage_at = None
    self.refs_at = None  # when all the commits' branches were saved (time.monotonic())
    self.swept_at = None
    # run_counts.compact: when it last ran, when for all the batches (time.monotonic()), and the latest row it saw
    self.counts_at = None
    self.all_counts_at = None
    self.counts_since = {"runs": 0, "storage": 0}
    self.usage_since = utcnow() - datetime.timedelta(hours=1)
    self.mover = bucket_moves.Mover()
    # read-only mode: whether it was on when we last checked, when, and when we last saw it on (time.monotonic())
    self._read_only = (False, None)
    self.read_only_seen_at = None

  @property
  def job_id(self):
    """One of the jobs it runs (JobWorker.job_id)"""
    return next((job_id for _, job_id in sorted(self.running.items()) if job_id), None)

  def stopping(self) -> bool:
    return self.stop_event.is_set()

  def paused(self) -> bool:
    """Whether the server is read-only: then the worker changes nothing"""
    now = time.monotonic()
    value, checked_at = self._read_only
    if checked_at is None or now - checked_at >= READ_ONLY_EVERY:
      value = maintenance.read_only()
      if value and not self._read_only[0]:
        logger.info("worker %s: the server is read-only: jobs, housekeeping and file moves pause", self.id)
      elif not value and self._read_only[0]:
        logger.info("worker %s: the server isn't read-only anymore: jobs start again", self.id)
      self._read_only = (value, now)
    if value:
      self.read_only_seen_at = now
    return value

  def job_stopping(self) -> bool:
    """Running jobs stop, and are queued again, when the worker stops or the server becomes read-only"""
    return self.stopping() or self.paused()

  def fails_silent_runs(self) -> bool:
    """Runs couldn't report while the server was read-only: they get the time they'd have had after it"""
    if self.read_only_seen_at is None:
      return True
    return time.monotonic() - self.read_only_seen_at > server_config.silent_run_timeout_minutes * 60

  def stop(self, *args):
    if not self.stop_event.is_set():
      logger.info("worker %s: stopping, running jobs will be queued again", self.id)
    self.stop_event.set()

  def heartbeat(self):
    now = utcnow()
    with engine.begin() as connection:
      updated = connection.execute(update(JobWorker.__table__).where(JobWorker.__table__.c.id == self.id).values(seen_at=now, job_id=self.job_id)).rowcount
      if not updated:
        connection.execute(JobWorker.__table__.insert().values(id=self.id, started_at=now, seen_at=now, job_id=self.job_id, version=os.environ.get('QABOARD_VERSION')))
      job_ids = [i for i in self.running.values() if i]
      if job_ids:
        # also while a job does something long without reporting (e.g. deleting a huge folder)
        jobs = Job.__table__
        connection.execute(update(jobs).where(jobs.c.id.in_(job_ids), jobs.c.worker == self.id).values(heartbeat_at=now))

  def heartbeats(self):
    while not self.stop_event.wait(HEARTBEAT_EVERY):
      try:
        self.heartbeat()
      except Exception as e:
        logger.warning("worker %s: heartbeat failed: %s", self.id, e)
        alerts.capture_exception(e)

  def defaults(self):
    """
    What every server needs: the storage usage, rebuilt nightly, users' groups, and the inputs' dates; with an embeddings
    service, the inputs' smart search (jobs/index_inputs.py). Admins can change or disable the schedules.
    """
    from .. import embeddings
    from . import index_inputs, input_dates
    if embeddings.configured() and not JobSchedule.query.filter(JobSchedule.kind == 'index_inputs').first():
      queue.save_schedule(JobSchedule(), index_inputs.SCHEDULE)
      db_session.commit()
    if input_dates_auto() and not JobSchedule.query.filter(JobSchedule.kind == 'input_dates').first():
      queue.save_schedule(JobSchedule(), input_dates.SCHEDULE)
      db_session.commit()
    if groups_sync_auto() and not JobSchedule.query.filter(JobSchedule.kind == 'sync_groups').first():
      queue.save_schedule(JobSchedule(), GROUPS_SCHEDULE)
      db_session.commit()
    if not storage_usage_auto():
      return
    if not JobSchedule.query.filter(JobSchedule.kind == 'storage_usage').first():
      queue.save_schedule(JobSchedule(), USAGE_SCHEDULE)
      db_session.commit()
    if not Job.query.filter(Job.kind == 'storage_usage').first():
      try:
        queue.create('storage_usage', {}, label='first start')
        db_session.commit()
      except queue.Busy:
        db_session.rollback()

  def refresh_usage(self):
    """The storage usage of the commits with new runs. One worker at a time."""
    from .. import storage_usage
    now = utcnow()
    if self.usage_at and (now - self.usage_at).total_seconds() < USAGE_EVERY:
      return
    self.usage_at = now
    with engine.connect() as lock:
      if not lock.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": USAGE_LOCK}).scalar():
        return
      try:
        # the runs' end updates their commit too: a margin for clocks and slow transactions
        storage_usage.refresh_recent(self.usage_since - datetime.timedelta(minutes=2))
        self.usage_since = now
      finally:
        lock.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": USAGE_LOCK})

  def fill_refs(self):
    """The branches of the commits from before we saved them all"""
    started = time.monotonic()
    if self.refs_at is not None and started - self.refs_at < REFS_EVERY:
      return
    self.refs_at, filled = None, 0
    while time.monotonic() - started < REFS_SECONDS and not self.job_stopping():
      commits = git_refs.fill(db_session)
      filled += commits
      if not commits:
        self.refs_at = time.monotonic()
        break
    if filled:
      git_refs.analyze(db_session)
      logger.info("worker %s: saved the branches of %d commits%s", self.id, filled, '' if self.refs_at is None else ': all of them are', extra={"commits": filled})

  def compact_counts(self):
    """
    The batches' counts of runs, summed in a row per batch: lists read them (backend/run_counts.py). And what each user
    stores in each project (backend/storage_totals.py).
    """
    now = time.monotonic()
    if self.counts_at is not None and now - self.counts_at < COUNTS_EVERY:
      return
    self.counts_at = now
    if self.all_counts_at is None or now - self.all_counts_at >= COUNTS_ALL_EVERY:
      self.all_counts_at, self.counts_since = now, {"runs": 0, "storage": 0}
    self.counts_since["runs"] = run_counts.compact(db_session, self.counts_since["runs"], stopping=self.job_stopping)
    self.counts_since["storage"] = storage_totals.compact(db_session, self.counts_since["storage"], stopping=self.job_stopping)

  def housekeeping(self):
    if self.paused():
      return
    queue.requeue_stale()
    try:
      if self.fails_silent_runs():
        heartbeats.fail_silent_runs()
    except Exception as e:
      db_session.rollback()
      logger.warning("worker %s: could not fail the silent runs: %s", self.id, e)
    try:
      batch_notifications.fail_stale_sending(db_session)
    except Exception as e:
      db_session.rollback()
      logger.warning("worker %s: could not fail the notifications left sending: %s", self.id, e)
    try:
      # no agent is left to ask for them: here rather than only when agents ask
      agents.tell_expired(agents.expire_stale())
    except Exception as e:
      db_session.rollback()
      logger.warning("worker %s: could not expire the batches that wait for an agent: %s", self.id, e)
    queue.run_due_schedules()
    now = utcnow()
    if not self.purged_at or (now - self.purged_at).total_seconds() > PURGE_EVERY:
      queue.purge_old_errors(now)
      self.purged_at = now
      try:
        deleted = oauth.clean_up(now)
        db_session.commit()
        if any(deleted.values()):
          logger.info("worker %s: deleted what connected apps no longer need: %s", self.id, deleted, extra=deleted)
      except Exception as e:
        db_session.rollback()
        logger.warning("worker %s: could not clean up the connected apps' tokens: %s", self.id, e)
      try:
        deleted = tokens.clean_up(now)
        db_session.commit()
        if any(deleted.values()):
          logger.info("worker %s: deleted expired temporary tokens: %s", self.id, deleted, extra=deleted)
      except Exception as e:
        db_session.rollback()
        logger.warning("worker %s: could not delete the expired temporary tokens: %s", self.id, e)
      try:
        deleted = limits.clean_up()
        db_session.commit()
        if deleted:
          logger.info("worker %s: deleted %d counts of people's runs in past months", self.id, deleted)
      except Exception as e:
        db_session.rollback()
        logger.warning("worker %s: could not delete the counts of people's runs in past months: %s", self.id, e)
      try:
        # exports made later (backend/export_jobs.py): deleted once expired, failed if their job ended without them
        from .. import export_jobs
        expired = export_jobs.expire(now)
        if any(expired.values()):
          logger.info("worker %s: exports: %s", self.id, expired, extra={"exports": expired})
      except Exception as e:
        db_session.rollback()
        logger.warning("worker %s: could not expire the exports: %s", self.id, e)
    if not self.swept_at or (now - self.swept_at).total_seconds() > SWEEP_EVERY:
      self.swept_at = now
      try:
        if removed := uploads.remove_stale_temporary_files():
          logger.info("worker %s: removed %d files uploads left unfinished", self.id, removed)
      except Exception as e:
        logger.warning("worker %s: could not remove the files uploads left unfinished: %s", self.id, e)
    try:
      self.fill_refs()
    except Exception as e:
      db_session.rollback()
      logger.warning("worker %s: could not save the branches of commits: %s", self.id, e)
    try:
      self.compact_counts()
    except Exception as e:
      db_session.rollback()
      logger.warning("worker %s: could not sum the batches' counts of runs: %s", self.id, e)
    if storage_usage_auto():
      try:
        self.refresh_usage()
      except Exception as e:
        db_session.rollback()
        logger.warning("worker %s: could not update the storage usage", self.id, exc_info=True)
        alerts.capture_exception(e)

  def move_files(self) -> int:
    """The files of the runs that ended, to their project's bucket. Never raises"""
    if self.paused():
      return 0
    try:
      return self.mover.tick(stopping=self.job_stopping)
    except Exception as e:
      # e.g. the database restarts: we try again
      logger.warning("worker %s: could not move the files of runs that ended to their buckets", self.id, exc_info=True)
      alerts.capture_exception(e)
      return 0

  def files_loop(self):
    while not self.stopping():
      self.move_files()
      self.stop_event.wait(bucket_moves.POLL_EVERY)

  def run_next(self, lane: str) -> bool:
    """The next job of the lane (a slot of it: "exports:1"), if there's one. Returns whether a job ran."""
    if self.paused():
      return False
    job_id = queue.claim(self.id, lane=lane.split(':')[0])
    if job_id is None:
      return False
    self.running[lane] = job_id
    self.heartbeat()
    started = time.monotonic()
    try:
      status = queue.run(job_id, stopping=self.job_stopping, echo=self.echo)
      duration = time.monotonic() - started
      logger.log(logging.WARNING if status in ('failed', 'done_with_errors') else logging.INFO, "worker %s: job %d: %s in %.1fs", self.id, job_id, status, duration,
                 extra={"job_id": job_id, "status": status, "duration_s": round(duration, 3)})
    finally:
      self.running[lane] = None
      db_session.remove()
    return True

  def housekeeping_loop(self):
    while not self.stopping():
      try:
        self.housekeeping()
      except Exception as e:
        # e.g. the database restarts: we try again
        logger.error("worker %s: housekeeping failed, trying again", self.id, exc_info=True)
        alerts.capture_exception(e)
      finally:
        db_session.remove()
      self.stop_event.wait(self.poll_seconds)

  def tick(self, lanes=('maintenance', 'interactive', 'exports')):
    """The next job of each lane. Returns whether a job ran."""
    ran = False
    for lane in lanes:
      ran = self.run_next(lane) or ran
    return ran

  def lane_loop(self, lanes, once=False):
    while not self.stopping():
      try:
        if once:
          self.housekeeping()  # else in its own thread: housekeeping_loop
        ran = self.tick(lanes)
      except Exception as e:
        # e.g. the database restarts: we try again
        logger.error("worker %s: the loop failed, trying again", self.id, exc_info=True)
        alerts.capture_exception(e)
        db_session.remove()
        ran = False
      if once and not ran:
        break
      if not ran:
        self.stop_event.wait(self.poll_seconds)
    db_session.remove()

  def loop(self, once=False):
    """`once`: run what's queued and due, then return (e.g. from a cron job, or in tests), in this thread"""
    if threading.current_thread() is threading.main_thread():
      signal.signal(signal.SIGTERM, self.stop)
      signal.signal(signal.SIGINT, self.stop)
    self.heartbeat()
    beats = threading.Thread(target=self.heartbeats, daemon=True)
    beats.start()
    try:
      if not self.paused():
        self.defaults()
    except Exception as e:
      db_session.rollback()
      logger.warning("worker %s: could not create the default schedules", self.id, exc_info=True)
      alerts.capture_exception(e)
    logger.info("worker %s: waiting for jobs", self.id)
    try:
      if once:
        self.lane_loop(('maintenance', 'interactive', 'exports'), once=True)
        self.move_files()
      else:
        threads = [threading.Thread(target=self.lane_loop, args=(('interactive',),), daemon=True),
                   *(threading.Thread(target=self.lane_loop, args=((f'exports:{slot}',),), daemon=True) for slot in range(EXPORT_SLOTS)),
                   threading.Thread(target=self.housekeeping_loop, daemon=True),
                   threading.Thread(target=self.files_loop, daemon=True)]
        for thread in threads:
          thread.start()
        self.lane_loop(('maintenance',))
        for thread in threads:
          thread.join(timeout=120)
    finally:
      self.stop_event.set()
      try:
        with engine.begin() as connection:
          connection.execute(JobWorker.__table__.delete().where(JobWorker.__table__.c.id == self.id))
      except Exception:
        pass
