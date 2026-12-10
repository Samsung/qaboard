"""The image viewer's tiles from the images' own values: adjusted levels, and the largest differences (value_tiles.py)"""
import io
import os
import zlib
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image

from backend.api import value_tiles as vt

# their files are in the temporary folder (see conftest.py)
pytestmark = pytest.mark.usefixtures('storage_in_tmp')


def test_display_scale_is_the_display_s():
  # 16-bit: the image server and browsers show v // 256 or round(v / 257): 255 / 65535 is within a step of both
  assert vt.display_scale(np.zeros((2, 2), np.uint16)) == pytest.approx(255 / 65535)
  assert vt.display_scale(np.zeros((2, 2), np.uint8)) == 1
  assert vt.display_scale(np.zeros((2, 2), bool)) == 255
  assert vt.display_scale(np.full((2, 2), 0.5, np.float32)) == 255
  assert vt.display_scale(np.full((2, 2), 200, np.float32)) == 1
  assert vt.display_scale(np.zeros((2, 2), np.complex64)) is None


def test_raw_values_in_wide_integers_are_shown_by_their_bit_depth():
  # e.g. raws read by cde: 10-bit values in 64-bit integers
  raw = np.array([[1023, 1023], [512, 64]], np.uint64)
  assert vt.display_scale(raw, bits=10) == pytest.approx(255 / 1023)
  # the reader doesn't say: the fewest usual bits that hold them
  assert vt.display_scale(raw) == pytest.approx(255 / 1023)
  assert vt.display_scale(np.full((32, 32), 4095, np.int64)) == pytest.approx(255 / 4095)
  assert vt.display_scale(np.full((32, 32), 4096, np.uint32)) == pytest.approx(255 / 16383)
  # a 10-bit raw in 16 bits, when its reader says so
  assert vt.display_scale(np.zeros((2, 2), np.uint16), bits=10) == pytest.approx(255 / 1023)
  # they're compared and adjusted like the others
  other = raw.copy()
  other[0, 0] = 1022
  assert vt.check_pair(raw, other, (10, 10)) == (pytest.approx(255 / 1023),) * 2
  codes = vt.diff_tile(raw, other, 1, 0, 0, scales=vt.check_pair(raw, other, (10, 10)))
  assert codes[0, 0].tolist() == [vt.encode_differences(np.float32(255 / 1023))] * 3
  assert (codes.reshape(-1, 3)[1:] == 0).all()
  assert vt.levels_tile(raw, 1, 0, 0, {}, bits=10)[0, 1].tolist() == [255, 255, 255]
  assert vt.levels_tile(raw, 1, 0, 0, {'exposure': -1}, bits=10)[0, 1].tolist() == [128, 128, 128]


def test_the_display_scale_of_floats_on_disk_is_read_once_per_file(tmp_path):
  path = tmp_path / 'values.dat'
  values = np.memmap(path, dtype=np.float32, mode='w+', shape=(64, 64))
  values[:] = 0.5
  values.flush()
  image = np.memmap(path, dtype=np.float32, mode='r', shape=(64, 64))
  with patch.object(vt.np, 'nanmax', wraps=np.nanmax) as nanmax:
    assert vt.display_scale(image) == 255
    assert vt.display_scale(np.memmap(path, dtype=np.float32, mode='r', shape=(64, 64))) == 255
    assert nanmax.call_count == 1
  # the file changed: read again
  values[:] = 200
  values.flush()
  os.utime(path, ns=(os.stat(path).st_atime_ns, os.stat(path).st_mtime_ns + 10 ** 9))
  assert vt.display_scale(np.memmap(path, dtype=np.float32, mode='r', shape=(64, 64))) == 1


def test_tone_is_the_viewer_s_filter_without_its_rounding():
  values = np.array([[[64, 128, 255]]], dtype=np.float32)
  assert vt.apply_tone(values).tolist() == [[[64, 128, 255]]]
  # gamma 2: sqrt of the 0-1 values
  assert vt.apply_tone(values, gamma=2)[0, 0, 0] == round(255 * (64 / 255) ** 0.5)
  # contrast around mid-gray, then brightness
  assert vt.apply_tone(values, contrast=2)[0, 0].tolist() == [1, 129, 255]
  # exposure: a gain, before gamma
  assert vt.apply_tone(values, exposure=1)[0, 0].tolist() == [128, 255, 255]
  assert vt.apply_tone(values, exposure=-1, gamma=2)[0, 0, 2] == round(255 * 0.5 ** 0.5)
  assert vt.apply_tone(values, brightness=10)[0, 0, 0] == 74
  # one channel, as gray
  assert vt.apply_tone(values, channel='b')[0, 0].tolist() == [255, 255, 255]
  assert vt.apply_tone(values, channel='luma')[0, 0].tolist() == [round(0.299 * 64 + 0.587 * 128 + 0.114 * 255)] * 3


def test_levels_keep_what_8_bits_lose():
  # a 10-bit ramp in 16 bits: the display shows 0 to 3
  image = np.tile(np.arange(1024, dtype=np.uint16), (4, 1))
  assert len(np.unique(image // 256)) == 4
  # 6 stops: ×64, 1023 is then about white
  tile = vt.levels_tile(image, 1, 0, 0, {'exposure': 6})
  assert tile.shape == (4, 256, 3)
  # its first tile, values 0 to 255: one level once shown in 8 bits, 65 here
  assert len(np.unique(image[0, :256] // 256)) == 1
  assert np.unique(tile[0, :, 0]).tolist() == list(range(65))


def test_levels_zoomed_out_average_and_the_cached_level_agrees():
  rng = np.random.default_rng(0)
  image = rng.integers(0, 65535, size=(100, 70, 3), dtype=np.uint16)
  tone = {'channel': 'rgb', 'exposure': 0.5, 'gamma': 1.5, 'brightness': 5, 'contrast': 1.2}
  # one tile covers the image at scale 1 and 2
  assert vt.levels_tile(image, 2, 0, 0, tone).shape == (50, 35, 3)
  direct = vt.levels_tile(image, 16, 0, 0, tone)
  cached = vt.levels_tile(image, 16, 0, 0, tone, level=vt.mean_level(image))
  assert direct.shape == cached.shape == (7, 5, 3)
  assert np.abs(direct.astype(int) - cached).max() <= 1
  with pytest.raises(ValueError, match='outside'):
    vt.levels_tile(image, 1, 1, 0, tone)
  with pytest.raises(ValueError, match='power of 2'):
    vt.levels_tile(image, 3, 0, 0, tone)


def test_differences_are_coded_on_a_log_scale():
  d = np.array([0, vt.DIFF_MIN / 10, vt.DIFF_MIN, 255 / 65535, 1, 255, np.inf], dtype=np.float32)
  codes = vt.encode_differences(d)
  # none, the smallest, a 16-bit step, an 8-bit step, the largest, NaN against a number
  assert codes.tolist() == [0, 1, 1, 15, 127, 239, 255]
  # back within half a step (2.5%)
  ratio = vt.decode_differences(codes[2:6]) / d[2:6]
  half_step = 2 ** (0.5 / vt.STEPS_PER_OCTAVE)
  assert np.all((1 / half_step <= ratio) & (ratio <= half_step))


def test_a_gray_image_against_an_rgb_one():
  # the report: a raw (gray) image of 0, an RGB one of 0 0 3, both 16-bit: identical once shown in 8 bits
  gray = np.zeros((8, 8), np.uint16)
  color = np.zeros((8, 8, 3), np.uint16)
  color[..., 2] = 3
  codes = vt.diff_tile(gray, color, 1, 0, 0)
  assert codes.shape == (8, 8, 3)
  assert (codes[..., :2] == 0).all()
  assert (codes[..., 2] > 0).all()
  assert vt.decode_differences(codes[0, 0, 2]) == pytest.approx(3 * 255 / 65535, rel=0.05)
  assert not vt.diff_tile(color, color, 1, 0, 0).any()


def test_zoomed_out_a_cell_keeps_its_largest_difference():
  a = np.zeros((64, 64, 3), np.uint8)
  b = a.copy()
  b[33, 17] = (0, 1, 0)
  codes = vt.diff_tile(a, b, 32, 0, 0)
  assert codes.shape == (2, 2, 3)
  assert codes[1, 0, 1] == vt.encode_differences(np.float32(1)) and codes.sum() == codes[1, 0, 1]
  # from the copy reduced once: the same
  big_a = np.zeros((300, 520), np.float32)
  big_b = big_a.copy()
  big_b[299, 519] = np.nan
  big_b[5, 5] = 0.25
  level = vt.diff_level(big_a, big_b)
  for scale in (16, 32):
    assert (vt.diff_tile(big_a, big_b, scale, 0, 0, level) == vt.diff_tile(big_a, big_b, scale, 0, 0)).all()
  # NaN against a number: the largest code
  assert vt.diff_tile(big_a, big_b, 16, 0, 0, level)[-1, -1].tolist() == [255, 255, 255]


def test_images_that_can_t_be_compared():
  with pytest.raises(ValueError, match='different sizes: 4x2 and 2x4'):
    vt.diff_tile(np.zeros((2, 4)), np.zeros((4, 2)), 1, 0, 0)
  with pytest.raises(ValueError, match='5 channels'):
    vt.diff_tile(np.zeros((2, 2, 5)), np.zeros((2, 2, 3)), 1, 0, 0)


# --- The endpoints ---

@pytest.fixture
def images(tmp_path):
  gray = tmp_path / 'raw.png'
  Image.fromarray(np.zeros((40, 300), np.uint16)).save(gray)
  ramp = tmp_path / 'ramp.png'
  Image.fromarray(np.tile(np.arange(300, dtype=np.uint16) * 3, (40, 1))).save(ramp)
  small = tmp_path / 'small.png'
  Image.fromarray(np.zeros((10, 10, 3), np.uint8)).save(small)
  return {'gray': gray, 'ramp': ramp, 'small': small}


@pytest.fixture
def call(tmp_path, dummy_app):
  cache = tmp_path / 'cache'
  cache.mkdir()
  def call(handler, query):
    import backend.api.image as image_api
    with patch.object(image_api, 'image_cache_dir', cache):
      with dummy_app.test_request_context(f'/api/v1/output/image/x?{query}', method='GET'):
        return getattr(image_api, handler)()
  call.cache = cache
  return call


def status(response):
  return response[1] if isinstance(response, tuple) else response.status_code


def test_levels_tile(images, call):
  response = call('get_levels_tile', f"image_url=/s{images['ramp']}&scale=1&x=0&y=0&exposure=6")
  assert status(response) == 200
  assert response.mimetype == 'image/png'
  assert 'private' in response.headers['Cache-Control']
  tile = np.asarray(Image.open(io.BytesIO(response.data)))
  assert tile.shape == (40, 256, 3)
  # the ramp is 0 to 3 once shown in 8 bits: here, many more levels
  assert len(np.unique(tile[0, :, 0])) > 20
  # the next tile: what's left of the 300 columns
  response = call('get_levels_tile', f"image_url=/s{images['ramp']}&scale=1&x=1&y=0")
  assert np.asarray(Image.open(io.BytesIO(response.data))).shape == (40, 44, 3)


def test_zoomed_out_tiles_are_cached(images, call):
  response = call('get_levels_tile', f"image_url=/s{images['ramp']}&scale=16&x=0&y=0&gamma=2")
  assert status(response) == 200
  assert np.asarray(Image.open(io.BytesIO(response.data))).shape == (3, 19, 3)
  response = call('get_diff_tile', f"image_url=/s{images['ramp']}&image_url_ref=/s{images['gray']}&scale=32&x=0&y=0")
  assert status(response) == 200
  # the decoded images, and a reduced copy of each
  assert len(list(call.cache.glob('*.dat'))) == 4


def test_diff_tile(images, call):
  response = call('get_diff_tile', f"image_url=/s{images['ramp']}&image_url_ref=/s{images['gray']}&scale=1&x=0&y=0")
  assert status(response) == 200
  h, w = map(int, response.headers['X-Tile-Shape'].split(','))
  codes = np.frombuffer(zlib.decompress(response.data), np.uint8).reshape(h, w, 3)
  assert (h, w) == (40, 256)
  # ramp - 0: 0 in the first column, then 3, 6...: all differ
  assert (codes[:, 0] == 0).all() and (codes[:, 1:] > 0).all()
  assert vt.decode_differences(codes[0, 1, 0]) == pytest.approx(3 * 255 / 65535, rel=0.05)


def test_raw_images_by_the_bit_depth_their_reader_says(images, call):
  # like cde: 12-bit values in 64-bit integers, the bit depth in the metadata (the values alone would say 10 bits)
  raw = {images['gray']: np.zeros((40, 300), np.uint64), images['ramp']: np.full((40, 300), 1000, np.uint64)}
  import backend.api.image as image_api
  read = lambda path: (raw[path], {'bits': 12}, None)
  with patch.object(image_api, 'maybe_memmapped_read_image', read):
    response = call('get_diff_tile', f"image_url=/s{images['ramp']}&image_url_ref=/s{images['gray']}&scale=1&x=0&y=0")
    assert status(response) == 200
    codes = np.frombuffer(zlib.decompress(response.data), np.uint8)
    assert vt.decode_differences(codes[0]) == pytest.approx(1000 * 255 / 4095, rel=0.05)
    response = call('get_levels_tile', f"image_url=/s{images['ramp']}&scale=1&x=0&y=0")
    assert status(response) == 200
    assert np.asarray(Image.open(io.BytesIO(response.data)))[0, 0].tolist() == [62, 62, 62]


def test_tiles_refuse_what_they_cant_do(images, call):
  ramp, small = images['ramp'], images['small']
  response = call('get_diff_tile', f"image_url=/s{ramp}&image_url_ref=/s{small}&scale=1&x=0&y=0")
  assert status(response) == 400 and 'different sizes' in response[0].get_json()['error']
  response = call('get_diff_tile', f"image_url=/s{ramp}&image_url_ref=/s{small}&scale=32&x=0&y=0")
  assert status(response) == 400 and 'different sizes' in response[0].get_json()['error']
  assert status(call('get_levels_tile', f"image_url=/s{ramp}&scale=3&x=0&y=0")) == 400
  assert status(call('get_levels_tile', f"image_url=/s{ramp}&scale=1&x=9&y=0")) == 400
  assert status(call('get_levels_tile', f"image_url=/s{ramp}&scale=1&x=0&y=0&channel=z")) == 400
  assert status(call('get_levels_tile', f"image_url=/s{ramp}&x=0&y=0")) == 400
  assert status(call('get_levels_tile', f"image_url=/s{ramp.parent / 'missing.png'}&scale=1&x=0&y=0")) == 404


def test_integer_images_are_compared_as_integers_like_floats(monkeypatch):
  rng = np.random.default_rng(1)
  for dtype, low, high in [(np.uint16, 0, 65536), (np.int16, -32768, 32768), (np.uint8, 0, 256)]:
    for shape_a, shape_b in [((70, 90, 3), (70, 90, 3)), ((70, 90), (70, 90, 3)), ((70, 90, 4), (70, 90))]:
      a = rng.integers(low, high, size=shape_a).astype(dtype)
      b = rng.integers(low, high, size=shape_b).astype(dtype)
      scales = vt.check_pair(a, b)
      expected = vt.block_reduce(np.ascontiguousarray(vt.differences(a, b, *scales)), 16, np.max)
      for threads in (1, 4):
        monkeypatch.setattr(vt, 'LEVEL_THREADS', threads)
        # one band per row of cells: several bands, in threads
        monkeypatch.setattr(vt, '_bands', lambda height, width, factor: ((start, min(height, start + 16)) for start in range(0, height, 16)))
        assert np.array_equal(vt.encode_differences(expected), vt.diff_level(a, b)), (dtype, shape_a, shape_b, threads)
        assert np.allclose(vt.mean_level(a), vt.block_reduce(a.astype(np.float32), 16, np.mean))
