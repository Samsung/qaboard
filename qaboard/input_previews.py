"""
A small preview of a run's input, for servers that don't read the input's file (in the repository, on the machines
that run only): QA-Board asks for one in its answer to the run's start, the Inputs page shows it.

Made by the site's image readers and thumbnail decoders when they're installed here (thumbnails.py: the server's), else by Pillow for the images it reads; of a folder input (`use_parent_folder`), from the picture that shows it best, sent with
what the folder is, e.g. 240 frames (input_folders.py); nothing for other files. Never fails or delays a run:
`qa run` and `start_run()` send it from a thread (reporting.RunReporter.send_input_preview).
Turned off with `inputs.previews: false` in qaboard.yaml, or QA_INPUT_PREVIEWS=0.
Server side: backend/backend/inputs/previews.py (kept per project, encoded again there).
"""
from __future__ import annotations

import io
import json
import logging
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote

logger = logging.getLogger(__name__)

# what we send: the server makes its sizes from it (at most 1024)
SIZE = 1024
# bigger files aren't opened: decoding them would cost the run memory and time
MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_PIXELS = 400_000_000
TIMEOUT = (5, 20)


def enabled(config: dict[str, Any] | None = None) -> bool:
  if os.environ.get('QA_INPUT_PREVIEWS', '').strip().lower() in ('0', 'false', 'no', 'off'):
    return False
  inputs = (config or {}).get('inputs')
  return not (isinstance(inputs, dict) and inputs.get('previews') is False)


def decode(path: Path):
  """
  A PIL image of the file, or None: the site's decoders first (qaboard/thumbnails.py: the ones the server uses,
  for formats only your site reads), then Pillow. A decoder that raises or returns None lets the next one try.
  """
  from PIL import Image
  from .thumbnails import site_decoders
  for name, decoder in site_decoders():
    try:
      image = decoder(str(path), SIZE)
    except Exception as e:
      logger.debug("the thumbnail decoder %s failed on %s: %s", name, path, e)
      continue
    if image is not None:
      return image
  try:
    image = Image.open(path)
    if image.width * image.height > MAX_PIXELS:
      return None
    # JPEGs decode at a fraction of their size
    image.draft('RGB', (SIZE, SIZE))
    image.load()
    return image
  except Exception as e:
    logger.debug("Pillow doesn't read %s: %s", path, e)
    return None


def reduced(path: Path):
  """A PIL image of the file at most SIZE wide and high, None: not a file, too big, or no decoder reads it"""
  if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
    return None
  image = decode(path)
  if image is not None:
    # reduced first: 16-bit and float images are stretched to their range on what is shown
    image.thumbnail((SIZE, SIZE))
  return image


def make_folder(folder: Path) -> tuple[Any, dict[str, Any] | None]:
  """(the image that shows a folder input or None, what the folder is: `kind`, `count`..., None for what isn't worth saying)"""
  from . import input_folders
  images: dict[str, Any] = {}

  def read(name: str):
    if name not in images:
      images[name] = reduced(folder / name)
    return images[name]

  # one picture, never several side by side: smart search looks at it too
  found, cover = input_folders.choose(input_folders.describe(input_folders.list_folder(folder)), read)
  about = {"kind": found.kind, "count": found.count, "truncated": found.truncated, "each": found.each, "format": found.format}
  return (images[cover], about) if cover else (None, None)


def make(path: str | Path) -> tuple[bytes, dict[str, Any] | None] | None:
  """
  (a JPEG of the file, at most SIZE wide and high, what the folder is when it's one), or None: not a file, too big, or
  no decoder reads it
  """
  path = Path(path)
  try:
    from .thumbnails import to_8bit_rgb
    image, about = make_folder(path) if path.is_dir() else (reduced(path), None)
    if image is None:
      return None
    out = io.BytesIO()
    to_8bit_rgb(image).save(out, format='JPEG', quality=85)
    return out.getvalue(), about
  except Exception as e:
    logger.debug("no preview of %s: %s", path, e)
    return None


def send(server: str, project: str, input_id: int | str, path: str | Path, token: str | None = None) -> bool:
  """Makes the preview and sends it. False when there is none, or the server didn't take it: never raises."""
  try:
    made = make(path)
    if made is None:
      return False
    data, about = made
    from . import http_client
    answer = http_client.request_json(server, f'inputs/{quote(str(input_id), safe="")}/preview', method='PUT', params={"project": project},
                                      data=data, headers={"Content-Type": "image/jpeg", **({"X-QABoard-Folder": json.dumps(about)} if about else {})}, token=token, timeout=TIMEOUT)
    logger.debug("preview of %s: %s", path, answer)
    return bool(answer.get('stored'))
  except Exception as e:
    logger.debug("could not send a preview of %s: %s", path, e)
    return False
