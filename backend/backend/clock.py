"""
The time in UTC, as the naive datetimes the database columns store.

`datetime.datetime.utcnow()` and `utcfromtimestamp()` are deprecated since Python 3.12.
"""
import datetime
from typing import Optional


def utcnow() -> datetime.datetime:
  return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def utcfromtimestamp(timestamp: float) -> datetime.datetime:
  return datetime.datetime.fromtimestamp(timestamp, datetime.timezone.utc).replace(tzinfo=None)


def iso(date: Optional[datetime.datetime]) -> Optional[str]:
  """One of these dates in our answers. Those with a time zone: tokens.iso, storage_usage.iso"""
  return f"{date.isoformat()}Z" if date else None
