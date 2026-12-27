"""Indexes and statistics for Admin > Usage over long periods (backend/usage.py)

- ix_usage_events_unverified_created: the events of the CLI without a token (an unverified name, no account), by
  date. The dashboard counts their people apart from the accounts' (usage.by_person): without it, that part reads
  every event of the period to find a few.
- usage_events_user_id_user_name: how many (user_id, user_name) pairs there are (a few thousand, not millions as
  PostgreSQL guesses from each column alone), so the queries that group events by both hash them, in parallel.
- ix_outputs_created_date_batch: the runs of a period are counted per batch from this index alone, not from the
  outputs' rows, the widest of the database.
- ix_outputs_created_date_batch_{webapp,local,unsaid}: the same, for the runs that say they come from people, and
  those that don't say (older runs: their batch's origin), to count runs by origin (usage.runs_sql). Runs say their
  origin in data, which the other indexes can't answer without reading the rows; these hold a fraction of the runs.

Revision ID: a6010756bb8c
Revises: b7e1c3a5d9f2
Create Date: 2026-12-14 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a6010756bb8c'
down_revision = 'b7e1c3a5d9f2'
branch_labels = None
depends_on = None


INDEXES = (
  ('ix_usage_events_unverified_created', 'usage_events', ['created_at'], sa.text('user_id IS NULL AND user_name IS NOT NULL')),
  ('ix_outputs_created_date_batch', 'outputs', ['created_date', 'batch_id'], None),
  ('ix_outputs_created_date_batch_webapp', 'outputs', ['created_date', 'batch_id'], sa.text("(data->>'origin') = 'webapp'")),
  ('ix_outputs_created_date_batch_local', 'outputs', ['created_date', 'batch_id'], sa.text("(data->>'origin') = 'local'")),
  ('ix_outputs_created_date_batch_unsaid', 'outputs', ['created_date', 'batch_id'], sa.text("(data->>'origin') IS NULL")),
)
STATISTICS = 'usage_events_user_id_user_name'


def upgrade():
  # outputs and usage_events are big: CONCURRENTLY doesn't block writes while the indexes build, but can't run in a
  # transaction. A failed build leaves an INVALID index that IF NOT EXISTS would keep: we drop it and build it again.
  with op.get_context().autocommit_block():
    for name, table, columns, where in INDEXES:
      is_invalid = op.get_bind().execute(sa.text(
        "SELECT 1 FROM pg_index JOIN pg_class ON pg_class.oid = pg_index.indexrelid WHERE pg_class.relname = :name AND NOT pg_index.indisvalid"
      ), {"name": name}).first()
      if is_invalid:
        op.drop_index(name, table_name=table, postgresql_concurrently=True, if_exists=True)
      op.create_index(name, table, columns, postgresql_where=where, postgresql_concurrently=True, if_not_exists=True)
  op.execute(f"CREATE STATISTICS IF NOT EXISTS {STATISTICS} (ndistinct) ON user_id, user_name FROM usage_events")
  # the statistics are empty until the table is analyzed: a sample of its rows, a second or two
  op.execute("ANALYZE usage_events")


def downgrade():
  op.execute(f"DROP STATISTICS IF EXISTS {STATISTICS}")
  with op.get_context().autocommit_block():
    for name, table, _, _ in INDEXES:
      op.drop_index(name, table_name=table, postgresql_concurrently=True, if_exists=True)
