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
  Redis are for a fingerprint (Batch._cached). It depends on the runs only, not on how they got there.
- When a batch's runs started, for the Runs page (backend/runs_list.py): `first_started` and `last_started` bound it. They're
  the least and the greatest of the batch's rows, and what a row says of its runs stays when they're deleted or start
  again: all its runs started between them, but maybe none at them. `plain` counts the runs whose start is in the bounds and
  that the counts say everything of (PLAIN). When a batch's `plain` isn't its `runs`, the bounds and the counts aren't
  enough: read its runs. So it is for rows from before these columns, and those a server of the previous version summed.
- `batch_run_counts_fill(after, until)` compares the counts of the batches with after < id <= until to their runs, and
  adds what's missing. The migrations c7e9a1b3d5f8 and 4b19e7d2a6c5 call it for the runs from before. It repairs too, e.g. after someone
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

# When a run started, for the Runs page. Without any date: it can be anywhere
STARTED = "coalesce(r.started_at, r.queued_at, r.created_date"
FIRST, LAST = f"min({STARTED}, '-infinity'))", f"max({STARTED}, 'infinity'))"
# Runs that are pending, running, failed or valid, and only one of them (running is pending too). Not the iterations of
# `qa optimize`, that the Runs page leaves out
PLAIN = """(r.output_type IS DISTINCT FROM 'optim_iteration' AND r.is_pending IS NOT NULL AND r.is_failed IS NOT NULL
      AND NOT (r.is_pending AND r.is_failed) AND (r.is_running IS NOT TRUE OR r.is_pending))"""
# {column: how rows add up}
BOUNDS = {"first_started": "min", "last_started": "max"}
SUMMED = (*COLUMNS, "plain")
ALL = (*SUMMED, *BOUNDS)

# pg_advisory_xact_lock key: two fills at once would both add what's missing
FILL_LOCK = 802_518


def _sums(sign: str = "1") -> str:
  """The counts of rows `r` of outputs, times `sign` (1 or -1: rows that were there before)"""
  return ", ".join([
    *(f"coalesce(sum({sign}) FILTER (WHERE {condition}), 0) AS {name}" for name, condition in COUNTS.items()),
    f"coalesce(sum({sign} * ({FINGERPRINT})::numeric), 0) AS fingerprint",
    f"coalesce(sum({sign}) FILTER (WHERE {PLAIN}), 0) AS plain",
    f"{FIRST} AS first_started",
    f"{LAST} AS last_started",
  ])


# What the rows of a batch say together
SUM_ROWS = ", ".join([*(f"sum({name}) AS {name}" for name in SUMMED), *(f"{how}({name}) AS {name}" for name, how in BOUNDS.items())])


def functions_sql() -> str:
  """The functions (CREATE OR REPLACE: run it again to update them)"""
  columns = ", ".join(ALL)
  values = ", ".join(f"c.{name}" for name in ALL)
  changed = " OR ".join(f"c.{name} <> 0" for name in SUMMED)
  read = "id, batch_id, output_type, is_pending, is_running, is_failed, deleted, missed, metrics, started_at, queued_at, created_date"
  # Runs that start again: the bounds have to follow, even when nothing we count changes
  now, before = "FILTER (WHERE r.sign = 1)", "FILTER (WHERE r.sign = -1)"
  moved = f"coalesce({FIRST} {now} < {FIRST} {before} OR {LAST} {now} > {LAST} {before}, false)"
  def add(rows, sign="1"):
    return f"""
    INSERT INTO batch_run_counts (batch_id, {columns})
    SELECT c.batch_id, {values} FROM (
      SELECT r.batch_id, {_sums(sign)}, {moved if sign == "r.sign" else "false"} AS moved
      FROM {rows} r WHERE r.batch_id IS NOT NULL GROUP BY r.batch_id
    ) c WHERE c.moved OR {changed};"""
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
  SELECT c.batch_id, {values} FROM (
    SELECT batch_id, {SUM_ROWS}, coalesce(min(first_started) < min(known_first) OR max(last_started) > max(known_last), false) AS moved FROM (
      SELECT r.batch_id, {_sums()}, NULL::timestamp AS known_first, NULL::timestamp AS known_last
      FROM outputs r WHERE r.batch_id > after AND r.batch_id <= until GROUP BY r.batch_id
      UNION ALL
      SELECT batch_id, {", ".join(f"-{name}" for name in SUMMED)}, NULL, NULL, first_started, last_started
      FROM batch_run_counts WHERE batch_id > after AND batch_id <= until
    ) known GROUP BY batch_id
  ) c WHERE c.moved OR {changed};
  GET DIAGNOSTICS added = ROW_COUNT;
  RETURN added;
END $$;
"""


# The triggers that call them
TRIGGERS_SQL = """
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


def sync_sql() -> str:
  return functions_sql() + TRIGGERS_SQL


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
    SELECT batch_id, count(*) AS of_batch FROM batch_run_counts WHERE batch_id IN (SELECT batch_id FROM batch_run_counts WHERE id > :since)
    GROUP BY batch_id HAVING count(*) > 1 LIMIT :limit
  ), picked AS (
    SELECT id, batch_id FROM batch_run_counts WHERE batch_id IN (SELECT batch_id FROM several) FOR UPDATE SKIP LOCKED
  ), whole AS (
    -- not the batches another worker is summing: a row that only moves the bounds counts nothing, alone it'd be dropped
    SELECT batch_id FROM picked JOIN several USING (batch_id) GROUP BY batch_id, of_batch HAVING count(*) = of_batch
  ), gone AS (
    DELETE FROM batch_run_counts WHERE id IN (SELECT id FROM picked WHERE batch_id IN (SELECT batch_id FROM whole)) RETURNING *
  ), added AS (
    INSERT INTO batch_run_counts (batch_id, {", ".join(ALL)})
    SELECT c.* FROM (SELECT batch_id, {SUM_ROWS} FROM gone GROUP BY batch_id) c
    WHERE {" OR ".join(f"c.{name} <> 0" for name in SUMMED)}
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
