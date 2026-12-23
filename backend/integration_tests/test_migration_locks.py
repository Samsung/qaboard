"""
Schema changes on a database in use (backend/migration_locks.py), and the transactions of the jobs that work on files:
they must not hold the locks migrations wait for.
"""
import logging
import time
from contextlib import contextmanager
from threading import Thread

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from .test_jobs import World, run_jobs, start, storage, world, admin, job  # noqa: F401 (fixtures)
from .test_migrations import alembic, sql  # noqa: F401 (fixture)


@contextmanager
def another_session(statement):
  """Someone's transaction, open: it did `statement`, and holds its locks"""
  from backend.database import make_engine
  engine = make_engine()  # the alembic fixture disposes of the app's
  try:
    with engine.connect() as connection:
      connection.execute(text(statement))
      yield connection
  finally:
    engine.dispose()


def pid_of(connection):
  return connection.connection.dbapi_connection.info.backend_pid


def test_migrations_give_up_on_locks_and_say_who_holds_them(alembic, caplog):
  """Without a lock_timeout of their own, like c8e0a2b4d6f9's downgrade: it drops a column of outputs"""
  alembic('downgrade', 'c8e0a2b4d6f9')
  caplog.set_level(logging.WARNING, 'backend.migration_locks')
  # the migrations' logging configuration replaces the handlers
  records = []
  handler = logging.Handler()
  handler.emit = lambda record: records.append(record.getMessage())
  logging.getLogger('backend.migration_locks').addHandler(handler)
  try:
    with another_session("SELECT count(*) FROM outputs") as reader:
      started = time.monotonic()
      with pytest.raises(OperationalError, match='lock timeout'):
        alembic('downgrade', 'b7d9f1a3c5e8')
      assert time.monotonic() - started < 10
      # it stopped waiting: others can use the table
      with another_session("SET LOCAL lock_timeout = '1s'") as other:
        other.execute(text("SELECT count(*) FROM outputs"))
      assert any(f"held by session {pid_of(reader)} (qaboard, " in m and "SELECT count(*) FROM outputs" in m for m in records), records
      # it's not idle for long enough: it goes on
      reader.execute(text("SELECT 1"))
  finally:
    logging.getLogger('backend.migration_locks').removeHandler(handler)
  # nothing of it is left in the app's connections
  assert sql("SHOW lock_timeout") == [('0',)]


def test_sessions_forgotten_in_a_transaction_are_ended(app):
  from backend.database import engine
  from backend.migration_locks import guarded
  with another_session("SELECT count(*) FROM outputs") as forgotten:
    time.sleep(1.1)
    with engine.connect() as connection, guarded(connection, end_idle_seconds=1):
      connection.execute(text("LOCK TABLE outputs IN ACCESS EXCLUSIVE MODE"))
      connection.rollback()
    with pytest.raises(OperationalError):
      forgotten.execute(text("SELECT 1"))
    forgotten.invalidate()


def test_sessions_that_run_a_query_are_never_ended(app):
  from backend.database import engine
  from backend.migration_locks import guarded
  errors = []
  def report():
    try:
      with another_session("SELECT count(*) FROM outputs") as connection:
        connection.execute(text("SELECT pg_sleep(5)"))
    except Exception as e:
      errors.append(e)
  thread = Thread(target=report)
  thread.start()
  time.sleep(1.5)
  try:
    with engine.connect() as connection, guarded(connection, end_idle_seconds=1):
      with pytest.raises(OperationalError, match='lock timeout'):
        connection.execute(text("LOCK TABLE outputs IN ACCESS EXCLUSIVE MODE"))
      connection.rollback()
  finally:
    thread.join()
  assert not errors


def test_concurrent_index_builds_wait_for_older_transactions(app):
  """They block nobody, and giving up would leave an invalid index"""
  from backend.database import engine
  from backend.migration_locks import guarded
  done = []
  def build():
    with engine.connect().execution_options(isolation_level='AUTOCOMMIT') as connection, guarded(connection):
      connection.execute(text("CREATE INDEX CONCURRENTLY test_concurrent ON outputs (id)"))
      done.append(connection.execute(text("SHOW lock_timeout")).scalar())
  thread = Thread(target=build)
  try:
    with another_session("UPDATE outputs SET id = id WHERE false"):
      thread.start()
      time.sleep(3)  # longer than LOCK_TIMEOUT
      assert not done and thread.is_alive()
    thread.join(20)
    assert done == ['2s']
    assert sql("SELECT indisvalid FROM pg_index WHERE indexrelid = 'test_concurrent'::regclass") == [(True,)]
  finally:
    thread.join(20)
    sql("DROP INDEX IF EXISTS test_concurrent")


def test_missing_tables_are_created_without_waiting_for_long(app):
  """What the app does when it's imported: deleted_batches has foreign keys to ci_commits and users"""
  from backend.database import engine
  from backend.migration_locks import create_missing_tables
  from backend.models import Base
  sql("DROP TABLE deleted_batches")
  try:
    with another_session("UPDATE users SET id = id WHERE false"):
      started = time.monotonic()
      with pytest.raises(OperationalError, match='lock timeout'):
        create_missing_tables(engine, Base.metadata)
      assert time.monotonic() - started < 10
  finally:
    create_missing_tables(engine, Base.metadata)
  assert sql("SELECT count(*) FROM deleted_batches") == [(0,)]


def locked_tables():
  """The tables a migration would wait for"""
  return {name for (name,) in sql("""
    SELECT DISTINCT c.relname FROM pg_locks l JOIN pg_class c ON c.oid = l.relation
    WHERE l.pid <> pg_backend_pid() AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database())
      AND c.relname IN ('outputs', 'batches', 'ci_commits', 'projects', 'test_inputs')
  """)}


def test_hard_deletes_dont_lock_tables_while_they_delete_files(admin, world, storage, monkeypatch):  # noqa: F811
  from backend.jobs import hard_delete
  batch = world.batch('proj')
  for name in ['a', 'b']:
    world.run(batch, override=storage / name / 'run', files=True)
  world.run(batch, files=True)
  world.commit()
  locked = []
  real_delete = hard_delete.delete_files
  def delete_files(path):
    locked.append(locked_tables())
    return real_delete(path)
  monkeypatch.setattr(hard_delete, 'delete_files', delete_files)
  answer = start(admin)
  run_jobs()
  assert job(admin, answer["id"])["progress"]["runs_deleted"] == 3
  assert locked == [set()] * 3


def test_dry_runs_dont_keep_a_transaction_for_the_whole_job(admin, world, storage, monkeypatch):  # noqa: F811
  """The locks of a batch are released before the next one"""
  from backend.database import db_session
  from backend.jobs import hard_delete
  for label in ['one', 'two', 'three']:
    world.run(world.batch('proj', label=label), files=True)
  world.commit()
  transactions = []
  real_missing = hard_delete.HardDelete.missing
  def missing(self, *args, **kwargs):
    transactions.append(db_session.execute(text("SELECT xact_start FROM pg_stat_activity WHERE pid = pg_backend_pid()")).scalar())
    return real_missing(self, *args, **kwargs)
  monkeypatch.setattr(hard_delete.HardDelete, 'missing', missing)
  start(admin, dry_run=True)
  run_jobs()
  assert len(set(transactions)) == 3
