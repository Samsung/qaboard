"""Deleting a run never deletes other runs' files, e.g. a milestone's, when they are in its folder (backend/run_folders.py)"""
import json

import pytest

from .test_jobs import admin, storage, world, exists, job, old_commits, run_jobs, start  # noqa: F401 (fixtures)


A, B, C = 'a' * 40, 'b' * 40, 'c' * 40


class Milestones:
  """Two milestones of a project on two commits, and what a run whose folder they are in, or is theirs, may delete"""
  def __init__(self, world, storage):
    from backend.models import Milestone
    self.world, self.root = world, storage / 'outputs' / 'proj'
    self.runs, self.batches = [], {}
    for hexsha in (A, B):
      self.runs.append(self.run(hexsha, 'release', self.folder(hexsha, 'release')))
      world.db.add(Milestone(project_id='proj', commit_hexsha=hexsha, batch='release', label=f'v-{hexsha[0]}', shared=True))
    world.commit()

  def folder(self, hexsha, label):
    return self.root / hexsha[:2] / hexsha[2:16] / 'output' / label / 'input'

  def run(self, hexsha, label, folder, deleted=False):
    if (hexsha, label) not in self.batches:
      self.batches[hexsha, label] = self.world.batch('proj', hexsha=hexsha, label=label)
    run = self.world.run(self.batches[hexsha, label], deleted=deleted, files=True, size=10, override=folder)
    files = [str(path.relative_to(folder)) for path in folder.rglob('*') if path.is_file()]
    (folder / 'manifest.outputs.json').write_text(json.dumps({file: {"st_size": 1} for file in files}))
    return run

  def shared(self, case, **kwargs):
    folder = {'own': self.folder(C, 'mine'), 'project': self.root, 'commit': self.root / A[:2] / A[2:16], 'same': self.runs[0].output_dir}[case]
    run = self.run(C, 'mine', folder, **kwargs)
    self.world.commit()
    return run

  def are_there(self):
    from backend.models import Output
    self.world.db.expire_all()
    return all(
      (run.output_dir / 'image.png').exists() and (run.output_dir / 'manifest.outputs.json').exists()
      and self.world.db.get(Output, run.id).deleted is False for run in self.runs)


@pytest.fixture
def milestones(world, storage):  # noqa: F811
  return Milestones(world, storage)


shared_cases = pytest.mark.parametrize('case', ['project', 'commit', 'same'])


def test_a_run_with_its_own_folder_is_deleted(admin, milestones):  # noqa: F811
  from backend.models import AuditEvent, Output
  run = milestones.shared('own')
  assert admin.delete(f'/api/v1/output/{run.id}/').get_json() == {"status": "OK"}
  assert not run.output_dir.exists() and not exists(Output, run.id) and milestones.are_there()
  meta = AuditEvent.query.filter_by(action='run.delete').one().meta
  assert meta["folder"] == str(run.output_dir) and "files_kept" not in meta


@shared_cases
def test_deleting_a_run_keeps_the_files_of_others(admin, milestones, case):  # noqa: F811
  from backend.models import AuditEvent, Output
  run = milestones.shared(case)
  # only its files: they can't be told apart
  refused = admin.delete(f'/api/v1/output/{run.id}/?soft=true')
  assert refused.status_code == 409 and 'same folder' in refused.get_json()["error"]
  assert milestones.are_there() and AuditEvent.query.filter_by(action='run.delete').count() == 0
  # the run: its row goes, else two runs with the same folder could never be deleted
  answer = admin.delete(f'/api/v1/output/{run.id}/')
  assert answer.status_code == 200 and 'not its files' in answer.get_json()["warning"]
  assert not exists(Output, run.id) and milestones.are_there()
  meta = AuditEvent.query.filter_by(action='run.delete').one().meta
  assert meta["folder"] == str(run.output_dir) and meta["files_kept"] is True


@shared_cases
@pytest.mark.parametrize('soft', [True, False])
def test_deleting_a_batch_keeps_the_files_of_others(admin, milestones, case, soft):  # noqa: F811
  from backend.models import AuditEvent, Output
  run = milestones.shared(case)
  own = milestones.run(C, 'mine', milestones.folder(C, 'other'))
  milestones.world.commit()
  answer = admin.delete(f'/api/v1/batch/{run.batch_id}/' + ('?soft=true' if soft else ''))
  assert answer.status_code == 200 and '1 run were kept' in answer.get_json()["warning"]
  assert milestones.are_there()
  assert not (own.output_dir / 'image.png').exists(), "the others' files are deleted"
  assert AuditEvent.query.filter_by(action='batch.delete').one().meta["files_kept"] == 1
  assert exists(Output, run.id) is soft


def test_runs_deleted_together_can_share_a_folder(admin, milestones):  # noqa: F811
  """e.g. an optimization's iteration and its runs"""
  from backend.models import Batch
  outer = milestones.run(C, 'mine', milestones.root / C[:2] / C[2:16] / 'output' / 'mine')
  for _ in range(2):
    milestones.run(C, 'mine', milestones.folder(C, 'mine'))
  milestones.world.commit()
  assert admin.delete(f'/api/v1/batch/{outer.batch_id}/').get_json() == {"status": "OK"}
  assert not outer.output_dir.exists() and not exists(Batch, outer.batch_id) and milestones.are_there()


@shared_cases
@pytest.mark.parametrize('dry_run', [True, False])
def test_hard_delete_keeps_the_files_of_others(admin, milestones, case, dry_run):  # noqa: F811
  from backend.models import Output
  run = milestones.shared(case, deleted=True)
  own = milestones.run(C, 'other', milestones.folder(C, 'other'), deleted=True)
  milestones.world.commit()
  answer = start(admin, kind='hard_delete', dry_run=dry_run)
  run_jobs()
  done = job(admin, answer["id"])
  assert done["status"] == 'done' and done["progress"]["folders_kept"] == 1 and done["progress"]["runs_deleted"] == 2
  assert any('other run' in line["message"] for line in done["log"])
  assert milestones.are_there()
  assert exists(Output, run.id) is dry_run and own.output_dir.exists() is dry_run


@shared_cases
def test_deleting_old_results_keeps_the_files_of_others(admin, milestones, case):  # noqa: F811
  from backend.models import Output
  run = milestones.shared(case)
  own = milestones.run(C, 'other', milestones.folder(C, 'other'))
  old_commits(milestones.world, 'proj')
  milestones.world.commit()
  answer = start(admin, kind='garbage_collect', dry_run=False)
  run_jobs()
  done = job(admin, answer["id"])
  assert done["status"] == 'done' and done["progress"]["folders_kept"] == 1
  assert milestones.are_there() and not (own.output_dir / 'image.png').exists()
  assert milestones.world.db.get(Output, run.id).deleted is False and milestones.world.db.get(Output, own.id).deleted is True


def test_users_deletions_keep_the_files_of_others(admin, milestones):  # noqa: F811
  from backend.models import Output
  run = milestones.shared('project')
  answer = start(admin, kind='delete_runs', batch_ids=[run.batch_id])
  run_jobs()
  assert job(admin, answer["id"])["progress"]["folders_kept"] == 1
  assert milestones.are_there() and milestones.world.db.get(Output, run.id).deleted is False


def test_scans_know_runs_saved_under_another_path(admin, milestones, storage):  # noqa: F811
  """A storage with two paths: its runs aren't untracked, and "Delete" doesn't delete them, even with an older scan"""
  from backend.database import db_session
  from backend.models import StorageScanEntry
  (storage / 'link').symlink_to(storage / 'outputs')
  untracked = milestones.folder(C, 'untracked')
  untracked.mkdir(parents=True)
  (untracked / 'run.json').write_text('{}')
  answer = start(admin, kind='scan_storage', roots=[str(storage / 'link')], min_size_mb=0, threads=1)
  run_jobs()
  scan_id = job(admin, answer["id"])["progress"]["scan_id"]
  kinds = {e.path: e.kind for e in StorageScanEntry.query.filter_by(scan_id=scan_id)}
  link = storage / 'link' / 'proj'
  under_link = lambda folder: str(link / folder.relative_to(milestones.root))  # noqa: E731
  assert [kinds[under_link(run.output_dir)] for run in milestones.runs] == ['run', 'run']
  assert kinds[under_link(untracked)] == 'untracked_run'
  # what a scan from before said
  entry = db_session.get(StorageScanEntry, (scan_id, str(link)))
  entry.kind, entry.kinds = 'folder', {"untracked_run": 10}
  db_session.commit()
  answer = start(admin, kind='delete_paths', scan_id=scan_id, paths=[str(link), under_link(untracked)])
  run_jobs()
  assert job(admin, answer["id"])["progress"]["paths_failed"] == 1
  assert milestones.are_there() and not untracked.exists()


def test_folders_are_found_whatever_their_name(world, storage):  # noqa: F811
  from backend.run_folders import MAX_LISTED, other_runs_in
  batch = world.batch('proj')
  def run(name, **kwargs):
    return world.run(batch, override=storage / name, **{"deleted": False, **kwargs}).id
  inside, itself, deleted = run('a_b/x'), run('a_b'), run('a_b/y', deleted=True)
  run('aXb/x'), run('a_b2'), run('a_b_attempt2')
  world.commit()
  found = lambda folder, **kwargs: {r.id for r in other_runs_in(folder, **kwargs)}  # noqa: E731
  assert found(storage / 'a_b') == {inside, itself}
  assert found(f"{storage}/a_b/") == {inside, itself}
  assert found(storage / 'a_b', but=[itself]) == {inside}
  assert found(storage / 'a_b' / 'x', but=[inside]) == set() and deleted not in found(storage)
  for i in range(MAX_LISTED + 5):
    run(f'many/{i}')
  world.commit()
  assert len(other_runs_in(storage / 'many')) == MAX_LISTED


def test_the_index_is_used(world, storage):  # noqa: F811
  from sqlalchemy import text
  # With enough runs, and statistics about them: on a nearly empty table all the indexes cost the same, and which ones
  # PostgreSQL picks depends on what the previous tests and autovacuum left
  world.db.execute(text("INSERT INTO outputs (output_dir_override, deleted) SELECT '/runs/' || i, i % 2 = 0 FROM generate_series(1, 5000) i"))
  world.db.execute(text("ANALYZE outputs"))
  plan = '\n'.join(row[0] for row in world.db.execute(text(
    "EXPLAIN SELECT id FROM outputs WHERE deleted IS NOT TRUE AND (output_dir_override = '/a' OR output_dir_override LIKE '//a//' || '%' ESCAPE '/')")))
  world.db.rollback()
  assert plan.count('idx_outputs_live_folder') == 2 and 'Seq Scan' not in plan, plan


@pytest.mark.parametrize('kind', ['delete_artifacts', 'garbage_collect'])
@pytest.mark.parametrize('saved_folder', [True, False])
def test_deleting_artifacts_keeps_the_runs_in_their_folder(admin, world, storage, kind, saved_folder):  # noqa: F811
  """
  A single `storage`: a commit's folder has its artifacts and its runs, of all the repository's projects. Without manifests
  (`qa save-artifacts` never ran), nothing says which files are artifacts.
  """
  from backend.models import CiCommit, Milestone, Output
  data = {"qatools_config": {"project": {"name": "group/repo", "url": "https://git.example.com/group/repo.git"},
                             "storage": {"outputs": str(storage), "artifacts": str(storage), "garbage": {"after": "1month", "artifacts": {"delete": True}}}}}
  folder = storage / 'commits' / C[:8]
  runs = {}
  for project_id, relative in [('group/repo', ''), ('group/repo/sub', 'sub')]:
    world.project(project_id, data=data)
    batch = world.batch(project_id, hexsha=C, label='release')
    run_folder = folder / relative / 'output' / 'release' / 'input'
    runs[project_id] = world.run(batch, deleted=False, files=True, size=10, override=run_folder if saved_folder else None)
    if not saved_folder:
      batch.batch_dir_override = str(run_folder.parent)
      world.db.flush()
      runs[project_id].output_dir = world.db.get(Output, runs[project_id].id).output_dir
      runs[project_id].output_dir.mkdir(parents=True)
      (runs[project_id].output_dir / 'image.png').write_bytes(b'x')
    batch.ci_commit.commit_dir_override = str(folder / relative) if relative else str(folder)
  # the subproject's batch is a milestone, but its artifacts were marked as deleted: only its runs protect its files
  world.db.add(Milestone(project_id='group/repo/sub', commit_hexsha=C, batch='release', label='v1', shared=True))
  world.db.query(CiCommit).filter(CiCommit.project_id == 'group/repo/sub').one().artifacts_deleted = True
  for project_id in runs:
    old_commits(world, project_id)
  world.commit()

  params = {"older_than": '1month'} if kind == 'delete_artifacts' else {}
  for dry_run in (True, False):
    answer = start(admin, kind=kind, projects=['group/repo'], dry_run=dry_run, **params)
    run_jobs()
    done = job(admin, answer["id"])
    assert done["status"] == 'done', done
    assert (runs['group/repo/sub'].output_dir / 'image.png').exists(), "the milestone's files"
  world.db.expire_all()
  commit = world.db.query(CiCommit).filter(CiCommit.project_id == 'group/repo').one()
  assert not commit.artifacts_deleted, "nothing was deleted: the next cleanup looks again"
  own = world.db.get(Output, runs['group/repo'].id)
  if kind == 'delete_artifacts':
    assert done["progress"]["commits_with_runs"] == 1 and not done["progress"].get("commits_deleted")
    assert not own.deleted and (runs['group/repo'].output_dir / 'image.png').exists()
  else:
    assert own.deleted and not done["progress"].get("artifacts")

  # once no run is left there, the folder goes
  if kind == 'garbage_collect':
    world.db.query(Milestone).delete()
    world.db.commit()
    start(admin, kind=kind, projects=['group/repo*'])
    run_jobs()
    assert not (runs['group/repo/sub'].output_dir / 'image.png').exists()
    start(admin, kind=kind, projects=['group/repo'])
    run_jobs()
    assert not folder.exists()


def test_deleting_artifacts_is_in_the_projects_audit_log(admin, world, storage):  # noqa: F811
  from .test_jobs import artifacts
  from backend.models import AuditEvent
  for hexsha in (A, B):
    artifacts(world, storage, hexsha)
  world.commit()
  start(admin, kind='delete_artifacts', older_than='1month', dry_run=True)
  run_jobs()
  assert not AuditEvent.query.filter(AuditEvent.action == 'storage.delete_artifacts').count()
  answer = start(admin, kind='delete_artifacts', older_than='1month')
  run_jobs()
  [event] = AuditEvent.query.filter(AuditEvent.action == 'storage.delete_artifacts')
  assert event.project_id == 'proj' and event.meta["artifacts"] == 2 and event.meta["artifacts_files"] == 4
  assert event.meta["older_than"] == '1month' and event.meta["job_id"] == answer["id"]
