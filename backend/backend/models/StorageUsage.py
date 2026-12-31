"""
How much storage runs use, per batch and per user: what users see in "Storage usage", without adding up millions of
runs at each page load. Kept up to date by the jobs worker, see backend/storage_usage.py.
Live runs count with their size; deleted runs with what's left of their files.
"""
import datetime

from backend import clock

from sqlalchemy import BigInteger, Integer, String, Text, DateTime, ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


# what a quota's usage adds up (quotas.COUNTED)
QUOTA_BYTES = ['bytes', 'bucket_bytes', 'deleted_bytes', 'deleted_bucket_bytes']


class StorageUsage(Base):
  __tablename__ = 'storage_usage'

  batch_id: Mapped[int] = mapped_column(Integer, ForeignKey('batches.id', ondelete='CASCADE'), primary_key=True)
  # who ran them: the account that sent them when the server knows it (Output.data.submitted_by), else who they say
  # (Output.data.user), '' if unknown
  user_name: Mapped[str] = mapped_column(String(), primary_key=True)
  # copied from the batch and its commit, to filter and sort without joins
  project_id: Mapped[str] = mapped_column(String(), nullable=False)
  ci_commit_id: Mapped[int] = mapped_column(Integer, nullable=False)
  hexsha: Mapped[str] = mapped_column(String(), nullable=False)
  branch: Mapped[str | None] = mapped_column(String(), nullable=True)
  batch_label: Mapped[str] = mapped_column(String(), nullable=False)
  nb_runs: Mapped[int] = mapped_column(Integer, nullable=False)
  bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
  # the folder that contains all these runs: where users find them on disk, and what quota alerts mention
  folder: Mapped[str | None] = mapped_column(Text(), nullable=True)
  # Runs deleted from QA-Board: soft deletes leave some files (manifests, files the manifests don't list...).
  # What's left is measured when they're deleted (Output.data.storage_left), older ones aren't measured yet.
  deleted_runs: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
  deleted_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default='0')
  deleted_unmeasured: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
  # Of these, what is in the bucket the project connected itself (quotas count it apart from the server's storage):
  # live runs (part of `bytes`), and what deleted runs left there (not part of `deleted_bytes`, which is the server's disk)
  bucket_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default='0')
  deleted_bucket_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default='0')
  last_run_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)

  __table_args__ = (
    # A big project, or a user of a big server, has 10 000s of rows all over the table: what quotas, totals and
    # leaderboards sum is read from these indexes alone
    Index('ix_storage_usage_user_projects', 'user_name', 'project_id', 'ci_commit_id', postgresql_include=['nb_runs', *QUOTA_BYTES]),
    Index('ix_storage_usage_project_users', 'project_id', 'user_name', postgresql_include=QUOTA_BYTES),
    # how many commits and batches there are (storage_usage.LIVE_BY_COMMIT)
    Index('ix_storage_usage_commit_batches', 'ci_commit_id', 'batch_id', postgresql_include=['project_id', 'nb_runs']),
    # when the numbers were updated: the latest
    Index('ix_storage_usage_updated_at', 'updated_at'),
    # folder LIKE '/algo/x/%', whatever the database's collation
    Index('ix_storage_usage_folder', 'folder', postgresql_ops={'folder': 'text_pattern_ops'}),
  )
