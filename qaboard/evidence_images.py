"""
Images that QA-Board's image server doesn't have (files on this computer, at URLs), for `compare_files` of `qa mcp`
(qaboard/evidence_files.py): decoded here with Pillow, what differs between two of them, and PNGs of them for the model.
Images on QA-Board's server go through its image server, which reads more formats (RAW, EXR...).

Differences are computed on the images' own values (8-bit, 16-bit, float), and PNGs of images that aren't 8-bit are
drawn with the reference's range, the same for both.

Images come from anywhere: only the formats of FORMATS are opened (Pillow would give EPS files to Ghostscript), and an
image's size is checked before it's decoded.
"""
import io
import threading
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .evidence_base import EvidenceError, format_number

# Pillow's names of the formats we open
FORMATS = ('PNG', 'JPEG', 'WEBP', 'GIF', 'BMP', 'TIFF', 'PPM', 'JPEG2000', 'AVIF')
# What browsers show as it is, and its type: the app gets these files whole
BROWSER_TYPES = {'PNG': 'image/png', 'JPEG': 'image/jpeg', 'WEBP': 'image/webp', 'GIF': 'image/gif', 'BMP': 'image/bmp', 'AVIF': 'image/avif'}
# A larger image is refused. `qa mcp --http` answers everyone from one process
MAX_PIXELS = 100_000_000
MAX_PIXELS_SHARED = 25_000_000
# Images decoded at once by one process
decoding = threading.BoundedSemaphore(2)

# Differences are looked for in blocks: 64 along the largest side
BLOCKS = 64
REGIONS = 3


class Pixels:
  """A decoded image: an array of h x w x channels, 1 (gray), 3 (RGB) or 4 (RGBA), of its own type"""

  def __init__(self, values: np.ndarray, format: str, note: Optional[str] = None):
    self.values, self.format, self.note = values, format, note
    # the values shown as black and white, for images that aren't 8-bit
    self.window: Optional[Tuple[float, float]] = None

  def size(self) -> Tuple[int, int]:
    return self.values.shape[1], self.values.shape[0]

  def png(self, region: Optional[Tuple[int, int, int, int]] = None, max_size: int = 1024) -> Tuple[bytes, str]:
    """The image (or a region x, y, w, h) at most max_size pixels wide and high, as PNG, never enlarged"""
    from PIL import Image
    width, height = self.size()
    x, y, w, h = region or (0, 0, width, height)
    x0, y0, x1, y1 = max(0, x), max(0, y), min(width, x + w), min(height, y + h)
    if x1 <= x0 or y1 <= y0:
      raise EvidenceError(f"The region {[x, y, w, h]} is outside the {width}x{height} image.")
    values = self.values[y0:y1, x0:x1]
    if values.dtype != np.uint8:
      # far more pixels than are shown: every nth is enough, and spares a copy of the image as floats
      step = max(1, max(values.shape[:2]) // (4 * max_size))
      low, high = self.window or value_range(self)
      scaled = (values[::step, ::step].astype(np.float32) - low) * (255 / ((high - low) or 1))
      values = np.clip(np.nan_to_num(scaled), 0, 255).astype(np.uint8)
    image = Image.fromarray(np.ascontiguousarray(values[:, :, 0] if values.shape[2] == 1 else values))
    image.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    image.save(out, 'PNG')
    return out.getvalue(), 'image/png'


def value_range(image: Pixels) -> Tuple[float, float]:
  """The range most of an image's values are in: a few hot pixels don't make the rest black"""
  values = image.values
  step = max(1, max(values.shape[:2]) // 1000)
  sample = values[::step, ::step].astype(np.float64)
  sample = sample[np.isfinite(sample)]
  return tuple(float(v) for v in np.percentile(sample, (0.1, 99.9))) if sample.size else (0.0, 1.0)  # ty: ignore[invalid-explicit-return]


def decode(content: bytes, name: str, max_pixels: int = MAX_PIXELS) -> Pixels:
  """An image file's content, turned like its camera says. Raises EvidenceError"""
  import warnings
  from PIL import Image, ImageOps
  try:
    with warnings.catch_warnings():
      # Pillow warns about large images: max_pixels is our limit
      warnings.simplefilter('ignore', Image.DecompressionBombWarning)
      image = Image.open(io.BytesIO(content), formats=FORMATS)
      if image.width * image.height > max_pixels:
        raise EvidenceError(f"{name} is {image.width}x{image.height}: more than the {max_pixels // 1_000_000} million pixels read here.")
      format = image.format or ''
      image.load()
    image = ImageOps.exif_transpose(image)
  except EvidenceError:
    raise
  except (OSError, ValueError, SyntaxError, EOFError, TypeError, OverflowError, Image.DecompressionBombError) as e:
    raise EvidenceError(f"{name} isn't an image that can be read here ({type(e).__name__}): PNG, JPEG, WebP, GIF, BMP, TIFF, PPM, JPEG 2000 and AVIF are. "
                        "QA-Board's own image server reads more formats, for files in its storage.") from e
  note = None
  if format == 'PNG' and len(content) > 24 and content[24] == 16 and not image.mode.startswith('I'):
    note = f"{name} has 16 bits per channel, read as 8: smaller differences are lost."
  if image.mode in ('F', 'I') or image.mode.startswith('I;16'):
    values = np.asarray(image)
  elif image.mode in ('1', 'L'):
    values = np.asarray(image.convert('L'))
  else:
    transparent = image.mode in ('RGBA', 'LA', 'PA', 'La', 'RGBa') or 'transparency' in image.info
    values = np.asarray(image.convert('RGBA' if transparent else 'RGB'))
  return Pixels(values[:, :, None] if values.ndim == 2 else values, format, note)


def alike(a: np.ndarray, b: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
  """Two images with the same channels: gray as RGB next to colors, opaque next to transparency"""
  channels = max(a.shape[2], b.shape[2])
  def with_channels(values: np.ndarray) -> np.ndarray:
    if values.shape[2] == 1 and channels > 1:
      values = np.repeat(values, 3, axis=2)
    if values.shape[2] == 3 and channels == 4:
      values = np.concatenate([values, np.full((*values.shape[:2], 1), 255, values.dtype)], axis=2)
    return values
  return with_channels(a), with_channels(b)


class Difference:
  """What differs between two images of the same size: numbers for the answer, and regions, the largest difference first"""

  def __init__(self, new: Pixels, reference: Pixels):
    if new.size() != reference.size():
      raise EvidenceError(f"The images have different sizes: {'x'.join(map(str, new.size()))} and {'x'.join(map(str, reference.size()))} for the reference.")
    a, b = alike(new.values, reference.values)
    if a.dtype != b.dtype:
      if np.uint8 in (a.dtype, b.dtype):
        raise EvidenceError(f"The images' values aren't on the same scale ({a.dtype} and {b.dtype} for the reference): they can't be subtracted.")
      a, b = a.astype(np.float32), b.astype(np.float32)
    height, width = a.shape[:2]
    self.block = max(8, -(-max(height, width) // BLOCKS))
    self.shape = (height, width)
    # the largest value there is, for PSNR; for others, the range of the reference's values
    finite = b[np.isfinite(b)]
    unsigned = {np.dtype(np.uint8): 255.0, np.dtype(np.uint16): 65535.0}
    self.peak = unsigned.get(a.dtype) or (float(finite.max()) - float(finite.min()) if finite.size else 0.0)
    self.changed, self.largest, squares, counted = 0, 0.0, 0.0, 0
    self.blocks: Any = np.zeros((-(-height // self.block), -(-width // self.block)))
    columns = np.arange(0, width, self.block)
    for row, y in enumerate(range(0, height, self.block)):  # a band of rows at a time: no copy of the image as floats
      top, bottom = a[y:y + self.block].astype(np.float64), b[y:y + self.block].astype(np.float64)
      # equal values too: infinities, whose difference isn't a number
      same = (top == bottom) | (np.isnan(top) & np.isnan(bottom))
      with np.errstate(invalid='ignore'):
        delta = np.where(same, 0.0, np.abs(top - bottom))
      delta = np.where(np.isfinite(delta), delta, self.peak)  # a value on one side only
      colors = delta[:, :, :3]
      squares += float((colors ** 2).sum())
      counted += colors.size
      worst = delta.max(axis=2)
      self.changed += int((worst > 0).sum())
      self.largest = max(self.largest, float(worst.max()))
      self.blocks[row] = np.add.reduceat(worst.sum(axis=0), columns) / (worst.shape[0] * np.diff([*columns, width]))
    self.mse = squares / counted

  def summary(self) -> str:
    height, width = self.shape
    if not self.changed:
      return "Every pixel is equal."
    share = 100 * self.changed / (height * width)
    psnr = f", PSNR {10 * np.log10(self.peak ** 2 / self.mse):.2f} dB" if self.mse and self.peak else ''
    return (f"{self.changed} pixels differ ({'<0.01' if share < 0.01 else f'{share:.2f}'}%), by at most {format_number(self.largest)} "
            f"(values go to {format_number(self.peak)}){psnr}.")

  def regions(self) -> List[Dict[str, Any]]:
    """[{x, y, w, h, value}]: blocks that differ and touch each other, those that sum up to the most first"""
    from scipy import ndimage
    if not self.changed:
      return []
    height, width = self.shape
    # what differs most, not the noise around it
    marked, _ = ndimage.label(self.blocks >= self.blocks.max() / 4, structure=np.ones((3, 3)))
    found = []
    for i, (rows, columns) in enumerate(ndimage.find_objects(marked), 1):
      inside: Any = np.where(marked[rows, columns] == i, self.blocks[rows, columns], 0)
      y, x, h, w = rows.start, columns.start, rows.stop - rows.start, columns.stop - columns.start
      most = max(2, max(self.blocks.shape) // 4)
      if h > most or w > most:
        # all over the image: where it's the strongest
        row, column = np.unravel_index(inside.argmax(), inside.shape)
        y, x = max(y, y + int(row) - most // 2), max(x, x + int(column) - most // 2)
        h, w = min(most, rows.stop - y), min(most, columns.stop - x)
      x, y, w, h = x * self.block, y * self.block, w * self.block, h * self.block
      found.append((float(inside.sum()), {'x': x, 'y': y, 'w': min(w, width - x), 'h': min(h, height - y), 'value': float(inside.max()) / (self.peak or 1)}))
    return [region for _, region in sorted(found, key=lambda item: -item[0])[:REGIONS]]


def peek(content: bytes) -> Any:
  """An image file's Pillow image, not decoded; None when it isn't one we open"""
  from PIL import Image
  try:
    return Image.open(io.BytesIO(content), formats=FORMATS)
  except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
    return None


def as_browser_shows(content: bytes) -> Optional[str]:
  """The mime type of an image file that browsers show as it is, else None: 16-bit files need a range (`Pixels.window`)"""
  image = peek(content)
  return BROWSER_TYPES.get(image.format or '') if image and not image.mode.startswith('I') else None
