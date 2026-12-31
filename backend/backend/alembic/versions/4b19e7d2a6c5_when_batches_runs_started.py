"""When each batch's runs started, next to its counts of runs (backend/run_counts.py)

The Runs page and the list of experiments read them instead of every run of the project: which batches have the latest
runs, and which have runs of the time window only. Adds the columns to batch_run_counts, updates the function of the triggers
on outputs, then reads the runs from before, 1000 batches at a time like c7e9a1b3d5f8 (about 10 s per million runs when they're in
memory). Meanwhile, and for the batches it didn't read, these pages read the runs as before. If it stops, run it again: it
adds only what's missing.

Revision ID: 4b19e7d2a6c5
Revises: a9c1e3f5b7d8
Create Date: 2027-01-03 10:00:00.000000

"""
import logging

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '4b19e7d2a6c5'
down_revision = 'a9c1e3f5b7d8'
branch_labels = None
depends_on = None

logger = logging.getLogger('alembic.runtime.migration')

# a copy of run_counts.functions_sql(): migrations never change
FUNCTIONS_SQL = """
CREATE OR REPLACE FUNCTION batch_run_counts_sync() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    INSERT INTO batch_run_counts (batch_id, runs, valid, pending, running, failed, missed, deleted, fingerprint, plain, first_started, last_started)
    SELECT c.batch_id, c.runs, c.valid, c.pending, c.running, c.failed, c.missed, c.deleted, c.fingerprint, c.plain, c.first_started, c.last_started FROM (
      SELECT r.batch_id, coalesce(sum(1) FILTER (WHERE true), 0) AS runs, coalesce(sum(1) FILTER (WHERE (NOT r.is_failed AND NOT r.is_pending)), 0) AS valid, coalesce(sum(1) FILTER (WHERE r.is_pending), 0) AS pending, coalesce(sum(1) FILTER (WHERE r.is_running), 0) AS running, coalesce(sum(1) FILTER (WHERE r.is_failed), 0) AS failed, coalesce(sum(1) FILTER (WHERE ((NOT r.is_failed AND NOT r.is_pending) AND r.missed IS NOT NULL)), 0) AS missed, coalesce(sum(1) FILTER (WHERE r.deleted), 0) AS deleted, coalesce(sum(1 * (CASE WHEN (r.is_failed IS NOT TRUE AND r.is_pending IS NOT TRUE AND r.deleted IS NOT TRUE) THEN hashtextextended(r.id::text || ':' || jsonb_hash_extended(r.metrics, 0)::text, 0) ELSE 0 END)::numeric), 0) AS fingerprint, coalesce(sum(1) FILTER (WHERE (r.output_type IS DISTINCT FROM 'optim_iteration' AND r.is_pending IS NOT NULL AND r.is_failed IS NOT NULL
      AND NOT (r.is_pending AND r.is_failed) AND (r.is_running IS NOT TRUE OR r.is_pending))), 0) AS plain, min(coalesce(r.started_at, r.queued_at, r.created_date, '-infinity')) AS first_started, max(coalesce(r.started_at, r.queued_at, r.created_date, 'infinity')) AS last_started, false AS moved
      FROM new_runs r WHERE r.batch_id IS NOT NULL GROUP BY r.batch_id
    ) c WHERE c.moved OR c.runs <> 0 OR c.valid <> 0 OR c.pending <> 0 OR c.running <> 0 OR c.failed <> 0 OR c.missed <> 0 OR c.deleted <> 0 OR c.fingerprint <> 0 OR c.plain <> 0;
  ELSIF TG_OP = 'DELETE' THEN
    INSERT INTO batch_run_counts (batch_id, runs, valid, pending, running, failed, missed, deleted, fingerprint, plain, first_started, last_started)
    SELECT c.batch_id, c.runs, c.valid, c.pending, c.running, c.failed, c.missed, c.deleted, c.fingerprint, c.plain, c.first_started, c.last_started FROM (
      SELECT r.batch_id, coalesce(sum(-1) FILTER (WHERE true), 0) AS runs, coalesce(sum(-1) FILTER (WHERE (NOT r.is_failed AND NOT r.is_pending)), 0) AS valid, coalesce(sum(-1) FILTER (WHERE r.is_pending), 0) AS pending, coalesce(sum(-1) FILTER (WHERE r.is_running), 0) AS running, coalesce(sum(-1) FILTER (WHERE r.is_failed), 0) AS failed, coalesce(sum(-1) FILTER (WHERE ((NOT r.is_failed AND NOT r.is_pending) AND r.missed IS NOT NULL)), 0) AS missed, coalesce(sum(-1) FILTER (WHERE r.deleted), 0) AS deleted, coalesce(sum(-1 * (CASE WHEN (r.is_failed IS NOT TRUE AND r.is_pending IS NOT TRUE AND r.deleted IS NOT TRUE) THEN hashtextextended(r.id::text || ':' || jsonb_hash_extended(r.metrics, 0)::text, 0) ELSE 0 END)::numeric), 0) AS fingerprint, coalesce(sum(-1) FILTER (WHERE (r.output_type IS DISTINCT FROM 'optim_iteration' AND r.is_pending IS NOT NULL AND r.is_failed IS NOT NULL
      AND NOT (r.is_pending AND r.is_failed) AND (r.is_running IS NOT TRUE OR r.is_pending))), 0) AS plain, min(coalesce(r.started_at, r.queued_at, r.created_date, '-infinity')) AS first_started, max(coalesce(r.started_at, r.queued_at, r.created_date, 'infinity')) AS last_started, false AS moved
      FROM old_runs r WHERE r.batch_id IS NOT NULL GROUP BY r.batch_id
    ) c WHERE c.moved OR c.runs <> 0 OR c.valid <> 0 OR c.pending <> 0 OR c.running <> 0 OR c.failed <> 0 OR c.missed <> 0 OR c.deleted <> 0 OR c.fingerprint <> 0 OR c.plain <> 0;
  ELSE
    INSERT INTO batch_run_counts (batch_id, runs, valid, pending, running, failed, missed, deleted, fingerprint, plain, first_started, last_started)
    SELECT c.batch_id, c.runs, c.valid, c.pending, c.running, c.failed, c.missed, c.deleted, c.fingerprint, c.plain, c.first_started, c.last_started FROM (
      SELECT r.batch_id, coalesce(sum(r.sign) FILTER (WHERE true), 0) AS runs, coalesce(sum(r.sign) FILTER (WHERE (NOT r.is_failed AND NOT r.is_pending)), 0) AS valid, coalesce(sum(r.sign) FILTER (WHERE r.is_pending), 0) AS pending, coalesce(sum(r.sign) FILTER (WHERE r.is_running), 0) AS running, coalesce(sum(r.sign) FILTER (WHERE r.is_failed), 0) AS failed, coalesce(sum(r.sign) FILTER (WHERE ((NOT r.is_failed AND NOT r.is_pending) AND r.missed IS NOT NULL)), 0) AS missed, coalesce(sum(r.sign) FILTER (WHERE r.deleted), 0) AS deleted, coalesce(sum(r.sign * (CASE WHEN (r.is_failed IS NOT TRUE AND r.is_pending IS NOT TRUE AND r.deleted IS NOT TRUE) THEN hashtextextended(r.id::text || ':' || jsonb_hash_extended(r.metrics, 0)::text, 0) ELSE 0 END)::numeric), 0) AS fingerprint, coalesce(sum(r.sign) FILTER (WHERE (r.output_type IS DISTINCT FROM 'optim_iteration' AND r.is_pending IS NOT NULL AND r.is_failed IS NOT NULL
      AND NOT (r.is_pending AND r.is_failed) AND (r.is_running IS NOT TRUE OR r.is_pending))), 0) AS plain, min(coalesce(r.started_at, r.queued_at, r.created_date, '-infinity')) AS first_started, max(coalesce(r.started_at, r.queued_at, r.created_date, 'infinity')) AS last_started, coalesce(min(coalesce(r.started_at, r.queued_at, r.created_date, '-infinity')) FILTER (WHERE r.sign = 1) < min(coalesce(r.started_at, r.queued_at, r.created_date, '-infinity')) FILTER (WHERE r.sign = -1) OR max(coalesce(r.started_at, r.queued_at, r.created_date, 'infinity')) FILTER (WHERE r.sign = 1) > max(coalesce(r.started_at, r.queued_at, r.created_date, 'infinity')) FILTER (WHERE r.sign = -1), false) AS moved
      FROM (SELECT 1 AS sign, id, batch_id, output_type, is_pending, is_running, is_failed, deleted, missed, metrics, started_at, queued_at, created_date FROM new_runs UNION ALL SELECT -1, id, batch_id, output_type, is_pending, is_running, is_failed, deleted, missed, metrics, started_at, queued_at, created_date FROM old_runs) r WHERE r.batch_id IS NOT NULL GROUP BY r.batch_id
    ) c WHERE c.moved OR c.runs <> 0 OR c.valid <> 0 OR c.pending <> 0 OR c.running <> 0 OR c.failed <> 0 OR c.missed <> 0 OR c.deleted <> 0 OR c.fingerprint <> 0 OR c.plain <> 0;
  END IF;
  RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION batch_run_counts_fill(after integer, until integer) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
  added bigint;
BEGIN
  PERFORM pg_advisory_xact_lock(802518);
  INSERT INTO batch_run_counts (batch_id, runs, valid, pending, running, failed, missed, deleted, fingerprint, plain, first_started, last_started)
  SELECT c.batch_id, c.runs, c.valid, c.pending, c.running, c.failed, c.missed, c.deleted, c.fingerprint, c.plain, c.first_started, c.last_started FROM (
    SELECT batch_id, sum(runs) AS runs, sum(valid) AS valid, sum(pending) AS pending, sum(running) AS running, sum(failed) AS failed, sum(missed) AS missed, sum(deleted) AS deleted, sum(fingerprint) AS fingerprint, sum(plain) AS plain, min(first_started) AS first_started, max(last_started) AS last_started, coalesce(min(first_started) < min(known_first) OR max(last_started) > max(known_last), false) AS moved FROM (
      SELECT r.batch_id, coalesce(sum(1) FILTER (WHERE true), 0) AS runs, coalesce(sum(1) FILTER (WHERE (NOT r.is_failed AND NOT r.is_pending)), 0) AS valid, coalesce(sum(1) FILTER (WHERE r.is_pending), 0) AS pending, coalesce(sum(1) FILTER (WHERE r.is_running), 0) AS running, coalesce(sum(1) FILTER (WHERE r.is_failed), 0) AS failed, coalesce(sum(1) FILTER (WHERE ((NOT r.is_failed AND NOT r.is_pending) AND r.missed IS NOT NULL)), 0) AS missed, coalesce(sum(1) FILTER (WHERE r.deleted), 0) AS deleted, coalesce(sum(1 * (CASE WHEN (r.is_failed IS NOT TRUE AND r.is_pending IS NOT TRUE AND r.deleted IS NOT TRUE) THEN hashtextextended(r.id::text || ':' || jsonb_hash_extended(r.metrics, 0)::text, 0) ELSE 0 END)::numeric), 0) AS fingerprint, coalesce(sum(1) FILTER (WHERE (r.output_type IS DISTINCT FROM 'optim_iteration' AND r.is_pending IS NOT NULL AND r.is_failed IS NOT NULL
      AND NOT (r.is_pending AND r.is_failed) AND (r.is_running IS NOT TRUE OR r.is_pending))), 0) AS plain, min(coalesce(r.started_at, r.queued_at, r.created_date, '-infinity')) AS first_started, max(coalesce(r.started_at, r.queued_at, r.created_date, 'infinity')) AS last_started, NULL::timestamp AS known_first, NULL::timestamp AS known_last
      FROM outputs r WHERE r.batch_id > after AND r.batch_id <= until GROUP BY r.batch_id
      UNION ALL
      SELECT batch_id, -runs, -valid, -pending, -running, -failed, -missed, -deleted, -fingerprint, -plain, NULL, NULL, first_started, last_started
      FROM batch_run_counts WHERE batch_id > after AND batch_id <= until
    ) known GROUP BY batch_id
  ) c WHERE c.moved OR c.runs <> 0 OR c.valid <> 0 OR c.pending <> 0 OR c.running <> 0 OR c.failed <> 0 OR c.missed <> 0 OR c.deleted <> 0 OR c.fingerprint <> 0 OR c.plain <> 0;
  GET DIAGNOSTICS added = ROW_COUNT;
  RETURN added;
END $$;
"""

BATCHES = 1000


def upgrade():
  bind = op.get_bind()
  # NULL and 0: we don't know yet. New databases get the table from the models, with the columns
  op.execute("ALTER TABLE batch_run_counts ADD COLUMN IF NOT EXISTS plain integer NOT NULL DEFAULT 0, "
             "ADD COLUMN IF NOT EXISTS first_started timestamp, ADD COLUMN IF NOT EXISTS last_started timestamp")
  # the triggers call the new function from their next statement on
  bind.exec_driver_sql(FUNCTIONS_SQL)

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
  # the functions of before, first: those of now write the columns
  before = op.get_context().script.get_revision('c7e9a1b3d5f8').module.SYNC_SQL
  op.get_bind().exec_driver_sql(before[:before.index('DROP TRIGGER')])
  op.execute("ALTER TABLE batch_run_counts DROP COLUMN IF EXISTS plain, DROP COLUMN IF EXISTS first_started, DROP COLUMN IF EXISTS last_started")
