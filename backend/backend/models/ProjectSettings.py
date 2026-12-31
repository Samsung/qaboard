"""
What a project's owners set from its Admin pages in the web app (docs/rfcs/project-admin.md): today the quality
gate's project rules. Not in projects.data: every viewer reads it, and pushes to the reference branch replace parts
of it.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import Integer, String, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


class ProjectSettings(Base):
  __tablename__ = 'project_settings'

  # the project's id: settings are per project, not inherited from parent folders like access.
  # Except `retention` and `retention_override`: subprojects inherit them (backend/retention.py)
  project_id: Mapped[str] = mapped_column(String(), primary_key=True)
  # {"gate": {"rules": [...], "max_failed_runs": 0, "require_bit_accuracy": false, "on_looser_rules": "warn"}}
  # and only when set: "max_missed_runs", "expect_batches"
  data: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  # per section, who changed it last: {"gate": {"at": "...Z", "by": "alice", "by_id": 3}}
  updated: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  updated_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow, onupdate=clock.utcnow)
