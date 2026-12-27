"""POST /api/v1/output from other clients than `qa`: what's missing is a 400 that names it, NaN and infinities are saved as null"""
import json

import pytest

from .test_ingest import output_payload


REQUIRED = ['batch_label', 'configurations', 'database', 'extra_parameters', 'job_type', 'platform', 'user']


@pytest.mark.parametrize('missing', REQUIRED)
def test_what_a_run_needs(client, missing):
  from backend.models import CiCommit, Output
  payload = output_payload()
  del payload[missing]
  response = client.post('/api/v1/output/', json=payload)
  assert response.status_code == 400, response.get_data(as_text=True)
  assert f"`{missing}`" in response.get_json()['error']
  assert CiCommit.query.count() == 0 and Output.query.count() == 0, "nothing is saved"


def test_everything_missing_is_said_at_once(client):
  payload = {key: value for key, value in output_payload().items() if key not in REQUIRED}
  response = client.post('/api/v1/output/', json=payload)
  assert response.status_code == 400
  assert all(f"`{key}`" in response.get_json()['error'] for key in REQUIRED), response.get_json()


@pytest.mark.parametrize('body', ['[]', '"text"', 'null', '1'])
def test_results_are_an_object(client, body):
  response = client.post('/api/v1/output/', data=body, content_type='application/json')
  assert response.status_code == 400, response.get_data(as_text=True)


def test_null_configurations(client):
  response = client.post('/api/v1/output/', json=output_payload(configurations=None))
  assert response.status_code == 400 and '`configurations`' in response.get_json()['error']


def test_older_clients_send_their_configuration_as_text(client):
  """`configuration`, instead of the list `configurations`"""
  payload = output_payload(configuration='base:fast')
  del payload['configurations']
  response = client.post('/api/v1/output/', json=payload)
  assert response.status_code == 200, response.get_data(as_text=True)
  assert response.get_json()['configurations'] == ['base', 'fast']


def test_metrics_that_are_not_finite_are_saved_as_null(client):
  from backend.database import db_session
  from backend.models import Output
  body = json.dumps(output_payload(
    metrics={"loss": float('nan'), "psnr": float('inf'), "low": -float('inf'), "curve": [1.5, float('nan')], "ok": 2.0},
    data={"note": {"score": float('nan')}, "not_finite": {"loss": 12}},
  ))
  assert 'NaN' in body and '-Infinity' in body
  response = client.post('/api/v1/output/', data=body, content_type='application/json')
  assert response.status_code == 200, response.get_data(as_text=True)
  db_session.remove()
  output = Output.query.one()
  assert output.metrics == {"loss": None, "psnr": None, "low": None, "curve": [1.5, None], "ok": 2.0}
  assert output.data['note'] == {"score": None} and output.data['not_finite'] == {"loss": 12}
  assert output.is_failed is False
