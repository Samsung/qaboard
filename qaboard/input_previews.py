"""
A small preview of a run's input, for servers that don't read the input's file (in the repository, on the machines
that run only): QA-Board asks for one in its answer to the run's start, the Inputs page shows it.

Made by the site's thumbnail decoders when they're installed here (thumbnails.py: the server's, for raw formats),
else by Pillow for the images it reads; nothing for other files. Never fails or delays a run:
`qa run` and `start_run()` send it from a thread (reporting.RunReporter.send_input_preview).
Turned off with `inputs.previews: false` in qaboard.yaml, or QA_INPUT_PREVIEWS=0.
Server side: backend/backend/input_previews.py (kept per project, encoded again there).
"""
from __future__ import annotations

import io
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


def make(path: str | Path) -> bytes | None:
  """A JPEG of the file, at most SIZE wide and high, or None: not a file, too big, or no decoder reads it"""
  path = Path(path)
  try:
    if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
      return None
    from .thumbnails import to_8bit_rgb
    image = decode(path)
    if image is None:
      return None
    # reduced first: 16-bit and float images are stretched to their range on what is shown
    image.thumbnail((SIZE, SIZE))
    out = io.BytesIO()
    to_8bit_rgb(image).save(out, format='JPEG', quality=85)
    return out.getvalue()
  except Exception as e:
    logger.debug("no preview of %s: %s", path, e)
    return None


def send(server: str, project: str, input_id: int | str, path: str | Path, token: str | None = None) -> bool:
  """Makes the preview and sends it. False when there is none, or the server didn't take it: never raises."""
  try:
    data = make(path)
    if data is None:
      return False
    from . import http_client
    answer = http_client.request_json(server, f'inputs/{quote(str(input_id), safe="")}/preview', method='PUT', params={"project": project},
                                      data=data, headers={"Content-Type": "image/jpeg"}, token=token, timeout=TIMEOUT)
    logger.debug("preview of %s: %s", path, answer)
    return bool(answer.get('stored'))
  except Exception as e:
    logger.debug("could not send a preview of %s: %s", path, e)
    return False
