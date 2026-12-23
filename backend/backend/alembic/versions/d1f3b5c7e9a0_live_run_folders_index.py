"""An index of the folders of the runs that weren't deleted

Before the server deletes a run's folder, it checks that no other run has its files in it (backend/run_folders.py).
text_pattern_ops: the other indexes of the column can't find what starts with a path, unless the database's collation is C.
Also declared in the models, for databases created by the app.

Revision ID: d1f3b5c7e9a0
Revises: c8e0a2b4d6f9
Create Date: 2026-12-23 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd1f3b5c7e9a0'
down_revision = 'c8e0a2b4d6f9'
branch_labels = None
depends_on = None


index_name = 'idx_outputs_live_folder'


def upgrade():
  # outputs is big: CONCURRENTLY doesn't block writes while the index builds, but can't run in a transaction.
  # If it fails, it leaves an INVALID index that IF NOT EXISTS would keep: we drop it and build it again.
  with op.get_context().autocommit_block():
    is_invalid = op.get_bind().execute(sa.text(
      "SELECT 1 FROM pg_index JOIN pg_class ON pg_class.oid = pg_index.indexrelid WHERE pg_class.relname = :name AND NOT pg_index.indisvalid"
    ), {"name": index_name}).first()
    if is_invalid:
      op.drop_index(index_name, table_name='outputs', postgresql_concurrently=True, if_exists=True)
    op.create_index(
      index_name, 'outputs', ['output_dir_override'],
      postgresql_ops={'output_dir_override': 'text_pattern_ops'},
      postgresql_where=sa.text('deleted IS NOT TRUE'),
      postgresql_concurrently=True, if_not_exists=True,
    )


def downgrade():
  with op.get_context().autocommit_block():
    op.drop_index(index_name, table_name='outputs', postgresql_concurrently=True, if_exists=True)
