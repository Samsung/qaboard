"""
Tests for the backend API image endpoints.

Uses Flask's test client for fast, isolated tests without requiring a running server.
Mocks the image cache directory to use a temp directory for clean test runs.
"""
import io
import json
import shutil
import tempfile
import concurrent.futures
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

# their files are in the temporary folder (see conftest.py)
pytestmark = pytest.mark.usefixtures('storage_in_tmp')



@pytest.fixture(scope='module')
def test_image():
  """Create a small test PNG image once for all tests."""
  temp_dir = tempfile.mkdtemp()
  image = Image.new('RGB', (200, 200))
  pixels = image.load()
  for i in range(200):
    for j in range(200):
      pixels[i, j] = (i % 256, j % 256, (i + j) % 256)
  path = Path(temp_dir) / 'test_image.png'
  image.save(path)
  yield path
  shutil.rmtree(temp_dir, ignore_errors=True)


@pytest.fixture
def cache_dir(tmp_path):
  """Fresh empty cache directory for each test."""
  d = tmp_path / 'cache'
  d.mkdir()
  return d

@pytest.fixture
def get_pixel(cache_dir, dummy_app):
  """Factory fixture that returns configured get_pixel function."""

  def _pixel_fetcher(x, y, image_path):
    """Helper to make a pixel request via Flask test context."""
    import backend.api.image as image_api
    # Use patch.object() to safely mock the attributes on the imported module
    with patch.object(image_api, 'image_cache_dir', cache_dir):
      url = f'/api/v1/output/image/pixel?x={x}&y={y}&image_url=/s{image_path}'
      with dummy_app.test_request_context(url, method='GET'):
        return image_api.get_pixel()

  return _pixel_fetcher

def test_get_pixel_returns_200(test_image, get_pixel):
  """A valid pixel request returns 200."""
  response = get_pixel(1, 1, test_image)
  assert response.status_code == 200


def test_get_pixel_returns_correct_value(test_image, get_pixel):
  """The returned pixel value matches the image data."""
  response = get_pixel(5, 5, test_image)
  assert response.status_code == 200
  data = json.loads(response.data)
  # image[y, x] — at y=4, x=4: (4%256, 4%256, 8%256) = (4, 4, 8)
  assert data['value'] == [5, 5, 10]

@pytest.mark.parametrize("x, y", [(200, 0), (0, 200), (-1, 0), (0, -1)])
def test_get_pixel_outside_the_image(test_image, get_pixel, x, y):
  """Pixels outside the image are refused: not a server error, nor (negative coordinates) a pixel of the other edge"""
  response = get_pixel(x, y, test_image)
  assert response[1] == 400
  assert 'outside the image (200x200)' in response[0].get_json()['error']

def test_get_pixel_returns_404_for_missing_image(dummy_app):
  """Requesting a non-existent image returns 404."""
  url = '/api/v1/output/image/pixel?x=1&y=1&image_url=/s/tmp/nonexistent/image.png'  
  import backend.api.image as image_api  
  with dummy_app.test_request_context(url, method='GET'):
    response = image_api.get_pixel()
    assert response[1] == 404


def test_concurrent_pixel_requests(dummy_app, test_image, cache_dir):
  """
  100 concurrent pixel requests should all return 200 with no crashes.
  Verifies the fix for the race condition in the image cache layer.
  """
  import backend.api.image as image_api
  
  results = []
  errors = []

  def fetch_pixel(i):
    try:
      url = f'/api/v1/output/image/pixel?x={100 + i}&y={100 + i}&image_url=/s{test_image}'
      
      # Flask's request contexts are naturally thread-local. 
      # Opening this here safely isolates this request to this thread.
      with dummy_app.test_request_context(url, method='GET'):
          response = image_api.get_pixel() 
          return response.status_code
    except Exception as e:
      return e

  # Patch outside the thread pool so the mock state never changes
  with patch.object(image_api, 'image_cache_dir', cache_dir):
      with concurrent.futures.ThreadPoolExecutor(max_workers=20) as executor:
        # Submit all tasks
        futures = [executor.submit(fetch_pixel, i) for i in range(100)]
          
        # Process results as they complete safely
        for future in concurrent.futures.as_completed(futures):
          res = future.result()
          if isinstance(res, Exception):
            errors.append(str(res))
          else:
            results.append(res)

  assert len(errors) == 0, f"Errors: {errors[:5]}"
  failed = [s for s in results if s != 200]
  assert len(failed) == 0, f"Failed requests: {failed[:5]}"
  assert len(results) == 100


@pytest.fixture
def get_pixels(cache_dir, dummy_app):
  """Requests the values of a region of an image"""
  def _fetch(image_path, **params):
    import backend.api.image as image_api
    query = '&'.join(f'{k}={v}' for k, v in params.items())
    with patch.object(image_api, 'image_cache_dir', cache_dir):
      with dummy_app.test_request_context(f'/api/v1/output/image/pixels?image_url=/s{image_path}&{query}', method='GET'):
        response = image_api.get_pixels()
        if isinstance(response, tuple):
          return response[1], json.loads(response[0].data)
        return response.status_code, json.loads(response.data)
  return _fetch


def test_get_pixels_returns_the_region(test_image, get_pixels):
  """Rows, then pixels, then channels: like image[y:y+h, x:x+w]"""
  status, data = get_pixels(test_image, x=10, y=20, w=3, h=2)
  assert status == 200
  # pixels[i, j] = (i, j, i + j) with i the column
  assert data['values'] == [
    [[10, 20, 30], [11, 20, 31], [12, 20, 32]],
    [[10, 21, 31], [11, 21, 32], [12, 21, 33]],
  ]
  assert data['meta'] == {'mode': 'RGB'}
  assert (data['width'], data['height']) == (200, 200)


def test_get_pixels_cuts_the_region_at_the_edges(test_image, get_pixels):
  status, data = get_pixels(test_image, x=198, y=199, w=5, h=5)
  assert status == 200
  assert data['values'] == [[[198, 199, 141], [199, 199, 142]]]


def test_get_pixels_reads_gray_images(tmp_path, get_pixels):
  path = tmp_path / 'gray.png'
  image = Image.new('I;16', (4, 3))
  image.putdata([1000 * i for i in range(12)])
  image.save(path)
  status, data = get_pixels(path, x=1, y=1, w=2, h=1)
  assert status == 200
  assert data['values'] == [[5000, 6000]]


@pytest.mark.parametrize('params', [
  dict(x=-1, y=0, w=1, h=1),
  dict(x=0, y=0, w=0, h=1),
  dict(x=0, y=0, w=1000, h=1000),
  dict(x='a', y=0, w=1, h=1),
  dict(y=0, w=1, h=1),
])
def test_get_pixels_rejects_invalid_regions(test_image, get_pixels, params):
  status, data = get_pixels(test_image, **params)
  assert status == 400
  assert 'error' in data


def test_get_pixels_404_for_missing_images(get_pixels, tmp_path):
  status, data = get_pixels(tmp_path / 'nonexistent.png', x=0, y=0, w=1, h=1)
  assert status == 404


def test_get_pixels_only_reads_the_storage(get_pixels, test_image, monkeypatch):
  # outside the storage, also with ".." or in the server's own folders: refused before reading, or saying if it exists
  for path in [Path('/etc/passwd'), Path(f'{test_image.parent}/../../etc/hostname'), Path('/nonexistent/image.png')]:
    status, data = get_pixels(path, x=0, y=0, w=1, h=1)
    assert status == 403, path
    assert 'storage' in data['error']
  import backend.files as files
  monkeypatch.setattr(files, 'private_dirs', lambda: [test_image.parent])
  assert get_pixels(test_image, x=0, y=0, w=1, h=1)[0] == 403


def test_get_pixels_rejects_regions_outside_the_image(test_image, get_pixels):
  status, data = get_pixels(test_image, x=200, y=0, w=1, h=1)
  assert status == 400
  assert 'outside' in data['error']


def test_get_pixels_binary(test_image, cache_dir, dummy_app):
  """format=binary: the values, little-endian, with their type and shape in the headers"""
  import numpy as np
  import backend.api.image as image_api
  with patch.object(image_api, 'image_cache_dir', cache_dir):
    with dummy_app.test_request_context(f'/api/v1/output/image/pixels?image_url=/s{test_image}&x=10&y=20&w=3&h=2&format=binary'):
      response = image_api.get_pixels()
  assert response.status_code == 200
  assert response.headers['X-Pixels-Dtype'] == 'uint8'
  assert response.headers['X-Pixels-Shape'] == '2,3,3'
  assert response.headers['X-Pixels-Mode'] == 'RGB'
  assert (response.headers['X-Image-Width'], response.headers['X-Image-Height']) == ('200', '200')
  values = np.frombuffer(response.data, dtype='<u1').reshape(2, 3, 3)
  assert values[1, 2].tolist() == [12, 21, 33]


def test_javascript_types():
  """Types that JavaScript's typed arrays can't read are converted"""
  import numpy as np
  from backend.api.image import _for_javascript
  assert _for_javascript(np.zeros((2, 2), dtype='>u2')).dtype.str == '<u2'
  assert _for_javascript(np.zeros((2, 2), dtype=np.int64)).dtype.name == 'float64'
  assert _for_javascript(np.zeros((2, 2), dtype=np.float16)).dtype.name == 'float32'
  assert _for_javascript(np.zeros((2, 2), dtype=bool)).dtype.name == 'uint8'
  # a column of a bigger image is contiguous once converted
  assert _for_javascript(np.zeros((4, 4), dtype=np.uint8)[:, 1:3]).flags['C_CONTIGUOUS']


def test_decoded_images_are_cached(tmp_path, cache_dir):
  """Images are decoded once, then read from the cache, even by a new process"""
  import backend.api.image as image_api
  path = tmp_path / 'image.png'
  Image.new('L', (8, 4), color=7).save(path)
  with patch.object(image_api, 'image_cache_dir', cache_dir):
    with patch.object(image_api, 'read_image', wraps=image_api.read_image) as read_image:
      first, meta = image_api.decoded_image(path)
      image_api._opened.clear() # like another process
      second, _ = image_api.decoded_image(path)
      assert read_image.call_count == 1
  assert first.shape == second.shape == (4, 8)
  assert int(second[1, 1]) == 7
  assert meta == {'mode': 'L'}
  # no leftovers of the writes
  assert sorted(p.suffix for p in cache_dir.iterdir() if p.suffix != '.lock') == ['.dat', '.json']


@pytest.mark.parametrize("broken", ["json", "dat"])
def test_broken_cache_entries_are_decoded_again(tmp_path, cache_dir, broken):
  """e.g. truncated files after a full disk: they'd fail every request until removed"""
  import backend.api.image as image_api
  path = tmp_path / 'image.png'
  Image.new('L', (8, 4), color=7).save(path)
  with patch.object(image_api, 'image_cache_dir', cache_dir):
    image_api.decoded_image(path)
    image_api._opened.clear()
    if broken == "json":
      next(cache_dir.glob('*.json')).write_text('{"meta": {"mo')
    else:
      next(cache_dir.glob('*.dat')).write_bytes(b'')
    with patch.object(image_api, 'read_image', wraps=image_api.read_image) as read_image:
      image, meta = image_api.decoded_image(path)
      assert read_image.call_count == 1
    image_api._opened.clear()
    assert int(image_api.decoded_image(path)[0][1, 1]) == 7
  assert int(image[1, 1]) == 7 and meta == {'mode': 'L'}


def test_cache_removes_the_least_recently_used(tmp_path, cache_dir):
  import os
  import time
  import backend.api.image as image_api
  paths = []
  for i in range(3):
    path = tmp_path / f'{i}.png'
    Image.new('L', (100, 100), color=i).save(path)
    paths.append(path)
  # room for two 100x100 8-bit images
  with patch.object(image_api, 'image_cache_dir', cache_dir), patch.object(image_api, 'image_cache_bytes', lambda: 25_000):
    image_api.decoded_image(paths[0])
    image_api.decoded_image(paths[1])
    # the first is used again: the second is now the least recently used
    old = time.time() - 3600
    for data in cache_dir.glob('*.dat'):
      os.utime(data, (old, old))
    image_api._opened.clear()
    image_api.decoded_image(paths[0])
    image_api.decoded_image(paths[2])
    kept = {int(image_api.decoded_image(p)[0][0, 0]) for p in paths[::2]}
  assert kept == {0, 2}
  assert len(list(cache_dir.glob('*.dat'))) == 2


def test_different_images_decode_at_the_same_time(tmp_path, cache_dir):
  """A slow image doesn't hold the others"""
  import time
  import backend.api.image as image_api
  slow, fast = tmp_path / 'slow.png', tmp_path / 'fast.png'
  for path in (slow, fast):
    Image.new('L', (4, 4)).save(path)
  real_read = image_api.read_image
  def read_image(path):
    if path == slow:
      time.sleep(1)
    return real_read(path)
  with patch.object(image_api, 'image_cache_dir', cache_dir), patch.object(image_api, 'read_image', side_effect=read_image):
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
      start = time.time()
      slow_future = executor.submit(image_api.decoded_image, slow)
      time.sleep(0.1)
      executor.submit(image_api.decoded_image, fast).result()
      fast_time = time.time() - start
      slow_future.result()
  assert fast_time < 0.8


# --- Images Pillow would read with fewer bits ---

def _png16(path, values):
  """A 16-bit PNG in color (Pillow can't write them): values (h, w, 3 or 4)"""
  import zlib
  import struct
  import numpy as np
  values = np.asarray(values, dtype='>u2')
  h, w, channels = values.shape
  chunk = lambda kind, body: struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body) & 0xffffffff)
  color_type = {2: 4, 3: 2, 4: 6}[channels]
  raw = b''.join(b'\x00' + row.tobytes() for row in values)
  path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 16, color_type, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


@pytest.mark.parametrize('channels', [2, 3, 4])
def test_16_bit_color_pngs_keep_their_bits(tmp_path, get_pixels, channels):
  """Pillow cuts them to 8 bits: the viewer's values looked clipped at 255"""
  import numpy as np
  values = (np.arange(4 * 5 * channels).reshape(4, 5, channels) * 1000).astype(np.uint16)
  path = tmp_path / 'color16.png'
  _png16(path, values)
  status, data = get_pixels(path, x=0, y=0, w=5, h=4)
  assert status == 200, data
  assert np.array_equal(np.array(data['values']), values)
  assert data['meta']['mode'] == {2: 'LA;16', 3: 'RGB;16', 4: 'RGBA;16'}[channels]


def test_16_bit_color_tiffs_keep_their_bits(tmp_path, get_pixels):
  import numpy as np
  import tifffile
  values = (np.arange(4 * 5 * 3).reshape(4, 5, 3) * 1000).astype(np.uint16)
  tifffile.imwrite(tmp_path / 'color16.tiff', values, photometric='rgb')
  status, data = get_pixels(tmp_path / 'color16.tiff', x=0, y=0, w=5, h=4)
  assert status == 200, data
  assert np.array_equal(np.array(data['values']), values)
  # Pillow doesn't read TIFFs of floats in color at all
  floats = values.astype(np.float32) / 7
  tifffile.imwrite(tmp_path / 'floats.tiff', floats, photometric='rgb')
  status, data = get_pixels(tmp_path / 'floats.tiff', x=0, y=0, w=5, h=4)
  assert status == 200, data
  assert np.allclose(np.array(data['values']), floats)


@pytest.mark.parametrize('kind', ['png16', 'tiff16', 'png8'])
def test_big_images_are_read_before_any_thumbnail(tmp_path, get_pixels, kind, monkeypatch):
  """Pillow refuses images over twice MAX_IMAGE_PIXELS (~179 megapixels by default): 200-megapixel images failed in
  the processes that hadn't made a thumbnail yet"""
  import numpy as np
  import tifffile
  # Pillow's default, scaled down: these images are "too big" for it
  monkeypatch.setattr(Image, 'MAX_IMAGE_PIXELS', 4)
  values = np.arange(5 * 4 * 3).reshape(4, 5, 3).astype(np.uint8 if kind == 'png8' else np.uint16)
  path = tmp_path / ('image.tiff' if kind == 'tiff16' else 'image.png')
  if kind == 'png16':
    _png16(path, values)
  elif kind == 'tiff16':
    tifffile.imwrite(path, values, photometric='rgb')
  else:
    Image.fromarray(values).save(path)
  status, data = get_pixels(path, x=0, y=0, w=5, h=4)
  assert status == 200, data
  assert np.array_equal(np.array(data['values']), values)


def test_8_bit_images_are_still_read_by_pillow(test_image, get_pixels):
  status, data = get_pixels(test_image, x=0, y=0, w=1, h=1)
  assert data['meta'] == {'mode': 'RGB'}


def test_a_sites_reader_reads_its_formats(test_image, tmp_path, get_pixels, monkeypatch):
  """The "qaboard.images" entry points: the viewer's values, and the thumbnails, from one function"""
  import numpy as np
  from backend import images, thumbnails
  from qaboard import images as site_images, thumbnails as site_thumbnails
  values = np.arange(64 * 48).reshape(48, 64).astype(np.uint16)
  path = tmp_path / 'image.RAW'
  values.tofile(path)
  asked = []
  def read(path):
    asked.append(path)
    return np.fromfile(path, dtype=np.uint16).reshape(48, 64), {'pattern': 'GRBG'}
  monkeypatch.setattr(site_images, 'site_readers', lambda: (site_images.Reader('raws', frozenset({'.raw'}), read),))
  monkeypatch.setattr(site_thumbnails, 'site_readers', site_images.site_readers)
  monkeypatch.setattr(thumbnails, 'site_decoders', site_thumbnails.site_decoders.__wrapped__)
  status, data = get_pixels(path, x=0, y=0, w=64, h=48)
  assert status == 200, data
  assert np.array_equal(np.array(data['values']), values)
  assert Image.open(io.BytesIO(thumbnails.decode_thumbnail(str(path), 32))).size == (32, 24)
  assert asked == [path, path]
  # the others aren't its
  assert images.read_image(test_image)[1] == {'mode': 'RGB'}
  assert thumbnails.decode_thumbnail(str(test_image), 32)
  assert len(asked) == 2


def test_images_decoded_before_a_decoder_change_arent_served(tmp_path, cache_dir):
  """Values cut to 8 bits by an older version stay in the cache: a new version doesn't read them"""
  import numpy as np
  import backend.api.image as image_api
  path = tmp_path / 'image.png'
  _png16(path, np.full((2, 2, 3), 1000, dtype=np.uint16))
  with patch.object(image_api, 'image_cache_dir', cache_dir):
    with patch.object(image_api, 'DECODER_VERSION', 1):
      with patch.object(image_api, 'read_image', lambda p: (np.full((2, 2, 3), 3, dtype=np.uint8), {"mode": "RGB"})):
        assert np.asarray(image_api.decoded_image(path)[0]).max() == 3
    image_api._opened.clear()
    assert np.asarray(image_api.decoded_image(path)[0]).max() == 1000


# --- The analysis of a region, on the server ---

@pytest.fixture
def analysis_request(cache_dir, dummy_app):
  """Requests /analysis or /highlight: (status, JSON or the response)"""
  def _request(endpoint, image_path, **params):
    import backend.api.image as image_api
    query = '&'.join(f'{k}={v}' for k, v in params.items())
    handler = {'analysis': image_api.get_image_analysis, 'highlight': image_api.get_image_highlight}[endpoint]
    with patch.object(image_api, 'image_cache_dir', cache_dir):
      with dummy_app.test_request_context(f'/api/v1/output/image/{endpoint}?image_url=/s{image_path}&{query}', method='GET'):
        response = handler()
        if isinstance(response, tuple):
          return response[1], json.loads(response[0].data)
        if response.mimetype == 'application/json':
          return response.status_code, json.loads(response.data)
        return response.status_code, response
  return _request


@pytest.fixture
def mosaic(tmp_path):
  """A 12-bit raw-like image: 16-bit values up to 4000, beyond 255 everywhere but its top-left corner"""
  import numpy as np
  values = np.full((60, 80), 3000, dtype=np.uint16)
  values[:20, :20] = 100
  values[::2, ::2] += 1000  # one channel of the CFA is brighter
  path = tmp_path / 'mosaic.png'
  Image.fromarray(values).save(path)
  return path, values


def test_analysis_counts_all_the_values(mosaic, analysis_request):
  path, values = mosaic
  status, data = analysis_request('analysis', path, x=0, y=0, w=80, h=60, layout='cfa', period=2, cells='0,1,1,2', white=4095)
  assert status == 200, data
  assert data['channels'] == 3 and data['integers']
  assert [s['count'] for s in data['stats']] == [1200, 2400, 1200]
  assert [s['max'] for s in data['stats']] == [4000, 3000, 3000]
  assert data['range'] == [100, 4000]
  linear = data['histograms']['linear']
  # nothing is clipped at 255: the axis goes to the white level, the bins have the values
  assert linear['edges'][0] == 0 and linear['edges'][-1] == 4096
  assert [sum(c) for c in linear['counts']] == [1200, 2400, 1200]
  top = max(i for i, n in enumerate(linear['counts'][0]) if n)
  assert linear['edges'][top] <= 4000 < linear['edges'][top + 1]
  # log bins: one per integer for the small values
  log = data['histograms']['log']
  assert log['edges'][:4] == [0, 1, 2, 3] and log['edges'][-1] == 4096 and log['c'] == 1
  assert [sum(c) for c in log['counts']] == [1200, 2400, 1200]
  # the profiles: a position per period of the CFA
  assert data['columns']['length'] == 40 and data['columns']['stride'] == 3
  assert data['columns']['x'][:2] == [1.0, 3.0]
  assert data['rows']['mean'][-3:] == [4000, 3000, 3000]


def test_analysis_of_color_images(test_image, analysis_request):
  status, data = analysis_request('analysis', test_image, x=10, y=20, w=3, h=2, layout='channels', count=3)
  assert status == 200, data
  # pixels[i, j] = (i, j, i + j) with i the column
  assert [(s['min'], s['max']) for s in data['stats']] == [(10, 12), (20, 21), (30, 33)]
  assert data['region'] == {'x': 10, 'y': 20, 'w': 3, 'h': 2}


@pytest.mark.parametrize('params', [
  dict(x=0, y=0, w=0, h=1),
  dict(x='a', y=0, w=1, h=1),
  dict(x=500, y=0, w=1, h=1),
  dict(x=0, y=0, w=1, h=1, layout='cfa', period=2, cells='0,1'),
  dict(x=0, y=0, w=1, h=1, layout='other'),
])
def test_analysis_rejects_invalid_requests(test_image, analysis_request, params):
  status, data = analysis_request('analysis', test_image, **params)
  assert status == 400
  assert 'error' in data


def test_analysis_only_reads_the_storage(analysis_request):
  status, data = analysis_request('analysis', Path('/etc/passwd'), x=0, y=0, w=1, h=1)
  assert status == 403


def test_highlight(mosaic, analysis_request):
  import numpy as np
  path, values = mosaic
  status, response = analysis_request('highlight', path, x=0, y=0, w=80, h=60, layout='cfa', period=2, cells='0,1,1,2', lo=3500, hi=5000, shown='1,1,1')
  assert status == 200
  h, w = map(int, response.headers['X-Mask-Shape'].split(','))
  assert (h, w, response.headers['X-Mask-Scale'], response.headers['X-Mask-Region']) == (60, 80, '1', '0,0,80,60')
  mask = np.frombuffer(response.data, dtype=np.uint8).reshape(2, h, w)
  assert np.array_equal(mask[0] == 255, values >= 3500)
  assert np.array_equal(mask[1] == 255, values < 3500)
  assert int(response.headers['X-Mask-Selected']) == int((values >= 3500).sum())
  assert int(response.headers['X-Mask-Total']) == values.size
  # downsampled: the share of each cell's pixels
  status, response = analysis_request('highlight', path, x=0, y=0, w=80, h=60, layout='cfa', period=2, cells='0,1,1,2', lo=3500, hi=5000, shown='1,1,1', max_pixels=1200)
  assert response.headers['X-Mask-Scale'] == '2'
  mask = np.frombuffer(response.data, dtype=np.uint8).reshape(2, 30, 40)
  assert mask[0, 20, 20] == round(255 / 4) and mask[1, 20, 20] == round(3 * 255 / 4)


def test_too_many_decodes_at_once_answer_503(get_pixel, tmp_path, monkeypatch):
  """Over all processes, a few images are decoded at a time: others wait, then the API says it's busy"""
  import time
  from backend import decode_slots
  monkeypatch.setattr(decode_slots, 'slots_dir', lambda: tmp_path)
  monkeypatch.setattr(decode_slots, 'SLOTS', {'image': 1, 'big': 1})
  monkeypatch.setattr(decode_slots, 'WAIT_S', 0.1)
  test_image = tmp_path / 'not decoded yet.png'
  Image.new('RGB', (20, 20)).save(test_image)
  with decode_slots.slot('image', time.monotonic()):
    response, status, headers = get_pixel(1, 1, test_image)
    assert status == 503 and headers['Retry-After'] and response.get_json()['reason'] == 'busy'
    # big images have their own slots
    with decode_slots.slot('big', time.monotonic()):
      pass
  assert get_pixel(1, 1, test_image).status_code == 200
  # once decoded, images are read without a slot
  with decode_slots.slot('image', time.monotonic()):
    assert get_pixel(2, 2, test_image).status_code == 200


def test_decode_slots_are_shared_by_processes(tmp_path, monkeypatch):
  import subprocess
  import sys
  import time
  from backend import decode_slots
  monkeypatch.setattr(decode_slots, 'slots_dir', lambda: tmp_path)
  monkeypatch.setattr(decode_slots, 'SLOTS', {'big': 2})
  # another process holds one of the two
  other = subprocess.Popen(
    [sys.executable, '-c', "import fcntl, sys; f = open(sys.argv[1], 'a'); fcntl.flock(f, fcntl.LOCK_EX); print('held', flush=True); sys.stdin.read()",
     str(tmp_path / 'big-0.lock')], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
  try:
    assert other.stdout.readline().strip() == b'held'
    with decode_slots.slot('big', time.monotonic()):
      with pytest.raises(decode_slots.Busy):
        with decode_slots.slot('big', time.monotonic()):
          pass
  finally:
    other.communicate(b'')
  # its slot is free once it ended
  with decode_slots.slot('big', time.monotonic()), decode_slots.slot('big', time.monotonic()):
    pass


def test_images_too_big_once_decoded_are_refused(tmp_path, monkeypatch):
  import numpy as np
  import tifffile
  from backend import images
  path = tmp_path / 'float.tiff'
  values = np.zeros((64, 48, 3), dtype=np.float32)
  tifffile.imwrite(path, values, photometric='rgb', compression='zlib')
  assert images.read_image(path)[0].shape == (64, 48, 3)
  assert not images.is_big(path)
  monkeypatch.setattr(images, 'BIG_PIXELS', 64 * 48)
  assert images.is_big(path)
  with monkeypatch.context() as patched:
    patched.setattr(images, 'MAX_PIXELS', 64 * 48 - 1)
    with pytest.raises(ValueError, match="too big"):
      images._read_tiff(path)
  monkeypatch.setattr(images, 'MAX_BYTES', values.nbytes - 1)
  with pytest.raises(ValueError, match="too big"):
    images.read_image(path)


def test_flat_images_are_big_by_their_pixels(tmp_path, monkeypatch):
  from backend import images
  monkeypatch.setattr(images, 'BIG_PIXELS', 1_000_000)
  path = tmp_path / 'flat.png'
  Image.new('L', (1000, 1000)).save(path)
  assert path.stat().st_size < 10_000 and images.is_big(path)
