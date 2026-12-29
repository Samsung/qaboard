"""
Images for thumbnails and previews of inputs, shared by the server (backend/backend/thumbnails.py) and by runs
(input_previews.py): what a site installs for its own formats, and how pixel values become an image.

Images need nothing here: the site's readers (images.py, the group "qaboard.images") give their values, and `from_pixels`
makes the picture. For files that aren't images (point clouds, meshes...), a site draws them with a decoder: an entry
point in the group "qaboard.thumbnails", in a package installed next to qaboard, on the server and where runs run:

    def thumbnail(abs_path: str, size: int) -> Optional[PIL.Image.Image]:
        # None (or raising) when it doesn't read this file: the next decoder tries.

    [project.entry-points."qaboard.thumbnails"]
    clouds = "my_site_package.thumbnails:thumbnail"
"""
from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from .images import Reader, site_readers
from .site_config import site_entry_points

logger = logging.getLogger(__name__)


@lru_cache(maxsize=None)
def site_decoders() -> tuple[tuple[str, Callable[..., Any]], ...]:
  """((name, callable), ...): the decoders installed here, then the images' readers. Those that don't load are skipped."""
  decoders = []
  for entry_point in site_entry_points("qaboard.thumbnails"):
    try:
      decoders.append((entry_point.name, entry_point.load()))
    except Exception as e:
      logger.warning("could not load the thumbnail decoder %s: %s", entry_point.name, e)
  return (*decoders, *((reader.name, _decoder_of(reader)) for reader in site_readers()))


def _decoder_of(reader: Reader) -> Callable[..., Any]:
  def decoder(path: str, size: int):
    if Path(path).suffix.lower() not in reader.extensions:
      return None
    return from_pixels(*reader.read(Path(path)), size)
  return decoder


def to_8bit_rgb(image):
  """RGB for JPEG: 16-bit and float images are stretched to their range, transparency goes on white"""
  from PIL import Image
  if image.mode in ('I;16', 'I;16B', 'I;16L', 'I', 'F'):
    import numpy as np
    pixels = np.asarray(image, dtype=np.float32)
    finite = pixels[np.isfinite(pixels)]
    low, high = (float(finite.min()), float(finite.max())) if finite.size else (0.0, 1.0)
    scaled = (np.clip((np.nan_to_num(pixels, nan=low) - low) / ((high - low) or 1.0), 0, 1) * 255).astype(np.uint8)
    image = Image.fromarray(scaled, mode='L')
  if image.mode in ('RGBA', 'LA', 'PA') or (image.mode == 'P' and 'transparency' in image.info):
    image = image.convert('RGBA')
    background = Image.new('RGB', image.size, (255, 255, 255))
    background.paste(image, mask=image.getchannel('A'))
    return background
  return image.convert('RGB') if image.mode != 'RGB' else image


def _stretch(values, low=None, gamma: float = 1.0):
  """uint8 values: from `low` (else the 0.5th percentile) to the 99.5th percentile, hot pixels and NaNs ignored"""
  import numpy as np
  finite = values[np.isfinite(values)]
  if not finite.size:
    return np.zeros(values.shape, dtype=np.uint8)
  low = float(np.percentile(finite, 0.5)) if low is None else float(low)
  high = float(np.percentile(finite, 99.5))
  if high <= low:
    high = max(float(finite.max()), low + 1.0)
  scaled = np.clip((np.nan_to_num(values, nan=low) - low) / (high - low), 0, 1)
  if gamma != 1.0:
    scaled = scaled ** gamma
  return (scaled * 255 + 0.5).astype(np.uint8)


def from_pixels(pixels, meta=None, size: int = 256):
  """
  An 8-bit PIL image, about 2*size pixels wide, from pixel values (numpy-like) and their reader's metadata (images.py). None
  when the values aren't an image. Its `info['qaboard_size']` is the values' size (width, height): the server records it as
  the input's size, which annotations are drawn in.
  - 8-bit values are shown as they are (gray, RGB or RGBA).
  - Other 3-channel values are stretched to their range.
  - Other 2D values are raw sensor data: averaged over each period of their color filter array (CFA), so the mosaic
    doesn't show. With a CFA the metadata describes (sensor.sensor_info), the colors are kept, white-balanced with the
    gray world; else they're gray. From the black level (else the 0.5th percentile) to the 99.5th percentile, with a
    gamma of 1/2.2: raw values are linear.
  Only the values shown are read: the image is subsampled before any computation.
  """
  import numpy as np
  array = np.asarray(pixels)
  if array.ndim == 3 and array.shape[2] == 1:
    array = array[:, :, 0]
  if array.size == 0 or array.ndim not in (2, 3) or (array.ndim == 3 and array.shape[2] not in (3, 4)):
    return None
  image = _from_array(array, meta, size)
  if image is not None:
    image.info['qaboard_size'] = (int(array.shape[1]), int(array.shape[0]))
  return image


def _from_array(array, meta, size: int):
  import numpy as np
  from PIL import Image
  from .sensor import sensor_info
  height, width = array.shape[:2]

  if array.ndim == 3 or array.dtype == np.uint8:
    step = max(1, max(height, width) // (2 * size))
    shown = array[::step, ::step]
    if shown.dtype != np.uint8:
      shown = _stretch(shown[:, :, :3].astype(np.float32))
    return Image.fromarray(np.ascontiguousarray(shown))

  sensor = sensor_info(meta) or {}
  cfa = None if sensor.get('mono') else sensor.get('cfa')
  # one CFA period: 2x2 cells of `block` pixels. Unknown CFA: 2x2 pixels, Bayer's (mono images are barely blurred)
  block = cfa['block'] if cfa else 1
  period = 1 if sensor.get('mono') else 2 * block
  rows, columns = height // period, width // period
  if not rows or not columns:
    return None
  periods = array[:rows * period, :columns * period].reshape(rows, period, columns, period)
  step = max(1, max(rows, columns) // (2 * size))
  periods = periods[::step, :, ::step, :]
  black = sensor.get('black_level')

  if not cfa:
    gray = periods.mean(axis=(1, 3), dtype=np.float32)
    return Image.fromarray(_stretch(gray, black, 1 / 2.2))

  channels = {'R': [], 'G': [], 'B': []}
  for index, color in enumerate(cfa['pattern']):
    i, j = divmod(index, 2)
    channels[color].append(periods[:, i * block:(i + 1) * block, :, j * block:(j + 1) * block].mean(axis=(1, 3), dtype=np.float32))
  rgb = np.stack([np.mean(channels[color], axis=0) for color in 'RGB'], axis=-1)
  if black is not None:
    rgb = rgb - float(black)
  # gray world: the channels' means are made equal to green's
  means = [float(np.nanmean(rgb[:, :, c])) for c in range(3)]
  if all(np.isfinite(m) and m > 0 for m in means):
    rgb = rgb * np.clip(np.array([means[1] / m for m in means], dtype=np.float32), 0.25, 4)
  return Image.fromarray(_stretch(rgb, 0 if black is not None else None, 1 / 2.2))
