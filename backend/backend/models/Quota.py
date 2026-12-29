"""
Storage quotas: limits in bytes on what a project, a group of projects, a user, or a user in a project stores.
Logic, who sets what and how limits combine: backend/quotas.py; design: docs/design/storage-quotas.md.
"""
import datetime

from backend import clock

from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import BigInteger, Integer, String, Text, DateTime, ForeignKey, UniqueConstraint, Index

from backend.database import Base
from backend.public_ids import public_id_column


class StorageQuota(Base):
  """One limit. Without a row, the most specific default applies (a row whose scope is a group or `*`)."""
  __tablename__ = 'storage_quotas'
  __table_args__ = (UniqueConstraint('subject', 'scope', 'user_name', 'place', name='uq_storage_quotas_subject'),)

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()
  # project: each project `scope` names (a project id: that project; `team/` or `*`: the default of each project there)
  # group:   the sum of the projects under `scope` (`team/`, or `*` for the server)
  # user:    what `user_name` stores in all projects (`*`: the default for each user); scope is ''
  # member:  what `user_name` stores in the project `scope` (`*`: the default for each of its users; with a scope
  #          `team/` or `*`: the default for each user of each project there)
  subject: Mapped[str] = mapped_column(String(), nullable=False)
  scope: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')
  user_name: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')
  # server: the storage the server provides (its disk, the buckets admins connected for a group or all projects)
  # bucket: the bucket the project connected itself
  place: Mapped[str] = mapped_column(String(), nullable=False, default='server', server_default='server')
  # NULL: no limit, whatever the defaults say
  limit_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
  note: Mapped[str] = mapped_column(Text(), nullable=False, default='', server_default='')
  updated_by: Mapped[str | None] = mapped_column(String(), nullable=True)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)


class StorageAdmission(Base):
  """
  What a running run was allowed to send and storage_usage doesn't count yet. Kept by quotas.admit; once the run
  ended, it moves to storage_received (quotas.settle), in the transaction where storage_usage counts the run.
  """
  __tablename__ = 'storage_admissions'

  output_id: Mapped[int] = mapped_column(Integer, ForeignKey('outputs.id', ondelete='CASCADE'), primary_key=True)
  project_id: Mapped[str] = mapped_column(String(), nullable=False)
  user_name: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')
  server_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default='0')
  bucket_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default='0')
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)

  __table_args__ = (Index('ix_storage_admissions_project', 'project_id'), Index('ix_storage_admissions_user', 'user_name'))


class StorageReceived(Base):
  """
  What the server let an ended run store, in bytes: what it was allowed to send (moved from storage_admissions by
  quotas.settle), or what the server measured after it deleted some of the run's files (quotas.measured). A run counts
  for at least this much, whatever size it says (Output.data.storage is the client's): storage_usage.AGGREGATE.
  Not on the run's row: requests save Output.data whole, they would overwrite it with what they read before.
  """
  __tablename__ = 'storage_received'

  output_id: Mapped[int] = mapped_column(Integer, ForeignKey('outputs.id', ondelete='CASCADE'), primary_key=True)
  server_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default='0')
  bucket_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default='0')
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)


class QuotaRequest(Base):
  """Someone asks for a bigger quota: owners decide for their project's users, admins for the rest"""
  __tablename__ = 'quota_requests'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()
  user_id: Mapped[int] = mapped_column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
  user = relationship("User", foreign_keys=[user_id])
  # the quota asked for: like StorageQuota's
  subject: Mapped[str] = mapped_column(String(), nullable=False)
  scope: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')
  user_name: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')
  place: Mapped[str] = mapped_column(String(), nullable=False, default='server', server_default='server')
  requested_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
  message: Mapped[str] = mapped_column(Text(), nullable=False, default='', server_default='')
  # pending, approved, denied, cancelled
  status: Mapped[str] = mapped_column(String(), nullable=False, default='pending', server_default='pending', index=True)
  granted_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
  answer: Mapped[str] = mapped_column(Text(), nullable=False, default='', server_default='')
  decided_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  decided_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)


class QuotaAlert(Base):
  """
  A storage quota that is nearly full or full, and that we emailed about (backend/quota_alerts.py): a row while it
  stays at that level, so that the email is sent once.
  """
  __tablename__ = 'quota_alerts'
  # project, user or group, with the project id, the user name or the group (`team/`, `*`)
  subject: Mapped[str] = mapped_column(String(), primary_key=True)
  subject_id: Mapped[str] = mapped_column(String(), primary_key=True)
  # server or bucket
  place: Mapped[str] = mapped_column(String(), primary_key=True)
  # warning or full
  level: Mapped[str] = mapped_column(String(), nullable=False)
  sent_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False)
