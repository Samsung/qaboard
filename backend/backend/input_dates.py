"""
When inputs were recorded, and when their file was last modified, for the Inputs page's date filters
(test_inputs.recorded_at, file_created_at, file_modified_at). The `input_dates` job (jobs/input_dates.py) reads them in the background.

- **Recorded**: a date in the input's metadata (METADATA_KEYS, e.g. `recorded_at: 2025-03-12`), else the EXIF date the
  camera wrote (DateTimeOriginal, else DateTimeDigitized; not DateTime, which photo editors change). It is what the
  clock said there, without a time zone: a picture taken on March 12 at 23:30 is of March 12 for everyone.
  Most raw formats, and files without EXIF, don't say: the filter then takes the date of the file's creation, else of
  the input's first run in the project (or when it was added), in the viewer's time zone (input_catalog.recorded_sql).
  `recorded_at` is only what was read, so that we can say which dates are such estimates.
- **Created** (only used for that): the earliest of the file's creation and modification times. A copy starts a new
  creation time but often keeps the modification time, and many network shares don't give the creation time at all.
- **Modified**: the file's modification time, an instant (UTC). Copies often keep it (`cp -p`, `rsync -a`, Windows'
  Explorer), so it's often close to when a raw was recorded. Of an object in a bucket: when it was uploaded.
A folder input has the dates of its first image, by name: when a sequence starts (its tile shows another, from the middle:
input_folders.py). Without images, the folder's.
"""
import ctypes
import datetime
import logging
import os
import re
import stat as stat_lib
import struct
import warnings
from typing import Dict, List, NamedTuple, Optional, Tuple
from zoneinfo import ZoneInfo

from .input_collections import CollectionError


logger = logging.getLogger(__name__)

KINDS = ('recorded', 'modified')

# The metadata keys read as the recording date, the first that has one wins. Compared without case, `_`, `-` and spaces:
# `recorded_at`, `Recorded At` and `recordedAt` are the same
METADATA_KEYS = (
  'recordedat', 'recordingdate', 'daterecorded', 'capturedat', 'capturedate', 'capturetime', 'takenat', 'datetaken',
  'datetimeoriginal', 'creationdate', 'createdat', 'date',
)
# 2025-03-12, 2025-03-12T23:30:00.5+02:00, and EXIF's 2025:03:12 23:30:00
DATE = re.compile(r'^(\d{4})[-:/](\d{2})[-:/](\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?\s*(?:Z|[+-]\d{2}:?\d{2})?)?$')
EXIF_IFD, DATE_TIME_ORIGINAL, DATE_TIME_DIGITIZED = 0x8769, 36867, 36868


# Reading dates

def parse_date(value) -> Optional[datetime.datetime]:
  """A date written in metadata or EXIF, as the clock said it (its time zone, if any, is dropped). None if it isn't one"""
  if isinstance(value, bytes):
    value = value.decode('ascii', errors='replace')
  match = DATE.match(value.strip(' \0\n')) if isinstance(value, str) else None
  if not match:
    return None
  try:
    year, month, day, hour, minute, second = (int(part or 0) for part in match.groups())
    date = datetime.datetime(year, month, day, hour, minute, second)
  except ValueError:  # 0000:00:00, the 31st of February
    return None
  return date if date.year >= 1900 else None


def date_of_metadata(metadata) -> Optional[datetime.datetime]:
  if not isinstance(metadata, dict):
    return None
  values: Dict[str, object] = {}
  for key, value in metadata.items():
    values.setdefault(re.sub(r'[\s_-]', '', str(key)).lower(), value)
  return next((date for date in (parse_date(values.get(key)) for key in METADATA_KEYS) if date), None)


def date_of_exif(path: str) -> Optional[datetime.datetime]:
  """When the camera says it took the image, None without EXIF. Reads the file's headers only. Raises OSError when it can't read it"""
  from PIL import Image, UnidentifiedImageError
  from .images import allow_big_images
  from .thumbnails import VIDEO_EXTENSIONS, extension
  if extension(path) in VIDEO_EXTENSIONS:
    return None
  allow_big_images()
  # opened here: an error to read the file isn't "not an image"
  with open(path, 'rb') as file:
    file.read(1)
    file.seek(0)
    try:
      with warnings.catch_warnings():
        warnings.simplefilter('ignore')  # corrupt EXIF: Pillow warns, and reads what it can
        with Image.open(file) as image:
          # Pillow decodes the whole image to look for EXIF after its pixels: seconds, and gigabytes, for a big one
          if image.format == 'PNG' and not {'exif', 'Raw profile type exif'} & set(image.info):
            return None
          exif = image.getexif().get_ifd(EXIF_IFD)
    except UnidentifiedImageError:
      return None
    except Exception as e:  # a corrupt file: Pillow's plugins raise anything
      logger.debug("no EXIF date in %s: %s", path, e)
      return None
  return parse_date(exif.get(DATE_TIME_ORIGINAL)) or parse_date(exif.get(DATE_TIME_DIGITIZED))


def date_of_mtime(seconds: float) -> Optional[datetime.datetime]:
  """A modification time as a naive UTC date, None for those of 1970: files whose time was lost"""
  from .clock import utcfromtimestamp
  try:
    date = utcfromtimestamp(seconds).replace(microsecond=0)
  except (ValueError, OverflowError, OSError):
    return None
  return date if date.year > 1970 else None


class Located(NamedTuple):
  """The file whose dates are an input's: itself, or a folder's first image"""
  path: str
  modified: Optional[datetime.datetime]
  created: Optional[datetime.datetime] = None
  is_cover: bool = False
  is_folder: bool = False
  uid: Optional[int] = None  # who owns the input itself: a folder, not its first image


try:
  libc_statx = ctypes.CDLL(None, use_errno=True).statx
except (OSError, AttributeError):  # not Linux, or an old libc
  libc_statx = None
AT_FDCWD, STATX_BTIME = -100, 0x800


def birth_time(path: str, stat: os.stat_result) -> Optional[float]:
  """When the file was created on its disk, None when the system or the file system doesn't say. os.stat has it on macOS only"""
  if hasattr(stat, 'st_birthtime'):
    return stat.st_birthtime
  if libc_statx is None:
    return None
  # struct statx (linux/stat.h), the same on every architecture: 256 bytes, stx_mask at 0, stx_btime (s64, u32) at 80
  buffer = ctypes.create_string_buffer(256)
  if libc_statx(AT_FDCWD, os.fsencode(path), 0, STATX_BTIME, buffer) != 0:
    return None
  mask, = struct.unpack_from('=I', buffer, 0)
  seconds, nanoseconds = struct.unpack_from('=qI', buffer, 80)
  return seconds + nanoseconds / 1e9 if mask & STATX_BTIME else None


def dates_of_file(path: str, stat: os.stat_result) -> dict:
  modified = date_of_mtime(stat.st_mtime)
  born = birth_time(path, stat)
  created = date_of_mtime(born) if born is not None else None
  return {"modified": modified, "created": min((date for date in (created, modified) if date), default=None)}


def locate(path: str) -> Optional[Located]:
  """None when there's no file, or it can't be read"""
  from .input_folders import Disk, first_file
  try:
    stat = os.stat(path)
    if not stat_lib.S_ISDIR(stat.st_mode):
      return Located(path, **dates_of_file(path, stat), uid=stat.st_uid)
    first = first_file(Disk(path))
    if first:
      return Located(first, **dates_of_file(first, os.stat(first)), is_cover=True, uid=stat.st_uid)
    return Located(path, **dates_of_file(path, stat), is_folder=True, uid=stat.st_uid)
  except OSError:
    return None


# Filters: ?recorded=2025-03-01..2025-03-31&modified=2025-03-01..&tz=Europe/Paris

def clean_days(value, name: str) -> Optional[List[Optional[str]]]:
  """
  "2025-03-01..2025-03-31" => ['2025-03-01', '2025-03-31'], the first and last days, both included. "2025-03-01..":
  since, "..2025-03-31": until, "2025-03-01": that day. None without a filter. Raises CollectionError.
  """
  if value in (None, ''):
    return None
  first, dots, last = str(value).partition('..')
  days = [first.strip(), last.strip() if dots else first.strip()]
  for day in days:
    if not day:
      continue
    try:
      valid = re.fullmatch(r'\d{4}-\d{2}-\d{2}', day) and 1 < datetime.date.fromisoformat(day).year < 9999
    except ValueError:
      valid = False
    if not valid:
      raise CollectionError(f"`{name}` is a range of days: 2025-03-01..2025-03-31, 2025-03-01.. (since), ..2025-03-31 (until) or 2025-03-01")
  if not any(days):
    return None
  if all(days) and days[0] > days[1]:
    days.reverse()
  return [day or None for day in days]


def clean_timezone(value) -> str:
  if value in (None, ''):
    return 'UTC'
  try:
    # also what PostgreSQL reads: names only, not 'localtime', paths...
    if not re.fullmatch(r'UTC|GMT|[A-Za-z_]+(/[A-Za-z0-9_+-]+)+', value) or len(value) > 64:
      raise ValueError(value)
    ZoneInfo(value)
  except Exception:
    raise CollectionError("`tz` is the name of a time zone, e.g. Europe/Paris")
  return value


def bounds(kind: str, days: List[Optional[str]], tz: str) -> Tuple[Optional[str], Optional[str]]:
  """
  (from, before), for the date of `kind`: from the start of the first day to the end of the last (excluded). The days
  of modification times are those of the time zone. Those of recordings are compared with the clock's time (recorded_sql).
  """
  def start_of(day: Optional[str], after: int) -> Optional[str]:
    if not day:
      return None
    start = datetime.datetime.fromisoformat(day) + datetime.timedelta(days=after)
    if kind == 'modified':
      start = start.replace(tzinfo=ZoneInfo(tz)).astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return start.isoformat(sep=' ')
  return start_of(days[0], 0), start_of(days[1], 1)
