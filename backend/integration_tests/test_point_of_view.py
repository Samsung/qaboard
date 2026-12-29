"""What the commit page says at a glance (api/point_of_view.py), end to end: what it answers, and to whom"""
from .conftest import new_token, bearer
from .test_access import ingest, team, PROJECT, SHA  # noqa: F401 (fixture)

NEW = 'd' * 40
METRICS = {'available_metrics': {'loss': {'label': 'Loss', 'smaller_is_better': True}, 'psnr': {'label': 'PSNR', 'suffix': ' dB', 'smaller_is_better': False}}, 'main_metrics': ['loss', 'psnr']}
URL = f'/api/v1/commit/{NEW}/point-of-view?project={PROJECT}&reference={SHA}'


def send(client, team, i, new=True, **extra):  # noqa: F811
  commit = {"commit_sha": NEW, "commit_branch": 'feature', "commit_authored_datetime": "2026-10-02T12:00:00+00:00"} if new else {}
  metrics = {"loss": 1.5, "psnr": 33} if new else {"loss": 1.0, "psnr": 30}
  response = ingest(client, headers=bearer(new_token(team['alice'])['token']), **{"rel_input_path": f'inputs/{i}.txt', "metrics": metrics, "qaboard_metrics": METRICS, **commit, **extra})
  assert response.status_code == 200, response.get_json()


def test_what_it_says(client, team):  # noqa: F811
  # the fixture's own run is a.txt
  send(client, team, 'a')
  for i in range(3):
    send(client, team, i, new=False)
    send(client, team, i)
  answer = team['carol'].get(URL).get_json()
  assert (answer['status'], answer['tone'], answer['failures']) == ('complete', 'mixed', '')
  assert answer['text'] == 'Loss got worse on all 4 runs (up to +50%). In exchange, PSNR (+3 dB) improved.'
  assert len(answer['start']['run_id']) == 16

  # a run that crashes, and one that isn't finished
  send(client, team, 0, is_failed=True, metrics={})
  answer = team['carol'].get(URL).get_json()
  assert (answer['failures'], answer['start']['what']) == ('It worked in the reference.', 'crashed')
  send(client, team, 1, is_pending=True, metrics={})
  assert team['carol'].get(URL).get_json()['tone'] == 'wait'


def test_quiet_without_key_metrics(client, team):  # noqa: F811
  metrics = {'available_metrics': METRICS['available_metrics']}
  send(client, team, 'a', new=False, qaboard_metrics=metrics)
  send(client, team, 'a', qaboard_metrics=metrics)
  answer = team['carol'].get(URL).get_json()
  assert (answer['text'], answer['failures'], answer['start'], answer['details']) == ('', '', None, [])


def test_only_for_who_reads_the_project(client, team):  # noqa: F811
  send(client, team, 0)
  elsewhere = bearer(new_token(team['alice'], projects=['other/project'])['token'])
  for who, headers in ((team['dave'], {}), (client, {}), (client, elsewhere)):
    response = who.get(URL, headers=headers)
    assert response.status_code in (401, 403), response.get_json()
    assert 'Loss' not in response.get_data(as_text=True)
  # a token reads what its user reads
  reads = bearer(new_token(team['carol'], scopes=['read'])['token'])
  assert client.get(URL, headers=reads).status_code == 200


def test_bad_requests(team):  # noqa: F811
  carol = team['carol']
  assert carol.get(f'/api/v1/commit/{NEW}/point-of-view').status_code == 400
  assert carol.get(f'/api/v1/commit/{NEW}/point-of-view?project={PROJECT}').status_code == 404
  assert carol.get(f'/api/v1/commit/not-a-sha/point-of-view?project={PROJECT}').status_code == 400
