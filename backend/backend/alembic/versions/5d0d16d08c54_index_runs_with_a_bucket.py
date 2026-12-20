"""The runs whose files move to their bucket when they end (backend/bucket_moves.py candidates): an index of the runs
with a storage_url, by when they ended, so that the worker's polls and sweeps don't read all of outputs.
Also declared in the model, for databases created by the app.

outputs is big in production: the index is built CONCURRENTLY, writes go on while it's built (it reads the table
twice: expect minutes). It only has the runs with a bucket: it stays small.

Revision ID: 5d0d16d08c54
Revises: 3b861e145164
Create Date: 2026-12-01 18:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '5d0d16d08c54'
down_revision = '3b861e145164'
branch_labels = None
depends_on = None


NAME = 'ix_outputs_bucket_finished_at'


def upgrade():
  # CONCURRENTLY can't run in a transaction. If it fails, it leaves an INVALID index, that IF NOT EXISTS
  # would keep: we drop it, and build it again.
  with op.get_context().autocommit_block():
    is_invalid = op.get_bind().execute(sa.text(
      "SELECT 1 FROM pg_index JOIN pg_class ON pg_class.oid = pg_index.indexrelid WHERE pg_class.relname = :name AND NOT pg_index.indisvalid"
    ), {"name": NAME}).first()
    if is_invalid:
      op.drop_index(NAME, table_name='outputs', postgresql_concurrently=True, if_exists=True)
    op.create_index(NAME, 'outputs', ['finished_at'], postgresql_where=sa.text('storage_url IS NOT NULL'), postgresql_concurrently=True, if_not_exists=True)


def downgrade():
  with op.get_context().autocommit_block():
    op.drop_index(NAME, table_name='outputs', postgresql_concurrently=True, if_exists=True)
