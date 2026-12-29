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
"""
from __future__ import annotations

import json
import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, NamedTuple

from .site_config import ignores_site, site_config, site_entry_points

logger = logging.getLogger(__name__)


class Reader(NamedTuple):
  name: str
  extensions: frozenset[str]
  read: Callable[[Path], tuple[Any, Any]]


def clean_extension(extension: str) -> str:
  """'RAW', '.raw' => '.raw'"""
  return '.' + extension.strip().lstrip('.').lower()


@lru_cache(maxsize=None)
def site_readers() -> tuple[Reader, ...]:
  """The readers installed here, none with QABOARD_IGNORE_SITE. Those that don't load are skipped."""
  if ignores_site():
    return ()
  readers = []
  for entry_point in site_entry_points("qaboard.images"):
    try:
      module = entry_point.load()
      readers.append(Reader(entry_point.name, frozenset(map(clean_extension, module.EXTENSIONS)), module.read_image))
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
