"""
Security events: sign-ins, tokens, admin changes... Written with backend/audit.py, in the same transaction as the change.
They never contain secrets.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import BigInteger, Integer, String, DateTime, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.public_ids import public_id_column


class AuditEvent(Base):
  __tablename__ = 'audit_events'

  id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow, index=True)
  # user, token, system (e.g. the qaboard-admin CLI), anonymous
  actor_kind: Mapped[str] = mapped_column(String(), nullable=False)
  # no foreign keys: events outlive the users and tokens they mention
  actor_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
  actor_token_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
  actor_label: Mapped[str | None] = mapped_column(String(), nullable=True)
  ip: Mapped[str | None] = mapped_column(String(), nullable=True)
  user_agent: Mapped[str | None] = mapped_column(String(), nullable=True)
  # e.g. auth.login, token.create, user.update
  action: Mapped[str] = mapped_column(String(), nullable=False)
  target_type: Mapped[str | None] = mapped_column(String(), nullable=True)
  target_id: Mapped[str | None] = mapped_column(String(), nullable=True)
  target_label: Mapped[str | None] = mapped_column(String(), nullable=True)
  project_id: Mapped[str | None] = mapped_column(String(), nullable=True)
  # {field: {"from": ..., "to": ...}}
  changes: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  meta: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')

  __table_args__ = (
    Index('ix_audit_events_actor_user_id', 'actor_user_id'),
    Index('ix_audit_events_target', 'target_type', 'target_id'),
    Index('ix_audit_events_action', 'action'),
    # who did things, by a part of their name (api/audit_log.py: by_actor), newest first
    Index('ix_audit_events_actor_label', 'actor_label', 'id'),
    # projects' audit logs: a project and its subprojects (LIKE 'a/b/%'), newest first
    Index('ix_audit_events_project', 'project_id', 'id', postgresql_ops={'project_id': 'text_pattern_ops'}),
  )
