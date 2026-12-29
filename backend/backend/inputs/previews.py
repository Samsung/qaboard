"""
Previews of inputs that `qa` sends: for inputs whose file the server doesn't read (in the repository, on the
machines that run only, in a storage it doesn't mount), the Inputs page shows what the run's side made of them.

- The server asks: its answer to a run that starts says `input_preview` when it has no file and no preview
  (`wanted`). `qa` and the SDK then make a small image if they can and send it (qaboard/input_previews.py).
- Per (project, input): a project's previews are shown in that project only. Inputs can be shared by projects whose
  people don't read the same files (backend/inputs/scopes.py): a preview is content of the file.
- What is sent is decoded and encoded again here (Pillow: JPEG, PNG or WebP, at most MAX_BYTES and MAX_PIXELS), at
  SIZES: the server never serves bytes a client chose.
- For a folder input, the run also says what the folder is (`X-QABoard-Folder`, clean_folder): "240 frames" on its tile.
- Kept in the thumbnails' folder (backend/thumbnails.py DiskCache), under its cap, the least recently used pruned
  first: a preview that was pruned is asked again by the next run of its input. Without that folder, no previews.
"""
import hashlib
import io
import json
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

MAX_BYTES = 2 * 1024 * 1024
# what clients send is small already: nothing like the inputs themselves
MAX_PIXELS = 4096 * 4096
FORMATS = ('JPEG', 'PNG', 'WEBP')
# the grid's, and the viewer's
SIZES = (256, 1024)
# next to them, what a folder input is
FOLDER = 0


class InvalidPreview(ValueError):
  pass


def enabled() -> bool:
  from ..settings import setting
  return bool(setting('inputs.previews'))


def _file(cache, project_id: str, input_id: int, size: int) -> Path:
  digest = hashlib.sha1(f"preview|{project_id}|{input_id}|{size}".encode()).hexdigest()
  return cache.root / digest[:2] / f"{digest}.jpg"


def stored_size(size: int) -> int:
  return next((s for s in SIZES if size <= s), SIZES[-1])


def get(project_id: str, input_id: int, size: int = SIZES[0]) -> Optional[bytes]:
  """The project's preview of the input, a JPEG at most `size` wide and high (as stored: 256 or 1024), or None"""
  from ..thumbnails import disk_cache
  cache = disk_cache()
  if cache is None:
    return None
  hit, data = cache.get(_file(cache, project_id, input_id, stored_size(size)))
  return data if hit and isinstance(data, bytes) else None


def exists(project_id: str, input_id: int) -> bool:
  from ..thumbnails import disk_cache
  cache = disk_cache()
  return cache is not None and _file(cache, project_id, input_id, SIZES[0]).is_file()


def server_reads(database, path) -> bool:
  """Whether the server has the input's file: it makes its thumbnails itself then"""
  import os
  from .collections import input_file
  from .. import bucket_inputs
  absolute = input_file(database, path)
  if absolute is not None and bucket_inputs.is_virtual(absolute):
    # in a bucket connected for inputs: read from there (not checked here: a request per run that starts)
    return True
  # a folder input too (inputs/folders.py)
  return absolute is not None and os.path.exists(absolute)


def wanted(project_id: str, test_input) -> bool:
  """Whether the run's side should send a preview of its input. Never raises: runs don't fail for a preview."""
  try:
    from ..thumbnails import disk_cache
    if not enabled() or disk_cache() is None:
      return False
    return not server_reads(test_input.database, test_input.path) and not exists(project_id, test_input.id)
  except Exception as e:
    logger.warning("could not tell whether the input %s needs a preview: %s", getattr(test_input, 'id', None), e)
    return False


def encode(data: bytes) -> dict:
  """{size: JPEG bytes} of an image a client sent. Raises InvalidPreview with a sentence for people."""
  from PIL import Image
  if len(data) > MAX_BYTES:
    raise InvalidPreview(f"Previews are at most {MAX_BYTES // 1024 // 1024} MB.")
  try:
    with Image.open(io.BytesIO(data), formats=FORMATS) as image:
      if image.width * image.height > MAX_PIXELS:
        raise InvalidPreview(f"Previews are at most {MAX_PIXELS // 1_000_000} megapixels.")
      image.load()
      # the first frame, without transparency, profiles or metadata
      image = image.convert('RGB')
  except InvalidPreview:
    raise
  except Exception:
    raise InvalidPreview("Send the preview as a JPEG, PNG or WebP image.")
  encoded = {}
  for size in SIZES:
    resized = image.copy()
    resized.thumbnail((size, size))
    out = io.BytesIO()
    resized.save(out, format='JPEG', quality=85, optimize=True)
    encoded[size] = out.getvalue()
  return encoded


def clean_folder(header: Optional[str]) -> Optional[dict]:
  """What a run says a folder input is, for the web app (input_folders.Shown.info): only what we know. None when it's nothing, or wrong"""
  from qaboard.input_folders import CAMERAS, FOLDERS, IMAGES, SEQUENCE, VIDEOS, VIEWS
  if not header or len(header) > 1000:
    return None
  try:
    sent = json.loads(header)
    kind, count, each = sent['kind'], sent['count'], sent.get('each') or 0
    if kind not in (SEQUENCE, CAMERAS, VIEWS, FOLDERS, IMAGES, VIDEOS) or type(count) is not int or type(each) is not int:
      return None
    return {"kind": kind, "count": max(0, min(count, 10 ** 7)), **({"truncated": True} if sent.get('truncated') is True else {}),
            **({"each": min(each, 10 ** 7)} if each > 0 else {}), **({"format": str(sent['format'])[:10]} if sent.get('format') else {}), "frames": []}
  except (ValueError, KeyError, TypeError, AttributeError):
    return None


def folder_of(project_id: str, input_id: int) -> Optional[dict]:
  """What the run that sent the preview says the folder input is, or None"""
  from ..thumbnails import disk_cache
  cache = disk_cache()
  hit, data = cache.get(_file(cache, project_id, input_id, FOLDER)) if cache is not None else (False, None)
  return json.loads(data) if hit and isinstance(data, bytes) else None


def store(project_id: str, input_id: int, data: bytes, folder: Optional[dict] = None) -> bool:
  """Keeps the preview. False when the server keeps none (no thumbnails folder). Raises InvalidPreview."""
  from ..thumbnails import disk_cache
  cache = disk_cache()
  if cache is None:
    return False
  for size, jpeg in encode(data).items():
    cache.put(_file(cache, project_id, input_id, size), jpeg)
  if folder is not None:
    cache.put(_file(cache, project_id, input_id, FOLDER), json.dumps(folder).encode())
  return True
