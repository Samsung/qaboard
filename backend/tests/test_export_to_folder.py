"""backend/api/export_to_folder.py: exports runs next to their reference's"""
import sys
import json
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def export_api(monkeypatch):
  """Loads the real backend/api/export_to_folder.py"""
  monkeypatch.setattr(sys.modules['sqlalchemy.orm'], 'joinedload', MagicMock(), raising=False)
  monkeypatch.setattr(sys.modules['backend.models'], 'slugify_hash', MagicMock(), raising=False)
  path = Path(__file__).parent.parent / "backend" / "api" / "export_to_folder.py"
  spec = importlib.util.spec_from_file_location("backend.api._export_to_folder_under_test", path)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


def run(path, input_id=None, configurations=('base',), is_pending=False):
  test_input = SimpleNamespace(abs_path=Path('/db') / path, path=Path(path), data={"id": input_id} if input_id else {})
  return SimpleNamespace(test_input=test_input, configurations=list(configurations), extra_parameters={}, data=None, platform='linux', is_pending=is_pending)


def test_load_commit(export_api, monkeypatch):
  session = MagicMock()
  monkeypatch.setattr(export_api, 'db_session', session)
  assert export_api.load_commit('project', '') is None
  session.query.assert_not_called()
  found = session.query.return_value.options.return_value.filter.return_value.one_or_none
  found.return_value = None
  assert export_api.load_commit('project', 'abcdef') is None
  found.return_value = commit = object()
  assert export_api.load_commit('project', 'abcdef') is commit
  # database errors aren't hidden as "commit not found"
  found.side_effect = RuntimeError('the database is down')
  with pytest.raises(RuntimeError):
    export_api.load_commit('project', 'abcdef')


def test_runs_on_the_same_input_match(export_api):
  new = run('a.jpg')
  assert export_api.compatible(new, run('a.jpg'))
  assert export_api.compatible(new, run('b.jpg')) is False
  # inputs that moved keep their id
  assert export_api.compatible(run('old/a.jpg', input_id='A'), run('new/a.jpg', input_id='A'))
  assert export_api.compatible(run('old/a.jpg', input_id='A'), run('new/b.jpg', input_id='B')) is False


def test_matching_output(export_api):
  reference = run('new/a.jpg', input_id='A', configurations=['base', 'tuned'])
  moved = run('old/a.jpg', input_id='A', configurations=['base', 'tuned'])
  other = run('old/b.jpg', input_id='B', configurations=['base', 'tuned'])
  assert export_api.matching_output(reference, [other, moved]) is moved
  # the same path first
  same_path = run('new/a.jpg', configurations=['other'])
  assert export_api.matching_output(reference, [moved, same_path]) is same_path
  assert export_api.matching_output(reference, [other, run('new/a.jpg', is_pending=True)]) is None


def test_matching_output_like_the_web_app(export_api):
  reference = run('a.jpg', configurations=['base', {'gain': 3}])
  closer, further = run('a.jpg', configurations=['base', {'gain': 4}]), run('a.jpg', configurations=['base', {'gain': 100}])
  assert export_api.matching_output(reference, [further, closer]) is closer
  # the same platform first
  same_platform, other_platform = run('a.jpg'), run('a.jpg')
  other_platform.platform = 'windows'
  assert export_api.matching_output(run('a.jpg'), [other_platform, same_platform]) is same_platform


def test_same_path_in_two_databases(export_api):
  fixture = json.loads((Path(__file__).resolve().parents[2] / 'tests' / 'fixtures' / 'matching.json').read_text())
  def output(id=100, database='/a', path='night/street.png', metadata=None, configurations=('base',), platform='linux', is_pending=False, extra_parameters=None, data=None):
    test_input = SimpleNamespace(abs_path=Path(database) / path, path=Path(path), data=metadata or {})
    return SimpleNamespace(id=id, test_input=test_input, configurations=list(configurations), extra_parameters=extra_parameters or {}, data=data, platform=platform, is_pending=is_pending)
  for case in fixture['cases']:
    references = [output(**r) for r in case['references']]
    for order in (1, -1):
      found = export_api.matching_output(output(**case['run']), references[::order])
      assert (found and found.id) == case['reference_id'], case['name']


def test_folders_are_real_folders(export_api, tmp_path):
  """Not a symbolic link to the run's folder, that Windows shares can't open: a folder of links, with the same subfolders"""
  source = tmp_path / 'run' / 'dma_out'
  (source / 'sub').mkdir(parents=True)
  (source / 'a.bin').write_text('a')
  (source / 'sub' / 'b.bin').write_text('b')
  export = tmp_path / 'export'
  export.mkdir()
  # an earlier export's symbolic link: replaced in our folders
  (export / 'dma_out@new').symlink_to(source)
  with pytest.raises(FileExistsError):
    export_api.export_to(export / 'dma_out@new', source, type='link', replace=False)
  export_api.export_to(export / 'dma_out@new', source, type='link', replace=True)
  assert not (export / 'dma_out@new').is_symlink()
  assert (export / 'dma_out@new' / 'sub' / 'b.bin').samefile(source / 'sub' / 'b.bin')
  # again: already there
  export_api.export_to(export / 'dma_out@new', source, type='link', replace=False)


def test_files_only_a_bucket_has_are_downloaded(export_api, tmp_path, monkeypatch):
  """Runs that keep their files in their project's bucket: downloaded (export_files.fetch), in real folders, up to the export's limit"""
  fetched = []
  def fetch(item, dest, type, user=None):
    fetched.append((item.key, str(dest), type))
    dest.write_text(item.key)
  monkeypatch.setattr(export_api, 'fetch', fetch)
  objects = {name: SimpleNamespace(key=f"run/{name}", size=10) for name in ('dma_out/a.bin', 'dma_out/sub/b.bin', 'out.png')}
  export = tmp_path / 'export'
  export.mkdir()
  assert export_api.export_from_bucket(export / 'out@new.png', objects, 'out.png', False, 'link') == 1
  assert export_api.export_from_bucket(export / 'dma_out@new', objects, 'dma_out', True, 'link') == 2
  assert (export / 'dma_out@new' / 'sub' / 'b.bin').read_text() == 'run/dma_out/sub/b.bin'
  with pytest.raises(FileExistsError):
    export_api.export_from_bucket(export / 'out@new.png', objects, 'out.png', False, 'link')
  export_api.export_from_bucket(export / 'out@new.png', objects, 'out.png', False, 'link', replace=True)
  # past the limit, files aren't downloaded
  budget = {"left": 15}
  assert export_api.export_from_bucket(export / 'again.png', objects, 'out.png', False, 'link', budget=budget) == 1
  with pytest.raises(Exception, match='QABOARD_EXPORT_DOWNLOAD_MAX_MB'):
    export_api.export_from_bucket(export / 'more.png', objects, 'out.png', False, 'link', budget=budget)
  assert len(fetched) == 5 and not (export / 'more.png').exists()


def test_refused_where_people_dont_open_the_servers_folders(export_api, dummy_app, monkeypatch):
  """storage.shared_paths off: a folder of the server is no use, /api/v1/exports sends zips"""
  from flask import g
  monkeypatch.setattr(export_api, 'shared_paths', lambda: False)
  with dummy_app.test_request_context('/api/v1/export/?project=p&new_commit_id=abc', method='POST'):
    g.user = {"user_name": "alice"}
    g.actor = SimpleNamespace(user=None, token='a token')
    response = export_api.export_to_folder()
    assert response.status_code == 400 and response.get_json()['reason'] == 'no_shared_paths' and 'zip' in response.get_json()['error']


def test_windows_folders_and_destinations(export_api, dummy_app, monkeypatch):
  """Like /api/v1/exports: Windows paths on no share the server maps are refused with the shares it knows, and folders when admins don't offer them"""
  import qaboard.compat
  import backend.export_destinations as destinations
  from flask import g
  monkeypatch.setattr(export_api, 'shared_paths', lambda: True)
  monkeypatch.setattr(export_api, 'require_project_access', lambda *args, **kwargs: None)
  commit = SimpleNamespace(hexsha='abc', get_or_create_batch=lambda label: SimpleNamespace(id=1, outputs=[]))
  monkeypatch.setattr(export_api, 'load_commit', lambda project, commit_id: commit)
  monkeypatch.setattr(qaboard.compat, 'mappings', (('\\\\netapp\\algo', '/algo'),))
  offered = ['folder']
  monkeypatch.setattr(destinations, 'offered', lambda: offered)
  def export(export_dir):
    with dummy_app.test_request_context('/api/v1/export/', query_string={"project": "p", "new_commit_id": "abc", "export_dir": export_dir}, method='POST'):
      g.user = {"user_name": "alice"}
      g.actor = SimpleNamespace(user=None, token='a token')
      response = export_api.export_to_folder()
      return response.status_code, response.get_json()
  status, error = export('"\\\\elsewhere\\share\\x"')
  assert (status, error['reason'], error['shares']) == (400, 'unknown_windows_share', ['\\\\netapp\\algo'])
  assert error['error'].startswith("QA-Board doesn't know where \\\\elsewhere\\share\\x is")
  offered = ['zip']
  status, error = export('/algo/x')
  assert (status, error['reason'], error['destinations']) == (400, 'export_destination_off', ['zip'])
