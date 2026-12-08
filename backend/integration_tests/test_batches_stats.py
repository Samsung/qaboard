"""
batches_stats: the runs' counts and aggregated metrics on the commits list, the batches list and the commit page.
One run's huge value must not take down the other batches' aggregates, computed in the same query.
"""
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
    'loss_median': 2.5, 'loss_average': 4.0, 'loss_sum': 16.0,
    'recall_median': 0.375, 'recall_average': 0.375, 'recall_sum': 1.5,
  }
  assert aggregated['huge'] == {'loss_median': 1e200, 'loss_average': 2e200 / 3, 'loss_sum': 2e200}
  assert aggregated['too big'] == {'loss_median': 0.0, 'loss_average': 0.0, 'loss_sum': 0.0}
  assert aggregated['only huge'] == {}

  # the web app gets them in JSON
  response = client.get('/api/v1/batches', query_string={"project": output_payload()['project'], "metrics": '{"loss": 1}'})
  assert response.status_code == 200, response.get_data(as_text=True)
  by_label = {b['label']: b['aggregated_metrics'] for b in response.get_json()}
  assert by_label['normal'] == {'loss_median': 2.5, 'loss_average': 4.0, 'loss_sum': 16.0}
