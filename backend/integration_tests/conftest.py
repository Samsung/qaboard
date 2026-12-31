"""
Integration tests: the real app, without mocks, on a real PostgreSQL. They check what the unit tests can't:
SQL, migrations, and how the request hooks (backend/actor.py) and the endpoints work together.

  BACKEND_TEST_MODE=no-mock QABOARD_TEST_DATABASE_URL=postgresql://qaboard:password@localhost:5432/qaboard \
    pytest integration_tests

The tests create their own database next to the one in the URL, and drop it at the end.
Without those variables, nothing runs: the unit tests' conftest.py would mock the app.
"""
import os
import uuid
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import pytest


DATABASE_URL = os.environ.get('QABOARD_TEST_DATABASE_URL')
ENABLED = bool(DATABASE_URL) and os.environ.get('BACKEND_TEST_MODE') == 'no-mock'
if not ENABLED:
  print("Skipping the integration tests: set BACKEND_TEST_MODE=no-mock and QABOARD_TEST_DATABASE_URL")
  collect_ignore_glob = ["test_*.py"]
else:
  import psycopg2
  url = urlparse(DATABASE_URL)
  test_database = f"qaboard_tests_{uuid.uuid4().hex[:8]}"
  def admin_sql(sql):
    # CREATE/DROP DATABASE can't run in a transaction: no `with connection`
    connection = psycopg2.connect(DATABASE_URL)
    connection.autocommit = True
    try:
      connection.cursor().execute(sql)
    finally:
      connection.close()
  admin_sql(f'CREATE DATABASE "{test_database}"')
  data_dir = Path(tempfile.mkdtemp(prefix='qaboard-tests-'))
  # not inside the data folder: the server never writes there for clients (backend/storage.py)
  storage_dir = Path(tempfile.mkdtemp(prefix='qaboard-tests-storage-'))
  # backend/database.py and backend/config.py read them when they're imported
  os.environ.update({
    'QABOARD_DB_HOST': url.hostname or 'localhost',
    'QABOARD_DB_PORT': str(url.port or 5432),
    'QABOARD_DB_USER': url.username or 'qaboard',
    'QABOARD_DB_PASSWORD': url.password or '',
    'QABOARD_DB_NAME': test_database,
    'QABOARD_DATA_DIR': str(data_dir),
    'QABOARD_STORAGE_ROOTS': str(storage_dir),
    'SECRET_KEY': 'integration-tests',
    'QABOARD_HOST': 'localhost:5151',
    # tests sign up on an empty database: test_first_admin.py turns the setup page on
    'QABOARD_SETUP': 'off',
    # tests of the jobs worker don't want its default jobs (test_storage_usage.py does)
    'QABOARD_STORAGE_USAGE_AUTO': '0',
    'QABOARD_GROUPS_SYNC_AUTO': '0',
    'QABOARD_INPUT_DATES_AUTO': '0',
    # audit() refuses actions missing from backend/audit_actions.py
    'QABOARD_AUDIT_STRICT': '1',
    # every test also runs the hooks that count requests for Prometheus (test_monitoring.py)
    'QABOARD_METRICS': '1',
    'QABOARD_METRICS_DIR': str(data_dir / 'metrics'),
    # what requests leave for the background (backend/background.py) is done before they answer: tests see it
    'QABOARD_BACKGROUND': 'inline',
  })
  for name in ['QABOARD_LOGIN_TYPE', 'QABOARD_LOGIN_REQUIRED', 'QABOARD_DISABLE_SIGNUP', 'QABOARD_INGEST_AUTH',
               'QABOARD_ADMINS', 'QABOARD_ADMIN_USER', 'QABOARD_ADMIN_PASSWORD', 'QABOARD_ADMIN_PASSWORD_FILE', 'QABOARD_SETUP_TOKEN', 'QABOARD_LOGIN_RESTRICTED', 'QABOARD_URL', 'QABOARD_ALLOWED_ORIGINS', 'SENTRY_DSN',
               'QABOARD_METRICS_TOKEN', 'QABOARD_METRICS_ALLOWED_NETWORKS']:
    os.environ.pop(name, None)


def own_redis_database():
  """
  pytest -n runs several processes, each with its own PostgreSQL database: they need their own Redis too, and not the
  server's (0). Their projects have the same names: a process believed that another one had refreshed its Inputs page.
  """
  import redis
  from backend import hybrid_cache
  worker = os.environ.get('PYTEST_XDIST_WORKER', 'gw0').removeprefix('gw')
  pool = hybrid_cache.redis_client.connection_pool
  pool.connection_kwargs['db'] = 1 + int(worker) % 15
  # those opened already use the server's
  pool.reset()
  try:
    # what the previous tests left
    hybrid_cache.redis_client.flushdb()
  except redis.RedisError:
    # no Redis: the server does without, and so do the tests
    pass


@pytest.fixture(scope='session')
def app():
  import backend
  # Hashing passwords is slow on purpose: not in tests, where we create many users
  import backend.api.auth
  from werkzeug.security import generate_password_hash
  backend.api.auth.generate_password_hash = lambda password: generate_password_hash(password, method='pbkdf2:sha256:1')
  own_redis_database()
  yield backend.app
  from backend.database import db_session, engine
  db_session.remove()
  engine.dispose()
  # the server runs PostgreSQL 12 (docker-compose.yml): no DROP DATABASE ... WITH (FORCE), it's 13+
  admin_sql(f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{test_database}' AND pid <> pg_backend_pid()")
  admin_sql(f'DROP DATABASE IF EXISTS "{test_database}"')


def empty_tables():
  """
  Empties the tables, and restarts their ids. TRUNCATE ... RESTART IDENTITY on all of them does, but it makes new files
  for each table and index, used or not: 100 ms per test (240 ms on PostgreSQL 12), a third of the suite's time.
  Here, only on the tables the test wrote to. It must leave what TRUNCATE leaves, tables without any page: in pages with
  room, PostgreSQL puts new rows before older ones, and tests that read rows without an ORDER BY fail now and then.
  """
  from backend.database import Base, engine
  names = [t.name for t in Base.metadata.sorted_tables]
  every_table = ', '.join(f'"{name}"' for name in names)
  with_pages = "SELECT relname FROM pg_class WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace AND relname = ANY (%s) AND pg_relation_size(oid) > 0"
  connection = engine.raw_connection()
  try:
    cursor = connection.cursor()
    # TRUNCATE's lock: it waits for the transactions that other threads still have open, whose rows would stay
    cursor.execute(f'LOCK TABLE {every_table} IN ACCESS EXCLUSIVE MODE')
    cursor.execute(with_pages, [names])
    used = [name for name, in cursor.fetchall()]
    # all the tables are emptied: without checking the foreign keys, whatever their order
    cursor.execute('SET LOCAL session_replication_role = replica')
    for name in used:
      cursor.execute(f'DELETE FROM "{name}"')
    # the sequences of the tables' columns. Those that gave ids to rows that were rolled back, too
    cursor.execute("""
      SELECT setval(s.seqrelid, s.seqstart, false) FROM pg_sequence s
      JOIN pg_depend d ON d.objid = s.seqrelid AND d.classid = 'pg_class'::regclass AND d.deptype IN ('a', 'i')
      JOIN pg_class t ON t.oid = d.refobjid AND t.relname = ANY (%s)
      WHERE pg_sequence_last_value(s.seqrelid) IS NOT NULL""", [names])
    connection.commit()
    if used:
      connection.driver_connection.autocommit = True  # VACUUM can't run in a transaction
      try:
        cursor.execute('VACUUM (INDEX_CLEANUP ON, TRUNCATE ON) ' + ', '.join(f'"{name}"' for name in used))
        cursor.execute(with_pages, [names])
        if cursor.fetchall():
          # another connection could still see the rows
          cursor.execute(f'TRUNCATE {every_table} RESTART IDENTITY CASCADE')
      finally:
        connection.driver_connection.autocommit = False
  finally:
    connection.close()


@pytest.fixture(autouse=True)
def empty_database(app, monkeypatch, request):
  """Every test starts with empty tables and the default settings"""
  for name in ['QABOARD_LOGIN_REQUIRED', 'QABOARD_DISABLE_SIGNUP', 'QABOARD_INGEST_AUTH', 'QABOARD_ADMINS', 'QABOARD_ALLOWED_ORIGINS']:
    monkeypatch.delenv(name, raising=False)
  # Most tests send results without a token: they were written when ingest.auth's default was "off". The server's
  # default is "token" (test_ingest.py checks it); tests of the other modes set them
  from backend import settings
  if not request.node.get_closest_marker('real_ingest_default'):
    monkeypatch.setitem(settings.DEFINITIONS, 'ingest.auth', settings.DEFINITIONS['ingest.auth']._replace(default='off'))
  yield
  from backend.database import db_session
  from backend import settings
  db_session.rollback()
  db_session.remove()
  empty_tables()
  settings.invalidate_cache()
  # /api/v1/projects keeps everyone's usage for a minute
  from backend.api import project_lists, admin, usage
  project_lists.forget_usage()
  # the admin overview keeps its usage-based items for a few minutes, Admin > Usage its tables
  admin.usage_items.cache_clear()
  usage.cached_usage.cache_clear()
  # the Inputs page's facets: the next test's inputs have the same ids (RESTART IDENTITY)
  from backend.inputs import catalog as input_catalog
  input_catalog.cached_facets.cache_clear()
  from backend.inputs import metadata_store
  metadata_store.clear()
  # the live filter: which projects this process refreshed (input_projects.hidden_runs)
  input_catalog._refreshed.clear()
  # the unreachable folders each process keeps a few seconds
  from backend.inputs import files as input_files
  input_files.reset_caches()


@pytest.fixture
def client(app):
  return app.test_client()


@pytest.fixture
def make_client(app):
  return app.test_client


@pytest.fixture
def make_user():
  """Creates a local user: make_user('alice', is_admin=True)"""
  def make(user_name, password='password', email=None, **fields):
    from backend.database import db_session
    from backend.api.auth import create_user
    user = create_user({
      "user_name": user_name, "full_name": user_name.title(), "email": email or f"{user_name}@example.com",
      "password": password, "login_type": "LOCAL", "data": {},
    }, sign_up=False)
    for key, value in fields.items():
      setattr(user, key, value)
    db_session.commit()
    return user
  return make


def login(client, user_name, password='password'):
  response = client.post('/api/v1/user/auth/', data={"username": user_name, "password": password})
  assert response.status_code == 200, response.get_json()
  return client


@pytest.fixture
def logged_in(make_user, make_client):
  """A client logged-in as a new user: alice_client = logged_in('alice')"""
  def make(user_name='alice', **fields):
    make_user(user_name, **fields)
    return login(make_client(), user_name)
  return make


def new_token(client, **body):
  """Creates a token from a logged-in client: returns the answer, whose "token" is the secret"""
  response = client.post('/api/v1/user/tokens', json={"name": "test", "scopes": ["read", "ingest", "act"], **body})
  assert response.status_code == 201, response.get_json()
  return response.get_json()


def bearer(token: str) -> dict:
  return {"Authorization": f"Bearer {token}"}


def make_projects(*project_ids):
  """Projects with a commit each, so they're listed"""
  import datetime
  from backend.database import db_session
  from backend.models import Project, CiCommit
  for project_id in project_ids:
    project = Project(id=project_id, data={})
    db_session.add(project)
    db_session.add(CiCommit('a' * 40, project=project, branch='master', authored_datetime=datetime.datetime.now(datetime.timezone.utc)))
  db_session.commit()


def forget_what_is_kept():
  """What each process keeps for a few seconds: else counts of queries depend on when they expire, and on the tests before"""
  from backend import buckets, locations, quotas, settings
  for module in (buckets, locations, quotas):
    module.invalidate()
  settings.invalidate_cache()


def queries_of(client, url) -> int:
  """How many SQL statements GET `url` runs: lists mustn't run more when they have more rows"""
  from sqlalchemy import event
  from backend.database import engine, db_session
  # nothing already loaded in the session
  db_session.remove()
  forget_what_is_kept()
  statements = []
  listen = lambda conn, cursor, statement, *args: statements.append(statement)
  event.listen(engine, 'before_cursor_execute', listen)
  try:
    response = client.get(url)
    assert response.status_code == 200, response.get_json()
  finally:
    event.remove(engine, 'before_cursor_execute', listen)
  db_session.remove()
  return len(statements)
