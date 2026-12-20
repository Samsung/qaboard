"""
Whether inputs' files are still there (test_inputs.file_missing_since), so the Inputs page can hide those deleted.

A file the server doesn't find is *missing* only when its folder is reachable, else the answer is *unknown*: an
unmounted volume, a share that is down, or a folder the server's container doesn't have looks exactly like deleted
files, and marking them would hide every input of the folder. Reachable means:
- the input's database (its root folder, e.g. /data/captures) exists and isn't empty, and
- the deepest folder that still exists on the way from the file to its database isn't empty: an unmounted folder is
  usually an empty mount point (/data/captures/night, empty, under a /data/captures that has other folders).
A mark is never final: the file found again (a thumbnail, "Check files"), or a run or `qa inputs add` recording the
input, clears it (input_catalog.record_run, add_inputs).

Who checks: the thumbnails, for the inputs people scroll past (api/inputs.py input_thumbnail), and "Check files"
(POST /inputs/check-files), for every input that matches the page's filters, a chunk per request.

Unreachable folders are remembered too, as folders (table unreachable_folders), and the Inputs page hides the
inputs under them by default ("not on the server", input_catalog.InputFilters' `reach`): servers that can't mount
every folder (users' home folders, with an automounter) would otherwise list thousands of inputs nobody can preview.
Which folder: the deepest folder that exists on the way to the file when it is empty (an empty mount point), else
the first one that doesn't exist, when that is the input's database or above it, or right under one of the folders
the server reads (the storage roots, the data folders: /home/alice under /home, an automounted home). Otherwise the
file was deleted (MISSING). A folder is forgotten as soon as a file is found under it or it is back (checked again
at most every RECHECK_S seconds per process, before the page hides anything with it).
"""
import os
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence

FOUND, MISSING, UNKNOWN, UNREACHABLE = 'found', 'missing', 'unknown', 'unreachable'

# files checked at once: network shares answer each stat in ~1-10 ms, one at a time 500 inputs would take seconds
CHECK_THREADS = 16


def is_empty_dir(path: str) -> bool:
  """Whether the folder has no entry (an unmounted mount point usually), True when it can't be read either"""
  try:
    with os.scandir(path) as entries:
      return next(entries, None) is None
  except OSError:
    return True


def is_dir(path: str) -> bool:
  try:
    return stat.S_ISDIR(os.stat(path).st_mode)
  except OSError:
    return False


def server_folders() -> List[str]:
  """The folders the server reads, as configured and symlinks resolved: storage roots, storage locations, data folders"""
  from . import config, data_folders, locations
  folders = [str(root) for root in config.storage_roots]
  for more in (locations.paths, data_folders.paths):
    try:
      folders += [str(folder) for folder in more()]
    except Exception:  # e.g. no database
      pass
  out: List[str] = []
  for folder in folders:
    for variant in (os.path.normpath(folder), os.path.realpath(folder)):
      if variant not in out and variant != '/':
        out.append(variant)
  return out


class Reachability:
  """
  Whether folders are reachable (see the module's docstring), each folder looked at once per check.
  `mounts`: the folders the server reads (server_folders(), by default): a folder missing right under one is
  unreachable (an automounted home), not deleted. `folders`: the unreachable folders found, and how many files each.
  """
  def __init__(self, mounts: Optional[Sequence[str]] = None):
    self.empty: Dict[str, bool] = {}
    self.dirs: Dict[str, bool] = {}
    self._mounts = None if mounts is None else {m.rstrip('/') or '/' for m in mounts}
    self.folders: Dict[str, int] = {}

  @property
  def mounts(self) -> set:
    if self._mounts is None:
      self._mounts = {m.rstrip('/') or '/' for m in server_folders()}
    return self._mounts

  def is_dir(self, path: str) -> bool:
    if path not in self.dirs:
      self.dirs[path] = is_dir(path)
    return self.dirs[path]

  def is_empty(self, path: str) -> bool:
    if path not in self.empty:
      self.empty[path] = is_empty_dir(path)
    return self.empty[path]

  def reachable(self, file: str, database: str) -> bool:
    """Whether a missing `file` under `database` (absolute paths) is really missing, not an unreachable folder"""
    return self.unreachable_folder(file, database) is None

  def unreachable_folder(self, file: str, database: str) -> Optional[str]:
    """For a `file` not found, under `database` (absolute paths): the folder the server doesn't see, None if it was deleted"""
    database = os.path.normpath(database) if database.startswith('/') else database.rstrip('/') or '/'
    if not self.is_dir(database):
      # the database itself isn't there: its first folder that isn't, or the deepest that is, when empty
      folder, first_missing = self.deepest(database)
      return folder if self.is_empty(folder) or first_missing is None else first_missing
    if self.is_empty(database):
      return database
    folder, first_missing = self.deepest(os.path.dirname(os.path.normpath(file)))
    if self.is_empty(folder):
      return folder
    if first_missing is not None and (len(folder) < len(database) or folder in self.mounts):
      return first_missing
    return None

  def deepest(self, folder: str) -> tuple:
    """(the deepest folder that exists from `folder` up, the first one that doesn't on the way to it or None)"""
    first_missing = None
    while folder not in ('/', '') and not self.is_dir(folder):
      folder, first_missing = os.path.dirname(folder), folder
    return folder or '/', first_missing


def file_state(path: str, database: str, reach: Reachability) -> str:
  """
  FOUND, MISSING, UNREACHABLE (its folder is in `reach.folders`) or UNKNOWN: the file at `path` (absolute, the file
  rules already checked), under its `database`
  """
  from . import bucket_inputs
  if bucket_inputs.is_virtual(path):
    # an input in a bucket: there or not, never "its folder isn't mounted"
    try:
      return FOUND if bucket_inputs.stat(path) is not None else MISSING
    except Exception:
      return UNKNOWN
  try:
    os.stat(path)
    return FOUND
  except FileNotFoundError:
    pass
  except NotADirectoryError:
    # a parent is now a file: the path is gone
    pass
  except OSError:
    # permissions, a stale NFS handle, I/O errors: not a deleted file
    return UNKNOWN
  folder = reach.unreachable_folder(path, database)
  if folder is None:
    return MISSING
  reach.folders[folder] = reach.folders.get(folder, 0) + 1
  return UNREACHABLE


def check(inputs: Sequence[dict], resolve: Callable[[dict], Optional[str]], reach: Optional[Reachability] = None,
          threads: int = CHECK_THREADS) -> Dict[int, str]:
  """
  {input id: FOUND|MISSING|UNREACHABLE|UNKNOWN} of `inputs` [{id, database, path}]. `resolve(input)`: its absolute
  path if the user can read it (the file rules), else None (UNKNOWN: we don't tell whether files the user can't read exist).
  The unreachable folders are in `reach.folders`.
  """
  reach = reach or Reachability()
  # the file rules in this thread: they read the request's user and the database. Only the disk in the others
  paths = [(row['id'], resolve(row), str(row['database'])) for row in inputs]

  def one(item) -> str:
    _, path, database = item
    return UNKNOWN if path is None else file_state(str(path), database, reach)

  if len(paths) <= 1 or threads <= 1:
    return {item[0]: one(item) for item in paths}
  with ThreadPoolExecutor(max_workers=min(threads, len(paths))) as pool:
    return dict(zip((item[0] for item in paths), pool.map(one, paths)))


# The database: test_inputs.file_missing_since

def execute(sql: str, params: dict):
  from sqlalchemy import text
  from backend import db_session
  return db_session.execute(text(sql), params)


def save(states: Dict[int, str], now=None) -> dict:
  """
  Records what `check` found: {marked, cleared}, the inputs now missing that weren't, and those found again.
  An input already marked keeps the date it was first found missing. The caller commits.
  """
  from .clock import utcnow
  missing = sorted(i for i, state in states.items() if state == MISSING)
  found = sorted(i for i, state in states.items() if state == FOUND)
  marked = cleared = 0
  if missing:
    marked = execute("UPDATE test_inputs SET file_missing_since = :now WHERE id = ANY(:ids) AND file_missing_since IS NULL",
                     {"ids": missing, "now": now or utcnow()}).rowcount
  if found:
    cleared = unmark(found)
  return {"marked": int(marked or 0), "cleared": int(cleared or 0)}


def unmark(ids: Iterable[int]) -> int:
  """The inputs' files are there (found, or a run or `qa inputs add` recorded them): not missing anymore"""
  ids = sorted(set(ids))
  if not ids:
    return 0
  return int(execute("UPDATE test_inputs SET file_missing_since = NULL WHERE id = ANY(:ids) AND file_missing_since IS NOT NULL",
                     {"ids": ids}).rowcount or 0)


def resolver(readable: Callable[[str], Optional[Path]]) -> Callable[[dict], Optional[str]]:
  """resolve() for check(): the input's absolute path if `readable(absolute path)` allows it (the file rules)"""
  from .input_collections import input_file

  def resolve(row: dict) -> Optional[str]:
    absolute = input_file(row['database'], row['path'])
    if absolute is None:
      return None
    path = readable(absolute)
    return str(path) if path is not None else None
  return resolve


def summary(states: Dict[int, str]) -> Dict[str, int]:
  """{found, missing, unknown}: unknown counts the unreachable ones too (they aren't checked: their folder isn't there)"""
  counts = {FOUND: 0, MISSING: 0, UNKNOWN: 0}
  for state in states.values():
    counts[UNKNOWN if state == UNREACHABLE else state] += 1
  return counts


# The unreachable folders (table unreachable_folders)

# A remembered folder is looked at again at most this often per process, before the page hides inputs with it
RECHECK_S = 60
_rechecked: Dict[str, tuple] = {}


def is_back(folder: str, reach: Optional[Reachability] = None) -> bool:
  """Whether an unreachable folder is reachable now: there, and not empty"""
  reach = reach or Reachability(mounts=())
  return reach.is_dir(folder) and not reach.is_empty(folder)


def remember_unreachable(folders: Iterable[str], now=None) -> int:
  """Records folders found unreachable (they hide their inputs): how many weren't known. The caller commits."""
  from .clock import utcnow
  folders = sorted(set(folders))
  if not folders:
    return 0
  now = now or utcnow()
  added = 0
  _known["at"] = None
  for folder in folders:
    _rechecked.pop(folder, None)
    row = execute("""
      INSERT INTO unreachable_folders (folder, since, checked_at) VALUES (:folder, :now, :now)
      ON CONFLICT (folder) DO UPDATE SET checked_at = EXCLUDED.checked_at
      RETURNING (xmax = 0) AS added
    """, {"folder": folder, "now": now}).fetchone()
    added += 1 if row and row[0] else 0
  return added


def forget_folders_of(paths: Iterable[str]) -> int:
  """Files found: the unreachable folders they're in are reachable again. How many were forgotten. The caller commits."""
  paths = [p for p in paths if p]
  if not paths:
    return 0
  likes = []
  for path in paths:
    folder = os.path.dirname(path)
    while folder not in ('', '/'):
      likes.append(folder)
      folder = os.path.dirname(folder)
  return forget(sorted(set(likes)))


def forget(folders: Iterable[str]) -> int:
  """Forgets unreachable folders (they're back). The caller commits."""
  folders = sorted(set(folders))
  if not folders:
    return 0
  _known["at"] = None
  for folder in folders:
    _rechecked.pop(folder, None)
  return int(execute("DELETE FROM unreachable_folders WHERE folder = ANY(:folders)", {"folders": folders}).rowcount or 0)


_known: dict = {"at": None, "rows": []}
KNOWN_TTL_S = 10


def known_unreachable(cached: bool = False) -> List[dict]:
  """
  [{folder, since, checked_at}]: the unreachable folders remembered, back or not. `cached`: read at most every
  KNOWN_TTL_S seconds per process (the Inputs page's requests, the thumbnails)
  """
  import time
  if cached and _known["at"] is not None and time.monotonic() - _known["at"] < KNOWN_TTL_S:
    return _known["rows"]
  rows = _read_unreachable()
  _known.update(at=time.monotonic(), rows=rows)
  return rows


def _read_unreachable() -> List[dict]:
  """[{folder, since, checked_at}]: the unreachable folders remembered, back or not"""
  try:
    rows = execute("SELECT folder, since, checked_at FROM unreachable_folders ORDER BY folder", {}).fetchall()
  except Exception:  # before the migration
    from backend import db_session
    db_session.rollback()
    return []
  return [dict(row._mapping) for row in rows]


def under_unreachable(path: str) -> bool:
  """Whether a remembered unreachable folder has `path` (cached: for each thumbnail)"""
  return any(path.startswith(row['folder'].rstrip('/') + '/') for row in known_unreachable(cached=True))


def reset_caches():
  """Forgets what this process keeps of the unreachable folders (tests)"""
  _known.update(at=None, rows=[])
  _rechecked.clear()


def unreachable_folders() -> List[str]:
  """
  The folders whose inputs the Inputs page hides: those remembered, minus those that are back (looked at again at most
  every RECHECK_S seconds per process; "Check files" and the thumbnails forget them in the database)
  """
  import time
  now = time.monotonic()
  out = []
  for row in known_unreachable(cached=True):
    folder = row['folder']
    checked = _rechecked.get(folder)
    if checked is None or now - checked[0] > RECHECK_S:
      checked = (now, is_back(folder))
      _rechecked[folder] = checked
    if not checked[1]:
      out.append(folder)
  return out


def forget_those_back() -> List[str]:
  """Forgets the remembered folders that are back: those forgotten. The caller commits."""
  back = [row['folder'] for row in known_unreachable() if is_back(row['folder'])]
  forget(back)
  return back


# Folder inputs (`use_parent_folder` in qaboard.yaml: a sequence, a slice of a test set, a test suite) have no format of
# their own: the Inputs page shows them by their first image (qaboard.input_previews.folder_image, which runs use for
# the previews they send), and lists their files, which the viewers open.
# Bounded: a folder of 100k frames is read in name order, at most SCAN_ENTRIES entries per folder.
SCAN_ENTRIES = 2000


def _entries(folder: str):
  """(name, is_dir, size) of a folder's first SCAN_ENTRIES entries, by name, hidden ones left out; [] if unreadable"""
  out = []
  try:
    with os.scandir(folder) as it:
      for entry in it:
        if entry.name.startswith('.'):
          continue
        try:
          is_dir = entry.is_dir()
          size = 0 if is_dir else entry.stat().st_size
        except OSError:
          continue
        out.append((entry.name, is_dir, size))
        if len(out) >= SCAN_ENTRIES:
          break
  except OSError:
    return []
  return sorted(out)


def folder_cover(folder: str) -> Optional[str]:
  """The first image of a folder input, by name: in the folder, else in its first subfolders. None without one."""
  from qaboard.input_previews import folder_image
  image = folder_image(folder)
  return str(image) if image else None


def folder_files(folder: str, limit: int) -> tuple:
  """
  ([(path from the folder, size)], truncated): a folder input's files, those right in it first, then those of its
  subfolders one level down, by name, at most `limit`
  """
  entries = _entries(folder)
  files = [(name, size) for name, is_dir, size in entries if not is_dir]
  truncated = len(entries) >= SCAN_ENTRIES
  for name, is_dir, _ in entries:
    if len(files) > limit:
      break
    if is_dir:
      sub = _entries(os.path.join(folder, name))
      truncated = truncated or len(sub) >= SCAN_ENTRIES or any(d for _, d, _ in sub)
      files += [(f"{name}/{sub_name}", size) for sub_name, sub_is_dir, size in sub if not sub_is_dir]
  return files[:limit], truncated or len(files) > limit


__all__: List[str] = [
  'FOUND', 'MISSING', 'UNKNOWN', 'UNREACHABLE', 'Reachability', 'file_state', 'check', 'save', 'unmark', 'resolver',
  'summary', 'server_folders', 'remember_unreachable', 'forget', 'forget_folders_of', 'unreachable_folders',
  'forget_those_back', 'known_unreachable', 'reset_caches', 'folder_cover', 'folder_files',
]
