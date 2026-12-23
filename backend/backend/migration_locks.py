"""
Schema changes on a database that's in use: they never wait long for a lock, and say who holds it.

ALTER TABLE needs its table for itself. While it waits for a transaction that read the table, every new query on the
table waits behind it: one forgotten transaction and a migration freeze the server. If the deploy is killed, its session
stays in PostgreSQL, still waiting, and still in everyone's way. So, for the migrations (alembic/env.py) and the tables
the app creates when it's imported (create_missing_tables), `guarded(connection)`:
- gives up on a lock after LOCK_TIMEOUT. migrate.sh tries again for a while: in between, the queries go through.
  Not for CREATE/DROP INDEX CONCURRENTLY: they wait for older transactions, but nobody's reads or writes wait for them,
  and an index build that gives up leaves an invalid index.
- logs the sessions it waits for (`blockers`).
- ends those idle in a transaction for END_IDLE_SECONDS: a psql left open, a process that's gone. Requests are never
  that old (uwsgi's harakiri), and PostgreSQL does the same after 10 minutes with our services/db/qaboard.conf.
  Sessions running a query (a backup, a report) are only logged.

A migration can still set its own lock_timeout, with SET LOCAL.
"""
import logging
import os
import re
from contextlib import contextmanager
from threading import Event, Thread

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.pool import NullPool

logger = logging.getLogger(__name__)

# More than PostgreSQL's deadlock_timeout (1s): deadlocks are reported as such
LOCK_TIMEOUT = '2s'
# 0: never. uwsgi's harakiri is 300s (backend/uwsgi.ini)
END_IDLE_SECONDS = int(os.getenv('QABOARD_MIGRATIONS_END_IDLE_SECONDS') or 300)
POLL_SECONDS = 0.5

CONCURRENTLY = re.compile(r'\b(CREATE|DROP|REINDEX)\b.*\bCONCURRENTLY\b', re.I | re.S)

BLOCKERS = text("""
  SELECT pid, usename, application_name, client_addr::text AS client, state,
    extract(epoch FROM clock_timestamp() - xact_start)::int AS transaction_seconds,
    extract(epoch FROM clock_timestamp() - state_change)::int AS state_seconds,
    left(regexp_replace(query, '\\s+', ' ', 'g'), 120) AS query
  FROM pg_stat_activity WHERE pid = ANY(pg_blocking_pids(:pid))
""")
# Checks again that it's idle: it may have moved on since we looked
END_IDLE = text("""
  SELECT pg_terminate_backend(pid) FROM pg_stat_activity
  WHERE pid = :pid AND state LIKE 'idle in transaction%' AND state_change < clock_timestamp() - make_interval(secs => :seconds)
""")


def blockers(connection, pid: int) -> list:
  """The sessions that the session `pid` waits for"""
  return list(connection.execute(BLOCKERS, {"pid": pid}).mappings())


def _watch(url, pid: int, done: Event, end_idle_seconds: int) -> None:
  seen = set()
  engine = create_engine(url, poolclass=NullPool, isolation_level='AUTOCOMMIT', connect_args={"connect_timeout": 20})
  try:
    with engine.connect() as connection:
      while not done.wait(POLL_SECONDS):
        for b in blockers(connection, pid):
          idle = (b['state'] or '').startswith('idle in transaction')
          if b['pid'] not in seen:
            seen.add(b['pid'])
            logger.warning(
              "The migration waits for a lock held by session %s (%s, user %s, from %s): %s for %ss, in a transaction for %ss. Last query: %s",
              b['pid'], b['application_name'] or 'unnamed', b['usename'], b['client'] or 'local', b['state'], b['state_seconds'], b['transaction_seconds'], b['query'],
            )
          if idle and end_idle_seconds and (b['state_seconds'] or 0) >= end_idle_seconds:
            try:
              if connection.execute(END_IDLE, {"pid": b['pid'], "seconds": end_idle_seconds}).scalar():
                logger.warning("Ended session %s: it did nothing in its transaction for %ss", b['pid'], b['state_seconds'])
            except Exception as e:  # another role's session
              logger.warning("Could not end session %s, end it yourself: %s", b['pid'], str(e).splitlines()[0])
              end_idle_seconds = 0
  except Exception:
    # it only helps: never fails a migration
    logger.warning("Could not look for what blocks the migration", exc_info=True)
  finally:
    engine.dispose()


@contextmanager
def guarded(connection, end_idle_seconds: int = END_IDLE_SECONDS):
  """For the schema changes made with `connection`, which must not be in a transaction yet. See the module's docstring."""
  if connection.dialect.name != 'postgresql':
    yield
    return

  def set_timeout(value):
    connection.exec_driver_sql(f"SET lock_timeout = '{value}'")
    connection.commit()

  def before(conn, cursor, statement, parameters, context, executemany):
    if CONCURRENTLY.search(statement):
      cursor.execute("SET lock_timeout = 0")

  def after(conn, cursor, statement, parameters, context, executemany):
    if CONCURRENTLY.search(statement):
      cursor.execute(f"SET lock_timeout = '{LOCK_TIMEOUT}'")

  pid = connection.exec_driver_sql("SELECT pg_backend_pid()").scalar()
  set_timeout(LOCK_TIMEOUT)
  event.listen(connection, 'before_cursor_execute', before)
  event.listen(connection, 'after_cursor_execute', after)
  done = Event()
  watcher = Thread(target=_watch, args=(connection.engine.url, pid, done, end_idle_seconds), daemon=True, name='migration-locks')
  watcher.start()
  try:
    yield
  finally:
    done.set()
    watcher.join(5)
    event.remove(connection, 'before_cursor_execute', before)
    event.remove(connection, 'after_cursor_execute', after)
    # the connection goes back to a pool: the app's queries wait for their locks
    try:
      connection.rollback()
      set_timeout(0)
    except Exception:  # it broke: what broke it is what to report
      connection.invalidate()


def create_missing_tables(engine, metadata) -> None:
  """
  metadata.create_all(). A new table's foreign keys lock the tables they point to: what writes to users or projects
  waits for them, and they wait for it.
  """
  with engine.connect() as connection:
    missing = set(metadata.tables) - set(inspect(connection).get_table_names())
    connection.rollback()
    if not missing:
      return
    with guarded(connection):
      metadata.create_all(connection)
      connection.commit()
