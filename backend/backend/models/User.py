import datetime
from typing import Any

from backend import clock

from flask_login import UserMixin
from sqlalchemy import Integer, String, Text, DateTime, ForeignKey, Boolean, LargeBinary
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base
from backend.public_ids import public_id_column



class User(Base, UserMixin):
  __tablename__ = 'users'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()
  created_date: Mapped[datetime.datetime] = mapped_column(DateTime, default=clock.utcnow, nullable=False)

  user_name: Mapped[str | None] = mapped_column(String(), unique=True)
  full_name: Mapped[str | None] = mapped_column(String(), unique=False)
  email: Mapped[str | None] = mapped_column(String(), unique=True)
  # local sign-ups: the email they confirmed by opening the link we sent (backend/sign_in/email_verification.py).
  # Trusted only while it's still `email`. When we last sent that link.
  verified_email: Mapped[str | None] = mapped_column(String(), nullable=True)
  email_verification_sent_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(), nullable=True)

  password: Mapped[str | None] = mapped_column(String())
  tokens = relationship("Token", back_populates="user", foreign_keys="Token.user_id")

  login_type: Mapped[str | None] = mapped_column(String())
  data: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')

  # human, or service (bots that only use tokens, see backend/service_accounts.py)
  kind: Mapped[str] = mapped_column(String(), nullable=False, default='human', server_default='human')
  # who manages a service account: the instance's admins (owner_type "instance"), or a project's owners ("project",
  # owner_id is the project). Its tokens can't reach outside of its project. None for people.
  owner_type: Mapped[str | None] = mapped_column(String(), nullable=True)
  owner_id: Mapped[str | None] = mapped_column(String(), nullable=True, index=True)
  # active, pending (waiting for an admin), disabled (can't sign in, their tokens stop working), unverified (local
  # sign-ups that didn't confirm their email yet: can't sign in, sign_in/email_verification.py)
  status: Mapped[str] = mapped_column(String(), nullable=False, default='active', server_default='active')
  # admins from $QABOARD_ADMINS are admins whatever this says, see backend/admins.py
  is_admin: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False, server_default='false')
  last_login_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(), nullable=True)
  # the web app's preferences that follow users from browser to browser
  preferences: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  preferences_updated_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(), nullable=True)
  # what the sign-in methods say about them, refreshed at each sign-in and daily (backend/sign_in/profiles.py):
  # {title, department, organization, source, updated_at, picture: {sha256, source, updated_at}}
  profile: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  # the sign-in methods they unlinked, that no longer sign in (backend/sign_in/identities.py). Not in data: LDAP and
  # SAML sign-ins replace it with the directory's attributes.
  unlinked_sign_in: Mapped[list[Any]] = mapped_column(JSONB(), nullable=False, default=list, server_default='[]')
  # when the directory (LDAP) or the IdPs were last read for their groups: at sign-in, daily, and when they're refused
  # or ask (backend/access/refresh.py). `attempted_at` throttles those reads, even when they fail.
  groups_refreshed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(), nullable=True)
  groups_refresh_attempted_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(), nullable=True)
  # what admins set for this person instead of the server's limits (backend/limits.py PERSON_LIMITS), e.g.
  # {"runs_per_person_month": 5000, "requests_per_minute": null}: a number, or null for no limit. Absent: the server's
  limits: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')


  def __repr__(self):
    # not data: with LDAP and SAML it holds everything the directory knows about the user
    return (f"<id='{self.id}' "
            f"user_name='{self.user_name}' "
            f"full_name='{self.full_name}' "
            f"email='{self.email}' "
            f"login_type='{self.login_type}' "
            )

  @property
  def is_active(self):
    # flask-login: disabled users can't log in, nor sign-ups that didn't confirm their email
    return self.status not in ('disabled', 'unverified')

  @property
  def is_authenticated(self):
    # UserMixin's follows is_active: disabled users would look anonymous, and never be told why (backend/actor.py)
    return True

  def update(self, user_name: str, full_name: str, email: str, login_type: str, data, **kwargs):
      if user_name:
        self.user_name = user_name
      if full_name:
        self.full_name = full_name
      if email:
        self.email = email
      if login_type:
        self.login_type = login_type
      # FIXME: data should be a dict, and this should be an update
      #        Need to fix that it stores LDAP data top-level currently...
      if data:
        self.data = data
      # FIXME: what about the kwargs?



class UserPicture(Base):
  """A user's picture, from their sign-in method (an OIDC claim or photo URL, LDAP's thumbnailPhoto, a SAML attribute)"""
  __tablename__ = 'user_pictures'

  user_id: Mapped[int] = mapped_column(Integer, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
  # image/jpeg, image/png, image/gif or image/webp: never SVG (scripts)
  content_type: Mapped[str] = mapped_column(String(), nullable=False)
  data: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False)
  sha256: Mapped[str] = mapped_column(String(64), nullable=False)
  # the provider it came from, e.g. sso, ldap, saml
  source: Mapped[str | None] = mapped_column(String(), nullable=True)
  # where we downloaded it, to download it again only when it changes
  source_url: Mapped[str | None] = mapped_column(Text(), nullable=True)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)



class Token(Base):
    """
    API tokens. We only store a hash of the secret, see backend/tokens.py for the format.
    A token never has more rights than its user has now: scopes and projects only narrow them.
    """
    __tablename__ = 'tokens'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
    public_id: Mapped[str | None] = public_id_column()
    # Before 2026-10 tokens were stored in clear: the migration hashed them and emptied this column
    token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True, index=True)
    # shown to recognize the token, e.g. "qab_pat_Xk3f"
    prefix: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')
    # personal, cli (created by `qa auth login`), service (a service account's), legacy (created before scopes),
    # oauth (the access token of an app the user allowed, backend/oauth.py)
    kind: Mapped[str] = mapped_column(String(), nullable=False, default='personal', server_default='personal')
    name: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')

    user_id: Mapped[int] = mapped_column(Integer, ForeignKey('users.id'), nullable=False)
    user = relationship("User", back_populates="tokens", foreign_keys=[user_id])
    created_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)

    # read, ingest, act, manage, admin
    scopes: Mapped[list[Any]] = mapped_column(JSONB(), nullable=False, default=list, server_default='[]')
    # project patterns, e.g. "group/repo" or "group/*". Empty: every project the user can access
    projects: Mapped[list[Any]] = mapped_column(JSONB(), nullable=False, default=list, server_default='[]')

    created_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, default=clock.utcnow)
    expires_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    # the token expires after this many days without being used
    idle_expiry_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_used_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    last_used_ip: Mapped[str | None] = mapped_column(String(), nullable=True)
    revoked: Mapped[bool | None] = mapped_column(Boolean, default=False)
    revoked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)

    # e.g. {"client": "qa CLI", "hostname": "host-12"}
    data: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
    # kind oauth: what the user allowed the app (backend/oauth.py), deleted with it
    oauth_grant_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('oauth_grants.id', ondelete='CASCADE'), nullable=True, index=True)
    oauth_grant = relationship("OAuthGrant", back_populates="tokens")

    def __repr__(self):
      return f"<Token id={self.id} user_id={self.user_id} prefix='{self.prefix}' kind='{self.kind}'>"



class DeviceAuthorization(Base):
    """
    `qa auth login` uses the OAuth device flow (RFC 8628): the CLI gets a code, the user approves it in the
    web app, then the CLI's next poll receives a new token. We never store the token's secret.
    """
    __tablename__ = 'device_authorizations'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_code_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    user_code: Mapped[str] = mapped_column(String(), nullable=False, index=True)
    client_name: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')
    hostname: Mapped[str | None] = mapped_column(String(), nullable=True)
    # where the CLI asked from, shown when approving
    ip: Mapped[str | None] = mapped_column(String(), nullable=True)
    scopes: Mapped[list[Any]] = mapped_column(JSONB(), nullable=False, default=list, server_default='[]')
    # pending, approved, denied, consumed (the CLI received its token)
    status: Mapped[str] = mapped_column(String(), nullable=False, default='pending', server_default='pending')
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False)
    last_polled_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    user_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=True)
    user = relationship("User", foreign_keys=[user_id])
    token_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('tokens.id', ondelete='SET NULL'), nullable=True)
