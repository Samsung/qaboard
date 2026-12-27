"""
What the audit log records when people change runs, batches and milestones, start code in CI, or old results are
deleted: one event per action, in the project's history, with what changed.
Starting and redoing batches (batch.start, batch.redo) are tested in tests/test_tuning.py and tests/test_redo.py.
"""
import datetime
from types import SimpleNamespace

import pytest

from .test_access import ingest, ids, PROJECT, SHA
from .test_jobs import World, admin, storage  # noqa: F401 (fixtures)


@pytest.fixture
def world(storage):
  return World(storage)


def events(action):
  from backend.database import db_session
  from backend.models import AuditEvent
  db_session.expire_all()
  return AuditEvent.query.filter(AuditEvent.action == action).order_by(AuditEvent.id).all()


@pytest.fixture
def bob(client, logged_in):
  """A developer of PROJECT (signed-in users are, by default), with a batch of two runs"""
  assert ingest(client).status_code == 200
  assert ingest(client, rel_input_path="inputs/b.txt").status_code == 200
  return logged_in('bob')


def test_batch_events(bob):
  from backend.database import db_session
  from backend.models import Output
  batch_id, _ = ids()
  assert bob.post('/api/v1/batch/rename/', json={"id": batch_id, "label": "renamed"}).status_code == 200
  [rename] = events('batch.rename')
  assert (rename.project_id, rename.target_type, rename.target_id, rename.target_label) == (PROJECT, 'batch', str(batch_id), 'renamed')
  assert rename.changes == {"label": {"from": "default", "to": "renamed"}} and rename.actor_label == 'bob'

  assert bob.post('/api/v1/batch/move/', json={"id": batch_id, "label": "moved"}).status_code == 200
  [move] = events('batch.move')
  assert (move.project_id, move.target_id, move.target_label) == (PROJECT, str(batch_id), 'renamed')
  # the emptied batch is deleted: it's said here, not with a batch.delete
  assert move.meta["to"] == "moved" and move.meta["runs"] == 2 and move.meta["source_deleted"] is True
  assert not events('batch.delete')
  db_session.remove()
  [moved_id] = {o.batch_id for o in Output.query.all()}
  assert moved_id != batch_id

  assert bob.post('/api/v1/batch/stop/', json={"id": moved_id}).status_code == 200
  [stop] = events('batch.stop')
  assert (stop.project_id, stop.target_id, stop.target_label) == (PROJECT, str(moved_id), 'moved')
  assert stop.meta == {"commit": SHA, "status": "stopped"}

  # without a runner, redoing is refused before anything starts: nothing to record
  assert bob.post('/api/v1/batch/redo/', json={"id": moved_id}).status_code == 400
  assert not events('batch.redo')


def test_run_events_say_only_what_changed(logged_in, world):
  bob = logged_in('bob')
  run = world.run(world.batch('proj/a'), deleted=False, files=True)
  world.commit()
  update = lambda body: bob.put(f'/api/v1/output/{run.id}/', json=body)
  assert update({"metrics": {"loss": 1.0}}).status_code == 200
  # loss is the same, is_failed too
  assert update({"metrics": {"loss": 1.0, "psnr": 30}, "is_failed": False}).status_code == 200
  first, event = events('run.update')
  assert first.changes == {"metrics": {"loss": {"from": None, "to": 1.0}}}
  assert (event.project_id, event.target_type, event.target_id, event.target_label) == ('proj/a', 'run', str(run.id), 'input-1.bin (base)')
  assert event.changes == {"metrics": {"psnr": {"from": None, "to": 30}}}
  assert event.meta["batch"] == "default" and event.meta["commit"] == 'a' * 40 and event.meta["input"] == "input-1.bin"

  # nothing changed: nothing recorded
  assert update({"metrics": {"psnr": 30}, "is_failed": False, "data": {}}).status_code == 200
  assert len(events('run.update')) == 2

  assert update({"is_failed": True, "data": {"notes": "flaky"}}).status_code == 200
  assert events('run.update')[-1].changes == {"is_failed": {"from": False, "to": True}, "data": {"notes": {"from": None, "to": "flaky"}}}

  deleted = bob.delete(f'/api/v1/output/{run.id}/?soft=true')
  assert deleted.status_code == 200, deleted.get_json()
  [delete] = events('run.delete')
  assert (delete.project_id, delete.target_id) == ('proj/a', str(run.id))
  assert delete.meta["soft"] is True and delete.meta["input"] == "input-1.bin" and delete.meta["batch"] == "default"

  # a batch's events include its runs'
  answer = bob.get(f'/api/v1/project/audit?project=proj/a&target_type=batch&target_id={run.batch_id}').get_json()
  assert [e["action"] for e in answer["events"]] == ["run.delete", "run.update", "run.update", "run.update"]


def test_milestone_events(bob):
  answer = bob.post('/api/v1/milestones', json={"project": PROJECT, "label": "v1", "commit": SHA, "shared": True})
  assert answer.status_code == 201, answer.get_json()
  milestone_id = answer.get_json()["id"]
  [create] = events('milestone.create')
  assert (create.project_id, create.target_type, create.target_id, create.target_label) == (PROJECT, 'milestone', str(milestone_id), 'v1')
  assert create.meta["commit_hexsha"] == SHA and create.meta["batch"] == "default" and create.meta["shared"] is True

  assert bob.post(f'/api/v1/milestones/{milestone_id}', json={"label": "v1.1", "notes": "the best"}).status_code == 200
  [update] = events('milestone.update')
  assert update.changes == {"label": {"from": "v1", "to": "v1.1"}, "notes": {"from": "", "to": "the best"}}
  # nothing changed
  assert bob.post(f'/api/v1/milestones/{milestone_id}', json={"label": "v1.1"}).status_code == 200
  assert len(events('milestone.update')) == 1

  assert bob.delete(f'/api/v1/milestones/{milestone_id}').status_code == 200
  [delete] = events('milestone.delete')
  assert (delete.project_id, delete.target_id, delete.target_label) == (PROJECT, str(milestone_id), 'v1.1')

  legacy = {"milestones": {PROJECT: {f"{PROJECT}/{SHA}/default": {"commit": SHA, "label": "old"}}}}
  assert bob.post('/api/v1/milestones/import', json=legacy).get_json()["imported"] == 1
  # importing again imports nothing: nothing to record
  assert bob.post('/api/v1/milestones/import', json=legacy).get_json()["imported"] == 0
  [imported] = events('milestone.import')
  assert (imported.project_id, imported.target_type, imported.target_id) == (PROJECT, 'project', PROJECT)
  assert imported.meta == {"imported": 1, "labels": ["old"]}


class FakeHost:
  url = "https://git.example.com"

  def __init__(self, status_code=200):
    self.status_code = status_code
    self.calls = []

  def api(self, method, path, **kwargs):
    self.calls.append((method, path))
    return SimpleNamespace(content=b'{}', status_code=self.status_code, ok=self.status_code < 400)


def test_ci_events(bob, monkeypatch):
  """Starting CI jobs runs code: recorded, also when the git host refuses"""
  import backend.api.integrations as integrations
  host = FakeHost()
  monkeypatch.setattr(integrations, 'gitlab_project', lambda data, permission: (host, 'group%2Frepo'))
  monkeypatch.setattr(integrations, 'gitlab_job_named', lambda host, project_id, commit_id, job_name: {"id": 42, "name": job_name})
  monkeypatch.setattr(integrations, 'gitlab_job_declared', lambda project_id, commit_id, job_name: True)
  play = {"project": PROJECT, "project_id": "group/repo", "commit_id": SHA, "job_name": "benchmark"}
  assert bob.post('/api/v1/gitlab/job/play', json=play).status_code == 200
  host.status_code = 403
  assert bob.post('/api/v1/gitlab/job/play', json=play).status_code == 403
  started, refused = events('ci.gitlab_job_play')
  assert (started.project_id, started.target_type, started.target_id, started.target_label) == (PROJECT, 'gitlab_job', '42', 'benchmark')
  assert started.meta["status"] == "started" and started.meta["status_code"] == 200 and started.meta["commit"] == SHA
  assert refused.meta["status"] == "refused" and refused.meta["status_code"] == 403

  host = FakeHost(status_code=204)
  monkeypatch.setattr(integrations, 'github_workflow', lambda data, dispatch=False: (host, 'org/repo', data['workflow']))
  monkeypatch.setattr(integrations, 'dispatched_run', lambda *args: {"id": 7, "status": "queued", "html_url": "https://github.example.com/run/7"})
  monkeypatch.setattr(integrations.time, 'sleep', lambda seconds: None)
  dispatch = {"project": PROJECT, "repo": "org/repo", "workflow": "bench.yml", "ref": "main", "inputs": {"size": "big"}}
  assert bob.post('/api/v1/github/workflow/dispatch', json=dispatch).status_code == 200
  [event] = events('ci.github_workflow_dispatch')
  assert (event.project_id, event.target_type, event.target_id) == (PROJECT, 'github_workflow', 'bench.yml')
  assert event.meta["status"] == "started" and event.meta["status_code"] == 204 and event.meta["inputs"] == {"size": "big"}
  # which run it started
  assert event.meta["run_id"] == 7 and event.meta["run_url"] == "https://github.example.com/run/7"


def test_garbage_collection_records_one_event_per_project(world, storage, monkeypatch):
  from backend.models import Project, CiCommit
  from backend.clean import collect_garbage
  from backend.jobs.report import ConsoleReporter
  monkeypatch.setattr(Project, 'repo', property(lambda self: object()))
  monkeypatch.setattr(Project, 'protected_ref_commits', property(lambda self: []))
  old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=100)
  for project_id, hexsha in [('proj', 'a' * 40), ('proj', 'b' * 40), ('proj-recent', 'a' * 40)]:
    batch = world.batch(project_id, hexsha=hexsha)
    for _ in range(2):
      world.run(batch, deleted=False, files=True)
  for commit in world.db.query(CiCommit).filter(CiCommit.project_id == 'proj'):
    commit.authored_datetime = commit.latest_output_datetime = old
  world.commit()

  # dry runs change nothing, and record nothing
  collect_garbage(lambda project_id: project_id.startswith('proj'), ConsoleReporter(), dryrun=True)
  assert not events('storage.garbage_collect')

  collect_garbage(lambda project_id: project_id.startswith('proj'), ConsoleReporter())
  # proj-recent's runs are recent: nothing deleted, nothing recorded
  [event] = events('storage.garbage_collect')
  assert (event.project_id, event.target_type, event.target_id, event.actor_kind) == ('proj', 'project', 'proj', 'system')
  assert event.meta["runs"] == 4 and event.meta["commits"] == 2 and event.meta["commits_deleted"] == 0
  assert event.meta["older_than"] == "1month" and event.meta["older_than_source"] == "default" and event.meta["dry_run"] is False


def test_hard_deletes_record_one_event_per_project(admin, world, storage):  # noqa: F811
  """People who look for their files find that they're gone, in their project's audit log"""
  from .test_jobs import start, run_jobs
  batch, emptied = world.batch('proj/a'), world.batch('proj/a', label='emptied')
  world.run(batch, deleted=False, files=True)
  world.run(batch)
  world.run(emptied, files=True)
  world.run(emptied, files=True)
  world.run(world.batch('proj/b'))
  world.run(world.batch('proj/c'), deleted=False, files=True)
  world.commit()
  start(admin, projects=['proj/*'], dry_run=True)
  run_jobs()
  assert not events('storage.hard_delete'), "dry runs change nothing"
  answer = start(admin, projects=['proj/*'], created_before='1month')
  run_jobs()
  recorded = {event.project_id: event for event in events('storage.hard_delete')}
  assert set(recorded) == {'proj/a', 'proj/b'} and len(events('storage.hard_delete')) == 2
  event = recorded['proj/a']
  assert (event.target_type, event.target_id, event.actor_kind) == ('project', 'proj/a', 'system')
  assert event.meta["runs"] == 3 and event.meta["batches"] == 1 and event.meta["runs_with_files"] == 2
  assert event.meta["which"] == 'deleted' and event.meta["created_before"] == '1month' and event.meta["job_id"] == answer["id"]
  assert recorded['proj/b'].meta["runs"] == 1 and recorded['proj/b'].meta["runs_with_files"] == 0
  # what their members see
  listed = admin.get('/api/v1/project/audit', query_string={"project": "proj/a", "action": "storage.hard_delete"}).get_json()["events"]
  assert [e["meta"]["runs"] for e in listed] == [3]


def test_hard_deletes_that_fail_arent_recorded(admin, world, storage, monkeypatch):  # noqa: F811
  from backend import deleted_batches
  from .test_jobs import start, run_jobs
  world.run(world.batch('proj', label='fails'))
  world.run(world.batch('proj', label='works'))
  world.commit()
  real = deleted_batches.snapshot

  def snapshot(session, batch, runs):
    if batch.label == 'fails':
      raise RuntimeError("no")
    return real(session, batch, runs=runs)
  monkeypatch.setattr(deleted_batches, 'snapshot', snapshot)
  start(admin, projects=['proj'])
  run_jobs()
  [event] = events('storage.hard_delete')
  assert event.meta["runs"] == 1 and event.meta["batches"] == 1


def test_deleting_what_a_scan_found_is_recorded_in_its_projects(admin, world, storage):  # noqa: F811
  from .test_jobs import start, run_jobs
  from .test_storage_scan import scan, write
  a, b = world.batch('proj/a'), world.batch('proj/b')
  deleted = world.run(a, files=True)
  world.run(b, deleted=False, files=True)
  world.commit()
  untracked = [write(a.batch_dir / f'untracked-{i}', name='run.json') for i in range(60)]
  other = write(b.batch_dir / 'untracked', name='run.json')
  junk = write(storage / 'junk')
  paths = [str(path) for path in [deleted.output_dir, *untracked, other, junk]]
  result = scan(admin, storage)
  answer = start(admin, kind='delete_paths', scan_id=result["id"], paths=paths, requested_by='root')
  run_jobs()
  assert not junk.exists() and not other.exists()
  recorded = {event.project_id: event for event in events('storage.delete_paths')}
  assert set(recorded) == {'proj/a', 'proj/b'} and len(events('storage.delete_paths')) == 2
  event = recorded['proj/a']
  assert (event.target_type, event.target_id, event.actor_kind) == ('project', 'proj/a', 'system')
  assert event.meta["deleted"] == 61 and event.meta["bytes"] > 600 and event.meta["requested_by"] == 'root' and event.meta["job_id"] == answer["id"]
  # not all of them: events stay small
  assert len(event.meta["paths"]) == 50 and set(event.meta["paths"]) < set(paths)
  assert recorded['proj/b'].meta["paths"] == [str(other)]


def test_deleting_a_folder_is_recorded_in_the_projects_it_has_files_of(admin, world, storage):  # noqa: F811
  from .test_jobs import start, run_jobs
  from .test_storage_scan import scan
  runs = [world.run(world.batch(project_id), override=storage / 'old_[1]%' / project_id / 'run', files=True) for project_id in ('proj/a', 'proj/b')]
  beside = world.run(world.batch('proj/c'), override=storage / 'old_[1]% beside' / 'run', files=True)
  world.commit()
  folder = storage / 'old_[1]%'
  result = scan(admin, storage)
  start(admin, kind='delete_paths', scan_id=result["id"], paths=[str(folder)])
  run_jobs()
  assert not folder.exists() and beside.output_dir.exists() and len(runs) == 2
  assert {(e.project_id, e.meta["deleted"], e.meta["bytes"], *e.meta["paths"]) for e in events('storage.delete_paths')} == {
    ('proj/a', 1, 2, str(runs[0].output_dir)), ('proj/b', 1, 2, str(runs[1].output_dir))}


def deleted_paths(admin, storage, paths):  # noqa: F811
  """Deletes what a scan found: {project: (number, bytes, paths)} in the projects' audit logs"""
  from .test_jobs import start, run_jobs, job
  from .test_storage_scan import scan
  result = scan(admin, storage)
  answer = start(admin, kind='delete_paths', scan_id=result["id"], paths=[str(path) for path in paths])
  run_jobs()
  progress = job(admin, answer["id"])["progress"]
  return progress, {e.project_id: (e.meta["deleted"], e.meta["bytes"], sorted(e.meta["paths"])) for e in events('storage.delete_paths')}


def test_files_in_a_batchs_folder_are_its_projects(admin, world, storage):  # noqa: F811
  """Not only runs: notes, or a folder of some script. Elsewhere, no one says whose they are"""
  from .test_storage_scan import write
  batch, nested = world.batch('proj/a'), world.batch('proj/a/nested')
  world.run(batch, deleted=False, files=True)
  world.run(nested, deleted=False, files=True)
  world.commit()
  notes, deep = write(batch.batch_dir / 'notes', size=100), write(nested.batch_dir / 'x' / 'y', size=10)
  # beside the batches: maybe of a project whose name starts the same
  beside = write(storage / 'proj' / 'a' / 'stuff', size=1000)
  _, recorded = deleted_paths(admin, storage, [notes, deep, beside])
  assert not notes.exists() and not deep.exists() and not beside.exists()
  assert recorded == {'proj/a': (1, 100, [str(notes)]), 'proj/a/nested': (1, 10, [str(deep)])}


@pytest.mark.parametrize('inner_first', [True, False])
def test_a_folder_and_what_is_inside_count_once(admin, world, storage, inner_first):  # noqa: F811
  from .test_storage_scan import write
  batch = world.batch('proj')
  world.run(batch, deleted=False, files=True)
  world.commit()
  untracked = write(batch.batch_dir / 'x' / 'untracked', size=100, name='run.json')
  paths = [untracked, untracked.parent] if inner_first else [untracked.parent, untracked]
  progress, recorded = deleted_paths(admin, storage, paths)
  assert not untracked.parent.exists()
  assert recorded == {'proj': (1, 100, [str(untracked.parent)])}
  assert progress["bytes_deleted"] == 100 and progress["paths_deleted"] == 2


def test_a_folder_after_what_was_inside(admin, world, storage):  # noqa: F811
  """Of the same scan, in two times: the folder's size was measured before"""
  from .test_jobs import start, run_jobs
  from .test_storage_scan import scan, write
  batch = world.batch('proj')
  world.run(batch, deleted=False, files=True)
  world.commit()
  untracked = write(batch.batch_dir / 'x' / 'untracked', size=100, name='run.json')
  write(batch.batch_dir / 'x', size=5)
  scan_id = scan(admin, storage)["id"]
  for path in (untracked, untracked.parent):
    start(admin, kind='delete_paths', scan_id=scan_id, paths=[str(path)])
    run_jobs()
  assert [(e.meta["deleted"], e.meta["bytes"]) for e in events('storage.delete_paths')] == [(1, 100), (1, 5)]


def test_the_error_of_a_job_isnt_hidden_by_its_events(admin, world, storage, monkeypatch):  # noqa: F811
  """The database fails in the middle: the job says that error, and what it had deleted is recorded"""
  from sqlalchemy import text
  from backend.database import db_session
  from backend.jobs import hard_delete, storage_actions
  from .test_jobs import start, run_jobs, job
  from .test_storage_scan import scan, write
  first, second = world.batch('proj', label='first'), world.batch('proj', label='second')
  world.run(first)
  world.run(second)
  world.commit()
  paths = [write(first.batch_dir / name, size=100, name='run.json') for name in ('a', 'b')]
  world.run(first, deleted=False, files=True)
  world.commit()
  scan_id = scan(admin, storage)["id"]

  def fails_at(real, time):
    calls = []
    def call(*args, **kwargs):
      calls.append(args)
      if len(calls) == time:
        db_session.execute(text("SELECT nothing FROM nowhere"))
      return real(*args, **kwargs)
    return call
  with monkeypatch.context() as patched:
    patched.setattr(hard_delete.HardDelete, 'batch', fails_at(hard_delete.HardDelete.batch, 2))
    answer = start(admin, projects=['proj'])
    run_jobs()
  failed = job(admin, answer["id"])
  assert failed["status"] == 'failed' and 'nowhere' in failed["error"], failed["error"]
  assert [e.meta["runs"] for e in events('storage.hard_delete')] == [1]

  with monkeypatch.context() as patched:
    # its files are gone, the database didn't save it: the event does
    real = storage_actions.DeletePaths.record

    def record(*args):
      real(*args)
      db_session.execute(text("SELECT nothing FROM nowhere"))
    patched.setattr(storage_actions.DeletePaths, 'record', staticmethod(record))
    answer = start(admin, kind='delete_paths', scan_id=scan_id, paths=[str(path) for path in paths])
    run_jobs()
  failed = job(admin, answer["id"])
  assert failed["status"] == 'failed' and 'nowhere' in failed["error"], failed["error"]
  assert not paths[0].exists() and paths[1].exists()
  assert [(e.meta["deleted"], e.meta["paths"]) for e in events('storage.delete_paths')] == [(1, [str(paths[0])])]


def test_restoring_artifacts(world, monkeypatch):
  """It runs code on the server or in CI: recorded, unless a recreation already in progress is waited for"""
  from backend.database import db_session
  from backend.models import CiCommit
  batch = world.batch('proj/a')
  world.commit()
  ci_commit = db_session.query(CiCommit).filter(CiCommit.id == batch.ci_commit_id).one()
  def no_checkout():
    raise RuntimeError("no git here")
  monkeypatch.setattr(ci_commit, 'save_artifacts', no_checkout)
  assert ci_commit.restore_artifacts(force=True)["status"] == "failed"
  db_session.commit()
  [restore] = events('artifacts.restore')
  assert (restore.project_id, restore.target_type, restore.target_id) == ('proj/a', 'commit', ci_commit.hexsha)
  assert restore.meta["via"] == "source code" and restore.meta["status"] == "failed" and "no git here" in restore.meta["message"]

  # a CI recreation in progress: we wait for it, nothing starts
  from backend import recreate_artifacts
  monkeypatch.setattr(type(ci_commit), 'recreate_artifacts_settings', property(lambda self: {"webhook": {"url": "https://ci.example.com"}}))
  monkeypatch.setattr(recreate_artifacts, 'in_progress', lambda recreation: True)
  ci_commit.data = {**(ci_commit.data or {}), "artifacts_recreation": {"via": "a webhook", "at": "2026-11-21T00:00:00Z"}}
  answer = ci_commit.restore_artifacts()
  assert answer["status"] == "recreating" and "in_progress" not in answer
  db_session.commit()
  assert len(events('artifacts.restore')) == 1
