"""
Regions of images read from their files, without decoding the whole image, nor having it in memory.

A 200-megapixel image is 0.4 to 1.2 GB once decoded: seconds, and that much memory, for the value of the pixel under the
pointer. Here only the bytes of the region are read, from:
- TIFFs with tiles or strips (TiffRegions), pyramids included: we only read their first image, like everything here. The
  reduced ones can't stand for it: nobody says how they were made.
- arrays as they are in their file (FileRegions): when a site's reader returns a np.memmap, and the images we decoded
  (api/image.py's cache),
- what a site's reader opens (ReaderRegions): see `open_image` in qaboard/images.py.

The values are those of the whole image decoded, bit for bit (backend/images.py): when we aren't sure of it, there are no
regions, and the caller decodes the image (api/image.py).

Files are often on network storage, where each read is a round trip, and runs done again in place replace their files. So:
- files are read with pread, never memory-mapped: a file cut short, or removed by another host, under a map kills the
  process (SIGBUS). Here a short read, or a file that changed since we opened the image, is an exception (Changed).
- the system is told all we'll read before the first read (WILLNEED): it asks the storage for all of it at once, and
  what's close together is read in one go.
"""
import errno
import io
import math
import os
import struct
import threading
from pathlib import Path
from typing import Any

import numpy as np

from . import images

# TIFFs below this are decoded whole: it takes a few ms, and their regions are then faster to read
TIFF_MIN_PIXELS = 8_000_000
# Tiles, or strips across the image, with more pixels than this aren't decoded for a region
MAX_CELL_PIXELS = 4_000_000
# Ranges of a file less than this apart are read at once: on network storage a round trip costs more than these bytes
COALESCE_BYTES = 64 * 1024
# The bytes of values read at once when we go through a whole image
CHUNK_BYTES = 4 * 1024 ** 2
# The longest read
MAX_READ_BYTES = 64 * 1024 ** 2


class Changed(Exception):
  """The file isn't the one we opened, or isn't there anymore: open the image again"""


class Unsure(Exception):
  """A region couldn't be decoded by itself: decode the whole image, that will say what's wrong with it, if anything is"""
  def __init__(self, filename, reason):
    super().__init__(reason)
    self.filename = str(filename)


class Regions:
  """
  An image whose values are read when asked: `image[rows, columns]` (slices, or integers) is an array, like for a numpy
  array. shape: (height, width[, channels]).
  chunk_rows: rows are stored together by this many (compressed): read multiples of it, to decode them once.
  by_rows: reading whole rows is efficient (it isn't for arrays stored by columns).
  in_place: going through the whole image costs reading its file and no more: no use for a decoded copy.
  meta: what the values are (images.read_image), if it's known from the file.
  filename: the file they come from (value_tiles._file_of).
  """
  shape: tuple
  dtype: np.dtype
  chunk_rows = 1
  by_rows = True
  in_place = False
  meta: Any = None
  filename: str

  @property
  def ndim(self):
    return len(self.shape)

  def cost(self, pixels: int) -> int:
    """How many pixels are decoded for a region of `pixels`, a square: whole tiles or strips"""
    return pixels

  def read(self, y0: int, y1: int, x0: int, x1: int) -> np.ndarray:
    """The values of a region within the image, not empty"""
    raise NotImplementedError

  def __getitem__(self, key):
    rows, columns, *rest = key if isinstance(key, tuple) else (key, slice(None))
    (y0, y1, step_y), (x0, x1, step_x) = _bounds(rows, self.shape[0]), _bounds(columns, self.shape[1])
    if y1 <= y0 or x1 <= x0:
      values = np.empty((len(range(y0, y1, step_y)), len(range(x0, x1, step_x)), *self.shape[2:]), dtype=self.dtype)
    elif step_y == step_x == 1:
      values = self.read(y0, y1, x0, x1)
    else:
      # samples of a big image: some rows at a time, in little memory
      image, height = self.every_row(y0, y1, step_y)
      step = step_y if image is self else 1
      band = chunk_rows(height, x1 - x0, step, image)
      first = y0 if image is self else 0
      values = np.concatenate([image.read(y, min(first + height, y + band), x0, x1)[::step, ::step_x] for y in range(first, first + height, band)])
    if not isinstance(columns, slice):
      values = values[:, 0]
    if not isinstance(rows, slice):
      values = values[0]
    return values[(..., *rest)] if rest else values

  def every_row(self, y0, y1, step):
    """(an image of one row in `step`, how many) if those between needn't be read, else (this image, y1 - y0)"""
    return self, y1 - y0

  def __array__(self, dtype=None, copy=None):
    values = self[:, :]
    return values if dtype is None else values.astype(dtype)


def _bounds(key, size):
  """(start, stop, step) of a slice or an index of an axis"""
  if isinstance(key, slice):
    start, stop, step = key.indices(size)
    if step < 1:
      raise IndexError("Regions are read forward")
    return start, stop, step
  index = int(key)
  if not 0 <= index < size:
    raise IndexError(f"{index} is outside of 0 to {size - 1}")
  return index, index + 1, 1


# ---------------------------------------------------------------------------
# Reading files
# ---------------------------------------------------------------------------
def identity_of(stat):
  """What tells a file from the one that replaces it"""
  return stat.st_size, stat.st_mtime_ns, stat.st_ino


class OpenFile:
  """A file open for reading, closed with the last image that reads it. Opening one asks network storage whether it changed."""
  def __init__(self, path, identity=None):
    try:
      self.fd = os.open(path, os.O_RDONLY)
    except (FileNotFoundError, NotADirectoryError) as e:
      raise Changed(f"{Path(path).name} was removed") from e
    self.stat = os.fstat(self.fd)
    if identity is not None and identity_of(self.stat) != identity:
      raise Changed(f"{Path(path).name} changed")

  def __del__(self):
    if hasattr(self, 'fd'):
      os.close(self.fd)

  def _pread(self, size, offset):
    """`size` bytes at `offset`, or raises: a system call can read less, and files can be cut short"""
    parts = []
    while size:
      try:
        data = os.pread(self.fd, size, offset)
      except OSError as e:
        if e.errno == errno.ESTALE: # removed by another host
          raise Changed("The file was removed") from e
        raise
      if not data:
        raise Changed("The file is shorter than it was")
      parts.append(data)
      size -= len(data)
      offset += len(data)
    return parts[0] if len(parts) == 1 else b''.join(parts)

  def read_ranges(self, ranges) -> list:
    """The bytes of each (offset, size), those close together read at once"""
    order = sorted(range(len(ranges)), key=lambda i: ranges[i][0])
    groups: list[list] = []  # [start, end, indexes]
    for i in order:
      offset, size = ranges[i]
      if groups and offset - groups[-1][1] <= COALESCE_BYTES and offset + size - groups[-1][0] <= MAX_READ_BYTES:
        groups[-1][1] = max(groups[-1][1], offset + size)
        groups[-1][2].append(i)
      else:
        groups.append([offset, offset + size, [i]])
    if len(groups) > 1 and hasattr(os, 'posix_fadvise'):
      for start, end, _ in groups:
        os.posix_fadvise(self.fd, start, end - start, os.POSIX_FADV_WILLNEED)
    found: list = [b''] * len(ranges)
    for start, end, indexes in groups:
      data = self._pread(end - start, start)
      view = memoryview(data)
      for i in indexes:
        offset, size = ranges[i]
        found[i] = data if size == len(data) else view[offset - start:offset - start + size]
    return found


# ---------------------------------------------------------------------------
# TIFFs
# ---------------------------------------------------------------------------
# The bytes of TIFF's types, without BigTIFF's: we write small TIFFs
_TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}
_WIDTH, _LENGTH, _BITS, _COMPRESSION, _PHOTOMETRIC, _ORIENTATION, _SAMPLES, _ROWS_PER_STRIP = 256, 257, 258, 259, 262, 274, 277, 278
_STRIP_OFFSETS, _STRIP_COUNTS, _PLANAR, _PREDICTOR, _TILE_WIDTH, _TILE_LENGTH, _TILE_OFFSETS, _TILE_COUNTS = 273, 279, 284, 317, 322, 323, 324, 325
_FILL_ORDER, _XMP, _WINDOWS_MEDIA = 266, 700, 0xBC01
# What says how to decode the pixels and what they are, copied as it is. Without a name: color map, extra
# samples, sample format, JPEG tables, and YCbCr's coefficients, subsampling, positioning and reference
_COPIED = (_BITS, _COMPRESSION, _PHOTOMETRIC, _FILL_ORDER, _SAMPLES, _PLANAR, _PREDICTOR, 320, 338, 339, 347, 529, 530, 531, 532)
# None, LZW, JPEG, deflate (two codes), PackBits, LZMA, Zstandard, WebP: each tile or strip is decoded by itself
_COMPRESSIONS = {1, 5, 7, 8, 32946, 32773, 34925, 50000, 50001}


class TiffRegions(Regions):
  """
  The first image of a TIFF. A region is decoded by what decodes whole images (images.read_common_image), given a small
  TIFF of only the tiles or strips that cover it, with the same tags: so the colors, the bits, the byte order and the
  predictors are those of the whole image decoded, whichever library decodes it. Raises when it isn't sure of that.
  """
  def __init__(self, path, page, byteorder, identity):
    self.filename = str(path)
    self.identity = identity
    self.byteorder = byteorder
    tags = page.tags
    if page.imagedepth != 1 or _WINDOWS_MEDIA in tags:
      raise ValueError("not a plain image")
    self.width, self.height = page.imagewidth, page.imagelength
    self.compression = int(page.compression)
    if self.compression not in _COMPRESSIONS:
      raise ValueError("a compression whose tiles may need others")
    if _ORIENTATION in tags and tags[_ORIENTATION].value != 1:
      raise ValueError("turned once decoded")
    file = OpenFile(path, identity)
    def raw(tag):
      if tag.dtype not in _TYPE_SIZES:
        raise ValueError("a type of BigTIFF")
      return int(tag.dtype), tag.count, bytes(file.read_ranges([(tag.valueoffset, _TYPE_SIZES[tag.dtype] * tag.count)])[0])
    # Pillow turns images by the orientation of their XMP too
    if _XMP in tags and b'rientation' in raw(tags[_XMP])[2]:
      raise ValueError("maybe turned once decoded")
    self.tags = {code: raw(tags[code]) for code in _COPIED if code in tags}
    bits, samples = page.bitspersample, page.samplesperpixel
    if not isinstance(bits, int) or bits not in (8, 16, 32, 64):
      raise ValueError("values that aren't whole bytes")
    self.planes = samples if int(page.planarconfig or 1) == 2 else 1
    self.pixel_bytes = bits // 8 * (samples // self.planes)
    self.tiled = page.is_tiled
    if self.tiled:
      self.cell_width, self.cell_height = page.tilewidth, page.tilelength
    else:
      self.cell_width, self.cell_height = self.width, min(self.height, page.rowsperstrip or self.height)
    self.columns, self.rows = math.ceil(self.width / self.cell_width), math.ceil(self.height / self.cell_height)
    self.offsets, self.counts = np.array(page.dataoffsets, dtype=np.int64), np.array(page.databytecounts, dtype=np.int64)
    if not len(self.offsets) == len(self.counts) == self.planes * self.rows * self.columns:
      raise ValueError("missing tiles or strips")
    # empty tiles read as a value we'd have to know, and a file cut short can't be decoded whole
    if (self.offsets <= 0).any() or (self.counts <= 0).any() or int(np.max(self.offsets + self.counts)) > file.stat.st_size:
      raise ValueError("empty or missing tiles")
    # Uncompressed strips: any rectangle of them is where its position says
    self.direct = self.compression == 1 and not self.tiled
    if self.compression == 1:
      if _PREDICTOR in tags and tags[_PREDICTOR].value != 1:
        raise ValueError("a predictor without compression")
      heights = np.full(self.rows * self.columns, self.cell_height)
      if self.direct:
        heights[-1] = self.height - (self.rows - 1) * self.cell_height
      if (self.counts != np.tile(heights, self.planes) * self.cell_width * self.pixel_bytes).any():
        raise ValueError("strips of another size than their pixels")
    self.in_place = self.direct
    self.chunk_rows = 1 if self.direct else self.cell_height
    # What the values are, from a pixel
    self.expected = None
    values, self.meta = self._decode(0, 1, 0, 1)
    self.dtype = values.dtype
    self.shape = (self.height, self.width, *values.shape[2:])
    self.expected = self.dtype, values.shape[2:], self.meta
    if math.prod(self.shape) * self.dtype.itemsize > images.MAX_BYTES:
      raise ValueError("too big")

  def cost(self, pixels):
    side = math.isqrt(max(0, pixels - 1)) + 1
    return pixels if self.direct else (side + self.cell_height) * min(self.width + self.cell_width, side + self.cell_width)

  def as_file_regions(self):
    """
    The values as they are in the file, when they're there one after the other and mean what they say: gray or RGB, not
    a color map, inverted, or bits in another order... None otherwise.
    """
    plain = self.tags[_PHOTOMETRIC][2][:2] in (struct.pack(f'{self.byteorder}H', kind) for kind in (1, 2)) if _PHOTOMETRIC in self.tags else False
    if not self.direct or self.planes != 1 or not plain or _FILL_ORDER in self.tags:
      return None
    channels = math.prod(self.shape[2:])
    if self.dtype.itemsize * channels != self.pixel_bytes or (self.offsets[1:] != self.offsets[:-1] + self.counts[:-1]).any():
      return None
    if self.dtype.itemsize > 1 and self.dtype != self.dtype.newbyteorder(self.byteorder):
      return None
    regions = FileRegions(self.filename, self.shape, self.dtype, int(self.offsets[0]), identity=self.identity)
    regions.meta = self.meta
    # and to be sure, here and there
    y, x = min(64, self.height), min(64, self.width)
    for top, left in ((0, 0), (self.height // 2, self.width // 2), (self.height - y, self.width - x)):
      region = slice(top, top + y), slice(left, left + x)
      if self[region].tobytes() != regions[region].tobytes():
        return None
    return regions

  def read(self, y0, y1, x0, x1):
    try:
      return self._decode(y0, y1, x0, x1)[0]
    except Changed:
      raise
    except Exception as e:
      raise Unsure(self.filename, str(e)) from e

  def _decode(self, y0, y1, x0, x1):
    file = OpenFile(self.filename, self.identity)
    if self.direct:
      top, left, height, width = y0, x0, y1 - y0, x1 - x0
      segments = self._read_rectangle(file, y0, y1, x0, x1)
      layout = {_ROWS_PER_STRIP: height}
    else:
      w, h = self.cell_width, self.cell_height
      rows, columns = range(y0 // h, math.ceil(y1 / h)), range(x0 // w, math.ceil(x1 / w))
      top, left = rows.start * h, columns.start * w
      # cut like the image is: the last tiles go past its edges, and its last strip is shorter
      height, width = min(self.height, rows.stop * h) - top, min(self.width, columns.stop * w) - left
      cells = [(plane * self.rows + row) * self.columns + column for plane in range(self.planes) for row in rows for column in columns]
      segments = file.read_ranges([(int(self.offsets[i]), int(self.counts[i])) for i in cells])
      layout = {_TILE_WIDTH: w, _TILE_LENGTH: h} if self.tiled else {_ROWS_PER_STRIP: h}
    values, meta = images.read_common_image(io.BytesIO(self._tiff(width, height, layout, segments)))
    if values.shape[:2] != (height, width) or (self.expected is not None and self.expected != (values.dtype, values.shape[2:], meta)):
      raise ValueError(f"A region of {Path(self.filename).name} was decoded as another image")
    return values[y0 - top:y1 - top, x0 - left:x1 - left], meta

  def _read_rectangle(self, file, y0, y1, x0, x1):
    """The bytes of a rectangle of uncompressed strips, as one strip per plane"""
    row_bytes, size = self.width * self.pixel_bytes, (x1 - x0) * self.pixel_bytes
    ys = np.arange(y0, y1)
    found = []
    for plane in range(self.planes):
      offsets = self.offsets[plane * self.rows + ys // self.cell_height] + (ys % self.cell_height) * row_bytes + x0 * self.pixel_bytes
      found.append(b''.join(file.read_ranges([(offset, size) for offset in offsets.tolist()])))
    return found

  def _tiff(self, width, height, layout, segments):
    """A TIFF of these tiles or strips, with the tags of ours"""
    order = self.byteorder
    offsets = []
    position = 8
    for segment in segments:
      offsets.append(position)
      position += len(segment) + len(segment) % 2
    def longs(*values):
      return 4, len(values), struct.pack(f'{order}{len(values)}I', *values)
    tags = {
      **self.tags, _WIDTH: longs(width), _LENGTH: longs(height), **{code: longs(value) for code, value in layout.items()},
      (_TILE_OFFSETS if self.tiled else _STRIP_OFFSETS): longs(*offsets),
      (_TILE_COUNTS if self.tiled else _STRIP_COUNTS): longs(*(len(segment) for segment in segments)),
    }
    entries, values = [], []
    values_at = position + 2 + 12 * len(tags) + 4
    for code, (kind, count, data) in sorted(tags.items()):
      if len(data) <= 4:
        entries.append(struct.pack(f'{order}HHI', code, kind, count) + data.ljust(4, b'\0'))
        continue
      entries.append(struct.pack(f'{order}HHII', code, kind, count, values_at))
      values.append(data + b'\0' * (len(data) % 2))
      values_at += len(values[-1])
    header = (b'II' if order == '<' else b'MM') + struct.pack(f'{order}HI', 42, position)
    padded = (part for segment in segments for part in (segment, b'\0' * (len(segment) % 2)))
    return b''.join([header, *padded, struct.pack(f'{order}H', len(tags)), *entries, b'\0\0\0\0', *values])


def open_tiff(path) -> Regions | None:
  """The regions of a TIFF, or None when it must be decoded whole: too small to bother, or a layout we aren't sure of"""
  path = Path(path)
  if path.suffix.lower() not in ('.tif', '.tiff'):
    return None
  import tifffile
  try:
    with tifffile.TiffFile(path) as tiff:
      page = tiff.pages.first
      if not TIFF_MIN_PIXELS <= page.imagewidth * page.imagelength <= images.MAX_PIXELS:
        return None
      cell = page.tilewidth * page.tilelength if page.is_tiled else page.imagewidth * min(page.imagelength, page.rowsperstrip or page.imagelength)
      if int(page.compression) != 1 and cell > MAX_CELL_PIXELS:
        return None
      image = TiffRegions(path, page, tiff.byteorder, identity_of(os.fstat(tiff.filehandle.fileno())))
      return image.as_file_regions() or image
  except Exception:
    # decoding the whole image will say what's wrong with it, if anything is
    return None


# ---------------------------------------------------------------------------
# Arrays as they are in their file
# ---------------------------------------------------------------------------
class FileRegions(Regions):
  """An array in a file, from its layout (in bytes): any type, byte order and strides"""
  def __init__(self, filename, shape, dtype, offset=0, strides=None, identity=None, file=None):
    self.filename = str(filename)
    self.shape, self.dtype, self.offset = tuple(shape), np.dtype(dtype), offset
    if strides is None:
      strides = [self.dtype.itemsize * math.prod(self.shape[axis + 1:]) for axis in range(len(self.shape))]
    self.strides = tuple(strides)
    self.by_rows = self.in_place = self.shape[0] == 1 or abs(self.strides[0]) >= abs(self.strides[1])
    # one of both: the file as it was when the image was opened, or the file, kept open
    self.identity, self.file = identity, file

  def every_row(self, y0, y1, step):
    rows = len(range(y0, y1, step))
    strides = self.strides[0] * step, *self.strides[1:]
    return FileRegions(self.filename, (rows, *self.shape[1:]), self.dtype, self.offset + y0 * self.strides[0], strides, self.identity, self.file), rows

  def read(self, y0, y1, x0, x1):
    shape = (y1 - y0, x1 - x0, *self.shape[2:])
    offset = self.offset + y0 * self.strides[0] + x0 * self.strides[1]
    item = self.dtype.itemsize
    def span(axes):
      return item + sum((shape[axis] - 1) * abs(self.strides[axis]) for axis in axes)
    # The axes whose values are close together (gaps are at most half of it) are read in one range, for each index of the others
    inner: list[int] = []
    for axis in sorted(range(len(shape)), key=lambda axis: abs(self.strides[axis])):
      if inner and span([*inner, axis]) > 2 * item * math.prod(shape[a] for a in [*inner, axis]):
        break
      inner.append(axis)
    inner.sort()
    outer = [axis for axis in range(len(shape)) if axis not in inner]
    # strides can be negative: from the lowest address
    before = -sum(min(0, (shape[axis] - 1) * self.strides[axis]) for axis in inner)
    indexes = list(np.ndindex(*(shape[axis] for axis in outer)))
    ranges = [(offset - before + sum(i * self.strides[axis] for i, axis in zip(index, outer)), span(inner)) for index in indexes]
    file = self.file or OpenFile(self.filename, self.identity)
    arrays = (np.ndarray([shape[axis] for axis in inner], self.dtype, data, before, [self.strides[axis] for axis in inner]) for data in file.read_ranges(ranges))
    if not outer:
      return next(arrays)
    values = np.empty(shape, dtype=self.dtype)
    by_outer = np.moveaxis(values, outer, range(len(outer)))
    for index, array in zip(indexes, arrays):
      by_outer[index] = array
    return values


def open_memmap(array, path) -> FileRegions | None:
  """The regions of an array that a reader returned for the image at `path`, if it's a memory map of that file, or a view of one"""
  root = array
  while isinstance(root, np.ndarray) and isinstance(root.base, np.ndarray):
    root = root.base
  # copy-on-write maps can have values that aren't in the file
  if not isinstance(root, np.memmap) or not root.filename or getattr(root, 'mode', None) not in ('r', 'r+'):
    return None
  if array.ndim not in (2, 3) or array.dtype.kind in 'OV' or not array.size:
    return None
  try:
    stat = os.stat(path)
    # another file, e.g. a temporary one the reader wrote: we don't know how long it stays
    if not os.path.samestat(stat, os.stat(root.filename)):
      return None
  except OSError:
    return None
  offset = root.offset + array.__array_interface__['data'][0] - root.__array_interface__['data'][0]
  return FileRegions(path, array.shape, array.dtype, offset, array.strides, identity=identity_of(stat))


# ---------------------------------------------------------------------------
# What a site's reader opens
# ---------------------------------------------------------------------------
class ReaderRegions(Regions):
  """
  What the `open_image` of a site's reader returned (qaboard/images.py): it has a shape and a dtype, and gives its values
  by `[rows, columns]` (has_regions), or all of them, once, by `bands()`: arrays of consecutive rows, from the first.
  """
  def __init__(self, image, path):
    self.image = image
    self.shape, self.dtype = tuple(int(n) for n in image.shape), np.dtype(image.dtype)
    self.has_regions, self.has_bands = hasattr(image, '__getitem__'), hasattr(image, 'bands')
    if len(self.shape) not in (2, 3) or not (self.has_regions or self.has_bands):
      raise ValueError(f"The reader opened an image of shape {self.shape} that has neither [rows, columns] nor bands()")
    self.filename = str(path)
    self.chunk_rows = max(1, int(getattr(image, 'chunk_rows', 1)))
    # readers needn't care about threads
    self.lock = threading.Lock()

  def read(self, y0, y1, x0, x1):
    try:
      with self.lock:
        values = np.asarray(self.image[y0:y1, x0:x1])
      return self._checked(values, y1 - y0, x1 - x0)
    except Exception as e:
      raise Unsure(self.filename, str(e)) from e

  def _checked(self, values, height, width):
    if values.shape != (height, width, *self.shape[2:]) or values.dtype != self.dtype:
      raise ValueError(f"The reader gave {values.dtype} values of shape {values.shape} for {height} rows and {width} columns of a {self.dtype} image of shape {self.shape}")
    return values

  def bands(self):
    """(first row, values) of all the bands. Raises when they aren't the whole image: values would be shifted"""
    y = 0
    for values in self.image.bands():
      values = np.asarray(values)
      yield y, self._checked(values, len(values), self.shape[1])
      y += len(values)
      if y > self.shape[0]:
        break
    if y != self.shape[0]:
      raise ValueError(f"The reader gave {y} rows{' or more' if y > self.shape[0] else ''}, the image has {self.shape[0]}")


def of_reader(image, path):
  """What a reader returned: read by regions if we can, else as an array"""
  if not isinstance(image, np.ndarray) and hasattr(image, 'shape') and hasattr(image, 'dtype') and (hasattr(image, '__getitem__') or hasattr(image, 'bands')):
    return ReaderRegions(image, path)
  array = np.asanyarray(image)
  regions = open_memmap(array, path)
  return np.asarray(array) if regions is None else regions


# ---------------------------------------------------------------------------
# Going through whole images
# ---------------------------------------------------------------------------
def chunk_rows(height, width, multiple, *sources) -> int:
  """How many rows to read at once from images, to go through all of them: a multiple of `multiple`, and of their chunks if we can"""
  step = multiple
  for source in sources:
    rows = getattr(source, 'chunk_rows', 1)
    # images cut differently: one of them is decoded twice at some places
    step = math.lcm(step, rows) if math.lcm(step, rows) <= 1024 else max(step, math.ceil(rows / multiple) * multiple)
  row_bytes = max(width * math.prod(source.shape[2:]) * source.dtype.itemsize for source in sources)
  return step * max(1, CHUNK_BYTES // max(1, step * row_bytes))
