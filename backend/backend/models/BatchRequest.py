"""
Batches that people asked for and that an agent of their project runs (`qa agent`, docs/design/batch-agents.md):
a row per request, for agents to claim. What users see of it is the batch's submission (backend/submissions.py).
"""
import datetime
from typing import Any

from sqlalchemy import Integer, String, Text, DateTime, ForeignKey, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend import clock
from backend.database import Base


class BatchRequest(Base):
  __tablename__ = 'batch_requests'
  __table_args__ = (Index('ix_batch_requests_status_created_at', 'status', 'created_at'),)

  # the command id of the batch's submission
  id: Mapped[str] = mapped_column(String(), primary_key=True)
  project_id: Mapped[str] = mapped_column(String(), nullable=False, index=True)
  batch_id: Mapped[int] = mapped_column(Integer, ForeignKey('batches.id', ondelete='CASCADE'), nullable=False)
  hexsha: Mapped[str] = mapped_column(String(), nullable=False)
  # waiting, claimed, running, done, failed, stopped, expired (backend/agents.py)
  status: Mapped[str] = mapped_column(String(), nullable=False, default='waiting')
  # what the agent needs to run it: {batch_label, batches, platform, tuning_search, overwrite}. No command, no file.
  request: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict)
  requested_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  # the agent's token, once claimed: only it reports on the request, with the claim's id
  agent_token_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('tokens.id', ondelete='SET NULL'), nullable=True)
  agent: Mapped[str | None] = mapped_column(String(), nullable=True)
  claim_id: Mapped[str | None] = mapped_column(String(), nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  claimed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  reported_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
  # why it failed, was refused by the agent or expired, for people
  message: Mapped[str | None] = mapped_column(Text(), nullable=True)
  # the end of the driver's output
  log: Mapped[str | None] = mapped_column(Text(), nullable=True)
  # an automated tuning's search so far (the journal `qa optimize` resumes from), as its agent last sent it: the next
  # request of the same tuning starts from it, on any agent
  journal: Mapped[str | None] = mapped_column(Text(), nullable=True)
