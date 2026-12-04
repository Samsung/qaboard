"""Public ids of runs (outputs.public_id), for URLs and API answers instead of their integer id.

Nullable, without a backfill: the biggest servers have millions of runs, and one UPDATE would lock the table and
rewrite every row. New runs get one when they're created (backend/public_ids.py); older runs keep their integer id
until the `public_ids` job gives them one, in small transactions (backend/jobs/public_ids.py). The unique index is
built CONCURRENTLY: writes go on. Older versions of the server, during a rolling deploy or after a rollback, insert
runs without one: fine, they're nullable.

Revision ID: a7c3e5f1b9d2
Revises: b4d6f8a0c2e5
Create Date: 2026-12-04 12:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a7c3e5f1b9d2'
down_revision = 'b4d6f8a0c2e5'
branch_labels = None
depends_on = None

INDEX = 'ix_outputs_public_id'


def has_column(table, column):
  return any(c['name'] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def upgrade():
  # the app may have created it already (Base.metadata.create_all, on new databases)
  if not has_column('outputs', 'public_id'):
    # nullable, no default in the database: no table rewrite, a short lock
    op.add_column('outputs', sa.Column('public_id', sa.String(32), nullable=True))
  with op.get_context().autocommit_block():
    # a failed CONCURRENTLY build leaves an INVALID index that IF NOT EXISTS would keep: drop it and build it again
    is_invalid = op.get_bind().execute(sa.text(
      "SELECT 1 FROM pg_index JOIN pg_class ON pg_class.oid = pg_index.indexrelid WHERE pg_class.relname = :name AND NOT pg_index.indisvalid"
    ), {"name": INDEX}).first()
    if is_invalid:
      op.drop_index(INDEX, table_name='outputs', postgresql_concurrently=True, if_exists=True)
    op.create_index(INDEX, 'outputs', ['public_id'], unique=True, postgresql_concurrently=True, if_not_exists=True)


def downgrade():
  with op.get_context().autocommit_block():
    op.drop_index(INDEX, table_name='outputs', postgresql_concurrently=True, if_exists=True)
  op.drop_column('outputs', 'public_id')
