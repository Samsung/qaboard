"""
Settings changed from the admin panel. The environment overrides them, see backend/settings.py.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import Integer, String, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


class Setting(Base):
  __tablename__ = 'settings'

  key: Mapped[str] = mapped_column(String(), primary_key=True)
  # {"value": ...}: JSONB columns can't hold a bare `null` distinctly from SQL NULL
  value: Mapped[Any] = mapped_column(JSONB(), nullable=False)
  updated_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow, onupdate=clock.utcnow)
