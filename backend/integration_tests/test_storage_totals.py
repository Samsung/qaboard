"""
storage_totals: whatever changes storage_usage, what each user stores in each project is the sum of their rows, for everyone
who reads it (backend/storage_totals.py). Each test compares them.
"""
import importlib.util
import threading
from pathlib import Path

import pytest
from sqlalchemy import text

from backend import storage_totals
from .test_run_counts import sql
from .test_storage_usage import world, alice, setup_runs, refresh  # noqa: F401 (fixtures)
from .test_jobs import storage, admin  # noqa: F401 (fixtures)


EXPECTED = text(f"""
  SELECT project_id, user_name, {', '.join(f'sum({value})' for value in storage_totals.SUMS.values())}
  FROM storage_usage u GROUP BY project_id, user_name""")


def check(session=None):
  """The totals are the sums of the usage. Returns them: {(project, user): {...}}"""
  from backend.database import db_session
  session = session or db_session
  read = lambda statement: {(project, user): dict(zip(storage_totals.SUMS, map(int, sums))) for project, user, *sums in session.execute(statement)}
  expected = read(EXPECTED)
  assert read(text(storage_totals.rows_sql())) == expected
  if session is db_session:
    session.commit()
  return expected


def rows():
  return sql("SELECT count(*) FROM storage_totals")[0][0]


INSERT = """
  INSERT INTO storage_usage (batch_id, user_name, project_id, ci_commit_id, hexsha, batch_label, nb_runs, bytes, updated_at, deleted_runs, deleted_bytes, bucket_bytes, deleted_bucket_bytes)
  SELECT b, u, :project, (SELECT min(id) FROM ci_commits), 'a', 'x', 2, :bytes, now(), 1, 7, :bucket, 3
  FROM unnest(CAST(:batches AS integer[])) b, unnest(CAST(:users AS text[])) u"""


def insert(batches, users=('alice',), project='p', bytes=100, bucket=0, session=None):
  sql(INSERT, session, batches=list(batches), users=list(users), project=project, bytes=bytes, bucket=bucket)


@pytest.fixture
def batches(app):
  """The ids of 6 batches"""
  sql("INSERT INTO projects (id, data) VALUES ('p', '{}'), ('q', '{}')")
  sql("INSERT INTO ci_commits (hexsha, project_id, authored_datetime, committer_name, data) VALUES ('a', 'p', now(), 'Bob', '{}')")
  return [id for (id,) in sql("INSERT INTO batches (ci_commit_id, label, created_date, data) SELECT (SELECT id FROM ci_commits), i::text, now(), '{}' "
                              "FROM generate_series(1, 6) i RETURNING id")]


def test_totals_follow_the_usage(batches):
  a, b, c, *_ = batches
  assert check() == {}
  insert([a, b], ['alice', 'bob'])
  # a row per project and user, not per batch
  assert rows() == 2
  # more in the bucket than in all, e.g. sizes that clients said: each row counts for at least 0 on the server
  insert([c], project='q', bytes=10, bucket=50)
  assert check() == {
    **{('p', user): {"runs": 4, "bytes": 200, "deleted_runs": 2, "deleted_bytes": 14, "deleted_unmeasured": 0, "server": 214, "bucket": 6} for user in ('alice', 'bob')},
    ('q', 'alice'): {"runs": 2, "bytes": 10, "deleted_runs": 1, "deleted_bytes": 7, "deleted_unmeasured": 0, "server": 7, "bucket": 53},
  }
  before = rows()
  sql("UPDATE storage_usage SET updated_at = now(), folder = '/x'")
  assert rows() == before, "nothing we sum changed"
  sql("UPDATE storage_usage SET bytes = bytes + 5, deleted_unmeasured = 1 WHERE batch_id = :a", a=a)
  assert check()[('p', 'bob')]['bytes'] == 205
  # to another project, and another user
  sql("UPDATE storage_usage SET project_id = 'q' WHERE batch_id = :b", b=b)
  sql("UPDATE storage_usage SET user_name = 'carol' WHERE batch_id = :b AND user_name = 'bob'", b=b)
  assert set(check()) == {('p', 'alice'), ('p', 'bob'), ('q', 'alice'), ('q', 'carol')}
  sql("DELETE FROM storage_usage WHERE user_name = 'bob'")
  assert ('p', 'bob') not in check()


def test_deleted_batches_and_upserts(batches):
  a, b, *_ = batches
  insert([a, b])
  # the foreign key deletes their usage
  sql("DELETE FROM batches WHERE id = :a", a=a)
  assert check()[('p', 'alice')]['bytes'] == 100
  # both triggers in one statement: a row there is, one there isn't
  sql(INSERT + " ON CONFLICT (batch_id, user_name) DO UPDATE SET bytes = EXCLUDED.bytes", batches=[b], users=['alice', 'bob'], project='p', bytes=30, bucket=0)
  assert {user: total['bytes'] for (_, user), total in check().items()} == {'alice': 30, 'bob': 30}


def test_transactions(batches):
  from backend.database import engine
  from sqlalchemy.orm import Session
  with Session(engine) as session:
    insert(batches[:2], session=session)
    check(session)
    # not for others, until it's committed
    assert check() == {}
    session.rollback()
  assert check() == {} and rows() == 0


def test_compact_while_the_usage_changes(batches):
  from backend.database import db_session, engine
  from sqlalchemy.orm import Session
  insert(batches[:3])
  insert(batches[:3], ['gone'])
  sql("UPDATE storage_usage SET bytes = 1")
  sql("DELETE FROM storage_usage WHERE user_name = 'gone'")
  expected, latest = check(), storage_totals.compact(db_session)
  assert rows() == 1 and check() == expected
  # since then: only what changed
  insert(batches[:1], ['bob'])
  sql("UPDATE storage_usage SET bytes = 2")
  latest = storage_totals.compact(db_session, latest)
  assert rows() == 2 and check()[('p', 'alice')]['bytes'] == 6
  assert storage_totals.compact(db_session, latest) >= latest

  stop, errors = threading.Event(), []
  def compacting():
    with Session(engine) as session:
      while not stop.is_set():
        storage_totals.compact(session)
  def changing(batch):
    with Session(engine) as session:
      for size in range(25):
        session.execute(text("UPDATE storage_usage SET bytes = :size WHERE batch_id = :batch"), {"size": size, "batch": batch})
        session.commit()
        # the usage and the totals in the same snapshot
        session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        check(session)
        session.rollback()
  def catching(function, *args):
    try:
      function(*args)
    except BaseException as e:
      errors.append(e)
  workers = [threading.Thread(target=catching, args=(compacting,)) for _ in range(2)]
  changes = [threading.Thread(target=catching, args=(changing, batch)) for batch in batches[:3]]
  for thread in workers + changes:
    thread.start()
  for thread in changes:
    thread.join()
  stop.set()
  for thread in workers:
    thread.join()
  assert not errors
  storage_totals.compact(db_session)
  assert rows() == 2 and check()[('p', 'alice')]['bytes'] == 24 * 3


def test_fill_repairs(batches):
  from backend.database import db_session
  insert(batches[:2], ['alice', 'bob'])
  assert storage_totals.fill(db_session) == 0
  sql("ALTER TABLE storage_usage DISABLE TRIGGER USER")
  try:
    sql("UPDATE storage_usage SET bytes = 1 WHERE user_name = 'alice'")
    sql("DELETE FROM storage_usage WHERE user_name = 'bob'")
    insert(batches[:1], ['carol'])
  finally:
    sql("ALTER TABLE storage_usage ENABLE TRIGGER USER")
  assert storage_totals.fill(db_session) == 3
  assert set(check()) == {('p', 'alice'), ('p', 'carol')}


def test_the_worker_sums_the_rows(batches, monkeypatch):
  from backend.jobs import worker as worker_module
  monkeypatch.setattr(worker_module, 'COUNTS_EVERY', 0)
  for batch in batches[:3]:
    insert([batch])
  assert rows() == 3
  worker = worker_module.Worker(poll_seconds=0, echo=False)
  worker.housekeeping()
  assert rows() == 1
  insert(batches[3:4])
  worker.housekeeping()
  assert rows() == 1 and check()[('p', 'alice')]['runs'] == 8


def test_refreshing_the_usage(world, storage):  # noqa: F811
  """backend/storage_usage.py: the rows that stay are updated, not deleted and added again"""
  ids = setup_runs(world, storage)
  before, totals = rows(), check()
  assert totals[('proj/a', 'alice')]['runs'] == 4
  refresh()
  assert rows() == before and check() == totals, "a refresh that finds nothing new adds no row"
  # someone else sent them: their row replaces the one of before
  sql("UPDATE outputs SET data = (data::jsonb || jsonb_build_object('user', 'carol'))::json WHERE batch_id = :id AND data->>'user' = 'bob'", id=ids['big'])
  sql("UPDATE outputs SET deleted = true WHERE batch_id = :id", id=ids['saved'])
  refresh()
  after = check()
  assert ('proj/a', 'bob') not in after and after[('proj/a', 'carol')]['runs'] == 1
  assert after[('proj/a', 'alice')]['runs'] == 3 and after[('proj/a', 'alice')]['deleted_runs'] == 2
  sql("DELETE FROM outputs WHERE batch_id = :id", id=ids['elsewhere'])
  refresh()
  assert not [project for project, _ in check() if project == 'proj/b']


def test_the_migration_has_the_same_sql():
  """Until it's merged: from then on, a change to storage_totals.sync_sql() needs a new migration, with its copy here"""
  path = Path(storage_totals.__file__).parent / 'alembic/versions/d5f7b9c1e3a6_storage_totals.py'
  spec = importlib.util.spec_from_file_location('migration', path)
  migration = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(migration)
  assert migration.SYNC_SQL == storage_totals.sync_sql()
