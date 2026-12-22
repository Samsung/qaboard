"""Inputs: when they were recorded and when their file was last modified, for the Inputs page's date filters.

`recorded_at`: from the input's metadata or its image's EXIF, the clock's time where it was recorded, without a time zone
(cameras rarely say theirs). `file_created_at` (what stands for it when it's unknown) and `file_modified_at`: the file's, UTC. `dates_checked_at`: when the
`input_dates` job last looked (backend/input_dates.py), null until it does: it fills them for existing inputs.
Nullable columns without a default: PostgreSQL adds them without rewriting the table (a short lock, given up after 10 s
rather than queued behind long queries: run the migration again then).

Revision ID: f3a5c7d9e1b4
Revises: e9b1d3f5a7c9
Create Date: 2026-12-22 10:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f3a5c7d9e1b4'
down_revision = 'e9b1d3f5a7c9'
branch_labels = None
depends_on = None

COLUMNS = ('recorded_at', 'file_created_at', 'file_modified_at', 'dates_checked_at')


def upgrade():
  bind = op.get_bind()
  bind.execute(sa.text("SET LOCAL lock_timeout = '10s'"))
  bind.execute(sa.text("ALTER TABLE test_inputs " + ", ".join(f"ADD COLUMN IF NOT EXISTS {c} timestamp without time zone" for c in COLUMNS)))


def downgrade():
  op.execute("ALTER TABLE test_inputs " + ", ".join(f"DROP COLUMN IF EXISTS {c}" for c in COLUMNS))
