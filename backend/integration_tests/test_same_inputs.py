"""The batches that ran the same inputs as another: GET /api/v1/batches?same_inputs_as= (backend/inputs/same_inputs.py)"""
from .conftest import login
from .test_ingest import PROJECT
from .test_mine import batch, run


def ran(client, sha, label, inputs, branch='feat/x', **extra):
  """Runs of a batch: {input: its metadata.id, or None}"""
  metadata = inputs if isinstance(inputs, dict) else {}
  for name in inputs:
    run(client, git_commit_sha=sha * 40, commit_sha=sha * 40, commit_branch=branch, batch_label=label, rel_input_path=name,
        run_context={"origin": "local"}, **({'input_metadata': {'id': metadata[name]}} if metadata.get(name) else {}), **extra)


def found(client, sha, label, **params):
  response = client.get('/api/v1/batches', query_string={'project': PROJECT, 'same_inputs_as': batch(label, sha * 40).id, **params})
  assert response.status_code == 200, response.get_data(as_text=True)
  return [(b['label'], b['commit']['id'][0], b['same_inputs']['shared'], b['same_inputs']['total']) for b in response.get_json()]


def test_those_that_ran_the_most_of_its_inputs(client):
  ran(client, 'a', 'default', ['day/1', 'day/2'], branch='master')
  ran(client, 'b', 'part', ['night/1'])
  # as good as a batch of these inputs only
  ran(client, 'c', 'many', ['night/1', 'night/2', 'night/3', 'day/1'])
  ran(client, 'd', 'night-v1', ['night/1', 'night/2'])
  # those that failed or still run aren't results to compare with
  ran(client, 'd', 'broken', ['night/1', 'night/2'], is_failed=True)
  ran(client, 'd', 'running', ['night/1', 'night/2'], is_pending=True)
  ran(client, 'e', 'night-v2', ['night/1', 'night/2'])
  ran(client, 'f', 'later', ['night/1', 'night/2'])
  assert found(client, 'e', 'night-v2') == [('night-v1', 'd', 2, 2), ('many', 'c', 2, 2), ('part', 'b', 1, 2)]
  assert found(client, 'e', 'night-v2', limit=1) == [('night-v1', 'd', 2, 2)]
  assert found(client, 'a', 'default') == []


def test_as_many_inputs(client):
  """The same experiment's, then the reference branch's, then its own branch's, then the latest"""
  ran(client, 'a', '@bob| night', ['night/1'], branch='feat/other')
  ran(client, 'b', 'default', ['night/1'], branch='main')
  ran(client, 'c', 'tries', ['night/1'], branch='feat/x')
  ran(client, 'd', 'older', ['night/1'], branch='feat/other')
  ran(client, 'e', 'newer', ['night/1'], branch='feat/other')
  ran(client, 'f', '@alice| night', ['night/1'], branch='feat/x')
  assert [label for label, *_ in found(client, 'f', '@alice| night')] == ['@bob| night', 'default', 'tries', 'newer', 'older']


def test_inputs_with_the_same_id(client):
  """Like for the runs compared: another file of the same scene, by its metadata.id"""
  ran(client, 'a', 'renamed', {'night/street_v1': 'street', 'night/bridge_v1': 'bridge', 'night/other': None})
  # an input counts once, even when it has its path and its id
  ran(client, 'b', 'both', {'night/street_v2': 'street', 'night/street_v3': 'street'})
  ran(client, 'c', 'new', {'night/street_v2': 'street', 'night/bridge_v2': 'bridge', 'night/none': None})
  assert found(client, 'c', 'new') == [('renamed', 'a', 2, 3), ('both', 'b', 1, 3)]


def test_only_in_its_project(client, make_user, make_client, monkeypatch):
  monkeypatch.setenv('QABOARD_ADMINS', 'root')
  ran(client, 'a', 'one', ['night/1'])
  ran(client, 'b', 'two', ['night/1'])
  ran(client, 'c', 'elsewhere', ['night/1'], project='group/other')
  assert found(client, 'b', 'two') == [('one', 'a', 1, 1)]
  id = batch('two', 'b' * 40).id
  def status(**params):
    return client.get('/api/v1/batches', query_string=params).status_code
  assert status(project='group/other', same_inputs_as=id) == 404
  assert status(project=PROJECT, same_inputs_as=10**6) == status(project=PROJECT, same_inputs_as='nope') == 404
  assert status(projects=PROJECT, same_inputs_as=id) == 400
  # private: like any list of its batches
  make_user('root')
  root = login(make_client(), 'root')
  assert root.post('/api/v1/project/access/visibility', json={"project": PROJECT, "visibility": "private"}).status_code == 200
  assert status(project=PROJECT, same_inputs_as=id) in (401, 403, 404)
