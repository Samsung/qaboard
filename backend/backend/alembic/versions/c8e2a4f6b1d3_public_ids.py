"""Public ids of batches, inputs, milestones, collections, users, groups, grants, access requests, tokens, sessions,
sign-in methods, apps, jobs, exports, buckets, quotas and their requests, audit events: for URLs and API answers
instead of their integer id, which tells how many the server has and how fast it grows (docs/design/public-ids.md).

Like runs' (a7c3e5f1b9d2): nullable columns without a default in the database (no table rewrite, a short lock each),
no backfill (the `public_ids` job gives older rows one, in small transactions: backend/jobs/public_ids.py), unique
indexes built CONCURRENTLY. Older servers, during a rolling deploy or after a rollback, insert rows without one.

Revision ID: c8e2a4f6b1d3
Revises: a7c3e5f1b9d2
Create Date: 2026-12-04 18:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c8e2a4f6b1d3'
down_revision = 'a7c3e5f1b9d2'
branch_labels = None
depends_on = None

# as of this migration (backend/public_ids.py TABLES lists them all, outputs included)
TABLES = (
  'batches', 'test_inputs', 'milestones', 'collections', 'users', 'groups', 'role_grants', 'access_requests',
  'tokens', 'user_sessions', 'user_identities', 'oauth_grants', 'jobs', 'exports', 'buckets', 'storage_quotas',
  'quota_requests', 'audit_events',
)


def has_column(table, column):
  return any(c['name'] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def is_invalid(index):
  return op.get_bind().execute(sa.text(
    "SELECT 1 FROM pg_index JOIN pg_class ON pg_class.oid = pg_index.indexrelid WHERE pg_class.relname = :name AND NOT pg_index.indisvalid"
  ), {"name": index}).first() is not None


def upgrade():
  for table in TABLES:
    # the app may have created it already (Base.metadata.create_all, on new databases)
    if not has_column(table, 'public_id'):
      op.add_column(table, sa.Column('public_id', sa.String(32), nullable=True))
  with op.get_context().autocommit_block():
    for table in TABLES:
      index = f'ix_{table}_public_id'
      # a failed CONCURRENTLY build leaves an INVALID index that IF NOT EXISTS would keep: drop it and build it again
      if is_invalid(index):
        op.drop_index(index, table_name=table, postgresql_concurrently=True, if_exists=True)
      op.create_index(index, table, ['public_id'], unique=True, postgresql_concurrently=True, if_not_exists=True)


def downgrade():
  with op.get_context().autocommit_block():
    for table in TABLES:
      op.drop_index(f'ix_{table}_public_id', table_name=table, postgresql_concurrently=True, if_exists=True)
  for table in TABLES:
    op.drop_column(table, 'public_id')
