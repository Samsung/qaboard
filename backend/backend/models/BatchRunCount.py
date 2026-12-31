"""
How many runs each batch has per status: backend/run_counts.py says how triggers on outputs keep it up to date. The
migrations c7e9a1b3d5f8 and 4b19e7d2a6c5 create it on existing databases (and fill it): keep both the same, since new databases get the
table from this model (Base.metadata.create_all).
"""
import datetime
import decimal

from sqlalchemy import BigInteger, DateTime, Integer, Numeric, DDL, event
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.run_counts import sync_sql
from .Output import Output


class BatchRunCount(Base):
  """What a statement changed in a batch's runs, or the sum of several: the batch's counts are the sum of its rows"""
  __tablename__ = 'batch_run_counts'
  id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
  # not a foreign key: checking it would lock the batch each time a run changes
  batch_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
  runs: Mapped[int] = mapped_column(Integer, nullable=False)
  valid: Mapped[int] = mapped_column(Integer, nullable=False)
  pending: Mapped[int] = mapped_column(Integer, nullable=False)
  running: Mapped[int] = mapped_column(Integer, nullable=False)
  failed: Mapped[int] = mapped_column(Integer, nullable=False)
  missed: Mapped[int] = mapped_column(Integer, nullable=False)
  deleted: Mapped[int] = mapped_column(Integer, nullable=False)
  # a sum of 64-bit hashes
  fingerprint: Mapped[decimal.Decimal] = mapped_column(Numeric, nullable=False)
  # the runs that started between the two, and that the counts say everything of: rows from before have none
  plain: Mapped[int] = mapped_column(Integer, nullable=False, server_default='0')
  first_started: Mapped[datetime.datetime | None] = mapped_column(DateTime)
  last_started: Mapped[datetime.datetime | None] = mapped_column(DateTime)


# create_all creates outputs first: the triggers are on it
BatchRunCount.__table__.add_is_dependent_on(Output.__table__)
event.listen(BatchRunCount.__table__, 'after_create', DDL(sync_sql().replace('%', '%%')))
