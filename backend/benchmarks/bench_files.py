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
#   "tifffile",
#   "boto3",
#   "joserfc",
#   "google-re2",
# ]
# ///
"""
Times the endpoints whose time is in files and pixels: the image and video viewers' values (a pixel, a region, the
analysis of a view, tiles, where two images or videos differ), the listings of runs' files and of commits' artifacts,
upload plans, and exports. On files it makes in a temporary folder (images of 12 to 100 megapixels, a 10 s 1080p
video, a run of 2000 files, 200 runs to export, 5000 artifacts), where it points a few runs of bench_api.py's
database, which it puts back afterwards.

  uv run backend/benchmarks/bench_api.py --seed       # first, the runs (see there for the database)
  uv run backend/benchmarks/bench_files.py            # makes the files, times the endpoints: a few minutes
  uv run backend/benchmarks/bench_files.py --only 'analysis|highlight' --files /tmp/bench-files   # keeps the files for the next time
  uv run backend/benchmarks/bench_files.py --answers /tmp/before     # saves the answers, to compare those of two versions

`cold`: nothing is cached, neither on disk (the image cache) nor in the process: decoding included. `warm`: the next
requests, each on another pixel, region, tile, frame or view of the same files, as people move around: the same
request again is only timed where it says so. `peak`: the memory Python and numpy allocated for a cold request (and
with `warm`, for a warm one), without the memory-mapped images. With --fs, how many system calls each request makes on
the storage's files: on NFS each is a round trip, that a local disk hides.
"""
import argparse
import collections
import contextlib
import cProfile
import hashlib
import json
import logging
import os
import pstats
import random
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_api import BIG_PROJECT, setup_environment, sync_indexes  # noqa: E402


EXPORTED_RUNS = 200
RUN_FILES = 2000
ARTIFACTS = 5000
PLANNED_FILES = 1000
BUCKET = 's3://bench-files/'


def parse_args():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('--db', default=os.environ.get('BENCH_DB', 'postgresql://qaboard@localhost:5433/qaboard_bench'))
  parser.add_argument('--backend', type=Path, default=Path(__file__).resolve().parent.parent, help='the backend/ folder to benchmark')
  parser.add_argument('--files', type=Path, help="where the files are made, and kept: the next time they're there already (default: a temporary folder)")
  parser.add_argument('--repeat', type=int, default=5, help='warm requests')
  parser.add_argument('--cold', type=int, default=1, help='cold requests: the fastest counts')
  parser.add_argument('--keep-indexes', action='store_true')
  parser.add_argument('--only', help='only run the cases whose name matches this regular expression')
  parser.add_argument('--fs', action='store_true', help="Also count the calls to the file system on the storage's files, with strace")
  parser.add_argument('--memory', action='store_true', help='measure the memory allocated too: slower')
  parser.add_argument('--profile', action='store_true', help='what a warm request spends its time in (cProfile)')
  parser.add_argument('--answers', type=Path, help='save the answers in this folder')
  parser.add_argument('--json', type=Path, help='save the results there')
  return parser.parse_args()


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------
def scene(height, width, top, seed=0):
  """Something like a photo of values up to `top`, as float32: smooth shapes, with noise that repeats every 1024 rows"""
  import numpy as np
  rng = np.random.default_rng(seed)
  y = np.sin(np.linspace(0, 9, height, dtype=np.float32))[:, None]
  x = np.cos(np.linspace(0, 14, width, dtype=np.float32))[None, :]
  noise = rng.normal(0, 0.02, (1024, width)).astype(np.float32)
  image = 0.45 + 0.35 * y * x + np.tile(noise, (height // 1024 + 1, 1))[:height]
  return np.clip(image, 0, 1) * np.float32(top)


def changed(image, amount):
  """The image with a few regions changed, for the comparisons"""
  other = image.copy()
  height, width = image.shape[:2]
  rng = random.Random(1)
  for _ in range(30):
    y, x = rng.randrange(height - 200), rng.randrange(width - 200)
    other[y:y + rng.randrange(20, 200), x:x + rng.randrange(20, 200)] += image.dtype.type(amount)
  return other


def make_images(folder):
  import numpy as np
  import tifffile
  from PIL import Image
  rgb = scene(4000, 6000, 230)
  rgb = np.stack([rgb, rgb * 0.8, 230 - rgb * 0.7], axis=2).astype(np.uint8)
  for name, image in (('new', rgb), ('ref', changed(rgb, 9))):
    Image.fromarray(image).save(folder / f'photo_{name}.jpg', quality=92)
    Image.fromarray(image[:3000, :4000]).save(folder / f'photo_{name}.png', compress_level=1)
  gray = scene(8000, 12500, 65535).astype(np.uint16)
  for name, image in (('new', gray), ('ref', changed(gray, 40))):
    tifffile.imwrite(folder / f'gray16_{name}.tiff', image)
    image[:7000, :7200].tofile(folder / f'frame_{name}.raw')
  Image.fromarray(gray[:7000, :7200]).save(folder / 'gray16.png', compress_level=1)
  tifffile.imwrite(folder / 'float.tiff', scene(3000, 4000, 1))


def make_videos(folder):
  import av
  import numpy as np
  background = scene(1080 + 300, 1920, 200)
  for name, shift in (('new', 0), ('ref', 6)):
    with av.open(str(folder / f'clip_{name}.mp4'), 'w') as container:
      stream = container.add_stream('libx264', rate=30, options={'preset': 'ultrafast', 'crf': '20', 'g': '60'})
      context = stream.codec_context
      context.width, context.height, context.pix_fmt = 1920, 1080, 'yuv420p'
      for i in range(300):
        luma = background[i:i + 1080].astype(np.uint8)
        luma[400:500, 5 * i:5 * i + 120] = 235 - shift
        planes = np.concatenate([luma, np.full((540, 1920), 128, np.uint8)])
        for packet in stream.encode(av.VideoFrame.from_ndarray(planes, format='yuv420p')):
          container.mux(packet)
      for packet in stream.encode():
        container.mux(packet)


def make_run(folder, nb_files):
  """A run's files, in folders of 100: frames, crops, metrics... and qa's own. Returns its manifest"""
  manifest = {}
  names = ['log.txt', 'metrics.json', 'run.json', '.qaboard/local_changes.json']
  names += [f'{["frames", "masks/fine", "metrics", "debug/dma_out"][i // 100 % 4]}/{i // 100:03}/{["frame", "mask", "values", "dump"][i // 100 % 4]}_{i:05}.{["png", "png", "json", "bin"][i // 100 % 4]}'
            if nb_files > 200 else f'{["frames", "masks", "metrics", "dma_out"][i % 4]}/{["frame", "mask", "values", "dump"][i % 4]}_{i:05}.{["png", "png", "json", "bin"][i % 4]}'
            for i in range(nb_files - len(names))]
  for i, name in enumerate(names):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'x' * (10 + i % 90))
    if name not in ('log.txt', '.qaboard/local_changes.json'):
      manifest[name] = {'st_size': 10 + i % 90, 'md5': hashlib.md5(name.encode()).hexdigest()}
  return manifest


def make_artifacts(folder, subproject):
  """What `qa save-artifacts` saves: files with their SHA-256 in the manifests of a few groups, that share some"""
  groups = {'code': [], 'binaries': [], '__qaboard.yaml': ['qaboard.yaml']}
  for i in range(ARTIFACTS):
    groups['binaries' if i % 5 == 0 else 'code'].append(f'{"build/bin" if i % 5 == 0 else "src/module"}_{i % 50}/part{i % 7}/file_{i}.{"so" if i % 5 == 0 else "py"}')
  groups['binaries'] += groups['code'][:500]
  listed = {}
  for paths in groups.values():
    for path in paths:
      if path in listed:
        continue
      data = path.encode() * 5
      (folder / path).parent.mkdir(parents=True, exist_ok=True)
      (folder / path).write_bytes(data)
      listed[path] = {'st_size': len(data), 'sha256': hashlib.sha256(data).hexdigest(), 'executable': path.endswith('.so'), 'in_git': path.endswith('.py')}
  for group, paths in groups.items():
    manifest = folder / subproject / 'manifests' / f'{group}.json'
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({path: listed[path] for path in paths}))


def make_files(folder):
  start = time.perf_counter()
  (folder / "runs/images").mkdir(parents=True)
  make_images(folder / "runs/images")
  make_videos(folder / 'runs/images')
  for name in ('finished', 'running', 'refreshed'):
    manifest = make_run(folder / f'runs/{name}', RUN_FILES)
    if name != 'running':
      (folder / f'runs/{name}/manifest.outputs.json').write_text(json.dumps(manifest))
  flat = folder / 'runs/flat'
  flat.mkdir()
  for i in range(RUN_FILES):
    (flat / f'frame_{i:05}.png').write_bytes(b'x' * (i % 100))
  for i in range(EXPORTED_RUNS):
    make_run(folder / f'runs/exported/{i:03}', 40)
  make_artifacts(folder / 'artifacts', BIG_PROJECT.removeprefix('monorepo/algo/'))
  (folder / 'done').touch()
  print(f"made the files in {time.perf_counter() - start:.0f} s: {folder}", file=sys.stderr)


def read_raw(path):
  """The benchmark's raw format, like those of sites' readers: 16-bit rows of 7200 pixels, a Bayer sensor's"""
  import numpy as np
  return np.fromfile(path, dtype=np.uint16).reshape(-1, 7200), {'cfa': 'RGGB', 'bit_depth': 16}


# ---------------------------------------------------------------------------
# The database: a few of its runs have these files, for the time of the benchmark
# ---------------------------------------------------------------------------
class Pointed:
  """The runs and the commit whose files are ours. `restore()` puts the rows back"""
  def __init__(self, engine, storage):
    from sqlalchemy import text
    self.engine, self.text, self.before = engine, text, []
    with engine.begin() as conn:
      self.batch, self.commit_id, self.sha = conn.execute(text(
        "SELECT b.id, c.id, c.hexsha FROM ci_commits c JOIN batches b ON b.ci_commit_id = c.id WHERE c.project_id = :project AND b.label = 'default' "
        "AND length(c.hexsha) = 40 AND (SELECT count(*) FROM outputs o WHERE o.batch_id = b.id AND NOT o.deleted) >= :n ORDER BY c.id LIMIT 1"),
        {'project': BIG_PROJECT, 'n': EXPORTED_RUNS}).one()
      ids = [id for id, in conn.execute(text("SELECT id FROM outputs WHERE batch_id = :batch AND NOT deleted ORDER BY id LIMIT :n"), {'batch': self.batch, 'n': EXPORTED_RUNS})]
      others = [id for id, in conn.execute(text(
        "SELECT o.id FROM outputs o JOIN batches b ON b.id = o.batch_id JOIN ci_commits c ON c.id = b.ci_commit_id "
        "WHERE c.project_id = :project AND b.id <> :batch AND NOT o.deleted ORDER BY b.id, o.id LIMIT 4"), {'project': BIG_PROJECT, 'batch': self.batch})]
      self.exported, (self.finished, self.running, self.refreshed, self.uploading) = ids, others
      # the project of the runs that upload: with a bucket of its own
      runs = storage / 'runs'
      upload = storage / 'uploads' / BIG_PROJECT / '-' / self.sha[:2] / self.sha[2:] / 'output' / 'linux' / 'scene'
      self._save(conn, 'outputs', [*ids, *others])
      for id, folder in [*zip(ids, (runs / 'exported' / f'{i:03}' for i in range(len(ids)))), (self.finished, runs / 'finished'), (self.running, runs / 'running'),
                         (self.refreshed, runs / 'refreshed'), (self.uploading, upload)]:
        conn.execute(text("UPDATE outputs SET output_dir_override = :folder, storage_url = NULL, is_running = :running, is_pending = :pending, "
                          "data = (coalesce(data::jsonb, '{}') || cast(:data AS jsonb)) WHERE id = :id"),
                     {'folder': str(folder), 'running': id == self.running, 'pending': id in (self.running, self.uploading), 'id': id,
                      'data': json.dumps({'uploads_files': True} if id == self.uploading else {})})
      # what the web app names runs with
      conn.execute(text("UPDATE outputs SET public_id = 'bench' || translate(lpad(id::text, 11, '0'), '0189', 'wxyz') WHERE id = ANY(:ids)"), {'ids': ids})
      conn.execute(text("UPDATE outputs SET storage_url = :url WHERE id = :id"), {'url': f'{BUCKET}{BIG_PROJECT}/-/run/', 'id': self.uploading})
      self._save(conn, 'ci_commits', [self.commit_id])
      conn.execute(text("UPDATE ci_commits SET commit_dir_override = :folder WHERE id = :id"),
                   {'folder': f"{storage / 'artifacts'}/{BIG_PROJECT.removeprefix('monorepo/algo/')}", 'id': self.commit_id})
      self.bucket = conn.execute(text("INSERT INTO buckets (scope, url, options, purposes, enabled, created_at, updated_at) "
                                      "VALUES (:scope, :url, cast(:options AS jsonb), '[\"runs\", \"artifacts\"]', true, now(), now()) RETURNING id"), {
        'scope': BIG_PROJECT, 'url': BUCKET, 'options': json.dumps({'provider': 'aws', 'bucket': 'bench-files', 'prefix': '', 'region': 'us-east-1', 'credentials': 'server', 'inline_max': 1024})}).scalar_one()

  def _save(self, conn, table, ids):
    self.before.append((table, ids))
    conn.execute(self.text(f"DROP TABLE IF EXISTS bench_files_{table}"))
    conn.execute(self.text(f"CREATE TABLE bench_files_{table} AS SELECT * FROM {table} WHERE id = ANY(:ids)"), {'ids': ids})

  def restore(self):
    columns = {'outputs': ('public_id', 'output_dir_override', 'storage_url', 'is_running', 'is_pending', 'data'), 'ci_commits': ('commit_dir_override', 'storage_url', 'data')}
    with self.engine.begin() as conn:
      for table, _ in self.before:
        conn.execute(self.text(f"UPDATE {table} t SET {', '.join(f'{c} = b.{c}' for c in columns[table])} FROM bench_files_{table} b WHERE b.id = t.id"))
        conn.execute(self.text(f"DROP TABLE bench_files_{table}"))
      conn.execute(self.text("DELETE FROM buckets WHERE id = :id"), {'id': self.bucket})


# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------
def cases(storage, runs):
  """(name, request(i): (method, url, query, JSON body) of the i-th request, options). i is 0 for the cold one, then 1, 2..."""
  images = f"/s{storage}/runs/images"
  project = {'project': BIG_PROJECT}
  def image(name):
    return {'image_url': f'{images}/{name}'}
  def get(path, query):
    return lambda i: ('GET', f'/api/v1{path}', query(i) if callable(query) else query, None)
  def post(path, body, query=None):
    return lambda i: ('POST', f'/api/v1{path}', query or {}, body(i) if callable(body) else body)
  found = []
  sizes = {'photo_new.jpg': (6000, 4000), 'photo_new.png': (4000, 3000), 'gray16.png': (7200, 7000), 'gray16_new.tiff': (12500, 8000),
           'frame_new.raw': (7200, 7000), 'float.tiff': (4000, 3000)}
  for name in sizes:
    found.append((f'pixel: {name}', get('/output/image/pixel', lambda i, name=name: {**image(name), 'x': 1000 + 37 * i, 'y': 900 + 111 * i})))
  for name in ('photo_new.jpg', 'gray16_new.tiff'):
    region = lambda i: {'x': 640 + 64 * i, 'y': 1280 + 64 * i, 'w': 64, 'h': 64}
    found.append((f'pixels: {name}', get('/output/image/pixels', lambda i, name=name: {**image(name), **region(i)})))
    found.append((f'pixels: binary, {name}', get('/output/image/pixels', lambda i, name=name: {**image(name), **region(i), 'format': 'binary'})))
  bayer = {'layout': 'cfa', 'period': 2, 'cells': '0,1,1,2'}
  layouts = {'photo_new.jpg': {'layout': 'channels', 'count': 3}, 'gray16_new.tiff': {'black': 1000, 'white': 60000}, 'frame_new.raw': bayer,
             'float.tiff': {'black': 0.1, 'white': 0.8}}
  for name, layout in layouts.items():
    width, height = sizes[name]
    # the whole image, then views moved by a few pixels
    view = lambda i, width=width, height=height: {'x': 3 * i, 'y': 5 * i, 'w': width - 3 * i, 'h': height - 5 * i}
    found.append((f'analysis: {name}', get('/output/image/analysis', lambda i, name=name, layout=layout, view=view: {**image(name), **layout, **view(i)})))
    found.append((f'analysis: same view, {name}', get('/output/image/analysis', {**image(name), **layout, **view(1)})))
    # people drag the range on the same view
    levels = (0.2, 0.4) if name.startswith('float') else (50, 80) if name.startswith('photo') else (20000, 30000)
    found.append((f'highlight: {name}', get('/output/image/highlight', lambda i, name=name, layout=layout, view=view, levels=levels: {
      **image(name), **{k: v for k, v in layout.items() if k not in ('black', 'white')}, **view(0), 'lo': levels[0] * (1 + i / 50), 'hi': levels[1], 'shown': '1,1,1'})))
  pairs = {'photo.jpg': ('photo_new.jpg', 'photo_ref.jpg'), 'photo.png': ('photo_new.png', 'photo_ref.png'), 'gray16.tiff': ('gray16_new.tiff', 'gray16_ref.tiff')}
  for name, (new, ref) in pairs.items():
    for method in ('yiq', 'ssim', 'ciede2000'):
      if method != 'yiq' and name == 'photo.png':
        continue
      # another number of regions: found again
      found.append((f'diff: {method}, {name}', post('/output/image/diff', lambda i, new=new, ref=ref, method=method: {
        'output_dir_url_new': images, 'output_dir_url_ref': images, 'path': new, 'path_ref': ref, 'diff_type': method, 'count': 20 + i})))
  for name, scales in (('photo.jpg', (1, 8, 16)), ('gray16.tiff', (1, 4, 8, 16))):
    new, ref = pairs[name]
    for scale in scales:
      nb = 6000 // (256 * scale) or 1
      def tile(i, scale=scale, nb=nb):
        return {'scale': scale, 'x': i % nb, 'y': i // nb % max(1, 4000 // (256 * scale))}
      found.append((f'diff-tile: 1/{scale}, {name}', get('/output/image/diff-tile', lambda i, new=new, ref=ref, tile=tile: {**image(new), 'image_url_ref': f'{images}/{ref}', **tile(i)})))
      found.append((f'levels-tile: 1/{scale}, {name}', get('/output/image/levels-tile', lambda i, new=new, tile=tile: {**image(new), **tile(i), 'exposure': 0.5, 'gamma': 1.2 + i / 50})))
    found.append((f'diff-tile: rms 1/8, {name}', get('/output/image/diff-tile', lambda i, new=new, ref=ref: {**image(new), 'image_url_ref': f'{images}/{ref}', 'scale': 8, 'x': i % 2, 'y': i // 2 % 2, 'aggregation': 'rms'})))
  video = {'video_url': f'{images}/clip_new.mp4'}
  found += [
    ('video: info', get('/output/video/info', video)),
    ('video: pixels, next frames', get('/output/video/pixels', lambda i: {**video, 'frame': 100 + i, 'x': 200, 'y': 200, 'w': 64, 'h': 64, 'format': 'binary'})),
    ('video: pixels, same frame', get('/output/video/pixels', lambda i: {**video, 'frame': 100, 'x': 64 * i, 'y': 200, 'w': 64, 'h': 64, 'format': 'binary'})),
    ('video: pixels, frames back', get('/output/video/pixels', lambda i: {**video, 'frame': 250 - i, 'x': 200, 'y': 200, 'w': 64, 'h': 64, 'format': 'binary'})),
    ('video: diff', post('/output/video/diff', lambda i: {'output_dir_url_new': images, 'output_dir_url_ref': images, 'path': 'clip_new.mp4', 'path_ref': 'clip_ref.mp4', 'count': 20 + (i > 0)})),
    # files
    ('files: authorize', get('/files/authorize', lambda i: {'path': f'{storage}/runs/flat/frame_{i:05}.png'})),
    ('files: run of a folder', get('/files/run', lambda i: {'path': f'{storage}/runs/exported/{i:03}/frames'})),
    ('files: listing, 2000 files', lambda i: ('GET', f'/s{storage}/runs/flat/', {}, None)),
    ('manifest: saved', get(f'/output/{runs.finished}/manifest', {})),
    ('manifest: running', get(f'/output/{runs.running}/manifest', {})),
    ('manifest: refreshed', post(f'/output/{runs.refreshed}/manifest', {})),
    # commits' artifacts
    ('artifacts: files', get(f'/commit/{runs.sha}/artifacts', {**project, 'shared': 1})),
    ('artifacts: groups', get(f'/commit/{runs.sha}/artifacts/groups', project)),
    ('artifacts: of a commit', get('/project/artifacts', {**project, 'commit': runs.sha})),
    ('artifacts: upload plan', post(f'/commit/{runs.sha}/artifacts/upload-plan', {'files': [
      {'path': f'build/lib/file_{i}.so', 'size': 5000 + i, 'sha256': hashlib.sha256(str(i).encode()).hexdigest()} for i in range(PLANNED_FILES)]}, project)),
    ('run: upload plan', post(f'/output/{runs.uploading}/upload-plan', {'files': [
      {'path': f'frames/file_{i}.png', 'size': 5000 + i, 'sha256': hashlib.sha256(str(i).encode()).hexdigest()} for i in range(PLANNED_FILES)]})),
  ]
  exported = [{'id': id, 'side': 'new'} for id in runs.exported]
  for name, files, extra in (('png', '**/*.png', {}), ('all files', '**/*', {}), ('a file', 'metrics.json', {'file_in_names': 'auto'}), ('folders', 'dma_out', {})):
    body = {**project, 'runs': exported, 'files': files, 'template': '{input}__{run}__{file}__{side}', 'folder': {'id': '0badcafe'}, **extra}
    found.append((f'export: preview, {name}', post('/exports/preview', body)))
    found.append((f'export: zip preview, {name}', post('/exports/zip/preview', body)))
  by_public_id = [{'id': f"bench{id:011}".translate(str.maketrans('0189', 'wxyz')), 'side': 'new'} for id in runs.exported]
  found.append(('export: preview, runs by public id', post('/exports/preview', {
    **project, 'runs': by_public_id, 'files': 'metrics.json', 'template': '{input}__{run}__{file}__{side}', 'folder': {'id': '0badcafe'}})))
  zipped = {**project, 'runs': exported[:100], 'files': '**/*', 'template': '{input}__{run}__{file}__{side}'}
  found.append(('export: zip, 100 runs', post('/exports/zip', zipped)))
  return found


def forget(cache):
  """Nothing is decoded nor computed yet, in this process and on disk"""
  for path in cache.rglob('*'):
    if path.is_file():
      path.unlink()
  from backend import image_analysis, videos
  from backend.api import image, value_tiles
  image._opened.clear()
  value_tiles._scales_of_files.clear()
  videos.readers = videos.Readers()
  for module in (image, image_analysis, value_tiles, videos):
    # caches of newer versions
    if hasattr(module, 'forget_all'):
      module.forget_all()


def save_answer(folder, name, i, response):
  folder.mkdir(parents=True, exist_ok=True)
  path = folder / f"{re.sub('[^a-z0-9]+', '-', name.lower())}-{i}"
  body = response.get_json(silent=True)
  headers = {k: v for k, v in response.headers.items() if k.startswith('X-') and 'Cache' not in k and k != 'X-Request-ID'}
  if body is not None:
    # what changes each time: signed URLs, dates
    text = re.sub(r'(X-Amz-(?:Date|Signature)=)\w+', r'\1', json.dumps(body, indent=1, sort_keys=True))
    path.with_suffix('.json').write_text(text + json.dumps(headers))
  elif response.mimetype == 'application/zip':
    import io
    import zipfile
    names = {info.filename: info.CRC for info in zipfile.ZipFile(io.BytesIO(response.data)).infolist() if not info.filename.startswith('0.')}
    path.with_suffix('.json').write_text(json.dumps(names, indent=1, sort_keys=True))
  else:
    path.with_suffix('.bin').write_bytes(response.data + json.dumps(headers, sort_keys=True).encode())


@contextlib.contextmanager
def file_calls(folder, counts):
  """
  Counts, with strace, the system calls on files of the storage: on NFS, each stat, open or list of a folder is a round
  trip (~0.5-1 ms), that a local disk hides. counts: {'calls', 'distinct'}: the NFS client answers the same one asked
  twice in a request from its cache. Reads aren't counted, nor stats of open files.
  """
  with tempfile.NamedTemporaryFile('r', prefix='strace-') as output:
    tracer = subprocess.Popen(['strace', '-f', '-qq', '-y', '-s', '4096', '-e', 'trace=%file,getdents64', '-e', 'signal=none', '-o', output.name, '-p', str(os.getpid())])
    while 'TracerPid:\t0\n' in Path('/proc/self/status').read_text():
      if tracer.poll() is not None:
        raise RuntimeError("strace can't trace the benchmark")
      time.sleep(0.01)
    time.sleep(0.2)  # the other threads
    try:
      yield
    finally:
      tracer.send_signal(signal.SIGINT)
      tracer.wait()
    calls = collections.Counter()
    for line in output:
      if str(folder) not in line or not (match := re.match(r'\d+\s+(\w+)\((.*)', line)):
        continue
      name, rest = match.groups()
      # relative to an open folder (its path comes from -y), or absolute
      paths = re.findall(r'"([^"]*)"|<([^>]*)>', rest)
      path = '/'.join(filter(None, (a or b for a, b in paths[:2]))) if name.endswith('at') or name == 'newfstatat' else (paths[0][0] or paths[0][1])
      calls[('stat' if 'stat' in name else name, path)] += 1
    kinds = collections.Counter()
    for (name, _), nb in calls.items():
      kinds[name] += nb
    counts.update(calls=sum(calls.values()), distinct=len(calls), kinds=dict(kinds))


def run(args, folder, cache):
  import backend  # noqa: F401
  import qaboard.images
  from backend import tokens
  from backend.flask_app import app
  from backend.database import db_session, engine, Base
  from backend.models import User
  from sqlalchemy import event, text
  for name in ('backend.requests', 'backend.api.export_zip'):
    logging.getLogger(name).setLevel(logging.WARNING)
  readers = (qaboard.images.Reader('bench', frozenset({'.raw'}), read_raw),)
  qaboard.images.site_readers = lambda: readers
  if not args.keep_indexes:
    sync_indexes(engine, Base.metadata)
  user = User.query.filter(User.is_admin.is_(True)).order_by(User.id).first()
  if user is None:
    user = User(user_name='bench_files', full_name='Bench', email='bench_files@example.com', login_type='LOCAL', is_admin=True, data={})
    db_session.add(user)
    db_session.flush()
  _, secret = tokens.mint(user, 'bench', ['read', 'ingest', 'act', 'manage', 'admin'])
  db_session.commit()
  db_session.remove()
  headers = {'Authorization': f'Bearer {secret}'}

  queries = 0
  def count(*_args, **_kwargs):
    nonlocal queries
    queries += 1
  event.listen(engine, "before_cursor_execute", count)
  client = app.test_client()
  results = []

  def ask(request):
    nonlocal queries
    queries = 0
    method, url, query, body = request
    start = time.perf_counter()
    response = client.open(f"{url}?{urlencode(query)}" if query else url, method=method, json=body, headers={**headers, 'Accept': 'application/json'})
    size = len(response.data)
    elapsed = 1000 * (time.perf_counter() - start)
    if response.status_code != 200 and response.status_code != 204:
      raise RuntimeError(f"{url}: {response.status_code} {response.data[:400]!r}")
    return elapsed, response, size

  def peak(request):
    tracemalloc.start()
    try:
      ask(request)
      return tracemalloc.get_traced_memory()[1] / 1e6
    finally:
      tracemalloc.stop()

  runs = Pointed(engine, folder)
  try:
    print(f"{'case':<44} {'cold':>10} {'warm':>10} {'min':>9} {'queries':>8} {'size':>10}" + (f" {'peak':>9} {'warm':>9}" if args.memory else ''), file=sys.stderr)
    for name, request in cases(folder, runs):
      if args.only and not re.search(args.only, name):
        continue
      cold = []
      for _ in range(args.cold):
        forget(cache)
        elapsed, response, size = ask(request(0))
        cold.append(elapsed)
      if args.answers:
        save_answer(args.answers, name, 0, response)
      warm = []
      for i in range(1, args.repeat + 1):
        elapsed, response, size = ask(request(i))
        warm.append(elapsed)
        if args.answers:
          save_answer(args.answers, name, i, response)
      result = {'case': name, 'cold_ms': round(min(cold), 1), 'warm_ms': round(statistics.median(warm), 1), 'min_ms': round(min(warm), 1), 'queries': queries, 'bytes': size}
      if args.memory:
        forget(cache)
        result['peak_mb'] = round(peak(request(0)), 1)
        result['warm_peak_mb'] = round(peak(request(args.repeat + 1)), 1)
      if args.fs:
        with file_calls(folder, counts := {}):
          ask(request(args.repeat + 3))
        result['files'] = counts
      results.append(result)
      print(f"{name:<44} {result['cold_ms']:>8.1f}ms {result['warm_ms']:>8.1f}ms {result['min_ms']:>7.1f}ms {queries:>8} {size / 1000:>8.1f}kB"
            + (f" {result['peak_mb']:>7.1f}MB {result['warm_peak_mb']:>7.1f}MB" if args.memory else '')
            + (f"  files: {counts['calls']} calls, {counts['distinct']} distinct, {counts['kinds']}" if args.fs else ''), file=sys.stderr)
      if args.profile:
        profile = cProfile.Profile()
        profile.runcall(ask, request(args.repeat + 2))
        pstats.Stats(profile, stream=sys.stderr).sort_stats('tottime').print_stats(25)
        pstats.Stats(profile, stream=sys.stderr).sort_stats('cumulative').print_stats(45)
  finally:
    runs.restore()
    with engine.begin() as conn:
      conn.execute(text("DELETE FROM tokens WHERE name = 'bench'"))
      conn.execute(text("DELETE FROM users WHERE user_name = 'bench_files'"))
  if args.json:
    args.json.write_text(json.dumps(results, indent=2))


if __name__ == '__main__':
  args = parse_args()
  with tempfile.TemporaryDirectory(prefix='qaboard-bench-') as temporary:
    # resolved: symlinks aren't what's timed
    folder = Path(os.path.realpath(args.files or Path(temporary) / 'files'))
    if not (folder / 'done').exists():
      shutil.rmtree(folder / 'runs', ignore_errors=True)
      shutil.rmtree(folder / 'artifacts', ignore_errors=True)
      make_files(folder)
    cache = Path(temporary) / 'cache'
    os.environ.update({'QABOARD_STORAGE_ROOTS': str(folder), 'QABOARD_UPLOAD_ROOT': str(folder / 'uploads'), 'QABOARD_IMAGE_CACHE_DIR': str(cache),
                       'QABOARD_EXPORT_DESTINATIONS': 'folder,zip', 'AWS_ACCESS_KEY_ID': 'bench', 'AWS_SECRET_ACCESS_KEY': 'bench'})
    setup_environment(args)
    run(args, folder, cache)
