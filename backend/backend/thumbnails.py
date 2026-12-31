"""
Thumbnails of inputs, for the Inputs tab and collections (docs/design/inputs-and-collections.md).

Decoders are tried in order, the first that returns an image wins:
1. the site's, from installed packages: the readers of its image formats (the group "qaboard.images": qaboard/images.py,
   the ones that give the image viewer its pixel values), and decoders that draw files that aren't images (the group
   "qaboard.thumbnails": qaboard/thumbnails.py). Runs use the same ones for the previews they send (qaboard/input_previews.py);
2. Pillow, for the image formats it opens;
3. the first frame of videos, or a later one when it's black, with PyAV.

Thumbnails are JPEGs, made once: they're kept on the server's own volume (DiskCache: QABOARD_THUMBNAILS_DIR, by
default $QABOARD_DATA_DIR/thumbnails), keyed by (path, mtime, size, the decoders installed), every size. A hit is a
file read: no decode, no Redis. Files no decoder reads are kept too (empty files, for a day), so they're answered
quickly. The folder is capped (QABOARD_THUMBNAILS_MAX_GB, 10 by default): the least recently used go first. Never
next to the inputs (they're read-only and belong to others), nor on users' quotas.
Without a writable folder, the grid's sizes (up to CACHED_MAX_SIZE) are cached for a day in the hybrid cache (per
thread, then Redis: bound it with `maxmemory` and `maxmemory-policy allkeys-lru`), and the viewer's aren't.
At most QABOARD_THUMBNAIL_DECODES thumbnails are made at a time by all the server's processes (decode_slots.py; Busy after
DECODE_WAIT_S seconds: the API answers 503), plus one per process in the background for inputs just added (warm()). Big files (BIG_FILE_BYTES: a 200 MP raw is 400 MB, and
~1-2 GB once decoded) are made one at a time per process: four at once ran the server out of memory.

"No decoder reads this file" (every decoder returned None, or Pillow didn't recognize it) and "a decoder failed on it"
(it raised: out of memory, a corrupt or truncated file, a bug in a site decoder) are two answers: DecodeFailed for the
second. A failure is tried again once, alone (no other decode in the process), then remembered for FAILED_TTL_S
only: it is often the server's state, not the file's, and must not read as "this format has no preview" for a day.
Callers check that the user can read the file (api/inputs.py, with api/files.readable_file).

The size of the input's image (its full size, as shown: EXIF orientation applied) is recorded when a decoder makes a
thumbnail (`on_size`): Pillow reads it from the header before draft() downscales, videos give their frame size as browsers
show it (video_shown: rotated, square pixels), site
decoders say it with `image.info['qaboard_size'] = (width, height)` (the image they return may be smaller: we don't
guess it from that). image_size() reads it from the header alone, for inputs decoded before sizes were recorded.
Annotations are in these pixels (docs/design/annotations.md); api/inputs.py stores them on the input.
"""
import io
import os
import time
import struct
import hashlib
import logging
import threading
from pathlib import Path
from functools import lru_cache
from typing import Any, Callable, List, Optional, Tuple

from qaboard.thumbnails import to_8bit_rgb, site_decoders, _stretch, from_pixels  # noqa: F401 (site decoders may import them from here)

from . import decode_slots
from .decode_slots import Busy
from .hybrid_cache import hybrid_cache
from .images import allow_big_images, MAX_PIXELS

logger = logging.getLogger(__name__)

JPEG_QUALITY = 85
VIDEO_EXTENSIONS = {'.mp4', '.mov', '.avi', '.mkv', '.webm', '.m4v', '.mpg', '.mpeg', '.wmv', '.flv', '.ts', '.mts', '.m2ts', '.3gp', '.ogv'}



# Decoding big images takes memory and CPU (a 100 MP raw: ~1 GB, seconds): a few decodes at a time (the 'thumbnail'
# slots of decode_slots.py; cache hits need none). The others wait that long for their turn, then give up (Busy).
DECODE_WAIT_S = 5.0
# Files at least this big are decoded one at a time per process (`alone`), and failures are tried again there
BIG_FILE_BYTES = int(float(os.environ.get('QABOARD_THUMBNAIL_BIG_FILE_MB', '64')) * 1024 ** 2)
alone = threading.Lock()


class DecodeFailed(Exception):
  """A decoder that reads the file failed on it (it raised), and none made the thumbnail: `decoder`, `error`"""
  def __init__(self, decoder: str, error: str):
    super().__init__(f"{decoder}: {error}")
    self.decoder = decoder
    self.error = error


def describe_error(e: BaseException) -> str:
  """A short message for users and logs: the exception's type, and its message, at most 300 characters"""
  if isinstance(e, MemoryError):
    return "out of memory"
  message = str(e).strip().splitlines()[0] if str(e).strip() else ''
  text = f"{type(e).__name__}: {message}" if message else type(e).__name__
  return text[:300]


def extension(path: str) -> str:
  name = path.rsplit('/', 1)[-1]
  return ('.' + name.rsplit('.', 1)[-1].lower()) if '.' in name else ''


# Part of the disk cache's keys and of the thumbnails' ETags (api/inputs.py): changed when thumbnails of the same file
# change. 2: EXIF orientation applied (with_pillow), so that thumbnails made before don't mix with rotated ones.
THUMBNAILS_VERSION = 2
# ...of videos only, not to make all the images' again. 3: their rotation and aspect ratio applied (video_shown)
VIDEO_THUMBNAILS_VERSION = 3


def is_video(path: str) -> bool:
  return extension(path) in VIDEO_EXTENSIONS


def version_of(*paths: str) -> int:
  """The version of the thumbnails of a file, or of a folder's files"""
  return VIDEO_THUMBNAILS_VERSION if any(map(is_video, paths)) else THUMBNAILS_VERSION


# The key of PIL images' `info` where decoders give the input's full size, (width, height), as shown
SIZE_INFO = 'qaboard_size'
# EXIF orientations that swap width and height (transposed, rotated by 90 or 270 degrees)
SWAPPED_ORIENTATIONS = {5, 6, 7, 8}


def oriented_size(image) -> Tuple[int, int]:
  """The size of a PIL image just opened (before draft()), as shown: EXIF orientation applied"""
  width, height = image.size
  try:
    orientation = image.getexif().get(0x0112)
  except Exception:
    orientation = None
  return (height, width) if orientation in SWAPPED_ORIENTATIONS else (width, height)


def full_size_of(image) -> Optional[Tuple[int, int]]:
  """The input's full size a decoder said (SIZE_INFO), if it's two positive integers"""
  size = getattr(image, 'info', {}).get(SIZE_INFO) if image is not None else None
  if size is None:
    return None
  try:
    width, height = (int(v) for v in size)
  except (TypeError, ValueError):
    return None
  return (width, height) if width > 0 and height > 0 else None


def with_pillow(path: str, size: int):
  if is_video(path):
    return None
  from PIL import Image, ImageOps
  allow_big_images()
  image = Image.open(path)
  full = oriented_size(image)
  # JPEGs decode at 1/2, 1/4 or 1/8 of their size, much faster
  image.draft('RGB', (size, size))
  image.load()
  # as browsers show it: annotations are in the image's pixels as shown
  image = ImageOps.exif_transpose(image) or image
  image.info[SIZE_INFO] = full
  return image


# Files can say any shape of pixels: over this, or over MAX_PIXELS once applied, it's a mistake (or an attack), not a video
MAX_PIXEL_RATIO = 10


def video_shown(stream) -> Optional[Tuple[int, int, int]]:
  """
  (width, height, rotation) of a video's frames as browsers show them (`videoWidth`, `videoHeight`), from its header: annotations
  are in these pixels. Pixels that aren't square make a frame wider or higher, never smaller, then it's turned by
  `rotation` degrees counterclockwise, 0, 90, 180 or 270: phones film sideways, and write how to turn it.
  """
  width, height = stream.codec_context.width, stream.codec_context.height
  if not width or not height:
    return None
  ratio = stream.sample_aspect_ratio
  if ratio and ratio <= MAX_PIXEL_RATIO and ratio * MAX_PIXEL_RATIO >= 1:
    square = (round(width * ratio), height) if ratio > 1 else (width, round(height / ratio))
    if square[0] * square[1] <= MAX_PIXELS:
      width, height = square
  # a 3x3 matrix of 32-bit integers, [a b _ c d _ _ _ _]: a turn has either a and d, or b and c
  matrix = (getattr(stream.codec_context, 'coded_side_data', None) or {}).get('display_matrix')
  a, b = struct.unpack('=2i', matrix[:8]) if matrix else (1, 0)
  rotation = {(1, 0): 0, (0, -1): 90, (-1, 0): 180, (0, 1): 270}.get(((a > 0) - (a < 0), (b > 0) - (b < 0)), 0)
  return (height, width, rotation) if rotation in (90, 270) else (width, height, rotation)


def with_av(path: str, size: int):
  if not is_video(path):
    return None
  try:
    import av  # noqa: F401
  except ImportError:
    return None  # not installed: no decoder reads videos
  from .ffmpeg import open_media
  from qaboard.input_folders import interest
  with open_media(path) as container:
    shown = video_shown(container.streams.video[0]) if container.streams.video else None
    def image_of(frame):
      image = frame.to_image()
      if shown is None:
        return image
      width, height, rotation = shown
      as_saved = (height, width) if rotation in (90, 270) else (width, height)
      if image.size != as_saved:
        # straight to the thumbnail's size: with square pixels, the full size can be 10 times the decoded frame
        scale = min(1, size / max(as_saved))
        image = image.resize((max(1, round(as_saved[0] * scale)), max(1, round(as_saved[1] * scale))))
      if rotation:
        image = image.rotate(rotation, expand=True)
      image.info[SIZE_INFO] = (width, height)
      return image
    first = next((image_of(frame) for frame in container.decode(video=0)), None)
    if first is None or not container.duration:
      return first
    if interest(first)[0]:
      return first
    # recordings often start on black: a frame from the first quarter then, if there's more to see
    try:
      container.seek(container.duration // 4)
      later = next((image_of(frame) for frame in container.decode(video=0)), None)
    except Exception:  # a truncated file, a format without an index
      return first
    return later if later is not None and interest(later)[0] else first


def image_size(path: str) -> Optional[Tuple[int, int]]:
  """
  The size of the input's image as shown, read from its header (no decode): Pillow's formats, videos' first stream.
  None when neither reads it (e.g. raw formats only a site decoder reads: their size comes with their thumbnail).
  """
  try:
    if is_video(path):
      from .ffmpeg import open_media
      with open_media(path) as container:
        shown = video_shown(container.streams.video[0])
        return shown[:2] if shown else None
    from PIL import Image
    allow_big_images()
    with Image.open(path) as image:
      return oriented_size(image)
  except Exception:
    return None


# Where PNGs written with their EXIF after the pixels have it: near the end
PNG_TAIL_BYTES = 256 * 1024


@lru_cache(maxsize=4096)
def _is_upright(path: str, mtime_ns: int) -> bool:
  from PIL import Image
  allow_big_images()
  try:
    with Image.open(path) as image:
      # CMYK: the image server doesn't convert their colors like browsers do
      if image.mode == 'CMYK':
        return False
      # Not image.getexif(): for PNGs without EXIF in their header it decodes the whole file, to look after the pixels
      if Image.Image.getexif(image).get(0x0112, 1) != 1:
        return False
      if image.format != 'PNG':
        return True
    with open(path, 'rb') as file:
      file.seek(max(0, os.stat(path).st_size - PNG_TAIL_BYTES))
      return b'eXIf' not in file.read()
  except Exception:
    return False


def is_upright(path: str) -> bool:
  """
  Whether the image's pixels are stored as browsers show them: no EXIF orientation. Read from its header, without
  decoding it. The image server's tiles are only right for those: Cantaloupe 5.0.8 ignores the mirrored orientations
  (2, 4, 5, 7) and those of PNGs, and refuses the tiles outside the unrotated image when it's on its side (6, 8).
  """
  try:
    return _is_upright(path, os.stat(path).st_mtime_ns)
  except OSError:
    return False


TIFF_EXTENSIONS = {'.tif', '.tiff'}
# What Cantaloupe 5.0.8 shows right, tried on each. It answers 200 for the others, with something else: nothing for zstd and
# LZMA, noise for 32-bit integers, wrong colors for CMYK and Lab, white over 1 for floats (e.g. depth in meters)
TIFF_PHOTOMETRICS = {0, 1, 2, 3, 6}  # white or black is zero, RGB, palette, YCbCr
TIFF_COMPRESSIONS = {1, 2, 3, 4, 5, 7, 8, 32773, 32946}  # none, CCITT, LZW, JPEG, deflate, PackBits, deflate's older number
UNSIGNED = 1


@lru_cache(maxsize=4096)
def _is_plain_tiff(path: str, mtime_ns: int) -> bool:
  import tifffile
  try:
    with tifffile.TiffFile(path) as tiff:
      page: Any = tiff.pages.first
      bits = page.bitspersample if isinstance(page.bitspersample, tuple) else (page.bitspersample,)
      orientation = page.tags.get(274)
      return ((orientation is None or orientation.value == 1) and page.photometric in TIFF_PHOTOMETRICS
              and page.compression in TIFF_COMPRESSIONS and page.sampleformat == UNSIGNED
              and max(bits) <= 16 and page.samplesperpixel in (1, 3, 4))
  except Exception:
    return False


def is_plain_tiff(path: str) -> bool:
  """
  Whether the image server shows the TIFF as it is, all its pixels the right way up (is_upright, for a format browsers don't
  decode). Read from its header.
  """
  try:
    return _is_plain_tiff(path, os.stat(path).st_mtime_ns)
  except OSError:
    return False


def decoders() -> List[Tuple[str, Callable]]:
  return [*site_decoders(), ('pillow', with_pillow), ('av', with_av)]


def is_big(path: str) -> bool:
  try:
    return os.stat(path).st_size >= BIG_FILE_BYTES
  except OSError:
    return False


SizeCallback = Optional[Callable[[Tuple[int, int]], None]]


def make_thumbnail(path: str, size: int, wait_s: Optional[float] = None, on_size: SizeCallback = None) -> Optional[bytes]:
  """
  A JPEG at most size x size, or None if no decoder reads the file. Raises Busy if it can't start within wait_s
  seconds, DecodeFailed if a decoder failed on it, again when tried alone. `on_size`: called with the input's full
  size when the decoder said it.
  """
  wait = DECODE_WAIT_S if wait_s is None else wait_s
  big = is_big(path)
  try:
    return _decode_with(path, size, wait, by_itself=big, on_size=on_size)
  except DecodeFailed as e:
    if big:
      raise
    logger.info("thumbnail of %s failed (%s): trying again alone", path, e)
    return _decode_with(path, size, wait, by_itself=True, on_size=on_size)


def _decode_with(path: str, size: int, wait: float, by_itself: bool, on_size: SizeCallback = None) -> Optional[bytes]:
  """decode_thumbnail in one of the server's slots, and with `by_itself` holding `alone` too (always taken first: no deadlock)"""
  if by_itself and not alone.acquire(timeout=wait):
    raise Busy()
  try:
    with decode_slots.slot('thumbnail', time.monotonic() + wait):
      return decode_thumbnail(path, size, on_size)
  finally:
    if by_itself:
      alone.release()


def decode_thumbnail(path: str, size: int, on_size: SizeCallback = None) -> Optional[bytes]:
  """
  A JPEG, None when no decoder reads the file, or DecodeFailed when one that reads it failed (and none made it).
  `on_size`: called with the input's full size, when the decoder that made it said it (SIZE_INFO).
  """
  from PIL import UnidentifiedImageError
  failed: Optional[DecodeFailed] = None
  for name, decode in decoders():
    try:
      image = decode(path, size)
    except UnidentifiedImageError:
      continue  # Pillow doesn't read this format
    except (Exception, MemoryError) as e:
      logger.warning("the thumbnail decoder %s failed on %s: %s", name, path, describe_error(e))
      failed = failed or DecodeFailed(name, describe_error(e))
      continue
    if image is None:
      continue
    full = full_size_of(image)
    try:
      image = to_8bit_rgb(image)
      image.thumbnail((size, size))
      buffer = io.BytesIO()
      image.save(buffer, format='JPEG', quality=JPEG_QUALITY, optimize=True)
      if full is not None and on_size is not None:
        try:
          on_size(full)
        except Exception as e:
          logger.warning("could not record the size of %s: %s", path, e)
      return buffer.getvalue()
    except (Exception, MemoryError) as e:
      logger.warning("could not make a thumbnail of %s with %s: %s", path, name, describe_error(e))
      failed = failed or DecodeFailed(name, describe_error(e))
      continue
  if failed is not None:
    raise failed
  return None


# The grid's thumbnails are cached, not the viewer's bigger ones
CACHED_MAX_SIZE = 256


@hybrid_cache(ttl=24 * 3600, maxsize=256)
def cached_thumbnail(path: str, mtime_ns: int, size: int) -> Optional[bytes]:
  """Cached by the file's version (mtime_ns): None (no decoder reads it) is cached too"""
  return make_thumbnail(path, size)


def is_cached(size: int) -> bool:
  """Whether the server keeps thumbnails of this size: all of them with the disk cache"""
  return size <= CACHED_MAX_SIZE or disk_cache() is not None


class DiskCache:
  """
  Thumbnails as files: <root>/<2 hex>/<sha1>.jpg. Written atomically (a temporary file, then rename), so concurrent
  processes and readers never see half a file. An empty file: no decoder reads it, believed for NEGATIVE_TTL_S.
  A file starting with FAILED: a decoder failed on it (DecodeFailed, its message follows), believed for FAILED_TTL_S.
  Hits refresh the file's mtime at most once a day: pruning removes the least recently used first.
  """
  NEGATIVE_TTL_S = 24 * 3600
  FAILED_TTL_S = 15 * 60
  FAILED = b'\x00qaboard-thumbnail-failed\n'
  TOUCH_EVERY_S = 24 * 3600
  PRUNE_EVERY_WRITES = 500
  PRUNE_EVERY_S = 3600

  def __init__(self, root: Path, max_bytes: int):
    self.root = root
    self.max_bytes = max_bytes
    self.writes = 0
    self.last_prune = 0.0
    self.lock = threading.Lock()

  def key(self, path: str, mtime_ns: int, size: int) -> Path:
    # a new decoder (a site's, installed later) may read what none did: it's another key
    decoders_installed = ",".join(name for name, _ in site_decoders())
    digest = hashlib.sha1(f"{version_of(path)}|{decoders_installed}|{path}|{mtime_ns}|{size}".encode()).hexdigest()
    return self.root / digest[:2] / f"{digest}.jpg"

  def get(self, file: Path):
    """(True, bytes, None or a DecodeFailed) on a hit, (False, None) on a miss"""
    try:
      stat = file.stat()
    except OSError:
      return False, None
    now = time.time()
    if stat.st_size == 0:
      return (True, None) if now - stat.st_mtime < self.NEGATIVE_TTL_S else (False, None)
    try:
      data = file.read_bytes()
    except OSError:
      return False, None
    if data.startswith(self.FAILED):
      if now - stat.st_mtime >= self.FAILED_TTL_S:
        return False, None
      decoder, _, error = data[len(self.FAILED):].decode('utf-8', 'replace').partition('\n')
      return True, DecodeFailed(decoder, error)
    if now - stat.st_mtime > self.TOUCH_EVERY_S:
      try:
        os.utime(file)
      except OSError:
        pass
    return True, data

  def put(self, file: Path, data):
    """`data`: the JPEG, None (no decoder reads it) or a DecodeFailed"""
    if isinstance(data, DecodeFailed):
      data = self.FAILED + f"{data.decoder}\n{data.error}".encode('utf-8', 'replace')
    try:
      file.parent.mkdir(parents=True, exist_ok=True)
      temporary = file.with_name(f"{file.name}.{os.getpid()}.{threading.get_ident()}.tmp")
      temporary.write_bytes(data or b'')
      os.replace(temporary, file)
    except OSError as e:
      print(f"WARNING: could not keep a thumbnail in {self.root}: {e}")
      return
    with self.lock:
      self.writes += 1
      due = self.writes >= self.PRUNE_EVERY_WRITES or time.time() - self.last_prune > self.PRUNE_EVERY_S
      if due:
        self.writes, self.last_prune = 0, time.time()
    if due:
      threading.Thread(target=self.prune, name="thumbnails-prune", daemon=True).start()

  def prune(self):
    """Over max_bytes: removes the least recently used, down to 80%. One process at a time (a lock file)."""
    try:
      import fcntl
      with open(self.root / '.prune.lock', 'w') as lock:
        try:
          fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
          return  # another process prunes
        files, total = [], 0
        for folder in self.root.iterdir():
          if not folder.is_dir():
            continue
          for entry in os.scandir(folder):
            try:
              stat = entry.stat()
            except OSError:
              continue
            if entry.name.endswith('.tmp') and time.time() - stat.st_mtime > 3600:
              os.unlink(entry.path)  # left by a crash
              continue
            files.append((stat.st_mtime, stat.st_size, entry.path))
            total += stat.st_size
        if total <= self.max_bytes:
          return
        files.sort()
        for _, size, file_path in files:
          if total <= self.max_bytes * 0.8:
            break
          try:
            os.unlink(file_path)
            total -= size
          except OSError:
            pass
    except Exception as e:
      print(f"WARNING: could not prune the thumbnails in {self.root}: {e}")


@lru_cache(maxsize=None)
def disk_cache() -> Optional[DiskCache]:
  """The thumbnails' folder, if the server can write in it, else None (the hybrid cache then)"""
  root = os.environ.get('QABOARD_THUMBNAILS_DIR') or str(Path(os.environ.get('QABOARD_DATA_DIR', '/var/qaboard')) / 'thumbnails')
  if root.lower() in ('off', 'none', 'false', '0'):
    return None
  try:
    max_bytes = int(float(os.environ.get('QABOARD_THUMBNAILS_MAX_GB', '10')) * 1024 ** 3)
    root_path = Path(root)
    root_path.mkdir(parents=True, exist_ok=True)
    probe = root_path / f".probe.{os.getpid()}"
    probe.write_bytes(b'')
    probe.unlink()
  except (OSError, ValueError) as e:
    print(f"WARNING: thumbnails aren't kept on disk ({root}: {e}): the grid's are cached in Redis for a day, the others made each time.")
    return None
  return DiskCache(root_path, max_bytes)


# Warming: inputs added before any run (POST /inputs) get their grid thumbnail made in the background, so that the
# first visit of their folder doesn't wait for decodes. One at a time per process, besides the requests' decodes
# (warming never makes the web app's requests wait), at most WARM_QUEUE waiting: more are made when they're shown.
WARM_SIZE = CACHED_MAX_SIZE
WARM_QUEUE = 20_000
_warming: dict = {"executor": None, "queued": 0}
_warming_lock = threading.Lock()


def warm(paths: List[str], size: int = WARM_SIZE) -> int:
  """Makes the thumbnails of these files (absolute paths the server reads) in the background: how many were queued"""
  if disk_cache() is None or not paths:
    return 0
  from concurrent.futures import ThreadPoolExecutor
  with _warming_lock:
    if _warming["executor"] is None:
      _warming["executor"] = ThreadPoolExecutor(max_workers=1, thread_name_prefix="thumbnails-warm")
    room = max(0, WARM_QUEUE - _warming["queued"])
    paths = paths[:room]
    _warming["queued"] += len(paths)
  for path in paths:
    _warming["executor"].submit(_warm_one, path, size)
  return len(paths)


def make_in_background(path: str, size: int) -> Optional[bytes]:
  """The file's thumbnail, kept: made out of the requests' slots, for warm() only. Raises when a decoder failed (not remembered)"""
  cache = disk_cache()
  if cache is None:
    return None
  stat = os.stat(path)
  file = cache.key(path, stat.st_mtime_ns, size)
  hit, data = cache.get(file)
  if hit:
    if isinstance(data, DecodeFailed):
      raise data
    return data
  # big files wait for their turn, like the requests' (alone), but never for a slot (decode_slots.py)
  if is_big(path):
    with alone:
      data = decode_thumbnail(path, size)
  else:
    data = decode_thumbnail(path, size)
  cache.put(file, data)
  return data


def _warm_one(path: str, size: int):
  try:
    if os.path.isdir(path):
      from .inputs import folders as input_folders
      input_folders.warm(path)
    else:
      make_in_background(path, size)
  except Exception:
    pass  # missing, unreadable, a decoder failed: tried again when asked (failures aren't remembered from here)
  finally:
    with _warming_lock:
      _warming["queued"] -= 1


def thumbnail_of_copy(name: str, version: int, size: int, copy) -> Optional[bytes]:
  """
  `thumbnail_of` for a file the server reads from a copy (an input in a bucket): kept on disk under its `name` and
  `version` (e.g. from the object's ETag), so that `copy()` (a download, returning a path or None) runs on misses only.
  """
  cache = disk_cache()
  if cache is None:
    local = copy()
    return thumbnail_of(str(local), version, size) if local is not None else None
  file = cache.key(name, version, size)
  hit, data = cache.get(file)
  if hit:
    if isinstance(data, DecodeFailed):
      raise data
    return data
  local = copy()
  if local is None:
    return None
  try:
    data = make_thumbnail(str(local), size)
  except DecodeFailed as e:
    cache.put(file, e)
    raise
  cache.put(file, data)
  return data


def thumbnail_of(path: str, mtime_ns: int, size: int, on_size: SizeCallback = None, decode: bool = False) -> Optional[bytes]:
  """
  A JPEG of the file at its version mtime_ns, or None (no decoder reads it): kept on disk, else cached up to
  CACHED_MAX_SIZE. Raises Busy, or DecodeFailed (remembered on disk for FAILED_TTL_S, not cached without the disk).
  `on_size`: called with the input's full size when it's decoded (not on cache hits). `decode`: decoded even if it's
  kept, e.g. to learn the size of an input that only a site decoder reads (its header says nothing to Pillow).
  """
  cache = disk_cache()
  if cache is None:
    if size <= CACHED_MAX_SIZE and not decode:
      return cached_thumbnail(path, mtime_ns, size)
    return make_thumbnail(path, size, on_size=on_size)
  file = cache.key(path, mtime_ns, size)
  hit, data = (False, None) if decode else cache.get(file)
  if hit:
    if isinstance(data, DecodeFailed):
      raise data
    return data
  try:
    data = make_thumbnail(path, size, on_size=on_size)
  except DecodeFailed as e:
    cache.put(file, e)
    raise
  cache.put(file, data)
  return data
