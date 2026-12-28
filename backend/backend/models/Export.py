"""
Exports: what users exported of runs' files, that QA-Board keeps for them, and that they see and delete in "Storage
usage": folders on the shared storage ("Export" into a folder, or that a storage scan found), and the exports people
ask for and get later (backend/export_jobs.py): one row each, with a destination and a state, run by the `export` job
(backend/jobs/export.py) or, for destinations the server doesn't write itself, claimed by who does.
They can be big, and QA-Board's runs don't account for them.

Per destination (`destination`: backend/export_destinations/, one module each), what `path` holds:
- folder: the folder, on the shared storage. Written in the request (api/export_files.py), or found by a scan. No
  `state` (done), no `request`. Several exports can go to the same folder: one row per folder.
- archive: the zip file, on the server, <export_jobs.archives_root()>/<key>/<filename>; downloaded by its owner (and
  admins) from GET /api/v1/exports/<id>/download, until `expires_at`.
- bucket: the folder in the project's bucket for exports, an s3:// URL ending with "/"
  (<bucket's URL>exports/<user>/<project>/<date>-<name>-<id>/). Kept until deleted (no `expires_at` once done).
- agent: "agent:<agent>:<root>/<user>/<project>/<date>-<name>-<id>", the folder an agent writes on its machine.
Made later (archive, bucket, agent), their path is chosen when the row is created: unique. Failed, they expire too.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import Integer, BigInteger, String, Text, DateTime, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.public_ids import public_id_column


class Export(Base):
  __tablename__ = 'exports'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()
  # where it is, per destination (see above). Folders: several exports can go to the same folder, one row per folder
  path: Mapped[str] = mapped_column(Text(), nullable=False, unique=True)
  # folder (today's rows, and scans'), archive, bucket, agent: see above, and export_destinations.DESTINATIONS
  destination: Mapped[str] = mapped_column(String(), nullable=False, default='folder', server_default='folder')
  # exports made later: queued, running, done, failed. Null: done when the request answered (folders)
  state: Mapped[str | None] = mapped_column(String(), nullable=True)
  # what the export's request asked (the JSON api/export_files.py read_request reads): the job plans it again, as
  # who asked, when it runs. Null for folders
  request: Mapped[dict[str, Any] | None] = mapped_column(JSONB(), nullable=True)
  # why it failed, or what went wrong with some files, for people
  message: Mapped[str | None] = mapped_column(Text(), nullable=True)
  # when its files are deleted (archives once ready, and failed exports: storage.export_link_days later). Null: kept until deleted
  expires_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  # the job that makes it (jobs.id), if the server makes it
  job_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
  project_id: Mapped[str | None] = mapped_column(String(), nullable=True)
  hexsha: Mapped[str | None] = mapped_column(String(), nullable=True)
  batch_label: Mapped[str | None] = mapped_column(String(), nullable=True)
  # who exported (QA-Board user), and who owns the files (quotas count owners). Found by scans: no creator.
  created_by: Mapped[str | None] = mapped_column(String(), nullable=True)
  owner: Mapped[str | None] = mapped_column(String(), nullable=True)
  # web, scan
  source: Mapped[str] = mapped_column(String(), nullable=False, default='web', server_default='web')
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # the latest export into the folder
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # measured on disk. Hard links share their space with the runs' files: deleting the export doesn't free them.
  bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
  linked_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
  files: Mapped[int | None] = mapped_column(Integer, nullable=True)
  measured_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  deleted_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  deleted_by: Mapped[str | None] = mapped_column(String(), nullable=True)
  # e.g. {"exports": [{"at", "by", "filter", "type"}]}, the latest ones. Exports made later: {"name", "user_id", "key",
  # "exports": [{"at", "by", "filter", "destination"}], "nb_files", "nb_done", "nb_failed", "planned_bytes", "emailed"},
  # and their destination's (row_data, and what it saved when done): archive {"filename"}; bucket {"bucket"};
  # agent {"agent", "root", "folder", "claim": {id, token_id, agent, at, reported_at}, "agent_path", "agent_bytes"}
  data: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')

  __table_args__ = (
    Index('ix_exports_owner', 'owner'),
    Index('ix_exports_created_by', 'created_by'),
    Index('ix_exports_path', 'path', postgresql_ops={'path': 'text_pattern_ops'}),
    # what retention deletes (export_jobs.expire)
    Index('ix_exports_expires_at', 'expires_at', postgresql_where=text('expires_at IS NOT NULL AND deleted_at IS NULL')),
  )
