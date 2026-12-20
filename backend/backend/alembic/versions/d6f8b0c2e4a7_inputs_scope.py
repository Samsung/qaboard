"""Inputs: who shares them (test_inputs.scope), unique per (scope, database, path).

'' is every project of the server, as before: nothing changes for servers that share their inputs. Other scopes
(a namespace, a repository) are written by servers set up with `inputs.shared_by: namespace` (backend/input_scopes.py,
docs/design/input-identity.md).

The column has a constant default: PostgreSQL adds it without rewriting the table (a short lock, given up after 10 s
rather than queued behind long queries: run the migration again then). The unique index is built CONCURRENTLY, writes
go on. The unique constraint on (database, path) stays, for the code of the previous version while it still runs
(its ON CONFLICT): the server drops it the first time a scope is used.

Revision ID: d6f8b0c2e4a7
Revises: c4e6a8b0d2f4
Create Date: 2026-12-03 10:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd6f8b0c2e4a7'
down_revision = 'c4e6a8b0d2f4'
branch_labels = None
depends_on = None

NAME = 'uq_test_inputs_scope_database_path'


def upgrade():
  bind = op.get_bind()
  bind.execute(sa.text("SET LOCAL lock_timeout = '10s'"))
  bind.execute(sa.text("ALTER TABLE test_inputs ADD COLUMN IF NOT EXISTS scope text NOT NULL DEFAULT ''"))
  # CONCURRENTLY can't run in a transaction. If it fails, it leaves an INVALID index that IF NOT EXISTS would keep:
  # we drop it and build it again.
  with op.get_context().autocommit_block():
    is_invalid = op.get_bind().execute(sa.text(
      "SELECT 1 FROM pg_index JOIN pg_class ON pg_class.oid = pg_index.indexrelid WHERE pg_class.relname = :name AND NOT pg_index.indisvalid"
    ), {"name": NAME}).first()
    if is_invalid:
      op.drop_index(NAME, table_name='test_inputs', postgresql_concurrently=True, if_exists=True)
    op.create_index(NAME, 'test_inputs', ['scope', 'database', 'path'], unique=True, postgresql_concurrently=True, if_not_exists=True)


def downgrade():
  # only for servers whose inputs all have the scope '': with others, (database, path) isn't unique anymore
  with op.get_context().autocommit_block():
    op.drop_index(NAME, table_name='test_inputs', postgresql_concurrently=True, if_exists=True)
  op.execute("ALTER TABLE test_inputs DROP COLUMN IF EXISTS scope")
