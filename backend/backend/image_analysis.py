"""
The analysis of an image's own values over a region, for the image viewer's analysis panel ("Image values"): per
channel, statistics, histograms and the profiles of the columns and rows; and which pixels are in a range of values.

The viewer used to read the region's pixels (requests of 256x256) and aggregate them in the browser: on large views,
only strips across them. Here every pixel of the region counts, read where the decoded values are (memory-mapped), and
the answer is small: histograms of at most 1024 bins, profiles of at most 1024 positions. Views of 200 megapixels are
read by small bands of rows, in threads: 8 and 16-bit integers are counted, and summed as integers, not as floats.

What a channel is comes from the viewer, which knows the sensor (CFA, what users set...):
- layout "channels": the pixels' own channels (RGB...), the first `count` of them,
- layout "cfa": a single plane (an image with channels: the first, or the largest of the first 3, for "colored" raws),
  each pixel in the channel `cells[(y % period) * period + x % period]` (-1: none), x and y in the image's pixels.
Kept in step with the viewer's own computation, for apps that don't give it this (webapp/src/image-viewer/imageAnalysis.js).
"""
import math
import os
import threading
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .image_regions import chunk_rows

# the bins of the histograms shown
HISTOGRAM_BINS = 512
# integer values: one bin per value when there are at most so many
MAX_INTEGER_BINS = 1024
# values that aren't 8 or 16-bit integers are counted in this many bins, between their min and max, for percentiles
FINE_BINS = 65536
# integers within this span are counted exactly
MAX_EXACT_SPAN = 1 << 20
MAX_POSITIONS = 1024
# the values read at once (memory: a few times this, in 8-byte floats)
BAND_PIXELS = 1 << 22
# those of small integers, and of the highlight: in each of THREADS threads (memory: a few times this)
SMALL_BAND_PIXELS = 1 << 19
THREADS = min(4, os.cpu_count() or 1)
# the log scale of floats shows 4 decades under their max
LOG_DECADES = 4


class Layout:
  """Which channel each value is in"""
  def __init__(self, kind='cfa', period=1, cells=(0,), plane='first', count=None):
    if kind not in ('cfa', 'channels'):
      raise ValueError("layout is cfa or channels")
    self.kind = kind
    self.period = int(period)
    if not 1 <= self.period <= 32:
      raise ValueError("period is 1 to 32")
    self.cells = np.array(cells if kind == 'cfa' else [0], dtype=np.int64)
    if kind == 'cfa' and len(self.cells) != self.period ** 2:
      raise ValueError(f"cells has period² ({self.period ** 2}) values")
    if plane not in ('first', 'max'):
      raise ValueError("plane is first or max")
    self.plane = plane
    self.count = count

  def channels(self, image):
    if self.kind == 'channels':
      available = image.shape[2] if image.ndim == 3 else 1
      return max(1, min(available, self.count or available))
    return int(np.max(self.cells)) + 1 if (self.cells >= 0).any() else 0

  def bin(self):
    """The profiles' positions are this many pixels apart: every channel has values in each"""
    return self.period if self.kind == 'cfa' else 1


def _plane(values, layout):
  if values.ndim == 2:
    return values
  if values.shape[2] == 1 or layout.plane == 'first':
    return values[..., 0]
  return values[..., :3].max(axis=-1)


def _in_threads(work, items):
  """work(item) of each, in threads (numpy releases the GIL), in any order"""
  if len(items) < 2 or THREADS < 2:
    for item in items:
      work(item)
    return
  with ThreadPoolExecutor(THREADS) as pool:
    for _ in pool.map(work, items):
      pass


def _band_rows(image, w, h, multiple, pixels):
  """How many rows to read at once in a region w pixels wide: a multiple of `multiple`"""
  rows = max(multiple, pixels // max(1, w) // multiple * multiple)
  # an image read from its compressed file (small regions only): once
  return max(rows, chunk_rows(h, w, multiple, image)) if getattr(image, 'chunk_rows', 1) > 1 else rows


def _pieces(image, layout, x0, y0, w, h, band=None):
  """
  The region's values, by bands of rows: (channel, values (2D), first row position), positions in steps of
  layout.bin() from the region's corner. The values' columns are the positions 0, 1..., their rows from the first.
  Bands start at multiples of the period from the region's top: their rows' positions follow.
  """
  step = layout.bin()
  band = band or max(step, (BAND_PIXELS // max(1, w)) // step * step)
  for yb in range(y0, y0 + h, band):
    block = np.asarray(image[yb:min(y0 + h, yb + band), x0:x0 + w])
    row0 = (yb - y0) // step
    if layout.kind == 'channels':
      for c in range(layout.channels(image)):
        yield c, (block[..., c] if block.ndim == 3 else block), row0
      continue
    plane = _plane(block, layout)
    p = layout.period
    for py in range(p):
      for px in range(p):
        channel = int(layout.cells[py * p + px])
        if channel < 0:
          continue
        oy = (py - yb) % p
        ox = (px - x0) % p
        piece = plane[oy::p, ox::p]
        if piece.size:
          yield channel, piece, row0


def _clip_region(image, x, y, w, h):
  height, width = image.shape[:2]
  x0, y0 = max(0, int(x)), max(0, int(y))
  x1, y1 = min(width, int(x) + int(w)), min(height, int(y) + int(h))
  if x1 <= x0 or y1 <= y0:
    raise ValueError(f"The region is outside the {width}x{height} image")
  return x0, y0, x1 - x0, y1 - y0


class _Profile:
  """count, sum, sum of squares, min and max per (position, channel)"""
  def __init__(self, n, channels):
    self.count = np.zeros((n, channels))
    self.sum = np.zeros((n, channels))
    self.sum2 = np.zeros((n, channels))
    self.min = np.full((n, channels), np.inf)
    self.max = np.full((n, channels), -np.inf)

  def add(self, start, channel, count, total, total2, low, high):
    s = slice(start, start + len(count))
    self.count[s, channel] += count
    self.sum[s, channel] += total
    self.sum2[s, channel] += total2
    np.minimum(self.min[s, channel], low, out=self.min[s, channel])
    np.maximum(self.max[s, channel], high, out=self.max[s, channel])

  def finish(self, origin, step, max_positions, compact):
    """The positions where every channel has values, merged by groups to at most max_positions"""
    n, channels = self.count.shape
    group = max(1, math.ceil(n / max_positions))
    m = math.ceil(n / group)
    pad = m * group - n
    def merge(a, reduce, fill):
      a = np.concatenate([a, np.full((pad, channels), fill)]) if pad else a
      return reduce(a.reshape(m, group, channels), axis=1)
    count = merge(self.count, np.sum, 0)
    total = merge(self.sum, np.sum, 0)
    total2 = merge(self.sum2, np.sum, 0)
    low = merge(self.min, np.min, np.inf)
    high = merge(self.max, np.max, -np.inf)
    keep = (count > 0).all(axis=1)
    count, total, total2, low, high = count[keep], total[keep], total2[keep], low[keep], high[keep]
    mean = total / np.maximum(count, 1)
    std = np.sqrt(np.maximum(0, total2 / np.maximum(count, 1) - mean ** 2))
    # the center of the pixels merged
    first = np.arange(m)[keep] * group
    last = np.minimum(first + group, n)
    x = origin + (first + last) / 2 * step
    return {
      "length": int(keep.sum()), "stride": channels, "x": x.tolist(),
      "mean": compact(mean).ravel().tolist(), "std": compact(std).ravel().tolist(),
      "min": compact(low).ravel().tolist(), "max": compact(high).ravel().tolist(),
    }


def _compact(integers):
  """Rounds the values for JSON: 3 decimals for integers' means, 6 significant digits otherwise"""
  def compact(a):
    a = np.asarray(a, dtype=np.float64)
    if integers:
      return np.round(a, 3)
    finite = np.abs(a[np.isfinite(a)])
    if not finite.size or finite.max() == 0:
      return a
    scale = 10.0 ** (5 - math.floor(math.log10(finite.max())))
    return np.round(a * scale) / scale
  return compact


def _small_integers(dtype):
  return dtype.kind in 'uib' and dtype.itemsize <= 2


def _count_small_integers(image, layout, region, narrow, lo_bin, counts, columns, rows):
  """
  The counts by value (from lo_bin) and the profiles of a region of integers that fit in the 8 or 16-bit type `narrow`.
  In integers: exact, and several times faster than in floats.
  """
  x0, y0, w, h = region
  step = layout.bin()
  band = _band_rows(image, w, h, step, SMALL_BAND_PIXELS)
  # sums of a band's values fit in 32 bits (rows aren't: views can be wider than 65536 pixels), of their squares in 64
  signed = np.dtype(narrow).kind == 'i'
  def work(yb):
    counted = np.zeros_like(counts)
    profiles = []
    height = min(band, y0 + h - yb)
    for c, piece, _ in _pieces(image, layout, x0, yb, w, height, band):
      values = np.ascontiguousarray(piece, dtype=narrow)
      wide = values.astype(np.int32 if signed else np.uint32, copy=False)
      index = wide.ravel()
      if lo_bin:
        index = index.astype(np.int64) - lo_bin
      counted[c] += np.bincount(index, minlength=counts.shape[1])
      squares = np.square(wide).view(np.uint32)
      profiles.append((columns, 0, c, (np.full(values.shape[1], values.shape[0]), wide.sum(axis=0, dtype=np.int64), squares.sum(axis=0, dtype=np.uint64), values.min(axis=0), values.max(axis=0))))
      profiles.append((rows, (yb - y0) // step, c, (np.full(values.shape[0], values.shape[1]), wide.sum(axis=1, dtype=np.int64), squares.sum(axis=1, dtype=np.uint64), values.min(axis=1), values.max(axis=1))))
    with lock:
      np.add(counts, counted, out=counts)
      for profile, start, c, sums in profiles:
        profile.add(start, c, *sums)
  lock = threading.Lock()
  _in_threads(work, range(y0, y0 + h, band))


def histogram_edges(lo, hi, integers, log=False, bins=HISTOGRAM_BINS):
  """
  The edges of the histogram shown, from lo to hi (included), and the log scale's constant c, or (None, None) when
  there's no log scale (negative values).
  Linear: one bin per integer when there are at most MAX_INTEGER_BINS, else `bins` bins.
  Log: evenly spaced in log10(1 + v / c): c is 1 for integers, max / 10^LOG_DECADES otherwise; integers on integers.
  """
  top = hi + 1 if integers else hi
  if top <= lo:
    top = lo + 1
  if not log:
    if integers and top - lo <= MAX_INTEGER_BINS:
      return np.arange(lo, top + 1, dtype=np.float64), None
    return np.linspace(lo, top, bins + 1), None
  if lo < 0:
    return None, None
  c = 1.0 if integers else top / 10 ** LOG_DECADES
  t = np.linspace(math.log10(1 + lo / c), math.log10(1 + top / c), bins + 1)
  edges = c * (10 ** t - 1)
  if integers:
    edges = np.unique(np.round(edges))
  edges[0], edges[-1] = lo, top
  return edges, c


def _rebin(counts, positions, edges):
  index = np.clip(np.searchsorted(edges, positions, side='right') - 1, 0, len(edges) - 2)
  return np.bincount(index, weights=counts, minlength=len(edges) - 1)


def analyze(image, region, layout, black=None, white=None, max_positions=MAX_POSITIONS):
  """
  The statistics, histograms and profiles of the region (x, y, w, h) of an image (numpy array, or memmap), per
  channel. black and white: the levels the viewer knows, for the shares of clipped values.
  """
  x0, y0, w, h = _clip_region(image, *region)
  channels = layout.channels(image)
  dtype = image.dtype
  integers = dtype.kind in 'uib'
  step = layout.bin()
  columns = _Profile(math.ceil(w / step), channels)
  rows = _Profile(math.ceil(h / step), channels)

  # Counts by value: exact for integers (8 and 16 bits in one pass), else FINE_BINS bins between the min and max
  narrow = None
  if _small_integers(dtype):
    narrow = np.uint8 if dtype.kind == 'b' else dtype.newbyteorder('=')
    offset = int(np.iinfo(dtype).min) if dtype.kind == 'i' else 0
    span = 1 << (8 * dtype.itemsize) if dtype.kind != 'b' else 2
    lo_bin, width = offset, 1.0
  else:
    lows = np.full(channels, np.inf)
    highs = np.full(channels, -np.inf)
    for c, piece, _ in _pieces(image, layout, x0, y0, w, h):
      values = piece if integers else piece[np.isfinite(piece)]
      if values.size:
        lows[c] = min(lows[c], values.min())
        highs[c] = max(highs[c], values.max())
    lo_all = lows.min() if np.isfinite(lows).any() else 0
    hi_all = highs.max() if np.isfinite(highs).any() else 0
    if integers and hi_all - lo_all < MAX_EXACT_SPAN:
      lo_bin, width, span = int(lo_all), 1.0, int(hi_all - lo_all) + 1
      # e.g. raws read as 64-bit integers
      narrow = next((kind for kind in (np.uint16, np.int16) if lo_all >= np.iinfo(kind).min and hi_all <= np.iinfo(kind).max), None)
    else:
      lo_bin, span = float(lo_all), FINE_BINS
      width = (float(hi_all) - float(lo_all)) / FINE_BINS or 1.0
  exact = width == 1.0 and integers
  counts = np.zeros((channels, span))
  sums = np.zeros(channels)
  sums2 = np.zeros(channels)
  low = np.zeros(channels)
  high = np.zeros(channels)

  if narrow is not None:
    _count_small_integers(image, layout, (x0, y0, w, h), narrow, lo_bin, counts, columns, rows)
  for c, piece, row0 in _pieces(image, layout, x0, y0, w, h) if narrow is None else ():
    values = piece.astype(np.float64)
    valid = None if integers else np.isfinite(values)
    if exact:
      index = (piece.astype(np.int64) - lo_bin).ravel()
    else:
      flat = values.ravel() if valid is None else values[valid]
      index = np.minimum(span - 1, ((flat - lo_bin) / width).astype(np.int64))
      sums[c] += flat.sum()
      sums2[c] += np.square(flat).sum()
      if black is not None:
        low[c] += np.count_nonzero(flat <= black)
      if white is not None:
        high[c] += np.count_nonzero(flat >= white)
    counts[c] += np.bincount(index, minlength=span)[:span]
    # the profiles
    if valid is None:
      count_columns = np.full(values.shape[1], values.shape[0], dtype=np.float64)
      count_rows = np.full(values.shape[0], values.shape[1], dtype=np.float64)
      zeroed, squared = values, np.square(values)
      for_min = for_max = values
    else:
      count_columns = valid.sum(axis=0).astype(np.float64)
      count_rows = valid.sum(axis=1).astype(np.float64)
      zeroed = np.where(valid, values, 0)
      squared = np.square(zeroed)
      for_min = np.where(valid, values, np.inf)
      for_max = np.where(valid, values, -np.inf)
    columns.add(0, c, count_columns, zeroed.sum(axis=0), squared.sum(axis=0), for_min.min(axis=0), for_max.max(axis=0))
    rows.add(row0, c, count_rows, zeroed.sum(axis=1), squared.sum(axis=1), for_min.min(axis=1), for_max.max(axis=1))

  positions = lo_bin + np.arange(span) * width
  if not exact:
    positions = positions + width / 2
  stats = []
  lo = math.inf
  hi = -math.inf
  for c in range(channels):
    n = counts[c].sum()
    if not n:
      stats.append(None)
      continue
    nonzero = np.flatnonzero(counts[c])
    if exact:
      v_min, v_max = positions[nonzero[0]], positions[nonzero[-1]]
      total = (counts[c] * positions).sum()
      total2 = (counts[c] * positions ** 2).sum()
      low_share = counts[c][positions <= black].sum() / n if black is not None else None
      high_share = counts[c][positions >= white].sum() / n if white is not None else None
    else:
      v_min, v_max = lows[c], highs[c]
      total, total2 = sums[c], sums2[c]
      low_share = low[c] / n if black is not None else None
      high_share = high[c] / n if white is not None else None
    lo, hi = min(lo, float(v_min)), max(hi, float(v_max))
    cumulative = np.cumsum(counts[c])
    def at(p):
      k = int(np.searchsorted(cumulative, max(1, math.ceil(p * n)), side='left'))
      return float(min(v_max, max(v_min, positions[min(k, span - 1)])))
    mean = total / n
    stats.append({
      "count": int(n), "mean": float(mean), "std": float(math.sqrt(max(0.0, total2 / n - mean ** 2))),
      "min": float(v_min), "p1": at(0.01), "median": at(0.5), "p99": at(0.99), "max": float(v_max),
      "low": None if low_share is None else float(low_share), "high": None if high_share is None else float(high_share),
    })
  if lo > hi:
    lo, hi = 0.0, 1.0
  # the axis: from 0 (or the min) to the white level (or the max): values above the white level aren't cut
  axis_lo = min(0.0, lo)
  axis_hi = max(hi, float(white) if white is not None else -math.inf)
  if not axis_hi > axis_lo:
    axis_hi = axis_lo + 1
  # exact integer values on integer edges
  value_integers = integers and exact
  histograms = {}
  for scale in ('linear', 'log'):
    edges, c = histogram_edges(axis_lo, axis_hi, value_integers, log=scale == 'log')
    if edges is None:
      histograms[scale] = None
      continue
    histograms[scale] = {
      "edges": edges.tolist() if value_integers else _compact(False)(edges).tolist(),
      "counts": [_rebin(counts[k], positions, edges).astype(np.int64).tolist() for k in range(channels)],
      **({"c": c} if c is not None else {}),
    }
  compact = _compact(integers)
  return {
    "region": {"x": x0, "y": y0, "w": w, "h": h},
    "channels": channels,
    "integers": bool(value_integers),
    "range": [lo, hi],
    "stats": stats,
    "histograms": histograms,
    "columns": columns.finish(x0, step, max_positions, compact),
    "rows": rows.finish(y0, step, max_positions, compact),
  }


# --- The pixels in a range of values ---

MASK_PIXELS = 1 << 21

def mask_scale(w, h, max_pixels=MASK_PIXELS):
  """The smallest power of 2 the mask of a w x h region is downsampled by to have at most max_pixels"""
  scale = 1
  while math.ceil(w / scale) * math.ceil(h / scale) > max_pixels:
    scale *= 2
  return scale


def highlight(image, region, layout, lo, hi, shown, max_pixels=MASK_PIXELS):
  """
  Which pixels of the region have their values in [lo, hi]: a pixel is in when its channel is shown and its value in
  the range (pixels' own channels: all those shown are), out otherwise, neither without a value (NaN) or a channel.
  Downsampled by `scale` (a power of 2) to at most max_pixels: each cell of the mask says the share of its pixels in
  and out, 0 to 255. Returns (region, scale, inside, outside (uint8, h x w), selected, total).
  """
  x0, y0, w, h = _clip_region(image, *region)
  scale = mask_scale(w, h, max_pixels)
  mh, mw = math.ceil(h / scale), math.ceil(w / scale)
  inside = np.zeros((mh, mw), dtype=np.uint8)
  outside = np.zeros((mh, mw), dtype=np.uint8)
  shown = np.asarray(shown, dtype=bool)
  channels = layout.channels(image)
  if len(shown) < channels:
    shown = np.concatenate([shown, np.zeros(channels - len(shown), dtype=bool)])
  band = _band_rows(image, w, h, scale, SMALL_BAND_PIXELS)
  integers = image.dtype.kind in 'uib'
  if _small_integers(image.dtype) and image.dtype != np.bool_:
    # compared as they are, not as floats: from the first integer of the range to its last
    info = np.iinfo(image.dtype)
    lo, hi = (math.ceil(max(lo, info.min)), math.floor(min(hi, info.max))) if lo <= info.max and hi >= info.min and lo <= hi else (1, 0)
  counts = []
  def work(yb):
    block = np.asarray(image[yb:min(y0 + h, yb + band), x0:x0 + w])
    bh = block.shape[0]
    if layout.kind == 'channels':
      values = block if block.ndim == 3 else block[..., None]
      is_in = np.ones((bh, w), dtype=bool)
      none = np.zeros((bh, w), dtype=bool)
      for c in range(channels):
        v = values[..., c]
        if not integers:
          none |= ~np.isfinite(v)
        if shown[c]:
          is_in &= (v >= lo) & (v <= hi)
      is_in &= ~none
    else:
      plane = _plane(block, layout)
      p = layout.period
      is_in = np.zeros((bh, w), dtype=bool)
      none = np.zeros((bh, w), dtype=bool) if integers else ~np.isfinite(plane)
      for py in range(p):
        for px in range(p):
          channel = int(layout.cells[py * p + px])
          rows_cells, columns_cells = slice((py - yb) % p, None, p), slice((px - x0) % p, None, p)
          if channel < 0:
            none[rows_cells, columns_cells] = True
          elif shown[channel]:
            piece = plane[rows_cells, columns_cells]
            is_in[rows_cells, columns_cells] = (piece >= lo) & (piece <= hi)
      is_in &= ~none
    is_out = ~(none | is_in)
    counts.append((int(np.count_nonzero(is_in)), int(np.count_nonzero(is_out))))
    rows = slice((yb - y0) // scale, (yb - y0) // scale + math.ceil(bh / scale))
    inside[rows] = _share(is_in, scale)
    outside[rows] = _share(is_out, scale)
  _in_threads(work, range(y0, y0 + h, band))
  selected = sum(count for count, _ in counts)
  total = selected + sum(count for _, count in counts)
  return {"x": x0, "y": y0, "w": w, "h": h}, scale, inside, outside, selected, total


def _share(mask, scale):
  """The share of each scale x scale cell that is true, 0 to 255"""
  if scale == 1:
    return mask.view(np.uint8) * np.uint8(255)
  h, w = mask.shape
  mh, mw = math.ceil(h / scale), math.ceil(w / scale)
  padded = np.zeros((mh * scale, mw * scale), dtype=bool)
  padded[:h, :w] = mask
  # rows, then columns: much faster than both at once
  rows = padded.view(np.uint8).reshape(mh, scale, mw * scale).sum(axis=1, dtype=np.uint16)
  sums = rows.reshape(mh, mw, scale).sum(axis=2, dtype=np.int32)
  # the cells at the right and bottom edges have fewer pixels
  areas = np.outer(np.minimum(scale, h - np.arange(mh) * scale), np.minimum(scale, w - np.arange(mw) * scale))
  return np.round(255 * sums / areas).astype(np.uint8)
