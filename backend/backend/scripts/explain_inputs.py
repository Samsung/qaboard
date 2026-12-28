"""
The Inputs page's queries for a project, as the server sends them for its unfiltered first load, with PostgreSQL's
plans (EXPLAIN ANALYZE, BUFFERS): where their time goes on this server's data.

    docker compose exec backend python -m backend.scripts.explain_inputs 'group/project' [--user USER_NAME]

Read only: it runs the queries the page runs, and rolls back. The plans name tables and indexes, no inputs' paths.
"""
import argparse
import os
import re
import time


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('project')
  parser.add_argument('--user', default=None, help="whose home folders count as theirs (QABOARD_HOME_FOLDERS)")
  args = parser.parse_args()

  from backend.flask_app import app  # noqa: F401  (configures the database)
  from backend import input_catalog as catalog, input_files
  from backend.database import db_session
  from backend.api.inputs import HOME_FOLDERS

  projects = catalog.scope_projects(args.project)
  own = [f.replace('{user}', args.user).rstrip('/') for f in HOME_FOLDERS] if args.user else []
  # like the web app's first load: live=1, unreachable=hide, sort=last_run
  filters = catalog.InputFilters(live=True, reach='hide', readable=input_files.readable_folders(),
                                 unreachable=input_files.unreachable_folders(), own=own)
  params = {**catalog.projects_params(projects), **filters.params()}
  scope = catalog.scope_sql(projects)
  order, order_params = catalog.order_sql('last_run')
  page_sql = f"""
    WITH s AS ({scope})
    SELECT {catalog.INPUT_COLUMNS}
    FROM {catalog.SCOPE_INPUTS}
    {catalog.where(filters.search() + filters.narrow())}
    ORDER BY {order}
    LIMIT :limit OFFSET :offset
  """
  [stats] = catalog.rows_of("""
    SELECT count(*) AS rows, count(*) FILTER (WHERE runs = 0) AS without_runs,
           pg_size_pretty(pg_total_relation_size('input_projects')) AS table_size,
           (SELECT n_dead_tup FROM pg_stat_user_tables WHERE relname = 'input_projects') AS dead_rows,
           (SELECT n_live_tup FROM pg_stat_user_tables WHERE relname = 'input_projects') AS live_rows,
           (SELECT last_autovacuum FROM pg_stat_user_tables WHERE relname = 'input_projects') AS last_autovacuum
    FROM input_projects WHERE project_id = ANY(:projects)
  """, {"projects": projects})
  print(f"PostgreSQL: {catalog.rows_of('SELECT version() AS v', {})[0]['v']}")
  print(f"Scope: {len(projects)} project(s) {projects[:5]}{' ...' if len(projects) > 5 else ''}")
  print(f"Inputs in scope: {stats['rows']:,} ({stats['without_runs']:,} added before any run)")
  print(f"input_projects: {stats['table_size']}, {stats['live_rows']:,} rows, {stats['dead_rows']:,} dead, "
        f"last autovacuum {stats['last_autovacuum']}")
  print(f"Folders out of reach: {len(filters.unreachable or [])}, readable folders: {len(filters.readable or [])}")
  catalog.no_jit()
  for name, sql, query_params in [
    ('page', page_sql, {**params, **order_params, "limit": 200, "offset": 0}),
    ('version', catalog.FACETS_VERSION_SQL, {"projects": projects}),
  ]:
    started = time.perf_counter()
    rows = catalog.rows_of(f"EXPLAIN (ANALYZE, BUFFERS, SETTINGS) {sql}", query_params)
    plan = "\n".join(next(iter(row.values())) for row in rows)
    # no paths of inputs or folders in what people paste
    plan = re.sub(r"'[^']*/[^']*'", "'<path>'", plan)
    print(f"\n=== {name} ({(time.perf_counter() - started) * 1000:.0f} ms with EXPLAIN) ===\n{plan}")
  db_session.rollback()


if __name__ == '__main__':
  os.environ.setdefault('QABOARD_LOG_LEVEL', 'WARNING')
  main()
