"""
Tests for backend/jobs/storage_actions.py: importing the untracked runs a scan found. The database is mocked.
"""
import json
import sys
import types
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def storage_actions(monkeypatch):
  """The real backend/jobs/storage_actions.py, with a mocked database session"""
  # what it imports for the first time (jobs/scan.py, and through it backend/exports.py; export_jobs...) keeps the fake
  # database and models below: they're forgotten after the test, so that other tests import them again
  before = set(sys.modules)
  database = types.ModuleType('backend.database')
  database.db_session = MagicMock(name='db_session')
  database.engine, database.make_engine = MagicMock(name='engine'), MagicMock(name='make_engine')
  monkeypatch.setitem(sys.modules, 'backend.database', database)
  for name in ('storage_usage', 'accounts'):
    module = types.ModuleType(f'backend.{name}')
    monkeypatch.setitem(sys.modules, f'backend.{name}', module)
  sys.modules['backend.storage_usage'].refresh_batches = MagicMock()
  sys.modules['backend.accounts'].resolve = lambda owner: owner
  models = sys.modules['backend.models']
  for name in ('Export', 'Output', 'TestInput', 'StorageScanEntry', 'StorageScan', 'Batch'):
    monkeypatch.setattr(models, name, MagicMock(name=name), raising=False)
  path = Path(__file__).parent.parent / "backend" / "jobs" / "storage_actions.py"
  spec = importlib.util.spec_from_file_location("backend.jobs._storage_actions_under_test", path)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  # `from .. import storage_usage` gives the real one, once another test imported it: the package's attribute comes first
  for name in ('storage_usage', 'accounts'):
    monkeypatch.setattr(module, name, sys.modules[f'backend.{name}'])
  yield module
  for name in sorted(set(sys.modules) - before, reverse=True):
    if name.startswith('backend.'):
      imported = sys.modules.pop(name)
      parent, _, child = name.rpartition('.')
      if getattr(sys.modules.get(parent), child, None) is imported:
        delattr(sys.modules[parent], child)


@pytest.fixture
def untracked_run(storage_actions, tmp_path):
  run_dir = tmp_path / 'output' / 'a.jpg'
  run_dir.mkdir(parents=True)
  (run_dir / 'run.json').write_text(json.dumps({"database": "/datasets", "input_path": "a.jpg", "platform": "linux"}))
  (run_dir / 'metrics.json').write_text(json.dumps({"psnr": 30}))
  entry = SimpleNamespace(kind='untracked_run', action=None, ref={"batch_id": 5}, bytes=10, owner='alice', newest_mtime=None)
  storage_actions.db_session.get.side_effect = lambda model, key: entry if model is storage_actions.StorageScanEntry else SimpleNamespace(id=5, ci_commit=SimpleNamespace(project_id='group/project'))
  storage_actions.Output.query.filter.return_value.first.return_value = None
  storage_actions.TestInput.query.filter.return_value.one_or_none.return_value = SimpleNamespace(id=12)
  return SimpleNamespace(path=str(run_dir), entry=entry)


def import_runs(storage_actions, paths):
  report = MagicMock()
  report.should_stop.return_value = False
  storage_actions.ImportRuns.run({"scan_id": 1, "paths": paths, "requested_by": "admin"}, report)
  return report


def test_imported_runs_are_recorded_for_the_inputs_tab(storage_actions, untracked_run, monkeypatch):
  record = MagicMock(return_value=True)
  monkeypatch.setattr(storage_actions, 'record_run_in_savepoint', record)
  report = import_runs(storage_actions, [untracked_run.path])
  assert untracked_run.entry.action == 'imported'
  report.add.assert_called_once()
  (session, input_id, project_id), kwargs = record.call_args
  assert (input_id, project_id) == (12, 'group/project')
  assert session is storage_actions.db_session and kwargs['new_output'] is True and kwargs['now'] is not None


def test_imports_go_on_if_the_input_cannot_be_recorded(storage_actions, untracked_run, monkeypatch):
  # e.g. before the migration that adds input_projects: the savepoint is undone, the run is imported
  from backend.inputs import catalog as input_catalog
  monkeypatch.setattr(input_catalog, 'record_run', MagicMock(side_effect=RuntimeError("relation input_projects does not exist")))
  session = storage_actions.db_session
  report = import_runs(storage_actions, [untracked_run.path])
  assert untracked_run.entry.action == 'imported'
  report.add.assert_called_once()
  session.begin_nested.assert_called_once()
  session.commit.assert_called_once()
  session.rollback.assert_not_called()


def test_deleting_exports_deletes_what_their_destination_says(storage_actions, monkeypatch):
  from backend import buckets, export_jobs, fs_utils, storage, tokens
  deleted, revoked, prefixes = [], [], []
  monkeypatch.setattr(storage, 'check_storage_path', lambda path: None)
  monkeypatch.setattr(fs_utils, 'rmtree', lambda path: deleted.append(str(path)))
  monkeypatch.setattr(fs_utils, 'rm_empty_parents', lambda path: None)
  monkeypatch.setattr(tokens, 'revoke_export_tokens', lambda export_id, reason: revoked.append(export_id))
  # folders: in the server's storage
  assert storage_actions.delete_files(SimpleNamespace(id=1, destination='folder', path='/exports/alice/night', project_id='p')) is None
  assert deleted == ['/exports/alice/night']
  # zips: their own folder, with what attempts left
  monkeypatch.setattr(export_jobs, 'archives_root', lambda: Path('/nowhere/.archives'))
  archive = SimpleNamespace(id=2, destination='archive', path='/nowhere/.archives/0123abcd/night.zip', project_id='p')
  import shutil
  monkeypatch.setattr(shutil, 'rmtree', lambda path, ignore_errors=False: deleted.append(str(path)))
  assert storage_actions.delete_files(archive) is None
  assert deleted[-1] == '/nowhere/.archives/0123abcd'
  # on a team's machine: forgotten, its files stay there; its agent can't fetch more
  assert storage_actions.delete_files(SimpleNamespace(id=3, destination='agent', path='agent:lab:results/alice/p/night', project_id='p')) is None
  assert revoked == [3] and len(deleted) == 2
  # in the project's bucket: deleted, when its owners let QA-Board delete there, else said so
  bucket = SimpleNamespace(url='s3://team/qaboard/', deletes=True, options={})
  monkeypatch.setattr(buckets, 'of_url', lambda url, project_id: bucket)
  monkeypatch.setattr(buckets, 'delete_prefix', lambda bucket, key: prefixes.append(key))
  in_bucket = SimpleNamespace(id=4, destination='bucket', path='s3://team/qaboard/exports/alice/p/night/', project_id='p')
  assert storage_actions.delete_files(in_bucket) is None and len(prefixes) == 1
  bucket.deletes = False
  assert "its owners' choice" in storage_actions.delete_files(in_bucket) and len(prefixes) == 1
  monkeypatch.setattr(buckets, 'of_url', lambda url, project_id: None)
  assert "doesn't connect anymore" in storage_actions.delete_files(in_bucket) and len(prefixes) == 1
