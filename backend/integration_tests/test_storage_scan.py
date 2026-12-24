"""What deleted runs leave, deletion rules, exports, and storage scans: finding and cleaning what QA-Board doesn't track"""
import os
import json
import datetime
from pathlib import Path

import pytest

from .test_jobs import World, run_jobs, exists, storage, admin, start, job  # noqa: F401 (fixtures)
from .test_storage_usage import refresh, GB


@pytest.fixture
def world(storage):
  return World(storage)


@pytest.fixture
def alice(logged_in):
  return logged_in('alice')


def write(path: Path, size=10, name='image.png'):
  path.mkdir(parents=True, exist_ok=True)
  (path / name).write_bytes(b'x' * size)
  return path


# ---------------------------------------------------------------------------
# What deleted runs leave
# ---------------------------------------------------------------------------

def test_soft_deletes_measure_what_they_leave(alice, world, storage):
  from backend.models import Output
  batch = world.batch('proj')
  run = world.run(batch, deleted=False, user='alice', size=10 * GB, files=True)
  # a file the manifest doesn't list: soft deletes keep it
  (run.output_dir / 'log.txt').write_bytes(b'l' * 1000)
  batch_id = batch.id
  world.commit()
  assert alice.delete(f'/api/v1/batch/{batch_id}?soft=true').status_code == 200
  output = world.db.get(Output, run.id)
  world.db.refresh(output)
  assert output.deleted and output.data['storage_left'] == 1000 + len('{"image.png": {"st_size": 10}}') and output.data['deleted_at']
  totals = alice.get('/api/v1/storage/overview').get_json()["totals"]
  assert totals["bytes"] == 0 and totals["deleted"] == {"runs": 1, "bytes": output.data['storage_left'], "unmeasured": 0}


def test_partial_deletes_update_the_size(world, storage):
  from backend.models import Output
  batch = world.batch('proj')
  run = world.run(batch, deleted=False, size=10, files=True)
  world.commit()
  output = world.db.get(Output, run.id)
  output.delete(soft=True, filter='*.png')
  assert not output.deleted and output.data['storage'] == len('{"image.png": {"st_size": 10}}')


def test_measure_what_older_deletions_left(admin, alice, world, storage):
  batch = world.batch('proj')
  left = world.run(batch, deleted=True, user='alice', files=True)   # deleted before QA-Board measured
  gone = world.run(batch, deleted=True, user='alice')                # its folder is gone
  world.commit()
  refresh()
  assert alice.get('/api/v1/storage/overview').get_json()["totals"]["deleted"]["unmeasured"] == 2
  answer = start(admin, kind='measure_deleted')
  run_jobs()
  done = job(admin, answer["id"])
  assert done["status"] == 'done', done["error"]
  assert done["progress"]["runs_measured"] == 1 and done["progress"]["runs_without_files"] == 1
  assert alice.get('/api/v1/storage/overview').get_json()["totals"]["deleted"] == {"runs": 2, "bytes": 2, "unmeasured": 0}


# ---------------------------------------------------------------------------
# Deletion rules
# ---------------------------------------------------------------------------

def test_rules(admin, alice, world):
  world.project('proj', data={"qatools_config": {"storage": {"garbage": {"after": "2weeks", "artifacts": {"delete": True}}}}})
  world.project('other')
  world.commit()
  for body in [
    {"name": "Nightly purge", "kind": "hard_delete", "cron": "0 2 * * *", "timezone": "Asia/Jerusalem", "params": {"created_before": "1month"}},
    {"name": "Old results", "kind": "garbage_collect", "cron": "59 1 * * 6", "params": {"default_older_than": "1month"}},
    {"name": "Artifacts of others", "kind": "delete_artifacts", "cron": "0 3 1 * *", "params": {"projects": ["other"], "older_than": "2months"}},
    {"name": "Disabled", "kind": "hard_delete", "cron": "0 4 * * *", "enabled": False},
  ]:
    assert admin.post('/api/v1/admin/job-schedules', json=body).status_code == 201
  rules = alice.get('/api/v1/storage/rules?project=proj').get_json()
  assert [r["schedule"] for r in rules["rules"]] == ['Old results', 'Nightly purge'] or [r["schedule"] for r in rules["rules"]] == ['Nightly purge', 'Old results']
  by_name = {r["schedule"]: r for r in rules["rules"]}
  assert by_name['Nightly purge']["when"] == 'every day at 02:00 (Asia/Jerusalem)'
  assert by_name['Nightly purge']["detail"] == "Runs that were deleted created before 1month are removed for good, with what's left of their files."
  old = by_name['Old results']
  assert old["when"] == 'every Saturday at 01:59 (UTC)' and old["after"] == '2weeks'
  assert "(the project's retention)" in old["detail"] and "artifacts are deleted too" in old["detail"]
  retention = rules["settings"]["retention"]
  assert (retention["results"], retention["artifacts"], retention["source"]) == ("2weeks", "2weeks", "qaboard.yaml")
  other = alice.get('/api/v1/storage/rules?project=other').get_json()["rules"]
  assert {r["schedule"] for r in other} == {'Nightly purge', 'Old results', 'Artifacts of others'}
  assert {r["schedule"]: r for r in other}['Old results']["after"] == '1month'
  assert {r["schedule"]: r for r in other}['Artifacts of others']["when"] == 'on the 1st of every month at 03:00 (UTC)'


def test_cron_in_words():
  from backend.jobs.cron import describe
  assert describe('0 2 * * 1-5', 'UTC') == 'every weekday at 02:00 (UTC)'
  assert describe('15 * * * *') == 'every hour at :15'
  assert describe('*/10 2 * * *') == 'on the schedule "*/10 2 * * *" (UTC)'


def test_scan_finds_commits_folders_like_uploads_makes_them():
  # one pattern for both layouts, tested in tests/test_uploads.py
  from backend import uploads
  from backend.jobs.scan import commit_dirs_re
  assert commit_dirs_re is uploads.COMMIT_FOLDERS_IN_PATH

# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------

def test_exports(alice, logged_in, admin, world, storage):
  from backend.exports import record
  from backend.database import db_session
  run = write(storage / 'outputs' / 'run', size=1000)
  folder = storage / 'exports' / 'alice' / 'one'
  folder.mkdir(parents=True)
  os.link(run / 'image.png', folder / 'image@new.png')
  (folder / 'copy.png').write_bytes(b'c' * 500)
  (folder / '0.qa.url').write_text('[InternetShortcut]')
  export = record(folder, project_id='proj', hexsha='a' * 40, batch_label='default', user_name='alice', export_type='link', nb_files=2)
  db_session.commit()
  assert export.bytes == 1000 + 500 + len('[InternetShortcut]') and export.linked_bytes == 1000 and export.files == 3
  # again into the same folder
  record(folder, project_id='proj', user_name='alice')
  db_session.commit()
  listed = alice.get('/api/v1/storage/exports').get_json()
  assert [e["path"] for e in listed["exports"]] == [str(folder)] and listed["exports"][0]["exports"] == 2
  assert listed["totals"] == {"count": 1, "bytes": export.bytes, "linked_bytes": 1000}
  assert alice.get('/api/v1/storage/overview').get_json()["exports"]["count"] == 1
  bob = logged_in('bob')
  assert bob.get('/api/v1/storage/exports').get_json()["exports"] == []
  # others' exports answer like ids that don't exist: ids are sequential
  refused = bob.post('/api/v1/storage/exports/delete', json={"ids": [export.id]})
  absent = bob.post('/api/v1/storage/exports/delete', json={"ids": [export.id + 1000]})
  assert (refused.status_code, refused.get_json()) == (absent.status_code, absent.get_json()) and refused.status_code == 400
  assert str(folder) not in refused.get_data(as_text=True)
  answer = alice.post('/api/v1/storage/exports/delete', json={"ids": [export.id]})
  assert answer.status_code == 201
  run_jobs()
  assert not folder.exists() and (run / 'image.png').exists(), "the run's file stays: the export only had a link"
  assert alice.get('/api/v1/storage/exports').get_json()["exports"] == []
  deletions = alice.get('/api/v1/storage/jobs').get_json()["jobs"]
  assert deletions[0]["kind"] == 'delete_exports' and deletions[0]["status"] == 'done'


def test_exports_others_exported_into(alice, logged_in, admin, world, storage):
  """Deleting an export deletes what others exported into its folder: the web app names them, and the job checks again"""
  from backend.exports import record
  from backend.database import db_session
  folder = storage / 'exports' / 'alice' / 'two'
  folder.mkdir(parents=True)
  (folder / '0.qa.url').write_text('[InternetShortcut]')
  export_id = record(folder, project_id='proj', user_name='alice').id
  db_session.commit()
  record(folder, project_id='proj', user_name='bob')
  db_session.commit()
  listed = {e["id"]: e for e in alice.get('/api/v1/storage/exports').get_json()["exports"]}
  assert listed[export_id]["exported_by"] == ['alice', 'bob'] and listed[export_id]["can_delete"] is True
  assert logged_in('bob').post('/api/v1/storage/exports/delete', json={"ids": [export_id]}).status_code == 400, "alice's export"
  assert alice.post('/api/v1/storage/exports/delete', json={"ids": [export_id]}).status_code == 201
  # bob exports into it again before the job runs: the job checks again
  record(folder, project_id='proj', user_name='bob')
  db_session.commit()
  run_jobs()
  assert folder.exists(), "bob exported there since alice asked"
  assert alice.get('/api/v1/storage/jobs').get_json()["jobs"][0]["progress"]["exports_failed"] == 1
  # asked again, it's deleted
  assert alice.post('/api/v1/storage/exports/delete', json={"ids": [export_id]}).status_code == 201
  run_jobs()
  assert not folder.exists()


def test_exports_root(admin, monkeypatch, storage):
  from backend.exports import default_dir, made_by_qaboard
  assert default_dir('alice', 'group/proj', 'abcdef123456') is None
  assert admin.post('/api/v1/admin/settings', json={"storage.exports_root": "/not/in/the/storage"}).status_code == 400
  assert admin.post('/api/v1/admin/settings', json={"storage.exports_root": str(storage / 'exports')}).status_code == 200
  path = default_dir('alice', 'group/proj', 'abcdef123456')
  assert str(path).startswith(f"{storage}/exports/alice/group/proj/") and path.name.endswith('-abcdef12')
  # what users call their exports is in their folder's name
  named = default_dir('alice', 'group/proj', 'abcdef123456', name='night scenes / v2')
  assert named.name.endswith('-night-scenes-v2-abcdef12'), named
  assert made_by_qaboard(str(path), str(storage / 'exports')) and made_by_qaboard(str(named), str(storage / 'exports'))


# ---------------------------------------------------------------------------
# Scans
# ---------------------------------------------------------------------------

def tree(world, storage):
  """A batch's folder with a run QA-Board knows, one it doesn't, one deleted; exports; artifacts; junk"""
  from backend.models import Output, CiCommit, Export
  outputs = storage / 'outputs'
  batch = world.batch('proj', hexsha='ab' + 'c' * 38, label='default')
  batch.batch_dir_override = str(outputs / 'ab' / 'cccccccccccccc' / 'output')
  known = world.run(batch, deleted=False, user='alice', size=3000, files=True)
  (known.output_dir / 'run.json').write_text('{}')
  deleted = world.run(batch, deleted=True, user='alice', files=True)
  untracked = write(Path(batch.batch_dir_override) / 'stray-run', size=2000)
  (untracked / 'run.json').write_text(json.dumps({"database": "/db", "input_path": "stray.bin", "platform": "linux", "configurations": ["base"], "extra_parameters": {}}))
  (untracked / 'metrics.json').write_text(json.dumps({"loss": 0.5}))
  (untracked / 'manifest.outputs.json').write_text(json.dumps({"image.png": {"st_size": 2000}}))
  # an export QA-Board made the folder of, that it doesn't track
  shared = write(outputs / 'ab' / 'cccccccccccccc' / 'share' / '1234abcd', size=4000)
  (shared / '0.qa.url').write_text(f"[InternetShortcut]\nURL=https://qa/proj/commit/ab{'c' * 38}?batch=default\n")
  os.link(known.output_dir / 'image.png', shared / 'image@new.png')
  # an export into a folder a user chose
  chosen = write(storage / 'team' / 'review', size=3500)
  (chosen / '0.common.json').write_text('{}')
  tracked_export = write(storage / 'exports' / 'tracked', size=100)
  (tracked_export / '0.common.json').write_text('{}')
  world.db.add(Export(path=str(tracked_export), owner='root', bytes=100))
  commit = CiCommit('de' + 'f' * 38, project=world.project('proj'), branch='feature')
  commit.commit_dir_override = str(storage / 'artifacts' / 'de' / 'ffffffffffffff')
  commit.artifacts_deleted = True
  world.db.add(commit)
  write(Path(commit.commit_dir_override) / 'manifests', size=5, name='build.json')
  write(Path(commit.commit_dir_override) / 'build', size=6000, name='app')
  write(storage / 'junk', size=7000, name='core.dump')
  ids = {"batch": batch.id, "known": known.id, "deleted": deleted.id}
  world.commit()
  return ids, {"batch": Path(batch.batch_dir_override), "known": known.output_dir, "deleted": deleted.output_dir, "untracked": untracked, "shared": shared,
               "chosen": chosen, "tracked_export": tracked_export, "artifacts": Path(commit.commit_dir_override), "junk": storage / 'junk'}


def scan(admin, storage, **params):
  answer = start(admin, kind='scan_storage', roots=[str(storage)], min_size_mb=0, threads=4, **params)
  run_jobs()
  done = job(admin, answer["id"])
  assert done["status"] == 'done', done["error"]
  return admin.get('/api/v1/admin/scans').get_json()["scans"][0]


def entries(admin, scan_id, **params):
  return {e["path"]: e for e in admin.get(f'/api/v1/admin/scans/{scan_id}/entries', query_string=params).get_json()["entries"]}


def test_scan_finds_what_qaboard_doesnt_track(admin, world, storage):
  ids, paths = tree(world, storage)
  result = scan(admin, storage)
  assert result["status"] == 'done' and result["errors"] == 0
  by_kind = result["by_kind"]
  assert by_kind["run"] > 0 and by_kind["untracked_run"] >= 2000 and "untracked_export" not in by_kind, "scans track the exports they find"
  assert by_kind["export"] >= 100 + 4000 + 3500 and by_kind["deleted_artifacts"] >= 6000 and by_kind["untracked_files"] >= 7000
  assert by_kind["deleted_run"] > 0
  assert result["untracked_bytes"] == sum(v for k, v in by_kind.items() if k in ('deleted_run', 'untracked_run', 'deleted_artifacts', 'untracked_export', 'untracked_files'))

  roots = entries(admin, result["id"])
  assert list(roots) == [str(storage)] and roots[str(storage)]["bytes"] == result["bytes"]
  top = entries(admin, result["id"], parent=str(storage))
  assert top[str(paths["junk"])]["kind"] == 'folder' and top[str(paths["junk"])]["deletable"] is True
  assert top[str(storage / 'outputs')]["deletable"] is False, "QA-Board's runs are inside"
  batch_dir = str(paths["batch"])
  assert entries(admin, result["id"], parent=str(paths["batch"].parent))[batch_dir]["kind"] == 'batch'
  inside = entries(admin, result["id"], parent=batch_dir)
  assert inside[batch_dir + '/stray-run']["kind"] == 'untracked_run' and inside[batch_dir + '/stray-run']["ref"]["batch_id"] == ids["batch"]
  runs = entries(admin, result["id"], parent=str(paths["known"].parent))
  assert runs[str(paths["known"])]["kind"] == 'run' and runs[str(paths["deleted"])]["kind"] == 'deleted_run'
  assert runs[str(paths["known"])]["ref"]["output_id"] == ids["known"]
  flat = entries(admin, result["id"], flat='true')
  assert str(paths["artifacts"]) in flat and str(paths["known"]) not in flat
  assert str(paths["shared"]) not in flat and str(paths["chosen"]) not in flat, "tracked by the scan"
  scan_detail = admin.get(f'/api/v1/admin/scans/{result["id"]}').get_json()
  assert scan_detail["owners"][0]["owner"] == 'root' and scan_detail["owners"][0]["untracked_bytes"] == result["untracked_bytes"]


def test_scans_track_the_exports_they_find(admin, world, storage):
  """Exports are tracked with where they come from. Those in folders QA-Board didn't make are flagged: users may have other files there"""
  from backend.models import Export
  ids, paths = tree(world, storage)
  assert admin.post('/api/v1/admin/settings', json={"storage.exports_root": str(storage / 'exports')}).status_code == 200
  in_root = write(storage / 'exports' / 'alice' / 'group' / 'proj' / '2026-01-02-abcdef12', size=200)
  (in_root / '0.qa.html').write_text('<html/>')
  result = scan(admin, storage)
  assert result["errors"] == 0 and "untracked_export" not in result["by_kind"]
  shared = Export.query.filter(Export.path == str(paths["shared"])).one()
  assert shared.source == 'scan' and shared.owner == 'root' and shared.data["scan_id"] == result["id"]
  assert (shared.project_id, shared.hexsha, shared.batch_label) == ('proj', 'ab' + 'c' * 38, 'default')
  # measured like the exports QA-Board makes: the link to the run's file is its share
  url_size = (paths["shared"] / '0.qa.url').stat().st_size
  assert (shared.bytes, shared.linked_bytes, shared.files) == (4000 + url_size + 10, 10, 3) and shared.data["owners"] == {"root": shared.bytes}
  assert Export.query.filter(Export.path == str(in_root)).one().project_id is None
  found = entries(admin, result["id"], flat='true', kind='export,untracked_export')
  assert found[str(paths["shared"])]["kind"] == 'export' and found[str(paths["shared"])]["ref"] == {"export_id": shared.id}
  assert found[str(paths["chosen"])]["kind"] == 'export'
  assert any('Tracked 3 exports' in line["message"] for line in job(admin, result["job_id"])["log"])
  # their owners see them, and which are in folders QA-Board didn't make
  listed = {e["path"]: e for e in admin.get('/api/v1/storage/exports').get_json()["exports"]}
  assert {path: e["in_chosen_folder"] for path, e in listed.items() if e["source"] == 'scan'} == {str(paths["shared"]): False, str(in_root): False, str(paths["chosen"]): True}
  assert [e["path"] for e in admin.get('/api/v1/storage/exports?project=proj').get_json()["exports"]] == [str(paths["shared"])]
  # the next scans know them
  again = scan(admin, storage)
  assert entries(admin, again["id"], flat='true', kind='export')[str(paths["shared"])]["ref"] == {"export_id": shared.id}
  assert Export.query.filter(Export.source == 'scan').count() == 3
  # also under another path
  (storage / 'mirror').symlink_to(storage / 'outputs')
  answer = start(admin, kind='scan_storage', roots=[str(storage / 'mirror')], min_size_mb=0, threads=2)
  run_jobs()
  assert job(admin, answer["id"])["status"] == 'done'
  assert Export.query.filter(Export.source == 'scan').count() == 3


def test_exports_in_folders_someone_chose(admin, alice, world, storage):
  """Deleting an export deletes its folder: in a folder QA-Board didn't make, only admins and who owns all its files can"""
  from backend.models import Export
  from backend.database import db_session
  ids, paths = tree(world, storage)
  scan(admin, storage)
  for path in (paths["chosen"], paths["shared"]):
    export = Export.query.filter(Export.path == str(path)).one()
    export.owner, export.data = 'alice', {**export.data, "owners": {"alice": 10, "bob": 5}}
  db_session.commit()
  chosen, shared = (Export.query.filter(Export.path == str(path)).one().id for path in (paths["chosen"], paths["shared"]))
  listed = {e["id"]: e for e in alice.get('/api/v1/storage/exports').get_json()["exports"]}
  assert listed[chosen]["can_delete"] is False and listed[shared]["can_delete"] is True, "QA-Board made the shared one's folder"
  refused = alice.post('/api/v1/storage/exports/delete', json={"ids": [chosen]})
  assert refused.status_code == 403 and "other people's files" in refused.get_json()["error"]
  assert paths["chosen"].exists()
  # admins can, and so can who owns all the files
  assert {e["id"]: e for e in admin.get('/api/v1/storage/exports?scope=all').get_json()["exports"]}[chosen]["can_delete"] is True
  export = db_session.get(Export, chosen)
  export.data = {**export.data, "owners": {"alice": 15}}
  db_session.commit()
  assert alice.post('/api/v1/storage/exports/delete', json={"ids": [chosen]}).status_code == 201
  run_jobs()
  assert not paths["chosen"].exists()


def test_scan_reads_each_folder_once(admin, storage):
  """Nested roots, the same folder under another path, and storage snapshots are scanned once, or not at all"""
  data = write(storage / 'data' / 'big', size=1000)
  (storage / 'data' / '.snapshot' / 'hourly.0').mkdir(parents=True)
  write(storage / 'data' / '.snapshot' / 'hourly.0' / 'big', size=1000)
  (storage / 'link').symlink_to(storage / 'data')
  roots = [str(storage / 'data'), str(storage / 'link'), str(data), str(storage / 'link' / 'big')]
  # an admin's own exclusions don't bring the snapshots back
  answer = start(admin, kind='scan_storage', roots=roots, min_size_mb=0, threads=2, exclude_paths=['*/nothing'])
  run_jobs()
  assert job(admin, answer["id"])["status"] == 'done'
  result = admin.get('/api/v1/admin/scans').get_json()["scans"][0]
  assert result["roots"] == [str(storage / 'data')]
  assert result["bytes"] == 1000 and result["files"] == 1


def test_scans_stop_inside_big_folders(admin, storage, monkeypatch):
  """Cancelling doesn't wait for a big folder to be done, the folders read are the progress meanwhile, and the scan can be deleted"""
  from backend.database import engine
  from backend.models import Job
  from backend.jobs import scan as scan_job, report
  for i in range(30):
    write(storage / 'huge' / f'sub{i}' / 'deeper')
  monkeypatch.setattr(scan_job, 'PROGRESS_EVERY', 0.01)
  monkeypatch.setattr(report, 'FLUSH_EVERY', 0)
  answer = start(admin, kind='scan_storage', roots=[str(storage)], min_size_mb=0, threads=1)
  real_read = scan_job.Scanner.read
  def read(self, path):
    if self.dirs == 10:
      with engine.begin() as connection:
        connection.execute(Job.__table__.update().where(Job.__table__.c.id == answer["id"]).values(cancel_requested=True))
      import time
      time.sleep(0.2)  # the main thread notices
    return real_read(self, path)
  monkeypatch.setattr(scan_job.Scanner, 'read', read)
  run_jobs()
  done = job(admin, answer["id"])
  assert done["status"] == 'cancelled', done["log"]
  assert done["progress"].get("folders_done", 0) == 0 and 10 <= done["progress"]["dirs_explored"] < 60
  scans = admin.get('/api/v1/admin/scans').get_json()["scans"]
  assert scans[0]["status"] == 'cancelled'
  assert admin.delete(f'/api/v1/admin/scans/{scans[0]["id"]}').status_code == 200
  assert admin.get('/api/v1/admin/scans').get_json()["scans"] == []


def test_scans_whose_job_died_before_saving_them_are_over(admin, storage):
  """The worker died before the job saved which scan was its own: its resumed job starts another one and ends that one"""
  from backend.database import db_session
  from backend.models import StorageScan
  write(storage / 'data')
  answer = start(admin, kind='scan_storage', roots=[str(storage)], min_size_mb=0, threads=1)
  db_session.add(StorageScan(job_id=answer["id"], roots=[str(storage)], status='running'))
  db_session.commit()
  run_jobs()
  assert job(admin, answer["id"])["status"] == 'done'
  db_session.expire_all()
  assert [s.status for s in StorageScan.query.filter(StorageScan.job_id == answer["id"]).order_by(StorageScan.id)] == ['failed', 'done']


def test_running_scans_cant_be_deleted(admin, storage):
  start(admin, kind='scan_storage', roots=[str(storage)])
  from backend.database import db_session
  from backend.models import StorageScan, Job
  queued = Job.query.filter(Job.kind == 'scan_storage').one()
  db_session.add(StorageScan(job_id=queued.id, roots=[str(storage)]))
  db_session.commit()
  scan_id = StorageScan.query.one().id
  refused = admin.delete(f'/api/v1/admin/scans/{scan_id}')
  assert refused.status_code == 400 and 'cancel its job' in refused.get_json()["error"]


def test_scan_actions(admin, world, storage):
  from backend.models import Output, Export
  ids, paths = tree(world, storage)
  result = scan(admin, storage)
  scan_id = result["id"]
  # what QA-Board uses is never deleted from here
  refused = admin.post(f'/api/v1/admin/scans/{scan_id}/delete', json={"paths": [str(paths["known"])]})
  assert refused.status_code == 400
  refused = admin.post(f'/api/v1/admin/scans/{scan_id}/delete', json={"paths": [str(storage / 'outputs')]})
  assert refused.status_code == 400
  answer = admin.post(f'/api/v1/admin/scans/{scan_id}/delete', json={"paths": [str(paths["junk"]), str(paths["artifacts"]), str(paths["deleted"])]})
  assert answer.status_code == 201, answer.get_json()
  run_jobs()
  done = job(admin, answer.get_json()["job"]["id"])
  assert done["status"] == 'done', done
  assert not paths["junk"].exists() and not paths["artifacts"].exists() and not paths["deleted"].exists()
  assert world.db.get(Output, ids["deleted"]).data["storage_left"] == 0
  assert entries(admin, scan_id, parent=str(storage))[str(paths["junk"])]["action"] == 'deleted'

  # runs it found in a batch's folder: back in QA-Board
  answer = admin.post(f'/api/v1/admin/scans/{scan_id}/import-runs', json={"paths": [str(paths["untracked"])]})
  assert answer.status_code == 201
  run_jobs()
  imported = Output.query.filter(Output.output_dir_override == str(paths["untracked"])).one()
  assert imported.batch_id == ids["batch"] and imported.data["storage"] == 2000 and imported.metrics == {"loss": 0.5}
  assert imported.test_input.path == 'stray.bin' and not imported.deleted
  # a new scan knows it
  again = scan(admin, storage)
  assert entries(admin, again["id"], parent=str(paths["batch"]))[str(paths["untracked"])]["kind"] == 'run'


def test_users_see_and_delete_their_untracked_files(admin, alice, world, storage, monkeypatch):
  ids, paths = tree(world, storage)
  result = scan(admin, storage)
  # the files are root's here: pretend they're alice's
  from backend.database import db_session
  from sqlalchemy import text
  db_session.execute(text("UPDATE storage_scan_entries SET owner = 'alice', owners = '{\"alice\": 1}' WHERE scan_id = :id"), {"id": result["id"]})
  db_session.execute(text("UPDATE storage_scans SET totals = jsonb_set(totals, '{by_owner}', jsonb_build_object('alice', totals->'by_kind')) WHERE id = :id"), {"id": result["id"]})
  db_session.commit()
  answer = alice.get('/api/v1/storage/untracked').get_json()
  assert answer["scan"]["id"] == result["id"] and answer["totals"]["bytes"] == result["untracked_bytes"]
  listed = [e["path"] for e in answer["entries"]]
  assert str(paths["junk"]) in listed and str(paths["untracked"]) in listed and str(paths["known"]) not in listed
  refused = alice.post('/api/v1/storage/untracked/delete', json={"paths": [str(storage / 'outputs')]})
  assert refused.status_code == 400
  deletion = alice.post('/api/v1/storage/untracked/delete', json={"paths": [str(paths["junk"])]})
  assert deletion.status_code == 201
  run_jobs()
  assert not paths["junk"].exists()
  assert str(paths["junk"]) not in [e["path"] for e in alice.get('/api/v1/storage/untracked').get_json()["entries"]]


def test_admins_see_everyones_untracked_files(admin, alice, world, storage):
  ids, paths = tree(world, storage)
  result = scan(admin, storage)
  # the files are root's here: pretend the junk is bob's
  from backend.database import db_session
  from sqlalchemy import text
  db_session.execute(text("UPDATE storage_scan_entries SET owner = 'bob', owners = '{\"bob\": 1}' WHERE scan_id = :id AND path = :path"), {"id": result["id"], "path": str(paths["junk"])})
  db_session.commit()
  listed = lambda answer: [e["path"] for e in answer["entries"]]  # noqa: E731
  mine = admin.get('/api/v1/storage/untracked').get_json()
  assert mine["user"] == 'root' and str(paths["untracked"]) in listed(mine) and str(paths["junk"]) not in listed(mine)
  # others can't tell what the scan found of bob's, nor whose files they are
  refused = alice.post('/api/v1/storage/untracked/delete', json={"paths": [str(paths["junk"])]})
  absent = alice.post('/api/v1/storage/untracked/delete', json={"paths": [str(paths["junk"]) + '-absent']})
  assert (refused.status_code, refused.get_json()) == (absent.status_code, absent.get_json()) and refused.status_code == 400
  everyone = admin.get('/api/v1/storage/untracked?scope=all').get_json()
  assert everyone["user"] is None and str(paths["untracked"]) in listed(everyone) and str(paths["junk"]) in listed(everyone)
  assert everyone["totals"]["bytes"] == result["untracked_bytes"]
  for query in ('scope=user&user=bob', 'user=bob'):
    bobs = admin.get(f'/api/v1/storage/untracked?{query}').get_json()
    assert bobs["user"] == 'bob' and listed(bobs) == [str(paths["junk"])] and bobs["entries"][0]["only_yours"] is False
  # the others only see theirs
  assert alice.get('/api/v1/storage/untracked?scope=all').get_json()["user"] == 'alice'
  assert alice.get('/api/v1/storage/untracked?scope=user&user=bob').get_json()["entries"] == []
