"""
The Runs page's queries (backend/runs_list.py): experiments from batch labels, filters, order and paging.

The SQL runs only against a real PostgreSQL, in temporary tables that hide the real ones, in a transaction that is
rolled back: set QABOARD_TEST_DATABASE_URL (postgresql://user:password@host/db).
"""
import os
import re
import sys
import datetime
from types import SimpleNamespace

import pytest

from backend.mine import Identity
from backend.runs_list import MAX_OLDER, RunsFilter, count_older_sql, experiment_of, experiments_sql, experiment_rows, parse_sort, run_ids_sql, escape_like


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
def postgres():
  url = os.environ.get('QABOARD_TEST_DATABASE_URL')
  if not url:
    pytest.skip("QABOARD_TEST_DATABASE_URL is not set")
  psycopg2 = pytest.importorskip('psycopg2')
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
    """)
    yield cursor
  finally:
    connection.rollback()
    connection.close()


def execute(cursor, sql, params):
  """Runs SQL written for sqlalchemy.text (:name) with psycopg2 (%(name)s)"""
  cursor.execute(re.sub(r'(?<![:\w]):(\w+)', r'%(\1)s', sql.replace('%', '%%')), params)
  return cursor.fetchall()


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
  rows, has_more = experiment_rows(execute(cursor, *experiments_sql(selection(**kwargs))))
  assert not has_more
  return {row['experiment']: row for row in rows}


def ids(cursor, limit=100, offset=0, sort=None, **kwargs):
  return [row[0] for row in execute(cursor, *run_ids_sql(selection(**kwargs), limit, offset, parse_sort(sort)))]


def older(cursor, **kwargs):
  return execute(cursor, *count_older_sql(selection(**kwargs)))[0][0]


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
