"""Inputs' embeddings, for the Inputs tab's smart search (backend/embeddings.py, docs/design/smart-search.md)

input_embeddings: one row per input and model, made by the `index_inputs` job from the input's thumbnail. `embedding`
is the L2-normalized vector as float16 bytes; null with `error` when there is none (no file, no thumbnail...): the job
tries those again after a while. `file_mtime`: the input file's modification time when it was embedded (null for
previews): files changed since aren't embedded again yet, but they can be found. A new table: no lock on the others.

Revision ID: c5e7a9b1d3f6
Revises: a6010756bb8c
Create Date: 2026-12-14 18:00:00.000000
"""
from alembic import op


# revision identifiers, used by Alembic.
revision = 'c5e7a9b1d3f6'
down_revision = 'a6010756bb8c'
branch_labels = None
depends_on = None


def upgrade():
  op.execute("""
    CREATE TABLE IF NOT EXISTS input_embeddings (
      test_input_id integer NOT NULL REFERENCES test_inputs(id) ON DELETE CASCADE,
      model text NOT NULL,
      embedding bytea,
      source text,
      file_mtime timestamp without time zone,
      error text,
      computed_at timestamp without time zone NOT NULL,
      PRIMARY KEY (test_input_id, model)
    )
  """)
  # the search loads what changed since it last looked, per model
  op.execute("CREATE INDEX IF NOT EXISTS ix_input_embeddings_model_computed_at ON input_embeddings (model, computed_at)")


def downgrade():
  op.execute("DROP TABLE IF EXISTS input_embeddings")
