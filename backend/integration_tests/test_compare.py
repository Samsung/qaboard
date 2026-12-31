"""
GET /api/v1/commit/<sha>/compare on results as `qa` sends them: what `qa gate` needs to know that a commit runs fewer tests
than its reference, or returns fewer values (docs/rfcs/gate-like-with-like.md). The numbers: tests/test_compare.py.
"""
import datetime

from sqlalchemy import event

from .conftest import make_projects
from .test_ingest import output_payload, PROJECT, SHA

REFERENCE = 'c' * 40


def send(client, path, metrics, sha=SHA, **extra):
  branch = "main" if sha == REFERENCE else "feature"
  response = client.post('/api/v1/output/', json=output_payload(commit_sha=sha, commit_branch=branch, rel_input_path=path, metrics=metrics, **extra))
  assert response.status_code == 200, response.get_data(as_text=True)


def compared(client, **query):
  response = client.get(f'/api/v1/commit/{SHA}/compare', query_string={"project": PROJECT, "reference": "main", **query})
  assert response.status_code == 200, response.get_data(as_text=True)
  return response.get_json()


def missing(comparison):
  return [(o['test_input_path'], o['configurations'], o['metrics']) for o in comparison['reference_only']]


def send_reference(client):
  send(client, 'easy.txt', {"psnr": 40, "user_id": 7}, REFERENCE)
  send(client, 'hard.txt', {"psnr": 20, "user_id": 8, "name": "x"}, REFERENCE, data={"batch": "nightly"})
  send(client, 'easy.txt', {"psnr": 30, "slow": 1}, REFERENCE, configurations=["base", {"iso": 3200, "isp": {"denoise": 1}}])
  send(client, 'broken.txt', {"psnr": 1, "is_failed": True}, REFERENCE)


def test_what_the_commit_does_not_run_or_return(client):
  send_reference(client)
  # NaN is sent as null
  send(client, 'easy.txt', {"psnr": None})
  comparison = compared(client)
  assert comparison['status'] == 'complete', comparison['messages']
  assert missing(comparison) == [('hard.txt', ['base'], {"psnr": 20, "user_id": 8}), ('easy.txt', ['base', {"iso": 3200, "isp": {"denoise": 1}}], {"psnr": 30, "slow": 1})]
  hard = comparison['reference_only'][0]
  assert (hard['platform'], hard['batch'], hard['extra_parameters'], len(hard['public_id'])) == ('linux', 'nightly', {}, 16)
  assert comparison['tests'][0]['lost_metrics'] == {"psnr": 40, "user_id": 7}
  # no new run has a number: only the reference says that there's something to compare
  assert (comparison['metrics'], comparison['commit']['metrics'], sorted(comparison['reference']['metrics'])) == ({}, [], ['psnr', 'slow', 'user_id'])
  assert missing(compared(client, metrics='slow'))[0] == ('hard.txt', ['base'], {})

  # they run now, the keys of the configuration in another order: one failed, the other isn't over
  send(client, 'easy.txt', {"psnr": 41, "user_id": 7})
  send(client, 'hard.txt', {"is_failed": True})
  send(client, 'easy.txt', {}, configurations=["base", {"isp": {"denoise": 1}, "iso": 3200}], is_pending=True)
  comparison = compared(client)
  assert (comparison['status'], missing(comparison)) == ('running', [])
  assert [('lost_metrics' in t, t['is_failed']) for t in comparison['tests']] == [(False, False), (True, True)]


def test_trainings_that_diverged(client):
  """`start_run()` sends the last finite value of a series that ended NaN, and `data.not_finite`"""
  send(client, 'a', {"loss": 0.1}, REFERENCE)
  send(client, 'a', {"loss": 0.1}, data={"not_finite": {"loss": 12}})
  [test] = compared(client)['tests']
  assert (test['not_finite'], test['lost_metrics'], test['metrics']['loss']['new']) == ({"loss": 12}, {"loss": 0.1}, 0.1)
  # done again, it converged
  send(client, 'a', {"loss": 0.1})
  [test] = compared(client)['tests']
  assert 'not_finite' not in test and 'lost_metrics' not in test


def test_the_reference_branch_that_a_commit_changes(client):
  config = lambda branch: {"project": {"name": PROJECT, "reference_branch": branch}}
  send(client, 'a', {"loss": 0.1}, REFERENCE, qaboard_config=config("main"), project_default_branch="trunk")
  send(client, 'a', {"loss": 0.1}, qaboard_config=config("worse"))
  reference = compared(client)['reference']
  assert {key: reference[key] for key in ('reference_branch', 'default_branch', 'project_reference_branch')} == {
    'reference_branch': 'main', 'default_branch': 'trunk', 'project_reference_branch': 'main'}


def test_with_public_ids_only(client, monkeypatch):
  """What runs returned stays as they sent it, even metrics named like our ids"""
  send_reference(client)
  send(client, 'easy.txt', {"psnr": 40})
  monkeypatch.setenv('QABOARD_HIDE_INTEGER_IDS', '1')
  comparison = compared(client)
  assert comparison['tests'][0]['lost_metrics'] == {"user_id": 7}
  hard = comparison['reference_only'][0]
  assert hard['id'] == hard['public_id'] and hard['metrics'] == {"psnr": 20, "user_id": 8}


def test_which_milestone_a_label_is(client):
  """The shared one saved last. Then keys from before October 2026. Else it's a branch"""
  from backend.database import db_session, engine
  from backend.models import Milestone
  send(client, 'a', {"loss": 1})
  send(client, 'a', {"loss": 2}, REFERENCE)
  make_projects('other/project')
  def save(day, **fields):
    created = datetime.datetime(2026, 9, day)
    db_session.add(Milestone(**{"project_id": PROJECT, "number": day, "shared": True, "commit_hexsha": REFERENCE, "batch": 'default', "created_at": created, "updated_at": created, **fields}))
    db_session.commit()
  key = f'{PROJECT}/{REFERENCE}/default'
  save(1, label='v1', notes='older')
  save(3, label='v1', notes='latest')
  save(2, label='v1', notes='edited since', updated_at=datetime.datetime(2026, 10, 1))
  save(4, label='v1', notes='personal', shared=False)
  save(5, label='v1', notes="another project's", project_id='other/project')
  save(6, label='old', data={"legacy_key": key})
  save(7, label='x', notes='named like the key of another', data={"legacy_key": 'v1'})
  save(8, label='main', shared=False)
  def reference(name):
    statements = []
    listen = lambda conn, cursor, statement, *args: statements.append(statement)  # noqa: E731
    event.listen(engine, 'before_cursor_execute', listen)
    try:
      found = compared(client, reference=name)['reference']
    finally:
      event.remove(engine, 'before_cursor_execute', listen)
    # they aren't all read: projects have thousands
    assert all('LIMIT' in statement for statement in statements if 'FROM milestones' in statement)
    return found['type'], found.get('milestone')
  assert reference('v1') == ('milestone', 'v1') and reference(key) == ('milestone', 'old')
  assert reference('main') == ('branch', None)
  from backend.api.compare import find_milestone
  assert find_milestone(PROJECT, 'v1').notes == 'latest'


def test_the_reference_is_the_latest_commit_with_results(client):
  shas = ['1' * 40, '2' * 40, '3' * 40]
  for day, sha in enumerate(shas, 1):
    client.post('/api/v1/output/', json=output_payload(commit_sha=sha, commit_branch='main', commit_authored_datetime=f'2026-09-0{day}T10:00:00+00:00', rel_input_path='a',
                                                       metrics={"loss": day, "is_failed": sha == shas[2]}))
  send(client, 'a', {"loss": 9}, commit_authored_datetime='2026-09-09T10:00:00+00:00')
  # all the runs of the latest failed
  assert compared(client)['reference']['id'] == shas[1]
  # a commit of the branch: the one before it
  answer = client.get(f'/api/v1/commit/{shas[1]}/compare', query_string={"project": PROJECT, "reference": "main"}).get_json()
  assert answer['reference']['id'] == shas[0]
