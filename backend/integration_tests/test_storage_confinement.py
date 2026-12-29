"""Whose folders a commit's artifacts are: clients write qaboard.yaml, commits' ids and repositories' names (backend/storage.py)"""
import datetime
from pathlib import Path

import pytest

SHA = 'ab' * 20
OTHER_SHA = 'cd' * 20


@pytest.fixture
def uploads_root(tmp_path, monkeypatch):
  from backend import config, locations, settings
  root = tmp_path / 'uploads'
  root.mkdir()
  monkeypatch.setattr(config, 'upload_root', root)
  monkeypatch.setattr(config, 'storage_roots', [root])
  monkeypatch.setattr('backend.storage.storage_roots', [root])
  locations.invalidate()
  yield root
  locations.invalidate()


@pytest.fixture
def shared(monkeypatch):
  """storage.shared_folders, as the test sets it"""
  import sys
  import backend.api.files  # noqa: F401 (its module)
  value = {"on": False}
  # (backend.models.Project is the class: its module is in sys.modules)
  for module in ('backend.storage', 'backend.models.CiCommit', 'backend.models.Project', 'backend.api.files'):
    monkeypatch.setattr(sys.modules[module], 'shared_folders', lambda: value["on"], raising=False)
  return value


@pytest.fixture
def victim(app, uploads_root):
  """A project's artifacts, sent to the server"""
  from backend.database import db_session
  from backend import uploads
  from backend.models import Project
  db_session.add(Project(id='acme/secret', data={}))
  db_session.commit()
  folder = uploads.commit_artifacts_dir('acme/secret', SHA)
  (folder / 'manifests').mkdir(parents=True)
  (folder / 'manifests' / 'build.json').write_text('{"app": {}}')
  (folder / 'app').write_text('secret')
  yield folder
  db_session.rollback()
  db_session.query(Project).filter(Project.id == 'acme/secret').delete()
  db_session.commit()


def commit_of(project_id='evilcorp/x', hexsha=OTHER_SHA, config=None, git=None, override=None):
  from backend.models import CiCommit, Project
  project = Project(id=project_id, data={"git": git or {}, "qatools_config": config or {}})
  commit = CiCommit(hexsha, project=project, authored_datetime=datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc))
  commit.project_id = project_id
  commit.data = {"qatools_config": config or {}}
  commit.commit_dir_override = override
  return commit


def hostile(folder: Path, root: Path):
  storage = lambda **artifacts: {"storage": {"outputs": str(root), "artifacts": {"linux": str(root), **artifacts}}}
  return {
    "subproject": dict(config=storage(subproject=str(folder))),
    "parent subproject": dict(config=storage(subproject=f'../../../../../{folder.relative_to(root)}')),
    "storage": dict(config={"storage": str(folder)}),
    "override": dict(override=str(folder)),
    "repository": dict(git={"path_with_namespace": str(folder)}),
    "parent repository": dict(git={"path_with_namespace": '../../acme/secret'}),
    # what's left of the id without the repository's name was an absolute path
    "sub-project": dict(project_id=f'evilcorp{folder}', git={"path_with_namespace": 'vilcorp'}),
    "commit": dict(hexsha=str(folder)),
    "parent commit": dict(hexsha=f'../{folder}'),
  }


CASES = list(hostile(Path('/r/x'), Path('/r')))


@pytest.mark.parametrize('case', CASES)
def test_commits_folders_are_their_projects(app, uploads_root, shared, victim, case):
  """Without a shared storage, whatever clients say"""
  from backend import uploads
  commit = commit_of(**hostile(victim, uploads_root)[case])
  own = uploads_root / commit.project.id / '-'
  for folder in (commit.repo_artifacts_dir, commit.artifacts_dir, commit.outputs_dir, commit.repo_outputs_dir):
    assert folder.is_relative_to(own) and '..' not in folder.parts, folder
    # (an id with a "-" folder has no uploaded runs, but stays in its namespace)
    owner = uploads.project_of(str(folder))[1]
    assert owner == commit.project.id if uploads.supports_project(commit.project.id) else owner.startswith('evilcorp/')
  assert not any("app" in str(problem) for problem in commit.artifacts_status()["problems"])
  summary = commit.delete()
  assert summary["nb_deleted"] == 0
  assert (victim / 'app').read_text() == 'secret' and (victim / 'manifests' / 'build.json').exists()


@pytest.mark.parametrize('case', CASES)
def test_shared_storage_never_deletes_uploads_of_others(app, uploads_root, shared, victim, case):
  """With a shared storage, qaboard.yaml names folders, but not those of the files other projects sent"""
  shared["on"] = True
  commit = commit_of(**hostile(victim, uploads_root)[case])
  commit.delete()
  assert (victim / 'app').read_text() == 'secret' and (victim / 'manifests' / 'build.json').exists()


def test_shared_storage_refuses_the_uploads_of_others(app, uploads_root, shared, victim):
  from backend.storage import UnsafePathError
  shared["on"] = True
  commit = commit_of(override=str(victim))
  with pytest.raises(UnsafePathError):
    commit.check_artifacts_dir()
  assert commit.delete()["errors"]
  # a folder of its own, in the same storage
  own = uploads_root / 'evilcorp' / 'x' / 'cd' / 'cdcdcdcdcdcdcd'
  (own / 'manifests').mkdir(parents=True)
  (own / 'manifests' / 'build.json').write_text('{"app": {}}')
  (own / 'app').write_text('mine')
  commit = commit_of(override=str(own))
  assert commit.delete()["errors"] == [] and not (own / 'app').exists()


def test_uploaded_artifacts_are_still_deleted(app, uploads_root, shared, victim):
  """Same folder as the one `qa save-artifacts` sent them to"""
  from backend.artifacts import UPLOADED_ARTIFACTS
  commit = commit_of(project_id='acme/secret', hexsha=SHA)
  assert commit.repo_artifacts_dir == victim
  commit.data = {UPLOADED_ARTIFACTS: str(victim)}
  assert commit.repo_artifacts_dir == victim and commit.outputs_dir == victim.parent
  commit.check_artifacts_dir()
  assert commit.delete()["errors"] == []
  assert not victim.exists()


def test_sub_projects(app, uploads_root, shared):
  commit = commit_of(project_id='acme/repo/tools/isp', git={"path_with_namespace": 'acme/repo'})
  assert commit.project.id_relative == 'tools/isp'
  own = uploads_root / 'acme/repo/tools/isp/-' / OTHER_SHA[:2] / OTHER_SHA[2:]
  assert commit.artifacts_dir == own / 'artifacts' / 'tools/isp' and commit.outputs_dir == own
  shared["on"] = True
  commit = commit_of(project_id='acme/repo/tools/isp', git={"path_with_namespace": 'acme/repo'}, config={"storage": "/algo"})
  assert commit.artifacts_dir == Path('/algo/acme/repo') / OTHER_SHA[:2] / OTHER_SHA[2:16] / 'tools/isp'
