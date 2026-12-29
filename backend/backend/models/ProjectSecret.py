"""
Secrets a project's owners (or a folder's) keep in QA-Board for its integrations: a webhook's key, a Jenkins job's
trigger token (backend/project_secrets.py, docs/rfcs/project-integrations-and-secrets.md). Integrations name them
`${secrets.NAME}`; the server sends their value, only to the hosts listed, never back to the browser.
"""
import datetime
from typing import Any

from sqlalchemy import Integer, String, Text, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend import clock
from backend.database import Base


class ProjectSecret(Base):
  __tablename__ = 'project_secrets'
  __table_args__ = (UniqueConstraint('scope', 'name', name='project_secrets_scope_name'),)

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # a project, or a folder of projects: its projects use it, unless they have one of the same name
  scope: Mapped[str] = mapped_column(String(), nullable=False, index=True)
  # UPPER_SNAKE, as integrations name it: ${secrets.NAME}
  name: Mapped[str] = mapped_column(String(), nullable=False)
  # backend/encryption.py: never sent back, not even to admins
  value_encrypted: Mapped[str] = mapped_column(Text(), nullable=False)
  # the exact hosts the value may be sent to: ["jenkins.example.com"]
  hosts: Mapped[list[Any]] = mapped_column(JSONB(), nullable=False, default=list)
  note: Mapped[str | None] = mapped_column(Text(), nullable=True)
  created_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  updated_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  last_used_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  last_used_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
