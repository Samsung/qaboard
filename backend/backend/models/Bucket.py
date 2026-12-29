"""
Buckets projects bring: object storage (S3 and what speaks its API) where the big files of their uploaded runs go,
instead of the server's own storage. See backend/buckets.py, docs/design/bring-your-own-bucket.md.

A row says how the server reaches the files under its `url`, and for which projects (`scope`). Runs store where
their files are in full (outputs.storage_url, e.g. "s3://team-a/qaboard/<project>/-/<commit>/output/.../"), never a
row's id: changing a row's credentials or endpoint changes how we reach its runs, not what they say.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import Boolean, Integer, String, DateTime, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.public_ids import public_id_column


class Bucket(Base):
  __tablename__ = 'buckets'
  __table_args__ = (UniqueConstraint('scope', 'url', name='uq_buckets_scope_url'),)

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()
  # whose runs it is for: a project's id (its sub-projects too), a group's ("team-a/"), or "*". Owners manage their
  # project's, admins the others
  scope: Mapped[str] = mapped_column(String(), nullable=False, index=True)
  # what the runs' storage_url start with, ending with "/": "s3://team-a-results/qaboard/"
  url: Mapped[str] = mapped_column(String(), nullable=False)
  # how to reach it, nothing secret: provider, bucket, prefix, region, endpoint, addressing, credentials (keys | role
  # | server), access_key_id, role_arn, external_id, checksums, delete, inline_max
  options: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  # the secret access key, encrypted (backend/encryption.py). Never sent back by the API
  secret_encrypted: Mapped[str | None] = mapped_column(String(), nullable=True)
  # what it takes: "runs" (runs' files), "artifacts" (commits' artifacts, `qa save-artifacts`), "exports" (exports
  # people ask for, export_destinations/bucket.py), one or several. Rows from before purposes are for runs: connecting a bucket
  # for runs never moves a project's artifacts
  purposes: Mapped[list[str]] = mapped_column(JSONB(), nullable=False, default=lambda: ['runs'], server_default=text("'[\"runs\"]'::jsonb"))
  # whether the scope's new files of its purposes go there: one per scope and purpose. The others stay, to read the
  # runs and artifacts already there
  enabled: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=True, server_default='true')
  # the last connection test: {"ok": bool, "at": iso date, "steps": [...]}
  status: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  created_by: Mapped[str | None] = mapped_column(String(), nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow, onupdate=clock.utcnow)
