"""
Smart search of inputs (backend/embeddings.py): the index_inputs job makes the inputs' thumbnails and embeddings in
the database, and GET /api/v1/inputs ranks the inputs that match the filters with them. The embeddings service is
faked: an image is its mean color, a text the colors it names (like services/embeddings/ `toy/colors`).
"""
import base64
import datetime
import io

import numpy as np
import pytest

from .test_ingest import send, PROJECT, STORAGE

COLORS = {"red": (220, 20, 20), "green": (20, 200, 20), "blue": (20, 20, 220)}


def vector_of_color(r, g, b):
  return [r / 255 - 0.5, g / 255 - 0.5, b / 255 - 0.5]


@pytest.fixture(autouse=True)
def service(tmp_path, monkeypatch):
  """A fake embeddings service, and a thumbnails folder of the test's own"""
  from PIL import Image
  from backend import embeddings, thumbnails
  monkeypatch.setenv('QABOARD_THUMBNAILS_DIR', str(tmp_path / 'thumbnails'))
  thumbnails.disk_cache.cache_clear()
  monkeypatch.setenv('QABOARD_EMBEDDINGS_URL', 'http://embeddings.test')
  monkeypatch.setattr(embeddings, '_info', {"at": 0.0, "value": None, "error": None})
  embeddings._embed_text.cache_clear()
  embeddings._indexes.clear()
  calls = []

  def call(method, path, payload=None):
    calls.append(path)
    if path == '/info':
      return {"model": "toy/colors", "dim": 3}
    if path == '/embed/texts':
      return {"embeddings": [vector_of_color(*COLORS[text]) for text in payload['texts']]}
    images = [Image.open(io.BytesIO(base64.b64decode(data))).convert('RGB') for data in payload['images']]
    return {"embeddings": [vector_of_color(*np.asarray(image).reshape(-1, 3).mean(axis=0)) for image in images]}
  monkeypatch.setattr(embeddings, '_call', call)
  yield calls
  thumbnails.disk_cache.cache_clear()


class Report:
  def __init__(self):
    self.counters, self.values, self.logs, self.errors = {}, {}, [], []

  def add(self, **counters):
    for key, value in counters.items():
      self.counters[key] = self.counters.get(key, 0) + value

  def set(self, **values):
    self.values.update(values)

  def log(self, message, level='info'):
    self.logs.append(message)

  def error_message(self, message, **context):
    self.errors.append(message)

  def should_stop(self):
    return False


def index():
  from backend.jobs import index_inputs
  report = Report()
  index_inputs.run(index_inputs.validate({"per_minute": 10_000}), report)
  return report


@pytest.fixture
def inputs(client):
  """Runs of the project on a red, a green and a blue image the server reads, and an input in the repository"""
  from PIL import Image
  folder = STORAGE / "smart-search"
  folder.mkdir(parents=True, exist_ok=True)
  ids = {}
  for name, color in COLORS.items():
    Image.new('RGB', (64, 48), color).save(folder / f"{name}.png")
    response = send(client, 'output', database=str(folder), rel_input_path=f"{name}.png", configurations=[name])
    assert response.status_code == 200, response.get_json()
  response = send(client, 'output', database='tests/data', rel_input_path='in-repo.png', configurations=['repo'])
  assert response.status_code == 200, response.get_json()
  from backend import db_session
  from sqlalchemy import text
  for row in db_session.execute(text("SELECT id, path FROM test_inputs WHERE path IN ('red.png', 'green.png', 'blue.png', 'in-repo.png')")):
    ids[row.path.split('.')[0]] = row.id
  return ids


def search(client, **params):
  response = client.get('/api/v1/inputs', query_string={"project": PROJECT, **params})
  return response.status_code, response.get_json()


def test_the_job_indexes_inputs_and_search_ranks_them(client, logged_in, inputs, service):
  report = index()
  assert report.errors == []
  assert report.counters == {"inputs_indexed": 3, "inputs_without_image": 1}
  assert report.values['inputs_left'] == 0
  # a second run has nothing to do
  assert index().counters == {}
  # the files' modification times are kept, to find those that changed since
  from backend import db_session
  from sqlalchemy import text
  mtimes = dict(db_session.execute(text("SELECT test_input_id, file_mtime FROM input_embeddings")).fetchall())
  red = (STORAGE / "smart-search" / "red.png").stat().st_mtime
  assert abs(mtimes[inputs['red']].replace(tzinfo=datetime.timezone.utc).timestamp() - red) < 1e-3
  assert mtimes[inputs['in-repo']] is None

  alice = logged_in('alice')
  status, found = search(alice, ask='green')
  assert status == 200, found
  paths = [i['path'] for i in found['inputs']]
  assert paths[0] == 'green.png' and sorted(paths) == ['blue.png', 'green.png', 'red.png']
  assert found['inputs'][0]['score'] > found['inputs'][1]['score']
  # the input in the repository has no image: it matches, isn't ranked
  assert found['smart'] == {"model": "toy/colors", "ranked": 3, "matches": 4, "capped": False}
  assert found['total'] == 3
  # the filters still apply
  status, found = search(alice, ask='green', q='blue')
  assert [i['path'] for i in found['inputs']] == ['blue.png'] and found['smart']['matches'] == 1
  # the page's count and folders, with the same ranking
  status, folders = search(alice, ask='green', facets='folders')
  assert folders['total'] == 3 and folders['inputs'] == [] and folders['folders'] is not None
  # every ranked id, for "Select all matching"
  status, ids = search(alice, ask='red', fields='id')
  assert ids['total'] == 3 and ids['ids'][0] in (inputs['red'], alice.get(f"/api/v1/inputs/{inputs['red']}", query_string={"project": PROJECT}).get_json()['public_id'])

  # like an input: itself first, then the closest
  status, found = search(alice, similar=inputs['blue'])
  assert status == 200 and found['inputs'][0]['path'] == 'blue.png'
  # an input the project doesn't see, or not indexed: said
  status, found = search(alice, similar=inputs['in-repo'])
  assert status == 409 and found['reason'] == 'not_indexed'
  status, found = search(alice, similar=99_999_999)
  assert status == 404
  status, found = search(alice, ask='red', similar=inputs['blue'])
  assert status == 400


def test_an_input_another_project_sees_can_t_be_asked_for(client, logged_in, inputs):
  from backend import db_session
  from sqlalchemy import text
  index()
  # an input only another project used: no run of this project, no collection
  db_session.execute(text("INSERT INTO projects (id) VALUES ('elsewhere/x') ON CONFLICT DO NOTHING"))
  other = db_session.execute(text("INSERT INTO test_inputs (database, path, data) VALUES ('/other', 'secret.png', '{}') RETURNING id")).scalar()
  db_session.execute(text("INSERT INTO input_projects (test_input_id, project_id, first_run_at, last_run_at, runs) VALUES (:id, 'elsewhere/x', now(), now(), 1)"), {"id": other})
  db_session.commit()
  status, found = search(logged_in('alice'), similar=other)
  assert status == 404 and found['reason'] == 'input_not_found'


def test_off_without_a_service(client, logged_in, inputs, monkeypatch):
  monkeypatch.delenv('QABOARD_EMBEDDINGS_URL')
  status, found = search(logged_in('alice'), ask='red')
  assert status == 409 and found['reason'] == 'smart_search_off'
  assert client.get('/api/v1/config').get_json()['smart_search'] is False
  # the job does nothing
  assert index().counters == {}


def test_an_unavailable_service_is_said(client, logged_in, inputs, monkeypatch):
  from backend import embeddings
  def down(method, path, payload=None):
    raise embeddings.Unavailable("The embeddings service didn't answer: ConnectionError")
  monkeypatch.setattr(embeddings, '_call', down)
  status, found = search(logged_in('alice'), ask='red')
  assert status == 503 and found['reason'] == 'smart_search_unavailable'
  report = index()
  assert report.errors and report.counters == {}


def test_admins_choose_the_projects_and_can_turn_it_off(client, logged_in, inputs):
  admin = logged_in('root', is_admin=True)
  def settings(**values):
    response = admin.post('/api/v1/admin/settings', json=values)
    assert response.status_code == 200, response.get_json()

  # this project left out: nothing indexed, nor offered
  settings(**{"smart_search.projects": [f"!{PROJECT.split('/')[0]}/*"]})
  report = index()
  assert report.counters == {} and report.values['inputs_left'] == 0
  status, found = search(admin, ask='green')
  assert status == 409 and found['reason'] == 'smart_search_off'
  assert search(admin)[1]['smart_search'] is False

  # chosen by its name
  settings(**{"smart_search.projects": [PROJECT]})
  assert index().counters == {"inputs_indexed": 3, "inputs_without_image": 1}
  status, found = search(admin, ask='green')
  assert status == 200 and found['inputs'][0]['path'] == 'green.png'
  assert search(admin)[1]['smart_search'] is True

  # turned off
  settings(**{"smart_search.enabled": False})
  assert admin.get('/api/v1/config').get_json()['smart_search'] is False
  status, found = search(admin, ask='green')
  assert status == 409 and found['reason'] == 'smart_search_off'
  assert 'off' in index().logs[-1]
