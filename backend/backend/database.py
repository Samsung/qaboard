import logging
import os

from typing import cast

from sqlalchemy import ColumnElement, CursorResult, create_engine
from sqlalchemy.orm import sessionmaker, scoped_session, declarative_base
from sqlalchemy_utils import database_exists, create_database

from .settings import env_flag

logger = logging.getLogger(__name__)


# For other databases read http://docs.sqlalchemy.org/en/latest/core/engines.html
# http://docs.sqlalchemy.org/en/latest/dialects/mysql.html
# http://docs.sqlalchemy.org/en/latest/core/engines.html
# https://github.com/PyMySQL/mysqlclient-python
db_type = os.getenv('QABOARD_DB_TYPE', 'postgresql')

db_user = os.getenv('QABOARD_DB_USER', 'qaboard')
db_password = os.getenv('QABOARD_DB_PASSWORD', 'password')
db_host = os.getenv('QABOARD_DB_HOST', 'db')
db_port = os.getenv('QABOARD_DB_PORT', 5432)
db_name = os.getenv('QABOARD_DB_NAME', 'qaboard')
# like other flags, QABOARD_DB_ECHO=0 or false turns it off
db_echo = env_flag(os.getenv('QABOARD_DB_ECHO', ''))


import ujson

# Connections per process. uwsgi runs 4 threads per process (uwsgi.ini), each with its own session: 4 is enough,
# the overflow covers the occasional extra connection (the metrics' background thread). Plus SIDE_POOL_SIZE for
# `side_engine`. The jobs worker has more threads: it sizes its pool to them (size_pool, jobs/worker.py). The
# database's max_connections must cover (pool_size + max_overflow + SIDE_POOL_SIZE) * processes * replicas, with the
# jobs workers, twice during rolling deploys: see services/db/qaboard.conf
db_pool_size = int(os.getenv('QABOARD_DB_POOL_SIZE', 4))
db_max_overflow = int(os.getenv('QABOARD_DB_MAX_OVERFLOW', 1))
SIDE_POOL_SIZE = 1

# SQLAlchemy 2.1 uses psycopg (3) for postgresql:// URLs: we install psycopg2
db_driver = 'postgresql+psycopg2' if db_type == 'postgresql' else db_type
engine_url = f'{db_driver}://{db_user}:{db_password}@{db_host}:{db_port}/{db_name}'
def make_engine(pool_size=db_pool_size, max_overflow=db_max_overflow, pool_timeout=30):
	"""Engines with the app's settings: background jobs with many threads (scans) get their own, with a bigger pool"""
	return create_engine(
		engine_url,
		echo=db_echo,
		pool_size=pool_size,
		max_overflow=max_overflow,
		pool_timeout=pool_timeout,
		# Checks connections before using them: after a restart of the database (or a connection it closed, e.g.
		# idle_in_transaction_session_timeout), requests reconnect instead of failing.
		pool_pre_ping=True,
		# Replaces connections after 30 minutes, before firewalls or the database drop them, and so the database's
		# per-connection memory (caches) doesn't grow forever.
		pool_recycle=1800,
		json_deserializer=ujson.loads,
		json_serializer=ujson.dumps,
		# fallback_application_name: who we are in pg_stat_activity, unless $PGAPPNAME says it (init.sh, migrate.sh)
		connect_args={"connect_timeout": 20, "fallback_application_name": "qaboard"},
	)
engine = make_engine()
# For the connections code opens while its caller's session may hold one of `engine`'s: reading the settings
# (settings._database_rows), claiming a refresh of a user's groups (access/refresh.claim). From `engine`'s pool, once
# every connection was held by a session whose request then asked for a second one, they all waited for each other
# until pool_timeout, again for each such read (with more threads than connections: werkzeug's, or uwsgi's raised).
# Short reads: they wait their turn a little, then fail (their callers fall back).
side_engine = make_engine(pool_size=SIDE_POOL_SIZE, max_overflow=0, pool_timeout=5)


def size_pool(pool_size: int, max_overflow: int = db_max_overflow, of=None) -> None:
  """
  `engine`'s pool, for a process with more threads than uwsgi's (the jobs worker), before they connect: `engine` and
  `db_session` are created when this module is imported, so we replace the pool as engine.dispose() does, keeping its
  other settings and its listeners (backend/monitoring.py's): the arguments of QueuePool.recreate().
  """
  of = engine if of is None else of
  pool = of.pool
  of.pool = pool.__class__(
    pool._creator,
    pool_size=pool_size,
    max_overflow=max_overflow,
    pre_ping=pool._pre_ping,
    use_lifo=pool._pool.use_lifo,
    timeout=pool._timeout,
    recycle=pool._recycle,
    echo=pool.echo,
    logging_name=pool._orig_logging_name,
    reset_on_return=pool._reset_on_return,
    _dispatch=pool.dispatch,
    dialect=pool._dialect,
  )
  pool.dispose()


try:
  if not database_exists(engine_url + "?connect_timeout=20"):
    create_database(engine.url)
except Exception as e:
  logger.error("Could not connect to %s://%s@%s:%s/%s: %s", db_type, db_user, db_host, db_port, db_name, e)


# This is the recommended integration with Flask
# It scopes session within HTTP requests
from greenlet import getcurrent
Session = sessionmaker(bind=engine)
db_session = scoped_session(
    sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=engine),
    scopefunc=getcurrent
)

def end_transaction(session) -> None:
  """
  Commits, and keeps the objects as they were loaded. For jobs, before they work on files: a transaction that read a
  table locks it until it ends, and migrations of the table (then every query on it) wait for it.
  """
  session = session() if isinstance(session, scoped_session) else session
  expire = session.expire_on_commit
  session.expire_on_commit = False
  try:
    session.commit()
  finally:
    session.expire_on_commit = expire


def rows_changed(result) -> int:
  """How many rows an INSERT, UPDATE or DELETE sent with session.execute() changed: its type doesn't say it knows"""
  return cast(CursorResult, result).rowcount


def condition(column) -> ColumnElement[bool]:
  """A nullable boolean column as a filter: SQL takes NULL as false there, its type (`bool | None`) doesn't say so"""
  return column


Base = declarative_base() # prints (no name)

# Committed audit events: printed (QABOARD_AUDIT_STDOUT), and notifications (backend/notifications/events.py)
from .audit import install_listeners
install_listeners()
# Counts runs and the pool's connections, for Prometheus (backend/monitoring.py)
from .monitoring import install_database
install_database(engine)
# The Inputs page's live filter: its list of hidden inputs is computed again when runs are deleted or restored
from .inputs.catalog import watch_live_runs
watch_live_runs()
Base.query = db_session.query_property()
