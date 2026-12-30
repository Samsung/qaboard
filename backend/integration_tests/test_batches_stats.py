"""
batches_stats: the runs' counts and aggregated metrics on the commits list, the batches list and the commit page.
One run's huge value must not take down the other batches' aggregates, computed in the same query.
"""
import sys

import pytest

from .test_ingest import output_payload


def run(client, batch_label, metrics, rel_input_path):
  response = client.post('/api/v1/output/', json=output_payload(batch_label=batch_label, metrics=metrics, rel_input_path=rel_input_path))
  assert response.status_code == 200, response.get_data(as_text=True)


def stats(metrics):
  from backend.database import db_session
  from backend.models import Batch, batches_stats
  db_session.remove()
  ids = {b.label: b.id for b in Batch.query.all()}
  by_id = batches_stats(db_session, list(ids.values()), metrics)
  return {label: by_id[id]['aggregated_metrics'] for label, id in ids.items()}


def set_metrics(label, marker, metrics_sql):
  """Values qa can't send as JSON (1e400), in jsonb"""
  from sqlalchemy import text
  from backend.database import db_session
  db_session.execute(text(
    f"UPDATE outputs SET metrics = {metrics_sql} "
    "WHERE metrics ->> 'marker' = :marker AND batch_id = (SELECT id FROM batches WHERE label = :label)"
  ), {'label': label, 'marker': marker})
  db_session.commit()


def test_huge_values_dont_hide_other_batches_metrics(client, caplog):
  for index, value in enumerate([1, 2, 3, 10]):
    run(client, 'normal', {"loss": value, "recall": index / 4}, f'inputs/{index}.txt')
  # avg() of floats also sums the squares: they overflowed from about 1e154
  run(client, 'huge', {"loss": 1e200}, 'inputs/a.txt')
  run(client, 'huge', {"loss": 1e200}, 'inputs/b.txt')
  run(client, 'huge', {"loss": 4}, 'inputs/c.txt')
  # values whose sum could overflow floats, or that aren't numbers, are ignored
  run(client, 'too big', {"loss": 9e307}, 'inputs/a.txt')
  run(client, 'too big', {"loss": 9e307}, 'inputs/b.txt')
  run(client, 'too big', {"loss": 0}, 'inputs/c.txt')
  run(client, 'too big', {"loss": "Infinity"}, 'inputs/d.txt')
  run(client, 'too big', {"loss": "NaN"}, 'inputs/e.txt')
  run(client, 'too big', {"loss": 2, "marker": "f"}, 'inputs/f.txt')
  set_metrics('too big', 'f', """'{"loss": 1e400}'::jsonb""")
  run(client, 'only huge', {"loss": 1e305}, 'inputs/a.txt')
  run(client, 'only huge', {"loss": -1e305}, 'inputs/b.txt')

  with caplog.at_level('WARNING'):
    aggregated = stats({"loss": None, "recall": None})
  assert not [r for r in caplog.records if 'Could not aggregate' in r.getMessage()]
  assert aggregated['normal'] == {
    'loss_median': 2.5, 'loss_average': 4.0, 'loss_sum': 16.0, 'loss_geomean': pytest.approx(60 ** 0.25),
    # no geometric mean: a run has 0
    'recall_median': 0.375, 'recall_average': 0.375, 'recall_sum': 1.5,
  }
  assert aggregated['huge'] == {'loss_median': 1e200, 'loss_average': 2e200 / 3, 'loss_sum': 2e200, 'loss_geomean': pytest.approx(4 ** (1 / 3) * 1e200 ** (2 / 3))}
  assert aggregated['too big'] == {'loss_median': 0.0, 'loss_average': 0.0, 'loss_sum': 0.0}
  assert aggregated['only huge'] == {}

  # the web app gets them in JSON
  response = client.get('/api/v1/batches', query_string={"project": output_payload()['project'], "metrics": '{"loss": 1}'})
  assert response.status_code == 200, response.get_data(as_text=True)
  by_label = {b['label']: b['aggregated_metrics'] for b in response.get_json()}
  assert by_label['normal'] == {'loss_median': 2.5, 'loss_average': 4.0, 'loss_sum': 16.0, 'loss_geomean': pytest.approx(60 ** 0.25)}


def test_the_metrics_we_dont_aggregate_are_named(client):
  """At most 20 at once: charts of the others would say that no run has them"""
  import json
  names = [f'm{i:02}' for i in range(23)]
  run(client, 'default', {name: 1.0 for name in names}, 'inputs/a.txt')

  def batches(asked):
    query = {"project": output_payload()['project'], "metrics": json.dumps({name: 0 for name in asked})}
    commits = client.get('/api/v1/commits', query_string=query).get_json()
    [listed] = client.get('/api/v1/batches', query_string=query).get_json()
    commit = client.get(f"/api/v1/commit/{output_payload()['commit_sha']}", query_string=query).get_json()
    return [commits[0]['batches']['default'], listed, commit['batches']['default']]
  for batch in batches(names):
    assert batch['metrics_not_aggregated'] == names[20:]
    assert 'm19_average' in batch['aggregated_metrics'] and 'm20_average' not in batch['aggregated_metrics']
  assert all(batch['metrics_not_aggregated'] == [] for batch in batches(names[:20]))


class FakeRedis:
  """CI's tests share a Redis: this one is the test's"""
  def __init__(self):
    self.values = {}
  def mget(self, keys):
    return [self.values.get(key) for key in keys]
  def pipeline(self, transaction=True):
    return self
  def set(self, key, value, ex=None):
    assert ex
    self.values[key] = value
  def delete(self, *keys):
    for key in keys:
      self.values.pop(key, None)
  def execute(self):
    pass
  def scan_iter(self, match):
    return []


@pytest.fixture
def aggregated_batches(monkeypatch):
  """The batches' ids whose metrics were computed, call by call, rather than read from the cache"""
  # the package exports the class Batch, not the module
  module = sys.modules['backend.models.Batch']
  from backend import hybrid_cache
  monkeypatch.setattr(hybrid_cache, 'redis_client', FakeRedis())
  monkeypatch.setattr(hybrid_cache, 'redis_down_until', [0.0])
  computed, aggregate = [], module._aggregate
  def spy(session, batch_ids, metrics):
    computed.append(sorted(batch_ids))
    return aggregate(session, batch_ids, metrics)
  monkeypatch.setattr(module, '_aggregate', spy)
  return computed


def test_metrics_are_aggregated_again_only_when_runs_change(client, aggregated_batches):
  from sqlalchemy import text
  from backend.database import db_session
  run(client, 'a', {"loss": 1}, 'inputs/a.txt')
  run(client, 'a', {"loss": 3}, 'inputs/b.txt')
  run(client, 'b', {"loss": 10}, 'inputs/a.txt')
  run(client, 'no metrics', {}, 'inputs/a.txt')
  first = stats({"loss": None})
  assert first['a'] == {'loss_median': 2.0, 'loss_average': 2.0, 'loss_sum': 4.0, 'loss_geomean': pytest.approx(3 ** 0.5)} and first['no metrics'] == {}
  ids = {label: id for id, label in db_session.execute(text("SELECT id, label FROM batches"))}
  assert aggregated_batches.pop() == sorted(ids.values())
  assert stats({"loss": None}) == first
  assert not aggregated_batches

  # whatever changes them: the API, with a new run or the same again...
  run(client, 'a', {"loss": 5}, 'inputs/c.txt')
  assert stats({"loss": None})['a']['loss_sum'] == 9.0
  assert aggregated_batches.pop() == [ids['a']]
  run(client, 'a', {"loss": 6}, 'inputs/c.txt')
  assert stats({"loss": None})['a']['loss_sum'] == 10.0
  assert aggregated_batches.pop() == [ids['a']]
  # ... or SQL the backend knows nothing about
  for change, total in [
    ("UPDATE outputs SET metrics = '{\"loss\": 7}' WHERE metrics ->> 'loss' = '6'", 11.0),
    ("UPDATE outputs SET deleted = true WHERE metrics ->> 'loss' = '7'", 4.0),
    ("DELETE FROM outputs WHERE metrics ->> 'loss' = '3'", 1.0),
  ]:
    db_session.execute(text(change))
    db_session.commit()
    assert stats({"loss": None}) == {**first, 'a': {'loss_median': total if total == 1 else {11.0: 3.0, 4.0: 2.0}[total], 'loss_average': total / {11.0: 3, 4.0: 2, 1.0: 1}[total], 'loss_sum': total, 'loss_geomean': pytest.approx({11.0: 21 ** (1 / 3), 4.0: 3 ** 0.5, 1.0: 1}[total])}}
    if total == 4.0:
      assert not aggregated_batches, "its runs are those of the first time: so are the aggregates"
    else:
      assert aggregated_batches.pop() == [ids['a']]
  assert not aggregated_batches

  # other metrics aren't those we know
  assert stats({"recall": None})['b'] == {}
  assert aggregated_batches.pop() == sorted(ids.values())


def test_metrics_without_redis(client, aggregated_batches, monkeypatch):
  import redis
  from backend import hybrid_cache
  class Down:
    def __getattr__(self, name):
      raise redis.ConnectionError("down")
  monkeypatch.setattr(hybrid_cache, 'redis_client', Down())
  run(client, 'a', {"loss": 1}, 'inputs/a.txt')
  for _ in range(2):
    assert stats({"loss": None})['a']['loss_sum'] == 1.0
  assert len(aggregated_batches) == 2


def test_whether_the_annotations_of_the_same_tests_changed(client):
  from backend.database import db_session
  from backend.models import Batch, batches_stats
  def scored(label, inputs, digest, **more):
    for path in inputs:
      used = {'annotations_used': {'version': 1, 'digest': digest * 16, 'count': 1}} if digest else {}
      response = client.post('/api/v1/output/', json={**output_payload(batch_label=label, metrics={'loss': 1}, rel_input_path=path, **more), 'data': used})
      assert response.status_code == 200, response.get_data(as_text=True)
  scored('before', ['a.txt', 'b.txt'], 'c')
  scored('same', ['b.txt', 'a.txt'], 'c')
  scored('after', ['a.txt', 'b.txt'], 'd')
  scored('fewer tests', ['a.txt'], 'c')
  scored('none', ['a.txt'], None)
  db_session.remove()
  ids = {b.label: b.id for b in Batch.query.all()}
  known = batches_stats(db_session, list(ids.values()), with_annotations=True)
  used = {label: known[id]['annotations_used'] for label, id in ids.items()}
  assert used['before'] == used['same'] and used['before']['versions'] == '1'
  assert used['after']['tests'] == used['before']['tests'] and used['after']['digest'] != used['before']['digest']
  assert used['fewer tests']['tests'] != used['before']['tests']
  assert used['none'] is None
  assert 'annotations_used' not in batches_stats(db_session, [ids['before']])[ids['before']]
