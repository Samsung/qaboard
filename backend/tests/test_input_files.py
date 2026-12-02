"""Whether inputs' files are missing, or their folder unreachable (backend/input_files.py)"""
import os

from backend import input_files
from backend.input_files import FOUND, MISSING, UNKNOWN, UNREACHABLE, Reachability, check, file_state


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


def test_unreachable_folders_are_shown_again_once_back(tmp_path, monkeypatch):
  """The page hides inputs of remembered folders, but not of those back, even before they're forgotten"""
  usb = tmp_path / 'usb'
  usb.mkdir()
  rows = [{"folder": str(usb), "since": None, "checked_at": None}, {"folder": str(tmp_path / 'gone'), "since": None, "checked_at": None}]
  monkeypatch.setattr(input_files, 'known_unreachable', lambda cached=False: rows)
  monkeypatch.setattr(input_files, '_rechecked', {})
  assert input_files.unreachable_folders() == [str(usb), str(tmp_path / 'gone')]
  (usb / '1.raw').write_bytes(b'raw')
  # looked at again only every RECHECK_S seconds
  assert input_files.unreachable_folders() == [str(usb), str(tmp_path / 'gone')]
  monkeypatch.setattr(input_files, 'RECHECK_S', -1)
  assert input_files.unreachable_folders() == [str(tmp_path / 'gone')]


def test_resolver_uses_the_file_rules(tmp_path):
  allowed = []
  resolve = input_files.resolver(lambda absolute: allowed.append(absolute) or (absolute if 'ok' in absolute else None))
  assert resolve({"database": "/data", "path": "ok/1.raw"}) == "/data/ok/1.raw"
  assert resolve({"database": "/data", "path": "no/1.raw"}) is None
  # in the repository (a relative database): the server doesn't read it
  assert resolve({"database": ".", "path": "ok/1.raw"}) is None
  assert allowed == ["/data/ok/1.raw", "/data/no/1.raw"]
