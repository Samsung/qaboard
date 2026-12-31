"""Thumbnails of inputs (backend/thumbnails.py): the decoders' order, formats, and what they answer"""
import io
from types import SimpleNamespace

import pytest

from backend import thumbnails


def decoded(data):
  from PIL import Image
  image = Image.open(io.BytesIO(data))
  image.load()
  return image


@pytest.fixture(autouse=True)
def no_site_decoders(monkeypatch):
  monkeypatch.setattr(thumbnails, 'site_decoders', lambda: ())


def test_images_are_downscaled_to_jpegs(tmp_path):
  from PIL import Image
  Image.new('RGB', (1000, 500), (10, 200, 30)).save(tmp_path / 'a.png')
  image = decoded(thumbnails.make_thumbnail(str(tmp_path / 'a.png'), 256))
  assert (image.format, image.mode, image.size) == ('JPEG', 'RGB', (256, 128))
  r, g, b = image.getpixel((10, 10))
  assert g > 150 and r < 60
  # small images aren't enlarged
  Image.new('L', (40, 30), 128).save(tmp_path / 'small.jpg')
  assert decoded(thumbnails.make_thumbnail(str(tmp_path / 'small.jpg'), 256)).size == (40, 30)


def test_16_bit_images_are_stretched(tmp_path):
  from PIL import Image
  import numpy as np
  pixels = np.zeros((20, 20), dtype=np.uint16)
  pixels[:, 10:] = 1000  # dark in 16 bits: white once stretched
  Image.fromarray(pixels).save(tmp_path / 'a.tif')
  image = decoded(thumbnails.make_thumbnail(str(tmp_path / 'a.tif'), 64))
  assert image.getpixel((2, 2))[0] < 20 and image.getpixel((17, 2))[0] > 235


def test_transparency_is_on_white(tmp_path):
  from PIL import Image
  Image.new('RGBA', (20, 20), (0, 0, 0, 0)).save(tmp_path / 'a.png')
  assert min(decoded(thumbnails.make_thumbnail(str(tmp_path / 'a.png'), 64)).getpixel((5, 5))) > 245


def test_unreadable_files(tmp_path):
  # no decoder reads the format
  (tmp_path / 'a.raw').write_bytes(b'\x01' * 1000)
  assert thumbnails.make_thumbnail(str(tmp_path / 'a.raw'), 64) is None
  # a decoder reads the format, and fails on the file: not the same answer
  with pytest.raises(thumbnails.DecodeFailed) as failed:
    thumbnails.make_thumbnail(str(tmp_path / 'missing.png'), 64)
  assert failed.value.decoder == 'pillow' and 'FileNotFoundError' in failed.value.error
  from PIL import Image
  import numpy as np
  Image.fromarray(np.random.default_rng(0).integers(0, 255, (200, 200, 3), dtype=np.uint8)).save(tmp_path / 'whole.png')
  (tmp_path / 'truncated.png').write_bytes((tmp_path / 'whole.png').read_bytes()[:5000])
  with pytest.raises(thumbnails.DecodeFailed):
    thumbnails.make_thumbnail(str(tmp_path / 'truncated.png'), 64)
  (tmp_path / 'broken.mp4').write_bytes(b'not a video')
  try:
    import av  # noqa: F401
  except ImportError:
    assert thumbnails.make_thumbnail(str(tmp_path / 'broken.mp4'), 64) is None
  else:
    with pytest.raises(thumbnails.DecodeFailed):
      thumbnails.make_thumbnail(str(tmp_path / 'broken.mp4'), 64)


def test_a_failing_decoder_is_tried_again_alone(tmp_path, monkeypatch):
  """Out of memory with other decodes: tried again alone, and it works. Failing alone too: DecodeFailed, not None"""
  from PIL import Image
  (tmp_path / 'a.raw').write_bytes(b'\x01' * 100)
  calls = []
  def flaky(path, size):
    calls.append(thumbnails.alone.locked())
    if len(calls) == 1:
      raise MemoryError()
    return Image.new('RGB', (size, size))
  monkeypatch.setattr(thumbnails, 'site_decoders', lambda: (('raw', flaky),))
  assert decoded(thumbnails.make_thumbnail(str(tmp_path / 'a.raw'), 64)).size == (64, 64)
  assert calls == [False, True]
  def broken(path, size):
    raise ValueError("bad header\nmore lines")
  monkeypatch.setattr(thumbnails, 'site_decoders', lambda: (('raw', broken),))
  with pytest.raises(thumbnails.DecodeFailed) as failed:
    thumbnails.make_thumbnail(str(tmp_path / 'a.raw'), 64)
  assert (failed.value.decoder, failed.value.error) == ('raw', 'ValueError: bad header')
  assert not thumbnails.alone.locked()


def test_big_files_are_decoded_one_at_a_time(tmp_path, monkeypatch):
  from PIL import Image
  (tmp_path / 'big.raw').write_bytes(b'\x01' * 2000)
  monkeypatch.setattr(thumbnails, 'BIG_FILE_BYTES', 1000)
  calls = []
  def decoder(path, size):
    calls.append(thumbnails.alone.locked())
    return Image.new('RGB', (size, size))
  monkeypatch.setattr(thumbnails, 'site_decoders', lambda: (('raw', decoder),))
  thumbnails.make_thumbnail(str(tmp_path / 'big.raw'), 64)
  assert calls == [True]
  # another big one waits for its turn, then gives up: Busy, the web app asks again
  with thumbnails.alone:
    with pytest.raises(thumbnails.Busy):
      thumbnails.make_thumbnail(str(tmp_path / 'big.raw'), 64, wait_s=0.05)


def test_site_decoders_come_first(tmp_path, monkeypatch):
  from PIL import Image
  Image.new('RGB', (10, 10), (255, 0, 0)).save(tmp_path / 'a.png')
  (tmp_path / 'a.raw').write_bytes(b'\x01' * 100)
  calls = []
  def failing(path, size, *rest, **kwargs):
    calls.append('failing')
    raise RuntimeError("can't")
  def raw_only(path, size):
    calls.append('raw')
    return Image.new('RGB', (size * 2, size), (0, 0, 255)) if path.endswith('.raw') else None
  monkeypatch.setattr(thumbnails, 'site_decoders', lambda: (('failing', failing), ('raw', raw_only)))
  image = decoded(thumbnails.make_thumbnail(str(tmp_path / 'a.raw'), 64))
  assert image.size == (64, 32) and image.getpixel((5, 5))[2] > 200
  assert calls == ['failing', 'raw']
  # then Pillow
  assert decoded(thumbnails.make_thumbnail(str(tmp_path / 'a.png'), 64)).getpixel((5, 5))[0] > 200


def test_site_decoders_from_entry_points(monkeypatch):
  from types import SimpleNamespace
  from qaboard import images, thumbnails as shared
  class EntryPoint:
    def __init__(self, name, value):
      self.name, self.value = name, value
    def load(self):
      if self.value is None:
        raise ImportError("not installed")
      return self.value
  decoder = lambda path, size: None
  reader = SimpleNamespace(EXTENSIONS={'RAW', '.hex'}, read_image=lambda path: ([[0]], {}))
  installed = {
    'qaboard.thumbnails': [EntryPoint('clouds', decoder), EntryPoint('broken', None)],
    'qaboard.images': [EntryPoint('raws', reader), EntryPoint('broken', None), EntryPoint('not a module', decoder)],
  }
  monkeypatch.undo()
  for module in (images, shared):
    monkeypatch.setattr(module, 'site_entry_points', lambda group: installed.get(group, []))
  images.site_readers.cache_clear()
  thumbnails.site_decoders.cache_clear()
  try:
    assert thumbnails.site_decoders()[0] == ('clouds', decoder)
    assert [name for name, _ in thumbnails.decoders()] == ['clouds', 'raws', 'pillow', 'av']
    assert [(r.name, r.extensions) for r in images.site_readers()] == [('raws', {'.raw', '.hex'})]
    assert images.site_reader('/data/a.HEX').name == 'raws' and images.site_reader('/data/hex') is None
  finally:
    images.site_readers.cache_clear()
    thumbnails.site_decoders.cache_clear()


def test_first_frame_of_videos(tmp_path):
  av = pytest.importorskip('av')
  import numpy as np
  path = str(tmp_path / 'a.mp4')
  try:
    with av.open(path, mode='w') as container:
      stream = container.add_stream('mpeg4', rate=5)
      stream.width, stream.height, stream.pix_fmt = 64, 48, 'yuv420p'
      for i in range(3):
        frame = av.VideoFrame.from_ndarray(np.full((48, 64, 3), (250, 250, 250) if i == 0 else (0, 0, 0), dtype=np.uint8), format='rgb24')
        for packet in stream.encode(frame):
          container.mux(packet)
      for packet in stream.encode():
        container.mux(packet)
  except Exception as e:
    pytest.skip(f"PyAV can't encode a test video here: {e}")
  image = decoded(thumbnails.make_thumbnail(path, 32))
  assert image.size == (32, 24) and image.getpixel((10, 10))[0] > 200


def video_of_a_corner(tmp_path, matrix=(1, 0, 0, 1), aspect=None) -> str:
  """A 64x48 video, red in the top left corner of the sensor, with how to turn it and the shape of its pixels"""
  import struct
  from fractions import Fraction
  av = pytest.importorskip('av')
  import numpy as np
  path = str(tmp_path / 'a.mp4')
  pixels = np.zeros((48, 64, 3), dtype=np.uint8)
  pixels[:16, :16] = (250, 30, 30)
  pixels[16:, 16:] = 128
  try:
    with av.open(path, mode='w') as container:
      stream = container.add_stream('mpeg4', rate=1)
      stream.width, stream.height, stream.pix_fmt = 64, 48, 'yuv420p'
      if aspect:
        stream.codec_context.sample_aspect_ratio = Fraction(*aspect)
      for packet in [*stream.encode(av.VideoFrame.from_ndarray(pixels, format='rgb24')), *stream.encode()]:
        container.mux(packet)
  except Exception as e:
    pytest.skip(f"PyAV can't encode a test video here: {e}")
  # the matrix of the track's header: after its size, type, version, flags, and 40 bytes of times, id, layer, volume...
  data = bytearray((tmp_path / 'a.mp4').read_bytes())
  a, b, c, d = (value << 16 for value in matrix)
  struct.pack_into('>9i', data, data.index(b'tkhd') + 44, a, b, 0, c, d, 0, 0, 0, 1 << 30)
  (tmp_path / 'a.mp4').write_bytes(data)
  return path


@pytest.mark.parametrize('matrix, aspect, size, corner', [
  # as cameras write how to turn the picture, a and d, or b and c, in 16.16 fixed point: phones held upright, upside down...
  ((1, 0, 0, 1), None, (64, 48), (4, 4)),
  ((0, 1, -1, 0), None, (48, 64), (43, 4)),
  ((-1, 0, 0, -1), None, (64, 48), (59, 43)),
  ((0, -1, 1, 0), None, (48, 64), (4, 59)),
  # pixels that aren't square: a frame is made wider, or higher
  ((1, 0, 0, 1), (2, 1), (128, 48), (8, 4)),
  ((0, 1, -1, 0), (2, 1), (48, 128), (43, 8)),
])
def test_videos_are_shown_like_in_browsers(tmp_path, matrix, aspect, size, corner):
  """Bug: phones' videos were sideways, with their width and height swapped: annotations drawn on them were refused"""
  path = video_of_a_corner(tmp_path, matrix, aspect)
  sizes = []
  image = decoded(thumbnails.make_thumbnail(path, 256, on_size=sizes.append))
  assert (thumbnails.image_size(path), sizes, image.size) == (size, [size], size)
  r, g, b = image.getpixel(corner)
  assert r > 180 and g < 100, "the red corner isn't where it should be"


@pytest.mark.parametrize('aspect, size', [((1000, 1), (64, 48)), ((1, 1000), (64, 48)), ((10, 1), (640, 48)), ((1, 10), (64, 480))])
def test_videos_that_say_an_absurd_shape(tmp_path, monkeypatch, aspect, size):
  """Bug: a small video could say pixels 1000 times wider than high. Frames were made that wide, in gigabytes, before they were reduced"""
  from PIL import Image
  resize, made = Image.Image.resize, []
  monkeypatch.setattr(Image.Image, 'resize', lambda self, size, *args, **kwargs: made.append(tuple(size)) or resize(self, size, *args, **kwargs))
  path, sizes = video_of_a_corner(tmp_path, (0, 1, -1, 0), aspect), []
  image = decoded(thumbnails.make_thumbnail(path, 32, on_size=sizes.append))
  assert (thumbnails.image_size(path), sizes) == (size[::-1], [size[::-1]])
  assert max(image.size) == 32
  assert all(max(m) <= 64 for m in made), made


def test_videos_are_not_bigger_than_images_with_square_pixels():
  from fractions import Fraction
  stream = SimpleNamespace(codec_context=SimpleNamespace(width=16000, height=9000), sample_aspect_ratio=Fraction(2, 1))
  assert thumbnails.video_shown(stream) == (32000, 9000, 0)
  stream.sample_aspect_ratio = Fraction(9, 1)
  assert thumbnails.video_shown(stream) == (16000, 9000, 0)


def test_thumbnails_of_videos_are_made_again(monkeypatch):
  """Those made before they were turned aren't shown anymore. Images' stay"""
  assert thumbnails.version_of('a.mp4') > thumbnails.version_of('a.png') == thumbnails.version_of('a.png', 'b.jpg')
  assert thumbnails.version_of('a.png', 'b.MOV') == thumbnails.version_of('a.mp4')


def test_videos_that_start_on_black(tmp_path):
  av = pytest.importorskip('av')
  import numpy as np
  path = str(tmp_path / 'a.mp4')
  scene = np.zeros((48, 64, 3), dtype=np.uint8)
  scene[:, 32:] = 250
  try:
    with av.open(path, mode='w') as container:
      stream = container.add_stream('mpeg4', rate=5)
      stream.width, stream.height, stream.pix_fmt, stream.gop_size = 64, 48, 'yuv420p', 2
      for i in range(20):
        for packet in stream.encode(av.VideoFrame.from_ndarray(np.zeros_like(scene) if i < 2 else scene, format='rgb24')):
          container.mux(packet)
      for packet in stream.encode():
        container.mux(packet)
  except Exception as e:
    pytest.skip(f"PyAV can't encode a test video here: {e}")
  image = decoded(thumbnails.make_thumbnail(path, 64))
  assert image.getpixel((55, 20))[0] > 200 and image.getpixel((8, 20))[0] < 50


def test_extensions():
  assert thumbnails.extension('/a/b.MP4') == '.mp4'
  assert thumbnails.extension('/a.b/c') == ''


def test_only_small_thumbnails_are_cached(tmp_path, monkeypatch):
  """Without the disk cache: the grid's sizes go in the hybrid cache (Redis), the viewer's bigger ones are made each time"""
  thumbnails.disk_cache.cache_clear()
  made = []
  monkeypatch.setattr(thumbnails, 'make_thumbnail', lambda path, size, *rest, **kwargs: made.append(size) or b'jpeg')
  cached = []
  monkeypatch.setattr(thumbnails, 'cached_thumbnail', lambda path, mtime_ns, size: cached.append(size) or b'cached')
  assert thumbnails.thumbnail_of('/a.png', 1, 256) == b'cached'
  assert thumbnails.thumbnail_of('/a.png', 1, 64) == b'cached'
  assert thumbnails.thumbnail_of('/a.png', 1, 512) == b'jpeg'
  assert thumbnails.thumbnail_of('/a.png', 1, 1024) == b'jpeg'
  assert (cached, made) == ([256, 64], [512, 1024])
  assert thumbnails.is_cached(256) and not thumbnails.is_cached(512)


@pytest.fixture
def disk(tmp_path, monkeypatch):
  monkeypatch.setenv('QABOARD_THUMBNAILS_DIR', str(tmp_path / 'thumbnails'))
  thumbnails.disk_cache.cache_clear()
  yield thumbnails.disk_cache()
  thumbnails.disk_cache.cache_clear()


def test_thumbnails_are_kept_on_disk(disk, monkeypatch):
  made = []
  monkeypatch.setattr(thumbnails, 'make_thumbnail', lambda path, size, *rest, **kwargs: made.append((path, size)) or (None if path.endswith('.raw') else b'jpeg'))
  monkeypatch.setattr(thumbnails, 'site_decoders', lambda: ())
  assert disk is not None and thumbnails.is_cached(1024)
  for _ in range(3):
    assert thumbnails.thumbnail_of('/a.png', 1, 256) == b'jpeg'
    assert thumbnails.thumbnail_of('/a.png', 1, 1024) == b'jpeg'
    # no decoder reads it: remembered too
    assert thumbnails.thumbnail_of('/a.raw', 1, 256) is None
  assert made == [('/a.png', 256), ('/a.png', 1024), ('/a.raw', 256)]
  # a new version of the file, or a decoder installed since: made again
  assert thumbnails.thumbnail_of('/a.png', 2, 256) == b'jpeg'
  monkeypatch.setattr(thumbnails, 'site_decoders', lambda: (('raw', None),))
  thumbnails.thumbnail_of('/a.raw', 1, 256)
  assert made[-2:] == [('/a.png', 256), ('/a.raw', 256)]
  # no temporary files left
  assert not list(disk.root.rglob('*.tmp'))


def test_decoder_failures_are_remembered_a_few_minutes(disk, monkeypatch):
  """Not like "no decoder reads it" (a day): it's often the server's state (memory), not the file's"""
  import os, time
  monkeypatch.setattr(thumbnails, 'site_decoders', lambda: ())
  made = []
  def failing(path, size, *rest, **kwargs):
    made.append(size)
    raise thumbnails.DecodeFailed('raw', 'out of memory')
  monkeypatch.setattr(thumbnails, 'make_thumbnail', failing)
  for _ in range(2):
    with pytest.raises(thumbnails.DecodeFailed) as failed:
      thumbnails.thumbnail_of('/a.raw', 1, 256)
    assert (failed.value.decoder, failed.value.error) == ('raw', 'out of memory')
  assert made == [256]
  file = disk.key('/a.raw', 1, 256)
  old = time.time() - disk.FAILED_TTL_S - 1
  os.utime(file, (old, old))
  monkeypatch.setattr(thumbnails, 'make_thumbnail', lambda path, size, *rest, **kwargs: b'jpeg')
  assert thumbnails.thumbnail_of('/a.raw', 1, 256) == b'jpeg'
  assert disk.get(file) == (True, b'jpeg')


def test_files_no_decoder_reads_are_tried_again_a_day_later(disk, monkeypatch):
  import os, time
  monkeypatch.setattr(thumbnails, 'site_decoders', lambda: ())
  file = disk.key('/a.raw', 1, 256)
  disk.put(file, None)
  assert disk.get(file) == (True, None)
  old = time.time() - 2 * 24 * 3600
  os.utime(file, (old, old))
  assert disk.get(file) == (False, None)


def test_the_disk_cache_is_pruned_least_recently_used_first(disk, monkeypatch):
  import os, time
  monkeypatch.setattr(thumbnails, 'site_decoders', lambda: ())
  disk.max_bytes = 1000
  # a new cache's first write prunes in the background: it would remove files while we write them
  disk.last_prune = time.time()
  files = [disk.key(f'/{i}.png', 1, 256) for i in range(10)]
  for i, file in enumerate(files):
    disk.put(file, b'x' * 200)
    when = time.time() - 1000 + i
    os.utime(file, (when, when))
  # read again: the most recent
  os.utime(files[0])
  disk.prune()
  kept = [f.exists() for f in files]
  assert sum(os.path.getsize(f) for f, k in zip(files, kept) if k) <= 800
  assert kept[0] and kept[-1] and not kept[1]


def test_inputs_just_added_are_warmed(disk, tmp_path, monkeypatch):
  import os
  from PIL import Image
  monkeypatch.setattr(thumbnails, 'site_decoders', lambda: ())
  Image.new('RGB', (600, 300), (200, 20, 20)).save(tmp_path / 'red.png')
  path = str(tmp_path / 'red.png')
  assert thumbnails.warm([path, str(tmp_path / 'missing.png')]) == 2
  thumbnails._warming["executor"].shutdown(wait=True)
  thumbnails._warming["executor"] = None
  assert thumbnails._warming["queued"] == 0
  assert disk.get(disk.key(path, os.stat(path).st_mtime_ns, 256))[0]
  # then served without a decode
  monkeypatch.setattr(thumbnails, 'make_thumbnail', lambda *args: pytest.fail("decoded again"))
  assert thumbnails.thumbnail_of(path, os.stat(path).st_mtime_ns, 256)[:2] == b'\xff\xd8'


def test_no_disk_cache_without_a_writable_folder(tmp_path, monkeypatch):
  (tmp_path / 'file').write_text('')
  monkeypatch.setenv('QABOARD_THUMBNAILS_DIR', str(tmp_path / 'file' / 'thumbnails'))
  thumbnails.disk_cache.cache_clear()
  assert thumbnails.disk_cache() is None
  monkeypatch.setenv('QABOARD_THUMBNAILS_DIR', 'off')
  thumbnails.disk_cache.cache_clear()
  assert thumbnails.disk_cache() is None


def test_concurrent_decodes_are_capped(tmp_path, monkeypatch):
  import threading
  from PIL import Image
  from backend import decode_slots
  Image.new('RGB', (10, 10)).save(tmp_path / 'a.png')
  monkeypatch.setattr(decode_slots, 'slots_dir', lambda: tmp_path)
  monkeypatch.setattr(decode_slots, 'SLOTS', {'thumbnail': 2})
  started, release = threading.Barrier(3), threading.Event()
  def slow(path, size, *rest, **kwargs):
    started.wait()
    release.wait(5)
    return None
  monkeypatch.setattr(thumbnails, 'decode_thumbnail', slow)
  threads = [threading.Thread(target=thumbnails.make_thumbnail, args=(str(tmp_path / 'a.png'), 64)) for _ in range(2)]
  for thread in threads:
    thread.start()
  started.wait(5)
  # both slots are taken: the third gives up
  with pytest.raises(thumbnails.Busy):
    thumbnails.make_thumbnail(str(tmp_path / 'a.png'), 64, wait_s=0.05)
  release.set()
  for thread in threads:
    thread.join(5)
  # the slots are free again
  monkeypatch.setattr(thumbnails, 'decode_thumbnail', lambda path, size, *rest, **kwargs: b'ok')
  assert thumbnails.make_thumbnail(str(tmp_path / 'a.png'), 64, wait_s=0.05) == b'ok'


def test_the_cap_is_shared_by_processes(tmp_path, monkeypatch):
  """QABOARD_THUMBNAIL_DECODES is the server's limit, not each uWSGI process's"""
  import subprocess
  import sys
  from PIL import Image
  from backend import decode_slots
  Image.new('RGB', (10, 10)).save(tmp_path / 'a.png')
  monkeypatch.setattr(decode_slots, 'slots_dir', lambda: tmp_path)
  monkeypatch.setattr(decode_slots, 'SLOTS', {'thumbnail': 1})
  # another process makes a thumbnail
  other = subprocess.Popen(
    [sys.executable, '-c', "import fcntl, sys; f = open(sys.argv[1], 'a'); fcntl.flock(f, fcntl.LOCK_EX); print('held', flush=True); sys.stdin.read()",
     str(tmp_path / 'thumbnail-0.lock')], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
  try:
    assert other.stdout.readline().strip() == b'held'
    with pytest.raises(thumbnails.Busy):
      thumbnails.make_thumbnail(str(tmp_path / 'a.png'), 64, wait_s=0.05)
  finally:
    other.communicate(b'')
  assert decoded(thumbnails.make_thumbnail(str(tmp_path / 'a.png'), 64, wait_s=0.05)).size == (10, 10)


def mosaic(height, width, colors, pattern='GRBG', block=1, black=0):
  """A raw image of a scene: colors[y, x] = (r, g, b) per CFA period"""
  import numpy as np
  period = 2 * block
  raw = np.zeros((height, width), dtype=np.uint16)
  for index, color in enumerate(pattern):
    i, j = divmod(index, 2)
    channel = 'RGB'.index(color)
    for di in range(block):
      for dj in range(block):
        raw[i * block + di::period, j * block + dj::period] = black + colors[:, :, channel]
  return raw


def test_raw_bayer_values_keep_their_colors():
  import numpy as np
  # a red object on the left, a gray wall on the right as a green-heavy sensor sees it: 12 bits, black level 64
  colors = np.zeros((200, 300, 3), dtype=np.uint16)
  colors[:, :150] = (3000, 1000, 300)
  colors[:, 150:] = (1000, 2000, 1000)
  raw = mosaic(400, 600, colors, black=64)
  raw[5, 5] = 4095  # a hot pixel
  image = thumbnails.from_pixels(raw, {"pattern": "GRBG", "pedestal": 64}, 64)
  assert image.mode == 'RGB' and image.size == (150, 100)
  r, g, b = image.getpixel((30, 50))
  assert r > 200 and r > g + 50 and r > b + 50
  # white-balanced: the wall isn't green anymore
  r_wall, g_wall, b_wall = image.getpixel((120, 50))
  assert g_wall < 1.5 * max(r_wall, b_wall)
  # no mosaic: neighbours are alike
  assert max(abs(x - y) for x, y in zip(image.getpixel((31, 50)), (r, g, b))) < 3


def test_raw_tetra_and_unknown_cfa():
  import numpy as np
  # Tetra (Quad Bayer): each color on 2x2 pixels, a 4x4 period
  colors = np.zeros((16, 16, 3), dtype=np.uint16)
  colors[:, :8] = (4000, 1000, 100)
  colors[:, 8:] = (1000, 1000, 1000)
  raw = mosaic(64, 64, colors, block=2)
  image = thumbnails.from_pixels(raw, {"bayer_pattern": "GRBG", "cfa_block": 2}, 256)
  assert image.size == (16, 16)
  r, g, b = image.getpixel((3, 3))
  assert r > g > b
  # read as Bayer, the colors would be mixed up
  r, g, b = thumbnails.from_pixels(raw, {"bayer_pattern": "GRBG"}, 256).getpixel((3, 3))
  assert not r > g > b
  # without CFA: gray, without the mosaic
  raw = mosaic(64, 64, np.full((32, 32, 3), (1000, 2000, 500), dtype=np.uint16))
  image = thumbnails.from_pixels(raw, None, 256)
  assert image.mode == 'L' and image.size == (32, 32) and len(np.unique(np.asarray(image))) == 1
  # mono sensors aren't averaged
  assert thumbnails.from_pixels(raw, {"isBW": True}, 256).size == (64, 64)


def test_from_pixels_of_big_and_other_images():
  import numpy as np
  # subsampled before anything is computed
  image = thumbnails.from_pixels(np.zeros((4000, 6000), dtype=np.uint16), {}, 256)
  assert max(image.size) <= 1024
  # 8-bit values as they are
  rgb = np.zeros((10, 20, 3), dtype=np.uint8)
  rgb[..., 2] = 250
  assert thumbnails.from_pixels(rgb).getpixel((1, 1)) == (0, 0, 250)
  assert thumbnails.from_pixels(np.full((10, 20), 7, dtype=np.uint8)).getpixel((1, 1)) == 7
  # 16-bit color: stretched
  wide = np.zeros((10, 20, 3), dtype=np.uint16)
  wide[:, 10:] = 500
  assert thumbnails.from_pixels(wide).getpixel((15, 5))[0] > 240
  # NaNs, flat and empty images
  floats = np.full((20, 20), np.nan, dtype=np.float32)
  assert thumbnails.from_pixels(floats).size == (10, 10)
  assert thumbnails.from_pixels(np.zeros((0, 4), dtype=np.uint16)) is None
  assert thumbnails.from_pixels(np.zeros((4, 4, 2), dtype=np.uint16)) is None
  assert thumbnails.from_pixels(np.zeros((1, 9), dtype=np.uint16)) is None


def test_a_site_decoder_with_from_pixels(tmp_path, monkeypatch):
  import numpy as np
  raw = np.full((300, 300), 2000, dtype=np.uint16)
  (tmp_path / 'a.raw').write_bytes(raw.tobytes())
  def decoder(path, size):
    if not path.endswith('.raw'):
      return None
    return thumbnails.from_pixels(np.fromfile(path, dtype=np.uint16).reshape(300, 300), {}, size)
  monkeypatch.setattr(thumbnails, 'site_decoders', lambda: (('raw', decoder),))
  image = decoded(thumbnails.make_thumbnail(str(tmp_path / 'a.raw'), 64))
  assert image.format == 'JPEG' and image.size == (64, 64)
