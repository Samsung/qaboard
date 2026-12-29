"""
Milestones: results (a commit's batch, maybe filtered) saved to compare with later.

They belong to a project and to the user who saved them. Personal milestones are listed only for their owner,
shared milestones for everyone on the project. Anyone who can see the project can open a milestone from its link.
Users can add any milestone they see to their favorites.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import Integer, String, Text, Boolean, DateTime, ForeignKey, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base
from backend.public_ids import public_id_column


class Milestone(Base):
  __tablename__ = 'milestones'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()
  # where the milestone is listed
  project_id: Mapped[str] = mapped_column(String(), ForeignKey('projects.id', ondelete='CASCADE'), nullable=False, index=True)
  # what links and `#12` references use, unique in the project: 1, 2, 3... (backend/milestone_numbers.py next_number),
  # never given twice, even after a deletion (projects.last_milestone_number). Shared and personal milestones share
  # the numbering. Milestones from before kept their integer id as number, so that
  # their links keep working. Null for milestones an older server saved, until the next one saved in the project.
  number: Mapped[int | None] = mapped_column(Integer, nullable=True)
  # who saved it. Milestones imported from older versions may have no owner: any logged-in user can edit them.
  user_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True)
  shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default='false')

  label: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')
  # Milestones are listed by group, e.g. "tuning/denoiser": "/" nests groups
  group: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')
  notes: Mapped[str] = mapped_column(Text(), nullable=False, default='', server_default='')

  # The results: a commit's batch, maybe with a filter.
  # They can be from another project than project_id (e.g. another subproject of a monorepo)
  commit_hexsha: Mapped[str] = mapped_column(String(), nullable=False)
  commit_project_id: Mapped[str | None] = mapped_column(String(), nullable=True)
  batch: Mapped[str] = mapped_column(String(), nullable=False, default='default', server_default='default')
  filter: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')

  # What we knew about the commit when the milestone was saved, to describe it without loading it:
  # branch, committer_name, message. Also legacy_key/legacy_owners for imported milestones.
  data: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')

  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow, onupdate=clock.utcnow)

  user = relationship("User", lazy='joined')
  favorites = relationship("MilestoneFavorite", back_populates="milestone", cascade="all, delete-orphan", passive_deletes=True)

  __table_args__ = (
    # the cleanup of old results looks for the batches of milestones
    Index('ix_milestones_commit_hexsha', 'commit_hexsha'),
    Index('ix_milestones_project_number', 'project_id', 'number', unique=True),
  )

  @property
  def results_project_id(self) -> str:
    return self.commit_project_id or self.project_id

  def __repr__(self):
    return f"<Milestone id={self.id} project='{self.project_id}' label='{self.label}' commit='{self.commit_hexsha[:8]}' batch='{self.batch}'>"


class MilestoneFavorite(Base):
  __tablename__ = 'milestone_favorites'

  user_id: Mapped[int] = mapped_column(Integer, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
  milestone_id: Mapped[int] = mapped_column(Integer, ForeignKey('milestones.id', ondelete='CASCADE'), primary_key=True, index=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)

  milestone = relationship("Milestone", back_populates="favorites")


class MilestoneGroupFavorite(Base):
  """A group of milestones in the user's favorites: its milestones, even those saved later, are listed first"""
  __tablename__ = 'milestone_group_favorites'

  user_id: Mapped[int] = mapped_column(Integer, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
  project_id: Mapped[str] = mapped_column(String(), ForeignKey('projects.id', ondelete='CASCADE'), primary_key=True)
  # the groups of "My milestones" and of the milestones shared with the project are different groups
  section: Mapped[str] = mapped_column(String(), primary_key=True)  # mine | shared
  group: Mapped[str] = mapped_column(String(), primary_key=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
