"""
Exports (backend/api/export_files.py) of runs that keep their files in their project's bucket (backend/buckets.py):
listed with the server's, downloaded even for links, as the user for copies, cropped, and capped. S3 is moto's: it
doesn't check signatures, so these tests don't show that a signed URL only reads its file.
"""
import csv
import io
import os
import random
import tempfile
from pathlib import Path

import pytest

from .test_access import team, STORAGE, PROJECT, SHA  # noqa: F401 (fixtures)
from .test_buckets import s3, uploaded_run, keys, BUCKET, BIG  # noqa: F401 (fixtures)


@pytest.fixture(autouse=True)
def every_destination(monkeypatch):
  """These tests export everywhere: zips, buckets and team machines too, not only what the server offers by default (storage.export_destinations)"""
  monkeypatch.setenv('QABOARD_EXPORT_DESTINATIONS', 'folder,zip,bucket,agent')


def png(width=64, height=48):
  """A real PNG, big enough to go to the bucket: pixel (x, y) is (x, y, noise)"""
  from PIL import Image
  noise = random.Random(0)
  image = Image.new('RGB', (width, height))
  image.putdata([(x, y, noise.randrange(256)) for y in range(height) for x in range(width)])
  data = io.BytesIO()
  image.save(data, format='PNG')
  assert len(data.getvalue()) > 1024
  return data.getvalue()


IMAGE = png()


@pytest.fixture
def run(team, s3):
  """A finished run: big files in the bucket, notes.txt and a small other.bin on the server (other.bin is in both)"""
  run_id, folder, prefix = uploaded_run(team, s3, files=(('plots/big.bin', BIG), ('other.bin', BIG + b'y'), ('image.png', IMAGE)))
  # (finished runs take no more files)
  (folder / 'other.bin').write_bytes(b'server')
  return run_id, folder, prefix


@pytest.fixture
def folder():
  """Where exports go: a new folder in the storage, that others can reach (copies are made as the user)"""
  mode = STORAGE.stat().st_mode & 0o7777
  STORAGE.chmod(mode | 0o711)
  base = Path(tempfile.mkdtemp(dir=STORAGE))
  base.chmod(0o755)
  yield base / 'export'
  STORAGE.chmod(mode)


def export(client, run_id, folder, preview=False, **changes):
  body = {"project": PROJECT, "runs": [{"id": run_id, "side": "new", "fields": {}}], "files": "**/*", "template": "{file}", "separator": "_",
          "type": "link", "folder": {"path": str(folder), "id": "0123abcd"}, **changes}
  return client.post(f"/api/v1/exports{'/preview' if preview else ''}?project={PROJECT}", json=body)


def test_exports_have_the_files_runs_keep_in_their_bucket(team, run, folder):
  run_id, run_folder, prefix = run
  alice = team['alice']
  response = export(alice, run_id, folder, preview=True)
  assert response.status_code == 200, response.get_json()
  preview = response.get_json()
  files = {f["to"]: f for f in preview["files"]}
  assert sorted(files) == ['image.png', 'manifest.outputs.json', 'notes.txt', 'other.bin', 'plots_big.bin']
  # the server's copy first; the bucket's say so, with their size
  assert 'storage' not in files['other.bin'] and 'storage' not in files['notes.txt']
  assert (files['plots_big.bin']["storage"], files['plots_big.bin']["size"]) == ('bucket', len(BIG))
  assert (preview["nb_downloads"], preview["download_bytes"]) == (2, len(BIG) + len(IMAGE)) and preview["errors"] == []
  assert not folder.exists()

  response = export(alice, run_id, folder)
  assert response.status_code == 200, response.get_json()
  result = response.get_json()
  assert result["nb_files_exported"] == 5 and result["errors"] == [] and result["nb_downloaded"] == 2
  assert result["downloaded_bytes"] == len(BIG) + len(IMAGE)
  # links to the server's files, copies of the bucket's: there's nothing on the server to link to
  assert os.path.samefile(folder / 'notes.txt', run_folder / 'notes.txt') and (folder / 'other.bin').read_bytes() == b'server'
  assert (folder / 'plots_big.bin').read_bytes() == BIG and (folder / 'image.png').read_bytes() == IMAGE
  assert not (folder / 'image.png').is_symlink() and (folder / 'image.png').stat().st_nlink == 1
  assert not any(p.name.startswith('.qaboard-') for p in folder.iterdir())
  with open(folder / result["mapping"]) as f:
    rows = {r["name"]: (r["exported_as"], r["storage"]) for r in csv.DictReader(f)}
  assert rows['image.png'] == ('copy', 'bucket') and rows['notes.txt'] == ('link', 'server')

  # patterns match the bucket's keys like the server's files; folders only the bucket has are exported whole
  result = export(alice, run_id, folder.parent / 'plots', files='plots').get_json()
  assert result["nb_files_exported"] == 1 and (folder.parent / 'plots' / 'plots' / 'big.bin').read_bytes() == BIG


def test_crops_of_images_in_a_bucket(team, run, folder):
  from PIL import Image
  run_id, _, _ = run
  regions = [{"name": "roi", "x": 10, "y": 5, "w": 20, "h": 10}]
  response = export(team['alice'], run_id, folder, files='*.png', whole_files=False, runs=[{"id": run_id, "side": "new", "fields": {}, "regions": regions}])
  assert response.status_code == 200, response.get_json()
  result = response.get_json()
  assert result["nb_files_exported"] == 1 and result["nb_crops"] == 1 and result["nb_downloaded"] == 0
  with Image.open(folder / 'image__roi.png') as crop, Image.open(io.BytesIO(IMAGE)) as image:
    assert crop.size == (20, 10) and list(crop.getdata()) == list(image.crop((10, 5, 30, 15)).getdata())


def test_crops_never_read_what_the_user_downloaded(team, run, folder, monkeypatch, tmp_path):
  """The whole image downloaded in the export's folder is the user's: replaced by a link to an image only the server reads, crops ignore it"""
  from PIL import Image
  from backend.api import export_files
  run_id, _, _ = run
  secret = tmp_path / 'secret.png'
  Image.new('RGB', (64, 64), (255, 0, 0)).save(secret)
  fetch = export_files.fetch

  def swapped(remote, dest, type, user=None):
    fetch(remote, dest, type, user=user)
    os.unlink(dest)
    os.symlink(secret, dest)

  monkeypatch.setattr(export_files, 'fetch', swapped)
  regions = [{"name": "roi", "x": 10, "y": 5, "w": 20, "h": 10}]
  response = export(team['alice'], run_id, folder, files='*.png', runs=[{"id": run_id, "side": "new", "fields": {}, "regions": regions}])
  assert response.status_code == 200, response.get_json()
  result = response.get_json()
  assert result["nb_crops"] == 1 and result["nb_downloaded"] == 1, result
  with Image.open(folder / 'image__roi.png') as crop, Image.open(io.BytesIO(IMAGE)) as image:
    assert list(crop.getdata()) == list(image.crop((10, 5, 30, 15)).getdata())


def test_files_the_bucket_lost_and_buckets_that_cant_be_read(team, run, folder, s3, monkeypatch):
  from backend.api import export_files
  run_id, _, prefix = run
  alice = team['alice']
  # listed, then removed (e.g. by the bucket's lifecycle rules) before it's downloaded: the rest is exported, the problem explained once
  listed = export_files.list_bucket
  def list_then_remove(output, pattern):
    found = listed(output, pattern)
    s3.delete_object(Bucket=BUCKET, Key=f"{prefix}image.png")
    return found
  monkeypatch.setattr(export_files, 'list_bucket', list_then_remove)
  response = export(alice, run_id, folder)
  assert response.status_code == 200, response.get_json()
  result = response.get_json()
  assert result["nb_files_exported"] == 4 and result["nb_failed"] == 1 and result["reference"]
  [problem] = result["problems"]
  assert (problem["step"], problem["actor"], problem["code"], problem["examples"][0]["to"]) == ('download', 'server', 'NoSuchKey', 'image.png')
  assert "lifecycle rules" in problem["message"] and not (folder / 'image.png').exists()
  assert not any(p.name.startswith('.qaboard-') for p in folder.iterdir())
  monkeypatch.setattr(export_files, 'list_bucket', listed)
  # now it isn't listed: nothing to say
  assert export(alice, run_id, folder, preview=True).get_json()["nb_downloads"] == 1

  # a bucket that can't be listed anymore: the server's files, and a note
  for key in keys(s3):
    s3.delete_object(Bucket=BUCKET, Key=key)
  s3.delete_bucket(Bucket=BUCKET)
  result = export(alice, run_id, folder.parent / 'again').get_json()
  assert result["nb_files_exported"] == 3 and len(result["errors"]) == 1
  assert f"(s3://{BUCKET}/...), which couldn't be listed (NoSuchBucket" in result["errors"][0] and "those files aren't exported" in result["errors"][0]


def test_exports_download_at_most_what_admins_allow(team, run, folder, monkeypatch):
  run_id, _, _ = run
  monkeypatch.setenv('QABOARD_EXPORT_DOWNLOAD_MAX_MB', str(4 / 1024))
  preview = export(team['alice'], run_id, folder, preview=True).get_json()
  assert preview["limit"]["max"] == 4096 and preview["download_bytes"] == preview["limit"]["bytes"] > 4096
  assert "QA-Board downloads at most 4 KB per export" in preview["limit"]["error"]
  response = export(team['alice'], run_id, folder)
  assert response.status_code == 413 and response.get_json()["error"] == preview["limit"]["error"] and not folder.exists()
  # fewer files: fine
  response = export(team['alice'], run_id, folder, files='plots/*')
  assert response.status_code == 200 and response.get_json()["nb_downloaded"] == 1


def test_the_older_api_downloads_them_too(team, run, folder):
  """/api/v1/export, deprecated, for scripts: the folders only the bucket has are real folders with their files"""
  response = team['alice'].post('/api/v1/export/', query_string={"project": PROJECT, "new_commit_id": SHA, "path": "plots", "export_dir": str(folder)})
  assert response.status_code == 200, response.get_json()
  assert response.get_json()["nb_files_exported"] == 1 and response.get_json()["errors"] == []
  [exported] = folder.rglob('big.bin')
  assert exported.read_bytes() == BIG and exported.parent.is_dir() and not exported.parent.is_symlink()


@pytest.mark.skipif(not hasattr(os, 'geteuid') or os.geteuid() != 0, reason="acts as another user: the server runs as root")
def test_copies_of_bucket_files_belong_to_the_user(team, run, folder, monkeypatch):
  """Downloaded in the user's process, from a URL signed for the file: they own it, and never had the bucket's keys"""
  import backend.fs_utils as fs_utils
  from backend.api import export_files
  uid = gid = 54321
  monkeypatch.setattr(fs_utils, 'unix_identity', lambda user: (uid, gid, [gid]))
  monkeypatch.setattr(export_files, 'unix_identity', lambda user: (uid, gid, [gid]))
  run_id, _, _ = run
  response = export(team['alice'], run_id, folder, files='plots/*.bin', type='copy')
  assert response.status_code == 200, response.get_json()
  result = response.get_json()
  assert result["nb_files_exported"] == 1 and result["nb_downloaded"] == 1 and result["errors"] == [], result
  assert (folder / 'plots_big.bin').read_bytes() == BIG and (folder / 'plots_big.bin').stat().st_uid == uid


@pytest.mark.parametrize('copies', [True, False], ids=['copied inside the storage', 'downloaded and sent'])
def test_exports_to_the_projects_bucket(team, run, s3, monkeypatch, copies):
  """The project's bucket for exports: the export job writes the same files, crops and report there, under a new folder"""
  from PIL import Image
  from backend.api import export_bucket
  from backend.models import AuditEvent
  from .test_buckets import connect
  from .test_jobs import run_jobs
  run_id, run_folder, prefix = run
  bob = team['bob']
  streamed = []
  stream_download = export_bucket.stream_download
  monkeypatch.setattr(export_bucket, 'stream_download', lambda *args, **kwargs: streamed.append(args) or stream_download(*args, **kwargs))
  if not copies:
    monkeypatch.setattr(export_bucket, 'same_storage', lambda a, b: False)
  regions = [{"name": "roi", "x": 10, "y": 5, "w": 20, "h": 10}]
  body = {"project": PROJECT, "runs": [{"id": run_id, "side": "new", "fields": {}, "regions": regions}], "files": "**/*", "template": "{file}",
          "separator": "_", "folder": {"name": "night", "id": "0123abcd"}, "sides": {"new": {"project": PROJECT, "commit": SHA, "batch": "default"}}}
  # without a bucket for exports, refused: the runs' bucket isn't one
  refused = bob.post(f"/api/v1/exports/bucket?project={PROJECT}", json=body)
  assert refused.status_code == 400 and refused.get_json()["reason"] == "no_exports_bucket"
  assert bob.get('/api/v1/project/storage/destination', query_string={"project": PROJECT}).get_json()["exports"] is None
  # its owners connect one, a folder of the same bucket: developers export there
  response = connect(team['alice'], prefix='shared-exports', purposes=['exports'])
  assert response.status_code == 200, response.get_json()
  assert response.get_json()["effective_exports"]["url"] == f"s3://{BUCKET}/shared-exports/" and response.get_json()["effective"]["url"] == f"s3://{BUCKET}/qaboard/"
  assert bob.get('/api/v1/project/storage/destination', query_string={"project": PROJECT}).get_json()["exports"] == {"url": f"s3://{BUCKET}/shared-exports/"}

  preview = bob.post(f"/api/v1/exports/bucket/preview?project={PROJECT}", json=body).get_json()
  # its folder: the user's, then the project's
  assert preview["destination"] == "bucket" and preview["delivery"] == "bucket" and preview["where"] == f"s3://{BUCKET}/shared-exports/exports/bob/{PROJECT}/"
  assert preview["refusal"] is None
  assert preview["nb_files"] == 6 and preview["limit"]["error"] is None
  response = bob.post(f"/api/v1/exports/bucket?project={PROJECT}", json=body)
  assert response.status_code == 201, response.get_json()
  export = response.get_json()
  assert export["destination"] == "bucket" and export["state"] == "queued" and export["path"].startswith(preview["where"])
  assert export["path"].endswith('/') and '-night-' in export["path"] and export["where"] == export["path"] and "sync_command" not in export
  [event] = AuditEvent.query.filter(AuditEvent.action == 'storage.start_export').all()
  assert event.actor_label == 'bob' and event.meta["destination"] == "bucket"

  run_jobs()
  done = bob.get(f"/api/v1/exports/{export['id']}").get_json()
  assert done["state"] == "done" and done["message"] is None, done
  url = done["bucket_url"]
  assert url == export["path"] and done["expires_at"] is None and done["progress"]["files"] == 6
  assert done["sync_command"] == f"aws s3 sync {url} {url.rstrip('/').rsplit('/', 1)[1]}"
  assert done["console_url"].startswith(f"https://s3.console.aws.amazon.com/s3/buckets/{BUCKET}?region=")
  folder = url[len(f"s3://{BUCKET}/"):]
  objects = {key[len(folder):]: s3.get_object(Bucket=BUCKET, Key=key)['Body'].read() for key in keys(s3) if key.startswith(folder)}
  assert sorted(objects) == ['0.export.csv', '0.export.json', '0.qa.html', '0.qa.url', 'image.png', 'image__roi.png', 'manifest.outputs.json', 'notes.txt',
                             'other.bin', 'plots_big.bin']
  # the server's copy first, the bucket's files copied inside the storage, else downloaded and sent again
  assert objects['other.bin'] == b'server' and objects['notes.txt'] == b'notes' and objects['plots_big.bin'] == BIG and objects['image.png'] == IMAGE
  assert len(streamed) == (0 if copies else 2)
  with Image.open(io.BytesIO(objects['image__roi.png'])) as crop, Image.open(io.BytesIO(IMAGE)) as image:
    assert crop.size == (20, 10) and crop.tobytes() == image.crop((10, 5, 30, 15)).tobytes()
  rows = {r["name"]: r["storage"] for r in csv.DictReader(io.StringIO(objects['0.export.csv'].decode()))}
  assert rows['plots_big.bin'] == 'bucket' and rows['notes.txt'] == 'server'
  assert done["files"] == len(objects) and done["bytes"] == sum(len(data) for data in objects.values())
  [listed] = [e for e in bob.get('/api/v1/storage/exports').get_json()["exports"] if e["id"] == export["id"]]
  assert listed["destination"] == "bucket" and listed["bucket_url"] == url and listed["where"] == url and listed["bucket_deletes"] is True

  # the bucket can't be removed without a word while exports are in it
  from backend import buckets
  from backend.models import Bucket
  row = Bucket.query.filter(Bucket.url == f"s3://{BUCKET}/shared-exports/").one()
  assert buckets.exports_in(row) == 1
  with pytest.raises(buckets.BucketError, match="1 export is in"):
    buckets.remove(row)

  # deleting it deletes its folder in the bucket, not the runs' files
  response = bob.post('/api/v1/storage/exports/delete', json={"ids": [export["id"]]})
  assert response.status_code == 201, response.get_json()
  run_jobs()
  assert not [key for key in keys(s3) if key.startswith(folder)] and [key for key in keys(s3) if key.startswith(prefix)]
  assert bob.get(f"/api/v1/exports/{export['id']}").status_code == 410


def test_exports_to_a_bucket_that_fails(team, run, s3, monkeypatch):
  """Files the bucket for exports refuses: the export fails, says why, and what it wrote is removed"""
  from backend.api import export_bucket
  from .test_buckets import connect
  from .test_jobs import run_jobs
  run_id, _, _ = run
  assert connect(team['alice'], prefix='shared-exports', purposes=['exports']).status_code == 200
  monkeypatch.setattr(export_bucket, 'same_storage', lambda a, b: False)

  def refused(*args, **kwargs):
    raise export_bucket.buckets.BucketError("AccessDenied: no", 'bucket_refused', 502)
  monkeypatch.setattr(export_bucket.BucketWriter, '_put', lambda self, name, data: self._send(refused))
  body = {"project": PROJECT, "runs": [{"id": run_id, "side": "new", "fields": {}, "regions": [{"name": "roi", "x": 0, "y": 0, "w": 4, "h": 4}]}],
          "files": "*.png", "template": "{file}", "separator": "_", "whole_files": False, "folder": {"id": "0123abcd"}}
  response = team['bob'].post(f"/api/v1/exports/bucket?project={PROJECT}", json=body)
  assert response.status_code == 201, response.get_json()
  run_jobs()
  failed = team['bob'].get(f"/api/v1/exports/{response.get_json()['id']}").get_json()
  assert failed["state"] == "failed" and "bucket for exports" in failed["message"], failed
  assert not [key for key in keys(s3) if key.startswith('shared-exports/')]


def test_deleting_exports_in_a_bucket_while_they_are_written_or_where_qa_board_doesnt_delete(team, run, s3, monkeypatch):
  """Deleted while the job writes it: the job stops, and removes what it wrote. Owners who turned deletes off: said so"""
  from backend import buckets, export_jobs
  from backend.api import export_bucket
  from backend.database import db_session
  from backend.models import Bucket, Export
  from .test_buckets import connect
  from .test_jobs import run_jobs
  run_id, _, _ = run
  assert connect(team['alice'], prefix='shared-exports', purposes=['exports']).status_code == 200
  monkeypatch.setattr(export_bucket, 'same_storage', lambda a, b: False)
  body = {"project": PROJECT, "runs": [{"id": run_id, "side": "new", "fields": {}, "regions": []}], "files": "**/*", "template": "{file}",
          "separator": "_", "folder": {"id": "0123abcd"}}
  bob = team['bob']
  export = bob.post(f"/api/v1/exports/bucket?project={PROJECT}", json=body).get_json()
  # deleted by its owner after its second file was written
  put = export_bucket.BucketWriter._put
  written = []
  def deleted_meanwhile(self, name, data):
    answer = put(self, name, data)
    written.append(name)
    if len(written) == 2:
      row = db_session.get(Export, export["id"])
      row.deleted_at, row.deleted_by = export_jobs.utcnow(), 'bob'
      db_session.commit()
    return answer
  monkeypatch.setattr(export_bucket.BucketWriter, '_put', deleted_meanwhile)
  monkeypatch.setattr(export_jobs, 'TICK_EVERY', 0)
  run_jobs()
  assert len(written) >= 2 and not [key for key in keys(s3) if key.startswith('shared-exports/')]
  db_session.expire_all()
  assert db_session.get(Export, export["id"]).deleted_at is not None
  monkeypatch.setattr(export_bucket.BucketWriter, '_put', put)

  # its owners don't let QA-Board delete in the bucket: the record says so, and so does the deletion
  row = Bucket.query.filter(Bucket.url == f"s3://{BUCKET}/shared-exports/").one()
  row.options = {**row.options, "delete": False}
  db_session.commit()
  buckets.invalidate()
  export = bob.post(f"/api/v1/exports/bucket?project={PROJECT}", json=body).get_json()
  run_jobs()
  done = bob.get(f"/api/v1/exports/{export['id']}").get_json()
  assert done["state"] == "done" and done["bucket_deletes"] is False
  response = bob.post('/api/v1/storage/exports/delete', json={"ids": [export["id"]]})
  assert response.status_code == 201, response.get_json()
  run_jobs()
  assert [key for key in keys(s3) if key.startswith('shared-exports/')]
  from backend.models import Job, JobError
  job = Job.query.filter(Job.kind == 'delete_exports').order_by(Job.id.desc()).first()
  [error] = JobError.query.filter(JobError.job_id == job.id).all()
  assert "its owners' choice" in error.message and error.path == export["path"]


def test_how_people_get_exports_from_the_projects_bucket(monkeypatch):
  """Exports to the project's bucket (export_destinations/bucket.py): the s3:// folder, the AWS CLI command, Amazon S3's console"""
  from backend.export_destinations import bucket as export_bucket
  aws = {"provider": "aws", "bucket": "team-results", "prefix": "qaboard/", "region": "eu-west-1"}
  url = 's3://team-results/qaboard/exports/alice/2027-04-01-night-0123abcd/'
  assert export_bucket.sync_command(aws, url) == f"aws s3 sync {url} 2027-04-01-night-0123abcd"
  assert export_bucket.console_url(aws, 'qaboard/exports/alice/2027-04-01-night-0123abcd/') == (
    "https://s3.console.aws.amazon.com/s3/buckets/team-results?region=eu-west-1&prefix=qaboard/exports/alice/2027-04-01-night-0123abcd/&showversions=false")
  # other storages: with their endpoint, and no console we know
  minio = {"provider": "s3", "bucket": "team-results", "endpoint": "https://minio.example.com", "region": "us-east-1"}
  assert export_bucket.sync_command(minio, url).endswith(" --endpoint-url https://minio.example.com")
  assert export_bucket.console_url(minio, 'qaboard/') is None


def test_copies_inside_one_storage_with_the_same_credentials():
  from backend import buckets
  from backend.api.export_bucket import same_storage
  def bucket(id, **options):
    return buckets.Bucket(id=id, scope='proj', url='s3://b/', options={"provider": "aws", "bucket": "b", "region": "eu-west-1", "credentials": "keys",
                                                                        "access_key_id": "AKIA1", **options})
  assert same_storage(bucket(1), bucket(1, access_key_id='AKIA2'))
  assert same_storage(bucket(1, bucket='runs'), bucket(2, bucket='exports'))
  assert not same_storage(bucket(1), bucket(2, access_key_id='AKIA2'))
  assert not same_storage(bucket(1), bucket(2, region='us-east-1'))

