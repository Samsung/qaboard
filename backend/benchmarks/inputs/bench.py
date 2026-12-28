"""
Times the Inputs page's requests (input_catalog.list_inputs as api/inputs.py calls it, facets uncached) on a database
filled by dataset.sql (README.md):
  cd backend && QABOARD_DB_HOST=127.0.0.1 QABOARD_DB_PORT=5412 uv run python benchmarks/inputs/bench.py [--explain] [--repeat 5] [--only meta1,meta2] [--sub]
"""
import argparse
import json
import os
import statistics
import sys
import time

os.environ.setdefault('QABOARD_LOG_LEVEL', 'ERROR')
import logging
logging.disable(logging.WARNING)

from sqlalchemy import text  # noqa: E402
import backend  # noqa: E402
from backend.flask_app import app  # noqa: E402
from backend.database import db_session  # noqa: E402
from backend import input_catalog as catalog  # noqa: E402
from backend.input_collections import serialize_input  # noqa: E402

SCENARIOS = {
  'none': {},
  'folder': {'folder': '/data/isp/set3'},
  'search': {'tokens': ['night']},
  'meta1': {'metadata': {'camera': ['A']}},
  'meta2': {'metadata': {'camera': ['A'], 'iso': {'min': 400, 'max': 3200}}},
}


def requests_of(name, f):
  """What the web app sends for a filter change: the page, the folders (the tree's root, and the folder), the metadata"""
  reqs = [('page', dict(with_facets=False, limit=200)),
          ('folders', dict(with_facets=True, with_metadata=False, with_page=False, limit=1)),
          ('metadata', dict(with_facets=True, with_folders=False, with_page=False, limit=1))]
  if f.get('folder'):
    reqs.insert(2, ('folders-root', dict(with_facets=True, with_metadata=False, with_page=False, limit=1, folder='')))
  return reqs


def run(projects, f, kw):
  kw = dict(kw)
  folder = kw.pop('folder', f.get('folder', ''))
  filters = catalog.InputFilters(**{**f, 'folder': folder})
  found = catalog.list_inputs(projects, filters, 'last_run', offset=0, cached=False, **kw)
  # what the handler does after
  json.dumps({**found, "inputs": [serialize_input(row, projects[0]) for row in found['inputs']]}, default=str)
  return found


def main():
  parser = argparse.ArgumentParser()
  parser.add_argument('--repeat', type=int, default=5)
  parser.add_argument('--explain', action='store_true')
  parser.add_argument('--only', default=None)
  parser.add_argument('--scope', default='cam/isp')
  parser.add_argument('--sub', action='store_true', help='with the subproject')
  parser.add_argument('--json', default=None)
  parser.add_argument('--cold', action='store_true', help='the live filter refreshed again for each request')
  args = parser.parse_args()
  projects = [args.scope] + (['cam/isp/sub'] if args.sub else [])
  version = db_session.execute(text("SHOW server_version")).scalar()
  print(f"PostgreSQL {version}, scope {projects}")
  results = {}
  with app.test_request_context():
    for name, f in SCENARIOS.items():
      if args.only and name not in args.only.split(','):
        continue
      for req, kw in requests_of(name, f):
        times = []
        for i in range(args.repeat + 1):
          if args.cold:
            catalog._refreshed.clear()
          started = time.perf_counter()
          found = run(projects, f, kw)
          elapsed = time.perf_counter() - started
          db_session.rollback()
          if i:  # the first warms the caches
            times.append(elapsed)
        med = statistics.median(times)
        results[f"{name}/{req}"] = med
        info = f"total={found.get('total')}" if found.get('total') is not None else f"page={len(found['inputs'])}"
        print(f"{name:8} {req:13} {med * 1000:7.0f} ms  (min {min(times) * 1000:.0f})  {info}", flush=True)
        if args.explain:
          explain(projects, f, kw)
  if args.json:
    with open(args.json, 'w') as fd:
      json.dump(results, fd, indent=1)


def explain(projects, f, kw):
  original = catalog.execute
  def explaining(sql, params):
    if sql.lstrip().upper().startswith(('WITH', 'SELECT')) and 'set_config' not in sql:
      plan = original("EXPLAIN (ANALYZE, BUFFERS) " + sql, params).fetchall()
      print("\n".join("    " + r[0] for r in plan), flush=True)
    return original(sql, params)
  catalog.execute = explaining
  try:
    run(projects, f, kw)
  finally:
    catalog.execute = original
    db_session.rollback()


if __name__ == '__main__':
  main()
