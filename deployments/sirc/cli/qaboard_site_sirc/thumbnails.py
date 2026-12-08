"""
Thumbnails of SIRC's raw images, for QA-Board's Inputs tab and collections: a decoder of the "qaboard.thumbnails"
entry point group (backend/backend/thumbnails.py). The server tries it first, and keeps what it makes on its disk.

It reads .raw and .hex with cde, like the image viewer's pixel values (backend/backend/images.py), and leaves the
other formats to Pillow and PyAV, which read them faster. It runs where cde is installed: in the server's image, and
where runs run, for the previews they send of inputs the server doesn't read (qaboard/input_previews.py).
"""
from pathlib import Path

EXTENSIONS = {'.raw', '.hex'}


def thumbnail(abs_path: str, size: int):
  """A PIL image of the file (bigger than size: the server downscales it), or None when it's not a cde format"""
  if Path(abs_path).suffix.lower() not in EXTENSIONS:
    return None
  from cde.image import read_image
  from qaboard.thumbnails import from_pixels
  pixels, meta = read_image(Path(abs_path))
  return from_pixels(pixels, meta, size)
