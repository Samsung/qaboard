"""
batch_run_counts: how many runs each batch has per status, kept up to date by triggers on `outputs`. The lists of commits
and batches read a few small rows per batch, instead of all the runs of the page (Batch.batches_stats): these are tens of
thousands, all over the table since runs of many batches come at once.

- Each statement that changes runs, whoever sends it (the API, a job, SQL by hand), adds a row per batch with what it
  changed: +1 pending, or -1 pending +1 valid... A batch's counts are the sum of its rows. Rows are only ever inserted:
  runs of a batch end at the same time, and updating one row per batch would make them wait for each other, or deadlock.
  They're in the same transaction as the change: readers always see counts that match the runs they'd see.
- Statements that change nothing we count (heartbeats, a run's data...) add no row.
- `compact()` replaces the rows of a batch by their sum, or by nothing for batches without runs. The jobs worker calls it
  all the time (jobs/worker.py). If it's down, counts are still right, and reads get slower as rows add up.
- `fingerprint` sums a hash of each run whose metrics are aggregated (its id and its metrics): the aggregates kept in
  Redis are for a fingerprint (Batch._cached_aggregates). It depends on the runs only, not on how they got there.
- `batch_run_counts_fill(after, until)` compares the counts of the batches with after < id <= until to their runs, and
  adds what's missing. The migration c7e9a1b3d5f8 calls it for the runs from before. It repairs too, e.g. after someone
  changed runs with triggers disabled: SELECT batch_run_counts_fill(0, (SELECT max(id) FROM batches)). It can run at
  any time: each batch's runs and counts are read in the same snapshot.

The same SQL creates them in new databases (models/BatchRunCount.py) and in the migration (a copy: migrations never change).
"""
from sqlalchemy import text

# what we count: {column: condition}, on a row `r` of outputs. NULL statuses (old clients) count for nothing, as before
VALID = "(NOT r.is_failed AND NOT r.is_pending)"
COUNTS = {
  "runs": "true",
  "valid": VALID,
  "pending": "r.is_pending",
  "running": "r.is_running",
  "failed": "r.is_failed",
  # among the valid ones: failed runs are failed
  "missed": f"({VALID} AND r.missed IS NOT NULL)",
  "deleted": "r.deleted",
}
# The runs whose metrics Batch._aggregate reads: keep both the same
AGGREGATED = "(r.is_failed IS NOT TRUE AND r.is_pending IS NOT TRUE AND r.deleted IS NOT TRUE)"
FINGERPRINT = f"CASE WHEN {AGGREGATED} THEN hashtextextended(r.id::text || ':' || jsonb_hash_extended(r.metrics, 0)::text, 0) ELSE 0 END"

COLUMNS = (*COUNTS, "fingerprint")

# pg_advisory_xact_lock key: two fills at once would both add what's missing
FILL_LOCK = 802_518


def _sums(sign: str = "1") -> str:
  """The counts of rows `r` of outputs, times `sign` (1 or -1: rows that were there before)"""
  return ", ".join([
    *(f"coalesce(sum({sign}) FILTER (WHERE {condition}), 0) AS {name}" for name, condition in COUNTS.items()),
    f"coalesce(sum({sign} * ({FINGERPRINT})::numeric), 0) AS fingerprint",
  ])


def sync_sql() -> str:
  """The functions and triggers (CREATE OR REPLACE: run it again to update them)"""
  columns = ", ".join(COLUMNS)
  changed = " OR ".join(f"c.{name} <> 0" for name in COLUMNS)
  read = "id, batch_id, is_pending, is_running, is_failed, deleted, missed, metrics"
  def add(rows, sign="1"):
    return f"""
    INSERT INTO batch_run_counts (batch_id, {columns})
    SELECT c.* FROM (SELECT r.batch_id, {_sums(sign)} FROM {rows} r WHERE r.batch_id IS NOT NULL GROUP BY r.batch_id) c
    WHERE {changed};"""
  return f"""
CREATE OR REPLACE FUNCTION batch_run_counts_sync() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN{add("new_runs")}
  ELSIF TG_OP = 'DELETE' THEN{add("old_runs", "-1")}
  ELSE{add(f"(SELECT 1 AS sign, {read} FROM new_runs UNION ALL SELECT -1, {read} FROM old_runs)", "r.sign")}
  END IF;
  RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION batch_run_counts_fill(after integer, until integer) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
  added bigint;
BEGIN
  PERFORM pg_advisory_xact_lock({FILL_LOCK});
  INSERT INTO batch_run_counts (batch_id, {columns})
  SELECT c.* FROM (
    SELECT batch_id, {", ".join(f"sum({name}) AS {name}" for name in COLUMNS)} FROM (
      SELECT r.batch_id, {_sums()} FROM outputs r WHERE r.batch_id > after AND r.batch_id <= until GROUP BY r.batch_id
      UNION ALL
      SELECT batch_id, {", ".join(f"-{name}" for name in COLUMNS)} FROM batch_run_counts WHERE batch_id > after AND batch_id <= until
    ) known GROUP BY batch_id
  ) c WHERE {changed};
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


READ_SQL = text(f"""
  SELECT batch_id, {", ".join(f"sum({name}) AS {name}" for name in COLUMNS)}
  FROM batch_run_counts WHERE batch_id = ANY(:batch_ids) GROUP BY batch_id HAVING sum(runs) > 0
""")


def read(session, batch_ids) -> dict:
  """{batch_id: {'runs': 10, 'valid': 8, ..., 'fingerprint': ...}}, without the batches that have no runs"""
  return {batch_id: dict(zip(COLUMNS, map(int, counts)))
          for batch_id, *counts in session.execute(READ_SQL, {"batch_ids": list(batch_ids)})}


# One statement: readers see the rows or their sum, never both nor none. Only this changes or locks rows, and SKIP LOCKED
# leaves those another worker is summing: no one waits.
COMPACT_SQL = text(f"""
  WITH several AS (
    SELECT batch_id FROM batch_run_counts WHERE batch_id IN (SELECT batch_id FROM batch_run_counts WHERE id > :since)
    GROUP BY batch_id HAVING count(*) > 1 LIMIT :limit
  ), picked AS (
    SELECT id FROM batch_run_counts WHERE batch_id IN (SELECT batch_id FROM several) FOR UPDATE SKIP LOCKED
  ), gone AS (
    DELETE FROM batch_run_counts WHERE id IN (SELECT id FROM picked) RETURNING *
  ), added AS (
    INSERT INTO batch_run_counts (batch_id, {", ".join(COLUMNS)})
    SELECT c.* FROM (SELECT batch_id, {", ".join(f"sum({name}) AS {name}" for name in COLUMNS)} FROM gone GROUP BY batch_id) c
    WHERE {" OR ".join(f"c.{name} <> 0" for name in COLUMNS)}
  )
  SELECT count(*) FROM gone
""")
# batches per transaction
COMPACT_BATCHES = 1000


def compact(session, since: int = 0, stopping=lambda: False) -> int:
  """
  Replaces the rows of each batch by their sum, for the batches that got rows after the id `since` (0: all of them), in
  small transactions. Returns the latest id when it started: the next `since`. Transactions that were open then can
  save rows with a lower id: call it with 0 from time to time.
  """
  latest = session.execute(text("SELECT coalesce(max(id), 0) FROM batch_run_counts")).scalar()
  if latest > since:
    while session.execute(COMPACT_SQL, {"since": since, "limit": COMPACT_BATCHES}).scalar():
      session.commit()
      if stopping():
        break
  session.commit()
  return latest
