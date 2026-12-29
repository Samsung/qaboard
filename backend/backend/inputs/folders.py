"""
What the server shows of folder inputs (`use_parent_folder`: a sequence, several cameras, a slice of a test set): their
kind, how many frames or cameras, the picture that shows them, and the few frames their tile goes through.

The rule, from the names of the files and a look at a few pictures, is qaboard/input_folders.py's: the same for folders
(Disk), for prefixes of buckets (Bucket), and for the previews runs send. Here is what the server adds:
- **What we found is kept** (`shown`), next to the thumbnails (thumbnails.DiskCache): a folder is listed again when it
  changed (its modification time, or that of a folder in it that we listed), those of buckets every BUCKET_TTL_S. In
  between, a tile costs a few stats. The pictures looked at are the grid's thumbnails of these files, made once.
- **Only files of the folder's own listing are ever served**, named by their place in it (`?frame=3`), never by a path
  a client sends. Each is checked where it's served (api/inputs.py), like any file: a link in the folder may lead
  anywhere. `is_readable` is asked here too, before we list or decode what links lead to.
"""
import hashlib
import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Dict, List, Optional

from qaboard import input_folders as rules
from qaboard.input_folders import Folder, Listing

from .. import buckets, thumbnails

logger = logging.getLogger(__name__)

# a new version of the rules: what older ones found isn't read anymore
# 2: the frames of the site's own formats (qaboard/images.py)
RULES = 2
# the grid's, and the size of the pictures looked at
SIZE = thumbnails.CACHED_MAX_SIZE
# folders of a bucket have no modification time
BUCKET_TTL_S = 3600
# a request to the bucket per 1,000 names: fewer than on a disk
BUCKET_ENTRIES = 5_000
# without any picture that a decoder reads, look again: a decoder may have been installed, a file fixed
NOTHING_TTL_S = 24 * 3600
# believed without looking at the folders in it: the requests of a page come together
RECENT_S = 60
RECENT_MAX = 2_000


@dataclass
class Shown:
  folder: Folder
  # the picture that shows it, by its path from the folder
  cover: Optional[str] = None

  def info(self) -> dict:
    """What the web app says of the folder. `frames`: the names of the pictures `?frame=` gives, in order"""
    folder = self.folder
    return {
      "kind": folder.kind, "count": folder.count,
      **({"truncated": True} if folder.truncated else {}),
      **({"each": folder.each} if folder.each else {}),
      **({"format": folder.format} if folder.format else {}),
      # nothing to go through without a decoder
      "frames": [name[-40:] for _, name in folder.frames] if self.cover and len(folder.frames) > 1 else [],
    }

  def pictures(self, frame: Optional[int] = None) -> List[str]:
    """The files to show, from the folder: a frame, else its cover or several pictures side by side. [] without any"""
    if frame is not None:
      return [self.folder.frames[frame][0]] if self.cover and 0 <= frame < len(self.folder.frames) else []
    if self.cover is None:
      return []
    return self.folder.mosaic() or [self.cover]


class Disk:
  """A folder the server reads. `background`: thumbnails.warm's, out of the requests' decode slots"""
  def __init__(self, root: str, background: bool = False):
    self.root = str(root)
    self.background = background

  def path(self, name: str) -> str:
    return os.path.join(self.root, name) if name else self.root

  def allowed(self, path: str) -> bool:
    from ..files import is_readable
    return is_readable(path)

  def listing(self, name: str, limit: int) -> Optional[Listing]:
    return rules.list_folder(self.root, self.allowed)(name, limit)

  def version(self, name: str) -> Optional[int]:
    try:
      return os.stat(self.path(name)).st_mtime_ns
    except OSError:
      return None

  def thumbnail(self, name: str, size: int) -> Optional[bytes]:
    path, version = self.path(name), self.version(name)
    if version is None or not self.allowed(path):
      return None
    if self.background:
      return thumbnails.make_in_background(path, size)
    return thumbnails.thumbnail_of(path, version, size)

  def size(self, name: str) -> Optional[int]:
    try:
      return os.stat(self.path(name)).st_size
    except OSError:
      return None

  def is_big(self, name: str) -> bool:
    return thumbnails.is_big(self.path(name))

  def is_current(self, kept: dict) -> bool:
    return all(self.version(name) == version for name, version in kept['folders'].items())


class Bucket(Disk):
  """A folder input in a bucket, by its virtual path (bucket_inputs.py). Its pictures are copied to look at them"""
  def __init__(self, root: str):
    super().__init__(root)
    self.sizes: Dict[str, int] = {}  # of the files listed: the bucket says

  def listing(self, name: str, limit: int) -> Optional[Listing]:
    from .. import bucket_inputs
    found = bucket_inputs.find(self.path(name))
    if found is None:
      return None
    prefix = f"{found.key}/"
    files, folders, limit = [], [], min(limit, BUCKET_ENTRIES)
    try:
      for item in buckets.list_objects(found.bucket, prefix, delimiter='/', limit=limit + 1):
        entry = (item.get('key') or item['prefix'])[len(prefix):].rstrip('/')
        if not entry or entry.startswith('.') or (item.get('key') or '').endswith('/'):
          continue
        if len(files) + len(folders) >= limit:
          return Listing(files, folders, True)
        (files if 'key' in item else folders).append(entry)
        if 'key' in item:
          self.sizes[f"{name}/{entry}" if name else entry] = item['size']
    except buckets.BucketError:
      raise
    except Exception as e:
      raise buckets.BucketError(f"The bucket of inputs ({found.bucket.url}) couldn't be listed: {buckets.describe(e)}", 'bucket_refused', 502)
    return Listing(files, folders)

  def version(self, name: str) -> Optional[int]:
    """Of a file: from its ETag"""
    from .. import bucket_inputs
    if not name:
      return 0
    info = bucket_inputs.stat(self.path(name))
    return bucket_version(info) if info is not None and not info['is_folder'] else None

  def thumbnail(self, name: str, size: int) -> Optional[bytes]:
    from .. import bucket_files
    path, version = self.path(name), self.version(name)
    if version is None:
      return None
    return thumbnails.thumbnail_of_copy(path, version, size, lambda: bucket_files.local_copy(path))

  def size(self, name: str) -> Optional[int]:
    return self.sizes.get(name)

  def is_big(self, name: str) -> bool:
    return False

  def is_current(self, kept: dict) -> bool:
    return time.time() - kept['at'] < BUCKET_TTL_S


def bucket_version(info: dict) -> int:
  return int(hashlib.sha1(f"{info.get('etag')}:{info.get('size')}".encode()).hexdigest()[:15], 16)


def source_of(path) -> Disk:
  from .. import bucket_inputs
  return Bucket(str(path)) if bucket_inputs.is_virtual(str(path)) else Disk(str(path))


_recent: Dict[tuple, tuple] = {}
_recent_lock = threading.Lock()


def reset_caches():
  """Forgets what this process keeps (tests)"""
  with _recent_lock:
    _recent.clear()


def shown(source: Disk) -> Shown:
  """
  What the folder is and shows, kept until it changes. Raises thumbnails.Busy (too many decodes now: ask again, what was
  decoded is kept), thumbnails.DecodeFailed or buckets.BucketError when that's why there is no picture.
  """
  version = source.version('')
  key = (source.root, version)
  recent = _recent.get(key)
  if recent is not None and time.monotonic() - recent[0] < RECENT_S:
    return recent[1]
  found = _kept(source, version)
  if found is None:
    found = _look(source, version)
  with _recent_lock:
    if len(_recent) >= RECENT_MAX:
      _recent.clear()
    _recent[key] = (time.monotonic(), found)
  return found


def _file(cache, source: Disk, version: Optional[int]):
  # the decoders installed are in the key: a new one may read what none did
  return cache.key(f"folder|{RULES}|{source.root}", version or 0, 0)


def _kept(source: Disk, version: Optional[int]) -> Optional[Shown]:
  cache = thumbnails.disk_cache()
  if cache is None:
    return None
  hit, data = cache.get(_file(cache, source, version))
  if not hit or not isinstance(data, bytes):
    return None
  try:
    kept = json.loads(data)
    if kept['cover'] is None and time.time() - kept['at'] > NOTHING_TTL_S:
      return None
    return Shown(Folder.from_dict(kept['folder']), kept['cover']) if source.is_current(kept) else None
  except buckets.BucketError:
    raise
  except Exception as e:
    logger.warning("could not read what is kept of the folder %s: %s", source.root, e)
    return None


def _look(source: Disk, version: Optional[int]) -> Shown:
  from PIL import Image
  import io
  listed: Dict[str, Optional[int]] = {}
  problems: "List[thumbnails.DecodeFailed | buckets.BucketError]" = []

  def listing(name: str, limit: int) -> Optional[Listing]:
    # before listing: files added meanwhile are seen the next time
    if name and not isinstance(source, Bucket):
      listed[name] = source.version(name)
    return source.listing(name, limit)

  def read(name: str):
    try:
      data = source.thumbnail(name, SIZE)
    except (thumbnails.DecodeFailed, buckets.BucketError) as e:
      problems.append(e)
      return None
    return Image.open(io.BytesIO(data)) if data else None

  folder, cover = rules.choose(rules.describe(listing), read, compare=lambda name: not source.is_big(name))
  if cover is None and problems:
    # not kept: the server's state, or the file's, may change soon (thumbnails.DiskCache.FAILED_TTL_S)
    raise WithoutPicture(Shown(folder), problems[0])
  found = Shown(folder, cover)
  cache = thumbnails.disk_cache()
  if cache is not None:
    kept = {"folder": folder.to_dict(), "cover": cover, "folders": listed, "at": time.time()}
    cache.put(_file(cache, source, version), json.dumps(kept).encode())
  return found


class WithoutPicture(Exception):
  """The folder is `shown`, and `why` (DecodeFailed, BucketError) there is no picture of it"""
  def __init__(self, shown: Shown, why: "thumbnails.DecodeFailed | buckets.BucketError"):
    super().__init__(str(why))
    self.shown = shown
    self.why = why


def cover_of(source: Disk) -> Optional[str]:
  """The path of the picture that shows the folder, for smart search: one picture, never several side by side"""
  try:
    cover = shown(source).cover
  except WithoutPicture as e:
    raise e.why
  return source.path(cover) if cover else None


def first_file(source: Disk) -> Optional[str]:
  """
  The path of the folder's first picture, by name: when a sequence starts, for the dates of inputs (jobs/input_dates.py).
  From the names only, no picture is read. Folders that are links are followed without asking `is_readable`, which reads the
  database (jobs call this from threads): the caller checks the file.
  """
  first = rules.describe(source.listing if isinstance(source, Bucket) else rules.list_folder(source.root)).first
  return source.path(first) if first else None


def mosaic(source: Disk, names: List[str], versions: List[int], size: int) -> Optional[bytes]:
  """
  A JPEG of several pictures of the folder side by side, 4:3 like the grid's tiles, kept like thumbnails. Twice as large
  as one picture's (1024 at most): each stays as sharp. None when no decoder reads them.
  """
  import io
  from PIL import Image
  cache = thumbnails.disk_cache()
  file = None
  if cache is not None:
    videos = [thumbnails.VIDEO_THUMBNAILS_VERSION] if any(map(thumbnails.is_video, names)) else []
    version = int(hashlib.sha1(json.dumps([names, versions, *videos]).encode()).hexdigest()[:15], 16)
    file = cache.key(f"mosaic|{RULES}|{source.root}", version, size)
    hit, data = cache.get(file)
    if hit and isinstance(data, bytes):
      return data
  width = min(1024, 2 * size)
  images = []
  for name in names:
    try:
      data = source.thumbnail(name, width // 2)
    except (thumbnails.DecodeFailed, buckets.BucketError):
      continue
    if data:
      images.append(Image.open(io.BytesIO(data)))
  if not images:
    return None
  out = io.BytesIO()
  rules.mosaic(images, width, width * 3 // 4, gap=max(2, width // 170)).save(out, format='JPEG', quality=thumbnails.JPEG_QUALITY, optimize=True)
  if cache is not None and file is not None and len(images) == len(names):
    cache.put(file, out.getvalue())
  return out.getvalue()


def warm(path: str):
  """Looks at a folder and makes its thumbnail before anyone asks (thumbnails.warm: a thread of its own)"""
  from backend.database import db_session
  try:
    source = Disk(path, background=True)
    found = shown(source)
    names = found.pictures()
    if len(names) > 1:
      mosaic(source, names, [source.version(name) or 0 for name in names], SIZE)
  except WithoutPicture:
    pass
  finally:
    db_session.remove()


# `files`: how many are stat'ed for their size, each a request on a network share
SIZED_FILES = 200


def files(source: Disk, limit: int) -> tuple:
  """
  ([(path from the folder, size or None)], truncated): a folder input's files, for the viewer: those right in it, then those of
  its folders, in the order people count (2 before 10). With more than `limit`, each folder gives as many, its images
  evenly spaced: the viewer goes through the whole recording, by larger steps, and each camera has its frames.
  Sizes are for the files read as text: nobody needs those of images and videos.
  """
  media = rules.PICTURES | rules.VIDEO_FILES | rules.RAW
  folders: List[List[str]] = []
  left, truncated = rules.MAX_FOLDERS, False

  def walk(folder: str, depth: int):
    nonlocal left, truncated
    if left <= 0 or depth < 0:
      truncated = True
      return
    left -= 1
    here = source.listing(folder, rules.MAX_ENTRIES)
    if here is None:
      return
    truncated = truncated or here.truncated
    inside = f"{folder}/" if folder else ''
    names = [inside + name for name in sorted(here.files, key=rules.natural_key)]
    if names:
      folders.append(names)
    for name in sorted(here.folders, key=rules.natural_key):
      walk(inside + name, depth - 1)

  walk('', rules.MAX_DEPTH)
  if sum(map(len, folders)) > limit:
    truncated = True
    # small folders are listed whole, the others share what is left
    share, waiting = limit, sorted(map(len, folders))
    while waiting and waiting[0] * len(waiting) <= share:
      share -= waiting.pop(0)
    folders = [_some(names, max(1, share // max(1, len(waiting))), media) if len(names) > share // max(1, len(waiting)) else names for names in folders]
  out, sized = [], 0
  for name in [name for names in folders for name in names][:limit]:
    size = None
    if sized < SIZED_FILES and rules.extension(name) not in media:
      sized += 1
      size = source.size(name)
      if size is None:
        continue  # a broken link
    out.append((name, size))
  return out, truncated


def _some(names: List[str], limit: int, media: set) -> List[str]:
  """At most `limit` of a folder's files: its metadata and logs, a tenth of the list at most, and images evenly spaced"""
  others = [name for name in names if rules.extension(name) not in media]
  others = others[:limit if len(others) == len(names) else limit // 10]
  kept = {*others, *rules.spread([name for name in names if rules.extension(name) in media], limit - len(others))}
  return [name for name in names if name in kept]
