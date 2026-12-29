"""The commits' configurations in lists: each read once from the database, and sent once with ?config=once"""
from .test_ingest import PROJECT, output_payload


CONFIG = {"project": {"name": PROJECT}, "inputs": {"types": {"default": "image"}}}
METRICS = {"available_metrics": {"loss": {"label": "Loss"}}, "main_metrics": ["loss"]}


def commit(client, number, data):
  """A commit with a run, then its data as it is"""
  from sqlalchemy import text
  from backend.database import db_session
  import json
  sha = f'{number}' * 40
  response = client.post('/api/v1/output/', json=output_payload(commit_sha=sha, commit_authored_datetime=f"2026-10-01T1{9 - number}:00:00+00:00"))
  assert response.status_code == 200, response.get_data(as_text=True)
  db_session.execute(text("UPDATE ci_commits SET data = CAST(:data AS jsonb) WHERE hexsha = :sha"), {"data": json.dumps(data), "sha": sha})
  db_session.commit()
  return sha


def listed(client, **query):
  from backend.database import db_session
  db_session.remove()
  response = client.get('/api/v1/commits', query_string={"project": PROJECT, "limit": 50, **query})
  assert response.status_code == 200, response.get_data(as_text=True)
  return response.get_json()


def test_same_configurations(client):
  datas = [
    {"qatools_config": CONFIG, "qatools_metrics": METRICS, "message": "first"},
    {"qatools_config": CONFIG, "qatools_metrics": METRICS, "message": "same"},
    # one of both differs
    {"qatools_config": CONFIG, "qatools_metrics": {**METRICS, "main_metrics": []}},
    {"qatools_config": {**CONFIG, "x": 1}, "qatools_metrics": METRICS},
    {"qatools_config": CONFIG},
    # keys in another order: jsonb has none
    {"message": "same", "qatools_metrics": dict(reversed(METRICS.items())), "qatools_config": CONFIG},
    {"qatools_config": CONFIG},
    {},
    None,
  ]
  shas = [commit(client, number, data) for number, data in enumerate(datas)]
  commits = listed(client)
  assert [c['id'] for c in commits] == shas
  assert [c['data'] for c in commits] == [data or {} for data in datas]
  assert not any('same_config_as' in c for c in commits)

  once = listed(client, config='once')
  assert [c.get('same_config_as') for c in once] == [None, shas[0], None, None, None, shas[0], shas[4], None, None]
  assert once[1]['data'] == once[5]['data'] == {"message": "same"} and once[6]['data'] == {}
  by_id = {c['id']: c for c in once}
  for full, short in zip(commits, once):
    first = by_id.get(short.pop('same_config_as', None))
    if first:
      short['data'] = {**short['data'], **{key: first['data'][key] for key in ('qatools_config', 'qatools_metrics') if key in first['data']}}
    assert short == full

  # each page stands alone
  page = listed(client, config='once', limit=2, offset=1)
  assert page[0]['data'] == datas[1] and 'same_config_as' not in page[0]


def test_only_the_lists_of_commits_defer_their_data(client):
  sha = commit(client, 1, {"qatools_config": CONFIG})
  assert client.get(f'/api/v1/commit/{sha}', query_string={"project": PROJECT}).get_json()['data']['qatools_config'] == CONFIG
