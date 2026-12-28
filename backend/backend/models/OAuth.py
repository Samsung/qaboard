"""
QA-Board as an OAuth 2.1 authorization server (backend/oauth.py): the apps admins register (MCP clients like Open
WebUI) and those known by their metadata document (Claude, ChatGPT), what users allowed them, and the codes and
refresh tokens of the flow. We only store hashes of the secrets.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import Integer, String, Text, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base
from backend.public_ids import public_id_column


class OAuthClient(Base):
  """
  An app that may ask users for tokens, with the exact URIs it may send users back to: registered by an admin
  (kind "registered", with a secret), or known by the URL of its metadata document (kind "metadata_document", e.g.
  Claude: no secret, backend/oauth_client_metadata.py), saved when a user first allows it.
  """
  __tablename__ = 'oauth_clients'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # public, e.g. "qab_app_...", or the URL of the app's metadata document
  client_id: Mapped[str] = mapped_column(String(), nullable=False, unique=True)
  kind: Mapped[str] = mapped_column(String(), nullable=False, default='registered', server_default='registered')
  # None for apps known by their metadata document: public clients
  secret_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
  # when their metadata document was last fetched, for apps known by it
  metadata_fetched_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  # shown to recognize the secret, e.g. "qab_sec_Xk3f"
  secret_prefix: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')
  name: Mapped[str] = mapped_column(String(), nullable=False)
  redirect_uris: Mapped[list[Any]] = mapped_column(JSONB(), nullable=False, default=list, server_default='[]')
  created_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  created_by = relationship("User", foreign_keys=[created_by_id])
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  revoked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  revoked_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)


class OAuthGrant(Base):
  """
  What a user allowed an app: its scopes, for a resource (RFC 8707, e.g. QA-Board's MCP server), with its access
  tokens (QA-Board API tokens of kind "oauth", a new one at each refresh: Token.oauth_grant) and a chain of refresh
  tokens. One per user and app that works: allowing the app again revokes the earlier one.
  """
  __tablename__ = 'oauth_grants'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()
  oauth_client_id: Mapped[int] = mapped_column(Integer, ForeignKey('oauth_clients.id', ondelete='CASCADE'), nullable=False, index=True)
  client = relationship("OAuthClient")
  user_id: Mapped[int] = mapped_column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
  user = relationship("User", foreign_keys=[user_id])
  scopes: Mapped[list[Any]] = mapped_column(JSONB(), nullable=False, default=list, server_default='[]')
  resource: Mapped[str | None] = mapped_column(Text(), nullable=True)
  # the database deletes them with the grant
  tokens = relationship("Token", back_populates="oauth_grant", passive_deletes=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # when the app last got a token: the refresh tokens expire after oauth.refresh_idle_expiry_days without it
  refreshed_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  revoked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  # e.g. user, app, client_revoked, token_revoked, replaced, code_reused, refresh_token_reused
  revoked_reason: Mapped[str | None] = mapped_column(String(), nullable=True)


class OAuthAuthorizationCode(Base):
  """A code users' browsers bring back to the app, single-use and short-lived, bound to the PKCE challenge"""
  __tablename__ = 'oauth_authorization_codes'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  code_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
  oauth_client_id: Mapped[int] = mapped_column(Integer, ForeignKey('oauth_clients.id', ondelete='CASCADE'), nullable=False, index=True)
  client = relationship("OAuthClient")
  user_id: Mapped[int] = mapped_column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
  user = relationship("User", foreign_keys=[user_id])
  redirect_uri: Mapped[str] = mapped_column(Text(), nullable=False)
  code_challenge: Mapped[str] = mapped_column(String(), nullable=False)
  scopes: Mapped[list[Any]] = mapped_column(JSONB(), nullable=False, default=list, server_default='[]')
  resource: Mapped[str | None] = mapped_column(Text(), nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  expires_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False)
  used_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  # what it was exchanged for: revoked if the code comes again
  grant_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('oauth_grants.id', ondelete='SET NULL'), nullable=True, index=True)
  grant = relationship("OAuthGrant")


class OAuthRefreshToken(Base):
  """Refresh tokens rotate: each is used once. A used one that comes again was stolen, its grant is revoked."""
  __tablename__ = 'oauth_refresh_tokens'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
  grant_id: Mapped[int] = mapped_column(Integer, ForeignKey('oauth_grants.id', ondelete='CASCADE'), nullable=False, index=True)
  grant = relationship("OAuthGrant")
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  used_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
