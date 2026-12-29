"""
New runs counted per account and month, for the limits admins set per person (backend/limits.py). In the database:
a count that lasts a month can't depend on Redis keeping a key, nor be counted apart by each process.
"""
from sqlalchemy import BigInteger, String
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


class RunCounter(Base):
  """How many runs a subject (`user:<id>`) created in a period (`2026-12`, UTC). Old months are deleted (limits.clean_up)."""
  __tablename__ = 'run_counters'
  subject: Mapped[str] = mapped_column(String(), primary_key=True)
  period: Mapped[str] = mapped_column(String(), primary_key=True)
  count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default='0')
