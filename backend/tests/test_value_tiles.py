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
  # the decoded images, and the reduced copies of the image and of the difference: at 1/4, 1/8 and 1/16
  assert len(list(call.cache.glob('*.dat'))) == 2 + 3 + 3
  # tiles at the other zooms come from them
  with patch.object(vt, 'mean_levels') as levels, patch.object(vt, 'diff_levels') as diff_levels:
    for scale in (4, 8, 16, 64):
      assert status(call('get_levels_tile', f"image_url=/s{images['ramp']}&scale={scale}&x=0&y=0")) == 200
      assert status(call('get_diff_tile', f"image_url=/s{images['ramp']}&image_url_ref=/s{images['gray']}&scale={scale}&x=0&y=0")) == 200
  assert not levels.called and not diff_levels.called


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
  read = lambda path, pixels=None: (raw[path], {'bits': 12}, None)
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


# --- What a cell keeps of its pixels' differences: max, rms, mean ---

def noise(shape=(300, 520, 3), dtype=np.uint16, seed=2):
  """An image and the same with noise on every pixel, like a codec's residuals"""
  rng = np.random.default_rng(seed)
  a = rng.integers(1000, 60000, size=shape).astype(dtype)
  return a, (a + rng.integers(-200, 201, size=shape)).astype(dtype)


def test_noise_zoomed_out_is_lower_by_rms_and_lower_still_by_mean():
  # noise against zeros: by the largest every cell is lit like the strongest pixel
  noisy = np.random.default_rng(3).integers(0, 256, size=(64, 96, 3)).astype(np.uint8)
  zeros = np.zeros_like(noisy)
  for scale in (16, 32):
    by = {name: vt.decode_differences(vt.diff_tile(noisy, zeros, scale, 0, 0, aggregation=name)) for name in vt.AGGREGATIONS}
    assert by['max'].shape == by['rms'].shape == by['mean'].shape == (64 // scale, 96 // scale, 3)
    assert (by['rms'] < by['max']).all() and (by['mean'] < by['rms']).all()
    # uniform values from 0 to 255: about 255, 255 / sqrt(3) and 255 / 2
    assert by['max'].min() > 240
    assert by['rms'].mean() == pytest.approx(255 / 3 ** 0.5, rel=0.05)
    assert by['mean'].mean() == pytest.approx(127.5, rel=0.05)
  # the default is the largest
  assert np.array_equal(vt.diff_tile(noisy, zeros, 16, 0, 0), vt.diff_tile(noisy, zeros, 16, 0, 0, aggregation='max'))


def test_at_scale_1_a_cell_is_a_pixel_whatever_the_aggregation():
  for dtype in (np.uint16, np.float32):
    a, b = noise((40, 50, 3), dtype)
    codes = vt.diff_tile(a, b, 1, 0, 0)
    assert codes.any()
    for name in ('rms', 'mean'):
      assert np.array_equal(codes, vt.diff_tile(a, b, 1, 0, 0, aggregation=name))


def test_rms_and_mean_are_those_of_the_cells_pixels():
  for dtype, shape_b in [(np.uint16, (70, 90, 3)), (np.int16, (70, 90)), (np.uint8, (70, 90, 3)), (np.float32, (70, 90, 3)), (np.uint64, (70, 90, 3))]:
    rng = np.random.default_rng(4)
    a = rng.integers(0, 120, size=(70, 90, 3)).astype(dtype)
    b = rng.integers(0, 120, size=shape_b).astype(dtype)
    scales = vt.check_pair(a, b)
    d = vt.differences(a, b, *scales).astype(np.float64)
    for scale in (2, 16, 32):
      h, w = -(-70 // scale), -(-90 // scale)
      # the cells at the edges (70 and 90 aren't multiples of the scales): of the pixels they have
      cells = [[d[i * scale:(i + 1) * scale, j * scale:(j + 1) * scale].reshape(-1, 3) for j in range(w)] for i in range(h)]
      expected = {
        'max': np.array([[c.max(axis=0) for c in row] for row in cells]),
        'rms': np.array([[np.sqrt((c ** 2).mean(axis=0)) for c in row] for row in cells]),
        'mean': np.array([[c.mean(axis=0) for c in row] for row in cells]),
      }
      for name in vt.AGGREGATIONS:
        codes = vt.diff_tile(a, b, scale, 0, 0, aggregation=name)
        assert codes.shape == (h, w, 3)
        assert np.abs(codes.astype(int) - vt.encode_differences(expected[name])).max() <= 1, (dtype, scale, name)


def test_the_cells_at_the_edges_average_the_pixels_they_have():
  # 20 x 40 pixels at scale 16: the last row of cells has 4 rows of pixels, the last column 8 columns
  a = np.zeros((20, 40), np.uint8)
  b = np.full((20, 40), 10, np.uint8)
  ten = int(vt.encode_differences(np.float32(10)))
  for name in vt.AGGREGATIONS:
    codes = vt.diff_tile(a, b, 16, 0, 0, aggregation=name)
    assert codes.shape == (2, 3, 3)
    # the same difference everywhere: not less where pixels are missing
    assert (codes == ten).all(), name
    level = vt.diff_level(a, b, aggregation=name)
    assert (vt.diff_tile(a, b, 32, 0, 0, level, aggregation=name) == ten).all(), name


def test_a_cell_with_a_difference_never_reads_as_none():
  # one value of a 16-bit image, in 4096 x 4096 pixels... here 64 x 64, with the smallest difference
  a = np.zeros((64, 64), np.uint16)
  b = a.copy()
  b[40, 3] = 1
  for name in vt.AGGREGATIONS:
    codes = vt.diff_tile(a, b, 32, 0, 0, aggregation=name)
    assert (codes[1, 0] > 0).all() and codes[0].sum() == 0 and codes[1, 1].sum() == 0, name
    level = vt.diff_level(a, b, aggregation=name)
    assert (vt.diff_tile(a, b, 64, 0, 0, level, aggregation=name) > 0).all(), name
  assert vt.diff_tile(a, b, 32, 0, 0, aggregation='mean')[1, 0, 0] < vt.diff_tile(a, b, 32, 0, 0)[1, 0, 0]
  # under the smallest coded difference: the smallest code
  assert vt.encode_differences(np.float64(1e-12)) == 1


def test_rms_and_mean_from_the_cached_level_are_those_from_the_images(monkeypatch):
  for dtype in (np.uint16, np.float32, np.uint8):
    # 300 x 520: not multiples of 16, 32, 64, the cells at the edges have fewer pixels
    a, b = noise(dtype=dtype)
    b[:100, :200] = a[:100, :200]
    b[150:170, 300:340] += 40
    for name in ('rms', 'mean'):
      for threads in (1, 4):
        monkeypatch.setattr(vt, 'LEVEL_THREADS', threads)
        level = vt.diff_level(a, b, aggregation=name)
        assert level.dtype == np.float32 and level.shape == (19, 33, 3)
        for scale in (16, 32, 64, 256):
          direct = vt.diff_tile(a, b, scale, 0, 0, aggregation=name)
          cached = vt.diff_tile(a, b, scale, 0, 0, level, aggregation=name)
          assert direct.shape == cached.shape
          assert np.abs(direct.astype(int) - cached).max() <= 1, (dtype, name, scale)
  # the next tile, from its part of the level
  a, b = noise((40, 16 * 256 + 100), np.uint8)
  for name in ('rms', 'mean'):
    level = vt.diff_level(a, b, aggregation=name)
    for scale in (16, 32):
      tx = 16 // scale if scale == 16 else 0
      direct, cached = (vt.diff_tile(a, b, scale, tx, 0, l, aggregation=name) for l in (None, level))
      assert direct.shape == cached.shape and np.abs(direct.astype(int) - cached).max() <= 1
  assert vt.diff_tile(a, b, 16, 1, 0, level, aggregation='mean').shape == (3, 7, 3)


def test_nan_against_a_number_is_the_largest_code_with_any_aggregation():
  a = np.zeros((300, 520), np.float32)
  b = a.copy()
  b[299, 519] = np.nan
  b[5, 5] = 0.25
  # NaN in both: no difference
  a[100, 100] = b[100, 100] = np.nan
  for name in vt.AGGREGATIONS:
    level = vt.diff_level(a, b, aggregation=name)
    for scale in (1, 2, 16, 32):
      # the tile with the last pixel
      tx, ty = 519 // (256 * scale), 299 // (256 * scale)
      for codes in [vt.diff_tile(a, b, scale, tx, ty, aggregation=name)] + ([vt.diff_tile(a, b, scale, tx, ty, level, aggregation=name)] if scale >= 16 else []):
        assert codes[-1, -1].tolist() == [255, 255, 255], (name, scale)
        assert (codes.reshape(-1, 3)[:-1] < 255).all(), (name, scale)
        if (tx, ty) == (0, 0):
          assert codes[100 // scale, 100 // scale].sum() == 0, (name, scale)
  # values too large for their squares: not an error, the largest code
  huge = np.full((32, 32), 1e30, np.float32)
  assert (vt.diff_tile(huge, np.zeros_like(huge), 16, 0, 0, aggregation='rms') == 255).all()


def test_aggregations_have_names():
  a = np.zeros((4, 4), np.uint8)
  assert vt.AGGREGATIONS == ('max', 'rms', 'mean')
  with pytest.raises(ValueError, match='aggregation is one of max, rms, mean'):
    vt.diff_tile(a, a, 1, 0, 0, aggregation='median')
  with pytest.raises(ValueError, match='aggregation is one of max, rms, mean'):
    vt.diff_level(a, a, aggregation='')


def test_diff_tile_s_aggregation(images, call):
  query = f"image_url=/s{images['ramp']}&image_url_ref=/s{images['gray']}&x=0&y=0"
  def codes_of(rest):
    response = call('get_diff_tile', f"{query}&{rest}")
    assert status(response) == 200
    h, w = map(int, response.headers['X-Tile-Shape'].split(','))
    return np.frombuffer(zlib.decompress(response.data), np.uint8).reshape(h, w, 3)
  # the largest by default
  assert np.array_equal(codes_of('scale=32'), codes_of('scale=32&aggregation=max'))
  # the decoded images, and the levels of the largest differences
  assert len(list(call.cache.glob('*.dat'))) == 2 + 3
  largest, rms, mean = (codes_of(f'scale=32&aggregation={name}') for name in vt.AGGREGATIONS)
  assert largest.shape == rms.shape == mean.shape == (2, 10, 3)
  # a ramp: its mean is under its root mean square, under its largest
  assert (mean <= rms).all() and (rms <= largest).all() and mean[0, 0, 0] < rms[0, 0, 0] < largest[0, 0, 0]
  # levels of each
  assert len(list(call.cache.glob('*.dat'))) == 2 + 3 * 3
  # the same from the images, and at scale 1 with any of them
  assert np.array_equal(rms, codes_of('scale=32&aggregation=rms'))
  assert np.array_equal(codes_of('scale=1'), codes_of('scale=1&aggregation=mean'))
  response = call('get_diff_tile', f"{query}&scale=32&aggregation=median")
  assert status(response) == 400 and 'aggregation is one of max, rms, mean' in response[0].get_json()['error']


@pytest.mark.parametrize('dtype', ['u1', 'u2', '>u2', 'i2', 'u4', 'f4', '?'])
@pytest.mark.parametrize('shape', [(1, 1), (67, 83, 3), (300, 277), (523, 1100, 4)], ids=str)
def test_the_levels_are_what_the_pixels_give(dtype, shape, monkeypatch):
  """Each of the reduced copies, made together, with their edges: against the plain computation. And in any bands and threads"""
  monkeypatch.setattr(vt, '_bands', lambda height, width, factor: ((y, min(height, y + 32)) for y in range(0, height, 32)))
  rng = np.random.default_rng(0)
  a, b = (rng.integers(0, 2 if dtype == '?' else 256, shape).astype(dtype) for _ in range(2))
  a, b = (image * image.dtype.type(200) if image.dtype.itemsize > 1 else image for image in (a, b))
  b[:shape[0] // 2] = a[:shape[0] // 2]
  if dtype == 'f4':
    a[-1, -1] = np.nan
  def cells(values, scale):
    return [[values[y:y + scale, x:x + scale] for x in range(0, shape[1], scale)] for y in range(0, shape[0], scale)]
  means = vt.mean_levels(a)
  scales = vt.check_pair(a, b)
  codes = {name: vt.diff_levels(a, b, scales, name) for name in vt.AGGREGATIONS}
  assert set(means) == set(vt.LEVELS)
  d = vt.differences(a, b, *scales)
  for scale in vt.LEVELS:
    assert means[scale].dtype == np.float32
    padded = np.pad(a, [(0, -shape[0] % scale), (0, -shape[1] % scale)] + [(0, 0)] * (a.ndim - 2), mode='edge')
    expected = np.array([[padded[y:y + scale, x:x + scale].mean(axis=(0, 1), dtype=np.float64) for x in range(0, shape[1], scale)] for y in range(0, shape[0], scale)])
    assert np.allclose(means[scale], expected, rtol=1e-6, equal_nan=True)
    with np.errstate(invalid='ignore'):
      largest = np.array([[cell.max(axis=(0, 1)) for cell in row] for row in cells(d, scale)])
      squares = np.array([[np.sqrt(np.square(cell, dtype=np.float64).mean(axis=(0, 1))) for cell in row] for row in cells(d, scale)])
      mean = np.array([[cell.mean(axis=(0, 1), dtype=np.float64) for cell in row] for row in cells(d, scale)])
    assert np.array_equal(np.broadcast_to(codes['max'][scale], largest.shape), vt.encode_differences(largest))
    # NaN are the largest differences: see test_nan_against_a_number_is_the_largest_code_with_any_aggregation
    valid = np.isfinite(mean)
    assert np.allclose(np.broadcast_to(codes['rms'][scale], mean.shape)[valid], squares[valid], rtol=1e-5)
    assert np.allclose(np.broadcast_to(codes['mean'][scale], mean.shape)[valid], mean[valid], rtol=1e-5)


def test_tiles_are_the_same_with_or_without_the_levels():
  a = np.random.default_rng(0).integers(0, 65536, (700, 1300, 3), dtype=np.uint16)
  b = a.copy()
  b[100:600, 200:900] ^= 0x1f
  tone = dict(channel='rgb', exposure=1.0, gamma=1.5)
  scales = vt.check_pair(a, b)
  means, largest = vt.mean_levels(a), vt.diff_levels(a, b, scales)
  for scale in (1, 2, *vt.LEVELS):
    level = vt.level_scale(scale)
    assert np.array_equal(vt.levels_tile(a, scale, 0, 0, tone), vt.levels_tile(a, scale, 0, 0, tone, means.get(level)))
    assert np.array_equal(vt.diff_tile(a, b, scale, 0, 0, None, scales), vt.diff_tile(a, b, scale, 0, 0, largest.get(level), scales))
