"""
Inputs in buckets (backend/bucket_inputs.py, docs/design/bucket-inputs.md): a project connects the bucket its inputs
are in, for "inputs"; QA-Board lists them, signs URLs for `qa` to download them, makes their thumbnails and serves
them to the viewers under /s/, for who reads the project. S3 is moto's.
"""
import io
import json

import boto3
import pytest
import requests
from moto import mock_aws

from .conftest import new_token, bearer
from .test_access import team, ingest, PROJECT  # noqa: F401 (fixtures)
from .test_admin_cli import events

DATA = 'team-datasets'
REGION = 'eu-west-1'
KEYS = {"provider": "aws", "bucket": DATA, "prefix": "sets", "region": REGION, "purposes": ["inputs"],
        "credentials": "keys", "access_key_id": "AKIAEXAMPLE", "secret_access_key": "very-secret"}
DATABASE = f"s3://{DATA}/sets"
ROOT = '/qaboard-bucket-inputs'


def png(color=(200, 30, 30), size=(640, 320)):
  from PIL import Image
  out = io.BytesIO()
  Image.new('RGB', size, color).save(out, format='PNG')
  return out.getvalue()


@pytest.fixture
def s3(monkeypatch, tmp_path):
  """A fake S3 with a bucket of inputs: images, a sidecar, a folder input, and a file outside the connected folder"""
  from backend import buckets, config, locations, thumbnails
  storage = tmp_path / "storage"
  storage.mkdir()
  monkeypatch.setattr(config, "storage_roots", [storage])
  monkeypatch.setattr(config, "upload_root", storage)
  monkeypatch.setenv('QABOARD_BUCKET_CACHE_DIR', str(tmp_path / "cache"))
  monkeypatch.setenv('QABOARD_THUMBNAILS_DIR', str(tmp_path / 'thumbnails'))
  for name in ('QABOARD_PROJECT_BUCKETS', 'QABOARD_BUCKET_ENDPOINTS'):
    monkeypatch.delenv(name, raising=False)
  thumbnails.disk_cache.cache_clear()
  locations.invalidate()
  buckets.invalidate()
  buckets._clients.clear()
  with mock_aws():
    client = boto3.client('s3', region_name=REGION, aws_access_key_id='test', aws_secret_access_key='test')
    client.create_bucket(Bucket=DATA, CreateBucketConfiguration={"LocationConstraint": REGION})
    for key, body in {
      'sets/night/0001.png': png(), 'sets/night/0001.metadata.yaml': b'iso: 100\n', 'sets/night/0002.png': png((0, 0, 200)),
      'sets/seq/a/f1.png': png(), 'sets/seq/a/f2.png': png(), 'sets/seq/a/notes.txt': b'hello',
      'private/secret.png': png(),
    }.items():
      client.put_object(Bucket=DATA, Key=key, Body=body)
    yield client
  thumbnails.disk_cache.cache_clear()
  locations.invalidate()
  buckets.invalidate()
  buckets._clients.clear()


def connect(client, scope=PROJECT, **body):
  return client.post('/api/v1/project/storage', json={"scope": scope, **KEYS, **body})


def test_a_bucket_of_inputs_is_only_read(team, s3):
  before = sorted(item['Key'] for item in s3.list_objects_v2(Bucket=DATA)['Contents'])
  response = connect(team['alice'])
  assert response.status_code == 200, response.get_json()
  answer = response.get_json()
  # tested by listing and reading: nothing is written to it
  assert [step["id"] for step in answer["test"]["steps"]] == ['connect', 'list', 'read'] and answer["test"]["ok"] is True
  assert sorted(item['Key'] for item in s3.list_objects_v2(Bucket=DATA)['Contents']) == before
  bucket = answer["bucket"]
  assert bucket["purposes"] == ["inputs"] and bucket["url"] == f"s3://{DATA}/sets/"
  # the policy to paste: read and list under the folder, nothing else
  assert [(s["Sid"], s["Action"]) for s in bucket["policy"]["Statement"]] == [("QABoardReadInputs", ["s3:GetObject"]), ("QABoardList", ["s3:ListBucket"])]
  # it takes no runs: the project's runs still go to the server
  assert answer["effective"] is None
  assert [e.meta["purposes"] for e in events() if e.action == 'bucket.create'] == [["inputs"]]
  # a second bucket of inputs for the project: the first one stays
  s3.create_bucket(Bucket='more-datasets', CreateBucketConfiguration={"LocationConstraint": REGION})
  # not while it's empty: the test must read a file, credentials that only list a bucket don't name its files
  empty = connect(team['alice'], bucket='more-datasets', prefix='')
  assert empty.status_code == 422 and [step["id"] for step in empty.get_json()["test"]["steps"] if not step["ok"]] == ['read'], empty.get_json()
  s3.put_object(Bucket='more-datasets', Key='a.png', Body=png())
  assert connect(team['alice'], bucket='more-datasets', prefix='').status_code == 200
  listed = team['carol'].get('/api/v1/input-buckets', query_string={"project": PROJECT}).get_json()["buckets"]
  assert sorted(b["url"] for b in listed) == ["s3://more-datasets/", f"s3://{DATA}/sets/"]
  enabled = {b["url"]: b["enabled"] for b in team['alice'].get('/api/v1/project/storage', query_string={"scope": PROJECT}).get_json()["buckets"]}
  assert enabled == {"s3://more-datasets/": True, f"s3://{DATA}/sets/": True}
  # who can't read the project doesn't learn its buckets
  assert team['dave'].get('/api/v1/input-buckets', query_string={"project": PROJECT}).status_code in (403, 404)


def test_qa_lists_and_downloads_inputs_through_the_server(team, s3):
  assert connect(team['alice']).status_code == 200
  files = lambda client, **params: client.get('/api/v1/input-buckets/files', query_string={"project": PROJECT, "database": DATABASE, **params})
  # a viewer of the project: what they could see in the viewers
  listed = files(team['carol']).get_json()
  assert [f["path"] for f in listed["files"]] == ['night/0001.metadata.yaml', 'night/0001.png', 'night/0002.png', 'seq/a/f1.png', 'seq/a/f2.png', 'seq/a/notes.txt']
  assert listed["truncated"] is False
  assert [f["path"] for f in files(team['carol'], prefix='night/0002').get_json()["files"]] == ['night/0002.png']
  # not who doesn't read the project, and nothing outside the connected folder
  assert files(team['dave']).status_code in (403, 404)
  outside = team['carol'].get('/api/v1/input-buckets/files', query_string={"project": PROJECT, "database": f"s3://{DATA}/private"})
  assert outside.status_code == 404 and outside.get_json()["reason"] == 'bucket_not_connected'
  assert team['carol'].get('/api/v1/input-buckets/files', query_string={"project": PROJECT, "database": "s3://someone-else/x"}).get_json()["reason"] == 'bucket_not_connected'
  assert team['carol'].get('/api/v1/input-buckets/files', query_string={"project": PROJECT, "database": f"s3://{DATA}/sets/../private"}).status_code == 400

  # a file input comes with the files that share its name
  fetch = lambda client, path: client.get('/api/v1/input-buckets/input', query_string={"project": PROJECT, "database": DATABASE, "path": path})
  response = fetch(team['bob'], 'night/0001.png')
  assert response.status_code == 200 and response.headers['Cache-Control'] == 'no-store'
  answer = response.get_json()
  assert [f["path"] for f in answer["files"]] == ['night/0001.metadata.yaml', 'night/0001.png'] and answer["is_folder"] is False
  # the URLs are signed for one file each: the bucket gives it with no credentials of ours
  by_path = {f["path"]: f for f in answer["files"]}
  downloaded = requests.get(by_path['night/0001.png']["url"], timeout=10)
  assert downloaded.status_code == 200 and downloaded.content == png()
  assert "very-secret" not in response.get_data(as_text=True)
  # a folder input: all that is under it
  folder = fetch(team['bob'], 'seq/a').get_json()
  assert [f["path"] for f in folder["files"]] == ['seq/a/f1.png', 'seq/a/f2.png', 'seq/a/notes.txt'] and folder["is_folder"] is True
  assert fetch(team['bob'], 'night/nope.png').get_json()["reason"] == 'not_found'
  assert fetch(team['dave'], 'night/0001.png').status_code in (403, 404)
  # the token of a batch the server started reads them too (its runs download their inputs)
  from backend import actor
  assert {'list_input_buckets', 'list_input_bucket_files', 'sign_input_bucket_files'} <= actor.BATCH_TOKEN_READS


def test_the_server_reads_inputs_in_buckets_for_the_viewers(team, s3, client):
  from backend.flask_app import app
  token = bearer(new_token(team['alice'])['token'])
  run = lambda path: ingest(app.test_client(), headers=token, database=DATABASE, rel_input_path=path, is_pending=True, is_running=True)

  # before the bucket is connected: a name the server can't read, runs send a preview
  first = run('night/0001.png')
  assert first.status_code == 200, first.get_json()
  input_id = first.get_json()['input_preview']['input_id']
  thumbnail = lambda who, id_=None, headers=None: who.get(f'/api/v1/inputs/{id_ or input_id}/thumbnail', query_string={"project": PROJECT}, headers=headers or {})
  assert thumbnail(team['carol']).get_json()["reason"] == 'bucket_not_connected'
  described = team['carol'].get(f'/api/v1/inputs/{input_id}', query_string={"project": PROJECT}).get_json()
  assert described["not_read"]["reason"] == 'bucket_not_connected' and 'file_url' not in described and described["url"] is None

  assert connect(team['alice']).status_code == 200
  # now the server reads it: no preview asked, a thumbnail made from the bucket's file
  assert 'input_preview' not in run('night/0002.png').get_json()
  response = thumbnail(team['carol'])
  assert response.status_code == 200 and response.mimetype == 'image/jpeg', response.get_data()[:300]
  from PIL import Image
  assert Image.open(io.BytesIO(response.get_data())).size == (256, 128)
  assert thumbnail(team['carol'], headers={"If-None-Match": response.headers['ETag']}).status_code == 304
  assert thumbnail(team['dave']).status_code in (403, 404)

  # the viewers read it under /s/, like a run's file: its path, its size, the files that come with it
  described = team['carol'].get(f'/api/v1/inputs/{input_id}', query_string={"project": PROJECT}).get_json()
  assert 'not_read' not in described
  assert described["file_url"] == f"/s{ROOT}/{DATA}/sets/night/0001.png" and described["size"] == len(png()) and described["storage"] == 'bucket'
  assert described["url"] == described["file_url"]
  assert described["sidecars"] == [{"name": "0001.metadata.yaml", "size": 9, "url": f"/s{ROOT}/{DATA}/sets/night/0001.metadata.yaml"}]
  # nginx asks where the file is: a URL signed for it, proxied (same origin, Range), for who reads the project
  where = lambda who, path: who.get('/api/v1/files/object', query_string={"path": path})
  found = where(team['carol'], f"{ROOT}/{DATA}/sets/night/0001.png")
  assert found.status_code == 302 and requests.get(found.headers['Location'], timeout=10).content == png()
  assert where(team['dave'], f"{ROOT}/{DATA}/sets/night/0001.png").status_code in (401, 403, 404)
  # never outside the folder the project connected, whatever the path says
  for path in (f"{ROOT}/{DATA}/private/secret.png", f"{ROOT}/{DATA}/sets/../private/secret.png", f"{ROOT}/other-bucket/x.png", ROOT):
    assert where(team['alice'], path).status_code in (403, 404), path
  # the image viewer's endpoint sends there
  file = team['carol'].get(f'/api/v1/inputs/{input_id}/file', query_string={"project": PROJECT})
  assert file.status_code == 302 and file.headers['Location'] == f"/s{ROOT}/{DATA}/sets/night/0001.png"

  # a folder input: its files, what it is, and a picture of it
  folder_id = None
  assert run('seq/a').status_code == 200
  listed = team['carol'].get('/api/v1/inputs', query_string={"project": PROJECT, "q": "seq"}).get_json()
  folder_id = next(i["id"] for i in listed["inputs"] if i["path"] == 'seq/a')
  folder = team['carol'].get(f'/api/v1/inputs/{folder_id}', query_string={"project": PROJECT}).get_json()
  assert folder["is_folder"] is True and [f["name"] for f in folder["files"]] == ['f1.png', 'f2.png', 'notes.txt']
  assert folder["files"][0]["url"] == f"/s{ROOT}/{DATA}/sets/seq/a/f1.png"
  assert folder["folder"]["kind"] == 'images' and folder["folder"]["count"] == 2 and folder["folder"]["cover"] in ('f1.png', 'f2.png')
  shown = thumbnail(team['carol'], folder_id)
  assert shown.status_code == 200 and json.loads(shown.headers['X-QABoard-Folder'])["frames"] == ['f1.png', 'f2.png']
  # its frames by their place in it, for who reads the project
  frame = lambda who, n: who.get(f'/api/v1/inputs/{folder_id}/thumbnail', query_string={"project": PROJECT, "frame": n})
  assert frame(team['carol'], 1).status_code == 200 and frame(team['carol'], 2).status_code == 404
  assert frame(team['dave'], 1).status_code in (401, 403, 404) and frame(team['dave'], 1).mimetype != 'image/jpeg'

  # "Check files": asked where they are, none is downloaded for it
  assert run('night/gone.png').status_code == 200
  checked = team['bob'].post('/api/v1/inputs/check-files', query_string={"project": PROJECT}, json={}).get_json()
  assert checked["missing"] == 1 and checked["found"] >= 3, checked

  # once the bucket is disconnected, the inputs are names again
  bucket_id = team['alice'].get('/api/v1/project/storage', query_string={"scope": PROJECT}).get_json()["buckets"][0]["id"]
  assert team['alice'].delete(f'/api/v1/project/storage/{bucket_id}', query_string={"scope": PROJECT}).status_code == 200
  assert where(team['carol'], f"{ROOT}/{DATA}/sets/night/0001.png").status_code in (403, 404)


def test_inputs_of_a_new_project_show_at_once(team, s3):
  """Each server process keeps the list of projects for minutes: one that doesn't know the bucket's project yet reads it again"""
  import time
  from backend.api import files
  assert connect(team['alice']).status_code == 200
  asked = lambda client: client.get('/api/v1/files/object', query_string={"path": f"{ROOT}/{DATA}/sets/night/0001.png"}).status_code  # noqa: E731
  for name, status in (('carol', (302,)), ('dave', (403, 404))):
    files._scope_projects.update(expires=time.monotonic() + 60, ids=())
    assert asked(team[name]) in status, name


def test_input_bucket_names_mean_one_storage(team, s3, monkeypatch):
  """Inputs are named s3://bucket/key, which doesn't say the storage: a name is one bucket on a server"""
  assert connect(team['alice']).status_code == 200
  monkeypatch.setenv('QABOARD_BUCKET_ENDPOINTS', 'https://minio.example.com')
  from backend import buckets
  monkeypatch.setattr(buckets, 'check', lambda *args, **kwargs: {"ok": True, "at": "now", "steps": []})
  other = team['root'].post('/api/v1/project/storage', json={"scope": "other/", **KEYS, "provider": "s3", "endpoint": "https://minio.example.com", "prefix": ""})
  assert other.status_code == 409 and 'another storage' in other.get_json()["error"], other.get_json()
  # for runs' files, the name can be anyone's: they are found by their run
  assert team['root'].post('/api/v1/project/storage', json={"scope": "other/", **KEYS, "provider": "s3", "endpoint": "https://minio.example.com", "prefix": "", "purposes": ["runs"]}).status_code == 200


def test_files_are_signed_with_a_bucket_the_reader_has_a_right_to(team, s3):
  """Two projects reach the same files with their own credentials: nobody reads with the other's"""
  assert connect(team['alice']).status_code == 200
  where = lambda who, path: who.get('/api/v1/files/object', query_string={"path": path})
  path = f"{ROOT}/{DATA}/sets/night/0001.png"
  assert where(team['dave'], path).status_code in (401, 403, 404)
  # everyone's bucket, for all of the storage's bucket, with other credentials
  everyone = team['root'].post('/api/v1/project/storage', json={"scope": "*", **KEYS, "prefix": "", "access_key_id": "AKIAEVERYONE"})
  assert everyone.status_code == 200, everyone.get_json()
  # dave doesn't read alice's project: its bucket (the most specific for this file) doesn't sign for him
  assert 'AKIAEVERYONE' in where(team['dave'], path).headers['Location']
  assert 'AKIAEXAMPLE' in where(team['carol'], path).headers['Location']
  assert 'AKIAEVERYONE' in where(team['carol'], f"{ROOT}/{DATA}/private/secret.png").headers['Location']
  # `qa`, for a project: with the project's most specific bucket
  signed = team['carol'].get('/api/v1/input-buckets/input', query_string={"project": PROJECT, "database": DATABASE, "path": "night/0001.png"}).get_json()
  assert all('AKIAEXAMPLE' in f["url"] for f in signed["files"]), signed
  # who isn't signed in reads nothing of a bucket for everyone
  assert team['root'].application.test_client().get('/api/v1/files/object', query_string={"path": path}).status_code in (401, 403, 404)


def test_a_sites_sidecars_come_with_the_input(team, s3, monkeypatch):
  """QABOARD_INPUT_SIDECARS, as qa and the server read it locally: sidecars in another folder, never outside the database"""
  monkeypatch.setenv('QABOARD_INPUT_SIDECARS', '{".png": ["{stem}/{stem}.cde", "calib/*.json", "../../private/*.png"]}')
  for key in ('sets/night/0001/0001.cde', 'sets/night/calib/a.json', 'sets/night/calib/deeper/b.json', 'sets/night/0001/other.cde'):
    s3.put_object(Bucket=DATA, Key=key, Body=b'x')
  assert connect(team['alice']).status_code == 200
  answer = team['bob'].get('/api/v1/input-buckets/input', query_string={"project": PROJECT, "database": DATABASE, "path": "night/0001.png"}).get_json()
  assert [f["path"] for f in answer["files"]] == ['night/0001.metadata.yaml', 'night/0001.png', 'night/0001/0001.cde', 'night/calib/a.json']
  assert answer["is_folder"] is False
