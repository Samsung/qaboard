"""
Regions read from images' files (backend/image_regions.py) have the values of the whole image decoded, bit for bit
"""
import io
import os
import struct

import numpy as np
import pytest
from PIL import Image

from backend import image_regions, images

HEIGHT, WIDTH = 150, 210
# corners, edges, across tiles, everything
REGIONS = [(0, 1, 0, 1), (0, HEIGHT, 0, WIDTH), (HEIGHT - 1, HEIGHT, WIDTH - 1, WIDTH), (60, 70, 60, 70), (64, 128, 64, 128),
           (HEIGHT - 5, HEIGHT, 3, 9), (17, 100, WIDTH - 20, WIDTH), (31, 33, 0, WIDTH), (0, HEIGHT, 15, 17)]


def photo(dtype, channels=None):
  """Smooth, with noise: compressed with loss, neighbors differ"""
  rng = np.random.default_rng(3)
  y, x = np.mgrid[0:HEIGHT, 0:WIDTH]
  shape = (HEIGHT, WIDTH) if channels is None else (HEIGHT, WIDTH, channels)
  values = (np.sin(y / 19) + np.cos(x / 13) + 2) / 4
  values = values if channels is None else np.stack([values * (1 - c / 5) for c in range(channels)], axis=2)
  values = values + rng.normal(0, 0.03, shape)
  dtype = np.dtype(dtype)
  if dtype.kind == 'f':
    return values.astype(dtype)
  info = np.iinfo(dtype)
  return (np.clip(values, 0, 1) * (float(info.max) - float(info.min)) + float(info.min)).astype(dtype)


@pytest.fixture(autouse=True)
def small_images_too(monkeypatch):
  monkeypatch.setattr(image_regions, 'TIFF_MIN_PIXELS', 1)


def same_as_decoded(path, regions=None):
  whole, meta = images.read_image(path)
  regions = regions or image_regions.open_tiff(path)
  assert regions is not None, path.name
  assert (regions.shape, regions.dtype, regions.meta) == (whole.shape, whole.dtype, meta)
  for y0, y1, x0, x1 in REGIONS:
    assert np.array_equal(regions[y0:y1, x0:x1], whole[y0:y1, x0:x1], equal_nan=whole.dtype.kind == 'f'), (path.name, y0, y1, x0, x1)
  assert regions[7, 9].tolist() == whole[7, 9].tolist()
  assert np.array_equal(regions[::16, ::16], whole[::16, ::16])
  return regions


TIFFS = {
  **{f'{dtype} {channels or "gray"} {compression or "plain"}{" predictor" if predictor else ""} {name}':
       dict(dtype=dtype, channels=channels, compression=compression, predictor=predictor, **layout)
     for dtype, channels in [('u1', None), ('u1', 3), ('u1', 4), ('<u2', None), ('<u2', 3), ('>u2', None), ('>u2', 3), ('f4', None), ('i4', None), ('i2', 3)]
     for compression, predictor in [(None, False), ('zlib', False), ('zlib', True)]
     for name, layout in {'tiles': {'tile': (64, 48)}, 'strips': {'rowsperstrip': 7}, 'one strip': {}}.items()
     if not (predictor and dtype == 'f4')},
  # planes apart
  **{f'planar {compression or "plain"} {name}': dict(dtype='u1', channels=3, compression=compression, planar=True, **layout)
     for compression in (None, 'zlib') for name, layout in {'tiles': {'tile': (64, 64)}, 'strips': {'rowsperstrip': 11}}.items()},
  'gray and alpha': dict(dtype='<u2', channels=2, compression='zlib', tile=(32, 32), photometric='minisblack', extrasamples=['unassalpha']),
  'white is zero': dict(dtype='u1', channels=None, compression='zlib', tile=(32, 32), photometric='miniswhite'),
  'bigtiff': dict(dtype='<u2', channels=3, compression='zlib', predictor=True, tile=(64, 64), bigtiff=True),
  'lzma': dict(dtype='<u2', channels=3, compression='lzma', tile=(64, 64)),
}

@pytest.mark.parametrize('name', TIFFS)
def test_tiffs(tmp_path, name):
  import tifffile
  options = dict(TIFFS[name])
  dtype, channels, planar = np.dtype(options.pop('dtype')), options.pop('channels'), options.pop('planar', False)
  values = photo(dtype, channels)
  path = tmp_path / 'image.tiff'
  # Pillow and tifffile don't agree on what they read: whatever they read, regions must read
  byteorder = '>' if dtype.byteorder == '>' else '<'
  if planar:
    values, options = np.moveaxis(values, 2, 0), {**options, 'planarconfig': 'separate'}
  options.setdefault('photometric', 'rgb' if channels in (3, 4) else 'minisblack')
  if channels == 4:
    options['extrasamples'] = ['unassalpha']
  tifffile.imwrite(path, values, byteorder=byteorder, metadata=None, **options)
  try:
    images.read_image(path)
  except Exception:
    # e.g. floating point predictors: an error either way
    assert image_regions.open_tiff(path) is None
    return
  if options.get('compression') and 'tile' not in options and 'rowsperstrip' not in options:
    # tifffile cuts strips of 256 KB: smaller than some of the images
    pass
  same_as_decoded(path)


@pytest.mark.parametrize('compression', ['raw', 'tiff_lzw', 'tiff_adobe_deflate', 'packbits', 'jpeg', 'zstd', 'webp'])
@pytest.mark.parametrize('mode', ['L', 'RGB', 'P', 'I;16', 'CMYK', 'YCbCr'])
def test_tiffs_of_pillow(tmp_path, mode, compression):
  """Strips written by libtiff: JPEG tables, color maps..."""
  path = tmp_path / 'image.tif'
  rgb = Image.fromarray(photo('u1', 3))
  image = Image.fromarray(photo('u2')) if mode == 'I;16' else rgb.quantize(50) if mode == 'P' else rgb.convert(mode)
  try:
    image.save(path, compression=compression)
    images.read_image(path)
  except Exception:
    pytest.skip("Pillow can't write or read it")
  if image_regions.open_tiff(path) is None:
    assert (mode, compression) in {('YCbCr', 'raw')}, "we could read its regions"
    return
  same_as_decoded(path)


def write_jpeg_tiles(path, values, subsampling, tile=64):
  """A tiled TIFF of JPEGs, like scanners' and pyramids'"""
  tiles = []
  for y in range(0, HEIGHT, tile):
    for x in range(0, WIDTH, tile):
      cells = values[y:y + tile, x:x + tile]
      cells = np.pad(cells, [(0, tile - cells.shape[0]), (0, tile - cells.shape[1]), (0, 0)], mode='edge')
      buffer = io.BytesIO()
      Image.fromarray(cells).save(buffer, 'JPEG', quality=80, subsampling=subsampling)
      tiles.append(buffer.getvalue())
  def pack(kind, *numbers):
    return kind, len(numbers), struct.pack(f'<{len(numbers)}{"H" if kind == 3 else "I"}', *numbers)
  offsets = np.cumsum([8, *map(len, tiles)]).tolist()
  end = offsets.pop()
  factor = {0: 1, 2: 2}[subsampling]
  tags = {256: pack(4, WIDTH), 257: pack(4, HEIGHT), 258: pack(3, 8, 8, 8), 259: pack(3, 7), 262: pack(3, 6), 277: pack(3, 3), 284: pack(3, 1),
          322: pack(4, tile), 323: pack(4, tile), 324: pack(4, *offsets), 325: pack(4, *map(len, tiles)), 530: pack(3, factor, factor)}
  entries, extra = b'', b''
  extra_at = end + 2 + 12 * len(tags) + 4
  for code, (kind, count, data) in tags.items():
    if len(data) > 4:
      entries += struct.pack('<HHII', code, kind, count, extra_at + len(extra))
      extra += data
    else:
      entries += struct.pack('<HHI', code, kind, count) + data.ljust(4, b'\0')
  path.write_bytes(b'II' + struct.pack('<HI', 42, end) + b''.join(tiles) + struct.pack('<H', len(tags)) + entries + bytes(4) + extra)


@pytest.mark.parametrize('subsampling', [0, 2])
def test_jpeg_tiles(tmp_path, subsampling):
  path = tmp_path / 'image.tiff'
  write_jpeg_tiles(path, photo('u1', 3), subsampling)
  same_as_decoded(path)


def test_pyramids_are_read_at_full_resolution(tmp_path):
  import tifffile
  path = tmp_path / 'pyramid.tiff'
  values = photo('u2', 3)
  with tifffile.TiffWriter(path) as tiff:
    tiff.write(values, tile=(64, 64), compression='zlib', photometric='rgb', subifds=1)
    tiff.write(values[::2, ::2], tile=(64, 64), compression='zlib', photometric='rgb', subfiletype=1)
    tiff.write(values[::4, ::4], tile=(64, 64), compression='zlib', photometric='rgb', subfiletype=1)
  assert same_as_decoded(path).shape == values.shape


@pytest.mark.parametrize('what', ['orientation', 'xmp', 'bits', 'cut', 'empty tile', 'one strip', 'small', 'too big', 'text'])
def test_tiffs_decoded_whole(tmp_path, monkeypatch, what):
  """Those we aren't sure to read like the whole image"""
  import tifffile
  path = tmp_path / 'image.tiff'
  options: dict = dict(tile=(64, 64), compression='zlib', metadata=None)
  values = photo('u1')
  if what == 'orientation':
    options['extratags'] = [(274, 3, 1, 6, True)]
  if what == 'xmp':
    options['extratags'] = [(700, 1, None, b'<x:xmpmeta xmlns:x="adobe:ns:meta/" tiff:Orientation="6"></x:xmpmeta>', True)]
  if what == 'bits':
    values = values > 100
  if what == 'one strip':
    monkeypatch.setattr(image_regions, 'MAX_CELL_PIXELS', WIDTH * HEIGHT - 1)
    options = dict(compression='zlib', rowsperstrip=HEIGHT)
  if what == 'small':
    monkeypatch.setattr(image_regions, 'TIFF_MIN_PIXELS', WIDTH * HEIGHT + 1)
  if what == 'too big':
    monkeypatch.setattr(images, 'MAX_PIXELS', WIDTH * HEIGHT - 1)
  tifffile.imwrite(path, values, **options)
  if what == 'cut':
    with tifffile.TiffFile(path) as tiff:
      page = tiff.pages.first
      last = max(page.dataoffsets) + 3
    path.write_bytes(path.read_bytes()[:last])
  if what == 'empty tile':
    with tifffile.TiffFile(path, mode='r+b') as tiff:
      tag = tiff.pages.first.tags[325]
      tag.overwrite([0, *tag.value[1:]])
  if what == 'text':
    path.write_text("not an image")
  assert image_regions.open_tiff(path) is None


def test_a_file_replaced_is_not_read(tmp_path):
  import tifffile
  path = tmp_path / 'image.tiff'
  for tile in (64, None):
    tifffile.imwrite(path, photo('u1'), tile=tile and (tile, tile), compression=tile and 'zlib')
    regions = image_regions.open_tiff(path)
    assert regions is not None
    regions[3:5, 3:5]
    tifffile.imwrite(path, photo('u1')[::-1], tile=tile and (tile, tile), compression=tile and 'zlib')
    os.utime(path, ns=(1, 1))
    with pytest.raises(image_regions.Changed):
      regions[3:5, 3:5]
    path.unlink()
    with pytest.raises(image_regions.Changed):
      regions[3:5, 3:5]


# --- Memory maps returned by sites' readers ---

def rgb_file(path, dtype='<u2', header=0):
  values = photo('u2', 3).astype(dtype)
  path.write_bytes(b'h' * header + values.tobytes())
  return values

VIEWS = {
  'plain': lambda path: np.memmap(path, dtype='<u2', mode='r', shape=(HEIGHT, WIDTH, 3)),
  'writable': lambda path: np.memmap(path, dtype='<u2', shape=(HEIGHT, WIDTH, 3)),
  'reshaped': lambda path: np.memmap(path, dtype='<u2', mode='r').reshape(-1, WIDTH, 3),
  'an array on it': lambda path: np.asarray(np.memmap(path, dtype='<u2', mode='r')).reshape(-1, WIDTH, 3),
  'big endian': lambda path: np.memmap(path, dtype='>u2', mode='r', shape=(HEIGHT, WIDTH, 3)),
  'other type': lambda path: np.memmap(path, dtype='<u2', mode='r', shape=(HEIGHT, WIDTH, 3)).view('<i2'),
  'cropped': lambda path: np.memmap(path, dtype='<u2', mode='r', shape=(HEIGHT, WIDTH, 3))[20:, 11:-3],
  'one channel': lambda path: np.memmap(path, dtype='<u2', mode='r', shape=(HEIGHT, WIDTH, 3))[:, :, 1],
  'every other pixel': lambda path: np.memmap(path, dtype='<u2', mode='r', shape=(HEIGHT, WIDTH, 3))[::2, 1::2],
  'upside down': lambda path: np.memmap(path, dtype='<u2', mode='r', shape=(HEIGHT, WIDTH, 3))[::-1],
  'mirrored': lambda path: np.memmap(path, dtype='<u2', mode='r', shape=(HEIGHT, WIDTH, 3))[:, ::-1, ::-1],
  'planes': lambda path: np.moveaxis(np.memmap(path, dtype='<u2', mode='r', shape=(3, HEIGHT, WIDTH)), 0, 2),
  'fortran': lambda path: np.memmap(path, dtype='<u2', mode='r', shape=(HEIGHT, WIDTH, 3), order='F'),
  'transposed': lambda path: np.memmap(path, dtype='<u2', mode='r', shape=(WIDTH, HEIGHT, 3)).transpose(1, 0, 2),
  'gray, 3 values a pixel': lambda path: np.memmap(path, dtype='<u2', mode='r', shape=(HEIGHT, 3 * WIDTH)),
  'after a header': lambda path: np.memmap(path, dtype='<u2', mode='r', offset=6, shape=(HEIGHT - 1, WIDTH, 3)),
}

@pytest.mark.parametrize('name', VIEWS)
def test_memory_maps(tmp_path, monkeypatch, name):
  path = tmp_path / 'image.raw'
  rgb_file(path)
  view = VIEWS[name](path)
  expected = np.array(view)
  for coalesce in (0, image_regions.COALESCE_BYTES):
    monkeypatch.setattr(image_regions, 'COALESCE_BYTES', coalesce)
    regions = image_regions.of_reader(view, path)
    assert isinstance(regions, image_regions.FileRegions)
    assert (regions.shape, regions.dtype) == (expected.shape, expected.dtype)
    for y0, y1, x0, x1 in [*REGIONS, (0, 9999, 0, 9999)]:
      assert np.array_equal(regions[y0:y1, x0:x1], expected[y0:y1, x0:x1])
    assert np.array_equal(np.asarray(regions), expected)
    assert np.array_equal(regions[::16, ::16], expected[::16, ::16]) and regions[5, 6].tolist() == expected[5, 6].tolist()
    assert np.array_equal(regions[5], expected[5]) and np.array_equal(regions[:, 5:7], expected[:, 5:7])
    assert regions.by_rows == (name not in ('fortran', 'transposed'))


def test_arrays_not_read_from_the_file(tmp_path):
  """What a reader returns that isn't its file as it is: kept as it is"""
  path, other = tmp_path / 'image.raw', tmp_path / 'other.raw'
  values = rgb_file(path)
  rgb_file(other)
  changed = np.memmap(path, dtype='<u2', mode='c', shape=values.shape)
  changed[0] = 1
  for array in (values, values.tolist(), changed, np.memmap(other, dtype='<u2', mode='r', shape=values.shape),
                np.memmap(path, dtype='<u2', mode='r', shape=values.shape) + np.uint16(1), np.memmap(path, dtype='<u2', mode='r')):
    found = image_regions.of_reader(array, path)
    assert type(found) is np.ndarray and np.array_equal(found, np.asarray(array))


def test_a_raw_cut_short_is_an_error_not_a_crash(tmp_path):
  path = tmp_path / 'image.raw'
  values = rgb_file(path)
  stat = path.stat()
  regions = image_regions.of_reader(np.memmap(path, dtype='<u2', mode='r', shape=values.shape), path)
  with open(path, 'r+b') as file:
    file.truncate(stat.st_size // 2)
  with pytest.raises(image_regions.Changed):
    regions[HEIGHT - 5:, :5]
  # cut between two reads of an open file
  rgb_file(path)
  kept_open = image_regions.FileRegions(path, values.shape, values.dtype, file=image_regions.OpenFile(path))
  assert np.array_equal(kept_open[3:5, 3:5], values[3:5, 3:5])
  with open(path, 'r+b') as file:
    file.truncate(stat.st_size // 2)
  with pytest.raises(image_regions.Changed):
    kept_open[HEIGHT - 5:, :5]


def test_few_reads_for_network_storage(tmp_path, monkeypatch):
  """Each read is a round trip: rows close together are one read, the others are asked for before the first is waited for"""
  asked, reads = [], []
  monkeypatch.setattr(image_regions.os, 'posix_fadvise', lambda fd, *args: asked.append(args), raising=False)
  pread = os.pread
  monkeypatch.setattr(image_regions.os, 'pread', lambda *args: (reads.append(args[1:]), pread(*args))[1])
  path = tmp_path / 'image.raw'
  values = np.arange(100 * 50_000, dtype=np.uint16).reshape(100, 50_000)
  values.tofile(path)
  regions = image_regions.of_reader(np.memmap(path, dtype=np.uint16, mode='r', shape=values.shape), path)
  assert np.array_equal(regions[8:72, 64:128], values[8:72, 64:128])
  assert len(reads) == len(asked) == 64
  monkeypatch.setattr(image_regions, 'COALESCE_BYTES', 100_000)
  reads.clear()
  assert np.array_equal(regions[8:72, 64:128], values[8:72, 64:128])
  assert len(reads) == 1


def test_samples_of_an_array_dont_read_the_rows_between(tmp_path, monkeypatch):
  """Differences look at one row in 16 for the scale of the values: not at the whole file"""
  values = photo('<u2', 3).repeat(20, axis=1)
  values.tofile(tmp_path / 'raw')
  image = image_regions.FileRegions(tmp_path / 'raw', values.shape, '<u2')
  monkeypatch.setattr(image_regions, 'COALESCE_BYTES', 1000)
  read = []
  pread = image_regions.OpenFile._pread
  monkeypatch.setattr(image_regions.OpenFile, '_pread', lambda self, size, offset: read.append(size) or pread(self, size, offset))
  for rows, columns in ((slice(None, None, 16), slice(None, None, 16)), (slice(3, 140, 7), slice(5, 900)), (slice(3, 5, 7), slice(None))):
    assert np.array_equal(image[rows, columns], values[rows, columns])
  read.clear()
  assert image[::16, ::16].shape == (10, 263, 3)
  assert sum(read) <= values[::16].nbytes
