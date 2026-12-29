"""
A run's files, from the server, for runs whose folder isn't mounted here (they sent their files over HTTP, or are
in a storage this machine doesn't see). Fetched once per run and attempt into a local cache:

    <cache>/manifests/<key>/          a run's manifests, for `qa check-bit-accuracy` (qaboard/bit_accuracy.py)
    <cache>/files/<key>/<name>        the files scripts ask for with `run.local_path(name)` (qaboard/results.py)

The cache is under $XDG_CACHE_HOME/qaboard, else ~/.cache/qaboard. `<key>` names a run's attempt: the server, the
run's folder, id and when it finished, so a run done again is fetched again. Manifests are never removed (they are
small); files/ is kept under $QABOARD_CACHE_MAX_GB (20), the least recently asked for removed first.
"""
import contextlib
import hashlib
import json
import logging
import os
import posixpath
import tempfile
import time
from pathlib import Path
from typing import Any
from collections.abc import Callable
from urllib.parse import quote

from .http_client import ResultsError, RETRY_DELAYS, download

logger = logging.getLogger(__name__)

# Runs' manifests: the hashes of their files (qaboard/manifests.py save_outputs_manifest)
MANIFESTS = ('manifest.outputs.json', 'manifest.inputs.json')
# In a folder of fetched manifests, once they all are there: what run they are of
FETCHED_MARKER = '.qaboard-fetched-manifests'
# (connect, read) timeouts: manifests are small
MANIFEST_TIMEOUT = (10.0, 120.0)


def cache_root() -> Path:
  return Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'qaboard'


def attempt_key(server: str, run: dict[str, Any]) -> str:
  """What names a run's attempt in the cache: a run done again has another `finished_at`"""
  return hashlib.sha256(json.dumps([server, run.get('output_dir_url'), run.get('finished_at'), run.get('id')]).encode()).hexdigest()[:32]


def fetch_file(server: str, run: dict[str, Any], name: str, target: Path, token: str | None = None,
               timeout=MANIFEST_TIMEOUT) -> bool:
  """
  Saves the run's file `name` (a path in its folder, with "/") in `target`, whole or not at all.
  Returns False when the server doesn't have it (404). Raises ResultsError.
  """
  url = run.get('output_dir_url')
  if not url:
    raise ValueError(f"The server didn't say where the files of run {run.get('id')} are")
  target.parent.mkdir(parents=True, exist_ok=True)
  fd, partial = tempfile.mkstemp(prefix=f".{target.name}.", suffix='.tmp', dir=target.parent)
  os.close(fd)
  try:
    download(server, f"{url.rstrip('/')}/{quote(name)}", Path(partial), token=token, timeout=timeout, retries=RETRY_DELAYS)
    os.replace(partial, target)
  except ResultsError as e:
    if e.status == 404:
      return False
    raise
  finally:
    if os.path.exists(partial):
      os.remove(partial)
  return True


def _warn(message: str) -> None:
  from .ui import warning
  warning(message)


def fetched_manifests(run: dict[str, Any], server: str | None, token: str | None = None,
                      warn: Callable[[str], None] = _warn) -> Path | None:
  """
  A folder with the manifests of a run from QA-Board (as the API gives it, with `output_dir_url`), None if it has
  none or they can't be fetched (we `warn` why). A finished run's are fetched once: they don't change.
  """
  if not run.get('output_dir_url') or not server:
    return None
  folder = cache_root() / 'manifests' / attempt_key(server, run)
  if (folder / FETCHED_MARKER).exists() and not run.get('is_pending'):
    return folder
  found = False
  for name in MANIFESTS:
    try:
      fetched = fetch_file(server, run, name, folder / name, token=token)
    except ResultsError as e:
      warn(f"could not fetch {name} of the reference run: {e}")
      return None
    if fetched:
      found = True
    else:
      # a run done again may not have it anymore
      (folder / name).unlink(missing_ok=True)
  if not found:
    return None
  (folder / FETCHED_MARKER).write_text(str(run['output_dir_url']))
  return folder


# The default size of the cache of runs' files, in GB: $QABOARD_CACHE_MAX_GB changes it, 0 keeps everything
FILES_MAX_GB = 20.0


def files_max_bytes() -> float:
  try:
    return float(os.environ.get('QABOARD_CACHE_MAX_GB') or FILES_MAX_GB) * 1e9
  except ValueError:
    return FILES_MAX_GB * 1e9


def _name_in_run(name: str | os.PathLike) -> str:
  """`name` as a path in a run's folder, with "/": raises ValueError for paths that leave it"""
  text = os.fspath(name).replace(os.sep, '/')
  normalized = posixpath.normpath(text)
  if not text or text.startswith('/') or normalized in ('.', '..') or normalized.startswith('../') or Path(text).is_absolute():
    raise ValueError(f"local_path() takes a path inside the run's folder, like 'checkpoints/last.pt', not {text!r}")
  return normalized


def _listed(server: str, run: dict[str, Any], base: Path, token: str | None) -> dict[str, Any]:
  """
  What the run's manifest lists (name -> size and hashes), {} without one. Its hashes can't check downloads: text
  files are hashed with their line ends normalized (qaboard/manifests.py file_info).
  """
  manifest = base / '.qaboard' / MANIFESTS[0]
  try:
    if (run.get('is_pending') or not manifest.exists()) and not fetch_file(server, run, MANIFESTS[0], manifest, token=token):
      return {}
    listed = json.loads(manifest.read_text())
  except (OSError, ValueError):
    return {}
  return listed if isinstance(listed, dict) else {}


@contextlib.contextmanager
def _fetching(target: Path):
  """
  One process at a time fetches `target`: the others wait, then find it there. A lock file next to it, locked while
  we hold it open (released by the system if we die). Where files can't be locked, everyone fetches, as before.
  """
  target.parent.mkdir(parents=True, exist_ok=True)
  lock = target.with_name(f".{target.name}.lock")
  try:
    handle = open(lock, 'a+b')
  except OSError:
    yield
    return
  try:
    try:
      if os.name == 'nt':
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
      else:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_EX)
    except OSError as e:  # e.g. a filesystem without locks
      logger.debug("could not lock %s: %s", lock, e)
    yield
  finally:
    handle.close()
    try:
      lock.unlink()
    except OSError:
      pass


def _fetch_once(server: str, run: dict[str, Any], name: str, target: Path, token: str | None, done: bool) -> bool:
  """fetch_file, by one process at a time for a file of a finished run: whoever waited uses what the first fetched"""
  if not done:
    return fetch_file(server, run, name, target, token=token, timeout=None)
  with _fetching(target):
    if target.is_file():
      _used(target)
      return True
    if not fetch_file(server, run, name, target, token=token, timeout=None):
      return False
    _check_size(server, run, name, target, token)
    return True


def _check_size(server: str, run: dict[str, Any], name: str, target: Path, token: str | None) -> None:
  """
  A finished run's file, against the size its manifest lists: a copy that is shorter isn't the run's file (removed
  here, ResultsError). Sizes only: the manifest's hashes, and its sizes for text files, are of the text with its line
  ends normalized (qaboard/manifests.py file_info), which can only be shorter than the file (or a byte longer: the last
  line's end).
  """
  entry = _listed(server, run, target.parents[len(Path(name).parts) - 1], token).get(name)
  listed = entry.get('st_size') if isinstance(entry, dict) else None
  if not isinstance(listed, int) or isinstance(listed, bool):
    return
  size = target.stat().st_size
  if size + 1 < listed:
    target.unlink(missing_ok=True)
    raise ResultsError(f"{name}: got {size} bytes from the server, the manifest of run {run.get('id')} lists {listed}: "
                       "the download was cut, or the file changed since the run. Try again.")


def local_path(server: str | None, run: dict[str, Any], name: str | os.PathLike, token: str | None = None,
               folder: Path | None = None) -> Path:
  """
  A file (or a folder) of a run, as a path on this machine: in the run's `folder` when it is here (a mounted
  storage), else downloaded from the server into the cache: once for a finished run, each time while it runs.
  `run`: as the API gives it (`id`, `output_dir_url`, `finished_at`, `is_pending`).
  Raises FileNotFoundError when the run has no such file, ResultsError when the server refuses or can't be reached.
  """
  name = _name_in_run(name)
  if folder is not None and (folder / name).exists():
    return folder / name
  if not server or not run.get('output_dir_url'):
    where = f" ({folder} isn't on this machine)" if folder is not None else ''
    raise FileNotFoundError(f"{name}: run {run.get('id')} has no such file here{where}, and no server to fetch it from")
  base = cache_root() / 'files' / attempt_key(server, run)
  target = base / name
  done = not run.get('is_pending')
  if done and target.is_file():
    _used(target)
    return target
  if not _fetch_once(server, run, name, target, token, done):
    # a folder? Then it is what the run's manifest lists in it
    inside = sorted(file for file in _listed(server, run, base, token) if file.startswith(f"{name}/"))
    if not inside:
      raise FileNotFoundError(f"{name}: run {run.get('id')} has no such file. Its files: {run['output_dir_url']}")
    for file in inside:
      if done and (base / file).is_file():
        _used(base / file)
      elif not _fetch_once(server, run, file, base / file, token, done):
        raise FileNotFoundError(f"{file}: the manifest of run {run.get('id')} lists it, but the server doesn't have it (deleted since?)")
  evict(keep=base)
  return target


def _used(file: Path) -> None:
  """Says the cached file was asked for now: what `evict` sorts by (access times often aren't kept)"""
  try:
    os.utime(file)
  except OSError:
    pass


def evict(keep: Path | None = None, max_bytes: float | None = None) -> int:
  """
  Removes the cached files asked for the longest ago until files/ is under its size (not those under `keep`: what
  was just asked for stays, whatever its size). Returns how many bytes it freed.
  """
  limit = files_max_bytes() if max_bytes is None else max_bytes
  if limit <= 0:
    return 0
  files = []
  total = 0
  for folder, _, names in os.walk(cache_root() / 'files'):
    for file_name in names:
      file = Path(folder) / file_name
      try:
        stat = file.stat()
      except OSError:
        continue
      total += stat.st_size
      # downloads that a process left: theirs to remove, unless they are old
      if file_name.endswith(('.tmp', '.lock')) and time.time() - stat.st_mtime < 24 * 3600:
        continue
      if keep is None or keep not in file.parents:
        files.append((stat.st_mtime, stat.st_size, file))
  freed = 0
  for _, size, file in sorted(files, key=lambda f: f[0]):
    if total - freed <= limit:
      break
    try:
      file.unlink()
      freed += size
    except OSError:
      continue
  if freed:
    logger.info("Removed %.1f GB of runs' files from the cache (%s), the least recently used", freed / 1e9, cache_root() / 'files')
  return freed
