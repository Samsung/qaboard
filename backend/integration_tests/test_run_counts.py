"""
batch_run_counts: whatever changes runs, a batch's counts are those of its runs, for everyone who reads them
(backend/run_counts.py). Each test compares them with a count of the runs.
"""
import importlib.util
import threading
from pathlib import Path

import pytest
from sqlalchemy import text

from backend import run_counts


def sql(statement, session=None, **params):
  from backend.database import db_session
  session = session or db_session
  result = session.execute(text(statement), params)
  rows = result.fetchall() if result.returns_rows else None
  if session is db_session:
    session.commit()
  return rows


COUNTED = text(f"""
  SELECT batch_id, {', '.join(f'count(*) FILTER (WHERE {condition})' for condition in run_counts.COUNTS.values())},
    coalesce(sum(({run_counts.FINGERPRINT})::numeric), 0)
  FROM outputs r WHERE batch_id IS NOT NULL GROUP BY batch_id
""")


# When its runs started, for the Runs page: how many the rows say it of, and the bounds
STARTED = text(f"""
  SELECT r.batch_id, count(*) FILTER (WHERE {run_counts.PLAIN}), {run_counts.FIRST}, {run_counts.LAST}, n.plain, n.first, n.last
  FROM outputs r JOIN (
    SELECT batch_id, sum(plain) AS plain, min(first_started) AS first, max(last_started) AS last FROM batch_run_counts GROUP BY batch_id
  ) n ON n.batch_id = r.batch_id
  GROUP BY r.batch_id, n.plain, n.first, n.last
""")


def check(session=None):
  """The counts are the runs', and they started between the bounds. Returns the counts: {batch_id: {...}}"""
  from backend.database import db_session
  session = session or db_session
  counted = {id: dict(zip(run_counts.COLUMNS, map(int, counts))) for id, *counts in session.execute(COUNTED)}
  ids = [id for id, in session.execute(text("SELECT id FROM batches UNION SELECT batch_id FROM batch_run_counts"))]
  assert run_counts.read(session, ids) == counted
  for batch, plain, first, last, *known in session.execute(STARTED):
    # they may have been wider: e.g. of a run that started again
    assert known[0] == plain and known[1] <= first and known[2] >= last, batch
  if session is db_session:
    session.commit()
  return counted


def rows():
  return sql("SELECT count(*) FROM batch_run_counts")[0][0]


INSERT = """
  INSERT INTO outputs (batch_id, created_date, data, configurations, extra_parameters, is_pending, is_running, is_failed, deleted, metrics)
  VALUES (:batch, now(), '{}', '[]', '{}', :pending, :running, :failed, :deleted, CAST(:metrics AS jsonb)) RETURNING id
"""


def insert(batch, pending=False, running=False, failed=False, deleted=False, metrics='{"loss": 1}', session=None):
  return sql(INSERT, session, batch=batch, pending=pending, running=running, failed=failed, deleted=deleted, metrics=metrics)[0][0]


@pytest.fixture
def batches(app):
  """The ids of 3 batches"""
  sql("INSERT INTO projects (id, data) VALUES ('p', '{}')")
  sql("INSERT INTO ci_commits (hexsha, project_id, authored_datetime, committer_name, data) VALUES ('a', 'p', now(), 'Bob', '{}')")
  return [sql("INSERT INTO batches (ci_commit_id, label, created_date, data) VALUES ((SELECT id FROM ci_commits), :label, now(), '{}') RETURNING id", label=label)[0][0]
          for label in 'abc']


def test_counts_follow_the_runs(batches):
  a, b, c = batches
  assert check() == {}
  run = insert(a, pending=True)
  assert check()[a] == {'runs': 1, 'valid': 0, 'pending': 1, 'running': 0, 'failed': 0, 'missed': 0, 'deleted': 0, 'fingerprint': 0}
  sql("UPDATE outputs SET is_running = true")
  assert check()[a]['running'] == 1
  sql("UPDATE outputs SET is_running = false, is_pending = false")
  done = check()[a]
  assert (done['valid'], done['pending'], done['running']) == (1, 0, 0) and done['fingerprint']
  sql("UPDATE outputs SET missed = '[]'")
  assert check()[a]['missed'] == 1
  # deleted runs aren't aggregated, but their files only are gone: they are counted
  sql("UPDATE outputs SET deleted = true")
  assert check()[a] == {**done, 'missed': 1, 'deleted': 1, 'fingerprint': 0}
  # as they were: so are the aggregates
  sql("UPDATE outputs SET deleted = false, missed = NULL")
  assert check()[a] == done
  sql("UPDATE outputs SET metrics = '{\"loss\": 2}'")
  assert check()[a]['fingerprint'] != done['fingerprint']
  sql("UPDATE outputs SET is_failed = true")
  assert check()[a]['failed'] == 1
  # to another batch, or none
  sql("UPDATE outputs SET batch_id = :b", b=b)
  assert list(check()) == [b]
  sql("UPDATE outputs SET batch_id = NULL")
  assert check() == {}
  sql("UPDATE outputs SET batch_id = :c", c=c)
  sql("DELETE FROM outputs WHERE id = :run", run=run)
  assert check() == {}


def test_every_status_and_statements_on_many_runs(batches):
  """Old clients send NULL statuses"""
  a, b, _ = batches
  for pending in (True, False, None):
    for failed in (True, False, None):
      for deleted in (True, False, None):
        for batch, metrics in ((a, '{"loss": 1}'), (b, '{}')):
          insert(batch, pending=pending, failed=failed, deleted=deleted, metrics=metrics)
  assert check()[a]['runs'] == 27
  before = rows()
  sql("UPDATE outputs SET is_failed = NOT is_failed, metrics = '{\"loss\": 3}'")
  check()
  assert rows() == before + 2, "a row per batch and statement"
  sql("UPDATE outputs SET batch_id = CASE WHEN batch_id = :a THEN :b ELSE :a END WHERE id % 3 = 0", a=a, b=b)
  check()
  sql("DELETE FROM outputs WHERE batch_id = :a", a=a)
  assert list(check()) == [b]


def test_what_we_dont_count_adds_no_row(batches):
  insert(batches[0], pending=True, running=True)
  before = rows()
  sql("UPDATE outputs SET data = '{\"heartbeat\": 1}'")
  sql("UPDATE outputs SET is_pending = is_pending, metrics = metrics")
  sql("UPDATE outputs SET is_failed = true WHERE false")
  assert rows() == before
  check()


def bounds(batch):
  [(plain, first, last)] = sql("SELECT sum(plain), min(first_started)::text, max(last_started)::text FROM batch_run_counts WHERE batch_id = :batch", batch=batch)
  return int(plain), first and first[:10], last and last[:10]


def test_when_runs_started(batches):
  from backend.database import db_session
  a = batches[0]
  run = insert(a, pending=True)
  sql("UPDATE outputs SET created_date = '2026-01-10'")
  insert(a)
  sql("UPDATE outputs SET created_date = '2026-01-12' WHERE id <> :run", run=run)
  check()
  run_counts.compact(db_session)
  first = bounds(a)
  assert first[:2] == (2, '2026-01-10')
  # nothing we count changes, but it started before the others
  before = rows()
  sql("UPDATE outputs SET started_at = '2026-01-05' WHERE id = :run", run=run)
  assert rows() == before + 1 and bounds(a) == (2, '2026-01-05', first[2])
  # it sends results: no row for nothing
  sql("UPDATE outputs SET reported_at = now() WHERE id = :run", run=run)
  assert rows() == before + 1
  # later: the bounds may be wider than what the runs say, never narrower
  sql("UPDATE outputs SET started_at = '2026-01-11' WHERE id = :run", run=run)
  assert bounds(a) == (2, '2026-01-05', first[2])
  check()
  # without any date: it can be anywhere
  sql("UPDATE outputs SET started_at = NULL, created_date = NULL WHERE id = :run", run=run)
  assert bounds(a) == (2, '-infinity', 'infinity')
  # the iterations of qa optimize, and runs that failed and are pending: the counts don't say enough
  sql("UPDATE outputs SET output_type = 'optim_iteration' WHERE id = :run", run=run)
  assert bounds(a)[0] == 1
  sql("UPDATE outputs SET output_type = 'x', is_failed = true WHERE id = :run", run=run)
  assert bounds(a)[0] == 1
  check()


def test_a_server_of_the_previous_version_sums_the_rows(batches):
  """It doesn't know the columns, and loses them: we know that we don't know, until they're filled"""
  a = batches[0]
  insert(a)
  sql("""WITH gone AS (DELETE FROM batch_run_counts RETURNING *)
         INSERT INTO batch_run_counts (batch_id, runs, valid, pending, running, failed, missed, deleted, fingerprint)
         SELECT batch_id, runs, valid, pending, running, failed, missed, deleted, fingerprint FROM gone""")
  assert bounds(a) == (0, None, None)
  insert(a)
  assert bounds(a)[0] == 1
  assert sql("SELECT batch_run_counts_fill(0, 100)") == [(1,)]
  assert bounds(a)[0] == 2
  check()
  assert sql("SELECT batch_run_counts_fill(0, 100)") == [(0,)]


def test_transactions(batches):
  """Runs that end at once don't wait for each other, and each transaction reads the counts of the runs it sees"""
  from backend.database import engine
  from sqlalchemy.orm import Session
  a = batches[0]
  with Session(engine) as one, Session(engine) as two:
    insert(a, session=one)
    two.execute(text("SET LOCAL lock_timeout = '2s'"))
    insert(a, pending=True, session=two)
    assert check(one)[a]['runs'] == check(two)[a]['runs'] == 1
    assert check() == {}
    one.commit()
    assert check(two)[a]['runs'] == 2
    two.rollback()
  assert check()[a]['runs'] == 1


def test_compact_keeps_the_bounds_when_another_worker_has_the_other_rows(batches):
  from backend.database import db_session, engine
  from sqlalchemy.orm import Session
  run = insert(batches[0], pending=True)
  bounds = lambda: sql("SELECT max(last_started) FROM batch_run_counts WHERE batch_id = :id", id=batches[0])[0][0]  # noqa: E731
  with Session(engine) as other:
    sql("SELECT id FROM batch_run_counts WHERE batch_id = :id FOR UPDATE", other, id=batches[0])
    # it starts again: a row that counts nothing
    sql("UPDATE outputs SET started_at = '2100-01-01' WHERE id = :id", id=run)
    assert rows() == 2 and bounds().year == 2100
    run_counts.compact(db_session)
    assert rows() == 2 and bounds().year == 2100
    other.rollback()
  run_counts.compact(db_session)
  assert rows() == 1 and bounds().year == 2100
  check()


def test_compact_while_runs_change(batches):
  from backend.database import db_session, engine
  from sqlalchemy.orm import Session
  a, b, c = batches
  runs = [insert(batch, pending=True) for batch in (a, b, c) for _ in range(5)]
  sql("DELETE FROM outputs WHERE batch_id = :c", c=c)
  expected = check()
  latest = run_counts.compact(db_session)
  # nothing for the batch without runs
  assert rows() == 2 and check() == expected
  # since then: nothing, then only the batch that changed
  assert run_counts.compact(db_session, latest) >= latest
  sql("UPDATE outputs SET is_pending = false WHERE id = :id", id=runs[0])
  assert rows() == 3
  run_counts.compact(db_session, latest)
  assert rows() == 2 and check()[a]['valid'] == 1

  # two workers, and runs that end meanwhile
  stop, errors = threading.Event(), []
  def compacting():
    with Session(engine) as session:
      while not stop.is_set():
        run_counts.compact(session)
  def ending(ids):
    with Session(engine) as session:
      for id in ids:
        for pending in (True, False):
          session.execute(text("UPDATE outputs SET is_pending = :pending WHERE id = :id"), {"id": id, "pending": pending})
          session.commit()
          # runs and counts in the same snapshot
          session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
          check(session)
          session.rollback()
  def catching(function, *args):
    try:
      function(*args)
    except BaseException as e:
      errors.append(e)
  workers = [threading.Thread(target=catching, args=(compacting,)) for _ in range(2)]
  enders = [threading.Thread(target=catching, args=(ending, runs[i:10:3])) for i in range(3)]
  for thread in workers + enders:
    thread.start()
  for thread in enders:
    thread.join()
  stop.set()
  for thread in workers:
    thread.join()
  assert not errors
  run_counts.compact(db_session)
  assert rows() == 2 and check()[a]['valid'] == 5


def test_fill_repairs(batches):
  a, b, _ = batches
  insert(a)
  insert(b)
  expected = check()
  assert sql("SELECT batch_run_counts_fill(0, 100)") == [(0,)]
  sql("ALTER TABLE outputs DISABLE TRIGGER USER")
  try:
    sql("UPDATE outputs SET is_failed = true WHERE batch_id = :a", a=a)
    sql("DELETE FROM outputs WHERE batch_id = :b", b=b)
  finally:
    sql("ALTER TABLE outputs ENABLE TRIGGER USER")
  from backend.database import db_session
  assert run_counts.read(db_session, [a, b]) == expected
  assert sql("SELECT batch_run_counts_fill(0, 100)") == [(2,)]
  assert check()[a]['failed'] == 1


def test_the_worker_sums_the_rows(batches, monkeypatch):
  from backend.jobs import worker as worker_module
  for _ in range(4):
    insert(batches[0])
  worker = worker_module.Worker(poll_seconds=0, echo=False)
  worker.housekeeping()
  assert rows() == 1
  insert(batches[0])
  worker.housekeeping()
  assert rows() == 2, "not each time"
  monkeypatch.setattr(worker_module, 'COUNTS_EVERY', 0)
  worker.housekeeping()
  assert rows() == 1 and check()[batches[0]]['runs'] == 5


def test_the_migration_has_the_same_sql():
  """Until it's merged: from then on, a change to run_counts.functions_sql() needs a new migration, with its copy here"""
  path = Path(run_counts.__file__).parent / 'alembic/versions/4b19e7d2a6c5_when_batches_runs_started.py'
  spec = importlib.util.spec_from_file_location('migration', path)
  migration = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(migration)
  assert migration.FUNCTIONS_SQL == run_counts.functions_sql()
