"""
How many images the backend decodes at once, over all its processes: for their values, and for thumbnails of inputs.

A decoded image takes much more memory than its file: a 200-megapixel raw is 1-2 GB, and a small PNG of a flat color can
be as large. uWSGI runs several processes with several threads each: without a limit, enough requests for the values of
different images run the container out of memory. Each decode holds one of a few slots; the others wait their turn, then
give up (Busy: the API answers 503). Images already decoded are read from the disk and need none (api/image.py), nor do
thumbnails already made (thumbnails.py).

A slot is a lock on a file of the container's temporary folder: the system releases it with the process that held it.
The folder is per user: where the web server drops root (UWSGI_UID), the jobs worker, still root, has slots of its own.
"""
import contextlib
import os
import tempfile
import time
from pathlib import Path

try:
  import fcntl
except ImportError: # not on Linux
  fcntl = None


class Busy(Exception):
  """Too many images are being decoded: try again later"""


# Decodes at once: of images below images.BIG_PIXELS, of the others, and for thumbnails
SLOTS = {
  'image': max(1, int(os.environ.get('QABOARD_IMAGE_DECODES', '8'))),
  'big': max(1, int(os.environ.get('QABOARD_BIG_IMAGE_DECODES', '2'))),
  'thumbnail': max(1, int(os.environ.get('QABOARD_THUMBNAIL_DECODES', '4'))),
}
WAIT_S = 15.0
POLL_S = 0.05


def slots_dir() -> Path:
  # not in the data folder: replicas can share it, and each has its own memory
  folder = Path(tempfile.gettempdir()) / f"qaboard-decodes-{os.getuid()}"
  folder.mkdir(mode=0o700, exist_ok=True)
  return folder


@contextlib.contextmanager
def slot(kind: str, deadline: float):
  """Holds a slot of the kind ('image', 'big' or 'thumbnail'). Raises Busy when none is free by `deadline` (time.monotonic())"""
  if fcntl is None:
    yield
    return
  files = [open(slots_dir() / f"{kind}-{index}.lock", 'a') for index in range(SLOTS[kind])]
  try:
    while not any(_locked(file) for file in files):
      if time.monotonic() >= deadline:
        raise Busy("The server is busy reading other images: try again in a few seconds.")
      time.sleep(POLL_S)
    yield
  finally:
    # closing a file releases its lock
    for file in files:
      file.close()


def _locked(file) -> bool:
  assert fcntl is not None  # slot() takes none without it
  try:
    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return True
  except BlockingIOError:
    return False
