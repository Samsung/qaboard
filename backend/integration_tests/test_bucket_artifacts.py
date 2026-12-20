"""
A commit's artifacts in a bucket (api/commit_artifacts.py, backend/buckets.py purposes, docs/design/bring-your-own-bucket.md):
buckets say what they are for, `qa save-artifacts` sends most files there with signed URLs, batches fetch them with
signed URLs, and deleting the artifacts deletes them there. S3 is moto's: it doesn't check signatures.
"""
import hashlib
import json

import requests

from .conftest import new_token, bearer
from .test_access import team, PROJECT, SHA  # noqa: F401 (fixtures)
from .test_admin_cli import events
from .test_buckets import s3, connect, storage, keys, described, BUCKET, BIG  # noqa: F401 (fixtures)

ARTIFACTS = f"/api/v1/commit/{SHA}/artifacts"
CONFIG = {"inputs": {"batches": ["batches/*.yaml"]}, "project": {"entrypoint": "qa/main.py"}}


def the_commit():
  from backend.database import db_session
  from backend.models import CiCommit
  db_session.remove()
  return CiCommit.query.filter(CiCommit.project_id == PROJECT, CiCommit.hexsha == SHA).one()


def with_config(config=CONFIG):
  """The commit's qaboard.yaml, as `qa save-artifacts` sends it first (POST /api/v1/commit/)"""
  from backend.database import db_session
  from sqlalchemy.orm.attributes import flag_modified
  ci_commit = the_commit()
  ci_commit.data = {**(ci_commit.data or {}), "qatools_config": config}
  flag_modified(ci_commit, "data")
  db_session.commit()


def plan(client, token, files):
  return client.post(f"{ARTIFACTS}/upload-plan", query_string={"project": PROJECT}, json={"files": files}, headers=bearer(token))


def put(client, token, path, content):
  return client.put(f"{ARTIFACTS}/files/{path}", query_string={"project": PROJECT}, data=content,
                    headers={**bearer(token), "X-Content-SHA256": hashlib.sha256(content).hexdigest()})


def manifest(files):
  return json.dumps({path: {"sha256": hashlib.sha256(content).hexdigest(), "st_size": len(content), "executable": path.startswith('build/')}
                     for path, content in files.items()}).encode()


FILES = {
  'build/tool': BIG,
  'qaboard.yaml': b'x' * 2000,
  'batches/nightly.yaml': b'y' * 2000,
  'qa/main.py': b'z' * 2000,
  'qa/helpers.py': b'h' * 2000,
  'notes.txt': b'small',
}


def save_artifacts(client, token, files=FILES):
  """What `qa save-artifacts` does: plan, send each file where the plan says, then the manifest to the server"""
  answer = plan(client, token, [described(path, content) for path, content in files.items()])
  assert answer.status_code == 200, answer.get_json()
  answer = answer.get_json()
  for path, content in files.items():
    if path in answer.get("files", {}):
      signed = answer["files"][path]
      assert requests.put(signed["url"], data=content, headers=signed["headers"]).status_code == 200
    else:
      assert put(client, token, path, content).status_code == 200, path
  assert put(client, token, 'manifests/build.json', manifest(files)).status_code == 200
  return answer


def test_a_bucket_for_runs_never_takes_artifacts(team, s3):
  assert connect(team['alice']).status_code == 200
  state = storage(team['alice'])
  assert state["buckets"][0]["purposes"] == ["runs"] and state["effective_artifacts"] is None
  token = new_token(team['bob'])["token"]
  assert plan(team['bob'], token, [described('build/tool', BIG)]).get_json() == {"direct": False}
  # older clients' files stay on the server too
  assert put(team['bob'], token, 'build/tool', BIG).status_code == 200
  assert keys(s3) == [] and the_commit().storage_url is None
  assert (the_commit().uploaded_artifacts_dir / 'build/tool').read_bytes() == BIG


def test_artifacts_go_to_their_bucket_and_the_server_keeps_what_it_reads(team, s3, client):
  assert connect(team['alice'], purposes=["artifacts"]).status_code == 200
  state = storage(team['alice'])
  assert state["effective"] is None and state["effective_artifacts"]["url"] == f"s3://{BUCKET}/qaboard/"
  with_config()
  token = new_token(team['bob'])["token"]
  answer = save_artifacts(team['bob'], token)
  # only the code and binaries the server never reads, of the size the bucket takes
  assert sorted(answer["files"]) == ['build/tool', 'qa/helpers.py'] and answer["direct"] is True
  assert 'x-amz-checksum-sha256' in answer["files"]['build/tool']["headers"]
  ci_commit = the_commit()
  prefix = f"qaboard/{PROJECT}/-/{SHA[:2]}/{SHA[2:]}/artifacts/"
  assert ci_commit.storage_url == f"s3://{BUCKET}/{prefix}"
  assert keys(s3) == [f"{prefix}build/tool", f"{prefix}qa/helpers.py"]
  folder = ci_commit.uploaded_artifacts_dir
  assert sorted(p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file()) == [
    'batches/nightly.yaml', 'manifests/build.json', 'notes.txt', 'qa/main.py', 'qaboard.yaml']
  # the server finds the tests and the settings where it always did
  status = ci_commit.artifacts_status()
  assert status["ok"] and status["nb_missing_files"] == 0, status

  # pods list them: the files in the bucket with a URL signed for each, no token needed
  listing = team['carol'].get(ARTIFACTS, query_string={"project": PROJECT})
  assert listing.status_code == 200, listing.get_json()
  listing = listing.get_json()
  assert sorted(listing["files"]) == sorted([*FILES, 'manifests/build.json'])
  tool = listing["files"]['build/tool']
  assert tool["sha256"] == hashlib.sha256(BIG).hexdigest() and tool["size"] == len(BIG) and tool["executable"] is True
  assert requests.get(tool["download"]).content == BIG
  assert 'download' not in listing["files"]['qaboard.yaml']
  from qaboard.commit_artifacts import bundle_hash
  assert listing["hash"] == bundle_hash(listing["files"])
  # who can't see the project gets nothing
  assert team['dave'].get(ARTIFACTS, query_string={"project": PROJECT}).status_code in (403, 404)
  # clients that download from /s/ (older `qa`) are sent to the bucket, with the same access checks
  response = team['carol'].get('/api/v1/files/object', query_string={"path": f"{folder}/build/tool"})
  assert response.status_code == 302 and requests.get(response.headers['Location']).content == BIG
  assert team['dave'].get('/api/v1/files/object', query_string={"path": f"{folder}/build/tool"}).status_code == 403

  # an older client sends everything to the server: what belongs in the bucket is passed on
  assert put(team['bob'], token, 'build/lib.so', BIG + b'2').status_code == 200
  assert not (folder / 'build/lib.so').exists() and f"{prefix}build/lib.so" in keys(s3)
  # a file sent to the server before, now sent to the bucket: the server's older copy goes once the manifest that
  # lists the new one is sent, not before (the client may fail to send it)
  assert put(team['bob'], token, 'build/old', b'old' * 10).status_code == 200
  assert put(team['bob'], token, 'manifests/build.json', manifest({**FILES, 'build/old': b'old' * 10})).status_code == 200
  answer = plan(team['bob'], token, [described('build/old', BIG)]).get_json()
  assert list(answer["files"]) == ['build/old'] and (folder / 'build/old').exists()
  signed = answer["files"]['build/old']
  assert requests.put(signed["url"], data=BIG, headers=signed["headers"]).status_code == 200
  # until then, the listing serves the server's copy, as the manifest says
  listed = team['carol'].get(ARTIFACTS, query_string={"project": PROJECT}).get_json()["files"]['build/old']
  assert listed["size"] == 30 and 'download' not in listed
  assert put(team['bob'], token, 'manifests/build.json', manifest({**FILES, 'build/old': BIG})).status_code == 200
  assert not (folder / 'build/old').exists()
  listed = team['carol'].get(ARTIFACTS, query_string={"project": PROJECT}).get_json()["files"]['build/old']
  assert listed["sha256"] == hashlib.sha256(BIG).hexdigest() and requests.get(listed["download"]).content == BIG


def test_a_save_that_fails_leaves_the_previous_artifacts(team, s3):
  """Artifacts saved on the server, then the project connects a bucket: a save whose PUT to it fails keeps what was there"""
  with_config()
  token = new_token(team['bob'])["token"]
  save_artifacts(team['bob'], token)
  folder = the_commit().uploaded_artifacts_dir
  assert (folder / 'build/tool').read_bytes() == BIG
  assert connect(team['alice'], purposes=["artifacts"]).status_code == 200
  newer = BIG + b'new'
  answer = plan(team['bob'], token, [described('build/tool', newer)]).get_json()
  assert list(answer["files"]) == ['build/tool']
  # the client's PUT fails: it never sends the manifest. The previous file is still there, listed, fetchable
  listing = team['carol'].get(ARTIFACTS, query_string={"project": PROJECT}).get_json()
  tool = listing["files"]['build/tool']
  assert tool["sha256"] == hashlib.sha256(BIG).hexdigest() and 'download' not in tool
  assert (folder / 'build/tool').read_bytes() == BIG
  # a stale server copy never shadows the bucket's newer file: the manifest's size says which is current
  signed = answer["files"]['build/tool']
  assert requests.put(signed["url"], data=newer, headers=signed["headers"]).status_code == 200
  manifest_path = folder / 'manifests/build.json'
  manifest_path.write_bytes(manifest({**FILES, 'build/tool': newer}))
  tool = team['carol'].get(ARTIFACTS, query_string={"project": PROJECT}).get_json()["files"]['build/tool']
  assert tool["size"] == len(newer) and requests.get(tool["download"]).content == newer


def test_plans_are_for_who_sends_the_projects_results(team, s3, client):
  assert connect(team['alice'], purposes=["artifacts"], max_file_size=4096).status_code == 200
  token = new_token(team['bob'])["token"]
  files = [described('build/tool', BIG)]
  assert client.post(f"{ARTIFACTS}/upload-plan", query_string={"project": PROJECT}, json={"files": files}).status_code in (401, 403, 404)
  assert plan(team['carol'], new_token(team['carol'])["token"], files).status_code == 403
  assert plan(team['dave'], new_token(team['dave'])["token"], files).status_code in (403, 404)
  for bad in ('../escape', '/etc/passwd', 'a/../../b'):
    assert plan(team['bob'], token, [described(bad, BIG)]).status_code == 400, bad
  # pods check what they download: the SHA-256 is required
  assert plan(team['bob'], token, [{"path": "build/tool", "size": 2048}]).status_code == 400
  answer = plan(team['bob'], token, [described('core.1', b'c' * 5000), *files]).get_json()
  assert list(answer["files"]) == ['build/tool'] and answer["refused"]["core.1"]["reason"] == 'too_large'
  response = put(team['bob'], token, 'core.1', b'c' * 5000)
  assert response.status_code == 413 and response.get_json()["reason"] == 'too_large'
  assert 'Admin → Storage' in answer["refused"]["core.1"]["error"]


def test_artifacts_above_one_request_are_refused_with_why(team, s3):
  from backend import buckets
  assert connect(team['alice'], purposes=["artifacts"]).status_code == 200
  token = new_token(team['bob'])["token"]
  huge = {"path": "build/huge.bin", "size": buckets.SINGLE_PUT_MAX + 1, "sha256": "0" * 64}
  refused = plan(team['bob'], token, [huge]).get_json()["refused"]["build/huge.bin"]
  # raising the bucket's limit wouldn't help: artifacts go in one request each
  assert refused["reason"] == 'too_large' and refused["max_file_size"] == buckets.SINGLE_PUT_MAX
  assert 'one request, at most 5 GB' in refused["error"] and 'Admin → Storage' not in refused["error"]


def test_deleting_artifacts_deletes_them_in_the_bucket(team, s3):
  from backend.database import db_session
  assert connect(team['alice'], purposes=["runs", "artifacts"]).status_code == 200
  with_config()
  token = new_token(team['bob'])["token"]
  save_artifacts(team['bob'], token)
  assert len(keys(s3)) == 2
  # Delete old results can keep some groups: nothing is deleted then. Dry runs count what they would delete
  ci_commit = the_commit()
  summary = ci_commit.delete(dryrun=True, session=db_session)
  assert summary["nb_deleted"] >= 2 and len(keys(s3)) == 2
  summary = ci_commit.delete(session=db_session, by="test")
  db_session.commit()
  assert keys(s3) == [] and not summary["errors"] and ci_commit.artifacts_deleted
  assert team['carol'].get(ARTIFACTS, query_string={"project": PROJECT}).get_json()["reason"] == 'deleted'


def test_buckets_qaboard_may_not_delete_from_keep_the_artifacts(team, s3):
  from backend.database import db_session
  assert connect(team['alice'], purposes=["artifacts"], delete=False).status_code == 200
  with_config()
  save_artifacts(team['bob'], new_token(team['bob'])["token"])
  ci_commit = the_commit()
  ci_commit.delete(session=db_session, by="test")
  db_session.commit()
  assert len(keys(s3)) == 2 and "doesn't delete" in the_commit().data["artifacts_bucket_left"]


def test_one_enabled_bucket_per_scope_and_purpose(team, s3):
  for name in ('team-artifacts', 'team-both'):
    s3.create_bucket(Bucket=name, CreateBucketConfiguration={"LocationConstraint": 'eu-west-1'})
  assert connect(team['alice']).status_code == 200
  # a second bucket, for artifacts: the first keeps the runs
  assert connect(team['alice'], bucket='team-artifacts', purposes=["artifacts"]).status_code == 200
  state = storage(team['alice'])
  assert {b["bucket"]: (b["purposes"], b["enabled"]) for b in state["buckets"]} == {
    BUCKET: (["runs"], True), 'team-artifacts': (["artifacts"], True)}
  assert state["effective"]["url"] == f"s3://{BUCKET}/qaboard/" and state["effective_artifacts"]["url"] == "s3://team-artifacts/qaboard/"
  # artifacts that went there stay there, whatever the project connects next
  with_config()
  token = new_token(team['bob'])["token"]
  save_artifacts(team['bob'], token)
  first_url = the_commit().storage_url
  assert first_url.startswith("s3://team-artifacts/")
  # one for both takes over: the others stop taking anything, and stay to read what they have
  assert connect(team['alice'], bucket='team-both', purposes=["runs", "artifacts"]).status_code == 200
  state = storage(team['alice'])
  assert {b["bucket"]: b["enabled"] for b in state["buckets"]} == {BUCKET: False, 'team-artifacts': False, 'team-both': True}
  assert [b["commits"] for b in state["buckets"] if b["bucket"] == 'team-artifacts'] == [1]
  save_artifacts(team['bob'], token)
  assert the_commit().storage_url == first_url
  listing = team['carol'].get(ARTIFACTS, query_string={"project": PROJECT}).get_json()
  assert requests.get(listing["files"]['build/tool']["download"]).content == BIG
  # changing what a bucket is for takes it from the others, and only that
  both = next(b for b in state["buckets"] if b["bucket"] == 'team-both')
  response = team['alice'].post(f'/api/v1/project/storage/{next(b["id"] for b in state["buckets"] if b["bucket"] == BUCKET)}', json={"scope": PROJECT, "enabled": True})
  assert response.status_code == 200
  state = storage(team['alice'])
  assert {b["bucket"]: (b["purposes"], b["enabled"]) for b in state["buckets"]}['team-both'] == (["artifacts"], True)
  assert state["effective"]["url"] == f"s3://{BUCKET}/qaboard/" and state["effective_artifacts"]["url"] == "s3://team-both/qaboard/"
  updates = [e for e in events() if e.action == 'bucket.update' and e.target_id == str(both["id"])]
  assert any((e.changes or {}).get("purposes") == {"from": ["runs", "artifacts"], "to": ["artifacts"]} for e in updates)
  # a bucket with commits' artifacts isn't forgotten by mistake
  artifacts_bucket = next(b for b in state["buckets"] if b["bucket"] == 'team-artifacts')
  response = team['alice'].delete(f'/api/v1/project/storage/{artifacts_bucket["id"]}', query_string={"scope": PROJECT})
  assert response.status_code == 409 and "artifacts" in response.get_json()["error"]
  # what a bucket is for is checked
  response = connect(team['alice'], bucket='team-both', id=both["id"], purposes=["everything"], secret_access_key=None)
  assert response.status_code == 400 and "purposes" in response.get_json()["error"]
  response = connect(team['alice'], bucket='team-both', id=both["id"], purposes=[], secret_access_key=None)
  assert response.status_code == 400
