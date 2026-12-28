"""
Tokens for images (tokens.mint_for_images, POST /api/v1/output/image/access): viewers that run where the user's
session isn't (the app of `qa mcp`, in a chat client's frame) stream images from the image server with them. They
read the images they were made for when nginx asks (/api/v1/files/authorize), and nothing else.
"""
import datetime
import os
from pathlib import Path
from urllib.parse import quote

import pytest

from .conftest import bearer, new_token


@pytest.fixture
def run_dir():
  folder = Path(os.environ['QABOARD_STORAGE_ROOTS']) / 'group/repo/commit/run'
  folder.mkdir(parents=True, exist_ok=True)
  for name in ('out.png', 'other.png', 'log.txt'):
    (folder / name).write_bytes(b'x')
  return folder


def access(client, run_dir, *names, **kwargs):
  return client.post('/api/v1/output/image/access', json={"images": [{"output_dir_url": f"/s{run_dir}", "path": name} for name in names]}, **kwargs)


def iiif(path, rest='info.json'):
  # the identifier is the file's path, its slashes encoded (services/cantaloupe)
  return f"/iiif/2/{quote(str(path).lstrip('/'), safe='')}/{rest}"


def nginx_asks(client, token, original_uri):
  """nginx's auth_request for a file or a tile (snippets/qaboard-files-server.conf)"""
  return client.get('/api/v1/files/authorize', headers=bearer(token), environ_base={"QABOARD_ORIGINAL_URI": original_uri})


@pytest.mark.parametrize('name', ['100%.png', 'a#1.png', 'why?.png', 'crème %20.png'])
def test_images_whose_name_means_something_in_urls(logged_in, make_client, run_dir, name):
  (run_dir / name).write_bytes(b'x')
  response = access(logged_in('alice'), run_dir, name)
  assert response.status_code == 200, response.get_json()
  assert nginx_asks(make_client(), response.get_json()['token'], iiif(run_dir / name)).status_code == 204


def test_reads_its_images_from_the_image_server_and_nothing_else(logged_in, make_client, run_dir):
  alice = logged_in('alice')
  response = access(alice, run_dir, 'out.png')
  assert response.status_code == 200, response.get_json()
  assert response.headers['Cache-Control'] == 'no-store'
  token = response.get_json()['token']
  expires = datetime.datetime.fromisoformat(response.get_json()['expires_at'])
  now = datetime.datetime.now(datetime.timezone.utc)
  assert datetime.timedelta(minutes=50) < expires - now <= datetime.timedelta(hours=1)

  anyone = make_client()
  # its image: info.json and tiles
  assert nginx_asks(anyone, token, iiif(run_dir / 'out.png')).status_code == 204
  assert nginx_asks(anyone, token, iiif(run_dir / 'out.png', 'full/max/0/default.png')).status_code == 204
  # not the image next to it, not through "..", not the image server's own pages
  for uri in (iiif(run_dir / 'other.png'), iiif(f"{run_dir}/sub/../other.png"), '/iiif/2/', iiif(run_dir)):
    response = nginx_asks(anyone, token, uri)
    assert (response.status_code, response.get_json()['reason']) in ((403, 'images_token'), (403, 'forbidden')), uri
  # not the files, the same image included: only through the image server
  for uri in (f"/s{run_dir}/out.png", f"/s{run_dir}/log.txt"):
    response = nginx_asks(anyone, token, uri)
    assert (response.status_code, response.get_json()['reason']) == (403, 'images_token'), uri
  response = anyone.get(f'/api/v1/files/authorize?path={run_dir}/out.png', headers=bearer(token))
  assert (response.status_code, response.get_json()['reason']) == (403, 'images_token')


@pytest.mark.parametrize("method, url", [
  ('GET', '/api/v1/user/me'),
  ('GET', '/api/v1/projects'),
  ('GET', '/api/v1/user/tokens'),
  ('GET', '/api/v1/config'),
  ('GET', '/s/'),
  # where users' files open, on their own host (QABOARD_FILES_URL): a link for whoever asks
  ('GET', '/api/v1/files/open'),
  # the output of a batch an agent ran (api/agents.py)
  ('GET', '/api/v1/agents/requests/some-id/log.txt'),
  ('GET', '/api/v1/agents/dispatch'),
  # the image's values, read by the server: through the image server only
  ('GET', '/api/v1/output/image/pixels'),
  ('GET', '/api/v1/output/image/analysis'),
  ('GET', '/api/v1/output/image/highlight'),
  ('GET', '/api/v1/output/image/levels-tile'),
  ('GET', '/api/v1/output/image/diff-tile'),
  # exports: the server reads runs' files for whoever asks (api/export_files.py)
  ('POST', '/api/v1/exports'),
  ('POST', '/api/v1/exports/zip'),
  ('POST', '/api/v1/exports/archive'),
  ('POST', '/api/v1/exports/bucket'),
  ('GET', '/api/v1/exports/1/download'),
  ('POST', '/api/v1/user/tokens'),
  ('POST', '/api/v1/output/image/access'),
  ('POST', '/api/v1/output/image/diff'),
  ('DELETE', '/api/v1/output/1'),
])
def test_is_refused_everywhere_else(logged_in, make_client, run_dir, method, url):
  token = access(logged_in('alice'), run_dir, 'out.png').get_json()['token']
  response = make_client().open(url, method=method, headers=bearer(token), json={} if method == 'POST' else None)
  assert (response.status_code, response.get_json()['reason']) == (403, 'images_token')
  # in the URL too, where tokens that read are accepted
  if method == 'GET':
    response = make_client().get(f"{url}?token={token}")
    assert (response.status_code, response.get_json()['reason']) == (403, 'images_token')


def test_who_gets_one(client, logged_in, make_client, run_dir):
  # signed in, with a session or a token that reads: what `qa mcp` has
  assert access(client, run_dir, 'out.png').status_code == 401
  alice = logged_in('alice')
  reads = new_token(alice, scopes=['read'])['token']
  response = access(make_client(), run_dir, 'out.png', 'other.png', headers=bearer(reads))
  assert response.status_code == 200, response.get_json()
  both = response.get_json()['token']
  assert [nginx_asks(make_client(), both, iiif(run_dir / name)).status_code for name in ('out.png', 'other.png', 'log.txt')] == [204, 204, 403]
  sends = new_token(alice, scopes=['ingest'])['token']
  assert access(make_client(), run_dir, 'out.png', headers=bearer(sends)).status_code == 403


def test_only_for_files_the_user_can_read(logged_in, run_dir):
  alice = logged_in('alice')
  # files outside of the storage, and requests that don't say which images
  response = alice.post('/api/v1/output/image/access', json={"images": [{"output_dir_url": "/s/etc", "path": "passwd"}]})
  assert response.status_code == 403
  for body in ({}, {"images": []}, {"images": "out.png"}, {"images": ["out.png"]}, {"images": [{"path": "out.png"}]},
               {"images": [{"output_dir_url": f"/s{run_dir}", "path": "out.png"}] * 9}):
    assert alice.post('/api/v1/output/image/access', json=body).status_code == 400, body


def test_ends(logged_in, make_client, run_dir):
  from backend.database import db_session
  from backend.models import Token
  alice = logged_in('alice')
  token = access(alice, run_dir, 'out.png').get_json()['token']
  assert nginx_asks(make_client(), token, iiif(run_dir / 'out.png')).status_code == 204
  # the user's tokens page doesn't list one per image they looked at, once it expired; while it lasts they can revoke it
  listed = [t for t in alice.get('/api/v1/user/tokens').get_json()['tokens'] if t['kind'] == 'images']
  assert [t['name'] for t in listed] == ['Viewing 1 image']
  row = db_session.query(Token).filter(Token.kind == 'images').one()
  assert row.scopes == ['read'] and row.data == {"paths": [str(run_dir / 'out.png')]}
  row.expires_at = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - datetime.timedelta(seconds=1)
  db_session.commit()
  assert nginx_asks(make_client(), token, iiif(run_dir / 'out.png')).status_code == 401
  assert [t for t in alice.get('/api/v1/user/tokens').get_json()['tokens'] if t['kind'] == 'images'] == []
