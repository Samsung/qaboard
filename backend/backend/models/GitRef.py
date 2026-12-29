"""
The branches and tags commits were seen on (backend/git_refs.py). `CiCommit.branch` is one of them.
"""
import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend import clock
from backend.database import Base


class GitRef(Base):
  """A branch or tag of a repository: once, for all the projects in it"""
  __tablename__ = 'git_refs'

  id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
  # the repository's path, e.g. group/repo: always the id of its projects, or of one of their parents (Project.id_git)
  repo: Mapped[str] = mapped_column(String(), nullable=False)
  # branch, tag
  kind: Mapped[str] = mapped_column(String(), nullable=False)
  # without refs/heads/ or origin/. The branches of forks are owner:branch
  name: Mapped[str] = mapped_column(String(), nullable=False)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)

  __table_args__ = (
    UniqueConstraint('repo', 'kind', 'name', name='uq_git_refs_repo_kind_name'),
    # someone's batches in all the projects, on a branch
    Index('ix_git_refs_name', 'name'),
  )


class CommitRef(Base):
  """A project's commit was seen on a branch or tag. It says nothing of where the branch or tag is now."""
  __tablename__ = 'commit_refs'

  ref_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('git_refs.id', ondelete='CASCADE'), primary_key=True)
  ci_commit_id: Mapped[int] = mapped_column(Integer, ForeignKey('ci_commits.id', ondelete='CASCADE'), primary_key=True)
  # the first time. None: before we saved it
  seen_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

  __table_args__ = (
    Index('ix_commit_refs_ci_commit_id', 'ci_commit_id'),
  )
