"""
What each user stores in each project: backend/storage_totals.py says how triggers on storage_usage keep it up to date. The
migration d5f7b9c1e3a6 creates it on existing databases (and fills it): keep both the same, since new databases get the
table from this model (Base.metadata.create_all).
"""
from sqlalchemy import BigInteger, String, DDL, Index, event
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.storage_totals import sync_sql
from .StorageUsage import StorageUsage


class StorageTotal(Base):
  """What a statement changed in what a user stores in a project, or the sum of several: the total is the sum of the rows"""
  __tablename__ = 'storage_totals'
  id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
  project_id: Mapped[str] = mapped_column(String(), nullable=False)
  user_name: Mapped[str] = mapped_column(String(), nullable=False)
  runs: Mapped[int] = mapped_column(BigInteger, nullable=False)
  bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
  deleted_runs: Mapped[int] = mapped_column(BigInteger, nullable=False)
  deleted_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
  deleted_unmeasured: Mapped[int] = mapped_column(BigInteger, nullable=False)
  server: Mapped[int] = mapped_column(BigInteger, nullable=False)
  bucket: Mapped[int] = mapped_column(BigInteger, nullable=False)

  __table_args__ = (
    Index('ix_storage_totals_project_users', 'project_id', 'user_name'),
    Index('ix_storage_totals_user_name', 'user_name'),
  )


# create_all creates storage_usage first: the triggers are on it
StorageTotal.__table__.add_is_dependent_on(StorageUsage.__table__)
event.listen(StorageTotal.__table__, 'after_create', DDL(sync_sql().replace('%', '%%')))
