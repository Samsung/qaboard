#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   # the backend's (backend/pyproject.toml), without python-ldap and python3-saml
#   "flask",
#   "flask-cors",
#   "flask-login",
#   "flask-swagger-ui",
#   "sqlalchemy>=2.1",
#   "sqlalchemy-utils>=0.43",
#   "alembic",
#   "psycopg2-binary",
#   "greenlet",
#   "ujson",
#   "numpy",
#   "pytz",
#   "tzdata",
#   "pyyaml",
#   "requests",
#   "simplejson",
#   "gitpython",
#   "redis",
#   "click",
#   "rich",
#   "joblib",
#   "psutil",
#   "sentry-sdk[flask]",
#   "prometheus-client",
#   "celery",
#   "scipy",
#   "scikit-image",
#   "pillow",
#   "av",
#   "boto3",
#   "joserfc",
#   "google-re2",
# ]
# ///
"""
Times what the image viewer asks the API on 200-megapixel images, and the memory it takes: the values under the pointer
(the first time, then moving along a diagonal of the zoomed out image), levels and difference tiles at each zoom, the
analysis and the highlight of the whole image. For pyramidal and stripped TIFFs, and raws read by a site's readers.

  uv run backend/benchmarks/bench_api.py --seed                    # first, a database (only for the token)
  uv run backend/benchmarks/bench_pixels.py --files /tmp/pixels    # makes 5 GB of images there, kept for the next time
  uv run backend/benchmarks/bench_pixels.py --files /tmp/pixels --only 'hover.*tiff'
  uv run backend/benchmarks/bench_pixels.py --files /tmp/pixels --json /tmp/before.json --backend other-checkout/backend

Each case is a process of its own that starts without any decoded image, so that memory peaks don't mix. `first` is its
first request, `next` the median of the following ones (each on other pixels). `anon` is the most memory the process
allocated beyond what it had before the first request, `mapped` the most of its memory-mapped files in memory: the system
takes that back when it needs to. `disk` is what the image cache holds at the end. `answers` is a checksum of all the
answers, to compare versions.
"""
import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_api import setup_environment  # noqa: E402

WIDTH, HEIGHT = 16384, 12288
IMAGES = ('rgb8_jpeg.tiff', 'rgb8_deflate.tiff', 'rgb16_deflate.tiff', 'rgb16_plain.tiff', 'rgb8_strips.tiff', 'array.raw', 'memmap.map')
PAIRS = {'rgb8_jpeg.tiff': 'rgb8_jpeg_ref.tiff', 'rgb16_deflate.tiff': 'rgb16_deflate_ref.tiff', 'array.raw': 'array_ref.raw', 'memmap.map': 'memmap_ref.map'}
SCALES = (1, 2, 4, 8, 16, 32, 64)


def parse_args():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('--db', default=os.environ.get('BENCH_DB', 'postgresql://qaboard@localhost:5433/qaboard_bench'))
  parser.add_argument('--backend', type=Path, default=Path(__file__).resolve().parent.parent, help='the backend/ folder to benchmark')
  parser.add_argument('--files', type=Path, help="where the images are made, and kept: the next time they're there already (default: a temporary folder)")
  parser.add_argument('--only', help='only run the cases whose name matches this regular expression')
  parser.add_argument('--json', type=Path, help='save the results there')
  parser.add_argument('--case', help=argparse.SUPPRESS) # in the process of a case
  return parser.parse_args()


# ---------------------------------------------------------------------------
# The images
# ---------------------------------------------------------------------------
def scene(top, dtype, channels, noise, changed=False):
  """Smooth shapes with some noise, made by bands: as floats, 200 MP in color wouldn't fit in memory"""
  import numpy as np
  rng = np.random.default_rng(0)
  shape = (HEIGHT, WIDTH, channels) if channels > 1 else (HEIGHT, WIDTH)
  image = np.empty(shape, dtype=dtype)
  x = np.cos(np.linspace(0, 14, WIDTH, dtype=np.float32))
  grain = rng.integers(0, noise + 1, (512, *shape[1:]), dtype=dtype)
  for start in range(0, HEIGHT, 512):
    y = np.sin(np.linspace(0, 9, HEIGHT, dtype=np.float32)[start:start + 512])[:, None]
    base = (0.5 + 0.35 * y * x) * top
    band = np.stack([base, base * 0.8, top - base * 0.9], axis=2) if channels == 3 else base
    image[start:start + 512] = band.astype(dtype) + grain
  if changed:
    for i in range(40):
      y, x0 = (i * 2909) % (HEIGHT - 300), (i * 4099) % (WIDTH - 300)
      image[y:y + 7 * i + 1, x0:x0 + 5 * i + 1] += dtype(3 * i + 1)
  return image


def jpeg_tiles(image, tile):
  import io
  import numpy as np
  from PIL import Image
  for y in range(0, image.shape[0], tile):
    for x in range(0, image.shape[1], tile):
      cells = image[y:y + tile, x:x + tile]
      cells = np.pad(cells, [(0, tile - cells.shape[0]), (0, tile - cells.shape[1]), (0, 0)], mode='edge')
      buffer = io.BytesIO()
      Image.fromarray(cells).save(buffer, 'JPEG', quality=90, subsampling=0)
      yield buffer.getvalue()


def write_pyramid(path, image, jpeg=False, tile=256):
  import tifffile
  # tifffile encodes JPEG with imagecodecs, which the backend doesn't have: we do, and it only looks whether it could
  tifffile.TIFF.COMPRESSORS._codecs[7] = None
  levels = [image]
  while max(levels[-1].shape[:2]) > tile:
    levels.append(levels[-1][::2, ::2])
  with tifffile.TiffWriter(path, bigtiff=True) as tiff:
    for i, level in enumerate(levels):
      options = dict(tile=(tile, tile), subfiletype=1 if i else 0, metadata=None)
      if jpeg:
        tiff.write(jpeg_tiles(level, tile), shape=level.shape, dtype=level.dtype, compression='jpeg', photometric='ycbcr', subsampling=(1, 1), **options)
      else:
        tiff.write(level, compression='zlib', compressionargs={'level': 1}, predictor=True, photometric='rgb', **options)


def make_images(folder):
  import numpy as np
  import tifffile
  start = time.perf_counter()
  folder.mkdir(parents=True, exist_ok=True)
  for name, changed in (('', False), ('_ref', True)):
    image = scene(230, np.uint8, 3, 5, changed)
    write_pyramid(folder / f'rgb8_jpeg{name}.tiff', image, jpeg=True)
    if not changed:
      write_pyramid(folder / 'rgb8_deflate.tiff', image)
      tifffile.imwrite(folder / 'rgb8_strips.tiff', image, compression='zlib', compressionargs={'level': 1}, rowsperstrip=16, photometric='rgb', metadata=None)
    del image
    image = scene(60000, np.uint16, 3, 15, changed)
    write_pyramid(folder / f'rgb16_deflate{name}.tiff', image)
    if not changed:
      tifffile.imwrite(folder / 'rgb16_plain.tiff', image, photometric='rgb', metadata=None)
    del image
    scene(60000, np.uint16, 1, 255, changed).tofile(folder / f'array{name}.raw')
    # the same file, for the other reader
    os.link(folder / f'array{name}.raw', folder / f'memmap{name}.map')
  (folder / 'done').touch()
  print(f"made the images in {time.perf_counter() - start:.0f} s: {folder}", file=sys.stderr)


# --- Sites' readers of raws: one returns an array, the other a memory map of the file
SENSOR = {'cfa': 'RGGB', 'bit_depth': 16}

def read_array(path):
  import numpy as np
  return np.fromfile(path, dtype=np.uint16).reshape(-1, WIDTH), SENSOR

def read_memmap(path):
  import numpy as np
  return np.memmap(path, dtype=np.uint16, mode='r').reshape(-1, WIDTH), SENSOR


# ---------------------------------------------------------------------------
# Memory
# ---------------------------------------------------------------------------
class Memory:
  """The most memory of this process, in MB beyond what it had: looked at every few ms, while threads allocate"""
  def __init__(self):
    self.before = self.now()
    self.peak = {'anon': 0.0, 'mapped': 0.0}
    self.stopped = threading.Event()
    self.thread = threading.Thread(target=self._watch, daemon=True)
    self.thread.start()

  @staticmethod
  def now():
    status = Path('/proc/self/status').read_text()
    return {name: int(m.group(1)) / 1000 if (m := re.search(rf'^{field}:\s+(\d+) kB', status, re.M)) else 0
            for name, field in (('anon', 'RssAnon'), ('mapped', 'RssFile'))}

  def _watch(self):
    while not self.stopped.wait(0.004):
      self._look()

  def _look(self):
    for name, value in self.now().items():
      self.peak[name] = max(self.peak[name], value - self.before[name])

  def stop(self):
    self.stopped.set()
    self.thread.join()
    self._look()
    return {name: round(value) for name, value in self.peak.items()}


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------
def case_names():
  names = [f'{what}: {image}' for image in IMAGES for what in ('hover', 'hover, not in the page cache')]
  names += [f'{what}: {image}' for image in ('rgb8_jpeg.tiff', 'rgb16_deflate.tiff', 'rgb16_plain.tiff', 'array.raw', 'memmap.map') for what in ('analysis', 'highlight')]
  names += [f'levels 1/{scale}: {image}' for image in PAIRS for scale in SCALES]
  names += [f'diff 1/{scale}: {image}' for image in PAIRS for scale in SCALES]
  names += ['diff rms 1/8: rgb16_deflate.tiff', 'hover: 8 images at once']
  return names


def requests_of(name, folder):
  """The URLs of a case's requests"""
  what, image = name.split(': ')
  def url(image):
    return f'/s{folder}/{image}'
  def get(path, **query):
    return f'/api/v1/output/image/{path}?{urlencode(query)}'
  if what.startswith('hover'):
    # zoomed out, the pointer jumps over many pixels: each time another tile
    tiles = [(64 * (3 + i), 64 * (5 + i * 150 // 200)) for i in range(201)]
    return [get('pixels', image_url=url(image), x=x, y=y, w=64, h=64, format='binary') for x, y in tiles]
  layout = {'layout': 'channels', 'count': 3} if image.endswith('.tiff') else {'layout': 'cfa', 'period': 2, 'cells': '0,1,1,2'}
  # the whole image, then views moved by a few pixels
  views = [{'x': 3 * i, 'y': 5 * i, 'w': WIDTH - 3 * i, 'h': HEIGHT - 5 * i} for i in range(4)]
  if what == 'analysis':
    return [get('analysis', image_url=url(image), **layout, **view, black=1000, white=60000) for view in views]
  if what == 'highlight':
    levels = (50, 80) if 'rgb8' in image else (20000, 30000)
    return [get('highlight', image_url=url(image), **layout, **view, lo=levels[0] + i, hi=levels[1], shown='1,1,1') for i, view in enumerate(views)]
  scale = int(what.split('/')[1])
  # a view of about 1000 x 750 pixels in the middle of the image
  side = 256 * scale
  columns, rows = -(-WIDTH // side), -(-HEIGHT // side)
  tiles = [(x, y) for y in range(rows // 3, min(rows, rows // 3 + 3)) for x in range(columns // 3, min(columns, columns // 3 + 4))]
  if what.startswith('levels'):
    return [get('levels-tile', image_url=url(image), scale=scale, x=x, y=y, exposure=0.5, gamma=1.2) for x, y in tiles]
  other = {'image_url_ref': url(PAIRS[image]), **({'aggregation': 'rms'} if 'rms' in what else {})}
  return [get('diff-tile', image_url=url(image), **other, scale=scale, x=x, y=y) for x, y in tiles]


def drop_page_cache(folder):
  for path in folder.iterdir():
    if path.is_file():
      with open(path, 'rb') as file:
        os.fdatasync(file.fileno())
        os.posix_fadvise(file.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


def run_case(name, folder, cache):
  import backend  # noqa: F401
  import qaboard.images
  from backend import tokens
  from backend.flask_app import app
  from backend.database import db_session
  from backend.models import User
  from PIL import Image
  logging.getLogger('backend.requests').setLevel(logging.WARNING)
  readers = tuple(qaboard.images.Reader(extension, frozenset({extension}), read) for extension, read in (('.raw', read_array), ('.map', read_memmap)))
  qaboard.images.site_readers = lambda: readers
  user = User.query.filter(User.is_admin.is_(True)).order_by(User.id).first()
  if user is None:
    user = User(user_name='bench_pixels', full_name='Bench', email='bench_pixels@example.com', login_type='LOCAL', is_admin=True, data={})
    db_session.add(user)
    db_session.flush()
  _, secret = tokens.mint(user, 'bench_pixels', ['read'])
  db_session.commit()
  db_session.remove()

  def ask(url):
    """(ms, bytes of the answer, its checksum)"""
    start = time.perf_counter()
    response = app.test_client().get(url, headers={'Authorization': f'Bearer {secret}'})
    body = response.data
    elapsed = 1000 * (time.perf_counter() - start)
    if response.status_code != 200:
      raise RuntimeError(f"{url}: {response.status_code} {body[:400]!r}")
    headers = [f'{name}: {value}' for name, value in sorted(response.headers) if name.startswith(('X-Pixels', 'X-Image', 'X-Mask', 'X-Tile'))]
    return elapsed, len(body), hashlib.sha256(body + '\n'.join(headers).encode()).hexdigest()

  # a small image first: imports, the database's connection
  small = folder / 'small.png'
  if not small.exists():
    Image.new('RGB', (300, 200), (1, 2, 3)).save(small)
  for path in ('pixels?x=0&y=0&w=64&h=64&format=binary', 'levels-tile?scale=1&x=0&y=0', 'analysis?x=0&y=0&w=9&h=9'):
    ask(f'/api/v1/output/image/{path}&image_url=/s{small}')
  cold_pages = 'page cache' in name
  if cold_pages:
    drop_page_cache(folder)
  memory = Memory()
  if name.endswith('8 images at once'):
    from concurrent.futures import ThreadPoolExecutor
    images = [*IMAGES, 'rgb16_deflate_ref.tiff']
    with ThreadPoolExecutor(8) as pool:
      answers = list(pool.map(lambda image: ask(requests_of(f'hover: {image}', folder)[0]), images))
    times = [max(answers)[0], *(answer[0] for answer in answers)]
  else:
    urls = requests_of(name, folder)
    answers = [ask(urls[0])]
    if cold_pages:
      drop_page_cache(folder)
      drop_page_cache(cache)
    answers += [ask(url) for url in urls[1:]]
    times = [answer[0] for answer in answers]
  peak = memory.stop()
  disk = sum(path.stat().st_blocks * 512 for path in cache.rglob('*') if path.is_file()) / 1e6
  print(json.dumps({'first': times[0], 'next': statistics.median(times[1:]) if times[1:] else None, 'slowest': max(times[1:], default=None), **peak,
                    'disk': round(disk), 'bytes': answers[-1][1], 'answers': hashlib.sha256(''.join(answer[2] for answer in answers).encode()).hexdigest()[:12]}))


def main():
  args = parse_args()
  if args.case:
    setup_environment(args)
    return run_case(args.case, args.files, Path(os.environ['QABOARD_IMAGE_CACHE_DIR']))
  with tempfile.TemporaryDirectory(prefix='qaboard-bench-') as temporary:
    # resolved: symlinks aren't what's timed
    folder = Path(os.path.realpath(args.files or Path(temporary) / 'files'))
    if not (folder / 'done').exists():
      shutil.rmtree(folder, ignore_errors=True)
      make_images(folder)
    results = {}
    print(f"{'case':<50} {'first':>8} {'next':>8} {'slowest':>8} {'anon':>7} {'mapped':>7} {'disk':>7} {'answer':>10}  answers", file=sys.stderr)
    # next to the images: temporary folders can be in memory
    cache = folder / f'cache-{os.getpid()}'
    for name in case_names():
      if args.only and not re.search(args.only, name):
        continue
      shutil.rmtree(cache, ignore_errors=True)
      environment = {**os.environ, 'QABOARD_STORAGE_ROOTS': str(folder), 'QABOARD_IMAGE_CACHE_DIR': str(cache), 'QABOARD_DATA_DIR': str(Path(temporary) / 'data'), 'QABOARD_IMAGE_CACHE_GB': '4'}
      done = subprocess.run([sys.executable, __file__, '--db', args.db, '--backend', str(args.backend), '--files', str(folder), '--case', name], env=environment, capture_output=True, text=True)
      shutil.rmtree(cache, ignore_errors=True)
      if done.returncode:
        print(f"{name:<50} failed\n{done.stderr[-2000:]}", file=sys.stderr)
        results[name] = None
        continue
      r = results[name] = json.loads(done.stdout.splitlines()[-1])
      ms = {k: '' if r[k] is None else f'{r[k]:.1f}' for k in ('first', 'next', 'slowest')}
      print(f"{name:<50} {ms['first']:>8} {ms['next']:>8} {ms['slowest']:>8} {r['anon']:>7} {r['mapped']:>7} {r['disk']:>7} {r['bytes'] / 1e3:>7.1f} KB  {r['answers']}", file=sys.stderr, flush=True)
    if args.json:
      args.json.write_text(json.dumps(results, indent=2))
  return None


if __name__ == '__main__':
  main()
