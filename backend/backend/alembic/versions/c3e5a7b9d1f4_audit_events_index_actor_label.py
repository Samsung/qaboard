"""An index of who did what in the audit log

Admins look for events by a part of someone's name: we look for it in the names (few, from this index) rather than in
every event (api/audit_log.py). Also declared in the model, for databases created by the app.

Revision ID: c3e5a7b9d1f4
Revises: a9c1e3f5b7d8
Create Date: 2026-12-31 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c3e5a7b9d1f4'
down_revision = 'a9c1e3f5b7d8'
branch_labels = None
depends_on = None


index_name = 'ix_audit_events_actor_label'


def upgrade():
  # audit_events is big: CONCURRENTLY doesn't block writes while the index builds, but can't run in a transaction.
  # If it fails, it leaves an INVALID index that IF NOT EXISTS would keep: we drop it and build it again.
  with op.get_context().autocommit_block():
    is_invalid = op.get_bind().execute(sa.text(
      "SELECT 1 FROM pg_index JOIN pg_class ON pg_class.oid = pg_index.indexrelid WHERE pg_class.relname = :name AND NOT pg_index.indisvalid"
    ), {"name": index_name}).first()
    if is_invalid:
      op.drop_index(index_name, table_name='audit_events', postgresql_concurrently=True, if_exists=True)
    op.create_index(index_name, 'audit_events', ['actor_label', 'id'], postgresql_concurrently=True, if_not_exists=True)


def downgrade():
  with op.get_context().autocommit_block():
    op.drop_index(index_name, table_name='audit_events', postgresql_concurrently=True, if_exists=True)
