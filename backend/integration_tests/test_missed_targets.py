"""
Runs that miss their targets (backend/missed.py): saved when results arrive, counted per batch, and not failed.
"""
from .conftest import new_token, bearer
from .test_ingest import output_payload, PROJECT, SHA

PASSFAIL = {"psnr": {"smaller_is_better": False, "target": 30, "target_passfail": True}}
PSNR = {"metric": "psnr", "value": 28.1, "target": 30, "smaller_is_better": False}


def send(client, metrics, input='inputs/a.txt', **extra):
  response = client.post('/api/v1/output/', json=output_payload(metrics=metrics, rel_input_path=input, **extra))
  assert response.status_code == 200, response.get_data(as_text=True)


def batch_of(client, label='default'):
  return client.get(f'/api/v1/commit/{SHA}', query_string={"project": PROJECT}).get_json()['batches'][label]


def run_of(client, input='inputs/a.txt', label='default'):
  return next(o for o in batch_of(client, label)['outputs'].values() if o['test_input_path'] == input)


def counts(batch):
  return {key: batch[f'{key}_outputs'] for key in ('valid', 'missed', 'failed', 'pending')}


def test_runs_that_miss_their_targets_are_counted_and_not_failed(client):
  send(client, {"psnr": 28.1}, 'inputs/under.txt', metrics_definitions=PASSFAIL)
  send(client, {"psnr": 31}, 'inputs/over.txt', metrics_definitions=PASSFAIL)
  send(client, {"psnr": 35, "missed": "no face found"}, 'inputs/face.txt', metrics_definitions=PASSFAIL)
  send(client, {"psnr": 10, "is_failed": True}, 'inputs/crash.txt', metrics_definitions=PASSFAIL)
  assert run_of(client, 'inputs/under.txt')['missed'] == [PSNR]
  assert run_of(client, 'inputs/over.txt')['missed'] is None
  face = run_of(client, 'inputs/face.txt')
  # the reason isn't a value to compare
  assert face['missed'] == [{"reason": "no face found"}] and 'missed' not in face['metrics'] and face['is_failed'] is False
  # failed runs are failed, whatever they miss
  assert counts(batch_of(client)) == {'valid': 3, 'missed': 2, 'failed': 1, 'pending': 0}
  # the lists' too
  listed = client.get('/api/v1/commits', query_string={"project": PROJECT, "metrics": "{}"}).get_json()
  assert [c['batches']['default']['missed_outputs'] for c in listed] == [2]
  assert [b['missed_outputs'] for b in client.get('/api/v1/batches', query_string={"project": PROJECT}).get_json()] == [2]


def test_a_goal_or_a_metric_named_missed_say_nothing(client):
  send(client, {"psnr": 28.1, "missed": 3}, metrics_definitions={"psnr": {"smaller_is_better": False, "target": 30}})
  run = run_of(client)
  assert run['missed'] is None and run['metrics']['missed'] == 3


def test_targets_of_the_metrics_file(client):
  """available_metrics, sent with the commit's or the batch's results"""
  metrics_file = {"available_metrics": {"psnr": {"label": "PSNR", **PASSFAIL["psnr"]}}}
  send(client, {"psnr": 28.1}, qaboard_metrics=metrics_file)
  assert run_of(client)['missed'] == [PSNR]
  # what the code declares is about the same metric: the rest of the file's definition stays
  send(client, {"psnr": 28.1}, 'inputs/b.txt', qaboard_metrics=metrics_file, metrics_definitions={"psnr": {"target": 20}})
  assert run_of(client, 'inputs/b.txt')['missed'] is None


def test_a_run_done_again_starts_without_a_verdict(client):
  send(client, {"psnr": 28.1, "missed": "too dark"}, metrics_definitions=PASSFAIL)
  send(client, {}, is_pending=True, is_running=True)
  assert run_of(client)['missed'] is None
  assert counts(batch_of(client))['missed'] == 0
  send(client, {"psnr": 33}, metrics_definitions=PASSFAIL)
  assert run_of(client)['missed'] is None


def test_metrics_added_by_scripts(logged_in):
  """They can make a run miss its targets, and don't take back the reasons it gave"""
  alice = logged_in('alice', is_admin=True)
  script = alice.application.test_client()
  headers = bearer(new_token(alice)["token"])
  send(alice, {"loss": 1, "missed": "too dark"})
  run = run_of(alice)
  response = script.patch(f"/api/v1/output/{run['id']}/metrics", json={"metrics": {"psnr": 28.1}, "metrics_definitions": PASSFAIL}, headers=headers)
  assert response.status_code == 200, response.get_json()
  assert response.get_json()['missed'] == [{"reason": "too dark"}, PSNR]
  response = script.patch(f"/api/v1/output/{run['id']}/metrics", json={"metrics": {"psnr": 31}, "overwrite": True}, headers=headers)
  assert response.status_code == 200, response.get_json()
  assert response.get_json()['missed'] == [{"reason": "too dark"}]
