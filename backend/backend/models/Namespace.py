"""
Namespaces own projects (docs/design/user-management.md §6, Appendix G): `alice` (a user's) or `camera-algo` (an
organization's). A project's namespace is the first segment of its id. Members are role grants on the namespace's
path (backend/access/): there is no second permission system.
Repository links say which git repositories a project's commits come from: webhooks find projects through them.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import Integer, String, Boolean, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


class Namespace(Base):
  __tablename__ = 'namespaces'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # the first segment of its projects' ids. Users and organizations share one path space.
  path: Mapped[str] = mapped_column(String(), nullable=False, unique=True)
  # user (a user's personal namespace: path is their user name), org
  kind: Mapped[str] = mapped_column(String(), nullable=False, default='org', server_default='org')
  display_name: Mapped[str | None] = mapped_column(String(), nullable=True)
  # for kind=user: whose
  user_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  created_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # created by the upgrade for the first segment of existing projects: no members, prefix grants work as before
  legacy: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default='false')
  # later: entitlements, quotas (hosted versions)
  data: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')


class ProjectRepo(Base):
  """A git repository a project's commits come from, with the project's folder in it (subdir, '' at the root)"""
  __tablename__ = 'project_repos'
  __table_args__ = (UniqueConstraint('project_id', 'git_host', 'repo_path', name='uq_project_repos_project_repo'),)

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  project_id: Mapped[str] = mapped_column(String(), ForeignKey('projects.id', ondelete='CASCADE'), nullable=False, index=True)
  # the git host's hostname (gitlab.example.com), '' when we don't know it
  git_host: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')
  # group/repo on the git host
  repo_path: Mapped[str] = mapped_column(String(), nullable=False, index=True)
  subdir: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
