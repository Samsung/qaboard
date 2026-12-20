"""Inputs: their metadata as jsonb and their full path, stored (generated columns), for the Inputs page's filters.

test_inputs.data is `json`: every filter, sort and facet of the Inputs page parsed every input's data again
(`data::jsonb -> 'metadata'`, ~300 ms per pass over 20k inputs), and searched a full path rebuilt from database and
path for each row (~150 ms). A request makes several passes (count, folders, metadata, one per filtered key): seconds.
Stored, they cost ~50 ms and ~40 ms per pass (docs/design/inputs-and-collections.md, "Cost").

Generated columns: whatever writes `data`, `database` or `path` (runs, `qa inputs add`, storage scans) keeps them up to
date, with no code to change. Adding them rewrites test_inputs under an exclusive lock: ~3 s per 200k inputs, during
which new runs wait. We give up after 10 s waiting for the lock rather than queue behind long queries: run the
migration again then. Also declared in models/TestInput.py, for databases created by the app.

Revision ID: d2f4a6c8e0b1
Revises: c1e3a5b7d9f0
Create Date: 2026-12-01 12:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd2f4a6c8e0b1'
down_revision = 'c1e3a5b7d9f0'
branch_labels = None
depends_on = None

# keep in sync with models/TestInput.py
META = "CASE WHEN json_typeof(data -> 'metadata') = 'object' THEN (data -> 'metadata')::jsonb END"
FULL_PATH = "CASE WHEN database IN ('', '.') THEN path ELSE rtrim(database, '/') || '/' || ltrim(path, '/') END"


def upgrade():
  bind = op.get_bind()
  exists = bind.execute(sa.text(
    "SELECT 1 FROM information_schema.columns WHERE table_name = 'test_inputs' AND column_name = 'full_path'"
  )).scalar()
  if exists:
    return
  bind.execute(sa.text("SET LOCAL lock_timeout = '10s'"))
  bind.execute(sa.text(f"""
    ALTER TABLE test_inputs
      ADD COLUMN meta jsonb GENERATED ALWAYS AS ({META}) STORED,
      ADD COLUMN full_path text GENERATED ALWAYS AS ({FULL_PATH}) STORED
  """))


def downgrade():
  op.execute("ALTER TABLE test_inputs DROP COLUMN IF EXISTS meta, DROP COLUMN IF EXISTS full_path")
