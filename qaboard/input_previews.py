"""
A small preview of a run's input, for servers that don't read the input's file (in the repository, on the machines
that run only): QA-Board asks for one in its answer to the run's start, the Inputs page shows it.

Made with Pillow when it is installed and reads the file (images); nothing otherwise. Never fails or delays a run:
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


def make(path: str | Path) -> bytes | None:
  """A JPEG of the file, at most SIZE wide and high, or None: not a file, not an image Pillow reads, too big"""
  path = Path(path)
  try:
    if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
      return None
    from PIL import Image
  except (OSError, ImportError):
    return None
  try:
    with Image.open(path) as image:
      if image.width * image.height > MAX_PIXELS:
        return None
      # JPEGs decode at a fraction of their size
      image.draft('RGB', (SIZE, SIZE))
      image.thumbnail((SIZE, SIZE))
      if image.mode in ('I;16', 'I;16B', 'I;16L', 'I', 'F'):
        # more than 8 bits: scaled to what the image uses, not clipped
        low, high = (float(v) if isinstance(v, (int, float)) else 0.0 for v in image.getextrema())  # one band: (min, max)
        scale = 255.0 / (high - low) if high > low else 1.0
        image = image.point(lambda v: (v - low) * scale).convert('L')
      out = io.BytesIO()
      image.convert('RGB').save(out, format='JPEG', quality=85)
      return out.getvalue()
  except Exception as e:
    logger.debug("no preview of %s: %s", path, e)
    return None


def send(server: str, project: str, input_id: int, path: str | Path, token: str | None = None) -> bool:
  """Makes the preview and sends it. False when there is none, or the server didn't take it: never raises."""
  try:
    data = make(path)
    if data is None:
      return False
    from . import http_client
    answer = http_client.request_json(server, f'inputs/{int(input_id)}/preview', method='PUT', params={"project": project},
                                      data=data, headers={"Content-Type": "image/jpeg"}, token=token, timeout=TIMEOUT)
    logger.debug("preview of %s: %s", path, answer)
    return bool(answer.get('stored'))
  except Exception as e:
    logger.debug("could not send a preview of %s: %s", path, e)
    return False
