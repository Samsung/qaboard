"""
Reading the images of a site's own formats, like raw sensor files. One hook for all that needs their pixels: the
image viewer's values and differences (backend/backend/images.py), the thumbnails of inputs and of folders of them
(thumbnails.py), and the previews that runs send (input_previews.py).

A reader is an entry point in the group "qaboard.images": a module of a package installed next to qaboard (your site
package), on the server and where runs run, with

    EXTENSIONS = {".raw", ".hex"}

    def read_image(path: pathlib.Path):
        return values, metadata    # an array (height, width[, channels]), and a dict that JSON can store (or None)

    [project.entry-points."qaboard.images"]
    my_raws = "my_site.images"

It's asked only for files with its extensions, before the formats QA-Board reads by itself. It raises when it can't read one.
The metadata says what raw values are: sensor.py has the keys we know (CFA, black level, bit depth...).
Import what is slow in `read_image`: `qa` loads the module to know its extensions.

**Big images.** For the value of a pixel, or zoomed in tiles, the server wants a region, not 200 megapixels in memory:
- Values stored as they are (no compression, whole bytes: raws dumped from memory, .npy...): return a memory map,
  `np.memmap(path, dtype='<u2', mode='r', offset=header_bytes, shape=(height, width))`, or any view of it (reshaped,
  cropped, big-endian, transposed, order='F'). Nothing is copied: the server reads the regions it needs from the file, with
  plain reads. Use mode='r': the default, 'r+', needs the right to write. Don't compute on it (`.astype()`, `values << 4`,
  `values.max()` for the metadata...): that reads the whole image, and gives an array in memory.
- Other formats: define `open_image` too, or only it.

    def open_image(path: pathlib.Path):
        return image, metadata    # the same metadata as read_image

  `image` has a `shape`, a `dtype`, and one of these, or both:
  - `image[rows, columns]`, two slices: the array of these values. For formats that find a region without reading what's
    before: packed 10 or 12-bit values, compressed tiles... `image.chunk_rows` can say that rows are stored together by
    that many. One thread at a time calls it.
  - `image.bands()`: a generator of arrays of consecutive rows, from the first to the last. For formats read from start to
    end, like texts: the server writes them in its cache as they come, and never has the whole image in memory.
- An array in memory (`read_image` alone) always works: the whole image is read once, then kept decoded in the server's cache.

**Another type.** The memory map has the file's type, e.g. uint16 where `.astype()` gave int64. The values shown are the
same. Levels scale 16-bit integers from 65535 and wider ones from the bits their values need, unless the metadata has a
`bit_depth`: give it.

Examples to copy, a raw with a sidecar and a text of hexadecimal values: examples/image-readers/ in QA-Board's repository.

**What the server caches** is keyed by the file (its size and date) and by the reader. Two optional names in the module:
- `def other_files(path)`: the paths of the other files the image depends on, e.g. a raw's sidecar with its shape and CFA.
  Without it, a corrected sidecar changes nothing until the raw itself changes. Called for every request: no reads.
- `VERSION`: change it when the values you return change (another type, scale or order), to forget what the previous
  version decoded. Changes of the module itself, and of its package's version, count already.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from functools import lru_cache, partial
from pathlib import Path
from typing import Any, Callable, NamedTuple

from .site_config import ignores_site, site_config, site_entry_points

logger = logging.getLogger(__name__)


class Reader(NamedTuple):
  name: str
  extensions: frozenset[str]
  read: Callable[[Path], tuple[Any, Any]]
  # optional: the image, read by regions or bands (open_image), the files it depends on, and what changes when the values do
  open: Callable[[Path], tuple[Any, Any]] | None = None
  other_files: Callable[[Path], Any] | None = None
  version: str = ''


def clean_extension(extension: str) -> str:
  """'RAW', '.raw' => '.raw'"""
  return '.' + extension.strip().lstrip('.').lower()


def _version_of(entry_point: Any, module: Any) -> str:
  """Changes with the reader: its VERSION, its package's, and the code of its module"""
  distribution = getattr(entry_point, 'dist', None)
  parts = [str(getattr(module, 'VERSION', '')), str(getattr(distribution, 'version', ''))]
  try:
    parts.append(hashlib.sha1(Path(module.__file__).read_bytes()).hexdigest()[:12])
  except (AttributeError, TypeError, OSError):
    pass
  return ' '.join(parts).strip()


def read_all(open_image: Callable[[Path], tuple[Any, Any]], path: Path) -> tuple[Any, Any]:
  """What `read_image` returns, for the readers that have only `open_image`"""
  import numpy as np
  image, metadata = open_image(path)
  if isinstance(image, np.ndarray):
    return image, metadata
  if not hasattr(image, 'bands'):
    return np.asarray(image[0:image.shape[0], 0:image.shape[1]]), metadata
  values, y = np.empty(image.shape, dtype=image.dtype), 0
  for band in image.bands():
    if y + len(band) > len(values):
      raise ValueError(f"The reader gave more rows than the image's {len(values)}")
    values[y:y + len(band)] = band
    y += len(band)
  if y != len(values):
    raise ValueError(f"The reader gave {y} rows, the image has {len(values)}")
  return values, metadata


@lru_cache(maxsize=None)
def site_readers() -> tuple[Reader, ...]:
  """The readers installed here, none with QABOARD_IGNORE_SITE. Those that don't load are skipped."""
  if ignores_site():
    return ()
  readers = []
  for entry_point in site_entry_points("qaboard.images"):
    try:
      module = entry_point.load()
      open_image = getattr(module, 'open_image', None)
      read = module.read_image if open_image is None or hasattr(module, 'read_image') else partial(read_all, open_image)
      readers.append(Reader(entry_point.name, frozenset(map(clean_extension, module.EXTENSIONS)), read, open_image,
                            getattr(module, 'other_files', None), _version_of(entry_point, module)))
    except Exception as e:
      logger.warning("could not load the image reader %s: %s", entry_point.name, e)
  return tuple(readers)


def site_reader(path: str | Path) -> Reader | None:
  """The reader of the file's format, None when no site package has one"""
  extension = os.path.splitext(str(path))[1].lower()
  return next((reader for reader in site_readers() if extension in reader.extensions), None)


def server_extensions(image_servers: Any) -> set[str]:
  """The formats that have their own image server: {"default": "/iiif/2/", "raw,hex": "/iiif/raw/"} => {'.raw', '.hex'}"""
  if not isinstance(image_servers, dict):
    return set()
  return {clean_extension(extension) for key in image_servers if key != 'default' for extension in str(key).split(',') if extension.strip()}


@lru_cache(maxsize=None)
def site_extensions() -> frozenset[str]:
  """
  The formats that are images here, besides the usual ones: those a reader reads, and those the image viewer shows with an
  image server of their own (QABOARD_IMAGE_SERVERS)
  """
  try:
    servers = json.loads(site_config('QABOARD_IMAGE_SERVERS') or '{}')
  except (TypeError, ValueError):
    servers = {}
  return frozenset(server_extensions(servers).union(*(reader.extensions for reader in site_readers())))
