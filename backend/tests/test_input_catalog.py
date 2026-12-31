"""
The SQL of inputs and collections (backend/inputs/catalog.py), on a real PostgreSQL: set QABOARD_TEST_DATABASE_URL
(postgresql://user:password@host/db). It works in temporary tables, in a transaction that is rolled back: nothing is
written. The tables are those of the migrations b8d0f2a4c6e1 and a6c8e0f2b4d6, and the columns of the others that the SQL reads.
"""
import os
import re
import json
import datetime
from types import SimpleNamespace

import pytest

from backend.inputs import catalog
from backend.inputs import metadata_store
from backend.inputs.catalog import InputFilters
from backend.inputs.metadata_sync import NUMERIC_TEXT, numeric_sql, sync_sql


NOW = datetime.datetime(2026, 11, 20, 12, 0, 0)


# the metadata facets, counted in memory (backend/inputs/metadata_store.py) or in SQL (input_catalog.metadata_values_sql): the
# same answers
@pytest.fixture(params=['memory', 'sql'])
def db(request, monkeypatch):
  monkeypatch.setattr(metadata_store, "ENABLED", request.param == 'memory')
  url = os.environ.get('QABOARD_TEST_DATABASE_URL')
  if not url:
    pytest.skip("QABOARD_TEST_DATABASE_URL is not set")
  psycopg2 = pytest.importorskip('psycopg2')
  import psycopg2.extras
  connection = psycopg2.connect(url)
  try:
    cursor = connection.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    # Temporary tables hide the real ones, if any
    cursor.execute("""
      CREATE TEMPORARY TABLE projects (id text PRIMARY KEY) ON COMMIT DROP;
      CREATE TEMPORARY TABLE users (id serial PRIMARY KEY, public_id varchar(32) UNIQUE, user_name text, full_name text) ON COMMIT DROP;
      CREATE TEMPORARY TABLE groups (id serial PRIMARY KEY, public_id varchar(32) UNIQUE, name text) ON COMMIT DROP;
      CREATE TEMPORARY TABLE group_members (id serial PRIMARY KEY, group_id integer, user_id integer) ON COMMIT DROP;
      CREATE TEMPORARY TABLE test_inputs (
        id serial PRIMARY KEY, public_id varchar(32) UNIQUE, scope text NOT NULL DEFAULT '', path text NOT NULL, database text NOT NULL, data json NOT NULL DEFAULT '{}',
        UNIQUE (scope, database, path),
        meta jsonb GENERATED ALWAYS AS (CASE WHEN json_typeof(data -> 'metadata') = 'object' THEN (data -> 'metadata')::jsonb END) STORED,
        full_path text GENERATED ALWAYS AS (CASE WHEN database IN ('', '.') THEN path ELSE rtrim(database, '/') || '/' || ltrim(path, '/') END) STORED,
        file_missing_since timestamp, recorded_at timestamp, file_created_at timestamp, file_modified_at timestamp, dates_checked_at timestamp, file_owner text, image_width integer, image_height integer
      ) ON COMMIT DROP;
      CREATE TEMPORARY TABLE ci_commits (id serial PRIMARY KEY, hexsha text, project_id text REFERENCES projects (id), branch text) ON COMMIT DROP;
      CREATE TEMPORARY TABLE batches (id serial PRIMARY KEY, public_id varchar(32) UNIQUE, ci_commit_id integer, label text, origin text) ON COMMIT DROP;
      CREATE TEMPORARY TABLE outputs (
        id serial PRIMARY KEY, public_id varchar(32) UNIQUE, batch_id integer, test_input_id integer, created_date timestamp, deleted boolean,
        is_failed boolean, is_pending boolean, is_running boolean, missed jsonb, platform text, configurations jsonb NOT NULL DEFAULT '[]',
        output_dir_override text, data json NOT NULL DEFAULT '{}'
      ) ON COMMIT DROP;
      CREATE INDEX ON outputs (test_input_id);
      CREATE INDEX ON outputs (test_input_id, batch_id) WHERE deleted IS NOT TRUE;

      CREATE TEMPORARY TABLE input_projects (
        test_input_id integer REFERENCES test_inputs (id) ON DELETE CASCADE,
        project_id text REFERENCES projects (id) ON DELETE CASCADE,
        first_run_at timestamp NOT NULL, last_run_at timestamp NOT NULL, runs integer NOT NULL DEFAULT 0, hidden_runs integer,
        PRIMARY KEY (test_input_id, project_id)
      ) ON COMMIT DROP;
      CREATE INDEX ON input_projects (project_id, last_run_at DESC);
      CREATE TEMPORARY TABLE collections (
        id serial PRIMARY KEY, public_id varchar(32) UNIQUE, project_id text NOT NULL REFERENCES projects (id) ON DELETE CASCADE, name text NOT NULL,
        description text NOT NULL DEFAULT '', created_by integer REFERENCES users (id) ON DELETE SET NULL,
        created_at timestamp NOT NULL, updated_at timestamp NOT NULL, archived_at timestamp, latest_version integer NOT NULL DEFAULT 1,
        shared boolean NOT NULL DEFAULT true,
        CONSTRAINT uq_collections_project_id_name UNIQUE (project_id, name)
      ) ON COMMIT DROP;
      CREATE TEMPORARY TABLE collection_versions (
        id serial PRIMARY KEY, collection_id integer NOT NULL REFERENCES collections (id) ON DELETE CASCADE, version integer NOT NULL,
        created_by integer REFERENCES users (id) ON DELETE SET NULL, created_at timestamp NOT NULL, notes text NOT NULL DEFAULT '',
        size integer NOT NULL DEFAULT 0, UNIQUE (collection_id, version)
      ) ON COMMIT DROP;
      CREATE TEMPORARY TABLE collection_members (
        version_id integer REFERENCES collection_versions (id) ON DELETE CASCADE, position integer,
        test_input_id integer NOT NULL REFERENCES test_inputs (id) ON DELETE RESTRICT, region jsonb,
        PRIMARY KEY (version_id, position)
      ) ON COMMIT DROP;
      CREATE TEMPORARY TABLE collection_favorites (
        user_id integer REFERENCES users (id) ON DELETE CASCADE, collection_id integer REFERENCES collections (id) ON DELETE CASCADE,
        created_at timestamp NOT NULL, PRIMARY KEY (user_id, collection_id)
      ) ON COMMIT DROP;
      CREATE TEMPORARY TABLE collection_pins (
        id serial PRIMARY KEY, collection_id integer NOT NULL REFERENCES collections (id) ON DELETE CASCADE,
        group_id integer REFERENCES groups (id) ON DELETE CASCADE, pinned_by integer, created_at timestamp NOT NULL,
        UNIQUE (collection_id, group_id)
      ) ON COMMIT DROP;
      CREATE UNIQUE INDEX ON collection_pins (collection_id) WHERE group_id IS NULL;
      CREATE TEMPORARY TABLE input_edges (
        id serial PRIMARY KEY, child_input_id integer NOT NULL REFERENCES test_inputs (id) ON DELETE CASCADE,
        parent_input_id integer REFERENCES test_inputs (id) ON DELETE SET NULL, output_id integer,
        producer jsonb NOT NULL DEFAULT '{}', created_by integer, created_at timestamp NOT NULL
      ) ON COMMIT DROP;
      CREATE TEMPORARY TABLE metadata_keys (id serial PRIMARY KEY, key text NOT NULL UNIQUE) ON COMMIT DROP;
      CREATE TEMPORARY TABLE metadata_values (
        id serial PRIMARY KEY, key_id integer NOT NULL, value text NOT NULL, number numeric, UNIQUE (key_id, value)
      ) ON COMMIT DROP;
      CREATE TEMPORARY TABLE input_metadata (
        test_input_id integer NOT NULL REFERENCES test_inputs (id) ON DELETE CASCADE, key_id integer NOT NULL,
        value_id integer NOT NULL, type smallint NOT NULL, PRIMARY KEY (test_input_id, key_id) INCLUDE (value_id, type)
      ) ON COMMIT DROP;

      -- as the migration a9c1e3f5b7d8 leaves them (docs/rfcs/input-annotations.md)
      CREATE TEMPORARY TABLE annotation_sets (
        id serial PRIMARY KEY, public_id varchar(32) UNIQUE, project_id text REFERENCES projects (id) ON DELETE CASCADE, scope text NOT NULL DEFAULT '', name text NOT NULL,
        visibility text NOT NULL DEFAULT 'personal', shared boolean NOT NULL DEFAULT false, editors text NOT NULL DEFAULT 'creator', description text NOT NULL DEFAULT '', color text,
        created_by integer REFERENCES users (id) ON DELETE SET NULL,
        created_at timestamp NOT NULL, updated_at timestamp NOT NULL, archived_at timestamp,
        CONSTRAINT ck_annotation_sets_visibility CHECK (visibility IN ('project', 'everyone', 'personal') AND (visibility = 'personal') = (NOT shared)
          AND (visibility = 'everyone') = (shared AND project_id IS NULL))
      ) ON COMMIT DROP;
      CREATE UNIQUE INDEX ON annotation_sets (scope, name);
      CREATE TEMPORARY TABLE annotation_set_names (
        id serial PRIMARY KEY, set_id integer NOT NULL REFERENCES annotation_sets (id) ON DELETE CASCADE, scope text NOT NULL DEFAULT '', name text NOT NULL,
        since timestamp NOT NULL, until timestamp
      ) ON COMMIT DROP;
      CREATE UNIQUE INDEX ON annotation_set_names (scope, name) WHERE until IS NULL;
      CREATE TEMPORARY TABLE annotations (
        id bigserial PRIMARY KEY, public_id varchar(32) UNIQUE, set_id integer NOT NULL REFERENCES annotation_sets (id) ON DELETE CASCADE,
        input_id integer NOT NULL REFERENCES test_inputs (id) ON DELETE CASCADE,
        region jsonb, labels text[] NOT NULL DEFAULT '{}', description text NOT NULL DEFAULT '', color varchar, attributes jsonb, method text NOT NULL DEFAULT 'manual',
        output_id integer REFERENCES outputs (id) ON DELETE SET NULL,
        created_by integer REFERENCES users (id) ON DELETE SET NULL, created_at timestamp NOT NULL,
        updated_by integer REFERENCES users (id) ON DELETE SET NULL, updated_at timestamp NOT NULL,
        deleted_at timestamp, version integer NOT NULL DEFAULT 1, external_id text, imported_version integer
      ) ON COMMIT DROP;
      CREATE INDEX ON annotations (input_id) WHERE deleted_at IS NULL;
      CREATE INDEX ON annotations (set_id, input_id);
      CREATE UNIQUE INDEX ON annotations (set_id, input_id, external_id) WHERE external_id IS NOT NULL;
      CREATE TEMPORARY TABLE annotation_changes (
        id bigserial PRIMARY KEY, annotation_id bigint NOT NULL REFERENCES annotations (id) ON DELETE CASCADE,
        version integer NOT NULL, action text NOT NULL, changed_by integer REFERENCES users (id) ON DELETE SET NULL,
        changed_at timestamp NOT NULL, before jsonb, after jsonb NOT NULL
      ) ON COMMIT DROP;
      CREATE INDEX ON annotation_changes (annotation_id, version);
    """)
    # the triggers that fill input_metadata (backend/inputs/metadata_sync.py), on the temporary test_inputs
    cursor.execute(sync_sql('pg_temp.'))

    class Result:
      def __init__(self, rows, rowcount=-1):
        self.rows = rows
        self.rowcount = rowcount
      def fetchall(self):
        return self.rows

    def execute(sql, params):
      # sqlalchemy.text's :name parameters, as psycopg2's %(name)s
      cursor.execute(re.sub(r'(?<![:\w]):(\w+)', r'%(\1)s', sql.replace('%', '%%')), params)
      return Result([dict(row) for row in cursor.fetchall()] if cursor.description else [], cursor.rowcount)
    monkeypatch.setattr(catalog, "execute", execute)
    # the live filter, refreshed for every query: tests add runs with SQL, which live_changed() doesn't see. In the
    # test's transaction, rolled back after it
    monkeypatch.setattr(catalog, "ensure_hidden", lambda projects: [catalog.refresh_hidden(p) for p in projects])
    # the metadata facets' stores (backend/inputs/metadata_store.py): this test's, built from its tables. Not shared through
    # Redis: tests' versions (counts, ids) repeat
    monkeypatch.setattr(metadata_store, "_stores", {})
    monkeypatch.setattr(metadata_store, "SHARED", False)
    # what requests leave for the background (backend/background.py) runs before they answer: on this connection
    from backend import background
    monkeypatch.setattr(background, "INLINE", True)
    # which process refreshed the live filter isn't shared through Redis either: tests' projects and generations repeat
    monkeypatch.setattr(catalog, "claim_refresh", lambda project_id, full, generation: True)
    # nor the metadata's generation and the cached facets: tests running at the same time change it, and versions repeat
    from backend import hybrid_cache
    fake_redis = FakeRedis()
    monkeypatch.setattr(hybrid_cache, "redis_client", fake_redis)
    monkeypatch.setattr(hybrid_cache, "redis_available", lambda: True)
    monkeypatch.setattr(catalog, "redis_client", fake_redis)
    monkeypatch.setattr(catalog, "redis_available", lambda: True)
    catalog.cached_facets.cache_clear()
    yield SimpleNamespace(cursor=cursor, connection=connection)
  finally:
    connection.rollback()
    connection.close()


ORIGINAL_ENSURE_HIDDEN = catalog.ensure_hidden


def one(cursor, sql, *params):
  cursor.execute(sql, params)
  return cursor.fetchone()


def add_input(cursor, path, database='/data'):
  return one(cursor, "INSERT INTO test_inputs (database, path) VALUES (%s, %s) RETURNING id", database, path)['id']


def add_run(cursor, project, input_id, days_ago=1, deleted=False, label='default', user='alice'):
  """A run like api/outputs.py records it: the output, and input_projects"""
  cursor.execute("INSERT INTO projects (id) VALUES (%s) ON CONFLICT DO NOTHING", (project,))
  commit = one(cursor, "INSERT INTO ci_commits (hexsha, project_id, branch) VALUES (%s, %s, 'main') RETURNING id", f"sha-{project}", project)['id']
  batch = one(cursor, "INSERT INTO batches (ci_commit_id, label, origin) VALUES (%s, %s, 'ci') RETURNING id", commit, label)['id']
  when = NOW - datetime.timedelta(days=days_ago)
  output = one(cursor, """
    INSERT INTO outputs (batch_id, test_input_id, created_date, deleted, is_failed, platform, output_dir_override, data)
    VALUES (%s, %s, %s, %s, false, 'linux', '/storage/run', %s) RETURNING id
  """, batch, input_id, when, deleted, json.dumps({"user": user}))['id']
  catalog.record_run(input_id, project, new_output=True, now=when)
  return output


@pytest.fixture
def inputs(db):
  """
  Project a ran on night/street.png (/data), night/rain/1.png, night/rain/2.png, day/sun.png (deleted runs only)
  and on /other's night/street.png; its subproject a/b on b-only.png; ab (not a subproject) on ab.png
  """
  c = db.cursor
  ids = SimpleNamespace(
    street=add_input(c, 'night/street.png'), rain1=add_input(c, 'night/rain/1.png'), rain2=add_input(c, 'night/rain/2.png'),
    sun=add_input(c, 'day/sun.png'), other=add_input(c, 'night/street.png', '/other'), b_only=add_input(c, 'b-only.png'),
    ab=add_input(c, 'ab_100%.png'),
  )
  add_run(c, 'a', ids.street, days_ago=5)
  add_run(c, 'a', ids.street, days_ago=1)
  add_run(c, 'a', ids.rain1, days_ago=3)
  add_run(c, 'a', ids.rain2, days_ago=2)
  add_run(c, 'a', ids.sun, days_ago=4, deleted=True)
  add_run(c, 'a', ids.other, days_ago=6)
  add_run(c, 'a/b', ids.b_only, days_ago=0)
  add_run(c, 'ab', ids.ab, days_ago=0)
  return ids


def test_inputs_added_again_are_written_only_to_change(db, inputs):
  c = db.cursor
  sent = [{"database": "/data", "path": f"again/{i}.raw", "metadata": {"scene": {"light": 1.0}, "n": i}} for i in range(2)]
  ids = [row['id'] for row in catalog.add_inputs('a', sent, now=NOW)]
  def written():
    """Which of them the last statements wrote: a row moves when it's written"""
    c.execute("SELECT id, ctid::text AS place FROM test_inputs WHERE id = ANY(%s)", (ids,))
    places, before = {row['id']: row['place'] for row in c.fetchall()}, dict(was)
    was.update(places)
    return [id for id in ids if places[id] != before.get(id)]
  was = {}
  written()
  catalog.add_inputs('a', sent, now=NOW)
  assert written() == []
  catalog.add_inputs('a', [sent[0], {**sent[1], "metadata": {"scene": {}}}], now=NOW)
  assert written() == ids[1:] and catalog.input_by_id(ids[1])['data']['metadata'] == {"scene": {}, "n": 1}
  # looked at since: the dates of its file are looked for again, as before
  c.execute("UPDATE test_inputs SET dates_checked_at = %s WHERE id = %s", (NOW, ids[0]))
  written()
  catalog.add_inputs('a', sent[:1], now=NOW)
  assert written() == ids[:1] and one(c, "SELECT dates_checked_at AS at FROM test_inputs WHERE id = %s", ids[0])['at'] is None


def test_what_versions_changed(db, inputs, people):
  region = lambda x, label='car', **said: {'type': 'bbox', 'x': x, 'y': 0, 'w': 9, 'h': 9, 'annotation': {'labels': [label], 'version': 1, **said}}
  a, b = inputs.street, inputs.rain1
  collection = catalog.create_collection('a', 'x', '', [a, (b, region(1)), (b, region(2)), (a, region(1))], '', 1)
  def save(*members):
    return catalog.add_version(collection, len(catalog.versions_of(collection)), list(members), '', 1)
  save(a, (b, region(1)), (a, region(1)))                       # one region less
  save((b, region(1, 'truck')), (b, region(5)), (a, region(1, version=7, color='red')))  # one input less, one region more, one relabeled. Not a color
  save()
  save((b, region(2)), (b, region(1, 'truck')))                  # as in version 1: it wasn't in the one before
  keys = ('regions', 'region_inputs', 'added', 'removed', 'changed')
  changes = catalog.version_changes(collection)
  assert {version: tuple(row[key] for key in keys) for version, row in changes.items()} == {
    1: (3, 2, None, None, None), 2: (2, 2, 0, 1, 0), 3: (3, 2, 1, 1, 1), 4: (0, 0, 0, 3, 0), 5: (2, 1, 2, 0, 0)}


def test_what_versions_changed_in_time(db, inputs, people):
  """Intervals of an input without a box: told apart by their times"""
  time = lambda start, end: {'type': 'interval', 'start': start, 'end': end}
  collection = catalog.create_collection('a', 'x', '', [(inputs.street, time(1.5, 2.0)), (inputs.street, time(3.0, 4.0))], '', 1)
  catalog.add_version(collection, 1, [(inputs.street, time(1.5, 2.0)), (inputs.street, time(3.0, 4.5))], '', 1)
  row = catalog.version_changes(collection)[2]
  assert [row[key] for key in ('regions', 'region_inputs', 'added', 'removed', 'changed')] == [2, 1, 1, 1, 0]


def test_how_many_regions_collections_have(db, inputs, people, monkeypatch):
  region = lambda x: {'type': 'bbox', 'x': x, 'y': 0, 'w': 9, 'h': 9}
  a, b = inputs.street, inputs.rain1
  empty = catalog.create_collection('a', 'empty', '', [], '', 1)
  whole = catalog.create_collection('a', 'whole', '', [a], '', 1)
  crops = catalog.create_collection('a', 'crops', '', [(b, region(1))], '', 1)
  catalog.add_version(crops, 1, [a, (b, region(1)), (b, region(2))], '', 1)  # the latest version
  none = {'regions': 0, 'region_inputs': 0}
  assert catalog.region_counts([empty, whole, crops]) == {empty: none, whole: none, crops: {'regions': 2, 'region_inputs': 1}}
  assert catalog.region_counts([]) == {}
  # too many to count: the smallest ones only
  monkeypatch.setattr(catalog, 'MAX_COMPARED_MEMBERS', 3)
  assert catalog.region_counts([empty, whole, crops]) == {empty: none, whole: none}


def test_what_versions_changed_in_a_big_collection(db, inputs, people, monkeypatch):
  collection = catalog.create_collection('a', 'x', '', [inputs.street, inputs.rain1], '', 1)
  for version in (1, 2):
    catalog.add_version(collection, version, [inputs.street, inputs.rain1, inputs.rain2], '', 1)
  monkeypatch.setattr(catalog, 'MAX_COMPARED_MEMBERS', 6)
  assert {version: row['added'] for version, row in catalog.version_changes(collection).items()} == {3: 0, 2: None}


def test_inputs_at_a_path(db, inputs, people):
  c = db.cursor
  at = lambda path, database=None, scope=('a', 'a/b'), collections=('a',), user_id=None: [
    (row['id'], row['database'], row['runs']) for row in catalog.inputs_at(path, database, scope, collections, user_id)]
  # both databases, the latest used first; or the one said
  assert at('night/street.png') == [(inputs.street, '/data', 2), (inputs.other, '/other', 1)]
  assert at('night/street.png', '/other') == [(inputs.other, '/other', 1)]
  assert at('night/street.png', '/nowhere') == [] == at('street.png') == at('night/%')
  # only those the project sees: its runs', or in a collection of the project
  assert at('ab_100%.png') == [] and at('b-only.png', scope=['a'], collections=['a']) == []
  shared = catalog.create_collection('a', 'x', '', [inputs.ab], '', 1)
  assert at('ab_100%.png') == [(inputs.ab, '/data', 0)] and at('ab_100%.png', collections=['c']) == []
  c.execute("UPDATE collections SET shared = false WHERE id = %s", (shared,))
  assert at('ab_100%.png') == [] and at('ab_100%.png', user_id=1) == [(inputs.ab, '/data', 0)]


# Runs

def test_record_run_counts_new_outputs(db, inputs):
  row = one(db.cursor, "SELECT * FROM input_projects WHERE test_input_id = %s AND project_id = 'a'", inputs.street)
  assert (row['runs'], row['first_run_at'], row['last_run_at']) == (2, NOW - datetime.timedelta(days=5), NOW - datetime.timedelta(days=1))
  # an update of a run: not one more, and it ran later
  catalog.record_run(inputs.street, 'a', new_output=False, now=NOW)
  row = one(db.cursor, "SELECT * FROM input_projects WHERE test_input_id = %s AND project_id = 'a'", inputs.street)
  assert (row['runs'], row['last_run_at']) == (2, NOW)
  # late updates don't move it back
  catalog.record_run(inputs.street, 'a', new_output=False, now=NOW - datetime.timedelta(days=9))
  assert one(db.cursor, "SELECT last_run_at FROM input_projects WHERE test_input_id = %s AND project_id = 'a'", inputs.street)['last_run_at'] == NOW


def test_add_inputs_before_any_run(db, inputs):
  added = catalog.add_inputs('a', [
    {"database": "/data", "path": "new/1.raw", "metadata": {"sensor": "imx766"}},
    {"database": "/data", "path": "night/street.png", "metadata": None},
    {"database": "/data", "path": "new/2.raw", "metadata": None},
  ], now=NOW)
  assert [(row['path'], row['new']) for row in added] == [('new/1.raw', True), ('night/street.png', False), ('new/2.raw', True)]
  assert added[1]['id'] == inputs.street
  # what the project knew is kept
  row = one(db.cursor, "SELECT * FROM input_projects WHERE test_input_id = %s AND project_id = 'a'", inputs.street)
  assert (row['runs'], row['last_run_at']) == (2, NOW - datetime.timedelta(days=1))
  new = one(db.cursor, "SELECT * FROM input_projects WHERE test_input_id = %s AND project_id = 'a'", added[0]['id'])
  assert (new['runs'], new['first_run_at'], new['last_run_at']) == (0, NOW, NOW)
  assert one(db.cursor, "SELECT data FROM test_inputs WHERE id = %s", added[0]['id'])['data'] == {"metadata": {"sensor": "imx766"}}
  # listed with "only inputs with runs": they have none to delete, they wait for their first run
  found = catalog.list_inputs(['a'], InputFilters(), sort='path')
  assert ('/data', 'new/1.raw') in paths(found) and ('/data', 'day/sun.png') not in paths(found)
  assert ('/data', 'new/1.raw') in [(r['database'], r['path']) for r in catalog.list_inputs(['a'], InputFilters(), with_facets=True)['inputs']]
  assert catalog.list_input_ids(['a'], InputFilters(), sort='path')['total'] == found['total']
  # metadata is merged, adding again doesn't make them new
  again = catalog.add_inputs('a', [{"database": "/data", "path": "new/1.raw", "metadata": {"scene": "night"}}], now=NOW)
  assert again[0]['new'] is False
  assert one(db.cursor, "SELECT data FROM test_inputs WHERE id = %s", added[0]['id'])['data'] == {"metadata": {"sensor": "imx766", "scene": "night"}}
  # the first run: its time, not the time it was added
  later = NOW + datetime.timedelta(days=3)
  catalog.record_run(added[0]['id'], 'a', new_output=True, now=later)
  new = one(db.cursor, "SELECT * FROM input_projects WHERE test_input_id = %s AND project_id = 'a'", added[0]['id'])
  assert (new['runs'], new['first_run_at'], new['last_run_at']) == (1, later, later)
  assert catalog.add_inputs('a', []) == []
  # merged: the keys sent replace those of before, from any project (docs/todo/inputs.md)
  catalog.add_inputs('ab', [{"database": "/data", "path": "new/1.raw", "metadata": {"sensor": "other", "lux": 3}}], now=NOW)
  assert one(db.cursor, "SELECT data FROM test_inputs WHERE id = %s", added[0]['id'])['data'] == {"metadata": {"sensor": "other", "scene": "night", "lux": 3}}


def test_added_inputs_are_those_of_their_scope(db, inputs, monkeypatch):
  """inputs.shared_by: namespace (backend/inputs/scopes.py): the same path is an input per namespace, with its metadata"""
  from backend.inputs import scopes as input_scopes
  monkeypatch.setattr(input_scopes, "scope_of", lambda project_id, database: f"repo/{project_id}" if input_scopes.is_relative(database) else f"ns/{project_id[0]}")
  monkeypatch.setattr(input_scopes, "ensure_scoped_uniqueness", lambda session: None)
  sent = [{"database": "/data", "path": "night/street.png", "metadata": {"by": "a"}}, {"database": "tests/data", "path": "x.png", "metadata": None}]
  a = catalog.add_inputs('a', sent, now=NOW)
  # not the server-wide input of before (the fixture's), nor another project's of the namespace
  assert a[0]['id'] != inputs.street and [row['new'] for row in a] == [True, True]
  ab = catalog.add_inputs('ab', sent, now=NOW)
  assert ab[0]['id'] == a[0]['id'] and ab[1]['id'] != a[1]['id']
  db.cursor.execute("INSERT INTO projects (id) VALUES ('b') ON CONFLICT DO NOTHING")
  b = catalog.add_inputs('b', [{**sent[0], "metadata": {"by": "b"}}], now=NOW)
  assert b[0]['id'] not in (a[0]['id'], inputs.street)
  row = lambda input_id: one(db.cursor, "SELECT scope, data FROM test_inputs WHERE id = %s", input_id)
  assert [row(i)['scope'] for i in (a[0]['id'], a[1]['id'], ab[1]['id'], b[0]['id'], inputs.street)] == ['ns/a', 'repo/a', 'repo/ab', 'ns/b', '']
  assert row(a[0]['id'])['data'] == {"metadata": {"by": "a"}} and row(b[0]['id'])['data'] == {"metadata": {"by": "b"}}


def test_inputs_added_to_one_project_of_the_scope_stay_live(db, inputs):
  # a/b ran on it, and its runs were deleted; a adds it before running on it
  add_run(db.cursor, 'a/b', inputs.sun, deleted=True)
  catalog.add_inputs('a', [{"database": "/data", "path": "day/sun.png", "metadata": None}], now=NOW)
  db.cursor.execute("UPDATE input_projects SET runs = 0 WHERE test_input_id = %s AND project_id = 'a'", (inputs.sun,))
  assert ('/data', 'day/sun.png') in paths(catalog.list_inputs(['a', 'a/b'], InputFilters()))
  assert ('/data', 'day/sun.png') not in paths(catalog.list_inputs(['a/b'], InputFilters()))


def test_the_live_filter_hides_the_inputs_whose_runs_were_deleted_until_a_new_run(db, inputs, monkeypatch):
  assert catalog.hidden_inputs(['a']) == ([inputs.sun], [1])
  assert catalog.hidden_inputs(['a', 'a/b']) == ([inputs.sun], [1])
  # kept in input_projects.hidden_runs, refreshed when runs were deleted or restored (live_changed), or every LIVE_TTL
  refreshed = []
  monkeypatch.setattr(catalog, "ensure_hidden", ORIGINAL_ENSURE_HIDDEN)
  monkeypatch.setattr(catalog, "_refreshed", {})
  # in the background for requests (backend/background.py): here before the query (the db fixture), to see what it writes
  refresh_hidden_of = catalog.refresh_hidden_of
  monkeypatch.setattr(catalog, "refresh_hidden_of", lambda todo, generation: refreshed.append(dict(todo)) or refresh_hidden_of(todo, generation))
  assert ('/data', 'day/sun.png') not in paths(catalog.list_inputs(['a'], InputFilters()))
  hidden = "SELECT hidden_runs FROM input_projects WHERE test_input_id = %s AND project_id = 'a'"
  assert one(db.cursor, hidden, inputs.sun)['hidden_runs'] == 1
  assert catalog.refresh_hidden('a') == 0, "nothing changed: nothing written"
  # a new run shows it at once: it has one more run than when it was hidden
  add_run(db.cursor, 'a', inputs.sun)
  found = catalog.list_inputs(['a'], InputFilters(), with_facets=True)
  assert ('/data', 'day/sun.png') in paths(found) and found['total'] == 5
  assert catalog.list_input_ids(['a'], InputFilters())['total'] == 5
  assert refreshed == [{'a': True}], "refreshed once, in full, for the first query"
  # its runs deleted: hidden once the runs' commit says so (live_changed)
  db.cursor.execute("UPDATE outputs SET deleted = true WHERE test_input_id = %s", (inputs.sun,))
  assert ('/data', 'day/sun.png') in paths(catalog.list_inputs(['a'], InputFilters()))
  catalog.live_changed()
  assert ('/data', 'day/sun.png') not in paths(catalog.list_inputs(['a'], InputFilters()))
  assert one(db.cursor, hidden, inputs.sun)['hidden_runs'] == 2
  # restored: the rows hidden are only looked at again by a full refresh (runs deleted can only hide inputs)
  db.cursor.execute("UPDATE outputs SET deleted = false WHERE test_input_id = %s", (inputs.sun,))
  assert catalog.refresh_hidden('a', full=False) == 0
  catalog.live_changed(restored=False)
  assert ('/data', 'day/sun.png') not in paths(catalog.list_inputs(['a'], InputFilters()))
  catalog.live_changed(restored=True)
  assert ('/data', 'day/sun.png') in paths(catalog.list_inputs(['a'], InputFilters()))
  db.cursor.execute("UPDATE outputs SET deleted = true WHERE test_input_id = %s", (inputs.sun,))
  catalog.live_changed(restored=False)
  assert ('/data', 'day/sun.png') not in paths(catalog.list_inputs(['a'], InputFilters()))
  # with subprojects: hidden in every project of the scope that has it
  assert ('/data', 'day/sun.png') not in paths(catalog.list_inputs(['a', 'a/b'], InputFilters()))
  add_run(db.cursor, 'a/b', inputs.sun)
  catalog.live_changed()
  assert ('/data', 'day/sun.png') in paths(catalog.list_inputs(['a', 'a/b'], InputFilters()))


def test_scope_is_the_project_and_its_subprojects(db, inputs):
  assert catalog.scope_projects('a') == ['a', 'a/b']
  assert catalog.scope_projects('a/b') == ['a/b']
  # LIKE's wildcards are escaped
  db.cursor.execute("INSERT INTO projects (id) VALUES ('x_y'), ('xzy/sub'), ('x_y/sub')")
  assert catalog.scope_projects('x_y') == ['x_y', 'x_y/sub']
  # a project without runs yet
  assert catalog.scope_projects('new') == ['new']
  assert catalog.project_exists('a') and not catalog.project_exists('new')


# The Inputs tab

def paths(found):
  return [(row['database'], row['path']) for row in found['inputs']]


def test_list_live_inputs_latest_first(db, inputs):
  found = catalog.list_inputs(['a', 'a/b'], InputFilters())
  assert paths(found) == [('/data', 'b-only.png'), ('/data', 'night/street.png'), ('/data', 'night/rain/2.png'), ('/data', 'night/rain/1.png'), ('/other', 'night/street.png')]
  assert found['total'] == 5
  street = found['inputs'][1]
  # two projects: aggregated
  assert (street['runs'], street['first_run_at'], street['last_run_at']) == (2, NOW - datetime.timedelta(days=5), NOW - datetime.timedelta(days=1))
  assert found['databases'] == [{'database': '/data', 'count': 4}, {'database': '/other', 'count': 1}]
  # folders of the full paths: /data/night and /other/night aren't the same folder
  assert (found['root'], found['location'], found['here']) == ('', '', 0)
  assert found['folders'] == [{'folder': '/data', 'name': 'data', 'count': 4}, {'folder': '/other', 'name': 'other', 'count': 1}]


def test_list_one_project_with_deleted_runs(db, inputs):
  found = catalog.list_inputs(['a'], InputFilters(live=False), sort='path')
  assert paths(found) == [('/data', 'day/sun.png'), ('/data', 'night/rain/1.png'), ('/data', 'night/rain/2.png'), ('/data', 'night/street.png'), ('/other', 'night/street.png')]
  assert found['folders'] == [{'folder': '/data', 'name': 'data', 'count': 4}, {'folder': '/other', 'name': 'other', 'count': 1}]


def test_pages(db, inputs):
  page = catalog.list_inputs(['a'], InputFilters(live=False), sort='path', limit=2, offset=2)
  assert paths(page) == [('/data', 'night/rain/2.png'), ('/data', 'night/street.png')]
  # the facets are counted on the first page only, unless asked
  assert (page['total'], page['databases'], page['folders']) == (None, None, None)
  page = catalog.list_inputs(['a'], InputFilters(live=False), sort='path', limit=2, offset=2, with_facets=True)
  assert page['total'] == 5 and page['databases'] == [{'database': '/data', 'count': 4}, {'database': '/other', 'count': 1}]
  first = catalog.list_inputs(['a'], InputFilters(live=False), sort='path', limit=2, with_facets=False)
  assert len(first['inputs']) == 2 and first['total'] is None
  assert catalog.list_inputs(['a'], InputFilters(), limit=2, offset=100)['inputs'] == []


def test_ids_of_every_match(db, inputs):
  found = catalog.list_input_ids(['a', 'a/b'], InputFilters())
  listed = catalog.list_inputs(['a', 'a/b'], InputFilters(), limit=1000)
  # the list's order, every match
  assert found == {'ids': [i['id'] for i in listed['inputs']], 'total': 5, 'too_many': False}
  found = catalog.list_input_ids(['a'], InputFilters(live=False, folder='night', tokens=['rain']), sort='path')
  assert found['ids'] == [i['id'] for i in catalog.list_inputs(['a'], InputFilters(live=False, folder='night', tokens=['rain']), sort='path')['inputs']]
  assert found['total'] == 2
  # over the cap: none, so that users narrow the filters instead of saving a part
  assert catalog.list_input_ids(['a', 'a/b'], InputFilters(), cap=4) == {'ids': [], 'total': None, 'too_many': True}
  assert catalog.list_input_ids(['a', 'a/b'], InputFilters(), cap=5)['total'] == 5


def test_folders_are_the_next_level(db, inputs):
  found = catalog.list_inputs(['a'], InputFilters(folder='/data/night'))
  assert found['total'] == 3
  assert (found['root'], found['location'], found['here']) == ('', '/data/night', 1)
  assert found['folders'] == [{'folder': '/data/night/rain', 'name': 'rain', 'count': 2}]
  found = catalog.list_inputs(['a'], InputFilters(folder='/data/night/rain'))
  assert paths(found) == [('/data', 'night/rain/2.png'), ('/data', 'night/rain/1.png')] and found['folders'] == []
  assert (found['location'], found['here']) == ('/data/night/rain', 2)
  # not a folder of night/rain: night/rainy...
  assert catalog.list_inputs(['a'], InputFilters(folder='/data/night/rai'))['total'] == 0
  # relative folders (older links): of the paths in every database
  assert catalog.list_inputs(['a'], InputFilters(folder='night'))['total'] == 4


def test_the_folders_start_where_the_inputs_are(db, inputs):
  c = db.cursor
  for path in ('2024/night/cam0/1.png', '2024/night/cam0/2.png', '2024/night/cam1/1.png', '2024/day/cam0/1.png'):
    add_run(c, 'deep', add_input(c, path, '/mnt/data/projectX'))
  found = catalog.list_inputs(['deep'], InputFilters())
  # the common folder: no need to click through /mnt, /mnt/data...
  assert (found['root'], found['location'], found['here']) == ('/mnt/data/projectX/2024', '/mnt/data/projectX/2024', 0)
  assert [(f['folder'], f['count']) for f in found['folders']] == [('/mnt/data/projectX/2024/day', 1), ('/mnt/data/projectX/2024/night', 3)]
  # a folder with a single subfolder: skipped
  found = catalog.list_inputs(['deep'], InputFilters(folder='/mnt/data/projectX/2024/day'))
  assert (found['root'], found['location'], found['here'], found['folders']) == ('/mnt/data/projectX/2024', '/mnt/data/projectX/2024/day/cam0', 1, [])
  # the search reads the full path
  assert catalog.list_inputs(['deep'], InputFilters(tokens=['projectx', 'cam1']))['total'] == 1
  # relative databases next to absolute ones: their own folders at the root
  add_run(c, 'deep', add_input(c, 'x/1.png', 'inputs'))
  found = catalog.list_inputs(['deep'], InputFilters())
  assert (found['root'], [(f['folder'], f['count']) for f in found['folders']]) == ('', [('inputs', 1), ('/mnt', 4)])
  found = catalog.list_inputs(['deep'], InputFilters(folder='inputs'))
  assert (found['total'], found['location'], found['here']) == (1, 'inputs/x', 1)
  # the common prefix is a folder's: /a/bc and /a/bd are in /a, not /a/b
  for path in ('bc/1.png', 'bd/1.png'):
    add_run(c, 'siblings', add_input(c, path, '/a'))
  found = catalog.list_inputs(['siblings'], InputFilters())
  assert (found['root'], [f['name'] for f in found['folders']]) == ('/a', ['bc', 'bd'])


def test_date_filters_sorts_and_facets(db, inputs):
  c = db.cursor
  def dated(path, recorded, modified, metadata=None, created=None):
    i = add_input(c, path)
    c.execute("UPDATE test_inputs SET recorded_at = %s, file_created_at = %s, file_modified_at = %s, data = %s WHERE id = %s",
              (recorded, created, modified, json.dumps({"metadata": metadata or {}}), i))
    add_run(c, 'dates', i)
  dated('1.jpg', '2024-12-20 23:30', '2025-03-01 23:30', {"iso": 100})
  dated('2.jpg', '2024-12-21 00:10', '2025-03-01 10:00', {"iso": 800})
  dated('3.jpg', '2025-12-20 12:00', '2025-12-20 12:00', {"iso": 800})
  # doesn't say when it was recorded: when its file was created
  dated('4.raw', None, '2025-03-02 08:00', {"iso": 100}, created='2024-12-20 23:30')
  def found(**filters):
    answer = catalog.list_inputs(['dates'], InputFilters(**filters), sort='path')
    listed = [i['path'] for i in answer['inputs']]
    # the page, the count and "Select all matching" agree
    assert answer['total'] == len(listed) == catalog.list_input_ids(['dates'], InputFilters(**filters))['total']
    return listed, answer
  listed, answer = found(dates={"recorded": ['2024-12-20', '2024-12-20']})
  assert listed == ['1.jpg', '4.raw']
  # counted without its own filter: users see where else there are some
  assert answer['dates']['recorded'] == {"count": 4, "unknown": 0, "days": [['2024-12-20', 2], ['2024-12-21', 1], ['2025-12-20', 1]], "estimated": {"file": 1, "run": 0}}
  assert answer['dates']['modified'] == {"count": 2, "unknown": 0, "days": [['2025-03-01', 1], ['2025-03-02', 1]]}
  # a file's date is an instant: its day is the time zone's. A camera's isn't
  listed, answer = found(dates={"recorded": ['2024-12-20', '2024-12-20']}, tz='Asia/Jerusalem')
  assert listed == ['1.jpg']
  assert answer['dates']['recorded']['days'] == [['2024-12-20', 1], ['2024-12-21', 2], ['2025-12-20', 1]]
  # the other facets are those of the matches
  assert [(f['key'], f['count']) for f in answer['metadata']] == [('iso', 1)]
  assert found(dates={"recorded": ['2024-12-21', None]})[0] == ['2.jpg', '3.jpg']
  assert found(dates={"recorded": [None, '2024-12-21']})[0] == ['1.jpg', '2.jpg', '4.raw']
  # modification times: the days of the time zone, in the filter and in the counts
  assert found(dates={"modified": ['2025-03-01', '2025-03-01']})[0] == ['1.jpg', '2.jpg']
  listed, answer = found(dates={"modified": ['2025-03-01', '2025-03-01']}, tz='Asia/Jerusalem')
  assert listed == ['2.jpg']
  assert answer['dates']['modified']['days'] == [['2025-03-01', 1], ['2025-03-02', 2], ['2025-12-20', 1]]
  # with the other filters; a key's facet is counted with the dates
  listed, answer = found(dates={"recorded": ['2024-01-01', '2024-12-31'], "modified": ['2025-01-01', None]}, metadata={"iso": ["800"]})
  assert listed == ['2.jpg']
  assert [(v['value'], v['count']) for v in answer['metadata'][0]['values']] == [('100', 2), ('800', 1)]
  assert catalog.metadata_values(['dates'], InputFilters(dates={"recorded": ['2025-01-01', None]}), 'iso')['count'] == 1
  filters = InputFilters(dates={"recorded": ['2025-01-01', None]}, tz='Europe/Paris')
  assert InputFilters.from_key(filters.key()).key() == filters.key()
  assert [i['path'] for i in catalog.list_inputs(['dates'], InputFilters(), sort='recorded')['inputs']] == ['3.jpg', '2.jpg', '4.raw', '1.jpg']
  assert [i['path'] for i in catalog.list_inputs(['dates'], InputFilters(), sort='modified')['inputs']] == ['3.jpg', '4.raw', '1.jpg', '2.jpg']

  # nothing else is known: its first run in the project
  c.execute("UPDATE test_inputs SET recorded_at = NULL WHERE path = '2.jpg'")
  c.execute("UPDATE input_projects SET first_run_at = '2023-05-05 12:00' WHERE project_id = 'dates' AND test_input_id = (SELECT id FROM test_inputs WHERE path = '2.jpg')")
  listed, answer = found(dates={"recorded": ['2023-05-05', '2023-05-05']})
  assert listed == ['2.jpg'] and answer['dates']['recorded']['estimated'] == {"file": 1, "run": 1}
  assert [i['path'] for i in catalog.list_inputs(['dates'], InputFilters(), sort='recorded')['inputs']][-1] == '2.jpg'


def test_new_dates_reach_the_cached_facets(db, inputs):
  assert catalog.list_inputs(['a'], InputFilters(), cached=True)['dates']['recorded']['estimated']['run'] > 0
  db.cursor.execute("UPDATE test_inputs SET recorded_at = '2025-03-01', dates_checked_at = now() WHERE id = %s", (inputs.street,))
  assert ['2025-03-01', 1] not in catalog.list_inputs(['a'], InputFilters(), cached=True)['dates']['recorded']['days']
  catalog.dates_changed()
  assert ['2025-03-01', 1] in catalog.list_inputs(['a'], InputFilters(), cached=True)['dates']['recorded']['days']
  # new metadata may say another date: read again by the job
  catalog.add_inputs('a', [{"database": "/data", "path": "night/street.png", "metadata": {"date": "2024-01-01"}}])
  assert one(db.cursor, "SELECT dates_checked_at FROM test_inputs WHERE id = %s", inputs.street)['dates_checked_at'] is None


def test_metadata_filters_and_facets(db, inputs):
  c = db.cursor
  def with_metadata(path, metadata):
    i = add_input(c, path)
    c.execute("UPDATE test_inputs SET data = %s WHERE id = %s", (json.dumps({"metadata": metadata}), i))
    add_run(c, 'meta', i)
  with_metadata('1.png', {"weather": "rain", "iso": 100, "hdr": True})
  with_metadata('2.png', {"weather": "rain", "iso": 800})
  with_metadata('3.png', {"weather": "snow", "iso": 800, "note": "x" * 300})
  with_metadata('4.png', {})
  found = catalog.list_inputs(['meta'], InputFilters())
  facets = {f['key']: f for f in found['metadata']}
  assert list(facets) == ['iso', 'weather', 'hdr']
  assert facets['weather'] == {'key': 'weather', 'count': 3, 'distinct': 2, 'type': 'string', 'values': [{'value': 'rain', 'count': 2}, {'value': 'snow', 'count': 1}]}
  assert facets['iso']['values'] == [{'value': '800', 'count': 2}, {'value': '100', 'count': 1}]
  assert (facets['iso']['type'], facets['iso']['min'], facets['iso']['max'], facets['hdr']['type']) == ('number', 100, 800, 'boolean')
  # values compared as text, any of a key's values, every key
  assert catalog.list_inputs(['meta'], InputFilters(metadata={'weather': ['rain', 'snow']}))['total'] == 3
  found = catalog.list_inputs(['meta'], InputFilters(metadata={'weather': ['rain'], 'iso': ['800']}))
  assert paths(found) == [('/data', '2.png')] and found['total'] == 1
  assert catalog.list_inputs(['meta'], InputFilters(metadata={'hdr': ['true']}))['total'] == 1
  # a filtered key lists the values the other filters keep: users add values
  facets = {f['key']: f for f in found['metadata']}
  assert facets['weather']['values'] == [{'value': 'rain', 'count': 1}, {'value': 'snow', 'count': 1}]
  assert facets['iso']['values'] == [{'value': '100', 'count': 1}, {'value': '800', 'count': 1}]
  assert catalog.list_input_ids(['meta'], InputFilters(metadata={'iso': ['800']}))['total'] == 2
  # a filter on a key nothing has: still listed, to remove it
  found = catalog.list_inputs(['meta'], InputFilters(metadata={'camera': ['a']}))
  assert found['total'] == 0 and found['metadata'][-1] == {'key': 'camera', 'count': 0, 'distinct': 0, 'type': 'mixed', 'values': []}


def test_metadata_ranges_histograms_and_search(db, inputs):
  c = db.cursor
  def with_metadata(path, metadata):
    i = add_input(c, path)
    c.execute("UPDATE test_inputs SET data = %s WHERE id = %s", (json.dumps({"metadata": metadata}), i))
    add_run(c, 'range', i)
  for n, iso in enumerate([100, 200, 400, 800, 800, 1600, 3200]):
    with_metadata(f'{n}.png', {"iso": iso, "lux": n / 2, "people": n % 3, "exposure": "n/a" if n == 0 else n,
                               "city": f"city-{n}", "nested": {"a": n}})
  with_metadata('x.png', {"iso": "unknown"})
  with_metadata('y.png', {"iso": None, "lux": 1.25})
  found = catalog.list_inputs(['range'], InputFilters())
  facets = {f['key']: f for f in found['metadata']}
  # "unknown" among numbers: not a number key (filters still work on its numbers)
  assert (facets['iso']['type'], facets['exposure']['type'], facets['city']['type'], facets['nested']['type']) == ('mixed', 'mixed', 'string', 'mixed')
  # floats: 20 bins from the min to the max, the max in the last one
  lux = facets['lux']
  assert (lux['type'], lux['min'], lux['max'], lux['integers'], len(lux['histogram'])) == ('number', 0, 3, False, 20)
  assert lux['histogram'][0] == {'start': 0, 'end': 0.15, 'count': 1} and lux['histogram'][-1]['count'] == 1
  assert sum(b['count'] for b in lux['histogram']) == lux['count'] == 8
  # integers spanning fewer than 20: a bin each
  assert facets['people']['integers'] and facets['people']['histogram'] == [{'start': 0, 'end': 1, 'count': 3}, {'start': 1, 'end': 2, 'count': 2}, {'start': 2, 'end': 3, 'count': 2}]
  # ranges compare numbers, never cast other values ("unknown", null, "n/a" are left out)
  def total(meta):
    return catalog.list_inputs(['range'], InputFilters(metadata=meta))['total']
  assert total({'iso': {'min': 200, 'max': 800}}) == 4
  assert total({'iso': {'min': 1000, 'max': None}}) == 2
  assert total({'iso': {'min': None, 'max': 100}}) == 1
  assert total({'iso': {'min': None, 'max': None}}) == 7
  assert total({'exposure': {'min': 0, 'max': 100}}) == 6
  assert total({'lux': {'min': 1.25, 'max': 1.25}}) == 1
  assert total({'iso': {'min': 200, 'max': 800}, 'people': ['0', '1']}) == 3
  # words, in any case and order; leaving some out keeps the inputs without the key (x.png and y.png have no "city")
  assert total({'city': {'text': 'CITY-1'}}) == 1
  assert total({'city': {'text': '3 city'}}) == 1
  assert total({'city': {'text': 'city -3'}}) == 6
  assert total({'city': {'text': '-3 -"city-4"'}}) == 7
  assert total({'city': {'text': 'c*y-5'}}) == 1
  assert total({'city': {'text': '%'}}) == total({'city': {'text': 'c_ty'}}) == total({'nothing': {'text': 'a'}}) == 0
  assert total({'people': {'text': '1'}, 'city': {'text': 'city'}}) == 2
  # leaving values out keeps the inputs without the key (x.png and y.png have no "people")
  assert total({'people': {'not': ['0']}}) == 6
  assert total({'people': {'not': ['0', '1', '2']}}) == 2
  assert total({'people': {'not': ['0']}, 'iso': {'min': 200, 'max': 800}}) == 3
  # ...and the key's facet still counts every value: users bring one back
  left_out = {f['key']: f for f in catalog.list_inputs(['range'], InputFilters(metadata={'people': {'not': ['0']}}))['metadata']}
  assert [v['value'] for v in left_out['people']['values']] == ['0', '1', '2'] and left_out['city']['count'] == 4
  assert catalog.list_input_ids(['range'], InputFilters(metadata={'iso': {'min': 1600, 'max': None}}))['total'] == 2
  # a key with a range keeps its histogram and extent: users move the range
  found = catalog.list_inputs(['range'], InputFilters(metadata={'lux': {'min': 1, 'max': 2}}))
  facets = {f['key']: f for f in found['metadata']}
  assert found['total'] == 4 and (facets['lux']['min'], facets['lux']['max'], facets['lux']['count']) == (0, 3, 8)
  assert facets['people']['count'] == 3
  # a key's values that contain the search, with the other filters
  values = catalog.metadata_values(['range'], InputFilters(), 'city', 'Y-1')
  assert (values['distinct'], values['values']) == (1, [{'value': 'city-1', 'count': 1}])
  values = catalog.metadata_values(['range'], InputFilters(metadata={'people': ['0'], 'city': ['city-0']}), 'city', 'city')
  assert [v['value'] for v in values['values']] == ['city-0', 'city-3', 'city-6']
  assert catalog.metadata_values(['range'], InputFilters(), 'city', '%')['values'] == []
  # the values of the inputs that the filter {text: search} keeps
  assert [v['value'] for v in catalog.metadata_values(['range'], InputFilters(metadata={'city': {'text': '1'}}), 'city', 'y -"y-1" -2 -3')['values']] == ['city-0', 'city-4', 'city-5', 'city-6']
  assert catalog.metadata_values(['range'], InputFilters(), 'nothing', '')['count'] == 0


def test_numbers_written_as_text_and_log_histograms(db, inputs):
  c = db.cursor
  isos = ["100", "200", "400", 800, "800", " 1600 ", "3.2e3"]
  for n, iso in enumerate(isos):
    i = add_input(c, f'{n}.png')
    metadata = {"iso": iso, "exposure": [0.000125, 0.001, 0.004, 0.0167, 0.25, 1, 15][n], "small": n + 1,
                "code": ["007", "1,000", "NaN", "1e999999", "0x10", "12", "13"][n]}
    c.execute("UPDATE test_inputs SET data = %s WHERE id = %s", (json.dumps({"metadata": metadata}), i))
    add_run(c, 'text', i)
  facets = {f['key']: f for f in catalog.list_inputs(['text'], InputFilters())['metadata']}
  # text that reads as a number counts as one (the metadata stays as it is): a range, a histogram
  iso = facets['iso']
  assert (iso['type'], iso['numbers_as_text'], iso['min'], iso['max'], iso['integers']) == ('number', True, 100, 3200, True)
  assert sum(b['count'] for b in iso['histogram']) == 7
  # "800" and 800 are one value, like the ticks compare them
  assert {'value': '800', 'count': 2} in iso['values']
  # 100-3200: log-spaced bins too, from the min to the max
  log = iso['log_histogram']
  assert (len(log), log[0]['start'], log[-1]['end'], sum(b['count'] for b in log)) == (20, 100, 3200, 7)
  assert [b['count'] for b in log if b['count']] == [1, 1, 1, 2, 1, 1]
  assert facets['exposure']['log_histogram'] and 'numbers_as_text' not in facets['exposure']
  # 1-7: not decades, no log bins
  assert 'log_histogram' not in facets['small']
  # "1,000", NaN, hex and exponents PostgreSQL can't hold aren't numbers
  assert facets['code']['type'] == 'string'
  def total(meta):
    return catalog.list_inputs(['text'], InputFilters(metadata=meta))['total']
  assert total({'iso': {'min': 800, 'max': 1600}}) == 3
  assert total({'iso': {'min': 3000, 'max': None}}) == 1
  # a range on text that isn't all numbers: the numbers in it, the rest left out and never cast
  assert total({'code': {'min': 0, 'max': 12}}) == 2


def test_sorts(db, inputs):
  c = db.cursor
  for n, (path, iso) in enumerate([('b/2.png', "800"), ('a/9.png', 100), ('c/1.png', "n/a"), ('d/5.png', None), ('e/3.png', 3200)]):
    i = add_input(c, path)
    c.execute("UPDATE test_inputs SET data = %s WHERE id = %s", (json.dumps({"metadata": {} if iso is None else {"iso": iso}}), i))
    for run in range(n + 1):
      add_run(c, 'sorted', i, days_ago=10 - n)
  def names(sort):
    return [row['path'] for row in catalog.list_inputs(['sorted'], InputFilters(), sort=sort)['inputs']]
  assert names('path') == ['a/9.png', 'b/2.png', 'c/1.png', 'd/5.png', 'e/3.png']
  assert names('path_desc') == names('path')[::-1]
  # the file's name, whatever its folder
  assert names('name') == ['c/1.png', 'b/2.png', 'e/3.png', 'd/5.png', 'a/9.png']
  assert names('runs') == ['e/3.png', 'd/5.png', 'c/1.png', 'a/9.png', 'b/2.png']
  assert names('first_run') == names('last_run') == ['e/3.png', 'd/5.png', 'c/1.png', 'a/9.png', 'b/2.png']
  # by a metadata key: numbers (also as text) in their order, then text, the inputs without it last both ways
  assert names('meta:iso') == ['a/9.png', 'b/2.png', 'e/3.png', 'c/1.png', 'd/5.png']
  assert names('meta_desc:iso') == ['e/3.png', 'b/2.png', 'a/9.png', 'c/1.png', 'd/5.png']
  # a key nobody has, or that looks like SQL: a parameter, every input by path
  assert names("meta:x' OR 1=1 --") == names('path')
  assert catalog.list_input_ids(['sorted'], InputFilters(), sort='meta_desc:iso')['total'] == 5
  # by owner, each one's latest used first, then those whose owner isn't known: nobody could tell, or not read yet
  for path, owner in (('b/2.png', 'bob'), ('a/9.png', 'alice'), ('c/1.png', 'bob'), ('e/3.png', '')):
    c.execute("UPDATE test_inputs SET file_owner = %s WHERE path = %s", (owner, path))
  assert names('owner') == ['a/9.png', 'c/1.png', 'b/2.png', 'e/3.png', 'd/5.png']


def test_only_the_metadata(db, inputs):
  """facets=metadata: what's slow to count, without the folders"""
  found = catalog.list_inputs(['a'], InputFilters(), limit=1, with_facets=True, with_folders=False)
  assert (found['folders'], found['here']) == (None, None) and found['total'] == 4 and found['metadata'] == []


def test_only_the_folders(db, inputs):
  """facets=folders, for the tree of folders: no metadata, no databases"""
  found = catalog.list_inputs(['a'], InputFilters(folder='/data/night'), limit=1, with_facets=True, with_metadata=False)
  assert (found['metadata'], found['databases']) == (None, None)
  assert (found['total'], found['location'], found['here']) == (3, '/data/night', 1)
  assert found['folders'] == [{'folder': '/data/night/rain', 'name': 'rain', 'count': 2}]
  # the web app asks for the counts apart from the pages: the same counts, without a page
  counts = catalog.list_inputs(['a'], InputFilters(folder='/data/night'), limit=1, with_facets=True, with_metadata=False, with_page=False)
  assert counts['inputs'] == [] and {k: v for k, v in counts.items() if k != 'inputs'} == {k: v for k, v in found.items() if k != 'inputs'}


def test_pages_with_the_live_filter_keep_their_order(db, inputs):
  """The live filter applies after the sort (list_inputs): pages are the sorted live inputs, with subprojects too"""
  every = catalog.list_inputs(['a', 'a/b'], InputFilters(), sort='path', limit=100)['inputs']
  paths = [f"{row['database']}/{row['path']}" for row in every]
  assert paths == sorted(paths) and '/data/day/sun.png' not in paths and len(paths) == 5
  pages = [catalog.list_inputs(['a', 'a/b'], InputFilters(), sort='path', limit=2, offset=offset)['inputs'] for offset in (0, 2, 4)]
  assert [row['id'] for page in pages for row in page] == [row['id'] for row in every]


def test_inputs_whose_file_is_missing(db, inputs, people, monkeypatch):
  from backend.inputs import files as input_files
  monkeypatch.setattr(input_files, "execute", catalog.execute)
  assert input_files.save({inputs.rain1: input_files.MISSING, inputs.rain2: input_files.UNKNOWN, inputs.street: input_files.FOUND}, now=NOW) == {"marked": 1, "cleared": 0}
  # marked once: the date it was first found missing stays
  assert input_files.save({inputs.rain1: input_files.MISSING}, now=NOW + datetime.timedelta(days=1)) == {"marked": 0, "cleared": 0}
  assert one(db.cursor, "SELECT file_missing_since FROM test_inputs WHERE id = %s", inputs.rain1)['file_missing_since'] == NOW
  # hidden by default, and counted
  found = catalog.list_inputs(['a'], InputFilters(), sort='path')
  assert ('/data', 'night/rain/1.png') not in paths(found)
  assert (found['total'], found['missing']) == (3, 1)
  assert found['databases'] == [{'database': '/data', 'count': 2}, {'database': '/other', 'count': 1}]
  assert catalog.list_input_ids(['a'], InputFilters())['total'] == 3
  # shown, or only them
  shown = catalog.list_inputs(['a'], InputFilters(missing='show'), sort='path')
  assert ('/data', 'night/rain/1.png') in paths(shown) and (shown['total'], shown['missing']) == (4, 1)
  assert [r['file_missing_since'] for r in shown['inputs'] if r['id'] == inputs.rain1] == [NOW]
  assert paths(catalog.list_inputs(['a'], InputFilters(missing='only'))) == [('/data', 'night/rain/1.png')]
  # the count follows the other filters
  assert catalog.list_inputs(['a'], InputFilters(tokens=['street']))['missing'] == 0
  # "Check files" reads every match, by id, a chunk at a time
  refs = catalog.input_refs_after(['a'], InputFilters(missing='show'), after=0, limit=2)
  assert [r['id'] for r in refs] == sorted([inputs.street, inputs.rain1, inputs.rain2, inputs.other])[:2]
  rest = catalog.input_refs_after(['a'], InputFilters(missing='show'), after=refs[-1]['id'], limit=10)
  assert len(rest) == 2 and set(r['id'] for r in refs + rest) == {inputs.street, inputs.rain1, inputs.rain2, inputs.other}
  # in a collection: counted
  collection_id = catalog.create_collection('a', 'rain', '', [inputs.rain1, inputs.rain2], '', 1, NOW)
  assert catalog.members(catalog.version_of(collection_id, 1)['id'], ['a'])['missing'] == 1
  # found again, or a run on it (api/outputs.py) or `qa inputs add` (input_files.unmark): back
  assert input_files.save({inputs.rain1: input_files.FOUND}) == {"marked": 0, "cleared": 1}
  assert catalog.list_inputs(['a'], InputFilters())['missing'] == 0
  input_files.save({inputs.rain1: input_files.MISSING}, now=NOW)
  assert input_files.unmark([inputs.rain1, inputs.rain2]) == 1 and input_files.unmark([]) == 0


def test_the_missing_filter(db):
  with pytest.raises(ValueError):
    InputFilters(missing='maybe')
  assert InputFilters.from_key(InputFilters(missing='only').key()).missing == 'only'


def test_inputs_made_from_runs(db, inputs):
  """The Origin filter (input_edges, backend/inputs/lineage.py): inputs made from runs, and how many"""
  from backend.inputs import lineage as input_lineage
  c = db.cursor
  output = add_run(c, 'a', inputs.rain1, days_ago=1)
  made = catalog.add_inputs('a', [{"database": "/exports/x", "path": "rain1_gt.png"}, {"database": "/exports/x", "path": "rain1.png"}])
  assert input_lineage.record_edges([
    {"child_input_id": made[0]['id'], "parent_input_id": inputs.rain1, "output_id": output, "producer": {"file": "gt.png"}},
    {"child_input_id": made[1]['id'], "parent_input_id": inputs.rain1, "output_id": None, "producer": {"tool": "denoise"}},
  ], None) == 2
  # written once
  assert input_lineage.record_edges([{"child_input_id": made[0]['id'], "parent_input_id": inputs.rain1, "output_id": output, "producer": {"file": "gt.png"}}], None) == 0
  found = catalog.list_inputs(['a'], InputFilters(origin='runs'))
  assert paths(found) == [('/exports/x', 'rain1_gt.png')] and found['total'] == 1 and found['from_runs'] == 1
  assert catalog.list_inputs(['a'], InputFilters())['from_runs'] == 1
  # the other filters narrow the count
  assert catalog.list_inputs(['a'], InputFilters(folder='/data'))['from_runs'] == 0
  assert catalog.list_input_ids(['a'], InputFilters(origin='runs'))['ids'] == [made[0]['id']]
  used = input_lineage.used_to_make(inputs.rain1, ['a'])
  assert used['count'] == 2 and {i['path'] for i in used['inputs']} == {'rain1_gt.png', 'rain1.png'}
  assert input_lineage.used_to_make(inputs.rain1, ['ab']) == {"count": 0, "inputs": []}
  with pytest.raises(ValueError):
    InputFilters(origin='somewhere')
  assert InputFilters.from_key(InputFilters(origin='runs').key()).origin == 'runs'


def test_filters_are_a_key(db, inputs):
  filters = InputFilters(tokens=['night'], folder='/data', live=False, metadata={'iso': {'min': 100, 'max': None}, 'city': ['Paris']},
                         only={'iso': 100})
  again = InputFilters.from_key(filters.key())
  assert again.key() == filters.key()
  assert (again.tokens, again.folder, again.live, again.metadata, again.only, again.exclude) == (['night'], '/data', False, filters.metadata, {'iso': 100}, None)


class NoRedis:
  """Redis, down: fails at once (unreachable, every call would wait for its timeout)"""
  def __getattr__(self, name):
    def fail(*args, **kwargs):
      import redis
      raise redis.ConnectionError("no redis in these tests")
    return fail


def test_cached_facets_follow_the_inputs(db, inputs, monkeypatch):
  """The API's facets are cached for the same filters on the same inputs: new inputs change them at once"""
  from backend import hybrid_cache
  monkeypatch.setattr(hybrid_cache, 'redis_client', NoRedis())
  monkeypatch.setattr(catalog, 'redis_client', NoRedis())
  catalog.cached_facets.cache_clear()
  try:
    found = catalog.list_inputs(['a'], InputFilters(), limit=1, with_facets=True, cached=True)
    assert found['total'] == 4
    assert catalog.list_inputs(['a'], InputFilters(), limit=1, with_facets=True, cached=True) == found
    add_run(db.cursor, 'a', add_input(db.cursor, 'night/new.png'))
    assert catalog.list_inputs(['a'], InputFilters(), limit=1, with_facets=True, cached=True)['total'] == 5
    # other filters: other facets
    assert catalog.list_inputs(['a'], InputFilters(tokens=['rain']), limit=1, with_facets=True, cached=True)['total'] == 2
  finally:
    catalog.cached_facets.cache_clear()


def test_what_uses_an_input(db, inputs):
  c = db.cursor
  c.execute("INSERT INTO users (id, user_name, full_name) VALUES (1, 'alice', 'Alice A'), (2, 'bob', 'Bob B')")
  add_run(c, 'a', inputs.street, days_ago=2, label='nightly')
  add_run(c, 'a/b', inputs.street, days_ago=7, label='nightly')
  # the batches of the projects that ran on it, the latest first, deleted runs included
  batches = catalog.runs_and_batches(inputs.street, ['a', 'a/b'])[1]
  assert [(b['batch'], b['project'], b['runs']) for b in batches] == [('default', 'a', 2), ('nightly', 'a', 1), ('nightly', 'a/b', 1)]
  assert batches[0]['last_run_at'] == NOW - datetime.timedelta(days=1) and batches[0]['commit'] == 'sha-a'
  assert [b['project'] for b in catalog.runs_and_batches(inputs.street, ['a/b'])[1]] == ['a/b']
  # the collections that have it: those whose latest version does first; not archived ones, not others' personal ones
  hard = catalog.create_collection('a', 'night/hard', '', [inputs.street], '', 1, NOW)
  was = catalog.create_collection('a', 'was', '', [inputs.street, inputs.rain1], '', 1, NOW)
  catalog.add_version(was, 1, [inputs.rain1], '', 1, NOW)
  archived = catalog.create_collection('a', 'archived', '', [inputs.street], '', 1, NOW)
  catalog.update_collection(archived, {"archived": True}, NOW)
  c.execute("INSERT INTO collections (project_id, name, created_by, created_at, updated_at, shared) VALUES ('a', 'bobs', 2, %s, %s, false) RETURNING id", (NOW, NOW))
  bobs = c.fetchone()['id']
  catalog.insert_version(bobs, 1, [inputs.street], '', 2, NOW)
  found = catalog.input_collections(inputs.street, ['a'], user_id=1)
  assert [(f['id'], f['name'], f['in_latest'], f['versions'], f['latest_version']) for f in found] == [(hard, 'night/hard', True, 1, 1), (was, 'was', False, 1, 2)]
  assert [f['name'] for f in catalog.input_collections(inputs.street, ['a'], user_id=2)] == ['bobs', 'night/hard', 'was']
  assert catalog.input_collections(inputs.street, ['other'], user_id=1) == []


def test_batches_of_an_input_name_the_commit_of_their_latest_run(db, inputs):
  c = db.cursor
  def add(sha, days_ago):
    run = add_run(c, 'a', inputs.sun, days_ago=days_ago or 1, label='tune')
    c.execute("UPDATE ci_commits SET hexsha = %s, branch = %s WHERE id = (SELECT b.ci_commit_id FROM batches b JOIN outputs o ON o.batch_id = b.id WHERE o.id = %s)", (sha, f"on-{sha}", run))
    if days_ago is None:
      c.execute("UPDATE outputs SET created_date = NULL WHERE id = %s", (run,))
  def tune():
    return next((b['commit'], b['branch'], b['runs']) for b in catalog.runs_and_batches(inputs.sun, ['a'])[1] if b['batch'] == 'tune')
  add('no-date', None)
  assert tune() == ('no-date', 'on-no-date', 1)
  add('latest', 2)
  add('older', 3)
  add('no-date-2', None)
  assert tune() == ('latest', 'on-latest', 4)
  # at the same time: the last one recorded
  add('same-time', 2)
  assert tune() == ('same-time', 'on-same-time', 5)


def test_databases_ignore_their_own_filter(db, inputs):
  found = catalog.list_inputs(['a'], InputFilters(database='/other'))
  assert paths(found) == [('/other', 'night/street.png')] and found['total'] == 1
  assert found['databases'] == [{'database': '/data', 'count': 3}, {'database': '/other', 'count': 1}]
  assert (found['root'], found['location'], found['here'], found['folders']) == ('/other/night', '/other/night', 1, [])


def test_search(db, inputs):
  assert paths(catalog.list_inputs(['a'], InputFilters(tokens=['RAIN', '2']))) == [('/data', 'night/rain/2.png')]
  assert catalog.list_inputs(['a'], InputFilters(tokens=['%']))['total'] == 0
  # LIKE's wildcards are searched literally
  found = catalog.list_inputs(['ab'], InputFilters(tokens=['_100%']))
  assert paths(found) == [('/data', 'ab_100%.png')]
  assert catalog.list_inputs(['ab'], InputFilters(tokens=['1_0']))['total'] == 0


def test_folders_with_like_wildcards(db, inputs):
  c = db.cursor
  odd = add_input(c, '50%_off/x.png')
  add_run(c, 'a', odd)
  assert paths(catalog.list_inputs(['a'], InputFilters(folder='50%_off'))) == [('/data', '50%_off/x.png')]
  assert catalog.list_inputs(['a'], InputFilters(folder='50%'))['total'] == 0
  assert paths(catalog.list_inputs(['a'], InputFilters(folder='/data/50%_off'))) == [('/data', '50%_off/x.png')]
  assert catalog.list_inputs(['a'], InputFilters(folder='/data/50%'))['total'] == 0


def test_an_input(db, inputs):
  row = catalog.input_in_scope(inputs.street, ['a', 'a/b'])
  assert (row['path'], row['runs']) == ('night/street.png', 2)
  assert catalog.input_in_scope(inputs.ab, ['a', 'a/b']) is None
  assert catalog.input_by_id(inputs.ab)['path'] == 'ab_100%.png'
  assert catalog.input_by_id(999999) is None
  assert catalog.input_stats(inputs.street, ['a/b']) == {'first_run_at': None, 'last_run_at': None, 'runs': 0}
  runs = catalog.runs_and_batches(inputs.street, ['a', 'a/b'])[0]
  assert [r['created_date'] for r in runs] == [NOW - datetime.timedelta(days=1), NOW - datetime.timedelta(days=5)]
  assert (runs[0]['project'], runs[0]['batch'], runs[0]['user'], runs[0]['origin'], runs[0]['deleted'], runs[0]['branch']) == ('a', 'default', 'alice', 'ci', False, 'main')
  assert catalog.runs_and_batches(inputs.sun, ['a'])[0][0]['deleted'] is True
  assert catalog.runs_and_batches(inputs.street, ['a/b']) == ([], [])


def test_inputs_outside(db, inputs):
  assert catalog.inputs_outside([inputs.street, inputs.b_only, inputs.ab, 999999], ['a', 'a/b']) == [inputs.ab, 999999]
  assert catalog.inputs_outside([], ['a']) == []


# Collections

@pytest.fixture
def people(db):
  db.cursor.execute("INSERT INTO users (id, user_name, full_name) VALUES (1, 'alice', 'Alice A'), (2, 'bob', 'Bob B')")
  db.cursor.execute("INSERT INTO groups (id, name) VALUES (5, 'night-team'), (6, 'day-team')")
  db.cursor.execute("INSERT INTO group_members (group_id, user_id) VALUES (5, 2)")


def test_create_and_version(db, inputs, people):
  collection_id = catalog.create_collection('a', 'night/hard', 'Hard ones', [inputs.rain2, inputs.street], 'first', 1, NOW)
  row = catalog.collection_by_id(collection_id)
  assert (row['project_id'], row['name'], row['latest_version'], row['size'], row['created_by_user_name'], row['archived_at']) == ('a', 'night/hard', 1, 2, 'alice', None)
  assert [r['id'] for r in catalog.member_refs(catalog.version_of(collection_id, 1)['id'])] == [inputs.rain2, inputs.street]

  # bob saves version 2
  assert catalog.add_version(collection_id, 1, [inputs.street, inputs.rain1, inputs.b_only], 'more', 2, NOW + datetime.timedelta(hours=1)) == 2
  row = catalog.collection_by_id(collection_id)
  assert (row['latest_version'], row['size'], row['updated_at'], row['created_by_user_name']) == (2, 3, NOW + datetime.timedelta(hours=1), 'alice')
  versions = catalog.versions_of(collection_id)
  assert [(v['version'], v['size'], v['notes'], v['created_by_user_name']) for v in versions] == [(2, 3, 'more', 'bob'), (1, 2, 'first', 'alice')]
  # version 1 didn't change
  v1 = catalog.version_of(collection_id, 1)
  assert catalog.member_ids(v1['id']) == {inputs.rain2, inputs.street}
  assert catalog.version_of(collection_id, 3) is None

  # someone saved meanwhile
  with pytest.raises(catalog.StaleVersion) as e:
    catalog.add_version(collection_id, 1, [], '', 1)
  assert e.value.latest_version == 2
  # an empty version is fine
  assert catalog.add_version(collection_id, 2, [], '', 1) == 3


def test_members_in_their_order_with_their_runs(db, inputs, people):
  collection_id = catalog.create_collection('a', 'mixed', '', [inputs.b_only, inputs.ab, inputs.street], '', 1, NOW)
  version_id = catalog.version_of(collection_id, 1)['id']
  found = catalog.members(version_id, ['a', 'a/b'])
  assert [(r['id'], r['position'], r['runs']) for r in found['inputs']] == [(inputs.b_only, 0, 1), (inputs.ab, 1, 0), (inputs.street, 2, 2)]
  assert found['total'] == 3 and found['inputs'][1]['last_run_at'] is None
  assert [r['id'] for r in catalog.members(version_id, ['a'], ['street'])['inputs']] == [inputs.street]
  page = catalog.members(version_id, ['a'], limit=1, offset=5)
  assert page == {'inputs': [], 'total': 3, 'missing': None}
  assert catalog.members(version_id, ['a'], ['nothing'], offset=1) == {'inputs': [], 'total': 0, 'missing': None}
  # each page is a part of the whole, searched or not (every path has a "."): the total counts them all
  for tokens in ([], ['.']):
    for offset in range(4):
      page = catalog.members(version_id, ['a', 'a/b'], tokens, limit=2, offset=offset)
      assert (page['inputs'], page['total']) == (found['inputs'][offset:offset + 2], 3)


def test_names_are_unique_per_project(db, inputs, people):
  catalog.create_collection('a', 'night', '', [], '', 1, NOW)
  assert catalog.name_taken('a', 'night') is not None and catalog.name_taken('a/b', 'night') is None
  db.cursor.execute("SAVEPOINT s")
  with pytest.raises(Exception):
    catalog.create_collection('a', 'night', '', [], '', 1, NOW)
  db.cursor.execute("ROLLBACK TO SAVEPOINT s")
  # the same name in a subproject is another collection
  catalog.create_collection('a/b', 'night', '', [], '', 1, NOW)


def test_find_the_nearest(db, inputs, people):
  db.cursor.execute("INSERT INTO projects (id) VALUES ('a/b/c')")
  in_a = catalog.create_collection('a', 'night', '', [], '', 1, NOW)
  in_b = catalog.create_collection('a/b', 'night', '', [], '', 1, NOW)
  assert catalog.find_collection(['a/b/c', 'a/b', 'a'], 'night')['id'] == in_b
  assert catalog.find_collection(['a'], 'night')['id'] == in_a
  assert catalog.find_collection(['a/b/c', 'a/b', 'a'], 'day') is None
  # archived ones resolve
  catalog.update_collection(in_b, {'archived': True}, NOW)
  assert catalog.find_collection(['a/b/c', 'a/b', 'a'], 'night')['id'] == in_b


def test_list_rename_archive(db, inputs, people):
  first = catalog.create_collection('a', 'night/hard', '', [inputs.street], '', 1, NOW)
  second = catalog.create_collection('a/b', 'b-only', '', [], '', 1, NOW)
  catalog.create_collection('ab', 'elsewhere', '', [], '', 1, NOW)
  assert [r['id'] for r in catalog.collections_of(['a/b', 'a'])] == [second, first]
  catalog.update_collection(first, {'name': 'night/harder', 'description': 'Harder', 'archived': True}, NOW + datetime.timedelta(hours=1))
  assert [r['id'] for r in catalog.collections_of(['a/b', 'a'])] == [second]
  row = [r for r in catalog.collections_of(['a/b', 'a'], archived=True) if r['id'] == first][0]
  assert (row['name'], row['description'], row['archived_at'], row['size']) == ('night/harder', 'Harder', NOW + datetime.timedelta(hours=1), 1)
  # archiving again keeps the date, unarchiving clears it
  catalog.update_collection(first, {'archived': True}, NOW + datetime.timedelta(hours=2))
  assert catalog.collection_by_id(first)['archived_at'] == NOW + datetime.timedelta(hours=1)
  catalog.update_collection(first, {'archived': False}, NOW)
  assert catalog.collection_by_id(first)['archived_at'] is None
  catalog.update_collection(first, {})
  assert catalog.collection_by_id(first, for_update=True)['id'] == first


def test_personal_collections_are_their_creators(db, inputs, people):
  shared = catalog.create_collection('a', 'night/hard', '', [inputs.street], '', 1, NOW)
  alices = catalog.create_collection('a', 'alice/try', '', [inputs.rain1], '', 1, NOW, shared=False)
  assert [r['id'] for r in catalog.collections_of(['a'], user_id=1)] == [alices, shared]
  assert [r['id'] for r in catalog.collections_of(['a'], user_id=2)] == [shared]
  assert [r['id'] for r in catalog.collections_of(['a'])] == [shared]
  assert catalog.collection_by_id(alices)['shared'] is False
  assert catalog.find_collection(['a'], 'alice/try', user_id=1)['id'] == alices
  assert catalog.find_collection(['a'], 'alice/try', user_id=2) is None
  # what's only in alice's collection isn't seen through it by bob
  assert catalog.in_collections_of(inputs.rain1, ['a'], 1)
  assert not catalog.in_collections_of(inputs.rain1, ['a'], 2)
  # names stay unique per project
  assert catalog.name_taken('a', 'alice/try') == alices
  catalog.update_collection(alices, {'shared': True}, NOW)
  assert catalog.find_collection(['a'], 'alice/try', user_id=2)['id'] == alices


def test_inputs_of_collections_are_kept(db, inputs, people):
  collection_id = catalog.create_collection('a', 'keep', '', [inputs.street], '', 1, NOW)
  assert catalog.in_collections_of(inputs.street, ['a/b', 'a'])
  assert not catalog.in_collections_of(inputs.street, ['a/b'])
  db.cursor.execute("SAVEPOINT s")
  with pytest.raises(Exception, match='foreign key'):
    db.cursor.execute("DELETE FROM test_inputs WHERE id = %s", (inputs.street,))
  db.cursor.execute("ROLLBACK TO SAVEPOINT s")
  # deleting the project deletes its collections
  db.cursor.execute("DELETE FROM input_projects WHERE project_id = 'a'")
  db.cursor.execute("DELETE FROM ci_commits WHERE project_id = 'a'")
  db.cursor.execute("DELETE FROM projects WHERE id = 'a'")
  assert catalog.collection_by_id(collection_id) is None
  assert one(db.cursor, "SELECT count(*) AS n FROM collection_members")['n'] == 0


def test_favorites_and_pins(db, inputs, people):
  first = catalog.create_collection('a', 'one', '', [], '', 1, NOW)
  second = catalog.create_collection('a', 'two', '', [], '', 1, NOW)
  catalog.set_favorite(2, first, True)
  catalog.set_favorite(2, first, True)
  assert catalog.favorite_ids(2, [first, second]) == {first}
  assert catalog.favorite_ids(None, [first]) == set() and catalog.favorite_ids(2, []) == set()
  catalog.set_favorite(2, first, False)
  assert catalog.favorite_ids(2, [first, second]) == set()

  for changed in (True, False):
    assert catalog.set_pin(first, None, True, 1) is changed
    assert catalog.set_pin(first, 5, True, 2) is changed
  assert catalog.pins_of([first, second]) == {first: [{'id': None, 'public_id': None, 'name': None}, {'id': 5, 'public_id': None, 'name': 'night-team'}]}
  catalog.set_pin(first, None, False, 1)
  assert catalog.pins_of([first]) == {first: [{'id': 5, 'public_id': None, 'name': 'night-team'}]}
  assert catalog.set_pin(first, 5, False, 2) is True and catalog.set_pin(first, 5, False, 2) is False
  assert catalog.pins_of([first]) == {} and catalog.pins_of([]) == {}

  db.cursor.execute("INSERT INTO group_members (group_id, user_id) VALUES (6, 2)")
  assert catalog.groups_of(2) == [{'id': 6, 'public_id': None, 'name': 'day-team'}, {'id': 5, 'public_id': None, 'name': 'night-team'}] and catalog.groups_of(None) == []
  db.cursor.execute("DELETE FROM group_members WHERE group_id = 6")
  assert catalog.group_ids_of(2) == [5] and catalog.group_ids_of(1) == [] and catalog.group_ids_of(None) == []
  assert catalog.group_exists(6) and not catalog.group_exists(7)


# The metadata as rows (backend/inputs/metadata_sync.py), and the facets counted in memory (backend/inputs/metadata_store.py)

def metadata_rows(cursor, input_id):
  cursor.execute("""
    SELECT k.key, v.value, v.number, im.type FROM input_metadata im
    JOIN metadata_keys k ON k.id = im.key_id JOIN metadata_values v ON v.id = im.value_id
    WHERE im.test_input_id = %s ORDER BY k.key
  """, (input_id,))
  return [(r['key'], r['value'], r['number'], r['type']) for r in cursor.fetchall()]


def test_input_metadata_follows_test_inputs(db):
  from decimal import Decimal
  c, t = db.cursor, catalog.METADATA_TYPES
  i = one(c, "INSERT INTO test_inputs (database, path, data) VALUES ('/d', 'a.png', %s) RETURNING id",
          json.dumps({"metadata": {"iso": 800, "mode": "800", "hdr": True, "nested": {"a": 1}, "list": [1],
                                   "none": None, "long": "x" * 201, "max": "y" * 200, "exp": " 1e3 "}}))['id']
  assert metadata_rows(c, i) == [
    ('exp', ' 1e3 ', Decimal('1E+3'), t['string']), ('hdr', 'true', None, t['boolean']), ('iso', '800', Decimal(800), t['number']),
    ('list', '[1]', None, t['array']), ('max', 'y' * 200, None, t['string']), ('mode', '800', Decimal(800), t['string']),
    ('nested', '{"a": 1}', None, t['object']),
  ]
  # "800" and 800 are one value of a key
  c.execute("SELECT count(*) AS n FROM metadata_values v JOIN metadata_keys k ON k.id = v.key_id WHERE k.key = 'iso'")
  assert c.fetchone()['n'] == 1
  # updates replace them; other changes leave them
  c.execute("UPDATE test_inputs SET data = %s WHERE id = %s", (json.dumps({"metadata": {"iso": "800"}}), i))
  assert metadata_rows(c, i) == [('iso', '800', Decimal(800), t['string'])]
  c.execute("UPDATE test_inputs SET file_missing_since = now() WHERE id = %s", (i,))
  assert metadata_rows(c, i) == [('iso', '800', Decimal(800), t['string'])]
  c.execute("UPDATE test_inputs SET data = '{}' WHERE id = %s", (i,))
  assert metadata_rows(c, i) == []
  # inputs added with metadata, and metadata merged into theirs (POST /inputs)
  c.execute("INSERT INTO projects (id) VALUES ('p')")
  found = catalog.add_inputs('p', [{"database": "/d", "path": "a.png", "metadata": {"camera": "A"}},
                                   {"database": "/d", "path": "b.png", "metadata": {"camera": "B", "iso": 100}}], now=NOW)
  assert [metadata_rows(c, f['id']) for f in found] == [
    [('camera', 'A', None, t['string'])], [('camera', 'B', None, t['string']), ('iso', '100', Decimal(100), t['number'])],
  ]
  # deleted inputs: their rows too
  c.execute("DELETE FROM input_projects WHERE test_input_id = %s", (found[1]['id'],))
  c.execute("DELETE FROM test_inputs WHERE id = %s", (found[1]['id'],))
  assert metadata_rows(c, found[1]['id']) == []


def test_metadata_with_unicode_spaces_is_saved(db):
  """PostgreSQL's \\s matches U+2003 in most locales, but its numeric doesn't read it: saving the input failed"""
  from decimal import Decimal
  c = db.cursor
  metadata = {"em": "\u2003800", "ideographic": "800\u3000", "ascii": " \t\n\r\f\v800 "}
  i = one(c, "INSERT INTO test_inputs (database, path, data) VALUES ('/d', 'spaces.png', %s) RETURNING id", json.dumps({"metadata": metadata}))['id']
  assert [(key, value, number) for key, value, number, _ in metadata_rows(c, i)] == [
    ('ascii', metadata["ascii"], Decimal(800)), ('em', metadata["em"], None), ('ideographic', metadata["ideographic"], None)]
  # filters cast the same text, from rows (PostgreSQL casts constants before CASE looks at them)
  number = numeric_sql("m.value", "(m.value #>> '{}')")
  c.execute(f"SELECT m.key, {number} AS number FROM test_inputs t, jsonb_each(t.meta) m WHERE t.id = %s ORDER BY 1", (i,))
  assert [(r['key'], r['number']) for r in c.fetchall()] == [('ascii', Decimal(800)), ('em', None), ('ideographic', None)]
  # `qa batch` reads them the same
  assert re.search(NUMERIC_TEXT, metadata["ascii"], re.ASCII) and not re.search(NUMERIC_TEXT, metadata["em"], re.ASCII)


def random_metadata(rng, n):
  """Metadata of every kind the facets read: numbers, text that reads as one, booleans, nested values, ties, long text"""
  for i in range(n):
    meta = {}
    if rng.random() < 0.9:
      meta['iso'] = rng.choice([50, 100, 200, 400, 800, '800', ' 1600 ', 3200, '3.2e3', 6400])
    if rng.random() < 0.8:
      meta['lux'] = round(rng.uniform(0.01, 5000), rng.choice([0, 1, 3]))
    meta['camera'] = rng.choice('ABCDE')
    meta['day'] = rng.random() < 0.5
    if rng.random() < 0.5:
      meta['gain'] = rng.choice([1, 2, 2.5, 'n/a', None, True])
    if rng.random() < 0.3:
      meta['note'] = rng.choice(['x' * 250, f"note {i}", f"note {i % 7}", 'Note', 'note', 'élan', 'Zebra', '_a'])
    if rng.random() < 0.2:
      meta['nested'] = rng.choice([{"a": i % 3}, [i % 2], {}])
    meta['rating'] = rng.randint(1, 5)
    meta['big'] = rng.choice([10 ** 30, -10 ** 30, 0, 7, '1e-3'])
    meta['temperature'] = round(rng.uniform(-10, 40), 1)
    yield meta


def test_metadata_facets_in_memory_are_those_of_sql(db, monkeypatch):
  import random
  c = db.cursor
  rng = random.Random(7)
  for n, meta in enumerate(random_metadata(rng, 300)):
    i = add_input(c, f'f{n % 3}/{n}.png')
    c.execute("UPDATE test_inputs SET data = %s WHERE id = %s", (json.dumps({"metadata": meta}), i))
    add_run(c, 'mix', i)
  filters = [
    {}, {'folder': '/data/f1'}, {'tokens': ['1']},
    {'metadata': {'camera': ['A', 'B']}}, {'metadata': {'iso': {'min': 200, 'max': 1600}, 'camera': ['C']}},
    {'metadata': {'gain': {'not': ['n/a']}, 'day': ['true']}}, {'metadata': {'note': {'text': 'note -3'}, 'camera': ['A', 'B']}}, {'metadata': {'nothing': ['x']}},
    {'metadata': {'lux': {'min': None, 'max': 100}, 'note': {'not': ['note']}, 'rating': ['1', '2']}},
  ]
  for f in filters:
    answers = []
    for enabled in (True, False):
      monkeypatch.setattr(metadata_store, "ENABLED", enabled)
      answers.append(catalog.list_inputs(['mix'], InputFilters(**f), with_page=False))
    assert answers[0] == answers[1], f
    assert answers[0]['metadata'], f
  # what they cover: numbers (some as text, huge ones), text, ties at the 20th value, long text left out
  facets = {f['key']: f for f in catalog.list_inputs(['mix'], InputFilters(), with_page=False)['metadata']}
  assert {k: f['type'] for k, f in facets.items()} == {
    'camera': 'string', 'day': 'boolean', 'rating': 'number', 'big': 'number', 'temperature': 'number', 'iso': 'number',
    'lux': 'number', 'gain': 'mixed', 'note': 'string', 'nested': 'mixed'}
  assert facets['iso']['numbers_as_text'] and facets['iso']['log_histogram'] and facets['big']['max'] == 10 ** 30
  assert facets['note']['distinct'] > 20 and 'x' * 250 not in {v['value'] for v in facets['note']['values']}


def test_big_scopes_are_counted_in_sql(db, inputs, monkeypatch):
  c = db.cursor
  i = add_input(c, 'big.png')
  c.execute("UPDATE test_inputs SET data = %s WHERE id = %s", (json.dumps({"metadata": {"iso": 100, "camera": "A"}}), i))
  add_run(c, 'big', i)
  monkeypatch.setattr(metadata_store, "MAX_ROWS", 1)
  facets = catalog.list_inputs(['big'], InputFilters(), with_page=False)['metadata']
  assert [(f['key'], f['count']) for f in facets] == [('camera', 1), ('iso', 1)]
  assert [store for _, _, store in metadata_store._stores.values()] == ([None] if metadata_store.ENABLED else [])


def test_metadata_facets_follow_changes(db, inputs):
  c = db.cursor
  i = add_input(c, 'm.png')
  c.execute("UPDATE test_inputs SET data = %s WHERE id = %s", (json.dumps({"metadata": {"camera": "A"}}), i))
  add_run(c, 'm', i)
  def values():
    facets = catalog.list_inputs(['m'], InputFilters(), with_page=False)['metadata']
    return [v['value'] for v in facets[0]['values']]
  assert values() == ['A']
  # a run's new metadata (api/outputs.py): the project's generation changes
  c.execute("UPDATE test_inputs SET data = %s WHERE id = %s", (json.dumps({"metadata": {"camera": "B"}}), i))
  catalog.metadata_changed('m')
  assert values() == ['B']
  # a new input
  j = add_input(c, 'n.png')
  c.execute("UPDATE test_inputs SET data = %s WHERE id = %s", (json.dumps({"metadata": {"camera": "C"}}), j))
  add_run(c, 'm', j)
  assert values() == ['B', 'C']


def test_input_metadata_triggers_scale(db):
  """Updates of many inputs that don't change their metadata (files marked missing) stay cheap: no join of the triggers' tables"""
  import time
  c = db.cursor
  c.execute("""INSERT INTO test_inputs (database, path, data) SELECT '/s', 'f' || i, json_build_object('metadata', json_build_object('k', i % 7))
               FROM generate_series(1, 20000) i""")
  started = time.monotonic()
  c.execute("UPDATE test_inputs SET file_missing_since = now() WHERE database = '/s'")
  assert time.monotonic() - started < 10
  c.execute("SELECT count(*) AS n FROM input_metadata")
  assert c.fetchone()['n'] == 20000


def test_metadata_facets_fall_back_to_sql(db, inputs, monkeypatch):
  """A store that can't be built (a timeout), or counts that fail: the facets are counted in SQL, in the same transaction"""
  c = db.cursor
  for n, camera in enumerate('AAB'):
    i = add_input(c, f'fb{n}.png')
    c.execute("UPDATE test_inputs SET data = %s WHERE id = %s", (json.dumps({"metadata": {"camera": camera}}), i))
    add_run(c, 'fb', i)
  expected = catalog.list_inputs(['fb'], InputFilters(metadata={'camera': ['A']}), with_page=False)
  assert [v['count'] for v in expected['metadata'][0]['values']] == [2, 1]
  if not metadata_store.ENABLED:
    return
  def failing(*args):
    raise RuntimeError("no")
  rows_sql = metadata_store.ROWS_SQL
  metadata_store.clear()
  monkeypatch.setattr(metadata_store, "ROWS_SQL", "SELECT 1/0 AS n")
  assert catalog.list_inputs(['fb'], InputFilters(metadata={'camera': ['A']}), with_page=False) == expected
  monkeypatch.setattr(metadata_store, "ROWS_SQL", rows_sql)
  metadata_store.clear()
  monkeypatch.setattr(metadata_store, "counted", failing)
  assert catalog.list_inputs(['fb'], InputFilters(metadata={'camera': ['A']}), with_page=False) == expected


def test_stores_kept_are_bounded(db, inputs, monkeypatch):
  c = db.cursor
  for project in ('k1', 'k2'):
    i = add_input(c, f'{project}.png')
    c.execute("UPDATE test_inputs SET data = %s WHERE id = %s", (json.dumps({"metadata": {"a": 1, "b": 2}}), i))
    add_run(c, project, i)
  monkeypatch.setattr(metadata_store, "MAX_ROWS_KEPT", 3)
  for project in ('k1', 'k2'):
    assert catalog.list_inputs([project], InputFilters(), with_page=False)['metadata']
  assert list(metadata_store._stores) == ([('k2',)] if metadata_store.ENABLED else [])


def test_facets_version_follows_what_the_facets_count(db, inputs):
  # The facets stay cached while it's the same (input_catalog.FACETS_TTL is long): it must change with what they count
  catalog.refresh_hidden('a')
  version = catalog.facets_version(['a'])
  assert version[4] == (1, inputs.sun), "day/sun.png is hidden: its runs were deleted"

  assert catalog.facets_version(['a']) == version
  # a new run shows an input the live filter hid
  add_run(db.cursor, 'a', inputs.sun)
  shown = catalog.facets_version(['a'])
  assert shown != version and shown[:4] == version[:4], "the metadata store doesn't depend on the live filter"
  # its runs deleted, once the live filter is refreshed (ensure_hidden, before the version is read)
  db.cursor.execute("UPDATE outputs SET deleted = true WHERE test_input_id = %s", (inputs.sun,))
  catalog.refresh_hidden('a')
  assert catalog.facets_version(['a']) == version
  # metadata changed by another project: inputs are shared
  catalog.metadata_changed('another/project')
  assert catalog.facets_version(['a'])[:4] != version[:4]
  # a new input
  changed = catalog.facets_version(['a'])
  add_run(db.cursor, 'a', add_input(db.cursor, 'new.png'))
  assert catalog.facets_version(['a'])[:4] != changed[:4]


class FakeRedis:
  """What metadata_store, input_catalog and hybrid_cache ask of Redis"""
  def __init__(self):
    self.data = {}
  def get(self, key):
    return self.data.get(key)
  def mget(self, keys):
    return [self.data.get(k) for k in keys]
  def set(self, key, value, nx=False, ex=None):
    if nx and key in self.data:
      return None
    self.data[key] = value if isinstance(value, bytes) else str(value).encode()
    return True
  def incr(self, key):
    self.data[key] = str(int(self.data.get(key, 0)) + 1).encode()
  def delete(self, *keys):
    for k in keys:
      self.data.pop(k, None)
  def exists(self, key):
    return int(key in self.data)
  def scan_iter(self, match):
    return [k for k in self.data if k.startswith(match.removesuffix('*'))]
  def pipeline(self, transaction=True):
    redis = self
    class Pipeline:
      def __init__(self):
        self.calls = []
      def set(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self
      def execute(self):
        return [redis.set(*a, **k) for a, k in self.calls]
    return Pipeline()


@pytest.fixture
def shared_stores(monkeypatch):
  """metadata_store with a Redis of its own, and a build that says when it runs"""
  import pickle
  from backend import hybrid_cache
  redis = FakeRedis()
  monkeypatch.setattr(hybrid_cache, "redis_client", redis)
  monkeypatch.setattr(hybrid_cache, "redis_available", lambda: True)
  monkeypatch.setattr(metadata_store, "SHARED", True)
  monkeypatch.setattr(metadata_store, "ENABLED", True)
  monkeypatch.setattr(metadata_store, "_stores", {})
  monkeypatch.setattr(metadata_store, "BUILD_WAIT_S", 2)
  built = []
  monkeypatch.setattr(metadata_store, "build_safely", lambda projects: built.append(projects) or f"built by {os.getpid()}")
  key = metadata_store.REDIS_KEY.format(pickle.dumps(('p',)).hex())
  return SimpleNamespace(redis=redis, built=built, key=key)


def test_one_process_builds_a_store_the_others_wait_for_it(shared_stores):
  import threading
  from backend import cache_values
  s = shared_stores
  version_key = s.key + metadata_store.VERSION_SUFFIX
  # another process holds the lock: we wait for its copy, and don't build
  s.redis.set(s.key + metadata_store.LOCK_SUFFIX, 1)
  def other_process_done():
    s.redis.set(s.key, cache_values.dumps(s.key, "built elsewhere"))
    s.redis.set(version_key, cache_values.dumps(version_key, (1,)))
    s.redis.delete(s.key + metadata_store.LOCK_SUFFIX)
  threading.Timer(0.3, other_process_done).start()
  assert metadata_store.store_of(['p'], (1,)) == "built elsewhere" and s.built == []
  # another version: we build it (holding the lock meanwhile), and share it
  assert metadata_store.store_of(['p'], (2,)).startswith("built by") and s.built == [['p']]
  assert cache_values.loads(version_key, s.redis.get(version_key)) == (True, (2,))
  assert not s.redis.exists(s.key + metadata_store.LOCK_SUFFIX)


def test_a_store_is_built_here_when_its_builder_gives_up(shared_stores):
  s = shared_stores
  # the lock goes without a copy (the other process failed): we build it
  s.redis.set(s.key + metadata_store.LOCK_SUFFIX, 1)
  import threading
  threading.Timer(0.3, lambda: s.redis.delete(s.key + metadata_store.LOCK_SUFFIX)).start()
  assert metadata_store.store_of(['p'], (1,)).startswith("built by") and s.built == [['p']]


def test_stores_not_shared_are_built_without_waiting(shared_stores, monkeypatch):
  import time
  s = shared_stores
  monkeypatch.setattr(metadata_store, "SHARED", False)
  s.redis.set(s.key + metadata_store.LOCK_SUFFIX, 1)
  started = time.monotonic()
  assert metadata_store.store_of(['p'], (1,)).startswith("built by")
  assert time.monotonic() - started < 1


def test_requests_dont_wait_for_the_live_filter(db, inputs, monkeypatch):
  """The refresh of the hidden inputs runs in the background: queries read what the last one wrote"""
  from backend import background
  monkeypatch.setattr(catalog, "ensure_hidden", ORIGINAL_ENSURE_HIDDEN)
  monkeypatch.setattr(catalog, "_refreshed", {})
  submitted = []
  monkeypatch.setattr(background, "submit", lambda key, work: submitted.append((key, work)))
  # never refreshed: nothing is hidden yet, and the refresh is asked for once
  assert ('/data', 'day/sun.png') in paths(catalog.list_inputs(['a'], InputFilters()))
  assert ('/data', 'day/sun.png') in paths(catalog.list_inputs(['a'], InputFilters()))
  assert [key for key, _ in submitted] == [('inputs-hidden', (('a', True),))]
  submitted.pop()[1]()
  assert ('/data', 'day/sun.png') not in paths(catalog.list_inputs(['a'], InputFilters()))
  assert submitted == []
  # a refresh that fails is asked for again by the next request
  catalog.live_changed()
  monkeypatch.setattr(catalog, "refresh_hidden_of", lambda todo, generation: 1 / 0)
  catalog.list_inputs(['a'], InputFilters())
  with pytest.raises(ZeroDivisionError):
    submitted.pop()[1]()
  catalog.list_inputs(['a'], InputFilters())
  assert len(submitted) == 1


def test_one_process_refreshes_the_live_filter(shared_stores, monkeypatch):
  monkeypatch.setattr(catalog, "redis_client", shared_stores.redis)
  monkeypatch.setattr(catalog, "redis_available", lambda: True)
  generation = (b'3', b'1')
  assert catalog.claim_refresh('p', False, generation)
  assert not catalog.claim_refresh('p', False, generation), "another process did, for this generation"
  assert catalog.claim_refresh('p', False, (b'4', b'1')), "runs were deleted since"
  assert catalog.claim_refresh('p', True, (b'4', b'1')), "a full refresh looks at more rows"
  assert not catalog.claim_refresh('p', True, (b'4', b'1'))
  assert not catalog.claim_refresh('p', False, (b'4', b'1')), "a full refresh is also a live one"
  # a refresh that failed: the others do it
  catalog.release_refresh('p', True)
  assert catalog.claim_refresh('p', True, (b'4', b'1'))


def test_facets_are_served_with_the_last_store_while_the_next_is_built(db, inputs, monkeypatch):
  """The API's facets don't wait for a store: counted with the scope's last one, `stale`, until the next is built"""
  from backend import background
  if not metadata_store.ENABLED:
    return
  c = db.cursor
  i = add_input(c, 'm.png')
  c.execute("UPDATE test_inputs SET data = %s WHERE id = %s", (json.dumps({"metadata": {"camera": "A"}}), i))
  add_run(c, 's', i)
  submitted = []
  monkeypatch.setattr(background, "submit", lambda key, work: submitted.append((key, work)))
  def served():
    facets = catalog.served_facets(['s'], InputFilters(), True, False)
    return facets['stale'], facets['total'], [(v['value'], v['count']) for v in facets['metadata'][0]['values']]
  # the first time ever: the request builds the store
  assert served() == (False, 1, [('A', 1)]) and submitted == []
  # a new input: the total is current, the metadata the last store's, and the next store is asked for
  j = add_input(c, 'n.png')
  c.execute("UPDATE test_inputs SET data = %s WHERE id = %s", (json.dumps({"metadata": {"camera": "B"}}), j))
  add_run(c, 's', j)
  assert served() == (True, 2, [('A', 1)])
  assert [key for key, _ in submitted] == [('metadata-store', ('s',))]
  # built: counted with it, and cached
  submitted.pop()[1]()
  assert served() == (False, 2, [('A', 1), ('B', 1)]) and submitted == []


def test_folders_of_inputs_in_buckets_keep_their_url(db, inputs):
  c = db.cursor
  for path, database in (('night/1.png', 's3://frames/drives'), ('day/1.png', 's3://frames/drives'), ('a.png', 's3://fruit'), ('x/1.png', '/data')):
    add_run(c, 'cloud', add_input(c, path, database))
  # a bucket is one folder at the root, never 's3:' then ''
  found = catalog.list_inputs(['cloud'], InputFilters())
  assert (found['root'], found['location']) == ('', '')
  assert sorted((f['folder'], f['count']) for f in found['folders']) == [('/data', 1), ('s3://frames', 2), ('s3://fruit', 1)]
  found = catalog.list_inputs(['cloud'], InputFilters(folder='s3://frames'))
  assert (found['total'], found['location']) == (2, 's3://frames/drives')
  assert [f['folder'] for f in found['folders']] == ['s3://frames/drives/day', 's3://frames/drives/night']
  # buckets only: their common folder is the root, not 's3:/'
  found = catalog.list_inputs(['cloud'], InputFilters(database='s3://frames/drives'))
  assert found['location'] == 's3://frames/drives'
  assert (catalog.common_folder('s3://frames/a.png', 's3://fruit/b.png'), catalog.common_folder('s3://frames/a.png', 's3://frames/b.png')) == ('', 's3://frames')
