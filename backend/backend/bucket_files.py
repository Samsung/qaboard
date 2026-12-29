"""
The files of runs that are in a project's bucket (backend/buckets.py), for what reads files by their path under /s/:
- nginx, when a file isn't in the server's storage (api/files.py `object_location`): it proxies the bucket, or for
  large downloads sends the browser there (`browser_redirect`)
- the file browser's listings (`merge_listing`)
- the server's own readers: pixel values, image and video differences... get a copy (`local_copy`), kept in a small
  cache ($QABOARD_BUCKET_CACHE_DIR, at most $QABOARD_BUCKET_CACHE_MB, files up to $QABOARD_BUCKET_CACHE_MAX_FILE_MB)

A file is in a bucket when it is under the folder of a run that says so (outputs.storage_url): nothing here trusts a
path to say which bucket, or which key.
"""
import fcntl
import hashlib
import logging
import os
import re
import threading
import uuid
from pathlib import Path
from typing import NamedTuple, Optional

from . import buckets, config, locations
from .files import folder_and_parents, normalize

logger = logging.getLogger(__name__)


class BucketFile(NamedTuple):
  bucket: buckets.Bucket
  key: str         # the object's key; for a folder, the prefix of what it contains, ending with "/"
  relative: str    # its path in the run's folder, "" for the folder itself
  project_id: str
  storage_url: str


def cache_dir() -> Path:
  return Path(os.environ.get('QABOARD_BUCKET_CACHE_DIR') or config.qaboard_data_dir / 'cache' / 'buckets')


def cache_max_bytes() -> int:
  try:
    return int(float(os.environ.get('QABOARD_BUCKET_CACHE_MB') or 2048) * 1024 * 1024)
  except ValueError:
    return 2048 * 1024 * 1024


def cache_max_file_bytes() -> int:
  """The largest file the server copies from a bucket to read it: a pixel readout never downloads 100 GB. Never above the cache"""
  try:
    limit = int(float(os.environ.get('QABOARD_BUCKET_CACHE_MAX_FILE_MB') or 1024) * 1024 * 1024)
  except ValueError:
    limit = 1024 * 1024 * 1024
  return min(limit, cache_max_bytes())


def find(path: str) -> Optional[BucketFile]:
  """Where `path` (a file or folder in the server's storage, as /s/ names it) is in a bucket, when its run keeps files in one"""
  # read for every file the storage doesn't have: no query on servers without buckets
  if not buckets.buckets():
    return None
  from . import bucket_inputs
  path = normalize(path)
  if bucket_inputs.is_virtual(path):
    # an input in a bucket the project connected for them: named by a path nothing is at (bucket_inputs.py)
    return bucket_inputs.find(path)
  from .models import Output
  folders = {*folder_and_parents(path), *folder_and_parents(os.path.realpath(path))}
  folders |= {locations.location_of(folder) for folder in folders}
  outputs = Output.query.filter(Output.output_dir_override.in_(folders), Output.storage_url.isnot(None)).all()
  if not outputs:
    return find_artifact(path, folders)
  output = max(outputs, key=lambda o: (len(str(locations.local_path(o.output_dir_override))), o.id))
  folder = normalize(str(locations.local_path(output.output_dir_override)))
  relative = '' if path == folder else os.path.relpath(path if path.startswith(f"{folder}/") else os.path.realpath(path), folder)
  if relative.startswith('..'):
    return None
  project_id = output.batch.ci_commit.project_id
  bucket = buckets.of_url(output.storage_url, project_id)
  if bucket is None:
    return None
  return BucketFile(bucket, buckets.key_of(output.storage_url, relative), relative, project_id, output.storage_url)


def find_artifact(path: str, folders: set) -> Optional[BucketFile]:
  """
  The same for a commit's artifacts in a bucket (ci_commits.storage_url, api/commit_artifacts.py): their folder on
  the server is the one `qa save-artifacts` sent the others to. For clients that download from /s/ (older `qa`).
  """
  from .models import CiCommit
  from .artifacts import UPLOADED_ARTIFACTS
  commits = CiCommit.query.filter(CiCommit.storage_url.isnot(None), CiCommit.data[UPLOADED_ARTIFACTS].astext.in_(folders)).all()
  for ci_commit in sorted(commits, key=lambda c: c.id):
    folder = ci_commit.uploaded_artifacts_dir
    if folder is None:
      continue
    folder = normalize(str(folder))
    relative = '' if path == folder else os.path.relpath(path, folder)
    if relative.startswith('..'):
      continue
    bucket = buckets.of_url(ci_commit.storage_url, ci_commit.project_id)
    if bucket is None:
      return None
    return BucketFile(bucket, buckets.key_of(ci_commit.storage_url, relative), relative, ci_commit.project_id, ci_commit.storage_url)
  return None


# What browsers show without running anything, opened in a tab: those that come straight from the bucket are shown
# there ("inline"), the others are downloaded ("attachment")
INLINE_TYPES = re.compile(r'image/(png|jpeg|gif|webp|avif|bmp)|video/[\w.+-]+|audio/[\w.+-]+')
# What a browser's request is for (Sec-Fetch-Dest) when it may be sent to the bucket: a page in a tab, or a download
# ("empty": some browsers' downloads). Never frames: the HTML sandbox and our CSP are for them
NAVIGATIONS = ('document', 'empty', '')


def redirect_min_bytes() -> int:
  """From which size files go straight from buckets to browsers (storage.bucket_redirect_min_mb), 0 when never"""
  from .settings import setting
  try:
    return max(0, int(setting('storage.bucket_redirect_min_mb') or 0)) * 1024 * 1024
  except (TypeError, ValueError):
    return 0


def browser_redirect(found: BucketFile, *, method: str, download: bool, fetch_mode: str, fetch_dest: str) -> Optional[str]:
  """
  Whether the client gets this file straight from the bucket, with a redirect to a URL signed for it, instead of
  through nginx: the Content-Disposition to sign it with (`attachment`, `inline`), or None to proxy it as always.
  Only what loses nothing by leaving our origin (docs/design/bring-your-own-bucket.md §2):
  - buckets whose owners turned it on (`redirect_downloads`: users' browsers must reach the storage), files from
    storage.bucket_redirect_min_mb (one HEAD to the bucket says the size, asked last)
  - a GET that is a navigation (Sec-Fetch-Mode): a link opened in a tab or downloaded. Never what pages fetch: the
    viewers read files with fetch() and draw them in canvases (crossOrigin), which a bucket without CORS would refuse
  - from clients that don't say (no Sec-Fetch-Mode: curl, scripts, `qa`), only with ?download: they may send their
    token in headers that a redirect keeps, or not follow redirects
  - never what can run scripts (HTML, SVG, XML: buckets.is_active_type), sandboxed on our origin
  """
  if method != 'GET' or not found.bucket.redirects_downloads or not found.relative:
    return None
  min_bytes = redirect_min_bytes()
  if min_bytes <= 0:
    return None
  content_type = buckets.content_type_of(found.key)
  if buckets.is_active_type(content_type):
    return None
  if fetch_mode:
    if fetch_mode.lower() != 'navigate' or (fetch_dest or '').lower() not in NAVIGATIONS:
      return None
  elif not download:
    return None
  try:
    size = buckets.head(found.bucket, found.key).get('ContentLength')
  except buckets.BucketError:
    # missing, or the bucket fails: proxied, which says so like for other files
    return None
  if not isinstance(size, int) or size < min_bytes:
    return None
  return 'attachment' if download or not INLINE_TYPES.fullmatch(content_type) else 'inline'


def merge_listing(path: str, listing: Optional[dict], max_entries: int) -> Optional[dict]:
  """
  A folder's listing (files.list_directory, or None when the server's storage has no such folder) with what the
  run's bucket has there. None when neither has it. Entries from the bucket say so: "storage": "bucket".
  """
  found = find(path)
  if found is None:
    return listing
  prefix = found.key if found.key.endswith('/') else f"{found.key}/"
  entries = {entry["name"]: entry for entry in (listing or {}).get("entries", [])}
  truncated = bool((listing or {}).get("truncated"))
  try:
    for item in buckets.list_objects(found.bucket, prefix, delimiter='/', limit=max_entries):
      if len(entries) >= max_entries:
        truncated = True
        break
      if 'prefix' in item:
        name = item['prefix'][len(prefix):].rstrip('/')
        if name and name not in entries and not name.startswith('.qaboard-'):
          entries[name] = {"name": name, "type": "directory", "storage": "bucket"}
        continue
      name = item['key'][len(prefix):]
      if name and name not in entries:
        entries[name] = {"name": name, "type": "file", "size": item['size'], "storage": "bucket",
                         **({"mtime": int(item['modified'].timestamp())} if item.get('modified') else {})}
  except Exception as e:
    logger.warning("Could not list %s in %s: %s", prefix, found.bucket.url, buckets.describe(e))
    if listing is None:
      return None
    return {**listing, "bucket_error": f"The project's bucket ({found.bucket.url}) couldn't be listed: its files aren't shown."}
  if listing is None and not entries:
    return None
  return {"path": path, "entries": list(entries.values()), "truncated": truncated, "bucket": found.bucket.url}


def run_manifest(output, config: Optional[dict] = None) -> dict:
  """
  A manifest of what a run that keeps files in its bucket has now: its folder's files (without hashes) and the
  bucket's ({"st_size"}), like qaboard.manifests.outputs_manifest lists them. Nothing is saved. When the bucket doesn't
  answer, the folder's only
  """
  from qaboard.manifests import outputs_manifest
  folder = Path(output.output_dir)
  manifest = outputs_manifest(folder, config=config, compute_hashes=False) if folder.is_dir() else {}
  bucket = buckets.of_url(output.storage_url, output.batch.ci_commit.project_id)
  if bucket is None:
    return manifest
  prefix = buckets.key_of(output.storage_url)
  try:
    for item in buckets.list_objects(bucket, prefix):
      relative = item['key'][len(prefix):]
      name = relative.rsplit('/', 1)[-1]
      # what outputs_manifest leaves out: logs with timestamps, what qa saves about the run (.qaboard/)
      if not relative or relative in manifest or name in ('log.txt', 'latest_attempt.txt') or relative.split('/')[0] == '.qaboard':
        continue
      manifest[relative] = {"st_size": item['size']}
  except Exception as e:
    logger.warning("Could not list %s in %s: %s", prefix, bucket.url, buckets.describe(e))
  return manifest


_cache_lock = threading.Lock()


def local_copy(path: str) -> Optional[Path]:
  """
  A copy on the server of a file that is in a run's bucket, to read it as a file: None when `path` isn't in one.
  Raises buckets.BucketError when the bucket doesn't give it. Copies are named by the object's ETag: a run that
  started again never reads its previous attempt's file. Files above `cache_max_file_bytes()` are refused (413);
  one download of a file at a time, the others wait for it.
  """
  found = find(path)
  if found is None or not found.relative:
    return None
  try:
    head = buckets.client(found.bucket).head_object(Bucket=found.bucket.name, Key=found.key)
  except buckets.BucketError:
    raise
  except Exception as e:
    missing = buckets.error_code(e) in ('404', 'NoSuchKey', 'NotFound')
    raise buckets.BucketError(f"{path} isn't in the project's bucket (anymore)." if missing else f"The project's bucket didn't give the file: {buckets.describe(e)}",
                              'not_found' if missing else 'bucket_refused', 404 if missing else 502)
  size = int(head.get('ContentLength') or 0)
  limit = cache_max_file_bytes()
  if size > limit:
    raise buckets.BucketError(f"{path} is too big to be read by the server: {buckets.human_size(size)}, it reads files of buckets up to "
                              f"{buckets.human_size(limit)} ($QABOARD_BUCKET_CACHE_MAX_FILE_MB). Download it instead.", 'too_large', 413)
  name = hashlib.sha256(f"{found.bucket.url}\0{found.key}\0{head.get('ETag')}\0{head.get('ContentLength')}".encode()).hexdigest()
  # readers look at the extension
  target = cache_dir() / name[:2] / f"{name}{Path(found.key).suffix[:16]}"
  if _touch(target):
    return target
  target.parent.mkdir(parents=True, exist_ok=True)
  # one download per file, whatever the process: the others wait, then find it. Who holds it removes it, whether it
  # downloaded or found the copy (a reader that looked just before a download ended opens it again, it was left in
  # the cache). Names start with ".": the eviction leaves it and the temporary files. Who opened it before it was
  # removed waits on it all the same
  lock = target.with_name(f".{target.name}.lock")
  fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
  try:
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
      if _touch(target):
        return target
      # room first: the cache never holds more than its size plus the downloads in progress
      evict(reserve=size)
      temporary = target.with_name(f".{uuid.uuid4().hex}.tmp")
      try:
        buckets.download_file(found.bucket, found.key, temporary)
        os.replace(temporary, target)
      finally:
        try:
          os.unlink(temporary)
        except OSError:
          pass
    finally:
      try:
        os.unlink(lock)
      except OSError:
        pass
  finally:
    os.close(fd)
  evict(keep=target)
  return target


def _touch(target: Path) -> bool:
  """Whether a copy is in the cache, marked as read now (the eviction removes the copies read the longest ago)"""
  if not target.is_file():
    return False
  try:
    os.utime(target)
  except OSError:
    pass
  return True


def evict(keep: Optional[Path] = None, reserve: int = 0) -> int:
  """
  Removes the copies read the longest ago until the cache is under its size, with room for `reserve` bytes more
  (a download to come). Not the locks and temporary files of downloads (names starting with "."). Returns how many
  """
  if not _cache_lock.acquire(blocking=False):
    return 0
  try:
    files = []
    for folder, _, names in os.walk(cache_dir()):
      for name in names:
        if name.startswith('.'):
          continue
        file = Path(folder) / name
        try:
          st = file.stat()
        except OSError:
          continue
        files.append((st.st_mtime, st.st_size, file))
    total = sum(size for _, size, _ in files)
    removed = 0
    for _, size, file in sorted(files, key=lambda f: f[0]):
      if total + reserve <= cache_max_bytes():
        break
      if file == keep:
        continue
      try:
        file.unlink()
        total -= size
        removed += 1
      except OSError:
        pass
    return removed
  finally:
    _cache_lock.release()
