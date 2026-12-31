"""
What takes space in QA-Board's database: its tables, and how much each scan of the storage uses (Admin > Storage >
Database, api/admin_database.py). Read from PostgreSQL's catalogs and statistics, without reading the tables: instant
on big databases, and the rows are estimates, as of the tables' last (auto)analyze.
"""
from sqlalchemy import text

from .database import db_session


# What the tables that grow are for, by area. The others are "other": small, unless something is wrong
AREAS = {
  'scans': ('storage_scans', 'storage_scan_entries'),
  'jobs': ('jobs', 'job_errors'),
  'runs': ('outputs', 'batches', 'batch_run_counts', 'ci_commits', 'commit_refs', 'git_refs', 'batch_requests', 'deleted_batches', 'storage_usage', 'storage_totals', 'storage_received'),
  'inputs': ('test_inputs', 'input_projects', 'input_metadata', 'metadata_keys', 'metadata_values', 'collections',
             'collection_members', 'collection_versions'),
  'search': ('input_embeddings',),
  'usage': ('usage_events', 'audit_events'),
}
AREA_OF = {table: area for area, tables in AREAS.items() for table in tables}

TABLES_SQL = """
  SELECT c.relname AS name, pg_total_relation_size(c.oid) AS bytes, pg_indexes_size(c.oid) AS index_bytes,
         greatest(coalesce(s.n_live_tup, 0), c.reltuples, 0)::bigint AS rows, coalesce(s.n_dead_tup, 0) AS dead_rows
  FROM pg_class c LEFT JOIN pg_stat_user_tables s ON s.relid = c.oid
  WHERE c.relkind IN ('r', 'm') AND c.relnamespace = 'public'::regnamespace
  ORDER BY 2 DESC, 1
"""


def tables() -> list:
  return [{
    "name": row['name'], "area": AREA_OF.get(row['name'], 'other'), "bytes": int(row['bytes']),
    "index_bytes": int(row['index_bytes']), "rows": int(row['rows']), "dead_rows": int(row['dead_rows']),
  } for row in db_session.execute(text(TABLES_SQL)).mappings()]


def table_bytes(names) -> int:
  """What the tables take on disk, with their indexes"""
  return int(db_session.execute(text("SELECT coalesce(sum(pg_total_relation_size(to_regclass(name))), 0) FROM unnest(CAST(:names AS text[])) name"),
                                {"names": list(names)}).scalar_one())


def overview() -> dict:
  found = tables()
  areas = {}
  for table in found:
    areas[table['area']] = areas.get(table['area'], 0) + table['bytes']
  return {
    "bytes": int(db_session.execute(text("SELECT pg_database_size(current_database())")).scalar_one()),
    "tables": found,
    "areas": areas,
  }


def scan_sizes() -> dict:
  """
  {scan id: {"rows", "bytes"}}: roughly what each scan takes in the database. PostgreSQL's statistics know which share
  of the entries is of each scan. Scans it hasn't seen yet (it analyzes the table some time after they end) aren't there.
  """
  row = db_session.execute(text("""
    SELECT most_common_vals::text::int[] AS scans, most_common_freqs AS shares FROM pg_stats
    WHERE schemaname = 'public' AND tablename = 'storage_scan_entries' AND attname = 'scan_id'""")).first()
  if row is None or not row[0]:
    return {}
  # reltuples, not n_live_tup: counted when the shares were, by the last analyze
  entries = db_session.execute(text("""
    SELECT greatest(reltuples, 0), pg_total_relation_size(oid) FROM pg_class WHERE oid = 'public.storage_scan_entries'::regclass""")).one()
  return {scan_id: {"rows": round(share * entries[0]), "bytes": round(share * entries[1])} for scan_id, share in zip(row[0], row[1])}
