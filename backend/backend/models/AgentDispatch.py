"""
CI workflows that run a project's batches when no agent of its own is online (backend/agent_dispatch.py,
docs/design/batch-agents.md): one per project or folder, set by its owners.
"""
import datetime

from sqlalchemy import Integer, String, Text, DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from backend import clock
from backend.database import Base


class AgentDispatch(Base):
  __tablename__ = 'agent_dispatches'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # a project, or a folder of projects: like the agents' service accounts
  project: Mapped[str] = mapped_column(String(), nullable=False, unique=True)
  provider: Mapped[str] = mapped_column(String(), nullable=False, default='github')
  # the git host's web URL (https://github.com): github.com, or a GitHub host the admins configured
  host: Mapped[str] = mapped_column(String(), nullable=False)
  repo: Mapped[str] = mapped_column(String(), nullable=False)
  workflow: Mapped[str] = mapped_column(String(), nullable=False)
  ref: Mapped[str] = mapped_column(String(), nullable=False)
  # a token of the project's for the host, that starts the workflow. None: the server's own token for that host.
  secret_encrypted: Mapped[str | None] = mapped_column(Text(), nullable=True)
  created_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # the last time we started it, and what the host answered, for people
  dispatched_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  last_status: Mapped[str | None] = mapped_column(Text(), nullable=True)
