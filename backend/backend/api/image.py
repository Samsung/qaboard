"""
The pixel values of images, and the regions where two images differ most, for the image viewer.
They need a logged-in user who can read the images (see files.readable_file).
"""
import logging
import time
from pathlib import Path

import numpy as np
from flask import request, jsonify, Response

from backend.flask_app import app
from .image_diff import METHODS, difference_map, find_regions
from .. import decode_slots
from ..images import is_big, read_image, ImageType
from ..sensor import sensor_info
from .auth import login_required, reads_only
from .files import readable_file
from ..thumbnails import Busy

import os
import json
import hashlib
import threading
import contextlib
from collections import OrderedDict

logger = logging.getLogger(__name__)

try:
  import fcntl
except ImportError: # not on Linux
  fcntl = None

from backend.config import qaboard_data_dir

# The pixel values of images, decoded once and kept on disk, memory-mapped.
# We work with huge images (100-200MP). Decoding them can take seconds (e.g. raw formats), but the image viewer asks for
# their values as users hover them, and for the regions they zoom on. Once decoded, reading a region only reads it.
# An in-memory LRU cache would use too much memory: images can be 300MB, and each worker would keep its own copies.
image_cache_dir = Path(os.environ.get('QABOARD_IMAGE_CACHE_DIR', qaboard_data_dir / 'cache' / 'images'))
image_cache_dir.mkdir(exist_ok=True, parents=True)
# The disk space they can use: we remove the least recently used
def image_cache_bytes() -> float:
  """The size of the cache: storage.image_cache_gb (QABOARD_IMAGE_CACHE_GB)"""
  from ..settings import setting
  return float(setting('storage.image_cache_gb')) * 1e9
# The regions where two images differ, once found: keyed by the files (and when they changed) and how they're compared
regions_cache_dir = image_cache_dir / 'regions'
regions_cache_dir.mkdir(exist_ok=True)


_thread_locks = {}
_thread_locks_guard = threading.Lock()

@contextlib.contextmanager
def _image_lock(hash):
  """One process at a time decodes an image, and other images are decoded at the same time"""
  if fcntl is None:
    with _thread_locks_guard:
      lock = _thread_locks.setdefault(hash, threading.Lock())
    with lock:
      yield
    return
  with open(image_cache_dir / f"{hash}.lock", 'a') as f:
    fcntl.flock(f, fcntl.LOCK_EX)
    try:
      yield
    finally:
      fcntl.flock(f, fcntl.LOCK_UN)


def clear_memmapped_cache_dir(keep=None):
  """Removes the least recently used images until the cache fits in image_cache_bytes()"""
  limit = image_cache_bytes()
  entries = []
  for data in image_cache_dir.glob('*.dat'):
    try: # other processes may have deleted it
      stat = data.stat()
    except FileNotFoundError:
      continue
    entries.append((stat.st_mtime, stat.st_size, data))
  total = sum(size for _, size, _ in entries)
  for _, size, data in sorted(entries): # least recently used first
    if total <= limit:
      break
    if data.stem == keep:
      continue
    logger.debug("Removing %s from the cache", data)
    data.unlink(missing_ok=True)
    data.with_suffix('.json').unlink(missing_ok=True)
    total -= size
  # what interrupted processes left, old locks, and the regions where images differ that nobody asked for in a month
  now = time.time()
  for path, age in [
    *((path, 3600) for path in image_cache_dir.glob('*.tmp')),
    *((path, 3600) for path in image_cache_dir.glob('*.lock')),
    *((path, 30 * 24 * 3600) for path in regions_cache_dir.glob('*.json')),
  ]:
    try:
      if now - path.stat().st_mtime > age:
        path.unlink(missing_ok=True)
    except FileNotFoundError:
      pass


# The images this process opened recently: hash => [array, meta, when we last marked it as used]
_opened = OrderedDict()
_opened_lock = threading.Lock()
_opened_max = 32

def _open_cached(hash, data_path, info_path):
  with _opened_lock:
    entry = _opened.get(hash)
    if entry is not None:
      _opened.move_to_end(hash)
  if entry is None:
    info = json.loads(info_path.read_text())
    entry = [np.memmap(data_path, dtype=info['dtype'], mode='r', shape=tuple(info['shape'])), info['meta'], 0]
    with _opened_lock:
      _opened[hash] = entry
      while len(_opened) > _opened_max:
        _opened.popitem(last=False)
  # Recently used images stay in the cache. Once a minute is enough.
  now = time.time()
  if now - entry[2] > 60:
    entry[2] = now
    try:
      os.utime(data_path)
    except FileNotFoundError: # another process removed it: we still have it open
      pass
  return entry[0], entry[1]


# Changes when images are decoded differently, so that what was decoded before isn't served (evicted as least used).
# 2: 16-bit color PNGs and TIFFs keep their 16 bits
DECODER_VERSION = 2

def _decode_to(hash, image_path, data_path, info_path):
  """Decodes the image and writes its values in the cache"""
  image, meta = read_image(image_path)
  image = np.asarray(image)
  # unique names: on shared storage, processes on other hosts may write it too
  tmp = f"{hash}.{os.getpid()}.{threading.get_ident()}"
  tmp_data = image_cache_dir / f"{tmp}.dat.tmp"
  tmp_info = image_cache_dir / f"{tmp}.json.tmp"
  try:
    fp = np.memmap(tmp_data, dtype=image.dtype, mode='w+', shape=image.shape)
    fp[:] = image[:]
    fp.flush()
    del fp
    tmp_info.write_text(json.dumps({"meta": meta, "shape": image.shape, "dtype": str(image.dtype)}))
    tmp_data.rename(data_path)
    tmp_info.rename(info_path)
  finally:
    tmp_data.unlink(missing_ok=True)
    tmp_info.unlink(missing_ok=True)


def decoded_image(image_path):
  """
  The image's pixel values as a (memory-mapped) numpy array, and what they are. Raises if it can't be read, or Busy
  when too many other images are being decoded (decode_slots.py).
  """
  # from now: requests that waited for another one to decode this image don't start waiting again
  deadline = time.monotonic() + decode_slots.WAIT_S
  key = f"{DECODER_VERSION}-{image_path}-{image_path.stat().st_mtime}"
  hash = hashlib.sha1(key.encode()).hexdigest()
  data_path = image_cache_dir / f"{hash}.dat"
  info_path = image_cache_dir / f"{hash}.json"
  # Hot path: no lock needed, just read
  with _opened_lock:
    opened = hash in _opened
  if opened or (data_path.exists() and info_path.exists()):
    try:
      return _open_cached(hash, data_path, info_path)
    except (FileNotFoundError, ValueError): # e.g. json.JSONDecodeError
      pass # removed meanwhile, or broken: we check again with the lock
  with _image_lock(hash):
    if data_path.exists() and info_path.exists():
      try:
        return _open_cached(hash, data_path, info_path)
      except (FileNotFoundError, ValueError) as e: # e.g. a truncated file, after a full disk: we decode it again
        logger.warning("The cached values of %s can't be read (%s): decoding it again", image_path, type(e).__name__)
        with _opened_lock:
          _opened.pop(hash, None)
        data_path.unlink(missing_ok=True)
        info_path.unlink(missing_ok=True)
    logger.debug("Not cached: %s", image_path)
    # held until the values are written: they're in memory until then
    with decode_slots.slot('big' if is_big(image_path) else 'image', deadline):
      _decode_to(hash, image_path, data_path, info_path)
    clear_memmapped_cache_dir(keep=hash)
    return _open_cached(hash, data_path, info_path)


def maybe_memmapped_read_image(image_path):
  """Like decoded_image, but returns (image, meta, error)"""
  try:
    image, meta = decoded_image(image_path)
    return image, meta, None
  except Exception as e:
    return None, None, e


def unreadable_image(error, message=None):
  """The answer when maybe_memmapped_read_image gives an error"""
  if isinstance(error, Busy):
    return jsonify({"error": str(error), "reason": "busy"}), 503, {'Retry-After': '2', 'Cache-Control': 'no-store'}
  return jsonify({"error": message or str(error)}), 400


# Arrays computed from images (e.g. their reduced copies for the viewer's tiles: api/value_tiles.py), kept next to the
# decoded images, memory-mapped, and evicted with them
def cached_array(parts, compute):
  """
  The array `compute()` gives, computed once for `parts` (what it depends on: name the files with their mtime) and
  kept on disk. Processes and threads asking at once wait for the one computing it.
  """
  key = json.dumps(parts, default=str)
  hash = hashlib.sha1(key.encode()).hexdigest()
  data_path = image_cache_dir / f"{hash}.dat"
  info_path = image_cache_dir / f"{hash}.json"
  for attempt in range(2):
    if data_path.exists() and info_path.exists():
      try:
        return _open_cached(hash, data_path, info_path)[0]
      except (FileNotFoundError, ValueError):
        pass
    if attempt:
      break
    with _image_lock(hash):
      if data_path.exists() and info_path.exists():
        continue
      array = np.ascontiguousarray(compute())
      tmp = f"{hash}.{os.getpid()}.{threading.get_ident()}"
      tmp_data = image_cache_dir / f"{tmp}.dat.tmp"
      tmp_info = image_cache_dir / f"{tmp}.json.tmp"
      try:
        fp = np.memmap(tmp_data, dtype=array.dtype, mode='w+', shape=array.shape)
        fp[:] = array
        fp.flush()
        del fp
        tmp_info.write_text(json.dumps({"meta": None, "shape": array.shape, "dtype": str(array.dtype)}))
        tmp_data.rename(data_path)
        tmp_info.rename(info_path)
      finally:
        tmp_data.unlink(missing_ok=True)
        tmp_info.unlink(missing_ok=True)
      clear_memmapped_cache_dir(keep=hash)
  # removed by another process as soon as it was written: computed again, not kept
  return compute()


def _image_meta(meta):
  """What the image's values are, e.g. {"mode": "I;16"}"""
  if ImageType is not None:
    try:
      meta = ImageType(*meta)
    except:
      pass
    if isinstance(meta, ImageType):
      meta = {"mode": meta.id}
  return meta


@app.route("/api/v1/output/image/pixel", methods=['GET'])
@login_required
def get_pixel():
  try:
    x = int(request.args['x'])
    y = int(request.args['y'])
  except (KeyError, ValueError):
    return jsonify({"error": "x and y must be integers"}), 400
  image_path, denied = readable_file(request.args.get('image_url'))
  if denied:
    return denied
  if not image_path.is_file():
    return jsonify({"error": f"Cannot find {image_path.name}"}), 404
  # We work with huge images (100-200MP). Loading them each request can be very slow (~seconds).
  # Since the frontend may request 5-10 pixel values per second, we need some form of caching.
  # An in-memory LRU cache would use too much memory: images can be 300MB, and each worker would keep its own copies.
  image, meta, error = maybe_memmapped_read_image(image_path)
  if error:
    return unreadable_image(error)
  # numpy would answer negative coordinates with pixels from the other edge
  if not (0 <= x < image.shape[1] and 0 <= y < image.shape[0]):
    return jsonify({"error": f"The pixel ({x}, {y}) is outside the image ({image.shape[1]}x{image.shape[0]})"}), 400
  return jsonify({
    "value": image[y,x].tolist(),
    "meta": _image_meta(meta),
  })


# The image viewer asks for the values of the regions users hover or zoom on, by tiles of 64x64 pixels, and the
# analysis panel for a patch of 256x256 to guess the sensor's CFA (the rest of its analysis: /analysis)
MAX_REGION_PIXELS = 256 * 256

# The types of JavaScript's typed arrays
JAVASCRIPT_DTYPES = {'uint8', 'int8', 'uint16', 'int16', 'uint32', 'int32', 'float32', 'float64'}

def _for_javascript(region):
  """The region as a C-ordered, little-endian array of a type JavaScript reads"""
  if region.dtype == np.bool_:
    region = region.astype(np.uint8)
  elif region.dtype == np.float16:
    region = region.astype(np.float32)
  elif region.dtype.name not in JAVASCRIPT_DTYPES: # e.g. 64-bit integers
    region = region.astype(np.float64)
  return np.ascontiguousarray(region, dtype=region.dtype.newbyteorder('<'))


@app.route("/api/v1/output/image/pixels", methods=['GET'])
@login_required
def get_pixels():
  """
  The values of the pixels of a region of an image: image[y:y+h, x:x+w]. The region is cut at the image's right and
  bottom edges. As JSON: nested lists (rows, then pixels, then channels for color images). With format=binary: the
  values, little-endian, with their type and shape in the headers X-Pixels-Dtype (e.g. uint16) and X-Pixels-Shape
  (height,width[,channels]): smaller and faster to read.
  What the image's reader says about its sensor (CFA, bit depth, black level, see sensor.py) is in "sensor", or the
  header X-Pixels-Sensor (JSON).
  """
  try:
    x, y, w, h = (int(request.args[k]) for k in ('x', 'y', 'w', 'h'))
  except (KeyError, ValueError):
    return jsonify({"error": "x, y, w and h must be integers"}), 400
  if x < 0 or y < 0 or w <= 0 or h <= 0 or w * h > MAX_REGION_PIXELS:
    return jsonify({"error": f"The region must be in the image, with 1 to {MAX_REGION_PIXELS} pixels"}), 400
  image_path, denied = readable_file(request.args.get('image_url'))
  if denied:
    return denied
  if not image_path.is_file():
    return jsonify({"error": f"Cannot find {image_path.name}"}), 404
  image, meta, error = maybe_memmapped_read_image(image_path)
  if error:
    return unreadable_image(error)
  height, width = image.shape[:2]
  if x >= width or y >= height:
    return jsonify({"error": f"The region starts outside the {width}x{height} image"}), 400
  # what the reader says about the sensor, e.g. its CFA, for the analysis of raw images
  sensor = sensor_info(meta)
  meta = _image_meta(meta)
  region = np.asarray(image[y:y+h, x:x+w])

  if request.args.get('format') == 'binary':
    region = _for_javascript(region)
    mode = meta.get('mode') if isinstance(meta, dict) else None
    headers = {
      'X-Pixels-Dtype': region.dtype.name,
      'X-Pixels-Shape': ','.join(str(n) for n in region.shape),
      'X-Image-Width': str(width),
      'X-Image-Height': str(height),
    }
    if mode:
      headers['X-Pixels-Mode'] = str(mode)
    if sensor:
      headers['X-Pixels-Sensor'] = json.dumps(sensor, separators=(',', ':'), default=str)
    return Response(region.tobytes(), mimetype='application/octet-stream', headers=headers)

  # NaN and infinity are not JSON
  if region.dtype.kind == 'f' and not np.isfinite(region).all():
    region = np.where(np.isfinite(region), region, None)
  return jsonify({
    "values": region.tolist(),
    "meta": meta,
    "sensor": sensor,
    "width": int(width),
    "height": int(height),
  })


def _analysis_request(image_path):
  """The image (at image_path, readable_file's), region and layout of an analysis request, or (None, an error response)"""
  from .. import image_analysis
  args = request.args
  try:
    region = tuple(int(args[k]) for k in ('x', 'y', 'w', 'h'))
  except (KeyError, ValueError):
    return None, (jsonify({"error": "x, y, w and h must be integers"}), 400)
  if region[2] <= 0 or region[3] <= 0:
    return None, (jsonify({"error": "The region must have pixels"}), 400)
  try:
    cells = [int(v) for v in args.get('cells', '0').split(',')]
    count = int(args['count']) if args.get('count') else None
    layout = image_analysis.Layout(args.get('layout', 'cfa'), int(args.get('period', 1)), cells, args.get('plane', 'first'), count)
    levels = {k: float(args[k]) if args.get(k) not in (None, '') else None for k in ('black', 'white')}
  except ValueError as e:
    return None, (jsonify({"error": f"Invalid layout: {e}"}), 400)
  if not image_path.is_file():
    return None, (jsonify({"error": f"Cannot find {image_path.name}"}), 404)
  image, _, error = maybe_memmapped_read_image(image_path)
  if error:
    return None, unreadable_image(error)
  height, width = image.shape[:2]
  if region[0] >= width or region[1] >= height or region[0] + region[2] <= 0 or region[1] + region[3] <= 0:
    return None, (jsonify({"error": f"The region is outside the {width}x{height} image"}), 400)
  return (image, region, layout, levels), None


@app.route("/api/v1/output/image/analysis", methods=['GET'])
@login_required
def get_image_analysis():
  """
  The analysis of a region of an image's own values, per channel, over all its pixels: statistics, histograms (linear
  and log bins) and the profiles of its columns and rows (see image_analysis.py). For the image viewer's analysis
  panel, which used to read every pixel of the region to compute them.
  Query: image_url, x, y, w, h (cut at the image's edges); the channels: layout=cfa (period, cells: the channel of
  each pixel of a period x period cell from the image's first pixel, -1 for none; plane=first|max for images with
  channels) or layout=channels (count: how many of the pixels' channels); black and white: the levels known, for the
  shares of clipped values.
  """
  from .. import image_analysis
  image_path, denied = readable_file(request.args.get('image_url'))
  if denied:
    return denied
  parsed, error = _analysis_request(image_path)
  if error:
    return error
  image, region, layout, levels = parsed
  start = time.time()
  result = image_analysis.analyze(image, region, layout, **levels)
  body = json.dumps(result, separators=(',', ':'))
  return Response(body, mimetype='application/json', headers={'Server-Timing': f"analysis;dur={1000 * (time.time() - start):.0f}"})


@app.route("/api/v1/output/image/highlight", methods=['GET'])
@login_required
def get_image_highlight():
  """
  Which pixels of a region of an image have their values in a range [lo, hi], for the viewer to highlight them: the
  query of /analysis, with lo, hi, shown (1 or 0 per channel: those whose values are compared) and max_pixels (the
  mask's size: it is downsampled by a power of 2 to fit, default 2M).
  Answers the mask, binary: its cells' share of pixels in the range (0 to 255), then of those out of it, h x w bytes
  each. Headers: X-Mask-Shape (h,w), X-Mask-Scale (pixels per cell, along x and y), X-Mask-Region (x,y,w,h, in the
  image's pixels), X-Mask-Selected and X-Mask-Total (pixels in the range, and with a value).
  """
  from .. import image_analysis
  image_path, denied = readable_file(request.args.get('image_url'))
  if denied:
    return denied
  parsed, error = _analysis_request(image_path)
  if error:
    return error
  image, region, layout, _ = parsed
  try:
    lo, hi = float(request.args['lo']), float(request.args['hi'])
    shown = [v.strip() not in ('0', '', 'false') for v in request.args.get('shown', '1').split(',')]
    max_pixels = min(image_analysis.MASK_PIXELS * 4, max(1024, int(request.args.get('max_pixels', image_analysis.MASK_PIXELS))))
  except (KeyError, ValueError):
    return jsonify({"error": "lo and hi must be numbers, max_pixels an integer"}), 400
  start = time.time()
  where, scale, inside, outside, selected, total = image_analysis.highlight(image, region, layout, lo, hi, shown, max_pixels)
  return Response(inside.tobytes() + outside.tobytes(), mimetype='application/octet-stream', headers={
    'X-Mask-Shape': f"{inside.shape[0]},{inside.shape[1]}",
    'X-Mask-Scale': str(scale),
    'X-Mask-Region': f"{where['x']},{where['y']},{where['w']},{where['h']}",
    'X-Mask-Selected': str(selected),
    'X-Mask-Total': str(total),
    'Server-Timing': f"highlight;dur={1000 * (time.time() - start):.0f}",
  })


# 3: the regions say the size of their difference (spot), and can be filtered by it
REGIONS_VERSION = 3

@app.route("/api/v1/output/image/access", methods=['POST'])
@login_required
@reads_only
def image_access():
  """
  A token to stream images from the image server (/iiif/, in the Authorization header) where the user's session
  isn't: the app of `qa mcp` shows them in a chat client's frame, which must never hold the user's token.
  JSON body: images, [{output_dir_url, path}] (at most tokens.MAX_IMAGES). Answers {token, expires_at}.
  The token reads these files from the image server and nothing else, for an hour (tokens.mint_for_images). A read:
  it gives what the caller can read already, for less time and to fewer places.
  """
  from flask import g
  from backend.database import db_session
  from .. import tokens as tokens_lib
  from urllib.parse import quote
  from ..files import path_from_url
  data = request.get_json(silent=True) or {}
  images = data.get('images')
  if not isinstance(images, list) or not images or len(images) > tokens_lib.MAX_IMAGES or not all(isinstance(image, dict) for image in images):
    return jsonify({"error": f"Which images? 'images' is a list of 1 to {tokens_lib.MAX_IMAGES} {{output_dir_url, path}}"}), 400
  paths = []
  for image in images:
    _, denied = readable_file(image.get('output_dir_url'), image.get('path'))
    if denied:
      return denied
    # the file the image server is asked for: readable_file may answer a copy the server keeps
    # (the folder's URL is encoded, the file's name isn't)
    if (path := path_from_url("/".join([image['output_dir_url'].rstrip("/"), quote(image['path'])]))) is not None:
      paths.append(path)
  secret, expires_at = tokens_lib.mint_for_images(g.actor, paths)
  db_session.commit()
  return jsonify({"token": secret, "expires_at": tokens_lib.iso(expires_at)}), 200, {'Cache-Control': 'no-store'}


@app.route("/api/v1/output/image/diff", methods=['POST'])
@login_required
@reads_only
def get_rois():
  """
  The regions where two images differ most, the largest difference first: [{x, y, w, h, peak_x, peak_y, value, diff}]
  JSON body: output_dir_url_new, output_dir_url_ref, path, path_ref (default: path), diff_type (yiq, ssim, ciede2000),
  count (default 20), min_size and max_size (optional, pixels: only the differences of that size, along their longest
  side). See image_diff.py.
  """
  data = request.get_json(silent=True) or {}
  if not data.get('path'):
    return jsonify({"error": "Missing 'path'"}), 400
  path_new, denied = readable_file(data.get('output_dir_url_new'), data['path'])
  if denied:
    return denied
  path_ref, denied = readable_file(data.get('output_dir_url_ref'), data.get('path_ref') or data['path'])
  if denied:
    return denied
  method = data.get('diff_type', 'yiq')
  if method not in METHODS:
    return jsonify({"error": f"Unknown diff_type {method}, use one of {', '.join(METHODS)}"}), 400
  count = min(100, max(1, int(data.get('count') or 20)))
  try:
    sizes = [int(data[k]) if data.get(k) not in (None, '') else None for k in ('min_size', 'max_size')]
  except (TypeError, ValueError):
    return jsonify({"error": "min_size and max_size are numbers of pixels"}), 400
  min_size, max_size = [s if s and s > 0 else None for s in sizes]
  for label, path in (('new', path_new), ('reference', path_ref)):
    if not path.is_file():
      return jsonify({"error": f"The {label} run has no {path.name}"}), 404

  stats = [path_new.stat(), path_ref.stat()]
  key = json.dumps([REGIONS_VERSION, str(path_new), str(path_ref), [(s.st_size, s.st_mtime_ns) for s in stats], method, count, min_size, max_size])
  cached = regions_cache_dir / f"{hashlib.sha1(key.encode()).hexdigest()}.json"
  try:
    return Response(cached.read_bytes(), mimetype='application/json', headers={'X-Regions-Cache': 'hit'})
  except FileNotFoundError:
    pass

  start = time.time()
  images = []
  for label, path in (('new', path_new), ('reference', path_ref)):
    image, _, error = maybe_memmapped_read_image(path)
    if error:
      return unreadable_image(error, f"Can't read the {label} image: {error}")
    images.append(image)
  image_new, image_ref = images
  if image_new.shape[:2] != image_ref.shape[:2]:
    (h1, w1), (h2, w2) = image_new.shape[:2], image_ref.shape[:2]
    return jsonify({"error": f"The images have different sizes: {w1}x{h1} and {w2}x{h2}"}), 400
  decoded = time.time()
  delta, factor = difference_map(image_new, image_ref, method)
  body = json.dumps(find_regions(delta, factor, image_new.shape, count, min_size, max_size)).encode()
  tmp = cached.with_name(f"{cached.name}.{os.getpid()}.{threading.get_ident()}.tmp")
  tmp.write_bytes(body)
  tmp.rename(cached)
  timing = f"decode;dur={1000 * (decoded - start):.0f}, compare;dur={1000 * (time.time() - decoded):.0f}"
  return Response(body, mimetype='application/json', headers={'X-Regions-Cache': 'miss', 'Server-Timing': timing})


# --- Tiles from the images' own values (see value_tiles.py) ---

# 1: the first tiles; 2: integers of more than 16 bits by their bit depth. In the cache's keys, so that a change to how they're computed doesn't serve old ones
VALUE_TILES_VERSION = 2
# The tiles of a file don't change while it doesn't: browsers keep them a while, e.g. while users try adjustments back
# and forth. Private: they need the user's access to the files.
TILE_CACHE_CONTROL = 'private, max-age=3600'


def _tile_index():
  """scale, x, y (the tile's index) from the query, or raises ValueError"""
  scale, tx, ty = (int(request.args[k]) for k in ('scale', 'x', 'y'))
  return scale, tx, ty


def _readable_image(url):
  """
  (the decoded image at a URL the caller can read, its path, its values' bit depth if its reader says it, None), or
  (None, None, None, an error response)
  """
  image_path, denied = readable_file(url)
  if denied:
    return None, None, None, denied
  if not image_path.is_file():
    return None, None, None, (jsonify({"error": f"Cannot find {image_path.name}"}), 404)
  image, meta, error = maybe_memmapped_read_image(image_path)
  if error:
    return None, None, None, unreadable_image(error)
  # e.g. raws read by cde: 10-bit values in 64-bit integers
  return image, image_path, (sensor_info(meta) or {}).get('bit_depth'), None


def _file_key(path):
  stat = path.stat()
  return [str(path), stat.st_size, stat.st_mtime_ns]


@app.route("/api/v1/output/image/levels-tile", methods=['GET'])
@login_required
def get_levels_tile():
  """
  A tile of an image with display adjustments applied to its own values (16-bit, float...), as an 8-bit PNG: the image
  viewer shows it over its own rendering of the image server's 8-bit tiles, which lose what's under a displayed step.
  Query: image_url, scale (a power of 2: image pixels per cell, along x and y), x and y (the tile's index: tiles have
  value_tiles.TILE cells), channel (rgb, r, g, b, luma), exposure (stops: a gain of 2^exposure), gamma, brightness
  (-255 to 255), contrast. Like the viewer's
  adjustments (webapp/src/image-viewer/adjustments.js). Zoomed out, cells average their pixels.
  """
  from . import value_tiles
  try:
    scale, tx, ty = _tile_index()
    channel = request.args.get('channel', 'rgb')
    if channel not in value_tiles.CHANNELS:
      raise ValueError(f"channel is one of {', '.join(value_tiles.CHANNELS)}")
    tone = {
      'channel': channel,
      'exposure': min(16.0, max(-16.0, float(request.args.get('exposure', 0)))),
      'gamma': min(10.0, max(0.05, float(request.args.get('gamma', 1)))),
      'brightness': min(255.0, max(-255.0, float(request.args.get('brightness', 0)))),
      'contrast': min(10.0, max(0.0, float(request.args.get('contrast', 1)))),
    }
  except (KeyError, ValueError) as e:
    return jsonify({"error": f"scale, x and y are integers, exposure, gamma, brightness and contrast numbers: {e}"}), 400
  image, image_path, bits, error = _readable_image(request.args.get('image_url'))
  if error:
    return error
  start = time.time()
  try:
    level = None
    if scale >= value_tiles.CACHED_SCALE:
      level = cached_array(['levels', VALUE_TILES_VERSION, _file_key(image_path)], lambda: value_tiles.mean_level(image))
    body = value_tiles.png(value_tiles.levels_tile(image, scale, tx, ty, tone, level, bits))
  except ValueError as e:
    return jsonify({"error": str(e)}), 400
  return Response(body, mimetype='image/png', headers={
    'Cache-Control': TILE_CACHE_CONTROL,
    'Server-Timing': f"tile;dur={1000 * (time.time() - start):.0f}",
  })


@app.route("/api/v1/output/image/diff-tile", methods=['GET'])
@login_required
def get_diff_tile():
  """
  A tile of the difference of two images' own values in each cell, per channel: the image viewer's difference shows
  any change with it, at any zoom (changes of 16-bit images are lost in 8 bits).
  Query: image_url and image_url_ref (the first image minus the second), scale, x, y (like /levels-tile), and
  aggregation: what a cell keeps of its pixels' differences when zoomed out (value_tiles.AGGREGATIONS). max (the
  default): the largest, so that one changed pixel shows at any zoom; rms: their root mean square; mean: their mean.
  The last two for differences like noise, where the largest lights up everything. A cell with any difference is
  never coded as none.
  Answers the codes of the differences (value_tiles.encode_differences: 0 for none, then a log scale), zlib-compressed:
  h x w x 3 bytes, h and w in X-Tile-Shape. Images of other sizes, or that can't be compared, answer 400.
  """
  from . import value_tiles
  try:
    scale, tx, ty = _tile_index()
  except (KeyError, ValueError) as e:
    return jsonify({"error": f"scale, x and y are integers: {e}"}), 400
  aggregation = request.args.get('aggregation', 'max')
  try:
    value_tiles.check_aggregation(aggregation)
  except ValueError as e:
    return jsonify({"error": str(e)}), 400
  a, path_a, bits_a, error = _readable_image(request.args.get('image_url'))
  if error:
    return error
  b, path_b, bits_b, error = _readable_image(request.args.get('image_url_ref'))
  if error:
    return error
  start = time.time()
  try:
    scales = value_tiles.check_pair(a, b, (bits_a, bits_b))
    level = None
    if scale >= value_tiles.CACHED_SCALE:
      # max: the key it always had, so that the levels already cached are still used
      key = ['diff', VALUE_TILES_VERSION, _file_key(path_a), _file_key(path_b)] + ([] if aggregation == 'max' else [aggregation])
      level = cached_array(key, lambda: value_tiles.diff_level(a, b, scales, aggregation))
    codes = value_tiles.diff_tile(a, b, scale, tx, ty, level, scales, aggregation)
  except ValueError as e:
    return jsonify({"error": str(e)}), 400
  return Response(value_tiles.compress(codes), mimetype='application/octet-stream', headers={
    'X-Tile-Shape': f"{codes.shape[0]},{codes.shape[1]}",
    'Cache-Control': TILE_CACHE_CONTROL,
    'Server-Timing': f"tile;dur={1000 * (time.time() - start):.0f}",
  })
