"""
Read images as numpy arrays.

At SIRC we use the (internal) cde package, which also reads raw/hex formats.
Without it, we read common image formats with Pillow, and the images Pillow would cut to 8 bits with others.
With it too: cde reads PNGs and TIFFs with Pillow.
"""
from pathlib import Path

import numpy as np

import logging

logger = logging.getLogger(__name__)

try:
  from cde.image import read_image as cde_read_image, ImageType
except ImportError as e:
  # cde is installed but one of its dependencies isn't: say so, rather than reading raws with Pillow silently
  if e.name not in ('cde', 'cde.image'):
    logger.warning("cde can't be imported (%s): images are read with Pillow, raw formats aren't", e)
  cde_read_image = None
  ImageType = None


# Pillow refuses images above twice Image.MAX_IMAGE_PIXELS (decompression bombs, ~179 megapixels by default): we allow
# our users' big images, e.g. of 200-megapixel sensors. The setting is global: whatever opens images first sets it.
MAX_PIXELS = 400_000_000

def allow_big_images():
  from PIL import Image
  if (Image.MAX_IMAGE_PIXELS or 0) < MAX_PIXELS // 2:
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS // 2


def read_common_image(image_path):
  """(values, {"mode": ...}) of the formats Pillow reads, with all their bits"""
  from PIL import Image, UnidentifiedImageError
  allow_big_images()
  image_path = Path(image_path)
  try:
    with Image.open(image_path) as image:
      if not _cut_by_pillow(image):
        return np.asarray(image), {"mode": image.mode}
      image_format = image.format
  except UnidentifiedImageError:
    # e.g. TIFFs of floats with several channels
    if image_path.suffix.lower() not in ('.tif', '.tiff'):
      raise
    image_format = 'TIFF'
  values = _read_tiff(image_path) if image_format == 'TIFF' else _read_with_ffmpeg(image_path)
  return values, {"mode": _mode_of(values)}


def reader(cde_read=None):
  """read_image, with cde's reader or without: images Pillow would cut to 8 bits are never read by cde"""
  if cde_read is None:
    return read_common_image
  def read_image(image_path):
    # cde reads PNGs and TIFFs with Pillow too
    allow_big_images()
    if _cut_by_pillow_at(image_path):
      return read_common_image(image_path)
    try:
      return cde_read(image_path)
    except Exception:
      # e.g. TIFFs of floats in color, which Pillow doesn't read
      if Path(image_path).suffix.lower() not in ('.tif', '.tiff'):
        raise
      return read_common_image(image_path)
  return read_image


read_image = reader(cde_read_image)


def _cut_by_pillow_at(image_path):
  """Whether the file is a PNG or TIFF that Pillow, so cde, would read with fewer bits than it has"""
  if Path(image_path).suffix.lower() not in ('.png', '.tif', '.tiff'):
    return False
  from PIL import Image
  try:
    with Image.open(image_path) as image:
      return _cut_by_pillow(image)
  except Exception:
    # what Pillow doesn't read, cde may
    return False


def _cut_by_pillow(image):
  """
  Whether Pillow would give the image with fewer bits than the file has: 16-bit RGB(A) or gray+alpha PNGs and TIFFs
  are decoded as 8-bit ("RGB;16B" values in an "RGB" image), and their values look clipped at 255.
  """
  if image.mode.startswith(('I', 'F')):
    return False
  for tile in image.tile or []:
    args = getattr(tile, 'args', None) if hasattr(tile, 'args') else tile[3]
    rawmode = args[0] if isinstance(args, tuple) and args else args
    if isinstance(rawmode, str) and ';16' in rawmode:
      return True
  return False


def _read_tiff(image_path):
  """The first image of a TIFF, with all its bits (tifffile comes with scikit-image)"""
  import tifffile
  return tifffile.imread(image_path, key=0)


# FFmpeg's pixel formats with more than 8 bits, as numpy arrays: (format to ask for, channels)
_FFMPEG_FORMATS = {
  'gray16be': 'gray16le', 'gray16le': 'gray16le',
  'ya16be': 'ya16le', 'ya16le': 'ya16le',
  'rgb48be': 'rgb48le', 'rgb48le': 'rgb48le',
  'rgba64be': 'rgba64le', 'rgba64le': 'rgba64le',
}

def _read_with_ffmpeg(image_path):
  """16-bit PNGs in color, with all their bits: FFmpeg reads them (PyAV bundles it)"""
  from .ffmpeg import open_media, IMAGE_FORMATS
  with open_media(image_path, IMAGE_FORMATS) as container:
    frame = next(container.decode(video=0))
    target = _FFMPEG_FORMATS.get(frame.format.name)
    if target is None:
      raise ValueError(f"Can't read the {frame.format.name} values of {image_path.name}")
    if target == 'ya16le':
      # not a format to_ndarray knows: the plane, as gray and alpha
      plane = frame.reformat(format=target).planes[0]
      row = np.frombuffer(plane, dtype='<u2').reshape(frame.height, plane.line_size // 2)
      return np.ascontiguousarray(row[:, :2 * frame.width].reshape(frame.height, frame.width, 2))
    return frame.to_ndarray(format=target)


def _mode_of(values):
  """Like Pillow's modes, with the bits: RGB;16, LA;16, I;16"""
  channels = values.shape[2] if values.ndim == 3 else 1
  name = {1: 'I', 2: 'LA', 3: 'RGB', 4: 'RGBA'}.get(channels, f'{channels}C')
  if values.dtype.kind == 'f':
    return 'F' if channels == 1 else f'{name};F{8 * values.dtype.itemsize}'
  return f'{name};{8 * values.dtype.itemsize}'
