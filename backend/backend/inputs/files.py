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
file was deleted (MISSING). A folder is forgotten as soon as a file is found under it or it is back.

**The Inputs page's requests never look at the disk**: folders that aren't mounted are the slowest to ask about (an
automounter tries to mount each one, for seconds), and every request of the page and every smart search needs to know
them. They use what's remembered (unreachable_folders, readable_folders), and ask for it to be checked in the
background, at most every RECHECK_S for the whole server: the next requests see what changed.
"""
import logging
import os
import stat
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence

logger = logging.getLogger(__name__)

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


def configured_folders() -> List[str]:
  """The folders the server reads, as configured (the disk isn't read): storage roots, storage locations, data folders"""
  from .. import config, data_folders, locations
  folders = [str(root) for root in config.storage_roots]
  for more in (locations.paths, data_folders.paths):
    try:
      folders += [str(folder) for folder in more()]
    except Exception:  # e.g. no database
      pass
  return folders


def server_folders(configured: Optional[Sequence[str]] = None) -> List[str]:
  """The folders the server reads, as configured and symlinks resolved"""
  out: List[str] = []
  for folder in configured_folders() if configured is None else configured:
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
  from .. import bucket_inputs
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
  from backend.database import db_session
  return db_session.execute(text(sql), params)


def save(states: Dict[int, str], now=None) -> dict:
  """
  Records what `check` found: {marked, cleared}, the inputs now missing that weren't, and those found again.
  An input already marked keeps the date it was first found missing. The caller commits.
  """
  from ..clock import utcnow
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
  from .collections import input_file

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

# Remembered folders are looked at again at most this often, by one of the server's processes
RECHECK_S = 60
_rechecked: dict = {"at": None}


def is_back(folder: str, reach: Optional[Reachability] = None) -> bool:
  """Whether an unreachable folder is reachable now: there, and not empty"""
  reach = reach or Reachability(mounts=())
  return reach.is_dir(folder) and not reach.is_empty(folder)


def remember_unreachable(folders: Iterable[str], now=None) -> int:
  """Records folders found unreachable (they hide their inputs): how many weren't known. The caller commits."""
  from ..clock import utcnow
  folders = sorted(set(folders))
  if not folders:
    return 0
  now = now or utcnow()
  added = 0
  _known["at"] = None
  for folder in folders:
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
  return int(execute("DELETE FROM unreachable_folders WHERE folder = ANY(:folders)", {"folders": folders}).rowcount or 0)


_known: dict = {"at": None, "rows": []}
KNOWN_TTL_S = 10


def known_unreachable(cached: bool = False) -> List[dict]:
  """
  [{folder, since, checked_at}]: the unreachable folders remembered, back or not. `cached`: read at most every
  KNOWN_TTL_S seconds per process (the Inputs page's requests, the thumbnails)
  """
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
    from backend.database import db_session
    db_session.rollback()
    return []
  return [dict(row._mapping) for row in rows]


def under_unreachable(path: str) -> bool:
  """Whether a remembered unreachable folder has `path` (cached: for each thumbnail)"""
  return any(path.startswith(row['folder'].rstrip('/') + '/') for row in known_unreachable(cached=True))


def reset_caches():
  """Forgets what this process keeps of the server's folders (tests)"""
  _known.update(at=None, rows=[])
  _rechecked["at"] = None
  _readable.update(configured=None, at=0.0, folders=[])


def unreachable_folders() -> List[str]:
  """
  The folders whose inputs the Inputs page hides: those remembered. Never waits for the disk: whether they're back is
  checked in the background (forget_those_back_now), and the requests that follow show their inputs.
  """
  folders = [row['folder'] for row in known_unreachable(cached=True)]
  now = time.monotonic()
  if folders and (_rechecked["at"] is None or now - _rechecked["at"] > RECHECK_S):
    from .. import background
    _rechecked["at"] = now
    background.submit('inputs-folders-back', lambda: forget_those_back_now(folders), lane='disk')
  return folders


# Which process looks at the remembered folders: with an automounter, each look tries to mount them all
RECHECK_CLAIM = "qaboard:inputs:folders-rechecked"
# folders looked at at once: one that doesn't answer for long doesn't hold the others
RECHECK_THREADS = 8


def forget_those_back_now(folders: Sequence[str]) -> List[str]:
  """In the background: forgets those of the remembered `folders` that are back, for every process, and commits"""
  from ..hybrid_cache import redis_client, redis_available, redis_failed
  if redis_available():
    try:
      if not redis_client.set(RECHECK_CLAIM, 1, nx=True, ex=max(1, RECHECK_S)):
        return []
    except Exception:
      redis_failed()
  # no session is open here: the disk may take long to answer
  with ThreadPoolExecutor(max_workers=min(RECHECK_THREADS, len(folders))) as pool:
    back = [folder for folder, is_there in zip(folders, pool.map(is_back, folders)) if is_there]
  if back:
    from backend.database import db_session
    forget(back)
    db_session.commit()
    # read again by the next request, not what one read before the commit
    _known["at"] = None
  return back


# The configured folders the server can read, of {configured}: checked again in the background after READABLE_TTL_S
_readable: dict = {"configured": None, "at": 0.0, "folders": []}
READABLE_TTL_S = 60
# shared with the other processes: those that just started (uwsgi replaces them every hour) don't look at the disk
READABLE_SHARED = "qaboard:inputs:readable-folders"
READABLE_SHARED_TTL_S = 24 * 3600


def readable_folders() -> List[str]:
  """
  The folders the server reads (the storage, the data folders), symlinks resolved too: inputs outside are out of its
  reach. For what the Inputs page lists, not for who reads what: files are checked one by one (files.is_readable).
  Resolving them reads the disk, for each folder and each of the others: only when the configured folders changed (or no
  process did it yet), else in the background.
  """
  configured = configured_folders()
  if _readable["configured"] == configured:
    if time.monotonic() - _readable["at"] > READABLE_TTL_S:
      from .. import background
      _readable["at"] = time.monotonic()
      background.submit('inputs-readable-folders', resolve_readable_again, lane='disk')
    return _readable["folders"]
  shared = shared_readable(configured)
  if shared is not None:
    # as old as a day: checked in the background by the next request
    _readable.update(configured=configured, at=time.monotonic() - READABLE_TTL_S - 1, folders=shared)
    return shared
  return resolve_readable(configured)


def resolve_readable(configured: List[str]) -> List[str]:
  """readable_folders, read from the disk now, and kept for this process and the others"""
  import json
  from ..files import is_readable
  from ..hybrid_cache import redis_client, redis_available, redis_failed
  folders = [folder for folder in server_folders(configured) if is_readable(folder)]
  _readable.update(configured=configured, at=time.monotonic(), folders=folders)
  if redis_available():
    try:
      redis_client.set(READABLE_SHARED, json.dumps({"configured": configured, "folders": folders}), ex=READABLE_SHARED_TTL_S)
    except Exception:
      redis_failed()
  return folders


def resolve_readable_again():
  """In the background: the folders and what decides who reads them come from the database, then no transaction is open"""
  from ..database import db_session, end_transaction
  configured = configured_folders()
  end_transaction(db_session)
  resolve_readable(configured)


def shared_readable(configured: List[str]) -> Optional[List[str]]:
  """What another process found for the same configured folders, None if none did"""
  import json
  from ..hybrid_cache import redis_client, redis_available, redis_failed
  if not redis_available():
    return None
  try:
    saved = json.loads(redis_client.get(READABLE_SHARED) or 'null')
  except ValueError:
    return None
  except Exception:
    redis_failed()
    return None
  return saved['folders'] if saved and saved.get('configured') == configured else None


def forget_those_back() -> List[str]:
  """Forgets the remembered folders that are back: those forgotten. The caller commits."""
  back = [row['folder'] for row in known_unreachable() if is_back(row['folder'])]
  forget(back)
  return back


__all__: List[str] = [
  'FOUND', 'MISSING', 'UNKNOWN', 'UNREACHABLE', 'Reachability', 'file_state', 'check', 'save', 'unmark', 'resolver',
  'summary', 'server_folders', 'remember_unreachable', 'forget', 'forget_folders_of', 'unreachable_folders',
  'readable_folders', 'forget_those_back', 'known_unreachable', 'reset_caches',
]
