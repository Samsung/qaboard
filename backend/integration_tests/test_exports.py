"""Exports from the web app (backend/api/export_to_folder.py): the web app says how to name files, the server previews and exports"""
import os
import csv
import json

import pytest

from .test_jobs import World, count_queries, storage, admin  # noqa: F401 (fixtures)


@pytest.fixture
def world(storage):
  return World(storage)


@pytest.fixture(autouse=True)
def every_destination(monkeypatch):
  """These tests export everywhere: zips, buckets and team machines too, not only what the server offers by default (storage.export_destinations)"""
  monkeypatch.setenv('QABOARD_EXPORT_DESTINATIONS', 'folder,zip,bucket,agent')


@pytest.fixture
def setup(world, admin, logged_in, storage):
  """Two new runs, and their reference runs on another commit. Exports go to storage.exports_root"""
  assert admin.post('/api/v1/admin/settings', json={"storage.exports_root": str(storage / 'exports')}).status_code == 200
  new_batch, ref_batch = world.batch('proj'), world.batch('proj', hexsha='b' * 40)
  new = [world.run(new_batch, deleted=False, files=True, size=10) for _ in range(2)]
  ref = [world.run(ref_batch, deleted=False, files=True, size=10) for _ in range(2)]
  world.commit()
  return logged_in('alice'), new, ref


def body(new, ref, **changes):
  """What the web app sends: reference runs are named like the new runs they're compared to"""
  runs = []
  for index, (n, r) in enumerate(zip(new, ref)):
    runs.append({"id": n.id, "side": "new", "fields": {"side": "new", "input": f"scene-{index}"}})
    runs.append({"id": r.id, "side": "reference", "fields": {"side": "v1.0", "input": f"scene-{index}"}})
  return {
    "project": "proj", "runs": runs, "files": "*.png", "template": "{input}__{settings}__{file}__{side}", "separator": "_",
    "type": "link", "folder": {"name": "night review", "id": "0123abcd"},
    "sides": {"new": {"project": "proj", "commit": "a" * 40, "batch": "default", "label": "new"},
              "reference": {"project": "proj", "commit": "b" * 40, "batch": "default", "label": "v1.0"}},
    **changes,
  }


def test_preview_then_export(setup, storage):
  from backend.models import Export
  alice, new, ref = setup
  preview = alice.post('/api/v1/exports/preview?project=proj', json=body(new, ref))
  assert preview.status_code == 200, preview.get_json()
  plan = preview.get_json()
  folder = plan["folder"]
  assert folder.startswith(str(storage / 'exports' / 'alice' / 'proj')) and folder.endswith('-night-review-0123abcd')
  # nothing is written
  assert not os.path.exists(folder)
  assert plan["nb_files"] == 4 and plan["nb_collisions"] == 0 and plan["nb_existing"] == 0 and plan["errors"] == []
  assert sorted(f["to"] for f in plan["files"]) == ['scene-0__image__new.png', 'scene-0__image__v1.0.png', 'scene-1__image__new.png', 'scene-1__image__v1.0.png']

  response = alice.post('/api/v1/exports?project=proj', json=body(new, ref))
  assert response.status_code == 200, response.get_json()
  result = response.get_json()
  assert result["folder"] == folder and result["nb_files_exported"] == 4 and result["errors"] == [] and result["export_id"]
  assert os.path.samefile(f"{folder}/scene-0__image__v1.0.png", ref[0].output_dir / 'image.png')
  # where each file comes from
  with open(f"{folder}/{result['mapping']}") as f:
    rows = list(csv.DictReader(f))
  assert {(r["name"], r["run"], r["side"]) for r in rows} >= {('scene-1__image__new.png', str(new[1].id), 'new')}
  details = json.loads(open(f"{folder}/0.export.json").read())
  assert details["template"] == "{input}__{settings}__{file}__{side}" and details["runs"][str(new[0].id)]["configurations"] == ['base']
  assert 'commit/' + 'a' * 40 in open(f"{folder}/0.qa.url").read()
  export = Export.query.filter(Export.path == folder).one()
  assert export.data["name"] == "night review" and export.created_by == 'alice'
  assert alice.get('/api/v1/storage/exports').get_json()["exports"][0]["name"] == "night review"

  # the same folder again: QA-Board made it, it replaces its files
  again = alice.post('/api/v1/exports/preview?project=proj', json=body(new, ref)).get_json()
  assert again["folder_exists"] and again["existing_policy"] == "replace" and again["nb_existing"] == 4


def test_next_to_the_runs_when_the_default_storage_is_not_ours(setup, admin, monkeypatch):
  """
  Bug: a project without a `storage` (its runs send their files) was said to be in /mnt/qaboard, also on servers with other
  $QABOARD_STORAGE_ROOTS: the folder proposed by default was refused
  """
  import sys
  from pathlib import Path
  alice, new, ref = setup
  root = os.environ['QABOARD_STORAGE_ROOTS'].split(':')[0]
  assert admin.post('/api/v1/admin/settings', json={"storage.exports_root": None}).status_code == 200
  project = sys.modules['backend.models.Project']
  monkeypatch.setattr(project, 'default_outputs_root', Path('/not/ours'))
  project._storage_roots.cache_clear()
  try:
    result = alice.post('/api/v1/exports?project=proj', json=body(new, ref))
  finally:
    project._storage_roots.cache_clear()
  assert result.status_code == 200, result.get_json()
  folder = Path(result.get_json()["folder"])
  assert folder.is_relative_to(Path(root) / 'proj') and folder.parent.name == 'share'
  # one we can't write in: which ones we can
  refused = alice.post('/api/v1/exports/preview?project=proj', json=body(new, ref, folder={"path": "/home/alice/exports"}))
  assert refused.status_code == 403
  error = refused.get_json()["error"]
  assert "/home/alice/exports" in error and root in error


def test_previews_read_their_runs_together(setup, world):
  """Named by their public ids, like the web app does: not a query for each run"""
  from backend.models import Output
  alice, new, ref = setup
  def preview(count):
    runs = [{"id": o.public_id, "side": "new"} for o in Output.query.order_by(Output.id).limit(count)]
    assert len(runs) == count and all(r["id"] for r in runs)
    # the session's rows are gone: what's counted is what the preview reads
    return count_queries(lambda: alice.post('/api/v1/exports/preview?project=proj', json=body(new, ref, runs=runs)))
  few = preview(2)
  batch = world.batch('proj', label='more')
  for _ in range(6):
    world.run(batch, deleted=False, files=True, size=10)
  world.commit()
  assert preview(10) == few
  # what no run has is named, in the order asked
  unknown = alice.post('/api/v1/exports/preview?project=proj', json=body(new, ref, runs=[{"id": 'b' * 16}, {"id": new[0].id}, {"id": 'a' * 16}]))
  assert unknown.status_code == 404 and unknown.get_json()["error"] == f"Unknown runs: {'b' * 16}, {'a' * 16}"


def test_names_must_be_unique(setup, storage):
  alice, new, ref = setup
  same_names = body(new, ref, template="{file}", folder={"id": "1111aaaa"})
  plan = alice.post('/api/v1/exports/preview?project=proj', json=same_names).get_json()
  assert plan["nb_collisions"] == 1 and plan["collisions"][0]["to"] == "image.png" and plan["collisions"][0]["count"] == 4
  response = alice.post('/api/v1/exports?project=proj', json=same_names)
  assert response.status_code == 409, response.get_json()
  assert not any((storage / 'exports').rglob('*1111aaaa*'))
  # names are case-insensitive, like on Windows shares
  cases = body(new[:1], ref[:1], template="{side}__{file}")
  cases["runs"][1]["fields"]["side"] = "NEW"
  assert alice.post('/api/v1/exports/preview?project=proj', json=cases).get_json()["nb_collisions"] == 1


def test_bad_requests(setup):
  alice, new, ref = setup
  def status(**changes):
    return alice.post('/api/v1/exports/preview?project=proj', json=body(new, ref, **changes)).status_code
  assert status(template="{input}__{nope}") == 400
  assert status(files="../*.png") == 400
  assert status(files="/etc/*") == 400
  assert status(runs=[{"id": 999999, "side": "new"}]) == 404
  assert status(folder={"id": "../../x"}) == 400
  assert status(folder={"path": "/etc"}) == 403
  assert status(type="move") == 400


def test_into_someone_s_folder(setup, storage):
  """In a folder that was there, files are added, and what's there is kept"""
  alice, new, ref = setup
  theirs = storage / 'team'
  theirs.mkdir()
  (theirs / 'scene-0__image__new.png').write_text('precious')
  request = body(new, ref, folder={"path": str(theirs), "id": "2222bbbb"})
  plan = alice.post('/api/v1/exports/preview?project=proj', json=request).get_json()
  assert plan["existing_policy"] == "keep" and plan["existing"] == ['scene-0__image__new.png']
  result = alice.post('/api/v1/exports?project=proj', json=request).get_json()
  assert result["nb_files_exported"] == 3 and result["nb_skipped"] == 1 and result["export_id"] is None
  assert (theirs / 'scene-0__image__new.png').read_text() == 'precious'
  assert (theirs / '0.export.csv').exists()
  # another export there doesn't replace the first one's mapping
  result = alice.post('/api/v1/exports?project=proj', json={**request, "folder": {"path": str(theirs), "id": "3333cccc"}}).get_json()
  assert result["mapping"] == '0.export-3333cccc.csv'


def test_folders_from_the_template(setup, storage):
  alice, new, ref = setup
  request = body(new, ref, template="{side}/{input}__{file}", folder={"id": "4444dddd"})
  result = alice.post('/api/v1/exports?project=proj', json=request).get_json()
  folder = result["folder"]
  assert sorted(os.listdir(f"{folder}/new")) == sorted(os.listdir(f"{folder}/v1.0")) == ['scene-0__image.png', 'scene-1__image.png']


def test_paths_windows_can_open(setup, storage):
  """By default, paths must be short enough for Windows. Users who don't open them on Windows can turn it off"""
  alice, new, ref = setup
  deep = storage / ('very-long-folder-name-' * 10)
  deep.mkdir()
  request = body(new, ref, folder={"path": str(deep), "id": "5555eeee"})
  plan = alice.post('/api/v1/exports/preview?project=proj', json=request).get_json()
  assert plan["windows"] and plan["nb_too_long"] == 4 and plan["too_long"][0]["length"] > plan["max_path"]
  response = alice.post('/api/v1/exports?project=proj', json=request)
  assert response.status_code == 409 and 'too long for Windows' in response.get_json()["error"]
  assert not any(p.name.endswith('.png') for p in deep.iterdir())
  result = alice.post('/api/v1/exports?project=proj', json={**request, "windows": False}).get_json()
  assert result["nb_too_long"] == 0 and result["nb_files_exported"] == 4


def test_the_older_api_is_unchanged(setup, storage):
  """Scripts still call /api/v1/export: same names, same files, and it says it's deprecated"""
  alice, new, ref = setup
  folder = storage / 'v1'
  response = alice.post(f'/api/v1/export/?project=proj&new_commit_id={"a" * 40}&ref_commit_id={"b" * 40}&path=*.png&export_dir={folder}')
  # the reference runs are on other inputs here: only the new runs are exported
  assert response.status_code == 200 and response.get_json()["nb_files_exported"] == 2, response.get_json()
  assert response.headers["Deprecation"] == "true" and '/api/v1/exports' in response.headers["Link"]
  assert (folder / '0.common.json').exists() and not (folder / '0.export.csv').exists()


def test_downloaded_as_a_zip(setup, storage, logged_in, admin):
  """The same files and report in a zip, sent while it's written; servers whose folders nobody opens only send zips"""
  import io
  import zipfile
  alice, new, ref = setup
  request = body(new, ref)
  preview = alice.post('/api/v1/exports/zip/preview?project=proj', json=request).get_json()
  assert preview["limit"]["bytes"] == 40 and preview["filename"] == f"proj-{'a' * 8}-night-review.zip" and "folder" not in preview
  # what the web app submits: a form, into a hidden frame, from its own pages
  response = alice.post('/api/v1/exports/zip?project=proj', data={"request": json.dumps(request)}, headers={"Origin": "http://localhost"})
  assert response.status_code == 200 and response.mimetype == 'application/zip' and response.headers["X-Accel-Buffering"] == "no"
  archive = zipfile.ZipFile(io.BytesIO(response.data))
  assert sorted(archive.namelist()) == sorted([f["to"] for f in preview["files"]] + ['0.export.csv', '0.export.json', '0.qa.html', '0.qa.url'])
  assert archive.read('scene-0__image__v1.0.png') == (ref[0].output_dir / 'image.png').read_bytes()
  # nothing written in the storage
  assert not (storage / 'exports').exists() or not any((storage / 'exports').rglob('*.png'))
  # not from another website's form
  refused = alice.post('/api/v1/exports/zip?project=proj', data={"request": json.dumps(request)}, headers={"Origin": "https://elsewhere.example"})
  assert refused.status_code == 403 and refused.get_json()["reason"] == "cross_site_write"

  assert admin.post('/api/v1/admin/settings', json={"storage.shared_folders": False}).status_code == 200
  try:
    refused = alice.post('/api/v1/exports/preview?project=proj', json=body(new, ref))
    assert refused.status_code == 400 and refused.get_json()["reason"] == "no_shared_paths"
    legacy = alice.post(f'/api/v1/export/?project=proj&new_commit_id={"a" * 40}&path=*.png')
    assert legacy.status_code == 400 and legacy.get_json()["reason"] == "no_shared_paths"
    assert alice.post('/api/v1/exports/zip?project=proj', json=request).status_code == 200
  finally:
    assert admin.post('/api/v1/admin/settings', json={"storage.shared_folders": True}).status_code == 200


def test_what_the_server_offers(setup, admin, monkeypatch):
  """
  storage.export_destinations: by default folders where people open the server's storage, zips elsewhere; the
  project's bucket and team machines only when admins list them. /api/v1/config says which, the others are refused
  """
  monkeypatch.delenv('QABOARD_EXPORT_DESTINATIONS')
  alice, new, ref = setup
  request = body(new, ref)
  def refused(url):
    response = alice.post(url, json=request)
    return response.status_code, response.get_json().get('reason'), response.get_json().get('destinations')
  assert alice.get('/api/v1/config').get_json()['exports'] == {'destinations': ['folder']}
  assert alice.post('/api/v1/exports/preview?project=proj', json=request).status_code == 200
  for url in ('/api/v1/exports/zip/preview', '/api/v1/exports/zip', '/api/v1/exports/archive', '/api/v1/exports/bucket/preview', '/api/v1/exports/agent'):
    assert refused(f'{url}?project=proj') == (400, 'export_destination_off', ['folder']), url
  assert admin.post('/api/v1/admin/settings', json={"storage.shared_folders": False}).status_code == 200
  try:
    assert alice.get('/api/v1/config').get_json()['exports'] == {'destinations': ['zip']}
    assert alice.post('/api/v1/exports/zip/preview?project=proj', json=request).status_code == 200
    assert refused('/api/v1/exports/preview?project=proj') == (400, 'no_shared_paths', None)
    assert refused('/api/v1/exports/bucket/preview?project=proj') == (400, 'export_destination_off', ['zip'])
  finally:
    assert admin.post('/api/v1/admin/settings', json={"storage.shared_folders": True}).status_code == 200
  # admins choose
  assert admin.post('/api/v1/admin/settings', json={"storage.export_destinations": ["nope"]}).status_code == 400
  assert admin.post('/api/v1/admin/settings', json={"storage.export_destinations": ["zip", "bucket"]}).status_code == 200
  assert alice.get('/api/v1/config').get_json()['exports'] == {'destinations': ['zip', 'bucket']}
  assert alice.post('/api/v1/exports/zip/preview?project=proj', json=request).status_code == 200
  assert refused('/api/v1/exports/preview?project=proj') == (400, 'export_destination_off', ['zip', 'bucket'])
  # the project has no bucket for exports: the bucket refuses it, not the server
  assert refused('/api/v1/exports/bucket?project=proj') == (400, 'no_exports_bucket', None)
  assert refused(f'/api/v1/export/?project=proj&new_commit_id={"a" * 40}&path=*.png')[:2] == (400, 'export_destination_off')


def test_folders_people_choose_on_windows(setup, storage, monkeypatch):
  """"A folder I choose": Windows paths on the shares the server maps, as people paste them; others say which shares it knows"""
  import qaboard.compat
  alice, new, ref = setup
  monkeypatch.setattr(qaboard.compat, 'mappings', (('\\\\NAS\\Algo', str(storage)),))
  pasted = ' "\\\\nas\\algo\\exports/mine" '
  response = alice.post('/api/v1/exports?project=proj', json=body(new, ref, folder={"path": pasted, "id": "0123abcd"}))
  assert response.status_code == 200, response.get_json()
  assert response.get_json()["folder"] == str(storage / 'exports' / 'mine') and response.get_json()["nb_files_exported"] == 4
  refused = alice.post('/api/v1/exports/preview?project=proj', json=body(new, ref, folder={"path": 'X:\\mine', "id": "0123abcd"}))
  assert refused.status_code == 400 and refused.get_json()["reason"] == "unknown_windows_share" and refused.get_json()["shares"] == ['\\\\NAS\\Algo']
  assert refused.get_json()["error"] == ("QA-Board doesn't know where X:\\mine is: it isn't on a share of its storage. "
                                          "The shares it knows are \\\\NAS\\Algo: choose a folder there, or give its Linux path.")


def test_zips_dont_send_links_to_the_servers_files(setup, storage, tmp_path):
  """A run's link to a file outside the storage: refused, said in the report, never sent"""
  import io
  import zipfile
  alice, new, ref = setup
  secret = tmp_path / 'secret.png'
  secret.write_bytes(b'the server only')
  (new[0].output_dir / 'secret.png').symlink_to(secret)
  response = alice.post('/api/v1/exports/zip?project=proj', json=body(new, ref))
  assert response.status_code == 200, response.get_json()
  archive = zipfile.ZipFile(io.BytesIO(response.data))
  assert not [name for name in archive.namelist() if 'secret' in name] and b'the server only' not in response.data
  [problem] = json.loads(archive.read('0.export.json'))["problems"]
  assert problem["code"] == "RefusedFile" and problem["examples"][0]["to"] == 'scene-0__secret__new.png'
  assert 'scene-0__secret__new.png' in archive.read('0.export-errors.txt').decode()


def test_exports_by_link(setup, storage, admin, make_client, logged_in):
  """Big exports: a job writes the zip on the server, the download link goes by email and in Storage usage → Exports"""
  import io
  import zipfile
  from backend import export_jobs
  from backend.database import db_session
  from backend.models import Export
  from .test_jobs import run_jobs
  alice, new, ref = setup
  request = body(new, ref)
  # below the threshold, a zip is downloaded right away
  preview = alice.post('/api/v1/exports/zip/preview?project=proj', json=request).get_json()
  assert preview["delivery"] == "download" and preview["archive"]["from"] == 200 * 1024 * 1024 and preview["archive"]["available"]
  assert admin.post('/api/v1/admin/settings', json={"storage.export_link_from_mb": 0}).status_code == 200
  try:
    preview = alice.post('/api/v1/exports/zip/preview?project=proj', json=request).get_json()
    assert preview["delivery"] == "archive"
    later = alice.post('/api/v1/exports/archive/preview?project=proj', json=request).get_json()
    assert later["delivery"] == "archive" and later["destination"] == "archive" and later["nb_files"] == 4 and later["refusal"] is None

    response = alice.post('/api/v1/exports/archive?project=proj', json=request)
    assert response.status_code == 201, response.get_json()
    export = response.get_json()
    assert export["destination"] == "archive" and export["state"] == "queued" and export["filename"] == preview["filename"]
    assert "download_url" not in export
    from backend.models import AuditEvent
    [event] = AuditEvent.query.filter(AuditEvent.action == 'storage.start_export').all()
    assert event.actor_label == 'alice' and event.project_id == 'proj' and event.meta["destination"] == "archive" and event.meta["nb_files"] == 4
    # not yet, and not for others
    not_yet = alice.get(f"/api/v1/exports/{export['id']}/download")
    assert not_yet.status_code == 409 and not_yet.get_json()["reason"] == "export_not_ready"
    # a browser opening the link goes to the export in the web app, that says why
    browser = alice.get(f"/api/v1/exports/{export['id']}/download", headers={"Accept": "text/html"})
    assert browser.status_code == 302 and browser.headers["Location"] == f"/storage/exports?export={export['id']}&problem=export_not_ready"
    bob = logged_in('bob')
    assert bob.get(f"/api/v1/exports/{export['id']}").status_code == 404
    assert bob.get(f"/api/v1/exports/{export['id']}/download").status_code == 404

    run_jobs()
    done = alice.get(f"/api/v1/exports/{export['id']}").get_json()
    assert done["state"] == "done", done
    assert done["progress"]["files"] == 4 and done["download_url"] == f"/api/v1/exports/{export['public_id'] or export['id']}/download" and done["expires_at"]
    download = alice.get(done["download_url"])
    assert download.status_code == 200 and download.mimetype == 'application/zip'
    assert preview["filename"] in download.headers["Content-Disposition"]
    archive = zipfile.ZipFile(io.BytesIO(download.data))
    assert sorted(archive.namelist()) == sorted([f["to"] for f in preview["files"]] + ['0.export.csv', '0.export.json', '0.qa.html', '0.qa.url'])
    assert archive.read('scene-0__image__v1.0.png') == (ref[0].output_dir / 'image.png').read_bytes()
    # admins can download it too; listed with the others
    assert admin.get(done["download_url"]).status_code == 200
    [listed] = [e for e in alice.get('/api/v1/storage/exports').get_json()["exports"] if e["id"] == export["id"]]
    assert listed["state"] == "done" and listed["destination"] == "archive" and listed["download_url"]
    assert listed["destination_label"] == "A zip to download" and listed["where"] == preview["filename"]
    # links from an email: browsers sign in first
    signed_out = make_client().get(done["download_url"], headers={"Accept": "text/html"})
    assert signed_out.status_code == 302 and signed_out.headers["Location"].startswith('/login?next=%2Fapi%2Fv1%2Fexports%2F')
    assert make_client().get(done["download_url"]).status_code == 401

    # once expired, the archive is deleted
    path = db_session.get(Export, export["id"]).path
    assert os.path.isfile(path)
    db_session.expire_all()
    row = db_session.get(Export, export["id"])
    row.expires_at = export_jobs.utcnow() - __import__('datetime').timedelta(days=1)
    db_session.commit()
    assert export_jobs.expire()["expired"] == 1
    run_jobs()
    db_session.expire_all()
    assert not os.path.exists(path) and db_session.get(Export, export["id"]).deleted_at is not None
    assert AuditEvent.query.filter(AuditEvent.action == 'storage.delete_exports', AuditEvent.actor_label == 'retention').count() == 1
    # gone: when, and why
    expired = alice.get(f"/api/v1/exports/{export['id']}")
    assert expired.status_code == 410 and expired.get_json()["reason"] == "export_gone" and expired.get_json()["expired"] is True
    assert "keeps prepared zips and failed exports 7 days" in expired.get_json()["error"] and expired.get_json()["project_id"] == "proj"
    assert alice.get(done["download_url"]).status_code == 410
    browser = alice.get(done["download_url"], headers={"Accept": "text/html"})
    assert browser.status_code == 302 and browser.headers["Location"].endswith("&problem=export_gone")
    assert bob.get(f"/api/v1/exports/{export['id']}").status_code == 404
  finally:
    assert admin.post('/api/v1/admin/settings', json={"storage.export_link_from_mb": 200}).status_code == 200


def test_exports_by_link_refused(setup, storage, admin, monkeypatch):
  """Above what the server moves at most: refused like a zip, with `limit`. Without a folder for archives: refused"""
  alice, new, ref = setup
  request = body(new, ref)
  monkeypatch.setenv('QABOARD_EXPORT_DOWNLOAD_MAX_MB', '0.00001')
  refused = alice.post('/api/v1/exports/archive?project=proj', json=request)
  assert refused.status_code == 413 and 'export' not in refused.get_json().get('state', '')
  preview = alice.post('/api/v1/exports/archive/preview?project=proj', json=request).get_json()
  assert preview["limit"]["error"] and preview["limit"]["bytes"] == 40
  monkeypatch.delenv('QABOARD_EXPORT_DOWNLOAD_MAX_MB')
  # no archives without a folder the server writes them in
  from backend import export_jobs
  monkeypatch.setattr(export_jobs, 'archives_root', lambda: None)
  assert alice.post('/api/v1/exports/zip/preview?project=proj', json=request).get_json()["archive"]["available"] is False
  # the preview says why it can't be made, like the export would
  refusal = alice.post('/api/v1/exports/archive/preview?project=proj', json=request).get_json()["refusal"]
  assert refusal["reason"] == "no_archives" and refusal["message"]
  refused = alice.post('/api/v1/exports/archive?project=proj', json=request)
  assert refused.status_code == 400 and refused.get_json()["reason"] == "no_archives"


class Report:
  """What the `export` job's DatabaseReporter says to export_jobs.run: whether to stop, and why"""
  def __init__(self, stop=False, interrupted=False, taken_over=False, cancelled=False):
    self.stop, self.interrupted, self.taken_over, self.cancelled = stop, interrupted, taken_over, cancelled
    self.logs, self.values = [], {}

  def should_stop(self):
    return self.stop

  def log(self, message):
    self.logs.append(message)

  def set(self, **values):
    self.values.update(values)


@pytest.fixture
def archives(setup, storage, admin, monkeypatch):
  """Every zip is prepared (an archive). Returns (alice, a function that asks for one: its record)"""
  from backend import export_jobs
  alice, new, ref = setup
  assert admin.post('/api/v1/admin/settings', json={"storage.export_link_from_mb": 0}).status_code == 200
  monkeypatch.setattr(export_jobs, 'TICK_EVERY', 0)

  def ask(**changes):
    response = alice.post('/api/v1/exports/archive?project=proj', json=body(new, ref, **changes))
    assert response.status_code == 201, response.get_json()
    return response.get_json()
  yield alice, ask
  assert admin.post('/api/v1/admin/settings', json={"storage.export_link_from_mb": 200}).status_code == 200


def row_of(export):
  from backend.database import db_session
  from backend.models import Export
  db_session.expire_all()
  return db_session.get(Export, export["id"])


def test_deleting_exports_still_made(archives):
  """Deleted while queued: the job that makes it and the deletion both run, whatever their order, and it's deleted"""
  from .test_jobs import run_jobs
  alice, ask = archives
  export = ask()
  response = alice.post('/api/v1/storage/exports/delete', json={"ids": [export["id"]]})
  assert response.status_code == 201, response.get_json()
  # the export ends first (it changed since the deletion was asked)
  from backend.jobs.worker import Worker
  assert Worker(poll_seconds=0, echo=False).run_next('exports:0')
  assert row_of(export).state == 'done'
  run_jobs()
  row = row_of(export)
  assert row.deleted_at is not None and not os.path.exists(row.path) and not os.path.exists(os.path.dirname(row.path))


def test_exports_have_a_lane_of_their_own(archives):
  """A long export doesn't hold back people's deletions (the interactive lane), nor the maintenance jobs"""
  from backend.jobs import queue
  from backend.models import Job
  alice, ask = archives
  export = ask()
  first = ask(folder={"name": "second", "id": "2222bbbb"})
  delete = alice.post('/api/v1/storage/exports/delete', json={"ids": [export["id"]]}).get_json()["job"]
  assert queue.claim('test', lane='maintenance') is None
  assert queue.claim('test', lane='interactive') == delete["id"]
  # the oldest export first
  claimed = queue.claim('test', lane='exports')
  assert claimed == row_of(export).job_id and queue.claim('test', lane='exports') == row_of(first).job_id
  assert {j.kind for j in Job.query.filter(Job.status == 'running')} == {'delete_exports', 'export'}


def test_a_stopping_worker_leaves_the_export_queued(archives):
  """A deploy stops the worker while it writes: the export is queued again, saved, and nothing is left"""
  from backend import export_jobs
  _, ask = archives
  export = ask()
  assert export_jobs.run(export["id"], Report(stop=True, interrupted=True)) == 'queued'
  row = row_of(export)
  assert row.state == 'queued' and row.message is None and not os.path.exists(row.path)
  # cancelled by admins: failed, in words
  assert export_jobs.run(export["id"], Report(stop=True, cancelled=True)) == 'failed'
  row = row_of(export)
  assert row.state == 'failed' and "it was cancelled" in row.message and row.expires_at is not None


def test_a_worker_that_lost_the_job_leaves_the_export(archives):
  """Another worker took the job over: it writes the export, this one stops without failing it nor removing its files"""
  from backend import export_jobs
  _, ask = archives
  export = ask()
  assert export_jobs.run(export["id"], Report(stop=True, taken_over=True)) == 'running'
  row = row_of(export)
  assert row.state == 'running' and row.message is None


def test_exports_deleted_as_they_end_leave_nothing(archives, monkeypatch):
  """Deleted between its last file and `done`: its zip is removed, not kept for nobody"""
  from backend import export_jobs
  from backend.database import db_session
  from backend.models import Export
  _, ask = archives
  export = ask()
  finish = export_jobs.finish

  def deleted_first(row, **kwargs):
    db_session.query(Export).filter(Export.id == row.id).update({"deleted_at": export_jobs.utcnow(), "deleted_by": 'alice'})
    db_session.commit()
    return finish(row, **kwargs)
  monkeypatch.setattr(export_jobs, 'finish', deleted_first)
  monkeypatch.setattr(export_jobs, 'notify', lambda row: pytest.fail("nobody to tell"))
  assert export_jobs.run(export["id"], Report()) == 'deleted'
  row = row_of(export)
  assert row.state != 'done' and not os.path.exists(row.path) and not os.path.exists(os.path.dirname(row.path))


def test_the_list_finds_the_export_a_link_names(archives):
  """Storage usage → Exports?export=<id>: its record, wherever it is in the list, and still when it's deleted"""
  from .test_jobs import run_jobs
  alice, ask = archives
  export = ask()
  ref = export["public_id"] or export["id"]
  listed = alice.get('/api/v1/storage/exports', query_string={"export": ref}).get_json()
  assert listed["linked"]["id"] == export["id"] and listed["linked"]["state"] == "queued"
  # being made: first
  assert listed["exports"][0]["id"] == export["id"]
  alice.post('/api/v1/storage/exports/delete', json={"ids": [export["id"]]})
  run_jobs()
  linked = alice.get('/api/v1/storage/exports', query_string={"export": ref}).get_json()["linked"]
  assert linked["deleted_at"] and linked["can_delete"] is False
  assert alice.get('/api/v1/storage/exports', query_string={"export": "nope"}).get_json()["linked"] is None
