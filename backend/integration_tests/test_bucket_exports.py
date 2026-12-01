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
  assert preview["download_max"] == 4096 and preview["download_bytes"] > 4096
  assert "QA-Board downloads at most 4 KB per export (QABOARD_EXPORT_DOWNLOAD_MAX_MB" in preview["download_error"]
  response = export(team['alice'], run_id, folder)
  assert response.status_code == 413 and response.get_json()["error"] == preview["download_error"] and not folder.exists()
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
