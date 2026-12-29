"""
Who can do what on projects (docs/design/user-management.md, Appendix D): roles granted to users and groups, groups
and the sign-in claims that fill them, and the visibility of projects. The rules are in backend/access/.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import Integer, String, Text, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base
from backend.public_ids import public_id_column


class Group(Base):
  __tablename__ = 'groups'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()
  name: Mapped[str] = mapped_column(String(), nullable=False, unique=True)
  description: Mapped[str] = mapped_column(Text(), nullable=False, default='', server_default='')
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)


class GroupMember(Base):
  __tablename__ = 'group_members'
  __table_args__ = (UniqueConstraint('group_id', 'user_id', name='uq_group_members_group_user'),)

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  group_id: Mapped[int] = mapped_column(Integer, ForeignKey('groups.id', ondelete='CASCADE'), nullable=False, index=True)
  user_id: Mapped[int] = mapped_column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
  user = relationship("User", foreign_keys=[user_id])
  # manual (added by an admin), rule (a sign-in claim matched one of the group's rules: replaced at each sign-in)
  source: Mapped[str] = mapped_column(String(), nullable=False, default='manual', server_default='manual')
  added_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  added_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)


class GroupRule(Base):
  """Users join the group when they sign in with a claim among `values`, e.g. groups contains camera-team"""
  __tablename__ = 'group_rules'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  group_id: Mapped[int] = mapped_column(Integer, ForeignKey('groups.id', ondelete='CASCADE'), nullable=False, index=True)
  # None: any sign-in method
  provider_id: Mapped[str | None] = mapped_column(String(), nullable=True)
  # an OIDC claim, an LDAP or SAML attribute, or "email_domain"
  claim: Mapped[str] = mapped_column(String(), nullable=False)
  values: Mapped[list[Any]] = mapped_column(JSONB(), nullable=False, default=list, server_default='[]')
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)


class RoleGrant(Base):
  """A role on all projects (instance), or on a project and the projects under it (resource_id: an id or a prefix)"""
  __tablename__ = 'role_grants'
  __table_args__ = (UniqueConstraint('subject_type', 'subject_id', 'resource_type', 'resource_id', name='uq_role_grants_subject_resource'),)

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()
  # user, group
  subject_type: Mapped[str] = mapped_column(String(), nullable=False)
  subject_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
  # instance, project
  resource_type: Mapped[str] = mapped_column(String(), nullable=False)
  # '' for the instance
  resource_id: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='', index=True)
  # viewer, developer, owner
  role: Mapped[str] = mapped_column(String(), nullable=False)
  # manual, request (an approved access request), import:yaml
  source: Mapped[str] = mapped_column(String(), nullable=False, default='manual', server_default='manual')
  granted_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  granted_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  expires_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)


class ProjectVisibility(Base):
  """public, internal or private, for a project and the projects under it. The most restrictive along the path wins."""
  __tablename__ = 'project_visibility'

  path: Mapped[str] = mapped_column(String(), primary_key=True)
  visibility: Mapped[str] = mapped_column(String(), nullable=False)
  updated_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
