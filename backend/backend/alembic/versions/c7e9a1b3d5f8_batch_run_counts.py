"""How many runs each batch has per status, kept by triggers on outputs (backend/run_counts.py)

The lists of commits and batches read them instead of every run. Creates the table and the triggers, then counts the
runs from before, 1000 batches at a time: each chunk reads its runs once (about 10 s per million runs when they're
in memory). Runs keep coming meanwhile. If it stops, run it again: it adds only what's missing.

Revision ID: c7e9a1b3d5f8
Revises: a9c1e3f5b7d2
Create Date: 2026-12-28 16:30:00.000000

"""
import logging

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c7e9a1b3d5f8'
down_revision = 'a9c1e3f5b7d2'
branch_labels = None
depends_on = None

logger = logging.getLogger('alembic.runtime.migration')

# a copy of run_counts.sync_sql(): migrations never change
SYNC_SQL = """
CREATE OR REPLACE FUNCTION batch_run_counts_sync() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    INSERT INTO batch_run_counts (batch_id, runs, valid, pending, running, failed, missed, deleted, fingerprint)
    SELECT c.* FROM (SELECT r.batch_id, coalesce(sum(1) FILTER (WHERE true), 0) AS runs, coalesce(sum(1) FILTER (WHERE (NOT r.is_failed AND NOT r.is_pending)), 0) AS valid, coalesce(sum(1) FILTER (WHERE r.is_pending), 0) AS pending, coalesce(sum(1) FILTER (WHERE r.is_running), 0) AS running, coalesce(sum(1) FILTER (WHERE r.is_failed), 0) AS failed, coalesce(sum(1) FILTER (WHERE ((NOT r.is_failed AND NOT r.is_pending) AND r.missed IS NOT NULL)), 0) AS missed, coalesce(sum(1) FILTER (WHERE r.deleted), 0) AS deleted, coalesce(sum(1 * (CASE WHEN (r.is_failed IS NOT TRUE AND r.is_pending IS NOT TRUE AND r.deleted IS NOT TRUE) THEN hashtextextended(r.id::text || ':' || jsonb_hash_extended(r.metrics, 0)::text, 0) ELSE 0 END)::numeric), 0) AS fingerprint FROM new_runs r WHERE r.batch_id IS NOT NULL GROUP BY r.batch_id) c
    WHERE c.runs <> 0 OR c.valid <> 0 OR c.pending <> 0 OR c.running <> 0 OR c.failed <> 0 OR c.missed <> 0 OR c.deleted <> 0 OR c.fingerprint <> 0;
  ELSIF TG_OP = 'DELETE' THEN
    INSERT INTO batch_run_counts (batch_id, runs, valid, pending, running, failed, missed, deleted, fingerprint)
    SELECT c.* FROM (SELECT r.batch_id, coalesce(sum(-1) FILTER (WHERE true), 0) AS runs, coalesce(sum(-1) FILTER (WHERE (NOT r.is_failed AND NOT r.is_pending)), 0) AS valid, coalesce(sum(-1) FILTER (WHERE r.is_pending), 0) AS pending, coalesce(sum(-1) FILTER (WHERE r.is_running), 0) AS running, coalesce(sum(-1) FILTER (WHERE r.is_failed), 0) AS failed, coalesce(sum(-1) FILTER (WHERE ((NOT r.is_failed AND NOT r.is_pending) AND r.missed IS NOT NULL)), 0) AS missed, coalesce(sum(-1) FILTER (WHERE r.deleted), 0) AS deleted, coalesce(sum(-1 * (CASE WHEN (r.is_failed IS NOT TRUE AND r.is_pending IS NOT TRUE AND r.deleted IS NOT TRUE) THEN hashtextextended(r.id::text || ':' || jsonb_hash_extended(r.metrics, 0)::text, 0) ELSE 0 END)::numeric), 0) AS fingerprint FROM old_runs r WHERE r.batch_id IS NOT NULL GROUP BY r.batch_id) c
    WHERE c.runs <> 0 OR c.valid <> 0 OR c.pending <> 0 OR c.running <> 0 OR c.failed <> 0 OR c.missed <> 0 OR c.deleted <> 0 OR c.fingerprint <> 0;
  ELSE
    INSERT INTO batch_run_counts (batch_id, runs, valid, pending, running, failed, missed, deleted, fingerprint)
    SELECT c.* FROM (SELECT r.batch_id, coalesce(sum(r.sign) FILTER (WHERE true), 0) AS runs, coalesce(sum(r.sign) FILTER (WHERE (NOT r.is_failed AND NOT r.is_pending)), 0) AS valid, coalesce(sum(r.sign) FILTER (WHERE r.is_pending), 0) AS pending, coalesce(sum(r.sign) FILTER (WHERE r.is_running), 0) AS running, coalesce(sum(r.sign) FILTER (WHERE r.is_failed), 0) AS failed, coalesce(sum(r.sign) FILTER (WHERE ((NOT r.is_failed AND NOT r.is_pending) AND r.missed IS NOT NULL)), 0) AS missed, coalesce(sum(r.sign) FILTER (WHERE r.deleted), 0) AS deleted, coalesce(sum(r.sign * (CASE WHEN (r.is_failed IS NOT TRUE AND r.is_pending IS NOT TRUE AND r.deleted IS NOT TRUE) THEN hashtextextended(r.id::text || ':' || jsonb_hash_extended(r.metrics, 0)::text, 0) ELSE 0 END)::numeric), 0) AS fingerprint FROM (SELECT 1 AS sign, id, batch_id, is_pending, is_running, is_failed, deleted, missed, metrics FROM new_runs UNION ALL SELECT -1, id, batch_id, is_pending, is_running, is_failed, deleted, missed, metrics FROM old_runs) r WHERE r.batch_id IS NOT NULL GROUP BY r.batch_id) c
    WHERE c.runs <> 0 OR c.valid <> 0 OR c.pending <> 0 OR c.running <> 0 OR c.failed <> 0 OR c.missed <> 0 OR c.deleted <> 0 OR c.fingerprint <> 0;
  END IF;
  RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION batch_run_counts_fill(after integer, until integer) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
  added bigint;
BEGIN
  PERFORM pg_advisory_xact_lock(802518);
  INSERT INTO batch_run_counts (batch_id, runs, valid, pending, running, failed, missed, deleted, fingerprint)
  SELECT c.* FROM (
    SELECT batch_id, sum(runs) AS runs, sum(valid) AS valid, sum(pending) AS pending, sum(running) AS running, sum(failed) AS failed, sum(missed) AS missed, sum(deleted) AS deleted, sum(fingerprint) AS fingerprint FROM (
      SELECT r.batch_id, coalesce(sum(1) FILTER (WHERE true), 0) AS runs, coalesce(sum(1) FILTER (WHERE (NOT r.is_failed AND NOT r.is_pending)), 0) AS valid, coalesce(sum(1) FILTER (WHERE r.is_pending), 0) AS pending, coalesce(sum(1) FILTER (WHERE r.is_running), 0) AS running, coalesce(sum(1) FILTER (WHERE r.is_failed), 0) AS failed, coalesce(sum(1) FILTER (WHERE ((NOT r.is_failed AND NOT r.is_pending) AND r.missed IS NOT NULL)), 0) AS missed, coalesce(sum(1) FILTER (WHERE r.deleted), 0) AS deleted, coalesce(sum(1 * (CASE WHEN (r.is_failed IS NOT TRUE AND r.is_pending IS NOT TRUE AND r.deleted IS NOT TRUE) THEN hashtextextended(r.id::text || ':' || jsonb_hash_extended(r.metrics, 0)::text, 0) ELSE 0 END)::numeric), 0) AS fingerprint FROM outputs r WHERE r.batch_id > after AND r.batch_id <= until GROUP BY r.batch_id
      UNION ALL
      SELECT batch_id, -runs, -valid, -pending, -running, -failed, -missed, -deleted, -fingerprint FROM batch_run_counts WHERE batch_id > after AND batch_id <= until
    ) known GROUP BY batch_id
  ) c WHERE c.runs <> 0 OR c.valid <> 0 OR c.pending <> 0 OR c.running <> 0 OR c.failed <> 0 OR c.missed <> 0 OR c.deleted <> 0 OR c.fingerprint <> 0;
  GET DIAGNOSTICS added = ROW_COUNT;
  RETURN added;
END $$;

DROP TRIGGER IF EXISTS outputs_counts_inserted ON outputs;
CREATE TRIGGER outputs_counts_inserted AFTER INSERT ON outputs
  REFERENCING NEW TABLE AS new_runs FOR EACH STATEMENT EXECUTE FUNCTION batch_run_counts_sync();
DROP TRIGGER IF EXISTS outputs_counts_updated ON outputs;
CREATE TRIGGER outputs_counts_updated AFTER UPDATE ON outputs
  REFERENCING OLD TABLE AS old_runs NEW TABLE AS new_runs FOR EACH STATEMENT EXECUTE FUNCTION batch_run_counts_sync();
DROP TRIGGER IF EXISTS outputs_counts_deleted ON outputs;
CREATE TRIGGER outputs_counts_deleted AFTER DELETE ON outputs
  REFERENCING OLD TABLE AS old_runs FOR EACH STATEMENT EXECUTE FUNCTION batch_run_counts_sync();
"""

BATCHES = 1000


def upgrade():
  bind = op.get_bind()
  # The app creates missing tables when it starts (Base.metadata.create_all): it may be there already, not filled
  if not sa.inspect(bind).has_table('batch_run_counts'):
    op.create_table(
      'batch_run_counts',
      sa.Column('id', sa.BigInteger(), primary_key=True),
      sa.Column('batch_id', sa.Integer(), nullable=False),
      *[sa.Column(name, sa.Integer(), nullable=False) for name in ('runs', 'valid', 'pending', 'running', 'failed', 'missed', 'deleted')],
      sa.Column('fingerprint', sa.Numeric(), nullable=False),
    )
    op.create_index('ix_batch_run_counts_batch_id', 'batch_run_counts', ['batch_id'])
  # CREATE TRIGGER waits for the transactions that write runs: from its commit on, every change is counted
  bind.exec_driver_sql(SYNC_SQL)

  # Then the runs from before. Each chunk is a transaction, and compares runs and counts in the same snapshot
  with op.get_context().autocommit_block():
    bind = op.get_bind()
    last = bind.execute(sa.text("SELECT coalesce(max(id), 0) FROM batches")).scalar() or 0
    for after in range(0, last, BATCHES):
      bind.execute(sa.text("SELECT batch_run_counts_fill(:after, :until)"), {"after": after, "until": after + BATCHES})
      if after and after % (50 * BATCHES) == 0:
        logger.info(f"batch_run_counts: batches up to id {after} of {last}")
    bind.execute(sa.text("ANALYZE batch_run_counts"))


def downgrade():
  for name in ('inserted', 'updated', 'deleted'):
    op.execute(f"DROP TRIGGER IF EXISTS outputs_counts_{name} ON outputs")
  op.execute("DROP FUNCTION IF EXISTS batch_run_counts_sync()")
  op.execute("DROP FUNCTION IF EXISTS batch_run_counts_fill(integer, integer)")
  op.execute("DROP TABLE IF EXISTS batch_run_counts")
