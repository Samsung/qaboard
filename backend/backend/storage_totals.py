"""
storage_totals: what each user stores in each project, the sum of their rows of `storage_usage` (one per batch and user:
100 000s on a big server), kept up to date by triggers on it. Quotas, that are read when people upload files, and the totals
of the storage pages read a few rows per project or user.

Like the batches' counts of runs (backend/run_counts.py, that says more):
- Each statement that changes storage_usage adds a row per project and user with what it changed, in the same transaction:
  the totals are the sum of the rows, and readers always see those of the rows of storage_usage they'd see. Rows are only
  ever inserted, so nobody waits. Nothing changed: no row.
- `compact()` replaces the rows of a project and user by their sum. The jobs worker calls it (jobs/worker.py).
- `storage_totals_fill()` compares the totals to storage_usage and adds what's missing. The migration d5f7b9c1e3a6 calls it, and
  the job that computes every usage again, each night: it repairs what someone changed with triggers disabled.

Only sums that a change can be added to or taken from. What isn't in there is read from storage_usage: how many batches and
commits there are (several people can have runs in the same), and dates.

The same SQL creates them in new databases (models/StorageTotal.py) and in the migration (a copy: migrations never change).
"""
from sqlalchemy import text


# {column: what each row `u` of storage_usage counts for}
SUMS = {
  "runs": "u.nb_runs",
  "bytes": "u.bytes",
  "deleted_runs": "u.deleted_runs",
  "deleted_bytes": "u.deleted_bytes",
  "deleted_unmeasured": "u.deleted_unmeasured",
  # what quotas count, on the server's storage and in the project's own bucket
  "server": "greatest(u.bytes - u.bucket_bytes, 0) + u.deleted_bytes",
  "bucket": "u.bucket_bytes + u.deleted_bucket_bytes",
}
KEYS = "project_id, user_name"
SUM_ROWS = ", ".join(f"sum({name}) AS {name}" for name in SUMS)
CHANGED = " OR ".join(f"c.{name} <> 0" for name in SUMS)

# pg_advisory_xact_lock key: two fills at once would both add what's missing
FILL_LOCK = 802_519


def functions_sql() -> str:
  """The functions (CREATE OR REPLACE: run it again to update them)"""
  columns = ", ".join(SUMS)
  def of(rows, sign=""):
    return f"SELECT {KEYS}, {', '.join(f'{sign}({value}) AS {name}' for name, value in SUMS.items())} FROM {rows} u"
  def add(rows):
    return f"""
    INSERT INTO storage_totals ({KEYS}, {columns})
    SELECT c.* FROM (SELECT {KEYS}, {SUM_ROWS} FROM (
      {rows}
    ) r GROUP BY {KEYS}) c WHERE {CHANGED};"""
  both = "\n      UNION ALL "
  return f"""
CREATE OR REPLACE FUNCTION storage_totals_sync() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN{add(of("new_usage"))}
  ELSIF TG_OP = 'DELETE' THEN{add(of("old_usage", "-"))}
  ELSE{add(of("new_usage") + both + of("old_usage", "-"))}
  END IF;
  RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION storage_totals_fill() RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
  added bigint;
BEGIN
  PERFORM pg_advisory_xact_lock({FILL_LOCK});{add(of("storage_usage") + both + f"SELECT {KEYS}, {', '.join(f'-{name}' for name in SUMS)} FROM storage_totals")}
  GET DIAGNOSTICS added = ROW_COUNT;
  RETURN added;
END $$;
"""


# The triggers that call them. INSERT ... ON CONFLICT DO UPDATE calls both of the first two, each with its rows
TRIGGERS_SQL = """
DROP TRIGGER IF EXISTS storage_totals_inserted ON storage_usage;
CREATE TRIGGER storage_totals_inserted AFTER INSERT ON storage_usage
  REFERENCING NEW TABLE AS new_usage FOR EACH STATEMENT EXECUTE FUNCTION storage_totals_sync();
DROP TRIGGER IF EXISTS storage_totals_updated ON storage_usage;
CREATE TRIGGER storage_totals_updated AFTER UPDATE ON storage_usage
  REFERENCING OLD TABLE AS old_usage NEW TABLE AS new_usage FOR EACH STATEMENT EXECUTE FUNCTION storage_totals_sync();
DROP TRIGGER IF EXISTS storage_totals_deleted ON storage_usage;
CREATE TRIGGER storage_totals_deleted AFTER DELETE ON storage_usage
  REFERENCING OLD TABLE AS old_usage FOR EACH STATEMENT EXECUTE FUNCTION storage_totals_sync();
"""


def sync_sql() -> str:
  return functions_sql() + TRIGGERS_SQL


def rows_sql(where: str = "TRUE") -> str:
  """
  The totals, a row per project and user (`where` is on project_id and user_name). Not those who have no row left in
  storage_usage: each of its rows has runs, deleted or not.
  """
  return f"SELECT {KEYS}, {SUM_ROWS} FROM storage_totals WHERE ({where}) GROUP BY {KEYS} HAVING sum(runs) + sum(deleted_runs) > 0"


# One statement: readers see the rows or their sum. SKIP LOCKED: two workers don't wait for each other
COMPACT_SQL = text(f"""
  WITH several AS (
    SELECT {KEYS} FROM storage_totals WHERE ({KEYS}) IN (SELECT {KEYS} FROM storage_totals WHERE id > :since)
    GROUP BY {KEYS} HAVING count(*) > 1 LIMIT :limit
  ), picked AS (
    SELECT id FROM storage_totals WHERE ({KEYS}) IN (SELECT {KEYS} FROM several) FOR UPDATE SKIP LOCKED
  ), gone AS (
    DELETE FROM storage_totals WHERE id IN (SELECT id FROM picked) RETURNING *
  ), added AS (
    INSERT INTO storage_totals ({KEYS}, {", ".join(SUMS)})
    SELECT c.* FROM (SELECT {KEYS}, {SUM_ROWS} FROM gone GROUP BY {KEYS}) c WHERE {CHANGED}
  )
  SELECT count(*) FROM gone
""")
# projects and users per transaction
COMPACT_ROWS = 1000


def compact(session, since: int = 0, stopping=lambda: False) -> int:
  """
  Replaces the rows of each project and user by their sum, for those that got rows after the id `since` (0: all of them).
  Returns the next `since`. Transactions that were open then can save rows with a lower id: call it with 0 from time to time.
  """
  latest = session.execute(text("SELECT coalesce(max(id), 0) FROM storage_totals")).scalar()
  if latest > since:
    while session.execute(COMPACT_SQL, {"since": since, "limit": COMPACT_ROWS}).scalar():
      session.commit()
      if stopping():
        break
  session.commit()
  return latest


def fill(session) -> int:
  """Repairs the totals. Returns how many weren't what storage_usage says. Commits."""
  repaired = session.execute(text("SELECT storage_totals_fill()")).scalar()
  session.commit()
  return repaired
