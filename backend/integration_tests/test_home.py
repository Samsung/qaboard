"""
What the home page needs (webapp/src/home/): my running and failed batches, my recent ones with their project's default
metric, teammates' batches in my projects (?projects=, ?scope=others), and my projects (my_latest_activity)
"""
import datetime

import pytest

from backend import clock

from .test_ingest import output_payload, PROJECT


OTHER = 'other/repo'


def run(client, **extra):
  response = client.post('/api/v1/output/', json=output_payload(**extra))
  assert response.status_code == 200, response.get_data(as_text=True)


def labels(client, **params):
  response = client.get('/api/v1/batches', query_string=params)
  assert response.status_code == 200, response.get_data(as_text=True)
  return sorted((b['project'], b['label']) for b in response.get_json())


def test_batches_of_a_person(client):
  """?person=: who wrote the commit, or who started the batch, by a part of their name"""
  run(client, commit_sha='a' * 40, commit_committer_name='Ada Lovelace', batch_label='nightly', user='qaboard', job_type='ci')
  run(client, commit_sha='b' * 40, commit_committer_name='Bob_1', batch_label='@adal| sweep', user='adal')
  run(client, commit_sha='b' * 40, commit_committer_name='Bob_1', batch_label='@bob| try', user='bob')
  assert labels(client, project=PROJECT, person='LOVELACE') == [(PROJECT, 'nightly')]
  assert labels(client, project=PROJECT, person=' ada ') == [(PROJECT, '@adal| sweep'), (PROJECT, 'nightly')]
  assert labels(client, project=PROJECT, person='ada', origin='webapp,local') == [(PROJECT, '@adal| sweep')]
  # % and _ are text
  assert labels(client, project=PROJECT, person='b_1') == [(PROJECT, '@adal| sweep'), (PROJECT, '@bob| try')]
  assert labels(client, project=PROJECT, person='a_a') == labels(client, project=PROJECT, person='%') == []
  assert labels(client, project=PROJECT, person='') == labels(client, project=PROJECT)
  # the deleted ones too
  assert labels(client, project=PROJECT, person='ada', with_deleted='true') == labels(client, project=PROJECT, person='ada')


def set_batch(label, **fields):
  from backend.database import db_session
  from backend.models import Batch
  db_session.remove()
  batch = Batch.query.filter(Batch.label == label).one()
  for key, value in fields.items():
    setattr(batch, key, value)
  db_session.commit()


def test_others_batches_in_my_projects(logged_in, client, monkeypatch):
  monkeypatch.setenv('QABOARD_ADMINS', 'root')
  root, alice = logged_in('root'), logged_in('alice')
  run(client, batch_label='@alice| try', user='alice')
  run(client, batch_label='@bob| try', user='bob')
  run(client, batch_label='nightly', user='qaboard', job_type='ci', run_context={"origin": "ci"})
  run(client, project=OTHER, batch_label='@bob| other', user='bob')
  run(client, project='secret/repo', batch_label='@bob| secret', user='bob')
  assert root.post('/api/v1/project/access/visibility', json={"project": 'secret/repo', "visibility": "private"}).status_code == 200

  projects = f'{PROJECT},{OTHER},secret/repo'
  assert labels(alice, projects=projects, scope='others', origin='webapp,local') == [(PROJECT, '@bob| try'), (OTHER, '@bob| other')]
  assert labels(alice, projects=projects) == [(PROJECT, '@alice| try'), (PROJECT, '@bob| try'), (PROJECT, 'nightly'), (OTHER, '@bob| other')]
  # only projects alice can't read
  assert labels(alice, projects='secret/repo') == []
  # the CI's batches have no user: they're not mine either
  assert (PROJECT, 'nightly') in labels(alice, projects=PROJECT, scope='others')

  assert client.get('/api/v1/batches', query_string={"projects": PROJECT, "scope": "others"}).status_code == 401
  assert alice.get('/api/v1/batches', query_string={"projects": PROJECT, "project": PROJECT}).status_code == 400
  # across all projects: only mine
  assert alice.get('/api/v1/batches', query_string={"scope": "others"}).status_code == 400
  # anonymous visitors (a public instance): public projects only
  assert labels(client, projects=projects, origin='webapp,local') == [(PROJECT, '@alice| try'), (PROJECT, '@bob| try'), (OTHER, '@bob| other')]


def test_status_filters_are_recent(logged_in, client):
  """Filters on runs only look at the batches of the last 30 days by default, at most 90"""
  alice = logged_in('alice')
  run(client, batch_label='old', user='alice', is_failed=True)
  set_batch('old', latest_output_datetime=clock.utcnow() - datetime.timedelta(days=40))
  assert labels(alice, scope='mine', status='failed') == []
  assert labels(alice, scope='mine', status='failed', since_days=60) == [(PROJECT, 'old')]
  set_batch('old', latest_output_datetime=clock.utcnow() - datetime.timedelta(days=100))
  assert labels(alice, scope='mine', status='failed', since_days=365) == []


def test_my_running_and_failed_batches(logged_in, client):
  alice = logged_in('alice')
  run(client, batch_label='running', user='alice', is_pending=True)
  run(client, batch_label='failed', user='alice', is_failed=True)
  run(client, batch_label='failed long ago', user='alice', is_failed=True)
  run(client, batch_label='ok', user='alice')
  set_batch('failed long ago', latest_output_datetime=clock.utcnow() - datetime.timedelta(days=10))

  assert labels(alice, scope='mine', status='pending') == [(PROJECT, 'running')]
  assert labels(alice, scope='mine', status='failed') == [(PROJECT, 'failed'), (PROJECT, 'failed long ago')]
  assert labels(alice, scope='mine', status='failed', since_days=7) == [(PROJECT, 'failed')]
  assert alice.get('/api/v1/batches', query_string={"scope": "mine", "status": "nope"}).status_code == 400


def test_each_projects_default_metric(logged_in, client):
  from backend.database import db_session
  from backend.models import Project
  alice = logged_in('alice')
  run(client, batch_label='a', user='alice', metrics={"loss": 2.0, "psnr": 30})
  run(client, project=OTHER, batch_label='b', user='alice', metrics={"loss": 2.0, "psnr": 30})
  run(client, project='third/repo', batch_label='c', user='alice')
  db_session.remove()
  for project_id, metric in [(PROJECT, 'loss'), (OTHER, 'psnr')]:
    project = db_session.get(Project, project_id)
    project.data = {**project.data, 'qatools_metrics': {'default_metric': metric, 'available_metrics': {'psnr': {'label': 'PSNR', 'suffix': 'dB'}}}}
  db_session.commit()

  batches = alice.get('/api/v1/batches', query_string={"scope": "mine", "metrics": "default"}).get_json()
  metrics = {b['label']: (b['default_metric'], b['default_metric_info'], b['aggregated_metrics'], b['valid_outputs']) for b in batches}
  assert metrics == {
    'a': ('loss', None, {'loss_median': 2.0, 'loss_average': 2.0, 'loss_sum': 2.0, 'loss_geomean': pytest.approx(2.0)}, 1),
    'b': ('psnr', {'label': 'PSNR', 'suffix': 'dB'}, {'psnr_median': 30.0, 'psnr_average': 30.0, 'psnr_sum': 30.0, 'psnr_geomean': pytest.approx(30.0)}, 1),
    'c': (None, None, {}, 1),
  }

  # what the code declares counts too: these runs' tests add up
  for project_id, declared in [(PROJECT, {'loss': {'aggregation': 'sum'}}), (OTHER, {'psnr': {'suffix': ' dB'}})]:
    project = db_session.get(Project, project_id)
    project.data = {**project.data, 'metrics_definitions': declared}
  db_session.commit()
  batches = alice.get('/api/v1/batches', query_string={"scope": "mine", "metrics": "default"}).get_json()
  assert {b['label']: b['default_metric_info'] for b in batches} == {
    'a': {'aggregation': 'sum'}, 'b': {'label': 'PSNR', 'suffix': ' dB'}, 'c': None,
  }


def test_projects_that_didnt_choose_a_metric(logged_in, client):
  """Their first declared one: with a target, then with a direction (qaboard/key_metrics.py)"""
  alice = logged_in('alice')
  declared = {"compute_time": {"smaller_is_better": True}, "frames": {"smaller_is_better": None}, "loss": {"smaller_is_better": True},
              "psnr": {"smaller_is_better": False, "target": 30}}
  run(client, batch_label='a', user='alice', metrics={"loss": 2.0, "psnr": 31, "frames": 9}, metrics_definitions=declared)
  [batch] = alice.get('/api/v1/batches', query_string={"scope": "mine", "metrics": "default"}).get_json()
  assert (batch['default_metric'], batch['default_metric_info']['target'], batch['aggregated_metrics']['psnr_average']) == ('psnr', 30, 31.0)


def test_my_projects(logged_in, client):
  alice = logged_in('alice', email='alice@example.com')
  run(client, batch_label='@alice| try', user='alice')
  # a commit alice wrote, the CI ran. Lately: only the last 90 days count
  written = clock.utcnow() - datetime.timedelta(days=2)
  run(client, project=OTHER, commit_sha='c' * 40, commit_author_email='alice@example.com', user='qaboard', job_type='ci',
      commit_authored_datetime=f"{written:%Y-%m-%dT%H:%M:%S}+00:00")
  run(client, project='third/repo', user='bob')

  projects = alice.get('/api/v1/projects?summary=true').get_json()
  assert projects[PROJECT]['my_latest_activity'] is not None
  assert projects[OTHER]['my_latest_activity'].startswith(f'{written:%Y-%m-%d}')
  assert projects['third/repo']['my_latest_activity'] is None
  # only for signed-in users
  assert 'my_latest_activity' not in client.get('/api/v1/projects?summary=true').get_json()[PROJECT]


def test_aggregated_metrics_are_numbers_that_fit_in_floats(logged_in, client):
  """Batches' metrics aggregate the numbers of the valid runs: not strings, booleans, objects, nor numbers too big for floats"""
  from sqlalchemy import text
  from backend.database import db_session
  alice = logged_in('alice')
  values = [1, 2.5, -4, 1e100, "3", True, None, {"a": 1}, [1]]
  for index, value in enumerate(values):
    run(client, batch_label='mixed', user='alice', rel_input_path=f'inputs/{index}.txt', metrics={"m": value})
  run(client, batch_label='mixed', user='alice', rel_input_path='inputs/failed.txt', metrics={"m": 1000}, is_failed=True)
  # JSON can't say it, numeric can: e.g. from another client
  run(client, batch_label='mixed', user='alice', rel_input_path='inputs/huge.txt', metrics={"m": 0})
  db_session.execute(text("""UPDATE outputs SET metrics = '{"m": 1e400}' WHERE metrics->'m' = '0'"""))
  db_session.commit()
  batches = alice.get('/api/v1/batches', query_string={"project": PROJECT, "metrics": '{"m": 0}'}).get_json()
  assert [b['label'] for b in batches] == ['mixed']
  aggregated = batches[0]['aggregated_metrics']
  numbers = [1, 2.5, -4, 1e100]
  assert aggregated == {'m_median': (1 + 2.5) / 2, 'm_average': sum(numbers) / 4, 'm_sum': sum(numbers)}


def test_batches_across_projects_load_their_projects_together(logged_in, client):
  """Each batch's folder needs its commit's project: they're loaded in one query, not one per project"""
  from sqlalchemy import event
  from backend.database import engine, db_session
  alice = logged_in('alice')
  def project_queries():
    statements = []
    listen = lambda conn, cursor, statement, *args: statements.append(statement)
    db_session.remove()
    event.listen(engine, 'before_cursor_execute', listen)
    try:
      response = alice.get('/api/v1/batches', query_string={"scope": "mine"})
    finally:
      event.remove(engine, 'before_cursor_execute', listen)
    assert response.status_code == 200, response.get_data(as_text=True)
    return len([s for s in statements if 'FROM projects' in s])
  def run_in(project):
    label = f'@alice| {project}'
    run(client, project=project, batch_label=label, user='alice')
    # batches without a folder of their own: under their commit's, which depends on the project
    set_batch(label, batch_dir_override=None)
  run_in(PROJECT)
  few = project_queries()
  for project in ('a/one', 'b/two', 'c/three', 'd/four'):
    run_in(project)
  assert project_queries() == few
