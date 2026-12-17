"""
Tiles the image viewer draws from the images' own values (16-bit, float, raw...), not from their 8-bit display.

The viewer shows images with tiles of the image server, in 8 bits: changes smaller than a displayed step don't show,
and adjusting their display (brightness, contrast, gamma) stretches those 8 bits. Here, from the values:
- levels: a tile of one image, with its exposure, gamma, brightness and contrast applied in floating point, then in
  8 bits;
- diff: a tile of the difference of two images' values, per channel, in each cell, coded in 8 bits (see
  encode_differences). Any difference shows, even of one value of a 16-bit image. Zoomed out, a cell covers many
  pixels: it keeps the largest of their differences (`max`, the default: one changed pixel shows at any zoom), or
  their root mean square (`rms`) or mean (`mean`), for differences like noise, where the largest lights up every
  cell (AGGREGATIONS). A cell with any difference never reads as none.

Tiles are TILE x TILE cells; at scale s (a power of 2), a cell is s x s pixels of the image. The viewer asks only for
the tiles it shows. Zoomed out, a tile covers many pixels: from scale CACHED_SCALE, tiles come from a reduced copy of
the image (or of the difference), made once with one pass over the image and kept on disk (see api/image.py).

The 0-255 scale of the values is the display's (display_scale): what the image server and the browsers show, so that
the viewer can show its own rendering of the 8-bit tiles until these arrive, and the two look the same.
Change together: webapp/src/image-viewer/serverTiles.js decodes the differences, and applies the levels like
adjustments.js' SVG filter.
"""
import io
import math
import os
import zlib
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .image_diff import _bands, _pad_to, block_reduce


TILE = 256
# the reduced copies kept on disk: tiles at this scale or more come from them
CACHED_SCALE = 16
MAX_SCALE = 2 ** 12

# Differences are coded in 8 bits, on a log scale: 0 is no difference at all, then STEPS_PER_OCTAVE codes per doubling
# from DIFF_MIN (half a step of 16-bit values, in the 0-255 display scale) up to about 500. NaN against a number is 255.
DIFF_MIN = 255 / 65535 / 2
STEPS_PER_OCTAVE = 14

# What a cell of a difference tile keeps of its pixels' differences |d|, per channel: the largest, sqrt(mean(d^2)), or
# mean(|d|). The same at scale 1, where a cell is a pixel.
AGGREGATIONS = ('max', 'rms', 'mean')

CHANNELS = ('rgb', 'r', 'g', 'b', 'luma')
_CHANNEL_ROWS = {
  'r': (1, 0, 0),
  'g': (0, 1, 0),
  'b': (0, 0, 1),
  'luma': (0.299, 0.587, 0.114),
}


def display_scale(image, bits=None):
  """
  What to multiply the values with, to get the 0-255 the viewer displays, or None for values it can't show.
  16-bit images: the image server sends them as they are, browsers keep their high byte (gray PNGs: v // 256), the
  image server's TIFFs round (v / 257): 255 / 65535 is within a step of both.
  bits: the values' bit depth, when their reader says it (raw images: sensor_info's bit_depth), e.g. 10-bit values in
  64-bit integers. Without it, integers of more than 16 bits are taken to use the fewest usual bits holding their values.
  """
  dtype = image.dtype
  if bits and dtype.kind in 'ui':
    return 255.0 / (2 ** bits - 1)
  if dtype == np.bool_:
    return 255.0
  if dtype in (np.uint8, np.int8):
    return 1.0
  if dtype in (np.uint16, np.int16):
    return 255.0 / 65535
  if dtype.kind in 'ui':
    # e.g. raw images read in 64 bits. Reading every 16th row of a big image on disk takes a while: once per file
    return _once_per_file(image, lambda sample: 255.0 / (2 ** _bits_holding(sample) - 1))
  if np.issubdtype(dtype, np.floating):
    # floats: 0-1, or already 0-255
    def from_sample(sample):
      sample = sample.astype(np.float32, copy=False)
      top = float(np.nanmax(sample)) if sample.size and not np.isnan(sample).all() else 0.0
      return 255.0 if top <= 1.0 else 1.0
    return _once_per_file(image, from_sample)
  return None


# the bit depths of sensors and of image formats
USUAL_BITS = (8, 10, 12, 14, 16, 20, 24, 32, 64)

def _bits_holding(values):
  top = int(values.max()) if values.size else 0
  return next((bits for bits in USUAL_BITS if top < 2 ** bits), 64)


_scales_of_files = {}

def _once_per_file(image, from_sample):
  """from_sample(every 16th value of every 16th row), remembered for images read from a file (memory maps)"""
  key = _file_of(image)
  if key is not None and key in _scales_of_files:
    return _scales_of_files[key]
  factor = from_sample(np.asarray(image[::16, ::16]))
  if key is not None:
    _scales_of_files[key] = factor
    while len(_scales_of_files) > 64:
      del _scales_of_files[next(iter(_scales_of_files))]
  return factor


def _file_of(image):
  """What says an image read from a file (a memory map) is the same: its file, when it changed, its shape and type"""
  filename = getattr(image, 'filename', None)
  if not filename:
    return None
  try:
    changed = os.stat(filename).st_mtime_ns
  except OSError:
    return None
  return filename, changed, image.shape, str(image.dtype)


def channel_count(image):
  return 1 if image.ndim == 2 else image.shape[2]


def _color_channels(values):
  """The channels shown as colors, without converting them: RGB, or gray (h x w x 1, broadcast to RGB). No alpha."""
  if values.ndim == 2:
    return values[:, :, None]
  return values[:, :, :1] if values.shape[2] <= 2 else values[:, :, :3]


def rgb(values, scale):
  """Values (h x w, or h x w x 1-4 channels) as float32 RGB in the 0-255 display scale: gray in each color, no alpha"""
  values = np.asarray(_color_channels(values), dtype=np.float32)
  if scale != 1:
    values = values * np.float32(scale)
  return np.broadcast_to(values, (*values.shape[:2], 3)) if values.shape[2] == 1 else values


def check_channels(*images):
  for image in images:
    count = channel_count(image)
    if not 1 <= count <= 4:
      raise ValueError(f"Images with {count} channels can't be shown")


# --- Tiles ---

def tile_region(shape, scale, tx, ty):
  """The pixels (x0, y0, x1, y1) of the tile (tx, ty) at `scale`, cut at the image's edges. Raises outside the image."""
  if scale < 1 or scale > MAX_SCALE or scale & (scale - 1):
    raise ValueError(f"The scale is a power of 2, from 1 to {MAX_SCALE}")
  height, width = shape[:2]
  side = TILE * scale
  x0, y0 = tx * side, ty * side
  if tx < 0 or ty < 0 or x0 >= width or y0 >= height:
    raise ValueError(f"The tile ({tx}, {ty}) at scale {scale} is outside the {width}x{height} image")
  return x0, y0, min(width, x0 + side), min(height, y0 + side)


def _from_level(level, region, scale, func):
  """The cells of a region at `scale` from a reduced copy at CACHED_SCALE"""
  x0, y0, x1, y1 = region
  c = CACHED_SCALE
  part = np.asarray(level[y0 // c:math.ceil(y1 / c), x0 // c:math.ceil(x1 / c)])
  return block_reduce(part, scale // c, func)


# --- Levels: brightness, contrast and gamma ---

def apply_tone(values_rgb, channel='rgb', exposure=0.0, gamma=1.0, brightness=0.0, contrast=1.0):
  """
  Exposure (a gain of 2^exposure), gamma, brightness and contrast, on RGB values in the 0-255 display scale (float), to
  8 bits: like the viewer's SVG filter (adjustments.js), in its order (a channel, exposure, gamma, then brightness and
  contrast), clipping to 0-1 after each step as SVG filters do, without their rounding.
  """
  c = values_rgb / np.float32(255)
  if channel != 'rgb':
    row = np.asarray(_CHANNEL_ROWS[channel], dtype=np.float32)
    gray = c @ row
    c = np.repeat(gray[:, :, None], 3, axis=2)
  if exposure != 0:
    c = np.clip(c * np.float32(2.0 ** exposure), 0, 1)
  if gamma != 1:
    c = np.power(np.clip(c, 0, 1), np.float32(1 / gamma))
  if brightness != 0 or contrast != 1:
    c = c * np.float32(contrast) + np.float32(0.5 - 0.5 * contrast + brightness / 255)
  return (np.clip(c, 0, 1) * 255 + 0.5).astype(np.uint8)


# The whole images' reduced copies are computed by bands of rows in threads (numpy releases the GIL): ~4 times faster
# on 4 cores, e.g. 0.5 s instead of 2 s for the differences of two 200-megapixel 16-bit images
LEVEL_THREADS = min(4, os.cpu_count() or 1)

def _by_bands(height, width, reduce):
  """reduce(start, stop) of each band of rows of a whole image, concatenated"""
  bands = list(_bands(height, width, CACHED_SCALE))
  if LEVEL_THREADS < 2 or len(bands) < 2:
    return np.concatenate([reduce(start, stop) for start, stop in bands])
  with ThreadPoolExecutor(LEVEL_THREADS) as pool:
    return np.concatenate(list(pool.map(lambda band: reduce(*band), bands)))


def mean_level(image):
  """The image's values averaged down by CACHED_SCALE, as float32 (h x w, or h x w x channels)"""
  height, width = image.shape[:2]
  level = _by_bands(height, width, lambda start, stop: block_reduce(np.asarray(image[start:stop]), CACHED_SCALE, np.mean))
  return level.astype(np.float32, copy=False)


def levels_tile(image, scale, tx, ty, tone, level=None, bits=None):
  """
  The tile (tx, ty) at `scale` of the image with `tone` (apply_tone's arguments) applied: uint8, h x w x 3.
  level: mean_level(image), for scales from CACHED_SCALE; else (or None) from the image. bits: see display_scale.
  """
  factor = display_scale(image, bits)
  if factor is None:
    raise ValueError(f"Values of type {image.dtype} can't be shown")
  check_channels(image)
  region = tile_region(image.shape, scale, tx, ty)
  if scale >= CACHED_SCALE and level is not None:
    cells = _from_level(level, region, scale, np.mean)
  else:
    x0, y0, x1, y1 = region
    cells = block_reduce(np.asarray(image[y0:y1, x0:x1]), scale, np.mean)
  return apply_tone(rgb(cells, factor), **tone)


def png(pixels, compress_level=1):
  """PNG bytes, fast to make: the tiles of a view are asked for at once, each time levels change"""
  from PIL import Image
  buffer = io.BytesIO()
  Image.fromarray(pixels).save(buffer, 'PNG', compress_level=compress_level)
  return buffer.getvalue()


# --- Differences ---

def encode_differences(differences):
  """|differences| (float, 0-255 display scale) in 8 bits: 0 for none, then a log scale (DIFF_MIN, STEPS_PER_OCTAVE)"""
  d = np.asarray(differences, dtype=np.float32)
  codes = np.zeros(d.shape, dtype=np.uint8)
  some = d > 0
  if some.any():
    steps = 1 + np.rint(STEPS_PER_OCTAVE * np.log2(np.maximum(d[some], np.float32(DIFF_MIN)) / np.float32(DIFF_MIN)))
    codes[some] = np.clip(steps, 1, 255).astype(np.uint8)
  return codes


def decode_differences(codes):
  """The differences that encode_differences coded, within half a step (2.5%), as float32"""
  codes = np.asarray(codes)
  return np.where(codes == 0, 0, DIFF_MIN * np.exp2((codes.astype(np.float32) - 1) / STEPS_PER_OCTAVE)).astype(np.float32)


def differences(a, b, scale_a, scale_b):
  """|a - b| per RGB channel (float32, 0-255 display scale); NaN against a number is infinite, NaN against NaN none"""
  ca, cb = rgb(a, scale_a), rgb(b, scale_b)
  d = np.abs(ca - cb)
  if np.isnan(d).any():
    both = np.isnan(ca) & np.isnan(cb)
    d = np.where(both, 0, np.where(np.isnan(d), np.inf, d)).astype(np.float32)
  return d


def check_pair(a, b, bits=(None, None)):
  """The display scales of two images to compare, or raises. bits: of each, see display_scale"""
  if a.shape[:2] != b.shape[:2]:
    (h1, w1), (h2, w2) = a.shape[:2], b.shape[:2]
    raise ValueError(f"The images have different sizes: {w1}x{h1} and {w2}x{h2}")
  check_channels(a, b)
  scales = display_scale(a, bits[0]), display_scale(b, bits[1])
  if None in scales:
    raise ValueError(f"Values of type {a.dtype if scales[0] is None else b.dtype} can't be compared")
  return scales


def _integer_differences(a, b):
  """|a - b| per RGB channel of two images of the same integer type, in that type (no overflow, no conversion)"""
  ca, cb = _color_channels(a), _color_channels(b)
  d = np.maximum(ca, cb) - np.minimum(ca, cb)
  if d.dtype.kind == 'i':
    d = d.view(np.dtype(f'u{d.dtype.itemsize}'))
  return np.broadcast_to(d, (*d.shape[:2], 3)) if d.shape[2] == 1 else d


def check_aggregation(aggregation):
  if aggregation not in AGGREGATIONS:
    raise ValueError(f"aggregation is one of {', '.join(AGGREGATIONS)}, not {aggregation!r}")
  return aggregation


def _counts(size, factor):
  """How many of the `size` pixels along an axis each cell of `factor` holds: fewer in the last, at the image's edge"""
  return np.minimum(factor, size - factor * np.arange(math.ceil(size / factor))).astype(np.float64)


def _block_sums(array, factor):
  """The sum (float64) of each factor x factor block of the first two axes, cut at the edges. Rows first: see block_reduce"""
  array = _pad_to(array, factor, 'constant')
  h, w = array.shape[0] // factor, array.shape[1] // factor
  rest = array.shape[2:]
  rows = array.reshape(h, factor, w * factor, *rest).sum(axis=1, dtype=np.float64)
  return rows.reshape(h, w, factor, *rest).sum(axis=2)


def _mean_of_cells(sums, height, width, factor):
  """Sums of cells of factor x factor pixels of a height x width region, over the pixels each has"""
  counts = _counts(height, factor)[:, None] * _counts(width, factor)[None, :]
  return sums / counts[:, :, None]


def _cell_differences(a, b, region, scale, scales, aggregation='max'):
  """
  What each cell (scale x scale pixels) of a region keeps of its pixels' |a - b|, per channel (see AGGREGATIONS), as
  float32 in the 0-255 display scale, by bands of rows. Cells at the image's edges average the pixels they have.
  """
  x0, y0, x1, y1 = region
  width = x1 - x0
  # same integer type: subtracted and reduced as they are, scaled once reduced (the largest scaled is the scaled
  # largest, and so are the mean and the root mean square)
  as_integers = a.dtype == b.dtype and a.dtype.kind in 'ui' and scales[0] == scales[1]
  if scale == 1:
    # a cell is a pixel: its difference, whatever the aggregation
    aggregation = 'max'

  def reduce(start, stop):
    band_a, band_b = np.asarray(a[y0 + start:y0 + stop, x0:x1]), np.asarray(b[y0 + start:y0 + stop, x0:x1])
    if as_integers:
      d = np.ascontiguousarray(_integer_differences(band_a, band_b))
      factor = np.float32(scales[0])
    else:
      d = np.ascontiguousarray(differences(band_a, band_b, *scales))
      factor = None
    if aggregation == 'max':
      largest = block_reduce(d, scale, np.max)
      return largest if factor is None else largest.astype(np.float32) * factor
    if aggregation == 'rms':
      # squares in float32 (within 1e-7 of them), summed in float64. Past float32, infinite: like NaN against a number
      with np.errstate(over='ignore'):
        d = np.square(d, dtype=np.float32)
    with np.errstate(invalid='ignore'):
      cells = _mean_of_cells(_block_sums(d, scale), stop - start, width, scale)
    if aggregation == 'rms':
      cells = np.sqrt(cells)
    cells = _as_float32(cells)
    return cells if factor is None else cells * factor
  if region == (0, 0, *a.shape[1::-1]) and scale == CACHED_SCALE:
    return _by_bands(y1 - y0, width, reduce)
  return np.concatenate([reduce(start, stop) for start, stop in _bands(y1 - y0, width, scale)])


def _as_float32(values):
  """float64 as float32, where what's too large for it is infinite (coded like the largest difference)"""
  with np.errstate(over='ignore'):
    return values.astype(np.float32)


def diff_level(a, b, scales=None, aggregation='max'):
  """
  What each cell of CACHED_SCALE x CACHED_SCALE pixels keeps of the differences of two images (see AGGREGATIONS).
  max: coded (uint8 h x w x 3), the largest code of cells being the code of their largest difference.
  rms, mean: the values (float32 h x w x 3, 0-255 display scale), that diff_tile combines by the cells' pixels.
  scales: check_pair(a, b), if known.
  """
  check_aggregation(aggregation)
  scales = scales or check_pair(a, b)
  height, width = a.shape[:2]
  cells = _cell_differences(a, b, (0, 0, width, height), CACHED_SCALE, scales, aggregation)
  return encode_differences(cells) if aggregation == 'max' else cells


def _aggregated_from_level(level, shape, region, scale, aggregation):
  """
  The rms or mean of the cells of a region at `scale`, from those of the cells at CACHED_SCALE (diff_level): weighted
  by the pixels each has (fewer at the image's edges), the squares for rms. What the images give, but for rounding.
  """
  x0, y0, x1, y1 = region
  c = CACHED_SCALE
  rows, columns = slice(y0 // c, math.ceil(y1 / c)), slice(x0 // c, math.ceil(x1 / c))
  part = np.asarray(level[rows, columns])
  if scale == c:
    return part
  counts = _counts(shape[0], c)[rows, None] * _counts(shape[1], c)[None, columns]
  values = part.astype(np.float64)
  if aggregation == 'rms':
    values = np.square(values)
  factor = scale // c
  cells = _block_sums(values * counts[:, :, None], factor) / _block_sums(counts, factor)[:, :, None]
  return _as_float32(np.sqrt(cells) if aggregation == 'rms' else cells)


def diff_tile(a, b, scale, tx, ty, level=None, scales=None, aggregation='max'):
  """
  The differences a - b of each cell of the tile (tx, ty) at `scale`, per channel, coded: uint8 h x w x 3.
  aggregation: what a cell keeps of its pixels' differences, one of AGGREGATIONS: the largest (max), their root mean
  square (rms) or their mean (mean). NaN against a number is 255 with all of them.
  level: diff_level(a, b, aggregation=aggregation), for scales from CACHED_SCALE; else (or None) from the images.
  scales: check_pair(a, b), if known.
  """
  check_aggregation(aggregation)
  scales = scales or check_pair(a, b)
  region = tile_region(a.shape, scale, tx, ty)
  if scale >= CACHED_SCALE and level is not None:
    if aggregation == 'max':
      # the codes grow with the differences: the largest code is the code of the largest difference
      return _from_level(level, region, scale, np.max)
    return encode_differences(_aggregated_from_level(level, a.shape, region, scale, aggregation))
  return encode_differences(_cell_differences(a, b, region, scale, scales, aggregation))


def compress(codes):
  return zlib.compress(np.ascontiguousarray(codes).tobytes(), 1)
