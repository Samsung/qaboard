"""
Buckets projects bring (backend/buckets.py, docs/design/bring-your-own-bucket.md): connecting one from the project's
Admin → Storage, runs that send their big files there, reading, listing and deleting them. S3 is moto's.
"""
import hashlib
from types import SimpleNamespace

import boto3
import pytest
import requests
from moto import mock_aws

from .conftest import new_token, bearer
from .test_access import team, ingest, PROJECT, SHA  # noqa: F401 (fixtures)
from .test_admin_cli import events

BUCKET = 'team-results'
REGION = 'eu-west-1'
KEYS = {"provider": "aws", "bucket": BUCKET, "prefix": "qaboard", "region": REGION,
        "credentials": "keys", "access_key_id": "AKIAEXAMPLE", "secret_access_key": "very-secret"}
BIG = b'x' * 2048


@pytest.fixture
def s3(monkeypatch, tmp_path):
  """A fake S3 with a bucket, a server that takes uploads in a folder of its own, and files of 1 KiB or more in buckets"""
  from backend import buckets, config, locations
  storage = tmp_path / "storage"
  storage.mkdir()
  monkeypatch.setattr(config, "storage_roots", [storage])
  monkeypatch.setattr(config, "upload_root", storage)
  monkeypatch.setenv('QABOARD_INLINE_MAX', '1024')
  monkeypatch.setenv('QABOARD_BUCKET_CACHE_DIR', str(tmp_path / "cache"))
  for name in ('QABOARD_PROJECT_BUCKETS', 'QABOARD_BUCKET_ENDPOINTS'):
    monkeypatch.delenv(name, raising=False)
  locations.invalidate()
  buckets.invalidate()
  buckets._clients.clear()
  with mock_aws():
    client = boto3.client('s3', region_name=REGION, aws_access_key_id='test', aws_secret_access_key='test')
    client.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION})
    yield client
  locations.invalidate()
  buckets.invalidate()
  buckets._clients.clear()


def connect(client, scope=PROJECT, **body):
  return client.post('/api/v1/project/storage', json={"scope": scope, **KEYS, **body})


def storage(client, scope=PROJECT):
  response = client.get('/api/v1/project/storage', query_string={"scope": scope})
  assert response.status_code == 200, response.get_json()
  return response.get_json()


def keys(s3):
  return sorted(item['Key'] for item in s3.list_objects_v2(Bucket=BUCKET).get('Contents') or [])


def start_run(client, token, **extra):
  response = ingest(client, headers=bearer(token), storage="upload", is_pending=True, is_running=True, **extra)
  assert response.status_code == 200, response.get_json()
  return response.get_json()


def plan(client, token, run_id, files):
  return client.post(f'/api/v1/output/{run_id}/upload-plan', json={"files": files}, headers=bearer(token))


def described(path, content):
  return {"path": path, "size": len(content), "sha256": hashlib.sha256(content).hexdigest()}


def test_owners_connect_a_bucket_and_secrets_never_come_back(team, s3):
  from backend import encryption
  from backend.models import Bucket
  before = storage(team['alice'])
  assert before["buckets"] == [] and before["effective"] is None and before["can_manage"] is True
  assert before["server"]["policy"] == 'owners' and before["server"]["inline_max"] == 1024
  # developers and viewers don't see or change where the project's files go
  for name in ('bob', 'carol', 'dave'):
    assert team[name].get('/api/v1/project/storage', query_string={"scope": PROJECT}).status_code in (403, 404), name
    assert connect(team[name]).status_code in (403, 404), name

  response = connect(team['alice'])
  assert response.status_code == 200, response.get_json()
  answer = response.get_json()
  assert answer["saved"] is True and answer["test"]["ok"] is True
  assert [step["id"] for step in answer["test"]["steps"]] == ['connect', 'write', 'read', 'list', 'delete']
  assert answer["effective"] == {"url": f"s3://{BUCKET}/qaboard/", "scope": PROJECT, "inherited": False, "inline_max": 1024, "max_file_size": 5 * 1024 ** 3}
  # the test left nothing in the bucket
  assert keys(s3) == []
  bucket = answer["buckets"][0]
  assert bucket["url"] == f"s3://{BUCKET}/qaboard/" and bucket["enabled"] is True and bucket["has_secret"] is True
  assert bucket["access_key_id"] == "AKIAEXAMPLE" and bucket["created_by"] == 'alice'
  assert "very-secret" not in response.get_data(as_text=True)
  assert "very-secret" not in team['alice'].get('/api/v1/project/storage', query_string={"scope": PROJECT}).get_data(as_text=True)
  # the policy to paste: the files under the prefix, nothing else
  statements = bucket["policy"]["Statement"]
  assert statements[0]["Resource"] == f"arn:aws:s3:::{BUCKET}/qaboard/*"
  assert statements[0]["Action"] == ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"]
  assert statements[1]["Condition"] == {"StringLike": {"s3:prefix": ["qaboard/*"]}}
  # encrypted in the database, and part of key rotations
  row = Bucket.query.one()
  assert "very-secret" not in row.secret_encrypted and encryption.decrypt(row.secret_encrypted) == "very-secret"
  assert [s.kind for s in encryption.stored_secrets() if s.kind == 'bucket'] == ['bucket']
  # in the project's audit log, without the secret
  created = [e for e in events() if e.action == 'bucket.create']
  assert len(created) == 1 and created[0].project_id == PROJECT and created[0].actor_label == 'alice'
  assert "very-secret" not in str(created[0].meta)
  # the same bucket twice
  assert connect(team['alice']).status_code == 409


def test_a_bucket_that_fails_its_test_is_not_saved(team, s3):
  response = connect(team['alice'], bucket='not-a-bucket-of-ours')
  assert response.status_code == 422
  answer = response.get_json()
  assert answer["saved"] is False and answer["reason"] == 'test_failed'
  failed = answer["test"]["steps"][-1]
  assert failed["id"] == 'write' and failed["ok"] is False and 'NoSuchBucket' in failed["error"] and failed["hint"]
  assert storage(team['alice'])["buckets"] == []
  # only testing never saves
  response = connect(team['alice'], dry_run=True)
  assert response.status_code == 200 and response.get_json() == {"saved": False, "test": response.get_json()["test"]}
  assert response.get_json()["test"]["ok"] is True and storage(team['alice'])["buckets"] == []


@pytest.mark.parametrize("body, message", [
  ({"bucket": "s3://team-results"}, "bucket's name"),
  ({"bucket": "UPPER"}, "bucket's name"),
  ({"prefix": "../other"}, "prefix"),
  ({"region": ""}, "region"),
  ({"endpoint": "https://s3.example.com"}, "needs no endpoint"),
  ({"provider": "s3", "endpoint": "http://169.254.169.254"}, "QABOARD_BUCKET_ENDPOINTS"),
  ({"provider": "s3", "endpoint": "https://minio.example.com/path"}, "endpoint"),
  ({"provider": "r2"}, "endpoint is missing"),
  ({"credentials": "server"}, "administrators"),
  ({"credentials": "role", "role_arn": "qaboard"}, "ARN"),
  ({"secret_access_key": ""}, "secret access key"),
  ({"inline_max": -1}, "inline_max"),
  ({"inline_max": 10**9}, "above the server's"),
  ({"max_file_size": 6 * 1024 ** 3}, "max_file_size"),
  ({"max_file_size": 0}, "max_file_size"),
  ({"checksums": "yes"}, "checksums"),
])
def test_settings_are_checked(team, s3, body, message):
  response = connect(team['alice'], **body)
  assert response.status_code in (400, 403), response.get_json()
  assert message in response.get_json()["error"]
  assert storage(team['alice'])["buckets"] == []


def test_only_endpoints_admins_listed(team, s3, monkeypatch):
  from backend import buckets
  monkeypatch.setenv('QABOARD_BUCKET_ENDPOINTS', 'https://minio.example.com, https://ACCOUNT.r2.cloudflarestorage.com/')
  assert buckets.allowed_endpoints() == ['https://minio.example.com', 'https://account.r2.cloudflarestorage.com']
  assert storage(team['alice'])["server"]["endpoints"] == buckets.allowed_endpoints()
  response = team['alice'].post('/api/v1/project/storage/preview', json={"scope": PROJECT, **KEYS, "provider": "s3", "endpoint": "https://minio.example.com"})
  assert response.status_code == 200, response.get_json()
  response = team['alice'].post('/api/v1/project/storage/preview', json={"scope": PROJECT, **KEYS, "provider": "s3", "endpoint": "https://other.example.com"})
  assert response.status_code == 400 and response.get_json()["reason"] == 'endpoint_not_allowed'
  # "*": public HTTPS endpoints only, never the server's own network
  monkeypatch.setenv('QABOARD_BUCKET_ENDPOINTS', '*')
  addresses = {'internal.example.com': '10.0.0.8', 's3.example.com': '93.184.216.34', 'metadata.example.com': '169.254.169.254'}
  with monkeypatch.context() as patched:
    patched.setattr(buckets, 'socket', SimpleNamespace(getaddrinfo=lambda host, port: [(None, None, None, None, (addresses[host], 0))]))
    assert buckets.check_endpoint('https://s3.example.com') == 'https://s3.example.com'
    for endpoint in ('https://internal.example.com', 'https://metadata.example.com', 'http://s3.example.com'):
      with pytest.raises(buckets.BucketError):
        buckets.check_endpoint(endpoint)


def test_who_connects_buckets_is_the_servers_choice(team, s3, monkeypatch):
  monkeypatch.setenv('QABOARD_PROJECT_BUCKETS', 'admins')
  response = connect(team['alice'])
  assert response.status_code == 403 and response.get_json()["reason"] == 'admins_only'
  assert storage(team['alice'])["can_manage"] is False
  assert connect(team['root']).status_code == 200
  # off: connected buckets take no new runs
  from backend import buckets
  monkeypatch.setenv('QABOARD_PROJECT_BUCKETS', 'off')
  assert buckets.for_project(PROJECT) is None
  for name in ('alice', 'root'):
    assert connect(team[name], prefix='other').get_json()["reason"] == 'buckets_off'
    assert storage(team[name])["can_manage"] is False


def test_roles_get_an_external_id_per_scope(team, s3):
  role = {"scope": PROJECT, **KEYS, "credentials": "role", "role_arn": "arn:aws:iam::123456789012:role/qaboard"}
  first = team['alice'].post('/api/v1/project/storage/preview', json=role).get_json()
  again = team['alice'].post('/api/v1/project/storage/preview', json=role).get_json()
  other = team['root'].post('/api/v1/project/storage/preview', json={**role, "scope": "group/other"}).get_json()
  assert first["external_id"].startswith('qaboard-') and first["external_id"] == again["external_id"] != other["external_id"]
  # before the role exists: the trust policy to create it with
  early = team['alice'].post('/api/v1/project/storage/preview', json={**role, "role_arn": ""}).get_json()
  assert early["external_id"] == first["external_id"] and early["trust_policy"] == first["trust_policy"]
  assert team['alice'].post('/api/v1/project/storage', json={**role, "role_arn": ""}).status_code == 400
  condition = first["trust_policy"]["Statement"][0]["Condition"]
  assert condition == {"StringEquals": {"sts:ExternalId": first["external_id"]}}


def test_groups_and_everyones_buckets_are_the_admins(team, s3):
  assert connect(team['alice'], scope='group/').status_code == 403
  assert connect(team['alice'], scope='*').status_code == 403
  assert connect(team['root'], scope='group/', prefix='shared').status_code == 200
  # the project inherits it...
  effective = storage(team['alice'])["effective"]
  assert effective["url"] == f"s3://{BUCKET}/shared/" and effective["scope"] == 'group/' and effective["inherited"] is True
  # ...until it connects its own: the most specific one takes its new runs
  assert connect(team['alice']).status_code == 200
  assert storage(team['alice'])["effective"]["url"] == f"s3://{BUCKET}/qaboard/"
  listing = team['root'].get('/api/v1/admin/buckets').get_json()["buckets"]
  assert sorted(b["scope"] for b in listing) == ['group/', PROJECT]
  assert team['alice'].get('/api/v1/admin/buckets').status_code == 403


def test_runs_send_big_files_to_the_bucket_and_the_server_keeps_the_index(team, s3):
  from backend.database import db_session
  from backend.models import Output
  assert connect(team['alice']).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  output = db_session.get(Output, run["id"])
  folder = output.output_dir
  assert output.storage_url.startswith(f"s3://{BUCKET}/qaboard/{PROJECT}/-/{SHA[:2]}/{SHA[2:]}/output/") and output.storage_url.endswith('/')

  small = b'small'
  files = [described('plots/big.bin', BIG), described('small.txt', small), described('log.txt', BIG), described('metrics.json', BIG)]
  response = plan(team['bob'], token, run["id"], files)
  assert response.status_code == 200, response.get_json()
  answer = response.get_json()
  # only the big file that isn't part of the index
  assert answer["direct"] is True and answer["min_size"] == 1024 and list(answer["files"]) == ['plots/big.bin']
  signed = answer["files"]['plots/big.bin']
  assert 'x-amz-checksum-sha256' in signed["headers"]
  # its size and SHA-256 are part of what is signed
  assert 'content-length' in signed["url"] and 'x-amz-checksum-sha256' in signed["url"]
  assert requests.put(signed["url"], data=BIG, headers=signed["headers"]).status_code == 200
  key = f"qaboard/{output.storage_url.split('/qaboard/', 1)[1]}plots/big.bin"
  assert keys(s3) == [key]
  # the rest goes to the server, as before
  for path, content in (('small.txt', small), ('log.txt', b'the log\n')):
    assert team['bob'].put(f'/api/v1/output/{run["id"]}/files/{path}', data=content, headers=bearer(token)).status_code == 200
  assert (folder / 'small.txt').read_bytes() == small and not (folder / 'plots').exists()

  # a client from before buckets sends everything to the server: big files are passed on, not kept
  response = team['bob'].put(f'/api/v1/output/{run["id"]}/files/old-client.bin', data=BIG, headers=bearer(token))
  assert response.status_code == 200, response.get_json()
  assert not (folder / 'old-client.bin').exists() and key.replace('plots/big.bin', 'old-client.bin') in keys(s3)

  # when it ends, the server measures what the bucket has: not what the client says
  assert ingest(team['bob'], headers=bearer(token), storage="upload", is_pending=False, data={"storage_bucket": 1}).status_code == 200
  db_session.remove()
  output = db_session.get(Output, run["id"])
  assert output.data["storage_bucket"] == 2 * len(BIG) and output.data["storage_bucket_files"] == 2
  # finished runs don't change
  assert plan(team['bob'], token, run["id"], files).get_json()["reason"] == 'not_running'


def test_plans_are_for_who_can_send_the_projects_results(team, s3, client):
  assert connect(team['alice']).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  files = [described('big.bin', BIG)]
  assert client.post(f'/api/v1/output/{run["id"]}/upload-plan', json={"files": files}).status_code in (401, 403, 404)
  assert plan(team['carol'], new_token(team['carol'])["token"], run["id"], files).status_code == 403
  assert plan(team['dave'], new_token(team['dave'])["token"], run["id"], files).status_code in (403, 404)
  for bad in ('../escape.bin', '/etc/passwd', 'a/../../b', '.qaboard-upload-x'):
    assert plan(team['bob'], token, run["id"], [described(bad, BIG)]).status_code == 400, bad
  assert plan(team['bob'], token, run["id"], [{"path": "a.bin", "size": -1}]).status_code == 400
  assert plan(team['bob'], token, run["id"], [{"path": "a.bin", "size": 2048, "sha256": "nope"}]).status_code == 400
  # too big for one request to the bucket: said per file, the others are planned
  from backend import buckets
  answer = plan(team['bob'], token, run["id"], [{"path": "huge.bin", "size": buckets.MAX_OBJECT_SIZE + 1}, *files]).get_json()
  assert list(answer["files"]) == ['big.bin'] and answer["refused"]["huge.bin"]["reason"] == 'too_large'


def test_owners_choose_the_largest_file_and_runs_are_told_why(team, s3):
  """Most huge files are there by mistake (core dumps): refused with what to do, not stored, and never on the server instead"""
  assert connect(team['alice'], max_file_size=4096).status_code == 200
  assert storage(team['alice'])["buckets"][0]["max_file_size"] == 4096
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  answer = plan(team['bob'], token, run["id"], [{"path": "core.12345", "size": 5000}, described('big.bin', BIG)]).get_json()
  assert list(answer["files"]) == ['big.bin'] and answer["max_file_size"] == 4096
  refused = answer["refused"]["core.12345"]
  assert refused["reason"] == 'too_large' and refused["max_file_size"] == 4096
  for words in ("core.12345 is 4.9 KB", "up to 4 KB", "core dump", "Admin → Storage"):
    assert words in refused["error"], words
  # clients that don't ask first get the same answer, before the server takes the file
  response = team['bob'].put(f'/api/v1/output/{run["id"]}/files/core.12345', data=b'x' * 5000, headers=bearer(token))
  assert response.status_code == 413 and response.get_json()["reason"] == 'too_large' and "core.12345 is 4.9 KB" in response.get_json()["error"]
  assert keys(s3) == []
  # owners raise it without entering the key again
  bucket = storage(team['alice'])["buckets"][0]
  assert team['alice'].post('/api/v1/project/storage', json={"scope": PROJECT, "id": bucket["id"], "max_file_size": 8192}).status_code == 200
  from backend import buckets
  buckets.invalidate()
  assert list(plan(team['bob'], token, run["id"], [{"path": "core.12345", "size": 5000}]).get_json()["files"]) == ['core.12345']


def test_by_default_the_bucket_takes_everything_but_the_runs_index(team, s3, monkeypatch):
  monkeypatch.delenv('QABOARD_INLINE_MAX')
  assert connect(team['alice']).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  files = [described(path, b'{}') for path in ('notes.txt', 'plots/a.png', 'log.txt', 'metrics.json', 'manifest.outputs.json', 'run.json', 'series.jsonl')]
  answer = plan(team['bob'], token, run["id"], [*files, described('empty.txt', b'')]).get_json()
  assert answer["min_size"] == 0 and sorted(answer["files"]) == ['empty.txt', 'notes.txt', 'plots/a.png']


def test_projects_without_a_bucket_say_so_once(team, s3):
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  assert plan(team['bob'], token, run["id"], []).get_json() == {"direct": False}
  from backend.database import db_session
  from backend.models import Output
  assert db_session.get(Output, run["id"]).storage_url is None
  # and their big files stay on the server
  assert team['bob'].put(f'/api/v1/output/{run["id"]}/files/big.bin', data=BIG, headers=bearer(token)).status_code == 200
  assert keys(s3) == []


def uploaded_run(team, s3, files=(('plots/big.bin', BIG), ('other.bin', BIG + b'y'))):
  """A finished run with files in the project's bucket: (the Output's id, its folder, its files' key prefix)"""
  from backend.database import db_session
  from backend.models import Output
  assert connect(team['alice']).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  answer = plan(team['bob'], token, run["id"], [described(path, content) for path, content in files]).get_json()
  for path, content in files:
    assert requests.put(answer["files"][path]["url"], data=content, headers=answer["files"][path]["headers"]).status_code == 200
  import json
  manifest = json.dumps({path: {"st_size": len(content)} for path, content in files}).encode()
  for path, content in (('notes.txt', b'notes'), ('manifest.outputs.json', manifest)):
    assert team['bob'].put(f'/api/v1/output/{run["id"]}/files/{path}', data=content, headers=bearer(token)).status_code == 200
  assert ingest(team['bob'], headers=bearer(token), storage="upload", is_pending=False).status_code == 200
  db_session.remove()
  output = db_session.get(Output, run["id"])
  return run["id"], output.output_dir, output.storage_url.split(f"s3://{BUCKET}/", 1)[1]


def test_files_in_the_bucket_are_read_like_the_servers(team, s3, client):
  run_id, folder, prefix = uploaded_run(team, s3)
  # who can't see the project gets nothing: the same check as for the server's files
  path = f"{folder}/plots/big.bin"
  assert client.get('/api/v1/files/object', query_string={"path": path}).status_code == 401
  assert team['dave'].get('/api/v1/files/object', query_string={"path": path}).status_code == 403
  response = team['carol'].get('/api/v1/files/object', query_string={"path": path})
  assert response.status_code == 302
  assert requests.get(response.headers['Location']).content == BIG
  # for nginx: an internal redirect, with a URL for the request's method
  response = team['carol'].get('/api/v1/files/object', environ_overrides={"QABOARD_ORIGINAL_URI": f"/s{path}", "QABOARD_ORIGINAL_METHOD": "HEAD"})
  assert response.status_code == 200 and response.headers['X-Accel-Redirect'] == '/__qaboard/object'
  assert 'Cache-Control' not in response.headers and response.headers['Content-Type'] == 'application/octet-stream'
  # (signed for HEAD: a URL signed for GET would be refused)
  assert response.headers['X-QABoard-Object-URL'].startswith(f"https://{BUCKET}.s3.") and 'big.bin?' in response.headers['X-QABoard-Object-URL']
  # outside a run that uses a bucket: nothing to find
  assert team['carol'].get('/api/v1/files/object', query_string={"path": f"{folder.parent}/elsewhere.bin"}).status_code == 404
  assert team['carol'].get('/api/v1/files/object', query_string={"path": str(folder)}).status_code == 404

  # the file browser lists both
  listing = team['carol'].get(f'/s{folder}/', headers={"Accept": "application/json"}).get_json()
  entries = {entry["name"]: entry for entry in listing["entries"]}
  assert entries["notes.txt"].get("storage") is None and entries["other.bin"]["storage"] == 'bucket' and entries["other.bin"]["size"] == len(BIG) + 1
  assert entries["plots"] == {"name": "plots", "type": "directory", "storage": "bucket"}
  listing = team['carol'].get(f'/s{folder}/plots/', headers={"Accept": "application/json"}).get_json()
  assert [(entry["name"], entry["storage"]) for entry in listing["entries"]] == [("big.bin", "bucket")]
  assert team['carol'].get(f'/s{folder}/nothing/', headers={"Accept": "application/json"}).status_code == 404

  # the server's own readers get a copy, kept while the object doesn't change
  from backend import bucket_files
  with client.application.test_request_context():
    copy = bucket_files.local_copy(path)
    assert copy.read_bytes() == BIG and copy.suffix == '.bin' and bucket_files.local_copy(path) == copy
    from backend import buckets
    with pytest.raises(buckets.BucketError) as error:
      bucket_files.local_copy(f"{folder}/missing.bin")
    assert error.value.status == 404


def test_the_image_server_reads_bucket_images_with_requests_it_signs(team, s3, client, monkeypatch):
  """Cantaloupe asks where an image is without a user (services/cantaloupe/delegates.rb, backend/image_server.py)"""
  import time
  from urllib.parse import quote
  from backend import image_server
  run_id, folder, prefix = uploaded_run(team, s3)
  path, url, key = f"{folder}/plots/big.bin", '/api/v1/files/image-server', 'image-server-secret-for-tests'
  signed = {"path": path, "expires": str(int(time.time()) + 900)}
  signed["signature"] = image_server.signature(key, path, int(signed["expires"]))
  # without the secret, the server refuses them all: the image server reads the storage only
  monkeypatch.delenv('QABOARD_IMAGE_SERVER_SECRET', raising=False)
  assert client.get(url, query_string=signed).status_code == 403
  # a secret anyone could guess is ignored
  monkeypatch.setenv('QABOARD_IMAGE_SERVER_SECRET', 'short')
  assert client.get(url, query_string={**signed, "signature": image_server.signature('short', path, int(signed["expires"]))}).status_code == 403

  monkeypatch.setenv('QABOARD_IMAGE_SERVER_SECRET', key)
  # no user, a private project: the signature is what lets it through (nginx checked the user on /iiif/)
  response = client.get(url, query_string=signed)
  assert response.status_code == 302 and response.headers['Cache-Control'] == 'no-store'
  assert requests.get(response.headers['Location']).content == BIG
  # signed for the method Cantaloupe uses: HEAD first, then ranged GETs
  head = client.head(url, query_string=signed)
  assert head.status_code == 302 and head.headers['Location'] != response.headers['Location']
  assert 'response-content-type' not in head.headers['Location'] and 'response-content-type' in response.headers['Location']
  assert requests.get(response.headers['Location'], headers={"Range": "bytes=10-19"}).content == BIG[10:20]

  # what isn't signed with the secret, for this path, for now, is refused
  refused = [
    {"path": path},
    {**signed, "path": f"{folder}/other.bin"},
    {**signed, "signature": "0" * 64},
    {**signed, "signature": image_server.signature('another-secret-of-length', path, int(signed["expires"]))},
    image_server.sign(path, now=time.time() - 1000),
    # longer than the server accepts
    image_server.sign(path, lifetime=image_server.MAX_LIFETIME + 60),
    {**signed, "expires": "soon"},
  ]
  for query in refused:
    assert client.get(url, query_string=query).status_code == 403, query
  # a user's credentials are no signature
  assert team['carol'].get(url, query_string={"path": path}).status_code == 403
  # only files of runs in buckets
  assert client.get(url, query_string=image_server.sign(f"{folder.parent}/elsewhere.bin")).status_code == 404
  assert client.get(url, query_string=image_server.sign(str(folder))).status_code == 404
  assert client.get(url, query_string=image_server.sign('relative/big.bin')).status_code == 400
  # in a run's folder but not in the bucket: the bucket says so, and Cantaloupe with it (404; 403 from storages that
  # don't let our credentials list, and from moto here)
  response = client.get(url, query_string=image_server.sign(f"{folder}/missing.bin"))
  assert response.status_code == 302 and requests.get(response.headers['Location']).status_code in (403, 404)

  # Who sees the image is nginx's check on /iiif/ (snippets/qaboard-iiif-auth.conf): for a file that is only in the
  # bucket, the same answers as for the server's files, from the path alone
  iiif = {"QABOARD_ORIGINAL_URI": f"/iiif/2/{quote(path.lstrip('/'), safe='')}/0,0,512,512/max/0/default.jpg"}
  assert not (folder / 'plots/big.bin').exists()
  assert client.get('/api/v1/files/authorize', environ_overrides=iiif).status_code == 401
  assert team['dave'].get('/api/v1/files/authorize', environ_overrides=iiif).status_code == 403
  assert team['carol'].get('/api/v1/files/authorize', environ_overrides=iiif).status_code == 204


def test_another_projects_bucket_never_serves_a_runs_files(team, s3):
  """Runs say a URL: it is only looked up among the buckets of their own project"""
  from backend import buckets
  run_id, folder, prefix = uploaded_run(team, s3)
  storage_url = f"s3://{BUCKET}/{prefix}"
  assert buckets.of_url(storage_url, PROJECT).scope == PROJECT
  # someone connects the same URL, more precisely, for a project of theirs
  assert connect(team['root'], scope='group/theirs', prefix=prefix.rstrip('/')).status_code == 200
  buckets.invalidate()
  assert buckets.of_url(storage_url, PROJECT).scope == PROJECT
  assert buckets.of_url(storage_url, 'group/other') is None


def test_deleting_runs_deletes_their_files_in_the_bucket(team, s3):
  from backend.database import db_session
  from backend.models import Output
  run_id, folder, prefix = uploaded_run(team, s3)
  assert len(keys(s3)) == 2
  db_session.remove()
  output = db_session.get(Output, run_id)
  output.delete(soft=True, ignore=['other.*'])
  db_session.commit()
  assert keys(s3) == [f"{prefix}other.bin"] and output.data["storage_bucket"] == len(BIG) + 1
  output.delete(soft=False)
  db_session.commit()
  assert keys(s3) == [] and output.data["storage_bucket"] == 0 and 'bucket_left' not in output.data


def test_buckets_qaboard_may_not_delete_from_keep_their_files(team, s3):
  from backend.database import db_session
  from backend.models import Bucket, Output
  run_id, folder, prefix = uploaded_run(team, s3)
  bucket = storage(team['alice'])["buckets"][0]
  response = connect(team['alice'], id=bucket["id"], delete=False, secret_access_key=None)
  assert response.status_code == 200, response.get_json()
  saved = response.get_json()["bucket"]
  assert saved["delete"] is False and "s3:DeleteObject" not in saved["policy"]["Statement"][0]["Action"]
  assert [step["id"] for step in response.get_json()["test"]["steps"]] == ['connect', 'write', 'read', 'list']
  db_session.remove()
  output = db_session.get(Output, run_id)
  output.delete(soft=False)
  db_session.commit()
  assert len(keys(s3)) == 2 and "doesn't delete" in output.data["bucket_left"] and output.deleted is not False
  assert Bucket.query.count() == 1


def test_runs_that_start_again_leave_nothing_of_their_previous_attempt(team, s3):
  run_id, folder, prefix = uploaded_run(team, s3)
  assert len(keys(s3)) == 2
  token = new_token(team['bob'])["token"]
  again = start_run(team['bob'], token)
  assert again["id"] == run_id and keys(s3) == []


def test_changing_buckets_keeps_the_old_one_to_read_its_runs(team, s3):
  from backend import buckets
  run_id, folder, prefix = uploaded_run(team, s3)
  s3.create_bucket(Bucket='team-results-2', CreateBucketConfiguration={"LocationConstraint": REGION})
  first = storage(team['alice'])["buckets"][0]
  # what runs say can't change under them
  response = connect(team['alice'], id=first["id"], bucket='team-results-2', secret_access_key=None)
  assert response.status_code == 400 and "can't change" in response.get_json()["error"]
  # a second bucket takes over the new runs
  assert connect(team['alice'], bucket='team-results-2').status_code == 200
  state = storage(team['alice'])
  assert [(b["bucket"], b["enabled"], b["runs"]) for b in state["buckets"]] == [('team-results-2', True, 0), (BUCKET, False, 1)]
  assert state["effective"]["url"] == 's3://team-results-2/qaboard/'
  assert buckets.of_url(f"s3://{BUCKET}/{prefix}", PROJECT).name == BUCKET
  # the old one can't be forgotten by mistake while runs are in it
  response = team['alice'].delete(f'/api/v1/project/storage/{first["id"]}', query_string={"scope": PROJECT})
  assert response.status_code == 409 and response.get_json()["reason"] == 'has_runs'
  assert team['alice'].delete(f'/api/v1/project/storage/{first["id"]}', query_string={"scope": PROJECT, "force": "1"}).status_code == 200
  # nothing was deleted in the bucket
  assert len(keys(s3)) == 2
  # stopping the new one: the server's storage takes the new runs again
  second = storage(team['alice'])["buckets"][0]
  response = team['alice'].post(f'/api/v1/project/storage/{second["id"]}', json={"scope": PROJECT, "enabled": False})
  assert response.status_code == 200 and response.get_json()["effective"] is None
  actions = [e.action for e in events() if e.action.startswith('bucket.')]
  assert actions.count('bucket.create') == 2 and 'bucket.delete' in actions and 'bucket.update' in actions


def test_secrets_stay_when_the_form_doesnt_send_them(team, s3):
  from backend import encryption
  from backend.models import Bucket
  assert connect(team['alice']).status_code == 200
  bucket = storage(team['alice'])["buckets"][0]
  response = team['alice'].post('/api/v1/project/storage', json={"scope": PROJECT, "id": bucket["id"], "inline_max": 0})
  assert response.status_code == 200, response.get_json()
  assert response.get_json()["bucket"]["inline_max"] == 0 and encryption.decrypt(Bucket.query.one().secret_encrypted) == "very-secret"
  # but another access key needs its secret
  response = team['alice'].post('/api/v1/project/storage', json={"scope": PROJECT, "id": bucket["id"], "access_key_id": "AKIAOTHER"})
  assert response.status_code == 400 and "secret access key is missing" in response.get_json()["error"]
  # testing a saved bucket again
  response = team['alice'].post(f'/api/v1/project/storage/{bucket["id"]}', json={"scope": PROJECT, "test": True})
  assert response.status_code == 200 and response.get_json()["test"]["ok"] is True
