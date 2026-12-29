"""
Previews of inputs that runs send (backend/inputs/previews.py): asked for when the server doesn't read the input's
file, kept per project, shown as the input's thumbnail.
"""
import io

import pytest

from .test_ingest import send, PROJECT, STORAGE


@pytest.fixture(autouse=True)
def thumbnails_folder(tmp_path, monkeypatch):
  from backend import thumbnails
  monkeypatch.setenv('QABOARD_THUMBNAILS_DIR', str(tmp_path / 'thumbnails'))
  thumbnails.disk_cache.cache_clear()
  yield
  thumbnails.disk_cache.cache_clear()


def image(size=(2000, 1000), format='PNG', color=(200, 30, 30)):
  from PIL import Image
  out = io.BytesIO()
  Image.new('RGB', size, color).save(out, format=format)
  return out.getvalue()


def start(client, **extra):
  response = send(client, 'output', is_pending=True, is_running=True, **extra)
  assert response.status_code == 200, response.get_json()
  return response.get_json()


@pytest.fixture
def token(logged_in):
  """The headers of an admin's token: previews always need one that can send results to the project"""
  from .conftest import new_token, bearer
  return bearer(new_token(logged_in('sender', is_admin=True))['token'])


def put(headers, input_id, data, project=PROJECT):
  from backend.flask_app import app
  return app.test_client().put(f'/api/v1/inputs/{input_id}/preview', query_string={"project": project}, data=data, content_type='image/png', headers=headers or {})


def thumbnail(client, input_id, project=PROJECT, **params):
  return client.get(f'/api/v1/inputs/{input_id}/thumbnail', query_string={"project": project, **params})


def test_runs_send_a_preview_of_inputs_the_server_does_not_read(client, logged_in, token):
  from PIL import Image
  # in the repository: the server has no file
  answer = start(client, database='tests/data', rel_input_path='a.png')
  input_id = answer['input_preview']['input_id']
  alice = logged_in('alice')
  assert thumbnail(alice, input_id).get_json()['reason'] == 'not_a_file'
  # smart search skipped it for lack of an image (jobs/index_inputs.py)
  from backend.database import db_session
  from sqlalchemy import text
  db_session.execute(text("INSERT INTO input_embeddings (test_input_id, model, error, computed_at) VALUES (:id, 'clip', 'not_on_server', now())"), {"id": input_id})
  db_session.commit()

  stored = put(token, input_id, image())
  assert stored.status_code == 200 and stored.get_json() == {"stored": True}
  # it tries again with the preview
  assert db_session.execute(text("SELECT count(*) FROM input_embeddings WHERE test_input_id = :id"), {"id": input_id}).scalar() == 0
  # the grid's, and the viewer's: encoded again by the server
  for size, expected in ((256, (256, 128)), (64, (256, 128)), (1024, (1024, 512))):
    response = thumbnail(alice, input_id, size=size)
    assert response.status_code == 200 and response.mimetype == 'image/jpeg', response.get_data()[:200]
    assert response.headers['X-Content-Type-Options'] == 'nosniff' and response.headers['X-QABoard-Preview'] == 'sent-by-runs'
    with Image.open(io.BytesIO(response.data)) as preview:
      assert (preview.format, preview.size) == ('JPEG', expected)
  assert thumbnail(alice, input_id, size=256, ).headers['ETag']
  assert alice.get(f'/api/v1/inputs/{input_id}/thumbnail', query_string={"project": PROJECT}, headers={"If-None-Match": response.headers['ETag']}).status_code in (200, 304)

  # it has one: the next runs aren't asked, and one sent again isn't decoded
  assert 'input_preview' not in start(client, database='tests/data', rel_input_path='a.png', configurations=["again"])
  assert put(token, input_id, image()).get_json() == {"stored": False, "reason": "exists"}
  # only a run that starts is asked
  assert 'input_preview' not in send(client, 'output', database='tests/data', rel_input_path='b.png').get_json()


def test_files_the_server_reads_need_no_preview(client, logged_in, token):
  database = STORAGE / "database"
  (database / "inputs").mkdir(parents=True, exist_ok=True)
  (database / "inputs" / "here.png").write_bytes(image((8, 8)))
  answer = start(client, rel_input_path='inputs/here.png')
  assert 'input_preview' not in answer
  from backend.models import TestInput
  input_id = TestInput.query.filter(TestInput.path == 'inputs/here.png').one().id
  assert put(token, input_id, image()).get_json() == {"stored": False, "reason": "server_reads_the_file"}
  # an absolute path the server doesn't have: asked
  assert 'input_preview' in start(client, database='/not/mounted/here', rel_input_path='c.png')


def test_previews_are_a_projects_own(client, logged_in, token):
  from backend.models import Project
  # two projects share the input (inputs.shared_by: server): each sends its preview, and sees its own
  first = start(client, database='/not/mounted', rel_input_path='a.png')['input_preview']['input_id']
  second = start(client, project='other/repo', database='/not/mounted', rel_input_path='a.png')['input_preview']['input_id']
  assert first == second
  assert put(token, first, image(color=(255, 0, 0))).get_json() == {"stored": True}
  alice = logged_in('alice')
  assert thumbnail(alice, first).status_code == 200
  other = thumbnail(alice, first, project='other/repo')
  assert other.status_code in (403, 404) and other.mimetype != 'image/jpeg'
  # still asked for the other project
  assert 'input_preview' in start(client, project='other/repo', database='/not/mounted', rel_input_path='a.png', configurations=["again"])
  # a project that never ran on the input can't send one, nor a project that doesn't exist
  start(client, project='third/repo', database='/elsewhere', rel_input_path='z.png')
  assert put(token, first, image(), project='third/repo').status_code == 404
  assert put(token, first, image(), project='nobody/nothing').status_code == 404
  assert Project.query.filter(Project.id == 'nobody/nothing').count() == 0
  # who can't read the project doesn't see its previews
  root = logged_in('root', is_admin=True)
  assert root.post('/api/v1/project/access/visibility', json={"project": PROJECT, "visibility": "private"}).status_code == 200
  assert thumbnail(root, first).status_code == 200
  denied = thumbnail(alice, first)
  assert denied.status_code in (401, 403, 404) and denied.mimetype != 'image/jpeg'


def test_folders_say_what_they_are(client, logged_in, token, tmp_path, monkeypatch):
  import json
  from backend.flask_app import app
  input_id = start(client, database='tests/data', rel_input_path='drive')['input_preview']['input_id']
  about = {"kind": "sequence", "count": 240, "truncated": False, "each": 0, "format": ".png"}
  sent = app.test_client().put(f'/api/v1/inputs/{input_id}/preview', query_string={"project": PROJECT}, data=image(), content_type='image/png',
                               headers={**token, 'X-QABoard-Folder': json.dumps({**about, "other": "x"})})
  assert sent.get_json() == {"stored": True}
  alice = logged_in('alice')
  shown = thumbnail(alice, input_id)
  assert json.loads(shown.headers['X-QABoard-Folder']) == {"kind": "sequence", "count": 240, "format": ".png", "frames": []}
  # an input that isn't a folder, or from an older qa: nothing to say
  other = start(client, database='tests/data', rel_input_path='a.png')['input_preview']['input_id']
  assert put(token, other, image()).get_json() == {"stored": True}
  assert 'X-QABoard-Folder' not in thumbnail(alice, other).headers


def test_what_is_sent_must_be_a_small_image(client, token, monkeypatch):
  from backend.inputs import previews as input_previews
  input_id = start(client, database='tests/data', rel_input_path='a.png')['input_preview']['input_id']
  for data in (b'<html><script>alert(1)</script></html>', b'', b'GIF89a' + b'\0' * 20, b'\xff\xd8 broken'):
    refused = put(token, input_id, data)
    assert refused.status_code == 400 and refused.get_json()['reason'] == 'invalid_preview', data
  max_pixels = input_previews.MAX_PIXELS
  monkeypatch.setattr(input_previews, 'MAX_PIXELS', 100)
  assert put(token, input_id, image((20, 20))).get_json()['reason'] == 'invalid_preview'
  monkeypatch.setattr(input_previews, 'MAX_PIXELS', max_pixels)
  monkeypatch.setattr(input_previews, 'MAX_BYTES', 50)
  assert put(token, input_id, image()).status_code == 413
  assert not input_previews.exists(PROJECT, input_id)


@pytest.mark.real_ingest_default
def test_previews_need_what_results_need(client, logged_in, monkeypatch):
  from .conftest import new_token, bearer
  admin = logged_in('root', is_admin=True)
  token = bearer(new_token(admin)['token'])
  answer = send(client, 'output', headers=token, is_pending=True, is_running=True, database='tests/data', rel_input_path='a.png').get_json()
  input_id = answer['input_preview']['input_id']
  # a token, whatever ingest.auth says
  monkeypatch.setenv('QABOARD_INGEST_AUTH', 'off')
  refused = client.put(f'/api/v1/inputs/{input_id}/preview', query_string={"project": PROJECT}, data=image())
  assert refused.status_code in (401, 403) and refused.get_json()['reason'] in ('login_required', 'ingest_token_required')
  # admins turn previews off
  monkeypatch.setenv('QABOARD_INPUT_PREVIEWS', 'false')
  from backend import settings
  settings.invalidate_cache()
  off = client.put(f'/api/v1/inputs/{input_id}/preview', query_string={"project": PROJECT}, data=image(), headers=token)
  assert off.status_code == 403 and off.get_json()['reason'] == 'previews_off'
  assert 'input_preview' not in send(client, 'output', headers=token, is_pending=True, is_running=True, database='tests/data', rel_input_path='b.png').get_json()
  monkeypatch.delenv('QABOARD_INPUT_PREVIEWS')
  settings.invalidate_cache()
  stored = client.put(f'/api/v1/inputs/{input_id}/preview', query_string={"project": PROJECT}, data=image(), headers=token)
  assert stored.get_json() == {"stored": True}
