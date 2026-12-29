"""
Server jobs: long maintenance tasks started by admins or by schedules, e.g. hard-deleting the runs users deleted.
The database is the queue: workers (`qaboard-admin jobs worker`) claim queued jobs, and save their progress,
logs and errors here, so the web app can show them. See backend/jobs/.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import BigInteger, Integer, String, Text, Boolean, DateTime, ForeignKey, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.public_ids import public_id_column


class Job(Base):
  __tablename__ = 'jobs'

  id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()
  # what it does, see backend/jobs/kinds.py: hard_delete, garbage_collect
  kind: Mapped[str] = mapped_column(String(), nullable=False)
  # what admins asked for, validated by the job's kind (e.g. projects, dates, dry_run)
  params: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  # queued, running, done, done_with_errors, failed (crashed), cancelled
  status: Mapped[str] = mapped_column(String(), nullable=False, default='queued', server_default='queued')
  # counters, e.g. {"runs_deleted": 10, "errors": {"permission": 2}}
  progress: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  # the latest lines of the job's log: [{"at", "level", "message"}]
  log: Mapped[list[Any]] = mapped_column(JSONB(), nullable=False, default=list, server_default='[]')
  # why it failed, when it crashed
  error: Mapped[str | None] = mapped_column(Text(), nullable=True)

  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # who asked: an admin, or a schedule (created_by_label is the schedule's name)
  created_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  created_by_label: Mapped[str | None] = mapped_column(String(), nullable=True)
  schedule_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('job_schedules.id', ondelete='SET NULL'), nullable=True)

  started_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  finished_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  # running jobs whose worker stopped sending heartbeats are queued again
  heartbeat_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  worker: Mapped[str | None] = mapped_column(String(), nullable=True)
  attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
  cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default='false')

  __table_args__ = (
    Index('ix_jobs_status', 'status'),
    Index('ix_jobs_schedule_id', 'schedule_id'),
  )


class JobError(Base):
  """What a job could not do, e.g. a folder it could not delete: one row each, so admins can see and fix them all."""
  __tablename__ = 'job_errors'

  id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
  job_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('jobs.id', ondelete='CASCADE'), nullable=False)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # permission, unsafe_path, git, database, other
  kind: Mapped[str] = mapped_column(String(), nullable=False)
  message: Mapped[str] = mapped_column(Text(), nullable=False)
  project_id: Mapped[str | None] = mapped_column(String(), nullable=True)
  batch_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
  output_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
  path: Mapped[str | None] = mapped_column(Text(), nullable=True)
  # who owns the file that could not be deleted: who can fix it
  owner: Mapped[str | None] = mapped_column(String(), nullable=True)

  __table_args__ = (
    Index('ix_job_errors_job_id_kind', 'job_id', 'kind'),
  )


class JobSchedule(Base):
  """Jobs started on a schedule, like cron jobs, e.g. every night: hard-delete the runs deleted over a month ago."""
  __tablename__ = 'job_schedules'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  name: Mapped[str] = mapped_column(String(), nullable=False)
  kind: Mapped[str] = mapped_column(String(), nullable=False)
  params: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  # 5 fields: minute hour day-of-month month day-of-week, e.g. "0 2 * * *", in `timezone`
  cron: Mapped[str] = mapped_column(String(), nullable=False)
  timezone: Mapped[str] = mapped_column(String(), nullable=False, default='UTC', server_default='UTC')
  enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default='true')
  # in UTC, computed from cron when it's saved and after each run
  next_run_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  last_run_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  last_job_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
  # e.g. "skipped: the previous run was still running"
  last_message: Mapped[str | None] = mapped_column(Text(), nullable=True)

  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow, onupdate=clock.utcnow)
  updated_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)


class JobWorker(Base):
  """Workers say they're alive, so admins know jobs will run"""
  __tablename__ = 'job_workers'

  id: Mapped[str] = mapped_column(String(), primary_key=True)  # hostname:pid
  started_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  seen_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  job_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
  version: Mapped[str | None] = mapped_column(String(), nullable=True)
