"""Whether inputs' files are missing, or their folder unreachable (backend/inputs/files.py)"""
import os

import pytest

from backend.inputs import files as input_files
from backend.inputs.files import FOUND, MISSING, UNKNOWN, UNREACHABLE, Reachability, check, file_state


def layout(tmp_path):
  """/data with captures/night/1.raw, captures/day/ (empty), and an empty mount point captures/usb"""
  data = tmp_path / 'data'
  (data / 'captures' / 'night').mkdir(parents=True)
  (data / 'captures' / 'night' / '1.raw').write_bytes(b'raw')
  (data / 'captures' / 'night' / '2.raw').write_bytes(b'raw')
  (data / 'captures' / 'usb').mkdir()
  return data


def state(data, path, database=None, mounts=()):
  return file_state(str(data / path), str(database or data), Reachability(mounts=mounts))


def test_found_and_missing(tmp_path):
  data = layout(tmp_path)
  assert state(data, 'captures/night/1.raw') == FOUND
  # deleted, its folder still has other files
  assert state(data, 'captures/night/3.raw') == MISSING
  # its whole folder deleted: the deepest folder left has others
  assert state(data, 'captures/evening/1.raw') == MISSING
  # a parent is a file now
  assert state(data, 'captures/night/1.raw/x') == MISSING


def test_unreachable_folders_are_not_missing(tmp_path):
  data = layout(tmp_path)
  # an empty mount point: unmounted, not deleted
  assert state(data, 'captures/usb/1.raw') == UNREACHABLE
  assert state(data, 'captures/usb/deep/1.raw') == UNREACHABLE
  # the database itself is gone, or empty
  assert state(data, 'x/1.raw', database=tmp_path / 'gone') == UNREACHABLE
  empty = tmp_path / 'empty'
  empty.mkdir()
  reach = Reachability(mounts=())
  assert file_state(str(empty / '1.raw'), str(empty), reach) == UNREACHABLE
  # which folder isn't there: the empty mount point, or the first folder missing, at or above the database
  reach = Reachability(mounts=())
  for path, database in (('captures/usb/deep/1.raw', data), ('captures/usb/2.raw', data), ('gone/x/1.raw', data / 'gone' / 'x')):
    assert file_state(str(data / path), str(database), reach) == UNREACHABLE
  assert reach.folders == {str(data / 'captures/usb'): 2, str(data / 'gone'): 1}


def test_folders_missing_right_under_a_mount_are_unreachable(tmp_path):
  """Automounted homes: /home has the homes mounted now, /home/alice isn't one of them. Not deleted files."""
  home = tmp_path / 'home'
  (home / 'bob').mkdir(parents=True)
  (home / 'bob' / '1.raw').write_bytes(b'raw')
  # the input's database is above the home: without knowing /home is a mount, alice's files look deleted
  assert state(tmp_path, 'home/alice/caps/1.raw', database=tmp_path) == MISSING
  reach = Reachability(mounts=[str(home)])
  assert file_state(str(home / 'alice/caps/1.raw'), str(tmp_path), reach) == UNREACHABLE
  assert reach.folders == {str(home / 'alice'): 1}
  # a file deleted in a home that is there: missing
  assert file_state(str(home / 'bob/2.raw'), str(tmp_path), reach) == MISSING
  assert file_state(str(home / 'bob/old/2.raw'), str(home / 'bob'), reach) == MISSING


def test_unreadable_is_unknown(tmp_path, monkeypatch):
  data = layout(tmp_path)

  def denied(path):
    raise PermissionError(path)
  monkeypatch.setattr(input_files.os, 'stat', denied)
  assert file_state(str(data / 'captures/night/1.raw'), str(data), Reachability()) == UNKNOWN


def test_check_many(tmp_path):
  data = layout(tmp_path)
  rows = [{"id": i, "database": str(data), "path": p} for i, p in
          enumerate(['captures/night/1.raw', 'captures/night/9.raw', 'captures/usb/1.raw', 'secret/1.raw', 'repo.raw'])]

  def resolve(row):
    # the file rules: secret/ isn't readable
    if row['path'].startswith('secret'):
      return None
    return os.path.join(row['database'], row['path'])
  reach = Reachability(mounts=())
  states = check(rows, resolve, reach)
  assert states == {0: FOUND, 1: MISSING, 2: UNREACHABLE, 3: UNKNOWN, 4: MISSING}
  assert reach.folders == {str(data / 'captures/usb'): 1}
  assert check(rows, resolve, Reachability(mounts=()), threads=1) == states
  # unreachable ones aren't checked: counted as unknown
  assert input_files.summary(states) == {FOUND: 1, MISSING: 2, UNKNOWN: 2}


@pytest.fixture
def remembered(tmp_path, monkeypatch):
  """Two remembered folders, an empty mount point and one that isn't there, without Redis nor database: `forgotten`"""
  from types import SimpleNamespace
  from backend import database
  from backend import background, hybrid_cache
  usb = tmp_path / 'usb'
  usb.mkdir()
  forgotten, submitted = [], []
  monkeypatch.setattr(hybrid_cache, 'redis_available', lambda: False)
  monkeypatch.setattr(input_files, '_read_unreachable', lambda: [{"folder": f, "since": None, "checked_at": None}
                                                                 for f in (str(usb), str(tmp_path / 'gone')) if f not in forgotten])
  monkeypatch.setattr(input_files, 'forget', lambda folders: forgotten.extend(folders))
  monkeypatch.setattr(database, 'db_session', SimpleNamespace(commit=lambda: None))
  monkeypatch.setattr(background, 'submit', lambda key, work, lane='main': submitted.append((key, work, lane)))
  input_files.reset_caches()
  yield SimpleNamespace(usb=usb, gone=tmp_path / 'gone', forgotten=forgotten, submitted=submitted)
  input_files.reset_caches()


def test_unreachable_folders_are_shown_again_once_back(remembered, monkeypatch):
  """Remembered folders that are back are found in the background, and forgotten: the next requests show their inputs"""
  both = [str(remembered.usb), str(remembered.gone)]
  assert input_files.unreachable_folders() == both
  # looked at again only every RECHECK_S seconds, apart from the work that doesn't read the disk
  assert input_files.unreachable_folders() == both
  assert [(key, lane) for key, _, lane in remembered.submitted] == [('inputs-folders-back', 'disk')]
  remembered.submitted.pop()[1]()
  assert remembered.forgotten == [] and input_files.unreachable_folders() == both
  (remembered.usb / '1.raw').write_bytes(b'raw')
  monkeypatch.setattr(input_files, 'RECHECK_S', -1)
  input_files.unreachable_folders()
  remembered.submitted.pop()[1]()
  assert remembered.forgotten == [str(remembered.usb)]
  assert input_files.unreachable_folders() == [str(remembered.gone)]


def test_requests_never_wait_for_unmounted_folders(remembered, monkeypatch):
  """An automounter takes seconds to say a folder isn't there: with 20 of them, the Inputs page waited for all of them"""
  def disk(*args, **kwargs):
    raise AssertionError("the request read the disk")
  for name in ('is_dir', 'is_empty_dir', 'is_back'):
    monkeypatch.setattr(input_files, name, disk)
  assert len(input_files.unreachable_folders()) == 2


def test_the_readable_folders_are_resolved_once_then_in_the_background(remembered, tmp_path, monkeypatch):
  from backend import files
  resolved = []
  configured = [str(tmp_path / 'a'), str(tmp_path / 'secret')]
  monkeypatch.setattr(input_files, 'configured_folders', lambda: list(configured))
  monkeypatch.setattr(input_files, 'shared_readable', lambda configured: None)
  monkeypatch.setattr(files, 'is_readable', lambda folder: resolved.append(folder) or 'secret' not in folder)
  assert input_files.readable_folders() == [str(tmp_path / 'a')]
  resolved.clear()
  assert input_files.readable_folders() == [str(tmp_path / 'a')] and resolved == []
  # after a while: the same answer at once, and a check in the background
  monkeypatch.setattr(input_files, 'READABLE_TTL_S', -1)
  assert input_files.readable_folders() == [str(tmp_path / 'a')] and resolved == []
  assert [(key, lane) for key, _, lane in remembered.submitted] == [('inputs-readable-folders', 'disk')]
  # admins added a folder: seen by the next request
  configured.append(str(tmp_path / 'b'))
  assert input_files.readable_folders() == [str(tmp_path / 'a'), str(tmp_path / 'b')]


def test_resolver_uses_the_file_rules(tmp_path):
  allowed = []
  resolve = input_files.resolver(lambda absolute: allowed.append(absolute) or (absolute if 'ok' in absolute else None))
  assert resolve({"database": "/data", "path": "ok/1.raw"}) == "/data/ok/1.raw"
  assert resolve({"database": "/data", "path": "no/1.raw"}) is None
  # in the repository (a relative database): the server doesn't read it
  assert resolve({"database": ".", "path": "ok/1.raw"}) is None
  assert allowed == ["/data/ok/1.raw", "/data/no/1.raw"]
