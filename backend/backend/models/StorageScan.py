"""
Storage scans: what's on disk in the projects' storage, folder by folder, with who owns it, and what QA-Board knows
about it (runs, batches, artifacts, exports) or not. Admins explore them (Admin > Storage > Scans) to find and delete
untracked files, users see the untracked files they own. See backend/jobs/scan.py.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import Integer, BigInteger, String, Text, DateTime, Boolean, ForeignKey, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


class StorageScan(Base):
  __tablename__ = 'storage_scans'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  job_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
  # the folders scanned
  roots: Mapped[list[Any]] = mapped_column(JSONB(), nullable=False, default=list, server_default='[]')
  # running, done, failed, cancelled
  status: Mapped[str] = mapped_column(String(), nullable=False, default='running', server_default='running')
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  finished_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  # {"by_kind": {kind: {bytes, files, entries}}, "by_owner": {owner: {kind: bytes}}, "bytes", "files", "dirs", "errors"}
  totals: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  # entries smaller than this are summed up in their parent
  min_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default='0')


class StorageScanEntry(Base):
  """A folder (or a big file) and everything in it"""
  __tablename__ = 'storage_scan_entries'

  scan_id: Mapped[int] = mapped_column(Integer, ForeignKey('storage_scans.id', ondelete='CASCADE'), primary_key=True)
  path: Mapped[str] = mapped_column(Text(), primary_key=True)
  parent: Mapped[str | None] = mapped_column(Text(), nullable=True)
  name: Mapped[str] = mapped_column(Text(), nullable=False)
  depth: Mapped[int] = mapped_column(Integer, nullable=False)
  is_dir: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
  # run, deleted_run, untracked_run, batch, artifacts, deleted_artifacts, export, untracked_export, folder, file
  kind: Mapped[str] = mapped_column(String(), nullable=False)
  bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
  files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
  # the newest modification inside: what's old is a good candidate for deletion
  newest_mtime: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  # who owns the files inside: {"alice": 1234, ...}, the biggest first, and the folder's own owner
  owners: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  owner: Mapped[str | None] = mapped_column(String(), nullable=True)
  # how much of it is of each kind: {"run": 123, "untracked_run": 456...}
  kinds: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  # what QA-Board knows: {"output_id"}, {"batch_id"}, {"commit_id"}, {"export_id"}, {"project_id"}...
  ref: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  # what was summed up here instead of their own entries: {"bytes", "files", "entries"}
  small: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  # deleted (or tracked as an export...) from the scan's page, after the scan
  action: Mapped[str | None] = mapped_column(String(), nullable=True)

  __table_args__ = (
    Index('ix_storage_scan_entries_parent', 'scan_id', 'parent', text('bytes DESC')),
    Index('ix_storage_scan_entries_kind', 'scan_id', 'kind', text('bytes DESC')),
    Index('ix_storage_scan_entries_owner', 'scan_id', 'owner'),
  )
