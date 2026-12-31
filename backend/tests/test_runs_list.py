"""
The Runs page's queries (backend/runs_list.py): experiments from batch labels, filters, order and paging.

The SQL runs only against a real PostgreSQL, in temporary tables that hide the real ones, in a transaction that is
rolled back: set QABOARD_TEST_DATABASE_URL (postgresql://user:password@host/db).
"""
import os
import re
import sys
import datetime
from random import Random
from types import SimpleNamespace

import pytest

from backend import run_counts, runs_list
from backend.mine import Identity
from backend.runs_list import MAX_OLDER, RunsFilter, count_older, experiment_of, experiments, order_sql, parse_sort, run_ids, escape_like


NOW = datetime.datetime(2026, 11, 17, 12, 0)
WEEK_AGO = NOW - datetime.timedelta(days=7)


def selection(**kwargs):
  return RunsFilter(**{'project': 'kitefin/detector', 'since': WEEK_AGO, **kwargs})


def test_experiments_are_labels_without_the_user():
  assert experiment_of('@alice| backbone/lr-sweep') == 'backbone/lr-sweep'
  assert experiment_of('backbone/lr-sweep') == 'backbone/lr-sweep'
  assert experiment_of('@alice| default') == 'default'
  assert experiment_of(None) == 'default'
  # only the prefix qa and the SDK add
  assert experiment_of('a | b') == 'a | b'


def test_experiment_prefixes_are_escaped():
  assert escape_like('a_b%c\\') == 'a\\_b\\%c\\\\'
  where, params = selection(experiment='/backbone/').batches_where()
  assert params['experiment'] == 'backbone'
  assert params['experiment_prefix'] == 'backbone/%'


def test_scope_needs_an_identity():
  where, _ = selection(scope='mine').batches_where()
  # without identity, nothing is filtered: the endpoint refuses before
  assert not any('user_id' in w for w in where)
  where, params = selection(scope='mine', identity=Identity(user_id=3, user_name='alice')).batches_where()
  assert params['user_id'] == 3 and params['user_name'] == 'alice'
  where, _ = selection(scope='others', identity=Identity(user_id=3)).batches_where()
  assert where[-1].startswith('NOT coalesce(')


@pytest.fixture
def postgres(monkeypatch):
  url = os.environ.get('QABOARD_TEST_DATABASE_URL')
  if not url:
    pytest.skip("QABOARD_TEST_DATABASE_URL is not set")
  psycopg2 = pytest.importorskip('psycopg2')
  # sqlalchemy is a mock here (conftest.py): the queries go straight to psycopg2
  monkeypatch.setattr(runs_list, '_execute', execute)
  connection = psycopg2.connect(url)
  try:
    cursor = connection.cursor()
    # the columns' types are those of the real tables: outputs.data is json, not jsonb like the others
    cursor.execute("""
      CREATE TEMPORARY TABLE ci_commits (id serial PRIMARY KEY, project_id text, hexsha text) ON COMMIT DROP;
      CREATE TEMPORARY TABLE batches (
        id serial PRIMARY KEY, ci_commit_id integer, label text, origin text, user_name text, user_id integer,
        latest_output_datetime timestamp, data jsonb NOT NULL DEFAULT '{}'
      ) ON COMMIT DROP;
      CREATE TEMPORARY TABLE outputs (
        id serial PRIMARY KEY, batch_id integer, output_type text, created_date timestamp, started_at timestamp,
        queued_at timestamp, finished_at timestamp, is_pending boolean, is_running boolean, is_failed boolean, deleted boolean,
        missed jsonb, metrics jsonb NOT NULL DEFAULT '{}', data json NOT NULL DEFAULT '{}'
      ) ON COMMIT DROP;
      CREATE TEMPORARY TABLE projects (id text PRIMARY KEY, data jsonb NOT NULL DEFAULT '{}') ON COMMIT DROP;
      CREATE TEMPORARY TABLE batch_run_counts (
        id bigserial PRIMARY KEY, batch_id integer, runs integer, valid integer, pending integer, running integer, failed integer,
        missed integer, deleted integer, fingerprint numeric, plain integer NOT NULL DEFAULT 0, first_started timestamp, last_started timestamp
      ) ON COMMIT DROP;
    """)
    # the real triggers: they say in batch_run_counts what the queries need
    cursor.execute(re.sub('batch_run_counts_(sync|fill)', r'pg_temp.batch_run_counts_\1', run_counts.sync_sql()))
    yield cursor
  finally:
    connection.rollback()
    connection.close()


def execute(cursor, sql, params):
  """Runs SQL written for sqlalchemy.text (:name) with psycopg2 (%(name)s)"""
  execute_only(cursor, sql, params)
  return Rows(cursor.fetchall() if cursor.description else [])


class Rows(list):
  def fetchone(self):
    return self[0]


class Data:
  def __init__(self, cursor):
    self.cursor = cursor
    self.commits = {}

  def commit(self, hexsha, project='kitefin/detector'):
    if hexsha not in self.commits:
      self.cursor.execute("INSERT INTO ci_commits (project_id, hexsha) VALUES (%s, %s) RETURNING id", (project, hexsha))
      self.commits[hexsha] = self.cursor.fetchone()[0]
    return self.commits[hexsha]

  def batch(self, label, commit='a', origin='local', user_name='alice', user_id=None, latest=NOW, sdk=True, project='kitefin/detector'):
    self.cursor.execute(
      "INSERT INTO batches (ci_commit_id, label, origin, user_name, user_id, latest_output_datetime, data) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
      (self.commit(commit, project), label, origin, user_name, user_id, latest, '{"sdk": true}' if sdk else '{}'),
    )
    return self.cursor.fetchone()[0]

  def run(self, batch_id, started=NOW, status='finished', output_type='', created=None, queued=None):
    self.cursor.execute(
      "INSERT INTO outputs (batch_id, output_type, created_date, started_at, queued_at, is_pending, is_running, is_failed, deleted) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, false) RETURNING id",
      (batch_id, output_type, created or started, started, queued, status in ('running', 'pending'), status in ('running', 'stale'), status == 'failed'),
    )
    return self.cursor.fetchone()[0]


def tree(cursor, **kwargs):
  rows, has_more = experiments(cursor, selection(**kwargs))
  assert not has_more
  return {row['experiment']: row for row in rows}


def ids(cursor, limit=100, offset=0, sort=None, **kwargs):
  return run_ids(cursor, selection(**kwargs), limit, offset, parse_sort(sort))


def older(cursor, **kwargs):
  return count_older(cursor, selection(**kwargs))


def test_experiments_and_runs(postgres):
  data = Data(postgres)
  hour = datetime.timedelta(hours=1)
  # Alice and Bob run the same experiment on two commits: one experiment
  alice_a = data.batch('@alice| backbone/lr-sweep', commit='a', user_id=1, latest=NOW - hour)
  bob_b = data.batch('@bob| backbone/lr-sweep', commit='b', user_name='bob', user_id=2)
  r1 = data.run(alice_a, started=NOW - 3 * hour)
  r2 = data.run(alice_a, started=NOW - 2 * hour, status='failed')
  r3 = data.run(bob_b, started=NOW - 1 * hour, status='running')
  r4 = data.run(bob_b, started=NOW - 4 * hour, status='pending')
  # qa optimize's iterations are not listed
  data.run(bob_b, output_type='optim_iteration')
  # under it, and next to it
  deeper = data.batch('@alice| backbone/lr-sweep/warmup', user_id=1)
  r5 = data.run(deeper, started=NOW - 5 * hour)
  sibling = data.batch('@alice| backbone-v2', user_id=1)
  r6 = data.run(sibling, started=NOW - 6 * hour)
  # LIKE's wildcards in names are not wildcards
  underscore = data.batch('backbone_x', origin='ci', user_name=None, sdk=False)
  r7 = data.run(underscore, started=NOW - 7 * hour)
  # too old, and another project
  old = data.batch('@alice| backbone/lr-sweep', commit='c', latest=NOW - datetime.timedelta(days=30))
  data.run(old, started=NOW - datetime.timedelta(days=30))
  other = data.batch('@alice| backbone/lr-sweep', commit='z', project='other/project')
  data.run(other)

  experiments = tree(postgres)
  assert set(experiments) == {'backbone/lr-sweep', 'backbone/lr-sweep/warmup', 'backbone-v2', 'backbone_x'}
  sweep = experiments['backbone/lr-sweep']
  assert (sweep['batches'], sweep['runs'], sweep['running'], sweep['pending'], sweep['failed']) == (2, 4, 1, 1, 1)
  assert sweep['users'] == ['alice', 'bob'] and sweep['from_code'] is True
  assert sweep['latest'] == f"{NOW.isoformat()}Z"
  assert experiments['backbone_x']['from_code'] is False

  # running first, then the latest
  assert ids(postgres) == [r3, r2, r1, r4, r5, r6, r7]
  assert ids(postgres, experiment='backbone/lr-sweep') == [r3, r2, r1, r4, r5]
  # a node has what is under it, not its siblings with the same start
  assert ids(postgres, experiment='backbone') == [r3, r2, r1, r4, r5]
  assert ids(postgres, experiment='backbone_x') == [r7]
  assert ids(postgres, limit=2, offset=1) == [r2, r1]

  # whose
  alice = Identity(user_id=1, user_name='alice')
  assert ids(postgres, scope='mine', identity=alice) == [r2, r1, r5, r6]
  assert ids(postgres, scope='others', identity=alice) == [r3, r4, r7]
  assert ids(postgres, user='bob') == [r3, r4]
  assert set(tree(postgres, scope='mine', identity=alice)) == {'backbone/lr-sweep', 'backbone/lr-sweep/warmup', 'backbone-v2'}
  # unverified runs are mine by user name
  assert ids(postgres, scope='mine', identity=Identity(user_name='bob')) == []
  # where from
  assert ids(postgres, origins=['webapp', 'local']) == [r3, r2, r1, r4, r5, r6]
  assert ids(postgres, from_code=True) == [r3, r2, r1, r4, r5, r6]
  # statuses
  assert ids(postgres, statuses=['running']) == [r3]
  assert ids(postgres, statuses=['running', 'failed']) == [r3, r2]
  assert ids(postgres, statuses=['finished']) == [r1, r5, r6, r7]
  assert ids(postgres, statuses=['pending']) == [r4]
  # runs that miss their targets worked. r2 failed: only failed
  postgres.execute("""UPDATE outputs SET missed='[{"reason": "too dark"}]' WHERE id IN (%s, %s, %s)""", (r1, r2, r4))
  assert ids(postgres, statuses=['missed']) == [r1]
  assert ids(postgres, statuses=['failed', 'missed']) == [r2, r1]
  assert ids(postgres, statuses=['finished']) == [r1, r5, r6, r7]
  assert {name: (row['failed'], row['missed']) for name, row in tree(postgres).items() if row['failed'] or row['missed']} == {'backbone/lr-sweep': (1, 1)}
  # the window
  assert ids(postgres, since=NOW - datetime.timedelta(hours=2, minutes=30)) == [r3, r2]


def test_old_runs_done_again_and_stale_flags(postgres):
  data = Data(postgres)
  batch = data.batch('@alice| sweep')
  # a run from last month, queued again an hour ago: in the window while it waits
  redo = data.run(batch, started=None, status='pending', created=NOW - datetime.timedelta(days=30), queued=NOW - datetime.timedelta(hours=1))
  # a run that ended, from a client that left is_running set: finished, not running
  stale = data.run(batch, started=NOW - datetime.timedelta(hours=2), status='stale')
  assert ids(postgres) == [redo, stale]
  assert ids(postgres, statuses=['running']) == []
  assert ids(postgres, statuses=['finished']) == [stale]
  assert ids(postgres, statuses=['pending']) == [redo]
  assert tree(postgres)['sweep']['running'] == 0


def test_runs_that_run_are_listed_whenever_they_started(postgres):
  data = Data(postgres)
  long_ago = NOW - datetime.timedelta(days=60)
  batch = data.batch('@alice| long', latest=long_ago)
  training = data.run(batch, started=long_ago, status='running')
  ended = data.run(batch, started=long_ago)
  # one that waits since then never started: its batch isn't recent either
  data.run(data.batch('@alice| stuck', latest=long_ago), started=None, created=long_ago, status='pending')
  assert ids(postgres) == [training]
  assert {name: row['runs'] for name, row in tree(postgres).items()} == {'long': 1}
  # what the window leaves out, to say so
  assert older(postgres) == 2 and older(postgres, experiment='long') == 1
  assert older(postgres, statuses=['failed']) == 0 and older(postgres, user='bob') == 0
  assert ids(postgres, since=long_ago) != [training] and ended in ids(postgres, since=long_ago)


def test_exact_dates(postgres):
  data = Data(postgres)
  day = lambda n: NOW - datetime.timedelta(days=n)
  batch = data.batch('@alice| sweep')
  runs = {n: data.run(batch, started=day(n), status='failed' if n == 3 else 'finished') for n in (1, 3, 5, 20)}
  # it runs now, but didn't start then
  data.run(batch, started=day(30), status='running')
  dates = dict(since=day(6), until=day(2), exact=True)
  assert ids(postgres, **dates) == [runs[3], runs[5]]
  assert tree(postgres, **dates)['sweep']['runs'] == 2
  # what is older, not what is later
  assert older(postgres, **dates) == 2
  # a run logged offline then, that the server got today
  late = data.run(data.batch('@alice| offline'), started=day(4), created=NOW)
  assert late in ids(postgres, **dates)


def test_the_tree_counts_the_statuses_shown(postgres):
  data = Data(postgres)
  data.run(data.batch('@alice| good'))
  bad = data.batch('@alice| bad')
  data.run(bad, status='failed')
  data.run(bad)
  assert {name: row['runs'] for name, row in tree(postgres, statuses=['failed']).items()} == {'bad': 1}


def test_an_experiment_without_runs_is_not_listed(postgres):
  data = Data(postgres)
  data.batch('@alice| deleted')
  data.run(data.batch('@alice| only/old', latest=NOW), started=NOW - datetime.timedelta(days=30))
  data.run(data.batch('@alice| kept'))
  assert set(tree(postgres)) == {'kept'}


def test_slashes_of_experiments_are_normalized(postgres):
  assert experiment_of('@alice| a//b/') == 'a/b'
  data = Data(postgres)
  runs = [data.run(data.batch(label), started=NOW - datetime.timedelta(hours=i)) for i, label in enumerate(['@alice| a//b', 'a/b', '/a/b/', 'a///b//c'])]
  assert {name: row['runs'] for name, row in tree(postgres).items()} == {'a/b': 3, 'a/b/c': 1}
  assert ids(postgres, experiment='a/b') == runs == ids(postgres, experiment='a//b/')


def test_sorted_by_a_metric_over_every_run(postgres):
  data = Data(postgres)
  batch = data.batch('@alice| sweep')
  def run(hours, metrics, status='finished', data_='{}'):
    id = data.run(batch, started=NOW - datetime.timedelta(hours=hours), status=status)
    postgres.execute("UPDATE outputs SET metrics = %s, data = %s, finished_at = started_at + %s * interval '1 minute' WHERE id = %s", (metrics, data_, hours, id))
    return id
  # the best is the oldest
  live = run(1, '{"val/loss": 0.5}', status='running')
  none = run(2, '{}')
  # not a number: texts, and numbers too large for a float don't break the page
  text = run(3, '{"val/loss": "0.1"}')
  huge = run(4, '{"val/loss": 1e400}')
  # its last value was NaN: the finite one before isn't its result
  diverged = run(5, '{"val/loss": 0.0001}', data_='{"not_finite": {"val/loss": 120}}')
  best = run(6, '{"val/loss": 0.01}')
  assert ids(postgres, sort='metrics.val/loss') == [best, live, huge, none, text, diverged]
  assert ids(postgres, sort='-metrics.val/loss') == [huge, live, best, none, text, diverged]
  assert ids(postgres, sort='metrics.val/loss', limit=1) == [best]
  # equal: the latest first
  assert ids(postgres, sort='metrics.unknown') == [live, none, text, huge, diverged, best]
  assert ids(postgres, sort='started') == [best, diverged, huge, text, none, live]
  assert ids(postgres, sort='-duration')[:2] == [best, diverged]
  # a metric's name is data
  assert len(ids(postgres, sort="metrics.x' OR 1=1 --")) == 6


def plainly(cursor, sort=None, **kwargs):
  """The runs of a selection, read one by one: (id, label, batch, status)"""
  wanted = selection(**kwargs)
  where, params = wanted.batches_where()
  order, order_params = order_sql(parse_sort(sort))
  return execute(cursor, f"""
    SELECT o.id, b.label, b.id, CASE WHEN o.is_pending THEN (CASE WHEN o.is_running THEN 'running' ELSE 'pending' END) WHEN o.is_failed THEN 'failed' WHEN o.missed IS NOT NULL THEN 'missed' END
    FROM outputs o JOIN batches b ON b.id = o.batch_id JOIN ci_commits c ON c.id = b.ci_commit_id
    WHERE {' AND '.join(where)} AND {wanted.runs_where()} ORDER BY {order}""", {**params, **order_params})


SELECTIONS: list[dict] = [
  {}, {'since': NOW - datetime.timedelta(days=2)}, {'since': NOW - datetime.timedelta(days=60)},
  {'since': NOW - datetime.timedelta(days=9), 'until': NOW - datetime.timedelta(days=4), 'exact': True}, {'since': NOW - datetime.timedelta(days=5), 'exact': True},
  *({'statuses': statuses} for statuses in (['running'], ['pending'], ['failed'], ['finished'], ['missed'], ['running', 'failed'], ['finished', 'missed'], ['pending', 'missed'])),
  {'statuses': ['failed'], 'since': NOW - datetime.timedelta(days=9), 'until': NOW - datetime.timedelta(days=4), 'exact': True},
  {'user': 'bob'}, {'origins': ['local']}, {'experiment': 'b'},
]


@pytest.mark.parametrize('seed', range(3))
def test_the_counts_of_batches_change_no_answer(postgres, monkeypatch, seed):
  """batch_run_counts saves reading most runs: we get what reading them all gives, whatever happened to the runs"""
  random = Random(seed)
  data = Data(postgres)
  start = lambda width: NOW - datetime.timedelta(days=random.choice((0, 3, 6.9, 20)) + random.random() * width)  # noqa: E731
  json = lambda **metrics: '{%s}' % ', '.join(f'"{key}": {value}' for key, value in metrics.items() if value is not None)  # noqa: E731
  for i in range(30):
    batch = data.batch(random.choice(('a', '@bob| a', 'b', 'b/c', '@alice| b//c')), commit=f'{i}', origin=random.choice(('ci', 'local')), user_name=random.choice(('alice', 'bob', None)),
                       latest=NOW - datetime.timedelta(days=random.choice((0, 0, 5, 30))))
    # most batches have usual runs only, within an hour
    odd, day = random.random() < 0.4, start(0)
    for _ in range(random.randrange(12)):
      date = start(8) if odd else day - datetime.timedelta(minutes=random.randrange(60))
      run = data.run(batch, started=date, status=random.choice(('finished', 'finished', 'failed', 'running', 'pending')), output_type='optim_iteration' if odd and random.random() < 0.2 else '')
      postgres.execute("UPDATE outputs SET metrics = %s, data = %s, finished_at = started_at + %s * interval '1 minute', missed = %s WHERE id = %s", (
        json(loss=random.choice((None, 1, 2, 3.5, '"text"', 'null'))), json(not_finite=random.choice((None, None, '{"loss": 3}'))), random.choice((None, 1, 5)), random.choice((None, '[]')), run))
      if odd and random.random() < 0.5:
        # flags of old clients, runs done again, without dates, deleted, in another batch
        postgres.execute(f"UPDATE outputs SET {random.choice(('is_pending = NULL', 'is_failed = NULL', 'is_running = NULL', 'is_failed = true', 'started_at = NULL', 'started_at = NULL, created_date = NULL', 'batch_id = batch_id - 1'))} WHERE id = %s", (run,))
        postgres.execute(random.choice(("UPDATE outputs SET started_at = %s WHERE id = %s", "UPDATE outputs SET queued_at = %s WHERE id = %s")), (start(3), run))
      if odd and random.random() < 0.1:
        postgres.execute("DELETE FROM outputs WHERE id = %s", (run,))
    if random.random() < 0.2:
      # from before we knew when runs started, or summed by a server of the previous version
      postgres.execute("UPDATE batch_run_counts SET plain = 0, first_started = NULL, last_started = NULL WHERE batch_id = %s", (batch,))
  sorts = (None, 'started', '-started', 'metrics.loss', '-metrics.loss', 'metrics.unknown', '-duration', 'duration')
  # as if there were many runs, then with more that diverged than we expect
  for many, spare in ((20_000, 100), (0, 100), (0, 0)):
    monkeypatch.setattr(runs_list, 'MANY_RUNS', many)
    monkeypatch.setattr(runs_list, 'SPARE', spare)
    for kwargs in SELECTIONS if many else [{}, *random.sample(SELECTIONS, 3)]:
      for sort in sorts if many == 0 or not kwargs else (None, 'started', '-started'):
        expected = [row[0] for row in plainly(postgres, sort, **kwargs)]
        for limit, offset in ((1000, 0), (1, 0), (7, 3), (20, 30)):
          assert ids(postgres, limit, offset, sort, **kwargs) == expected[offset:offset + limit], (kwargs, sort, limit, offset)
  for kwargs in SELECTIONS:
    runs = plainly(postgres, **kwargs)
    counts = lambda name: {status: sum(experiment_of(label) == name and s == status for _, label, _, s in runs) for status in ('running', 'pending', 'failed', 'missed')}  # noqa: E731, B023
    assert {name: {'runs': row['runs'], 'batches': row['batches'], **{status: row[status] for status in ('running', 'pending', 'failed', 'missed')}} for name, row in tree(postgres, **kwargs).items()} == {
      name: {'runs': sum(experiment_of(label) == name for _, label, _, _ in runs), 'batches': len({batch for _, label, batch, _ in runs if experiment_of(label) == name}), **counts(name)}
      for name in {experiment_of(label) for _, label, _, _ in runs}}
    # what is older: all there is before the window, but what runs now
    before = plainly(postgres, **{**kwargs, 'since': datetime.datetime(1970, 1, 1), 'until': selection(**kwargs).since, 'exact': True})
    assert older(postgres, **kwargs) == sum(kwargs.get('exact', False) or status != 'running' for *_, status in before), kwargs


def test_only_the_batches_of_the_page_are_read(postgres):
  """A project has thousands of batches in the window: we read the runs of the few with the latest ones"""
  data = Data(postgres)
  for hours in range(40):
    batch = data.batch('default', commit=f'{hours}', origin='ci')
    for minutes in range(5):
      data.run(batch, started=NOW - datetime.timedelta(hours=hours, minutes=minutes), status='failed' if hours == 30 else 'finished')
  def read(limit, offset=0, sort=None, **kwargs):
    sql, params = runs_list.run_ids_by_date_sql(selection(**kwargs), limit, offset, parse_sort(sort))
    plan = '\n'.join(row[0] for row in execute(postgres, f"EXPLAIN (ANALYZE, TIMING OFF) {sql}", params))
    assert 'on outputs o ' in plan
    return sum(round(float(rows) * int(loops)) for rows, loops in re.findall(r'on outputs o .*rows=([\d.]+) loops=(\d+)', plan))
  postgres.execute("SET LOCAL enable_hashjoin = off; SET LOCAL enable_mergejoin = off; SET LOCAL enable_seqscan = off; CREATE INDEX ON outputs (batch_id)")
  assert read(10) == 10 and read(11) == 15 and read(5, 20) == 25
  assert read(5, sort='started') == 5 and read(5, sort='-started') == 5
  assert read(10, statuses=['failed']) == 5 and read(10, statuses=['missed']) == 0


@pytest.mark.parametrize('sort', ['user', 'metrics.', '-', 'o.id', 'started; DROP TABLE outputs'])
def test_unknown_sorts_are_refused(sort):
  with pytest.raises(ValueError, match="Can't sort by"):
    parse_sort(sort)


def test_runs_from_code_are_marked_once(postgres, monkeypatch):
  from backend.runs_list import mark_runs_from_code
  data = Data(postgres)
  batch = data.batch('@alice| sweep', sdk=False)
  postgres.execute("INSERT INTO projects (id, data) VALUES ('kitefin/detector', '{\"qatools_config\": {}}')")

  class Session:
    def execute(self, statement, params):
      sql = str(getattr(statement, 'text', statement))
      execute_only(postgres, sql, params)
      return SimpleNamespace(rowcount=postgres.rowcount)
    def commit(self):
      commits.append('commit')
  # the session reads its objects again only when we changed them behind its back
  commits = []
  monkeypatch.setattr(sys.modules['backend.database'], 'end_transaction', lambda session: commits.append('end_transaction'))
  for _ in range(2):
    mark_runs_from_code(Session(), batch, 'kitefin/detector')
  assert commits == ['commit', 'end_transaction']
  postgres.execute("SELECT data FROM batches WHERE id = %s", (batch,))
  assert postgres.fetchone()[0] == {'sdk': True}
  postgres.execute("SELECT data FROM projects WHERE id = 'kitefin/detector'")
  assert postgres.fetchone()[0] == {'qatools_config': {}, 'has_runs_from_code': True}


def execute_only(cursor, sql, params):
  cursor.execute(re.sub(r'(?<![:\w]):(\w+)', r'%(\1)s', sql.replace('%', '%%')), params)


# The endpoints, without a database: what they accept, and the filter's paging
@pytest.fixture
def runs_api(dummy_app, monkeypatch):
  import backend.api.runs as api
  monkeypatch.setattr(api, 'is_authorized_user', lambda user, project: True)
  return api


def call(dummy_app, handler, url, user=None):
  import json
  from types import SimpleNamespace
  from flask import g
  with dummy_app.test_request_context(url):
    g.actor = SimpleNamespace(user=user)
    response = handler()
    if isinstance(response, tuple):
      response, status = response
    else:
      status = response.status_code
    return status, json.loads(response.get_data(as_text=True)), response.headers


@pytest.mark.parametrize('query, error', [
  ('', 'Which project?'),
  ('project=p&scope=team', 'Unknown scope'),
  ('project=p&status=done', 'Unknown status'),
  ('project=p&origin=laptop', 'Unknown origin'),
  ('project=p&since_days=0', 'since_days'),
  ('project=p&from=yesterday', "isn't a date"),
  ('project=p&to=2026-13-01', "isn't a date"),
  ('project=p&origin=local&from=2026-12-05&to=2026-12-01', '`to` is before `from`'),
])
def test_bad_selections_are_refused(runs_api, dummy_app, query, error):
  status, body, _ = call(dummy_app, runs_api.get_runs, f'/api/v1/runs?{query}')
  assert status == 400 and error in body['error']


def test_your_runs_need_to_sign_in(runs_api, dummy_app):
  status, body, _ = call(dummy_app, runs_api.get_experiments, '/api/v1/experiments?project=p&scope=mine')
  assert status == 401 and body['reason'] == 'sign_in_required'


def fake_runs(n):
  return [{
    'id': i, 'test_input_path': f'train/{i}', 'platform': 'linux', 'configurations': [{'lr': i}], 'extra_parameters': {},
    'data': {}, 'batch': {'experiment': 'sweep', 'user_name': 'alice'}, 'commit': {'id': 'abc', 'branch': 'main'},
  } for i in range(n)]


@pytest.fixture
def fake_db(runs_api, monkeypatch):
  """The endpoint's queries, on a list of runs. Returns the reads: (limit, offset) of run_ids, and the ids loaded."""
  reads = {'run_ids': [], 'loaded': 0}
  def setup(n):
    everything = fake_runs(n)
    def run_ids(session, selection, limit, offset, sort=None):
      reads['run_ids'].append((limit, offset))
      return [r['id'] for r in everything[offset:offset + limit]]
    def load(ids):
      reads['loaded'] += len(ids)
      return [everything[i] for i in ids]
    monkeypatch.setattr(runs_api, 'run_ids', run_ids)
    monkeypatch.setattr(runs_api, '_load', load)
    monkeypatch.setattr(runs_api, 'count_older', lambda session, selection: 0)
    monkeypatch.setattr(runs_api, '_bounded', lambda: None)
    return reads
  return setup


def test_text_filter_reads_until_the_page_is_full(runs_api, dummy_app, fake_db):
  reads = fake_db(1200)
  # train/1: 1, 10-19, 100-199, 1000-1199
  status, body, headers = call(dummy_app, runs_api.get_runs, '/api/v1/runs?project=p&q=train/1&limit=5')
  assert status == 200
  assert [r['id'] for r in body] == [1, 10, 11, 12, 13]
  assert headers['X-Has-More'] == 'true' and 'X-Scanned' not in headers
  # one query for the candidates, and only the first chunk read
  assert reads['run_ids'] == [(runs_api.MAX_SCANNED + 1, 0)] and reads['loaded'] == runs_api.SCAN_CHUNK
  # the experiment and who ran it match too
  status, body, headers = call(dummy_app, runs_api.get_runs, '/api/v1/runs?project=p&q=alice&limit=2&offset=1199')
  assert [r['id'] for r in body] == [1199] and headers['X-Has-More'] == 'false'


def test_text_filter_says_when_it_did_not_see_every_run(runs_api, dummy_app, fake_db, monkeypatch):
  monkeypatch.setattr(runs_api, 'MAX_SCANNED', 1000)
  fake_db(3000)
  status, body, headers = call(dummy_app, runs_api.get_runs, '/api/v1/runs?project=p&q=nothing-matches')
  # no "more": asking again would read the same runs
  assert body == [] and headers['X-Scanned'] == '1000' and headers['X-Has-More'] == 'false'


@pytest.mark.parametrize('query, error', [
  ('offset=100001', 'offset must be between'),
  ('since_days=365', 'at most 90 days'),
  ('since_days=365&origin=ci,local', 'at most 90 days'),
  ('from=2020-01-01&to=2020-01-02', 'at most 90 days'),
])
def test_wide_selections_are_refused(runs_api, dummy_app, query, error):
  status, body, _ = call(dummy_app, runs_api.get_runs, f'/api/v1/runs?project=p&{query}')
  assert status == 400 and error in body['error']


def test_dates_are_days_or_times_in_any_zone(runs_api, dummy_app):
  def window(query):
    with dummy_app.test_request_context(f'/api/v1/runs?project=p&origin=local&{query}'):
      selection = runs_api.runs_filter()
      return selection.since, selection.until, selection.exact
  day = datetime.datetime
  # the last day is included
  assert window('from=2026-12-01&to=2026-12-05') == (day(2026, 12, 1), day(2026, 12, 6), True)
  assert window('from=2026-12-01T00:00:00%2B02:00') == (day(2026, 11, 30, 22), None, True)
  # without a start, the days before the end
  assert window('to=2026-12-05T10:00:00Z&since_days=2') == (day(2026, 12, 3, 10), day(2026, 12, 5, 10), True)
  assert window('since_days=2')[1:] == (None, False)


def test_long_windows_without_the_ci(runs_api, dummy_app, fake_db):
  fake_db(3)
  status, body, _ = call(dummy_app, runs_api.get_runs, '/api/v1/runs?project=p&since_days=3650&origin=webapp,local')
  assert status == 200 and len(body) == 3


def test_slow_selections_say_what_to_do(runs_api, dummy_app, monkeypatch):
  def slow(*args, **kwargs):
    raise RuntimeError('canceling statement due to statement timeout')
  monkeypatch.setattr(runs_api, '_bounded', lambda: None)
  monkeypatch.setattr(runs_api, 'experiments', slow)
  status, body, _ = call(dummy_app, runs_api.get_experiments, '/api/v1/experiments?project=p')
  assert status == 503 and body['reason'] == 'too_long'


def test_what_the_window_leaves_out_is_said_once(runs_api, dummy_app, fake_db, monkeypatch):
  fake_db(3)
  monkeypatch.setattr(runs_api, 'count_older', lambda session, selection: 12)
  _, _, headers = call(dummy_app, runs_api.get_runs, '/api/v1/runs?project=p&origin=webapp,local')
  assert headers['X-Older'] == '12' and 'X-Older' in headers['Access-Control-Expose-Headers']
  # not on the next pages, nor with the CI's runs: a project always has older ones
  for query in ('origin=webapp,local&offset=1', 'origin=', 'origin=ci,local'):
    _, _, headers = call(dummy_app, runs_api.get_runs, f'/api/v1/runs?project=p&{query}')
    assert 'X-Older' not in headers


def test_filters_name_what_they_look_at(runs_api):
  matches = runs_api.match_query
  text = runs_api.searched_text(fake_runs(1)[0])
  for q in ('user:alice', 'user=alice', 'branch:main', 'experiment:sweep', 'alice', 'main', 'commit:abc'):
    assert matches(q)(text), q
  for q in ('user:bob', 'branch:alice', '-user:alice'):
    assert not matches(q)(text), q
