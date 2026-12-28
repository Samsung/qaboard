"""
How users sign in (docs/design/user-management.md, Appendix C): the providers admins add in the web app, the identities
users sign in with, their sessions, and the access requests of users waiting for an admin.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import Integer, String, Text, Boolean, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base
from backend.public_ids import public_id_column


class AuthProvider(Base):
  """OIDC providers added in the admin panel. Those from the environment aren't stored (backend/sign_in/providers.py)."""
  __tablename__ = 'auth_providers'

  # used in URLs, e.g. /api/v1/auth/oidc/<id>/callback
  id: Mapped[str] = mapped_column(String(), primary_key=True)
  type: Mapped[str] = mapped_column(String(), nullable=False, default='oidc', server_default='oidc')
  name: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')
  enabled: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=True, server_default='true')
  position: Mapped[int] = mapped_column(Integer(), nullable=False, default=0, server_default='0')
  # issuer, client_id, scopes, claims, match_users, client_secret_env... never the secret itself
  config: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  # the client secret, encrypted with $QABOARD_ENCRYPTION_KEY
  secret_encrypted: Mapped[str | None] = mapped_column(Text(), nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow, onupdate=clock.utcnow)


class UserIdentity(Base):
  """A way a user signs in: a provider and the user's id there"""
  __tablename__ = 'user_identities'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()
  user_id: Mapped[int] = mapped_column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
  user = relationship("User")
  # local, ldap, saml, sso (OIDC from the environment), or an AuthProvider's id. No foreign key: env providers aren't rows
  provider_id: Mapped[str] = mapped_column(String(), nullable=False)
  # OIDC: `sub`. SAML: the NameID. LDAP and local: the user name
  subject: Mapped[str] = mapped_column(String(), nullable=False)
  email: Mapped[str | None] = mapped_column(String(), nullable=True)
  # what the provider said at the last sign-in, filtered (no tokens)
  claims: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  last_login_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  # OIDC providers with `refresh_groups`: the refresh token, encrypted ($QABOARD_ENCRYPTION_KEY), and when the
  # claims were last refreshed with it, daily (backend/jobs/groups.py)
  refresh_token_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
  claims_refreshed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

  __table_args__ = (UniqueConstraint('provider_id', 'subject', name='uq_user_identities_provider_subject'),)


class UserSession(Base):
  """A browser session. The cookie only holds an opaque id, we store its hash."""
  __tablename__ = 'user_sessions'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()
  id_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
  user_id: Mapped[int] = mapped_column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
  user = relationship("User")
  provider_id: Mapped[str | None] = mapped_column(String(), nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  last_seen_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  expires_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False)
  ip: Mapped[str | None] = mapped_column(String(), nullable=True)
  user_agent: Mapped[str | None] = mapped_column(String(), nullable=True)
  revoked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)


class AccessRequest(Base):
  """Users waiting for an admin, and what they said"""
  __tablename__ = 'access_requests'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()
  user_id: Mapped[int] = mapped_column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
  user = relationship("User", foreign_keys=[user_id])
  # instance: a pending user waits for an admin (M2). project: a role on resource_id, decided by its owners (M3)
  kind: Mapped[str] = mapped_column(String(), nullable=False, default='instance', server_default='instance')
  # the project (an id or a prefix), and the role asked
  resource_id: Mapped[str | None] = mapped_column(String(), nullable=True, index=True)
  role: Mapped[str | None] = mapped_column(String(), nullable=True)
  message: Mapped[str] = mapped_column(Text(), nullable=False, default='', server_default='')
  # pending, approved, denied
  status: Mapped[str] = mapped_column(String(), nullable=False, default='pending', server_default='pending')
  decided_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  decided_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
