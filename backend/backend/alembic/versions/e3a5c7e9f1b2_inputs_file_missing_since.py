"""Inputs: when the server found their file missing (test_inputs.file_missing_since), to hide inputs whose files were deleted.

Set by the thumbnails and by "Check files" (backend/input_files.py), only when the input's folder is reachable: an
unmounted folder isn't a deleted file. Cleared when the file is found again, or when a run or `qa inputs add` records
the input. A nullable column without a default: PostgreSQL adds it without rewriting the table (a short lock, given up
after 10 s rather than queued behind long queries: run the migration again then).

Revision ID: e3a5c7e9f1b2
Revises: d2f4a6c8e0b1
Create Date: 2026-12-01 14:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e3a5c7e9f1b2'
down_revision = 'd2f4a6c8e0b1'
branch_labels = None
depends_on = None


def upgrade():
  bind = op.get_bind()
  bind.execute(sa.text("SET LOCAL lock_timeout = '10s'"))
  bind.execute(sa.text("ALTER TABLE test_inputs ADD COLUMN IF NOT EXISTS file_missing_since timestamp without time zone"))


def downgrade():
  op.execute("ALTER TABLE test_inputs DROP COLUMN IF EXISTS file_missing_since")
