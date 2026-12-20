"""
Exports made later (backend/export_jobs.py): when a zip goes by link, what the record says, the email.
The job itself, the download and the retention run on PostgreSQL: integration_tests/test_exports.py
"""
import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def settings():
  return {'storage.export_link_from_mb': 200, 'storage.export_link_days': 7, 'storage.exports_root': '/exports', 'web.app_name': ''}


@pytest.fixture
def export_jobs(monkeypatch, settings):
  """export_jobs, its settings in `settings`, the real destinations (export_destinations/), without a database"""
  from backend import export_jobs, quotas
  from backend import settings as settings_module
  monkeypatch.setattr(export_jobs, 'setting', lambda key: settings.get(key))
  monkeypatch.setattr(settings_module, 'setting', lambda key: None)
  monkeypatch.setattr(quotas, 'public_url', lambda: 'https://qa.example.com')
  return export_jobs


@pytest.fixture
def bucket(monkeypatch):
  """The project's bucket for exports, as buckets.of_url finds it"""
  from backend import buckets
  bucket = SimpleNamespace(url='s3://team-results/qaboard/', deletes=True, options={"provider": "aws", "bucket": "team-results", "region": "eu-west-1"})
  monkeypatch.setattr(buckets, 'of_url', lambda url, project_id: bucket if url.startswith(bucket.url) else None)
  return bucket


def test_big_zips_are_prepared(export_jobs, settings, monkeypatch):
  MB = 1024 * 1024
  assert export_jobs.archives_root() == Path('/exports/.archives')
  assert export_jobs.delivery(200 * MB) == 'download' and export_jobs.delivery(200 * MB + 1) == 'archive'
  # 0: always prepared
  settings['storage.export_link_from_mb'] = 0
  assert export_jobs.delivery(1) == 'archive'
  # nowhere to keep them: downloaded, as before
  monkeypatch.setattr(export_jobs, 'archives_root', lambda: None)
  assert export_jobs.delivery(10 ** 12) == 'download'
  monkeypatch.setattr(export_jobs, 'email_to', lambda user_name: None)
  assert export_jobs.later_info('alice') == {"archive": {"from": 0, "days": 7, "available": False}, "email": None}


def test_without_an_exports_folder_archives_go_with_uploads(export_jobs, settings, monkeypatch):
  from backend import uploads
  settings['storage.exports_root'] = None
  monkeypatch.setattr(uploads, 'upload_root', lambda: '/uploads')
  assert export_jobs.archives_root() == Path('/uploads/.archives')
  monkeypatch.setattr(uploads, 'upload_root', lambda: None)
  assert export_jobs.archives_root() is None


def archive(**fields):
  return SimpleNamespace(**{
    "id": 3, "public_id": 'abcdefghijklmnop', "destination": 'archive', "state": 'done', "message": None, "deleted_at": None,
    "expires_at": datetime.datetime(2027, 4, 20, 10, 0), "files": 8, "bytes": 3 * 1024 ** 2, "project_id": 'proj', "hexsha": 'a' * 40,
    "data": {"name": 'night', "filename": 'proj-aaaaaaaa-night.zip', "nb_files": 8, "nb_done": 8, "nb_failed": 0}, **fields,
  })


def test_what_the_record_says(export_jobs, bucket):
  assert export_jobs.serialize(SimpleNamespace(destination='folder', state=None, message=None, expires_at=None, data=None, path='/exports/alice/x', deleted_at=None)) == {
    "destination": 'folder', "state": 'done', "message": None, "expires_at": None, "progress": {"files": None, "done": None, "failed": None},
    "destination_label": 'A folder', "where": '/exports/alice/x',
  }
  done = export_jobs.serialize(archive())
  assert done == {
    "destination": 'archive', "state": 'done', "message": None, "expires_at": '2027-04-20T10:00:00Z',
    "progress": {"files": 8, "done": 8, "failed": 0}, "destination_label": 'A zip to download', "filename": 'proj-aaaaaaaa-night.zip',
    "where": 'proj-aaaaaaaa-night.zip', "download_url": '/api/v1/exports/abcdefghijklmnop/download',
  }
  # no link before it's ready
  assert 'download_url' not in export_jobs.serialize(archive(state='running'))
  # a destination this server doesn't know anymore
  assert 'download_url' not in export_jobs.serialize(archive(destination='elsewhere'))
  # the bucket: where, and whether deleting it deletes its files
  url = f"{bucket.url}exports/alice/proj/2027-04-01-night-0123abcd/"
  in_bucket = export_jobs.serialize(archive(destination='bucket', path=url))
  assert (in_bucket['where'], in_bucket['bucket_url'], in_bucket['bucket_deletes']) == (url, url, True)
  assert in_bucket['sync_command'] == f"aws s3 sync {url} 2027-04-01-night-0123abcd"
  bucket.deletes = False
  assert export_jobs.serialize(archive(destination='bucket', path=url))['bucket_deletes'] is False
  # an agent: its name and folder, not to parse out of a string
  on_agent = export_jobs.serialize(archive(destination='agent', data={"agent": 'lab', "root": 'results', "folder": 'alice/proj/x', "agent_path": '/data/results/alice/proj/x'}))
  assert on_agent['agent'] == {"name": 'lab', "root": 'results', "folder": 'alice/proj/x'}
  assert (on_agent['where'], on_agent['agent_path'], on_agent['destination_label']) == ('results/alice/proj/x on lab', '/data/results/alice/proj/x', 'A team machine')


def test_the_email(export_jobs):
  from backend.notifications.exports import render_export_email
  export = archive()
  subject, html, text = render_export_email(export, export_jobs.serialize(export), 'https://qa.example.com/storage/exports?export=abcdefghijklmnop')
  # which export, of which project
  assert subject == "[proj] Your export “night” is ready to download: proj-aaaaaaaa-night.zip"
  assert 'https://qa.example.com/api/v1/exports/abcdefghijklmnop/download' in html and 'https://qa.example.com/api/v1/exports/abcdefghijklmnop/download' in text
  assert '8 files, 3 MB' in text and 'Tuesday April 20' in text
  failed = archive(state='failed', message='The disk is full.')
  subject, html, text = render_export_email(failed, export_jobs.serialize(failed), 'https://qa.example.com/storage/exports?export=abcdefghijklmnop')
  assert subject == "[proj] Your export “night” failed" and 'The disk is full.' in text and '/download' not in text
  # what to do next: export again, from the commit
  assert f"https://qa.example.com/proj/commit/{'a' * 40}" in html and 'Export again' in html
  # failed exports expire too, but nothing to keep until then
  assert 'Tuesday April 20' not in text


def test_the_email_of_an_export_to_the_projects_bucket(export_jobs, bucket):
  from backend.notifications.exports import render_export_email
  url = f"{bucket.url}exports/alice/proj/2027-04-01-night-0123abcd/"
  export = archive(destination='bucket', path=url, expires_at=None, data={"name": 'night', "nb_files": 8, "nb_done": 8, "nb_failed": 0})
  subject, html, text = render_export_email(export, export_jobs.serialize(export), 'https://qa.example.com/storage/exports?export=abcdefghijklmnop')
  assert subject == "[proj] Your export “night” is in the project's bucket"
  assert f"8 files, 3 MB, in {url}" in text and f"aws s3 sync {url}" in text and f"aws s3 sync {url}" in html
  assert 'Download' not in html and '/download' not in text and 'https://s3.console.aws.amazon.com' in html
  # people need their own access to the bucket
  assert "your own access to the bucket" in text


def test_the_email_of_an_export_to_a_team_machine(export_jobs):
  from backend.notifications.exports import render_export_email
  path = '/data/results/alice/proj/2027-04-01-night-0123abcd'
  export = archive(destination='agent', expires_at=None, bytes=None,
                   data={"name": 'night', "nb_files": 8, "nb_done": 8, "nb_failed": 0, "agent": 'lab-pc', "root": 'results',
                         "folder": 'alice/proj/2027-04-01-night-0123abcd', "agent_path": path})
  subject, html, text = render_export_email(export, export_jobs.serialize(export), 'https://qa.example.com/storage/exports?export=abcdefghijklmnop')
  assert subject == f"[proj] Your export “night” is on lab-pc: {path}"
  assert f"8 files in {path}, on lab-pc." in text
  assert 'Download' not in html and '/download' not in text and 'aws s3' not in text and 'Storage usage' in html
