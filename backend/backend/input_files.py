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
"""
import os
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence

FOUND, MISSING, UNKNOWN = 'found', 'missing', 'unknown'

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


class Reachability:
  """Whether folders are reachable (see the module's docstring), each folder looked at once per check"""
  def __init__(self):
    self.empty: Dict[str, bool] = {}
    self.dirs: Dict[str, bool] = {}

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
    database = database.rstrip('/') or '/'
    if not self.is_dir(database) or self.is_empty(database):
      return False
    folder = os.path.dirname(file)
    # the deepest folder that exists, between the file and its database
    while len(folder) > len(database) and not self.is_dir(folder):
      folder = os.path.dirname(folder)
    return not self.is_empty(folder)


def file_state(path: str, database: str, reach: Reachability) -> str:
  """FOUND, MISSING or UNKNOWN: the file at `path` (absolute, the file rules already checked), under its `database`"""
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
  return MISSING if reach.reachable(path, database) else UNKNOWN


def check(inputs: Sequence[dict], resolve: Callable[[dict], Optional[str]], reach: Optional[Reachability] = None,
          threads: int = CHECK_THREADS) -> Dict[int, str]:
  """
  {input id: FOUND|MISSING|UNKNOWN} of `inputs` [{id, database, path}]. `resolve(input)`: its absolute path if the
  user can read it (the file rules), else None (UNKNOWN: we don't tell whether files the user can't read exist).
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
  counts = {FOUND: 0, MISSING: 0, UNKNOWN: 0}
  for state in states.values():
    counts[state] += 1
  return counts


__all__: List[str] = ['FOUND', 'MISSING', 'UNKNOWN', 'Reachability', 'file_state', 'check', 'save', 'unmark', 'resolver', 'summary']
