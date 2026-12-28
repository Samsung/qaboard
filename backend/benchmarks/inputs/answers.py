"""
The metadata facets' answers for many filters and scopes, as JSON, to check that a change keeps them (README.md):
  cd backend && QABOARD_DB_HOST=127.0.0.1 QABOARD_DB_PORT=5412 uv run python benchmarks/inputs/answers.py before.json
  (change the code) ... answers.py after.json && cmp before.json after.json
"""
import json
import os
import sys
os.environ.setdefault('QABOARD_LOG_LEVEL', 'ERROR')
import logging
logging.disable(logging.WARNING)
from backend.flask_app import app  # noqa: E402
from backend.database import db_session  # noqa: E402
from backend import input_catalog as catalog  # noqa: E402
F = {
  'none': {}, 'folder': {'folder': '/data/isp/set3'}, 'search': {'tokens': ['night']},
  'meta1': {'metadata': {'camera': ['A']}},
  'meta2': {'metadata': {'camera': ['A'], 'iso': {'min': 400, 'max': 3200}}},
  'not': {'metadata': {'motion': {'not': ['fast']}, 'gain': {'min': 2, 'max': None}}},
  'text': {'metadata': {'sensor_mode': ['800'], 'night': ['true']}},
  'nothing': {'metadata': {'nokey': ['x']}},
  'other': {'folder': '/data/other1'},
}
out = {}
with app.test_request_context():
  for scope in (['cam/isp'], ['cam/isp', 'cam/isp/sub'], ['other/a']):
    for name, f in F.items():
      found = catalog.list_inputs(scope, catalog.InputFilters(**f), with_page=False, cached=False)
      out[f"{scope}/{name}"] = {k: found[k] for k in ('total', 'metadata', 'databases')}
      db_session.rollback()
    for key, search in (('scene', 'scene_1'), ('notes', 'note a'), ('iso', ''), ('nokey', ''), ('label', 'l1')):
      out[f"{scope}/values/{key}/{search}"] = catalog.metadata_values(scope, catalog.InputFilters(metadata={'camera': ['B']}), key, search)
      db_session.rollback()
with open(sys.argv[1], "w") as fd:
  json.dump(out, fd, indent=1, sort_keys=True, default=str)
