"""
Notifications sent when a `qa batch` command ends, e.g. an email when tuning started from QA-Board ends.

One row per `qa batch` command (its command_id). Runs remember the command that started them in
Output.data.root_command_id: runs started by nested `qa batch` commands (e.g. the steps of pipelines) keep the
command_id of the first one. When a run ends, we look for its command's notification (a lookup by a unique key):
if there is one and none of the command's runs are pending anymore, we send it. See backend/notifications/.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import Integer, String, Text, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base


class BatchNotification(Base):
  __tablename__ = 'batch_notifications'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  created_date: Mapped[datetime.datetime] = mapped_column(DateTime, default=clock.utcnow, nullable=False)
  # the `qa batch` command we wait for
  command_id: Mapped[str] = mapped_column(String(), nullable=False, unique=True)
  # only "email" for now
  channel: Mapped[str] = mapped_column(String(), nullable=False, default='email', server_default='email')
  user_name: Mapped[str | None] = mapped_column(String())
  recipient: Mapped[str | None] = mapped_column(String())

  ci_commit_id: Mapped[int] = mapped_column(Integer, ForeignKey('ci_commits.id', ondelete='CASCADE'), nullable=False, index=True)
  ci_commit = relationship("CiCommit")
  # the batch the command was started in. Runs of nested commands can be in other batches of the commit.
  batch_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('batches.id', ondelete='SET NULL'), nullable=True)
  batch = relationship("Batch")

  # waiting: until the command's runs end. sending -> sent | failed. cancelled: e.g. the batch failed to start.
  status: Mapped[str] = mapped_column(String(), nullable=False, default='waiting', server_default='waiting')
  finished_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
  sent_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
  error: Mapped[str | None] = mapped_column(Text())
  # what users asked for, to describe it: source (webapp|cli), label, selected_group, platform, tuning_search...
  data: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')

  def __repr__(self):
    return f"<BatchNotification command_id='{self.command_id}' status='{self.status}' recipient='{self.recipient}' />"
