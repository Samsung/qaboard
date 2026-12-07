"""
New runs counted per account and month, for the limits admins set per person (backend/limits.py). In the database:
a count that lasts a month can't depend on Redis keeping a key, nor be counted apart by each process.
"""
from sqlalchemy import Column, BigInteger, String

from backend.models import Base


class RunCounter(Base):
  """How many runs a subject (`user:<id>`) created in a period (`2026-12`, UTC). Small: a row per counted person and month."""
  __tablename__ = 'run_counters'
  subject = Column(String(), primary_key=True)
  period = Column(String(), primary_key=True)
  count = Column(BigInteger, nullable=False, default=0, server_default='0')
