"""
Usage events: what people do in the web app and with the `qa` CLI, sent by those clients (backend/usage.py).
Never written by the server on its own: server-side, people and automation look alike. Kept forever: it's small.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import BigInteger, Integer, String, Boolean, DateTime, Index, DDL, event, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


class UsageEvent(Base):
  __tablename__ = 'usage_events'

  id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
  # when it happened, as the client says, clamped close to when we received it
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  received_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # webapp, cli
  source: Mapped[str] = mapped_column(String(), nullable=False)
  # snake_case, e.g. page_view, cli_command: see docs/design/usage-analytics.md
  event: Mapped[str] = mapped_column(String(), nullable=False)
  # no foreign key: events outlive accounts
  user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
  # as known at the time, or what the CLI says it runs as when it sends no token
  user_name: Mapped[str | None] = mapped_column(String(), nullable=True)
  # false when the CLI said who it was without a token
  verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default='true')
  # the browser's or machine's random id, to count distinct anonymous clients
  client_id: Mapped[str | None] = mapped_column(String(), nullable=True)
  # repo/subproject, when the event is about a project
  project_id: Mapped[str | None] = mapped_column(String(), nullable=True)
  properties: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')

  __table_args__ = (
    Index('ix_usage_events_created_at', 'created_at'),
    Index('ix_usage_events_user_created', 'user_id', 'created_at'),
    Index('ix_usage_events_user_name_created', 'user_name', 'created_at'),
    Index('ix_usage_events_project_created', 'project_id', 'created_at'),
    Index('ix_usage_events_event_created', 'event', 'created_at'),
    # the CLI's events without a token, apart in Admin > Usage (usage.by_person). Created by the migration a6010756bb8c.
    Index('ix_usage_events_unverified_created', 'created_at', postgresql_where=text('user_id IS NULL AND user_name IS NOT NULL')),
  )


# How many (user_id, user_name) pairs there are, for the dashboard's GROUP BY user_id, user_name: PostgreSQL would
# guess millions from each column alone. Created by the migration a6010756bb8c on existing databases.
event.listen(UsageEvent.__table__, 'after_create', DDL(
  "CREATE STATISTICS IF NOT EXISTS usage_events_user_id_user_name (ndistinct) ON user_id, user_name FROM usage_events"))
