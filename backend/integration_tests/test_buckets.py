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
from .test_public_ids import setting  # noqa: F401 (fixture)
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
  assert [step["id"] for step in answer["test"]["steps"]] == ['connect', 'write', 'read', 'list', 'parts', 'delete']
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
  assert statements[0]["Action"] == ["s3:PutObject", "s3:GetObject", "s3:DeleteObject", "s3:AbortMultipartUpload"]
  assert statements[1]["Condition"] == {"StringLike": {"s3:prefix": ["qaboard/*"]}}
  # what big files sent in parts need: listing the unfinished ones (no prefix condition: it isn't one of its keys)
  assert statements[2] == {"Sid": "QABoardUploadsInParts", "Effect": "Allow", "Action": ["s3:ListBucketMultipartUploads"], "Resource": f"arn:aws:s3:::{BUCKET}"}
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
  ({"max_file_size": 5 * 1024 ** 4 + 1}, "max_file_size"),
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
  # with the algorithm's name: Ceph doesn't check a checksum that comes without it
  assert 'x-amz-checksum-sha256' in signed["headers"] and signed["headers"]["x-amz-sdk-checksum-algorithm"] == 'SHA256'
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

  # when it ends, the jobs worker measures what the bucket has (backend/bucket_moves.py), not the request that ends
  # it: not what the client says either
  assert ingest(team['bob'], headers=bearer(token), storage="upload", is_pending=False, data={"storage_bucket": 1}).status_code == 200
  db_session.remove()
  assert 'storage_bucket' not in db_session.get(Output, run["id"]).data
  from backend import bucket_moves
  assert bucket_moves.Mover().tick() == 1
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
  # bigger than the bucket takes: said per file, the others are planned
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


def test_files_too_large_for_the_admins_bucket_send_people_to_them(team, s3, monkeypatch):
  """The bucket of a group, or of every project: its limit isn't the project's owners' to raise"""
  token = new_token(team['bob'])["token"]
  for scope in ('group/', '*'):
    assert connect(team['root'], scope=scope, prefix=scope.strip('/*') or 'all', max_file_size=4096).status_code == 200
    run = start_run(team['bob'], token)
    why = plan(team['bob'], token, run["id"], [{"path": "core.1", "size": 5000}]).get_json()["refused"]["core.1"]["error"]
    assert "the bucket this server gives the project takes files up to 4 KB" in why, scope
    assert "QA-Board's administrators can raise the bucket's limit" in why and "owner can raise" not in why
    # what owners can do themselves, where the server lets them
    assert "a project owner can connect the project's own bucket (" in why and "/docs/storage/buckets)" in why
  monkeypatch.setenv('QABOARD_PROJECT_BUCKETS', 'admins')
  why = plan(team['bob'], token, run["id"], [{"path": "core.1", "size": 5000}]).get_json()["refused"]["core.1"]["error"]
  assert "administrators can raise" in why and "own bucket" not in why
  # once the project has its own, its owners are the ones to ask
  monkeypatch.delenv('QABOARD_PROJECT_BUCKETS')
  assert connect(team['alice'], max_file_size=4096).status_code == 200
  run = start_run(team['bob'], token)
  why = plan(team['bob'], token, run["id"], [{"path": "core.1", "size": 5000}]).get_json()["refused"]["core.1"]["error"]
  assert "the project's bucket takes" in why and "a project owner can raise the limit in Admin → Storage" in why and "administrators" not in why


def test_files_too_large_for_the_server_are_refused_before_they_are_sent(team, s3, monkeypatch):
  from backend import config
  monkeypatch.setattr(config, 'upload_max_file_size', 4096)
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  answer = plan(team['bob'], token, run["id"], [{"path": "core.1", "size": 5000}, {"path": "ok.bin", "size": 4096}, {"path": "x"}, "junk"]).get_json()
  assert answer["direct"] is False and answer["max_file_size"] == 4096 and list(answer["refused"]) == ['core.1']
  # the same words as when the file is sent
  response = team['bob'].put(f'/api/v1/output/{run["id"]}/files/core.1', data=b'x' * 5000, headers=bearer(token))
  assert response.status_code == 413 and response.get_json() == answer["refused"]["core.1"]
  assert "core.1 is 4.9 KB: this server takes files up to 4 KB" in response.get_json()["error"]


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
  from backend import config
  assert plan(team['bob'], token, run["id"], []).get_json() == {"direct": False, "max_file_size": config.upload_max_file_size}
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
  assert response.headers['X-QABoard-Object-Host'] == f"{BUCKET}.s3.{REGION}.amazonaws.com"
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


def test_large_downloads_go_straight_from_the_bucket_when_its_owners_say_so(team, s3, monkeypatch):
  from urllib.parse import parse_qs, urlsplit
  from backend import bucket_files, buckets
  files = (('plots/big.bin', BIG), ('clip.mp4', BIG), ('report.html', BIG), ('drawing.svg', BIG))
  run_id, folder, prefix = uploaded_run(team, s3, files=files)
  # files from 1 KiB, for the test (the setting is in MB)
  setting = bucket_files.redirect_min_bytes
  monkeypatch.setattr(bucket_files, 'redirect_min_bytes', lambda: 1024)
  tab = {"HTTP_SEC_FETCH_MODE": "navigate", "HTTP_SEC_FETCH_DEST": "document"}

  def read(name, query='', method='GET', **headers):
    environ = {"QABOARD_ORIGINAL_URI": f"/s{folder}/{name}{query}", "QABOARD_ORIGINAL_METHOD": method, **headers}
    return team['carol'].get('/api/v1/files/object', environ_overrides=environ)

  def proxied(response):
    return response.status_code == 200 and response.headers['X-Accel-Redirect'] == '/__qaboard/object' and 'Location' not in response.headers

  # off by default: owners know whether their users' browsers reach the storage
  assert storage(team['alice'])["buckets"][0]["redirect_downloads"] is False
  assert proxied(read('plots/big.bin', '?download', **tab))
  bucket = storage(team['alice'])["buckets"][0]
  assert team['alice'].post('/api/v1/project/storage', json={"scope": PROJECT, "id": bucket["id"], "redirect_downloads": "yes"}).status_code == 400
  assert team['alice'].post('/api/v1/project/storage', json={"scope": PROJECT, "id": bucket["id"], "redirect_downloads": True}).status_code == 200
  buckets.invalidate()
  assert storage(team['alice'])["buckets"][0]["redirect_downloads"] is True
  assert storage(team['alice'])["server"]["redirect_min_bytes"] == 1024
  # (other changes keep it)
  assert team['alice'].post('/api/v1/project/storage', json={"scope": PROJECT, "id": bucket["id"], "max_file_size": 8192}).status_code == 200
  buckets.invalidate()
  assert storage(team['alice'])["buckets"][0]["redirect_downloads"] is True

  # a link opened in a tab, or downloaded: the browser goes to the bucket, with a URL signed for that file
  response = read('plots/big.bin', **tab)
  assert response.status_code == 302 and 'X-Accel-Redirect' not in response.headers and 'X-QABoard-Redirect' not in response.headers
  assert response.headers['Cache-Control'] == 'no-store' and response.headers['Referrer-Policy'] == 'no-referrer'
  location = response.headers['Location']
  assert location.startswith(f"https://{BUCKET}.s3.") and 'plots/big.bin?' in location
  signed = parse_qs(urlsplit(location).query)
  assert signed['response-content-disposition'] == ['attachment; filename="big.bin"; filename*=UTF-8\'\'big.bin']
  assert signed['response-content-type'] == ['application/octet-stream'] and int(signed['X-Amz-Expires'][0]) <= 900
  got = requests.get(location)
  assert got.content == BIG and got.headers['Content-Disposition'].startswith('attachment;')
  # some browsers' downloads say "empty"
  assert read('plots/big.bin', HTTP_SEC_FETCH_MODE='navigate', HTTP_SEC_FETCH_DEST='empty').status_code == 302
  # media opened in a tab are shown there; with ?download, saved
  assert parse_qs(urlsplit(read('clip.mp4', **tab).headers['Location']).query)['response-content-disposition'][0].startswith('inline;')
  assert parse_qs(urlsplit(read('clip.mp4', '?download', **tab).headers['Location']).query)['response-content-disposition'][0].startswith('attachment;')

  # what pages fetch (the viewers: fetch(), canvases with crossOrigin) stays on our origin: the bucket has no CORS
  assert proxied(read('plots/big.bin', HTTP_SEC_FETCH_MODE='cors', HTTP_SEC_FETCH_DEST='empty'))
  assert proxied(read('plots/big.bin', '?download', HTTP_SEC_FETCH_MODE='no-cors', HTTP_SEC_FETCH_DEST='video'))
  assert proxied(read('plots/big.bin', HTTP_SEC_FETCH_MODE='same-origin', HTTP_SEC_FETCH_DEST='empty'))
  # frames: the HTML viewer's sandbox and our CSP are for them
  assert proxied(read('plots/big.bin', HTTP_SEC_FETCH_MODE='navigate', HTTP_SEC_FETCH_DEST='iframe'))
  # HEAD, and Range requests other than navigations, are proxied
  assert proxied(read('plots/big.bin', method='HEAD', **tab))
  # what can run scripts is never sent elsewhere, even as a download
  assert proxied(read('report.html', '?download', **tab)) and proxied(read('drawing.svg', '?download'))
  # smaller files: little to save (the bucket says the size)
  monkeypatch.setattr(bucket_files, 'redirect_min_bytes', lambda: len(BIG) + 1)
  assert proxied(read('plots/big.bin', '?download', **tab))
  monkeypatch.setattr(bucket_files, 'redirect_min_bytes', lambda: 1024)
  # clients that don't say what the request is for (curl, scripts, qa: its token is in a header a redirect keeps)
  assert proxied(read('plots/big.bin'))
  assert read('plots/big.bin', '?download').status_code == 302
  # access is checked first, as always
  assert team['dave'].get('/api/v1/files/object', environ_overrides={"QABOARD_ORIGINAL_URI": f"/s{folder}/plots/big.bin?download", **tab}).status_code == 403
  # relays that ask with ?path= (the dev server's): told when to send the browser there
  response = team['carol'].get('/api/v1/files/object', query_string={"path": f"{folder}/plots/big.bin", "download": ""})
  assert response.status_code == 302 and response.headers['X-QABoard-Redirect'] == 'browser' and 'attachment' in parse_qs(urlsplit(response.headers['Location']).query)['response-content-disposition'][0]
  response = team['carol'].get('/api/v1/files/object', query_string={"path": f"{folder}/plots/big.bin"}, headers={"Sec-Fetch-Mode": "cors"})
  assert response.status_code == 302 and 'X-QABoard-Redirect' not in response.headers and 'response-content-disposition' not in response.headers['Location']

  # admins turn it off for every bucket
  monkeypatch.setattr(bucket_files, 'redirect_min_bytes', setting)
  monkeypatch.setenv('QABOARD_BUCKET_REDIRECT_MIN_MB', '0')
  assert bucket_files.redirect_min_bytes() == 0
  assert proxied(read('plots/big.bin', '?download', **tab))
  monkeypatch.setenv('QABOARD_BUCKET_REDIRECT_MIN_MB', '100')
  assert bucket_files.redirect_min_bytes() == 100 * 1024 * 1024 and proxied(read('plots/big.bin', '?download', **tab))


def test_users_html_opened_in_a_tab_gets_the_file_page(team, s3):
  """QABOARD_FRAME_HTML (services/nginx/conf.d/qaboard-files.conf): nginx knows the extensions of its mime.types, we
  decide for the active types only Python knows. Never for what pages fetch, frames, ?download, nor clients that don't
  say what the request is for"""
  run_id, folder, prefix = uploaded_run(team, s3, files=(('report.html', BIG), ('style.xsl', BIG), ('plots/big.bin', BIG)))
  tab = {"HTTP_SEC_FETCH_MODE": "navigate", "HTTP_SEC_FETCH_DEST": "document"}

  def read(name, query='', frame='on', **headers):
    environ = {"QABOARD_ORIGINAL_URI": f"/s{folder}/{name}{query}", "QABOARD_ORIGINAL_METHOD": "GET", "QABOARD_FRAME_HTML": frame, **headers}
    return team['carol'].get('/api/v1/files/object', environ_overrides=environ)

  def target(response):
    return response.status_code, response.headers.get('X-Accel-Redirect')

  for name in ('report.html', 'style.xsl'):
    response = read(name, **tab)
    assert target(response) == (200, '/__qaboard/files.html'), name
    assert response.headers['Content-Type'].startswith('text/html') and 'X-QABoard-Object-URL' not in response.headers
  assert target(read('style.xsl', frame='off', **tab)) == (200, '/__qaboard/object')
  assert target(read('style.xsl', '?download', **tab)) == (200, '/__qaboard/object')
  assert target(read('style.xsl', HTTP_SEC_FETCH_MODE='navigate', HTTP_SEC_FETCH_DEST='iframe')) == (200, '/__qaboard/object')
  assert target(read('style.xsl', HTTP_SEC_FETCH_MODE='cors', HTTP_SEC_FETCH_DEST='empty')) == (200, '/__qaboard/object')
  assert target(read('style.xsl')) == (200, '/__qaboard/object')
  # other files are files
  assert target(read('plots/big.bin', **tab)) == (200, '/__qaboard/object')
  # who can't read the file gets refused, not the page
  assert team['dave'].get('/api/v1/files/object', environ_overrides={"QABOARD_ORIGINAL_URI": f"/s{folder}/style.xsl", "QABOARD_FRAME_HTML": "on", **tab}).status_code == 403


def test_the_server_copies_files_of_buckets_up_to_a_size_once_at_a_time(team, s3, client, monkeypatch):
  import threading
  from backend import bucket_files, buckets
  run_id, folder, prefix = uploaded_run(team, s3)
  # files above the cap aren't downloaded at all: e.g. a pixel readout of a huge image
  monkeypatch.setenv('QABOARD_BUCKET_CACHE_MAX_FILE_MB', str(1000 / 1024 / 1024))
  downloads = []
  download = buckets.download_file

  def counted(*args):
    downloads.append(args[1])
    return download(*args)

  monkeypatch.setattr(buckets, 'download_file', counted)
  with client.application.test_request_context():
    with pytest.raises(buckets.BucketError) as error:
      bucket_files.local_copy(f"{folder}/plots/big.bin")
  assert error.value.status == 413 and 'QABOARD_BUCKET_CACHE_MAX_FILE_MB' in str(error.value) and downloads == []
  # never above the cache's size
  monkeypatch.setenv('QABOARD_BUCKET_CACHE_MAX_FILE_MB', '1024')
  monkeypatch.setenv('QABOARD_BUCKET_CACHE_MB', str(1000 / 1024 / 1024))
  assert bucket_files.cache_max_file_bytes() == 1000

  # one download per file: who asks meanwhile waits for it
  monkeypatch.setenv('QABOARD_BUCKET_CACHE_MB', str(3 * len(BIG) / 1024 / 1024))
  started, go_on = threading.Event(), threading.Event()

  def slow(*args):
    started.set()
    assert go_on.wait(10)
    return counted(*args)

  monkeypatch.setattr(buckets, 'download_file', slow)
  copies = []

  def read_copy():
    with client.application.test_request_context():
      copies.append(bucket_files.local_copy(f"{folder}/plots/big.bin"))

  threads = [threading.Thread(target=read_copy) for _ in range(3)]
  for thread in threads:
    thread.start()
  assert started.wait(10)
  go_on.set()
  for thread in threads:
    thread.join(10)
  assert len(copies) == 3 and len(set(copies)) == 1 and copies[0].read_bytes() == BIG and len(downloads) == 1

  # room is made before a download: the cache never holds more than its size
  monkeypatch.setenv('QABOARD_BUCKET_CACHE_MB', str(1.5 * len(BIG) / 1024 / 1024))
  monkeypatch.setattr(buckets, 'download_file', counted)
  with client.application.test_request_context():
    other = bucket_files.local_copy(f"{folder}/other.bin")
  assert other.is_file() and not copies[0].exists()
  assert sorted(p.name for p in bucket_files.cache_dir().rglob('*') if p.is_file()) == [other.name]


def test_the_image_server_reads_bucket_images_with_requests_it_signs(team, s3, client, monkeypatch, setting):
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
  # projects.hide_from_outsiders: a file only in the bucket exists, for who reads the project
  setting('QABOARD_HIDE_FROM_OUTSIDERS', '1')
  for who in (client, team['dave']):
    refused = who.get('/api/v1/files/authorize', environ_overrides=iiif)
    assert (refused.status_code, refused.headers.get('X-QABoard-Hidden')) == (403, '1')
  assert team['carol'].get('/api/v1/files/authorize', environ_overrides=iiif).status_code == 204


def test_buckets_of_endpoints_anyone_may_use_never_send_nginx_or_the_image_server_to_resolve_them(team, s3, client, monkeypatch):
  """
  Endpoints QABOARD_BUCKET_ENDPOINTS allows with `*` (buckets.address_checks; here moto's AWS, as if): nginx gets the
  address we checked, the image server the file itself, read with our checked connections (tests/test_buckets.py)
  """
  from backend import buckets, image_server, outbound
  run_id, folder, prefix = uploaded_run(team, s3)
  path = f"{folder}/plots/big.bin"
  monkeypatch.setattr(buckets, 'address_checks', lambda options: outbound.Policy(frozenset(), private_networks=False))
  answers = {}
  monkeypatch.setattr(outbound, 'resolve', lambda host, port=None: [(2, 1, 6, '', (a, port)) for a in answers[host]])
  host = f"{BUCKET}.s3.{REGION}.amazonaws.com"
  answers[host] = ['93.184.215.14']
  nginx = {"QABOARD_ORIGINAL_URI": f"/s{path}", "QABOARD_ORIGINAL_METHOD": "GET"}
  response = team['carol'].get('/api/v1/files/object', environ_overrides=nginx)
  assert response.status_code == 200 and response.headers['X-QABoard-Object-URL'].startswith('https://93.184.215.14/')
  assert response.headers['X-QABoard-Object-Host'] == host
  answers[host] = ['169.254.169.254']
  response = team['carol'].get('/api/v1/files/object', environ_overrides=nginx)
  assert response.status_code == 502 and 'X-QABoard-Object-URL' not in response.headers and "isn't on the internet" in response.get_json()['error']

  # the image server: HEAD, then ranged GETs, answered here like the bucket would
  monkeypatch.setenv('QABOARD_IMAGE_SERVER_SECRET', 'image-server-secret-for-tests')
  url = '/api/v1/files/image-server'
  head = client.head(url, query_string=image_server.sign(path))
  assert head.status_code == 200 and head.headers['Content-Length'] == str(len(BIG)) and head.headers['Accept-Ranges'] == 'bytes' and 'Location' not in head.headers
  ranged = client.get(url, query_string=image_server.sign(path), headers={"Range": "bytes=10-19"})
  assert ranged.status_code == 206 and ranged.data == BIG[10:20] and ranged.headers['Content-Range'] == f"bytes 10-19/{len(BIG)}"
  whole = client.get(url, query_string=image_server.sign(path))
  assert whole.status_code == 200 and whole.data == BIG
  missing = client.get(url, query_string=image_server.sign(f"{folder}/missing.bin"))
  assert missing.status_code in (403, 404) and 'Location' not in missing.headers
  assert client.get(url, query_string=image_server.sign(path), headers={"Range": f"bytes={len(BIG) + 10}-"}).status_code == 416


def test_servers_without_buckets_answer_missing_files_at_once(team, s3, monkeypatch):
  from backend.api import files
  checked = []
  asked = {"QABOARD_ORIGINAL_URI": f"/s/{PROJECT}/output/log.txt"}
  monkeypatch.setattr(files, 'check_read_access', lambda path, missing=None: checked.append(path))
  response = team['dave'].get('/api/v1/files/object', environ_overrides=asked)
  assert response.status_code == 404 and response.get_json()["reason"] == 'not-found' and checked == []
  # with a bucket, who asks is checked first
  assert connect(team['alice']).status_code == 200
  assert team['dave'].get('/api/v1/files/object', environ_overrides=asked).status_code == 404 and len(checked) == 1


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
  assert [step["id"] for step in response.get_json()["test"]["steps"]] == ['connect', 'write', 'read', 'list', 'parts']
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
  tested, = [e for e in events() if e.action == 'bucket.test']
  assert tested.project_id == PROJECT and tested.meta == {"scope": PROJECT, "ok": True}


# ==========================================
# Files sent in parts (S3's multipart uploads), with parts of KBs: moto, like S3, refuses parts under 5 MiB but the last
@pytest.fixture
def parts(s3, monkeypatch):
  from backend import buckets
  import moto.s3.models
  monkeypatch.setattr(moto.s3.models, 'S3_UPLOAD_PART_MIN_SIZE', 1024)
  monkeypatch.setattr(buckets, 'MULTIPART_MIN', 8 * 1024)
  monkeypatch.setattr(buckets, 'PART_SIZE', 3 * 1024)
  # a page of 2 parts, 3 parts per plan: the client asks for the others
  monkeypatch.setattr(buckets, 'PARTS_PER_PAGE', 2)
  monkeypatch.setattr(buckets, 'PLAN_MAX_PARTS', 3)
  return s3


HUGE = bytes(range(256)) * 40  # 10 KiB: 4 parts of 3 KiB, the last of 1 KiB


def plan_parts(client, token, run_id, files):
  return client.post(f'/api/v1/output/{run_id}/upload-plan', json={"files": files, "parts": True}, headers=bearer(token))


def in_parts(upload, path):
  """What requests about an upload in parts give back of its plan"""
  return {"path": path, **{key: upload[key] for key in ('upload_id', 'size', 'part_size', 'token')}}


def send_parts(signed, content, part_size):
  """PUTs each part to its URL, as qa does: [{number, etag}]"""
  sent = []
  for part in signed:
    body = content[(part["number"] - 1) * part_size:part["number"] * part_size]
    response = requests.put(part["url"], data=body, headers=part["headers"])
    assert response.status_code == 200, response.text
    sent.append({"number": part["number"], "etag": response.headers['ETag']})
  return sent


def unfinished(s3):
  return sorted(upload['Key'] for upload in s3.list_multipart_uploads(Bucket=BUCKET).get('Uploads') or [])


def key_in_bucket(run_id, path):
  from backend import buckets
  from backend.database import db_session
  from backend.models import Output
  db_session.remove()
  return buckets.key_of(db_session.get(Output, run_id).storage_url, path)


def test_big_files_are_sent_in_parts(team, parts):
  assert connect(team['alice']).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  files = [described('huge.bin', HUGE), described('other.bin', HUGE), described('big.bin', BIG)]
  # clients that don't say they send parts get one URL per file, as before
  answer = plan(team['bob'], token, run["id"], files).get_json()
  assert all('url' in answer["files"][path] for path in ('huge.bin', 'other.bin', 'big.bin')) and unfinished(parts) == []

  response = plan_parts(team['bob'], token, run["id"], files)
  assert response.status_code == 200, response.get_json()
  answer = response.get_json()
  assert 'url' in answer["files"]['big.bin']
  upload = answer["files"]['huge.bin']
  assert upload["size"] == len(HUGE) and upload["part_size"] == 3 * 1024 and upload["parts_count"] == 4 and upload["upload_id"] and upload["token"]
  # a page of parts each, while the plan's budget lasts: the client asks for the others
  assert [part["number"] for part in upload["parts"]] == [1, 2] and [part["number"] for part in answer["files"]['other.bin']["parts"]] == [1]
  # each URL writes one part, of its size
  assert 'partNumber=1' in upload["parts"][0]["url"] and 'content-length' in upload["parts"][0]["url"]
  sent = send_parts(upload["parts"], HUGE, upload["part_size"])
  response = team['bob'].post(f'/api/v1/output/{run["id"]}/upload-plan/parts', json={**in_parts(upload, 'huge.bin'), "first": 3}, headers=bearer(token))
  assert response.status_code == 200, response.get_json()
  more = response.get_json()["parts"]
  assert [part["number"] for part in more] == [3, 4]
  sent += send_parts(more, HUGE, upload["part_size"])
  # every part, in order
  complete = f'/api/v1/output/{run["id"]}/upload-plan/complete'
  assert team['bob'].post(complete, json={**in_parts(upload, 'huge.bin'), "parts": sent[:3]}, headers=bearer(token)).status_code == 400
  assert team['bob'].post(complete, json={**in_parts(upload, 'huge.bin'), "parts": sent[::-1]}, headers=bearer(token)).status_code == 400
  response = team['bob'].post(complete, json={**in_parts(upload, 'huge.bin'), "parts": sent}, headers=bearer(token))
  assert response.status_code == 200, response.get_json()
  assert response.get_json() == {"path": "huge.bin", "size": len(HUGE)}
  assert parts.get_object(Bucket=BUCKET, Key=key_in_bucket(run["id"], 'huge.bin'))['Body'].read() == HUGE
  assert unfinished(parts) == [key_in_bucket(run["id"], 'other.bin')]
  # the client gives up the other one
  response = team['bob'].post(f'/api/v1/output/{run["id"]}/upload-plan/abort', json=in_parts(answer["files"]['other.bin'], 'other.bin'), headers=bearer(token))
  assert response.status_code == 200 and unfinished(parts) == []


def test_uploads_in_parts_are_bound_to_their_run_file_and_size(team, parts):
  assert connect(team['alice']).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  answer = plan_parts(team['bob'], token, run["id"], [described('huge.bin', HUGE)]).get_json()
  upload = in_parts(answer["files"]['huge.bin'], 'huge.bin')
  url = f'/api/v1/output/{run["id"]}/upload-plan/parts'
  assert team['bob'].post(url, json=upload, headers=bearer(token)).status_code == 200
  # another file, size or upload: the token doesn't match
  for changed in ({"path": "other.bin"}, {"size": 100 * len(HUGE)}, {"part_size": 1024}, {"upload_id": "another"}, {"token": "0" * 64}):
    assert team['bob'].post(url, json={**upload, **changed}, headers=bearer(token)).status_code == 400, changed
  for bad in ({"path": "../escape.bin"}, {"first": 5}, {"first": 0}, {"size": None}):
    assert team['bob'].post(url, json={**upload, **bad}, headers=bearer(token)).status_code == 400, bad
  # who can't send the project's results
  assert team['carol'].post(url, json=upload, headers=bearer(new_token(team['carol'])["token"])).status_code == 403
  assert team['dave'].post(url, json=upload, headers=bearer(new_token(team['dave'])["token"])).status_code in (403, 404)
  # parts the storage doesn't have
  sent = send_parts(answer["files"]['huge.bin']["parts"], HUGE, upload["part_size"])
  wrong = [*sent, {"number": 3, "etag": '"0"'}, {"number": 4, "etag": '"0"'}]
  response = team['bob'].post(f'/api/v1/output/{run["id"]}/upload-plan/complete', json={**upload, "parts": wrong}, headers=bearer(token))
  assert response.status_code == 422 and response.get_json()["reason"] == 'bucket_refused'
  # once the run ended: no more parts, but the client can still drop what it sent, even twice
  assert ingest(team['bob'], headers=bearer(token), storage="upload", is_pending=False).status_code == 200
  assert team['bob'].post(url, json=upload, headers=bearer(token)).get_json()["reason"] == 'not_running'
  for _ in range(2):
    assert team['bob'].post(f'/api/v1/output/{run["id"]}/upload-plan/abort', json=upload, headers=bearer(token)).status_code == 200
  assert unfinished(parts) == []


def test_files_above_one_put_need_a_client_that_sends_parts(team, parts):
  assert connect(team['alice'], max_file_size=20 * 1024 ** 3).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  huge = {"path": "huge.bin", "size": 6 * 1024 ** 3}
  answer = plan(team['bob'], token, run["id"], [huge]).get_json()
  assert answer["files"] == {} and "Update qaboard" in answer["refused"]["huge.bin"]["error"]
  upload = plan_parts(team['bob'], token, run["id"], [huge]).get_json()["files"]["huge.bin"]
  # never more than 10,000 parts: bigger ones, in whole MiB
  assert upload["part_size"] % 1024 ** 2 == 0 and upload["parts_count"] <= 10_000 and upload["part_size"] * upload["parts_count"] >= huge["size"]
  # the bucket's own limit still applies
  answer = plan_parts(team['bob'], token, run["id"], [{"path": "core", "size": 21 * 1024 ** 3}]).get_json()
  assert answer["files"] == {} and answer["refused"]["core"]["reason"] == 'too_large'


def test_unfinished_uploads_go_with_their_run(team, parts):
  """A run that starts again, or is deleted, drops what was sent of the files it didn't complete"""
  from backend.database import db_session
  from backend.models import Output
  assert connect(team['alice']).status_code == 200
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  answer = plan_parts(team['bob'], token, run["id"], [described('huge.bin', HUGE)]).get_json()
  send_parts(answer["files"]['huge.bin']["parts"], HUGE, 3 * 1024)
  # another prefix's upload isn't ours to drop
  parts.create_multipart_upload(Bucket=BUCKET, Key='qaboard/someone-else/file.bin')
  assert len(unfinished(parts)) == 2
  again = start_run(team['bob'], token)
  assert again["id"] == run["id"] and unfinished(parts) == ['qaboard/someone-else/file.bin']

  plan_parts(team['bob'], token, run["id"], [described('huge.bin', HUGE)])
  assert len(unfinished(parts)) == 2
  db_session.remove()
  output = db_session.get(Output, run["id"])
  output.delete(soft=False)
  db_session.commit()
  assert unfinished(parts) == ['qaboard/someone-else/file.bin']


def test_unfinished_uploads_of_storages_that_dont_list_them_by_folder(team, parts, monkeypatch):
  """MinIO and its forks list a file's uploads with its whole key as the prefix, or all the bucket's: nothing for a folder"""
  from backend import buckets
  assert connect(team['alice']).status_code == 200
  bucket = buckets.for_project(PROJECT)
  folder = 'qaboard/a/b/c/'
  for key in (f'{folder}plots/big.bin', 'qaboard/a/b/other/big.bin'):
    parts.create_multipart_upload(Bucket=BUCKET, Key=key)
  real = buckets.client(bucket)

  class MinIO:
    def __getattr__(self, name):
      return getattr(real, name)

    def get_paginator(self, name):
      paginator = real.get_paginator(name)
      if name != 'list_multipart_uploads':
        return paginator
      whole = lambda page, prefix: {**page, "Uploads": [u for u in page.get('Uploads') or [] if prefix in ('', u['Key'])]}  # noqa: E731
      return SimpleNamespace(paginate=lambda Bucket, Prefix='': [whole(page, Prefix) for page in paginator.paginate(Bucket=Bucket)])

  monkeypatch.setattr(buckets, 'client', lambda bucket: MinIO())
  # AWS filters by prefix: nothing found is nothing there, the rest of the bucket isn't listed
  assert buckets.abort_uploads(bucket, folder) == 0
  compatible = buckets.Bucket(id=None, scope=PROJECT, url=bucket.url, options={**bucket.options, "provider": 's3'})
  assert buckets.abort_uploads(compatible, folder) == 1
  assert unfinished(parts) == ['qaboard/a/b/other/big.bin']


def test_a_bucket_another_process_just_connected_is_found(team, s3):
  """Each server process keeps the buckets it read for a moment: one that doesn't know a run's bucket yet reads them again"""
  import time
  from backend import buckets
  stale = {"expires": time.monotonic() + 60, "buckets": ()}
  assert connect(team['alice']).status_code == 200
  url = f"s3://{BUCKET}/qaboard/{PROJECT}/-/ab/cd/output/x/"
  buckets._cache.update(stale)
  assert buckets.of_url(url, PROJECT) is not None
  buckets._cache.update(stale)
  assert buckets.of_url(url, 'group/other') is None
  s3.put_object(Bucket=BUCKET, Key='datasets/a.png', Body=b'x')
  assert connect(team['alice'], purposes=['inputs'], prefix='datasets').status_code == 200
  buckets._cache.update(stale)
  assert buckets.for_inputs(f's3://{BUCKET}/datasets/a.png', PROJECT) is not None


def test_a_completed_file_of_another_size_is_removed(team, parts, client):
  from backend import buckets
  assert connect(team['alice']).status_code == 200
  bucket = buckets.for_project(PROJECT)
  key = 'qaboard/a/b/c/file.bin'
  with client.application.test_request_context():
    upload_id = buckets.start_parts(bucket, key)
    sent = send_parts(buckets.sign_parts(bucket, key, upload_id, len(HUGE), 3 * 1024, 1, 10), HUGE, 3 * 1024)
    with pytest.raises(buckets.BucketError) as error:
      buckets.complete_parts(bucket, key, upload_id, sent, len(HUGE) + 1)
  assert error.value.status == 422 and f"not the {len(HUGE) + 1} planned" in str(error.value)
  assert keys(parts) == []


def test_the_connection_test_says_what_parts_need(team, s3, monkeypatch):
  """Buckets connected before files were sent in parts: their policy lacks what big files need, and the test says what"""
  from botocore.exceptions import ClientError
  from backend import buckets
  real = buckets.client_for

  class Denied:
    """The storage, with a policy that doesn't allow listing uploads in parts"""
    def __init__(self, client):
      self.client = client

    def __getattr__(self, name):
      return getattr(self.client, name)

    def list_multipart_uploads(self, **kwargs):
      raise ClientError({"Error": {"Code": "AccessDenied", "Message": "Access Denied"}}, 'ListMultipartUploads')

  monkeypatch.setattr(buckets, 'client_for', lambda *args, **kwargs: Denied(real(*args, **kwargs)))
  answer = connect(team['alice'], dry_run=True).get_json()
  failed = answer["test"]["steps"][-1]
  assert failed["id"] == 'parts' and failed["ok"] is False and "AccessDenied" in failed["error"]
  assert failed["hint"] == f"Allow s3:ListBucketMultipartUploads on arn:aws:s3:::{BUCKET} for these credentials: copy the policy below."
  # the upload the test started was dropped all the same
  assert unfinished(s3) == []


def test_a_reader_that_finds_the_copy_once_locked_leaves_no_lock(team, s3, client, monkeypatch):
  """A reader that looked for the copy just before another's download ended, then took the lock: it finds the copy,
  and removes the lock file it opened again (it was left in the cache)"""
  from backend import bucket_files
  run_id, folder, prefix = uploaded_run(team, s3)
  with client.application.test_request_context():
    copy = bucket_files.local_copy(f"{folder}/plots/big.bin")
  assert copy.is_file()
  touch = bucket_files._touch
  calls = []

  def not_yet_then_there(target):
    calls.append(target)
    return len(calls) > 1 and touch(target)

  monkeypatch.setattr(bucket_files, '_touch', not_yet_then_there)
  with client.application.test_request_context():
    assert bucket_files.local_copy(f"{folder}/plots/big.bin") == copy
  assert len(calls) == 2
  assert [p.name for p in copy.parent.iterdir()] == [copy.name]
