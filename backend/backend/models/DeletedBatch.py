"""
What's left of a batch that had runs and was deleted: its commit, its name, where it came from, who started it, how
many runs it had, when and by whom it was deleted. Deleting a batch removes its row (and its runs'), so without this
the project's lists would forget that people ran there:
- "Yours" lists the commits people ran on (backend/mine.py commit_is_mine), and "Hide the CI" the commits with
  batches from elsewhere: commits whose batches were deleted stay in them, to run tests on them again.
- Lists of batches show them, marked deleted (/api/v1/batches?with_deleted=true).
Written where users or the cleanup delete batches that had runs (backend/deleted_batches.py), not where runs move to another batch or
`qa optimize` replaces its iterations. A batch created again with the same name on the commit hides its record.
"""
import datetime

from backend import clock

from sqlalchemy import Integer, String, DateTime, ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base


class DeletedBatch(Base):
  __tablename__ = 'deleted_batches'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  ci_commit_id: Mapped[int] = mapped_column(Integer, ForeignKey('ci_commits.id', ondelete='CASCADE'), nullable=False)
  # deleted with their commit, by the database
  ci_commit = relationship("CiCommit")
  label: Mapped[str] = mapped_column(String(), nullable=False)
  # like the batch's (backend/origins.py): webapp, local or ci
  origin: Mapped[str | None] = mapped_column(String())
  user_name: Mapped[str | None] = mapped_column(String())
  user_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'))
  # how many runs it had when it was deleted
  runs: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
  # when it last got a run: lists of batches show it where the batch was
  latest_output_datetime: Mapped[datetime.datetime | None] = mapped_column(DateTime())
  deleted_at: Mapped[datetime.datetime] = mapped_column(DateTime(), nullable=False, default=clock.utcnow)
  # the user name of who deleted it, or None for the server's cleanup
  deleted_by: Mapped[str | None] = mapped_column(String())

  __table_args__ = (
    Index('ix_deleted_batches_ci_commit_id', 'ci_commit_id'),
    # "Yours" (commit_is_mine), like the batches' indexes
    Index('ix_deleted_batches_user_id', 'user_id'),
    Index('ix_deleted_batches_user_name', 'user_name'),
    Index('ix_deleted_batches_latest_output_datetime', 'latest_output_datetime'),
  )

  def to_dict(self):
    return {
      "label": self.label,
      "origin": self.origin or 'ci',
      "user_name": self.user_name,
      "runs": self.runs,
      "latest_output_datetime": self.latest_output_datetime.isoformat() if self.latest_output_datetime else None,
      "deleted_at": self.deleted_at.isoformat() if self.deleted_at else None,
      "deleted_by": self.deleted_by,
    }
