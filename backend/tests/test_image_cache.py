"""The decoded images' cache, and the images read without it (api/image.py): what readers return, and other processes and hosts"""
import errno
import json
import os
import time
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image

import backend.api.image as image_api
from backend import image_regions
from qaboard import images as site_images

pytestmark = pytest.mark.usefixtures('storage_in_tmp')
VALUES = np.arange(96 * 160, dtype=np.uint16).reshape(96, 160)


@pytest.fixture(autouse=True)
def cache(tmp_path, monkeypatch):
  folder = tmp_path / 'cache'
  folder.mkdir()
  monkeypatch.setattr(image_api, 'image_cache_dir', folder)
  monkeypatch.setattr(image_regions, 'TIFF_MIN_PIXELS', 1)
  return folder

@pytest.fixture
def reader(monkeypatch):
  """Installs a reader of .arr files: reader(read_image, open_image=..., other_files=..., version=...)"""
  def install(read=None, open=None, **options):
    installed = site_images.Reader('arrays', frozenset({'.arr'}), read or site_images.partial(site_images.read_all, open), open, **options)
    monkeypatch.setattr(site_images, 'site_readers', lambda: (installed,))
  return install

@pytest.fixture
def path(tmp_path):
  path = tmp_path / 'image.arr'
  VALUES.tofile(path)
  return path

@pytest.fixture
def ask(dummy_app):
  """(status, JSON or bytes, headers) of an endpoint"""
  def ask(handler, path, headers=None, **query):
    query = '&'.join(f'{k}={v}' for k, v in query.items())
    with dummy_app.test_request_context(f'/api/v1/output/image/x?image_url=/s{path}&{query}', headers=headers):
      response = dummy_app.make_response(getattr(image_api, handler)())
    return response.status_code, response.get_json() if response.mimetype == 'application/json' and response.data else response.data, response.headers
  return ask

def decoded(cache):
  return list(cache.glob('*.dat'))

def pixels_of(ask, path, x=30, y=20, w=64, h=64):
  status, data, _ = ask('get_pixels', path, x=x, y=y, w=w, h=h)
  assert status == 200, data
  return np.array(data['values'])

def memmap(path, dtype=np.uint16, shape=VALUES.shape):
  return np.memmap(path, dtype=dtype, mode='r', shape=shape)

ANALYSIS = dict(x=0, y=0, w=160, h=96, layout='cfa', period=2, cells='0,1,1,2')


@pytest.mark.parametrize('view,expected', [
  (lambda a: a, VALUES), (lambda a: a[8:, 4:], VALUES[8:, 4:]), (lambda a: a.reshape(48, 160, 2), VALUES.reshape(48, 160, 2)),
  (lambda a: a.view('>u2'), VALUES.view('>u2')), (lambda a: np.memmap(a.filename, np.uint16, 'r', shape=(160, 96), order='F'), VALUES.ravel().reshape(160, 96, order='F')), (lambda a: a.T, VALUES.T),
], ids=['whole', 'cropped', 'reshaped', 'big endian', 'by columns', 'transposed'])
def test_memory_maps_are_read_in_place(cache, reader, path, ask, view, expected):
  reader(lambda path: (view(memmap(path)), None))
  materialized = []
  original = image_regions.FileRegions.read
  def read(self, y0, y1, x0, x1):
    materialized.append((y1 - y0) * (x1 - x0))
    return original(self, y0, y1, x0, x1)
  with patch.object(image_regions.FileRegions, 'read', read):
    assert np.array_equal(pixels_of(ask, path, h=30), expected[20:50, 30:94])
  assert materialized == [np.prod(expected[20:50, 30:94].shape[:2])]
  assert not decoded(cache)
  # the whole image: stored by rows, where it is. By columns, copied once
  by_rows = expected.strides[0] > expected.strides[1]
  h, w = expected.shape[:2]
  with patch.object(image_api, 'REGION_PIXELS', 64 * 64):
    status, data, _ = ask('get_image_analysis', path, x=0, y=0, w=w, h=h)
  whole = expected if expected.ndim == 2 else expected[..., 0]
  assert status == 200 and data['stats'][0]['max'] == whole.max() and data['stats'][0]['count'] == h * w
  assert len(decoded(cache)) == (0 if by_rows else 1)
  assert np.array_equal(pixels_of(ask, path, h=30), expected[20:50, 30:94])


def test_arrays_are_decoded_once(cache, reader, path, ask):
  read = []
  def read_image(path):
    read.append(path)
    return np.fromfile(path, dtype=np.uint16).reshape(VALUES.shape), {'pattern': 'GRBG'}
  reader(read_image)
  for _ in range(2):
    assert np.array_equal(pixels_of(ask, path), VALUES[20:84, 30:94])
  assert len(read) == 1 and len(decoded(cache)) == 1


def test_an_image_opened_by_its_reader(cache, reader, path, ask):
  """Regions while a few are needed, then a copy, by bands if it gives some"""
  asked = []
  class Opened:
    shape, dtype, chunk_rows = VALUES.shape, VALUES.dtype, 16
    def __getitem__(self, key):
      asked.append(key)
      return VALUES[key]
  reader(open=lambda path: (Opened(), {'bit_depth': 12}))
  with patch.object(image_api, 'REGION_PIXELS', 64 * 64):
    assert np.array_equal(pixels_of(ask, path), VALUES[20:84, 30:94])
    assert asked == [(slice(20, 84), slice(30, 94))] and not decoded(cache)
    asked.clear()
    status, data, _ = ask('get_image_analysis', path, **ANALYSIS)
    assert status == 200 and data['range'] == [0, int(VALUES.max())]
  assert len(decoded(cache)) == 1
  assert np.array_equal(pixels_of(ask, path), VALUES[20:84, 30:94])


@pytest.mark.parametrize('rows,problem', [([50, 46], None), ([1] * 96, None), ([50, 45], '95 rows'), ([50, 47], 'or more')])
def test_an_image_given_by_bands(cache, reader, path, ask, rows, problem):
  class Opened:
    shape, dtype = VALUES.shape, VALUES.dtype
    def bands(self):
      values = np.concatenate([VALUES, VALUES])
      for start, count in zip(np.cumsum([0, *rows]), rows):
        yield values[start:start + count]
  reader(open=lambda path: (Opened(), None))
  if problem is None:
    assert np.array_equal(pixels_of(ask, path), VALUES[20:84, 30:94])
    assert np.array_equal(site_images.read_all(lambda path: (Opened(), None), path)[0], VALUES)
    return
  status, data, _ = ask('get_pixels', path, x=0, y=0, w=8, h=8)
  assert status == 400 and problem in data['error']
  assert not decoded(cache) and not list(cache.glob('*.tmp'))
  with pytest.raises(ValueError, match='rows'):
    site_images.read_all(lambda path: (Opened(), None), path)


def test_a_new_reader_or_sidecar_reads_the_image_again(cache, reader, tmp_path, path, ask):
  sidecar = tmp_path / 'image.txt'
  options = dict(other_files=lambda path: [sidecar])
  def read_image(path):
    return VALUES.astype(int) + int(sidecar.read_text() if sidecar.exists() else 0), None
  reader(read_image, **options)
  assert np.array_equal(pixels_of(ask, path), VALUES[20:84, 30:94])
  sidecar.write_text('1000')
  assert np.array_equal(pixels_of(ask, path), VALUES[20:84, 30:94] + 1000)
  # another type, scale...
  reader(lambda path: (memmap(path), None), version='2', **options)
  assert np.array_equal(pixels_of(ask, path), VALUES[20:84, 30:94])


def test_a_raw_replaced_while_it_s_read(cache, reader, path, ask):
  reader(lambda path: (memmap(path), None))
  pixels_of(ask, path)
  original = image_regions.FileRegions.read
  def read(self, *region):
    if not decodes:
      decodes.append(1)
      (VALUES + 1).tofile(path.with_suffix('.new'))
      path.with_suffix('.new').rename(path)
    return original(self, *region)
  decodes = []
  with patch.object(image_regions.FileRegions, 'read', read):
    assert np.array_equal(pixels_of(ask, path), VALUES[20:84, 30:94] + 1)
  # still written: again later
  with patch.object(image_regions.FileRegions, 'read', side_effect=image_regions.Changed("It changed")):
    status, data, headers = ask('get_pixels', path, x=0, y=0, w=8, h=8)
  assert status == 503 and data['reason'] == 'busy' and headers['Retry-After'] == '2'


def tiff(path, values, **options):
  import tifffile
  tifffile.imwrite(path, values, tile=(32, 32), compression='adobe_deflate', **options)
  return path

def test_a_compressed_tiff_is_decoded_only_for_its_large_regions(cache, tmp_path, ask):
  path = tiff(tmp_path / 'image.tiff', VALUES)
  with patch.object(image_api, 'REGION_PIXELS', 12_000):
    assert np.array_equal(pixels_of(ask, path), VALUES[20:84, 30:94])
    assert not decoded(cache)
    status, data, _ = ask('get_image_analysis', path, **ANALYSIS)
    assert status == 200 and data['range'] == [0, int(VALUES.max())]
    assert len(decoded(cache)) == 1
    # then from the copy
    with patch.object(image_regions.TiffRegions, 'read', side_effect=AssertionError):
      image_api._regions.clear()
      assert np.array_equal(pixels_of(ask, path), VALUES[20:84, 30:94])


def test_the_whole_image_is_decoded_when_a_region_can_t_be(cache, tmp_path, ask):
  path = tiff(tmp_path / 'image.tiff', VALUES)
  pixels_of(ask, path)
  with patch.object(image_regions.TiffRegions, '_decode', side_effect=ValueError("another library")):
    assert np.array_equal(pixels_of(ask, path), VALUES[20:84, 30:94])
    assert len(decoded(cache)) == 1
  # damaged in a tile: the error of the whole image, not a crash
  image = image_regions.open_tiff(path)
  data = bytearray(path.read_bytes())
  data[image.offsets[0]:image.offsets[0] + image.counts[0]] = b'\xff' * int(image.counts[0])
  path.write_bytes(data)
  status, data, _ = ask('get_pixels', path, x=0, y=0, w=8, h=8)
  assert status == 400 and data['error']


def test_an_image_another_host_removed_from_the_cache(cache, tmp_path, ask):
  """Like a cache on network storage, or another process that makes room"""
  path = tmp_path / 'image.png'
  Image.fromarray(VALUES).save(path)
  image, _ = image_api.decoded_image(path)
  for file in cache.iterdir():
    if file.is_file():
      file.unlink()
  # who reads it goes on
  assert np.array_equal(image[20:30, 30:40], VALUES[20:30, 30:40])
  # the others decode it again
  assert np.array_equal(pixels_of(ask, path), VALUES[20:84, 30:94])
  assert len(decoded(cache)) == 1
  # the server that had the file says that it's gone
  pread, calls = os.pread, []
  def stale(*args):
    calls.append(args)
    if len(calls) == 1:
      raise OSError(errno.ESTALE, "Stale file handle")
    return pread(*args)
  with patch.object(image_regions.os, 'pread', stale):
    assert np.array_equal(pixels_of(ask, path), VALUES[20:84, 30:94])


def test_a_cache_on_storage_without_locks(cache, tmp_path, ask, monkeypatch):
  path = tmp_path / 'image.png'
  Image.fromarray(VALUES).save(path)
  flock = image_api.fcntl.flock
  def no_locks(file, operation):
    if str(cache) in str(getattr(file, 'name', '')):
      raise OSError(errno.ENOLCK, "No locks available")
    return flock(file, operation)
  monkeypatch.setattr(image_api.fcntl, 'flock', no_locks)
  assert np.array_equal(pixels_of(ask, path), VALUES[20:84, 30:94])


def test_used_images_are_marked_at_most_once_a_minute(cache, tmp_path, ask):
  path = tmp_path / 'image.png'
  Image.fromarray(VALUES).save(path)
  pixels_of(ask, path)
  image_api._opened.clear()
  old = time.time() - 5000
  os.utime(decoded(cache)[0], (old, old))
  with patch.object(image_api.os, 'utime', wraps=os.utime) as utime:
    for _ in range(5):
      pixels_of(ask, path)
  assert utime.call_count == 1 and decoded(cache)[0].stat().st_mtime > old + 4000


def test_levels_wait_for_their_turn(cache, tmp_path, ask, monkeypatch):
  from backend import decode_slots
  path = tiff(tmp_path / 'image.tiff', VALUES)
  monkeypatch.setattr(decode_slots, 'WAIT_S', 0.0)
  monkeypatch.setattr(decode_slots, 'slots_dir', lambda: tmp_path)
  monkeypatch.setitem(decode_slots.SLOTS, 'image', 1)
  with decode_slots.slot('image', time.monotonic()):
    status, data, _ = ask('get_levels_tile', path, scale=8, x=0, y=0)
    assert status == 503 and data['reason'] == 'busy'
    # no need of one for the tiles that come from the image
    assert ask('get_levels_tile', path, scale=2, x=0, y=0)[0] == 200
  assert ask('get_levels_tile', path, scale=8, x=0, y=0)[0] == 200
  # without a copy of the image itself
  assert len(decoded(cache)) == 3


@pytest.mark.parametrize('handler,query', [('get_image_analysis', ANALYSIS), ('get_image_highlight', dict(ANALYSIS, lo=10, hi=900))])
def test_browsers_keep_analyses_but_ask(cache, tmp_path, ask, handler, query, monkeypatch):
  path = tmp_path / 'image.png'
  Image.fromarray(VALUES).save(path)
  status, first, headers = ask(handler, path, **query)
  assert status == 200 and headers['Cache-Control'] == 'private, no-cache'
  known = {'If-None-Match': headers['ETag']}
  status, data, headers = ask(handler, path, headers=known, **query)
  assert (status, data) == (304, b'') and headers['ETag'] == known['If-None-Match']
  # another question, another file
  assert ask(handler, path, headers=known, **{**query, 'w': 80})[0] == 200
  # who can't read the file anymore isn't told that it didn't change
  with patch.object(image_api, 'readable_file', return_value=(None, ({"error": "no"}, 403))):
    assert ask(handler, path, headers=known, **query)[0] == 403
  Image.fromarray(VALUES + 1).save(path)
  os.utime(path, (1, 1))
  assert ask(handler, path, headers=known, **query)[0] == 200
  path.unlink()
  assert ask(handler, path, headers=known, **query)[0] == 404


def test_a_cache_on_network_storage_is_told(tmp_path):
  mounts = tmp_path / 'mounts'
  mounts.write_text("overlay / overlay rw 0 0\nnas:/data /mnt/data nfs4 rw 0 0\n/dev/sdb /mnt/data/local ext4 rw 0 0\nnas:/x /mnt/with\\040space nfs rw 0 0\n")
  kind = lambda path: image_api.network_filesystem(path, mounts)
  assert kind('/mnt/data/cache/images') == kind('/mnt/data') == 'nfs4'
  assert kind('/mnt/with space/images') == 'nfs'
  assert kind('/mnt/data/local/images') is kind('/mnt/database') is kind('/var/qaboard') is None
  assert image_api.network_filesystem('/', tmp_path / 'missing') is None


def test_what_the_cache_says_of_images(cache, tmp_path):
  path = tmp_path / 'image.png'
  Image.fromarray(VALUES).save(path)
  image_api.decoded_image(path)
  [info] = cache.glob('*.json')
  assert json.loads(info.read_text()) == {"meta": {"mode": "I;16"}, "shape": [96, 160], "dtype": "<u2"}
