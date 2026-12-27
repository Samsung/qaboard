"""
Inputs in a bucket: `inputs.database: s3://my-bucket/datasets` in qaboard.yaml (or a batch's `database`, or
`qa --database`), for projects whose inputs aren't on a storage every machine mounts.

The project's owners connect the bucket to QA-Board, for inputs (Admin → Storage): the server holds the credentials,
this machine needs none. QA-Board then reads the inputs too: thumbnails, the viewers, the list of a batch's tests.

- `qa batch` asks the server what is in the database (`listing`) and matches the batches' globs on it.
- `qa run` downloads its input, with URLs the server signs for its files (`fetch`), into a folder that mirrors the
  bucket, <cache>/<bucket>/<key>: the run's code gets a path, as always. Files that are there with the bucket's size
  and time aren't downloaded again; one process downloads a file at a time.
- Where: `$QABOARD_INPUTS_CACHE`, else `inputs.cache` in qaboard.yaml, else ~/.cache/qaboard/inputs. On a storage your
  machines share, each input is downloaded once for all of them.
- Or nothing is downloaded: when this machine has the bucket's files already (mounted with mountpoint-s3, synced,
  or the on-premise copy), say where, with `inputs.mounts` in qaboard.yaml or `$QABOARD_INPUTS_MOUNTS`
  ("s3://my-bucket/datasets=/mnt/datasets", several separated by commas). `qa` then reads and lists them there, and
  never asks the server. Machines without a folder qaboard.yaml names download.

For the rest of `qa`, the database is that local folder (`local_root`); what is sent to QA-Board is its URL
(`name_of`). Server side: backend/backend/bucket_inputs.py. Design: docs/design/bucket-inputs.md.
"""
from __future__ import annotations

import logging
import os
import re
import sys
import threading
import uuid
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path, PurePosixPath
from typing import Any
from collections.abc import Callable, Generator, Iterable

logger = logging.getLogger(__name__)

SCHEME = 's3://'
# How many files this process downloads at once
WORKERS = 8
_downloading = threading.BoundedSemaphore(WORKERS)
# ... and for how many inputs, when they're fetched together (fetch_each)
INPUTS_AT_ONCE = 4
# what Path('s3://bucket/key') turns a URL into: said back as a URL
_MANGLED = re.compile(r'^s3:[/\\]+(?=[^/\\])')


class BucketInputsError(Exception):
  """Inputs in a bucket couldn't be listed or fetched: the message says what to do"""


def is_url(value: Any) -> bool:
  return isinstance(value, str) and value.startswith(SCHEME)


def as_url(value: Any) -> str | None:
  """The URL a database was given as: 's3://bucket/key', also from the Path it became (s3:/bucket/key), else None"""
  text = os.fspath(value) if isinstance(value, os.PathLike) else value
  if not isinstance(text, str):
    return None
  if text.startswith(SCHEME):
    return text.rstrip('/')
  if _MANGLED.match(text):
    return (SCHEME + _MANGLED.sub('', text).replace('\\', '/')).rstrip('/')
  return None


def _split(url: str) -> tuple[str, str]:
  bucket, _, key = url[len(SCHEME):].partition('/')
  return bucket, key.strip('/')


def _inputs_config() -> dict[str, Any]:
  """qaboard.yaml's `inputs`, when a project was read: never reads one itself (qaboard.config does, from the cwd)"""
  config_module = sys.modules.get('qaboard.config')
  inputs = config_module._current.config.get('inputs') if config_module is not None and config_module._current is not None else None
  return inputs if isinstance(inputs, dict) else {}


def _location(spec: Any) -> Path | None:
  """A folder from qaboard.yaml: a path, or {linux:, windows:} like the other locations"""
  if isinstance(spec, dict):
    spec = spec.get('windows' if os.name == 'nt' else 'linux', spec.get('path'))
  if not isinstance(spec, (str, os.PathLike)) or not os.fspath(spec):
    return None
  return Path(os.path.expandvars(os.fspath(spec))).expanduser()


def cache_dir() -> Path:
  """Where inputs from buckets are downloaded: $QABOARD_INPUTS_CACHE, `inputs.cache` in qaboard.yaml, ~/.cache/qaboard/inputs"""
  configured = os.environ.get('QABOARD_INPUTS_CACHE')
  if configured:
    return Path(configured).expanduser()
  from_config = _location(_inputs_config().get('cache'))
  if from_config is not None:
    return from_config
  base = os.environ.get('XDG_CACHE_HOME') or os.path.join(os.path.expanduser('~'), '.cache')
  return Path(base) / 'qaboard' / 'inputs'


def mounts() -> list[tuple[str, Path]]:
  """
  [(URL, folder)]: where this machine already has a bucket's files, the longest URLs first.
  $QABOARD_INPUTS_MOUNTS ("s3://bucket/folder=/mnt/folder,s3://other=/mnt/other") comes before qaboard.yaml's `inputs.mounts`,
  whose folders count only where they exist: the environment's are this machine's word, and a missing one is an error to see.
  """
  found: dict[str, Path] = {}
  from_config = _inputs_config().get('mounts')
  if isinstance(from_config, dict):
    for url, spec in from_config.items():
      folder = _location(spec)
      # qaboard.yaml is every machine's: those that don't have the folder (a laptop, a CI runner) download instead
      if as_url(url) and folder is not None and folder.is_dir():
        found[as_url(url) or ''] = folder
  for entry in re.split(r'[,\n]+', os.environ.get('QABOARD_INPUTS_MOUNTS') or ''):
    url, separator, folder = entry.strip().partition('=')
    if separator and as_url(url.strip()) and folder.strip():
      found[as_url(url.strip()) or ''] = Path(folder.strip()).expanduser()
  return sorted(found.items(), key=lambda item: -len(item[0]))


def _mount_of(url: str) -> Path | None:
  for mounted, folder in mounts():
    if url == mounted or url.startswith(mounted + '/'):
      return folder.joinpath(*[part for part in url[len(mounted):].split('/') if part])
  return None


def local_root(url: str) -> Path:
  """The folder that stands for a database in a bucket on this machine: where it is mounted, else in the cache"""
  url = as_url(url) or url
  mounted = _mount_of(url)
  if mounted is not None:
    return mounted
  bucket, key = _split(url)
  return cache_dir().joinpath(bucket, *key.split('/')) if key else cache_dir() / bucket


def location(spec: Any) -> Path | None:
  """For what resolves a database (conventions.location_from_spec): its local folder when it names a bucket, else None"""
  url = as_url(spec)
  return local_root(url) if url else None


def _under(path: Path, folder: Path) -> tuple[str, ...] | None:
  """The parts of `path` under `folder`, None when it isn't there. Also through symlinks: `qa` resolves databases"""
  for normalize in (os.path.abspath, os.path.realpath):
    try:
      return Path(normalize(path)).relative_to(normalize(folder)).parts
    except ValueError:
      continue
  return None


def url_of(path: Any) -> str | None:
  """The URL of a folder or file that stands for something in a bucket (a mount, the cache), None for other paths"""
  if path is None:
    return None
  url = as_url(path)
  if url:
    return url
  try:
    path = Path(path)
  except TypeError:
    return None
  for mounted, folder in mounts():
    parts = _under(path, folder)
    if parts is not None:
      return '/'.join([mounted, *parts])
  parts = _under(path, cache_dir())
  if parts:
    return SCHEME + '/'.join(parts)
  return None


def is_downloaded(database: Any) -> bool:
  """Whether a database's files come from the server (its folder is in the cache), not from a mount or a plain folder"""
  try:
    return bool(_under(Path(database), cache_dir())) and not any(_under(Path(database), folder) is not None for _, folder in mounts())
  except TypeError:
    return False


def name_of(database: Any) -> Any:
  """What QA-Board is told a database is: its URL when it stands for a bucket, else itself"""
  return url_of(database) or database


def named(fields: dict[str, Any]) -> dict[str, Any]:
  """`fields` as sent to QA-Board (api.notify_qa_database): a `database` in a bucket by its URL, not by this machine's folder"""
  url = url_of(fields.get('database')) if fields.get('database') is not None else None
  return {**fields, 'database': url} if url else fields


# ---- what is in a database

def _segment(segment: str) -> str:
  out, i = '', 0
  while i < len(segment):
    c = segment[i]
    if c == '*':
      out += '[^/]*'
    elif c == '?':
      out += '[^/]'
    elif c == '[' and ']' in segment[i + 1:]:
      end = segment.index(']', i + 1)
      inner = segment[i + 1:end]
      out += '[' + ('^' + re.escape(inner[1:]) if inner.startswith('!') else re.escape(inner).replace(r'\-', '-')) + ']'
      i = end
    else:
      out += re.escape(c)
    i += 1
  return out


def glob_regex(pattern: str) -> re.Pattern:
  """A glob as `Path.glob` reads it, on relative POSIX paths: `*` and `?` stay in a name, `**` is any folders"""
  parts = [part for part in pattern.replace('\\', '/').split('/') if part not in ('', '.')]
  out = ''
  for index, part in enumerate(parts):
    last = index == len(parts) - 1
    if part == '**':
      out += '(?:[^/]+/)*' if not last else '(?:[^/]+/)*[^/]+'
    else:
      out += _segment(part) + ('' if last else '/')
  return re.compile(out + r'\Z')


def literal_prefix(pattern: str) -> str:
  """The start of a glob that has no wildcard: what the bucket is asked to list"""
  match = re.search(r'[*?\[]', pattern)
  return pattern[:match.start()] if match else pattern


class Listing:
  """The files of a database in a bucket (relative paths), globbed like a folder: `Path.glob` for what isn't downloaded"""
  def __init__(self, root: Path, files: list[str], truncated: bool = False):
    self.root = root
    self.truncated = truncated
    self.files = sorted(set(files))
    folders: set[str] = set()
    for file in self.files:
      parent = PurePosixPath(file).parent
      while str(parent) not in ('.', ''):
        folders.add(str(parent))
        parent = parent.parent
    self.entries = sorted({*self.files, *folders})

  def glob(self, pattern: str) -> list[Path]:
    regex = glob_regex(str(pattern))
    return [self.root.joinpath(*entry.split('/')) for entry in self.entries if regex.match(entry)]

  def rglob(self, base: Path, pattern: str) -> list[Path]:
    """`base.rglob(pattern)`, for `base` in the database (or the database itself)"""
    under = '/'.join(_under(base, self.root) or ())
    regex = glob_regex(f"{under}/**/{pattern}" if under else f"**/{pattern}")
    plain = glob_regex(f"{under}/{pattern}" if under else str(pattern))
    return [self.root.joinpath(*entry.split('/')) for entry in self.entries if regex.match(entry) or plain.match(entry)]


# How listings are made: by default the QA-Board server is asked. The server itself (backend/api/tuning.py lists
# batches with this package) reads the bucket: `with listing_with(lister): ...`. lister(url, prefix) -> {"files", "truncated"}
_lister: ContextVar[Callable[[str, str], dict[str, Any]] | None] = ContextVar('bucket_inputs_lister', default=None)


@contextmanager
def listing_with(lister: Callable[[str, str], dict[str, Any]]) -> Generator[None]:
  token = _lister.set(lister)
  try:
    yield
  finally:
    _lister.reset(token)


def _server() -> tuple[str, str]:
  from .api import qaboard_url
  from .config import project
  if not qaboard_url:
    raise BucketInputsError("Inputs in a bucket are listed and fetched through QA-Board, and no server is set (QABOARD_URL).")
  return qaboard_url, str(project)


def _explain(error: Exception, url: str) -> str:
  reason = getattr(error, 'reason', None)
  status = getattr(error, 'status', None)
  if reason == 'bucket_not_connected':
    return (f"{error}\nA project owner connects the bucket in the project's Admin → Storage (for \"Inputs\"), or this machine says where it "
            f"has those files: QABOARD_INPUTS_MOUNTS=\"{url}=/path/to/them\".")
  if status == 404 and reason is None:
    return f"This QA-Board server doesn't read inputs from buckets yet ({url}): upgrade it, or set QABOARD_INPUTS_MOUNTS=\"{url}=/path/to/them\"."
  return str(error)


def _ask(what: str, url: str, **params: str) -> dict[str, Any]:
  """GET /api/v1/input-buckets/<what> for a database: "files" (its listing), "input" (signed URLs of an input's files)"""
  lister = _lister.get()
  if lister is not None and what == 'files':
    return lister(url, params.get('prefix', ''))
  from .http_client import ResultsError, request_json, RETRY_DELAYS
  server, project = _server()
  try:
    return request_json(server, f"/api/v1/input-buckets/{what}", params={'project': project, 'database': url, **params}, retries=RETRY_DELAYS)
  except ResultsError as e:
    raise BucketInputsError(_explain(e, url)) from e


def connected(url: str) -> str | None:
  """The bucket connected to QA-Board for this project's inputs that reaches a URL (its URL), None when none does. Raises BucketInputsError"""
  from .http_client import ResultsError, request_json
  server, project = _server()
  try:
    answer = request_json(server, "/api/v1/input-buckets", params={'project': project})
  except ResultsError as e:
    raise BucketInputsError(_explain(e, url)) from e
  reaching = [str(b.get('url') or '') for b in answer.get('buckets') or [] if isinstance(b, dict)]
  return max((b for b in reaching if b and f"{url}/".startswith(b if b.endswith('/') else b + '/')), key=len, default=None)


def listing(database: Any, pattern: str = '') -> Listing | None:
  """
  What the server lists of a database whose files this machine downloads, for the inputs a glob may match (the
  bucket is asked for what starts like it). None for databases that are folders here (mounted, or not in a bucket).
  Raises BucketInputsError.
  """
  if not is_downloaded(database):
    return None
  url = url_of(database)
  if url is None:
    return None
  answer = _ask('files', url, prefix=literal_prefix(str(pattern or '')).replace('\\', '/'))
  files = [str(f['path']) for f in answer.get('files') or [] if isinstance(f, dict) and f.get('path')]
  if answer.get('truncated'):
    from .ui import warning
    warning(f"{url} has more files than QA-Board lists at once ({len(files):,}): some inputs are missing from the batch.",
            hint="Name a folder of the database in the batch's inputs, or mount the bucket (QABOARD_INPUTS_MOUNTS).")
  return Listing(Path(database), files, truncated=bool(answer.get('truncated')))


# ---- an input's files

def _is_current(target: Path, size: int, modified: float | None) -> bool:
  """Whether the cache's file is the bucket's: the same size, and the same time when the server says it"""
  try:
    stat = target.stat()
  except OSError:
    return False
  if not target.is_file() or stat.st_size != size:
    return False
  # downloads take the object's time (os.utime): a file replaced by one of the same size has another
  return modified is None or abs(stat.st_mtime - modified) < 1


@contextmanager
def _locked(target: Path) -> Generator[None]:
  """One download of a file at a time, among the processes of this machine (and of machines that share the cache, where the filesystem locks)"""
  try:
    import fcntl
  except ImportError:
    # Windows: who comes second downloads too (renames are atomic: nobody reads half a file)
    yield
    return
  # apart from the inputs: code that lists a folder input never finds them
  import hashlib
  lock = cache_dir() / '.locks' / f"{hashlib.sha256(os.fsencode(os.path.abspath(target))).hexdigest()[:32]}.lock"
  try:
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o666)
  except OSError:
    yield
    return
  try:
    try:
      fcntl.flock(fd, fcntl.LOCK_EX)
    except OSError:
      # e.g. NFS without locks: as on Windows
      pass
    yield
  finally:
    os.close(fd)


def _download(item: dict[str, Any], root: Path) -> int:
  from .http_client import download_from_storage, RETRY_DELAYS
  parts = [part for part in str(item['path']).split('/')]
  if not parts or any(part in ('', '.', '..') for part in parts) or '\\' in str(item['path']):
    raise BucketInputsError(f"QA-Board listed a file outside of the database: {item['path']!r}")
  target = root.joinpath(*parts)
  size = int(item.get('size') or 0)
  modified = item.get('modified') if isinstance(item.get('modified'), (int, float)) else None
  if _is_current(target, size, modified):
    return 0
  target.parent.mkdir(parents=True, exist_ok=True)
  with _locked(target):
    # another run may have downloaded it while we waited
    if _is_current(target, size, modified):
      return 0
    # next to where it goes: renaming is atomic, machines that share the cache never read half a file
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex[:8]}.part")
    try:
      with _downloading:
        download_from_storage(item['url'], temporary, retries=RETRY_DELAYS)
      if modified is not None:
        os.utime(temporary, (modified, modified))
      try:
        os.replace(temporary, target)
      except PermissionError:
        # Windows: another run has the file open. It's there: what that run downloaded, keep it when it is the same
        if not _is_current(target, size, modified):
          raise
    finally:
      try:
        temporary.unlink()
      except OSError:
        pass
  return size


def fetch(database: Any, input_path: Any, echo: Callable[[str], None] | None = None) -> Path | None:
  """
  Makes sure an input of a database in a bucket is on this machine, downloading what is missing: its file with the
  files that go with it (same name, another extension), or all of a folder input. Returns its path, None when the
  database isn't one this machine downloads (nothing to do). Raises BucketInputsError.
  """
  if not is_downloaded(database):
    return None
  database = Path(database)
  relative = PurePosixPath(*Path(input_path).parts).as_posix() if not Path(input_path).is_absolute() else '/'.join(_under(Path(input_path), database) or ())
  if not relative or relative == '.':
    raise BucketInputsError(f"Which input of {url_of(database)}? Runs take one input, not the whole database.")
  url = url_of(database) or ''
  answer = _ask('input', url, path=relative)
  files = [f for f in answer.get('files') or [] if isinstance(f, dict) and f.get('path') and f.get('url')]
  if answer.get('truncated'):
    raise BucketInputsError(f"{url}/{relative} has more files than QA-Board signs URLs for at once ({len(files):,}). Mount the bucket on "
                            f"this machine instead, and say where: QABOARD_INPUTS_MOUNTS=\"{url}=/path/to/it\".")
  from concurrent.futures import ThreadPoolExecutor
  from .http_client import ResultsError
  total = sum(int(f.get('size') or 0) for f in files)
  try:
    with ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix='qaboard-inputs') as pool:
      downloaded = sum(pool.map(lambda item: _download(item, database), files))
  except ResultsError as e:
    raise BucketInputsError(f"Could not download {url}/{relative}: {e}") from e
  except OSError as e:
    raise BucketInputsError(f"Could not save {url}/{relative} under {cache_dir()}: {e}. Choose another folder with QABOARD_INPUTS_CACHE.") from e
  if downloaded and echo is not None:
    echo(f"Fetched {url}/{relative}: {len(files)} file{'s' if len(files) != 1 else ''}, {downloaded / 1024**2:.1f} of {total / 1024**2:.1f} MB downloaded to {database}")
  logger.info("input %s/%s: %d files, %d of %d bytes downloaded", url, relative, len(files), downloaded, total)
  return database.joinpath(*relative.split('/'))


def fetch_each(inputs: Iterable[tuple[Any, Any]]) -> Generator[tuple[list[str], BucketInputsError | None]]:
  """
  fetch() of each (database, input_path), INPUTS_AT_ONCE at a time. Yields in their order, once each is done, what it
  said and why it failed (None when it didn't). Never further ahead of its reader: it may stop before the end.
  """
  from concurrent.futures import Future, ThreadPoolExecutor

  def fetch_one(database: Any, input_path: Any) -> tuple[list[str], BucketInputsError | None]:
    said: list[str] = []
    try:
      fetch(database, input_path, echo=said.append)
    except BucketInputsError as e:
      return said, e
    return said, None

  pool = ThreadPoolExecutor(max_workers=INPUTS_AT_ONCE, thread_name_prefix='qaboard-fetch')
  waiting: deque[Future[tuple[list[str], BucketInputsError | None]]] = deque()
  try:
    for database, input_path in inputs:
      waiting.append(pool.submit(fetch_one, database, input_path))
      if len(waiting) == INPUTS_AT_ONCE:
        yield waiting.popleft().result()
    while waiting:
      yield waiting.popleft().result()
  finally:
    pool.shutdown(wait=True, cancel_futures=True)
