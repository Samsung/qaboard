"""examples/image-readers: the values they give, and that the server reads their images without having them in memory"""
import importlib.util
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from qaboard import images as site_images

EXAMPLES = Path(__file__).resolve().parents[2] / 'examples' / 'image-readers'
if not EXAMPLES.is_dir():
  pytest.skip("needs the repository's examples/: the backend's image only has backend/, CI mounts them", allow_module_level=True)

def load(name):
  spec = importlib.util.spec_from_file_location(name, EXAMPLES / f'{name}.py')
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module

hex_texts, raws = load('hex_texts'), load('raws')


def footer(values, **info):
  channels = values.shape[2] if values.ndim == 3 else 1
  return '# ' + ' '.join(f'{k}={v}' for k, v in {'width': values.shape[1], 'height': values.shape[0], 'channels': channels, 'dtype': values.dtype.name, **info}.items())

def lines_of(values, form='{:x}'):
  pixels = values.reshape(-1, values.shape[2] if values.ndim == 3 else 1)
  return [' '.join(form.format(v) for v in pixel) for pixel in pixels.tolist()]

def write(path, values, form='{:x}', end='\n', last='\n'):
  path.write_bytes((end.join(lines_of(values, form)) + last + footer(values, pattern='GRBG')).encode())
  return path

def read(path):
  image, _ = hex_texts.open_image(path)
  values = np.concatenate(list(image.bands()))
  assert values.shape == image.shape and values.dtype == image.dtype
  return values

@pytest.fixture(params=[(np.uint16, ()), (np.uint8, (3,)), (np.uint16, (4,)), (np.uint32, ())], ids=str)
def values(request):
  dtype, channels = request.param
  # of any number of digits
  bits = np.random.default_rng(0).integers(0, 8 * np.dtype(dtype).itemsize + 1, (31, 47, *channels))
  return (np.random.default_rng(1).random(bits.shape) * 2.0 ** bits).astype(dtype)

@pytest.fixture(params=[50, 1000, 1 << 22])
def chunks(request, monkeypatch):
  monkeypatch.setattr(hex_texts, 'CHUNK_BYTES', request.param)


@pytest.mark.parametrize('form', ['{:x}', '{:X}', '{:#x}', '0X{:x}', '{:04x}', '{:08X}', ' {:x}\t', '{:6x}'])
@pytest.mark.parametrize('end,last', [('\n', '\n'), ('\r\n', '\r\n'), (' \n', ''), ('\n', '\n\n \n')])
def test_hex_values(tmp_path, values, chunks, form, end, last):
  assert np.array_equal(read(write(tmp_path / 'image.hex', values, form, end, last)), values)


def test_lines_that_change_in_the_middle(tmp_path, chunks):
  """The shortcut for lines of the same length is taken for some chunks only"""
  values = np.arange(400 * 100, dtype=np.uint16).reshape(400, 100)
  lines = [f'{v:04x}' if i < 20_000 or i > 30_000 else f'{v:x}' for i, v in enumerate(values.ravel().tolist())]
  path = tmp_path / 'image.hex'
  path.write_text('\n'.join(lines) + '\n' + footer(values))
  assert np.array_equal(read(path), values)


@pytest.mark.parametrize('form', ['{:x}', '{:04x}'])
@pytest.mark.parametrize('change', [
  lambda lines: lines[:-1], lambda lines: lines[:-47], lambda lines: [*lines, *lines[:47]], lambda lines: [*lines, '1 2 3'],
  lambda lines: [*lines[:5], '1 2', *lines[6:]], lambda lines: [*lines[:5], '1 2 3 4', '1 2', *lines[7:]],
  lambda lines: [*lines[:5], '', *lines[5:]], lambda lines: [*lines[:5], '1 2 g', *lines[6:]], lambda lines: [*lines[:5], '1 2 x3', *lines[6:]],
  lambda lines: [*lines[:5], '1 2 0x', *lines[6:]], lambda lines: [*lines[:5], '1 2 10x3', *lines[6:]],
  lambda lines: [*lines[:5], '1 2 10000', *lines[6:]], lambda lines: [*lines[:5], '1 2 -3', *lines[6:]],
], ids=['a pixel less', 'a row less', 'a row more', 'a pixel more', 'a value less', 'a value on another line', 'an empty line', 'not hexadecimal',
        'x alone', '0x alone', 'digits before 0x', 'too large', 'negative'])
def test_wrong_texts_are_errors_not_shifted_pixels(tmp_path, chunks, form, change):
  from backend.image_regions import ReaderRegions
  values = np.arange(31 * 47 * 3, dtype=np.uint16).reshape(31, 47, 3)
  path = tmp_path / 'image.hex'
  path.write_text('\n'.join(change(lines_of(values, form))) + '\n' + footer(values))
  image, _ = hex_texts.open_image(path)
  with pytest.raises(ValueError):
    list(ReaderRegions(image, path).bands())

def test_a_hex_without_its_end(tmp_path):
  path = tmp_path / 'image.hex'
  path.write_text('1\n2\n3\n')
  with pytest.raises(ValueError, match='no footer'):
    hex_texts.open_image(path)


@pytest.fixture
def pixels(tmp_path, dummy_app, monkeypatch, storage_in_tmp):
  """/output/image/pixels, on a server with both readers"""
  import backend.api.image as image_api
  readers = tuple(site_images.Reader(module.__name__, frozenset(module.EXTENSIONS), getattr(module, 'read_image', None) or site_images.partial(site_images.read_all, module.open_image),
                                     getattr(module, 'open_image', None), getattr(module, 'other_files', None)) for module in (hex_texts, raws))
  monkeypatch.setattr(site_images, 'site_readers', lambda: readers)
  cache = tmp_path / 'cache'
  cache.mkdir()
  def call(path, x, y, w, h):
    with patch.object(image_api, 'image_cache_dir', cache), \
         dummy_app.test_request_context(f'/api/v1/output/image/pixels?image_url=/s{path}&x={x}&y={y}&w={w}&h={h}'):
      response = image_api.get_pixels()
    response, status = response[:2] if isinstance(response, tuple) else (response, 200)
    return status, response.get_json()
  call.cache = cache
  return call

def test_a_hex_is_decoded_once_in_the_cache(tmp_path, pixels, values):
  path = write(tmp_path / 'image.hex', values)
  with patch.object(hex_texts, 'parse', wraps=hex_texts.parse) as parse:
    for _ in range(2):
      status, data = pixels(path, 5, 7, 20, 10)
      assert status == 200, data
      assert data['values'] == values[7:17, 5:25].tolist() and data['sensor']['cfa']
    assert parse.call_count == 1
  # a wrong file says so, and leaves nothing
  write(path, values[:-1])
  path.write_bytes(path.read_bytes().replace(b'height=30', b'height=31'))
  status, data = pixels(path, 5, 7, 20, 10)
  assert status == 400 and 'the image has 31' in data['error']
  assert len(list(pixels.cache.glob('*.dat'))) == 1 and not list(pixels.cache.glob('*.tmp'))

def test_a_raw_is_read_in_place(tmp_path, pixels):
  values = np.arange(48 * 64, dtype=np.uint16).reshape(48, 64)
  path, sidecar = tmp_path / 'image.raw', tmp_path / 'image.raw.json'
  values.tofile(path)
  sidecar.write_text(json.dumps({'height': 48, 'width': 64, 'dtype': 'uint16', 'pattern': 'GRBG'}))
  status, data = pixels(path, 5, 7, 20, 10)
  assert status == 200 and data['values'] == values[7:17, 5:25].tolist() and data['meta']['pattern'] == 'GRBG'
  assert not list(pixels.cache.glob('*.dat'))
  # the sidecar was wrong: the image is as it says now
  sidecar.write_text(json.dumps({'height': 64, 'width': 48, 'dtype': 'uint16', 'pattern': 'RGGB'}))
  status, data = pixels(path, 5, 7, 20, 10)
  assert data['values'] == values.reshape(64, 48)[7:17, 5:25].tolist() and data['meta']['pattern'] == 'RGGB'
  sidecar.write_text(json.dumps({'height': 64, 'width': 64, 'dtype': 'uint16'}))
  status, data = pixels(path, 5, 7, 20, 10)
  assert status == 400 and 'its sidecar says' in data['error']
