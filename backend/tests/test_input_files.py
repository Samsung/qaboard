"""Whether inputs' files are missing, or their folder unreachable (backend/input_files.py)"""
import os

from backend import input_files
from backend.input_files import FOUND, MISSING, UNKNOWN, Reachability, check, file_state


def layout(tmp_path):
  """/data with captures/night/1.raw, captures/day/ (empty), and an empty mount point captures/usb"""
  data = tmp_path / 'data'
  (data / 'captures' / 'night').mkdir(parents=True)
  (data / 'captures' / 'night' / '1.raw').write_bytes(b'raw')
  (data / 'captures' / 'night' / '2.raw').write_bytes(b'raw')
  (data / 'captures' / 'usb').mkdir()
  return data


def state(data, path, database=None):
  return file_state(str(data / path), str(database or data), Reachability())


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
  assert state(data, 'captures/usb/1.raw') == UNKNOWN
  assert state(data, 'captures/usb/deep/1.raw') == UNKNOWN
  # the database itself is gone, or empty
  assert state(data, 'x/1.raw', database=tmp_path / 'gone') == UNKNOWN
  empty = tmp_path / 'empty'
  empty.mkdir()
  assert file_state(str(empty / '1.raw'), str(empty), Reachability()) == UNKNOWN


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
  states = check(rows, resolve)
  assert states == {0: FOUND, 1: MISSING, 2: UNKNOWN, 3: UNKNOWN, 4: MISSING}
  assert check(rows, resolve, threads=1) == states
  assert input_files.summary(states) == {FOUND: 1, MISSING: 2, UNKNOWN: 2}


def test_resolver_uses_the_file_rules(tmp_path):
  allowed = []
  resolve = input_files.resolver(lambda absolute: allowed.append(absolute) or (absolute if 'ok' in absolute else None))
  assert resolve({"database": "/data", "path": "ok/1.raw"}) == "/data/ok/1.raw"
  assert resolve({"database": "/data", "path": "no/1.raw"}) is None
  # in the repository (a relative database): the server doesn't read it
  assert resolve({"database": ".", "path": "ok/1.raw"}) is None
  assert allowed == ["/data/ok/1.raw", "/data/no/1.raw"]
