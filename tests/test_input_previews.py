"""
Previews of inputs that runs send to servers that don't read the inputs' files (qaboard/input_previews.py,
reporting.RunReporter.send_input_preview). The server is the fake one of test_active_run.py, which answers like
backend/api/inputs.py put_input_preview.
"""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from qaboard import input_previews
from qaboard.reporting import RunReporter

from .test_active_run import FakeServer

JPEG = b'\xff\xd8\xff\xe0 a small image'


class TestEnabled(unittest.TestCase):
  def test_on_unless_the_project_or_the_environment_say_no(self):
    with mock.patch.dict('os.environ', {}, clear=False) as environ:
      environ.pop('QA_INPUT_PREVIEWS', None)
      self.assertTrue(input_previews.enabled(None))
      self.assertTrue(input_previews.enabled({"inputs": {"database": "/data"}}))
      self.assertTrue(input_previews.enabled({"inputs": None}))
      self.assertFalse(input_previews.enabled({"inputs": {"previews": False}}))
      for value in ('0', 'false', 'off', 'No'):
        environ['QA_INPUT_PREVIEWS'] = value
        self.assertFalse(input_previews.enabled({}))
      environ['QA_INPUT_PREVIEWS'] = '1'
      self.assertTrue(input_previews.enabled({}))


class TestMake(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.addCleanup(self.tmp.cleanup)
    self.folder = Path(self.tmp.name)

  def test_what_is_not_an_image_has_no_preview(self):
    (self.folder / 'notes.txt').write_text('not an image')
    self.assertIsNone(input_previews.make(self.folder / 'notes.txt'))
    self.assertIsNone(input_previews.make(self.folder / 'missing.png'))
    self.assertIsNone(input_previews.make(self.folder))

  def test_a_folder_is_shown_by_a_picture_of_it(self):
    """Folder inputs (use_parent_folder): the rule is input_folders.py's, tested in test_input_folders.py"""
    from PIL import Image
    folder = self.folder / 'drive'
    (folder / 'rgb').mkdir(parents=True)
    (folder / 'labels.json').write_text('{}')
    for i in range(1, 13):
      Image.new('RGB', (40, 20), (20 * i, 0, 0)).save(folder / 'rgb' / f'{i}.png')
    data, about = input_previews.make(folder)
    self.assertEqual(about, {"kind": "sequence", "count": 12, "truncated": False, "each": 0, "format": ".png"})
    with Image.open(io.BytesIO(data)) as preview:
      self.assertEqual(preview.size, (40, 20))
    # somebody chose
    Image.new('RGB', (30, 30), (0, 255, 0)).save(folder / 'cover.jpg')
    with Image.open(io.BytesIO(input_previews.make(folder)[0])) as preview:
      self.assertEqual(preview.size, (30, 30))
    self.assertIsNone(input_previews.make(self.folder / 'missing'))
    (self.folder / 'empty').mkdir()
    self.assertIsNone(input_previews.make(self.folder / 'empty'))

  def test_the_sites_decoders_read_what_pillow_does_not(self):
    """The decoders of the "qaboard.thumbnails" entry points, the ones the server uses: tried first, in turn"""
    import numpy as np
    from PIL import Image
    from qaboard import thumbnails
    raw = self.folder / 'frame.raw'
    np.full((400, 600), 3000, dtype=np.uint16).tofile(raw)
    Image.new('RGB', (8, 8), (0, 255, 0)).save(self.folder / 'a.png')
    calls = []
    def broken(path, size):
      calls.append(('broken', path, size))
      raise RuntimeError('a bug in a decoder')
    def raw_decoder(path, size):
      calls.append(('raw', path, size))
      if not path.endswith('.raw'):
        return None
      return thumbnails.from_pixels(np.fromfile(path, dtype=np.uint16).reshape(400, 600), {"isBW": True}, size)
    with mock.patch.object(thumbnails, 'site_decoders', return_value=(('broken', broken), ('raw', raw_decoder))):
      with Image.open(io.BytesIO(input_previews.make(raw)[0])) as preview:
        self.assertEqual((preview.format, preview.mode, preview.size), ('JPEG', 'RGB', (600, 400)))
      self.assertEqual(calls, [('broken', str(raw), 1024), ('raw', str(raw), 1024)])
      # what they don't read is left to Pillow
      with Image.open(io.BytesIO(input_previews.make(self.folder / 'a.png')[0])) as preview:
        self.assertEqual(preview.size, (8, 8))
    self.assertIsNone(input_previews.make(raw))

  def test_decoders_say_the_full_size(self):
    """from_pixels' images are small, and say the values' size: the server records it as the input's (annotations are in it)"""
    import numpy as np
    from qaboard import thumbnails
    raw = thumbnails.from_pixels(np.full((400, 600), 100, dtype=np.uint16), {"isBW": True}, 64)
    self.assertEqual(raw.info['qaboard_size'], (600, 400))
    self.assertLess(raw.size[0], 600)
    self.assertEqual(thumbnails.from_pixels(np.zeros((30, 40, 3), dtype=np.uint8)).info['qaboard_size'], (40, 30))

  def test_images_are_small_jpegs(self):
    from PIL import Image
    Image.new('RGBA', (3000, 1000), (255, 0, 0, 128)).save(self.folder / 'wide.png')
    Image.new('I;16', (64, 32), 40000).save(self.folder / 'deep.tiff')
    for name, size in (('wide.png', (1024, 341)), ('deep.tiff', (64, 32))):
      data, about = input_previews.make(self.folder / name)
      self.assertIsNone(about)
      with Image.open(io.BytesIO(data)) as preview:
        self.assertEqual((preview.format, preview.mode, preview.size), ('JPEG', 'RGB', size))

  def test_big_files_are_not_opened(self):
    from PIL import Image
    Image.new('RGB', (8, 8)).save(self.folder / 'a.png')
    with mock.patch.object(input_previews, 'MAX_FILE_BYTES', 10):
      self.assertIsNone(input_previews.make(self.folder / 'a.png'))
    with mock.patch.object(input_previews, 'MAX_PIXELS', 10):
      self.assertIsNone(input_previews.make(self.folder / 'a.png'))


class TestSending(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.addCleanup(self.tmp.cleanup)
    self.input = Path(self.tmp.name) / 'a.png'
    self.input.write_bytes(b'pixels')
    self.server = FakeServer(input_preview=7)
    self.addCleanup(self.server.close)
    patch = mock.patch.object(input_previews, 'make', side_effect=lambda path: (JPEG, None))
    self.make = patch.start()
    self.addCleanup(patch.stop)

  def reporter(self):
    reporter = RunReporter(self.server.url, self.tmp.name, token='token')
    self.addCleanup(reporter.close)
    return reporter

  def previews_sent(self):
    return [(url, content, headers.get('Authorization')) for method, url, content, headers in self.server.requests if method == 'PUT' and '/preview' in url]

  def test_sent_when_the_server_asks(self):
    reporter = self.reporter()
    reporter.start(42)
    reporter.send_input_preview({"id": 42, "input_preview": {"input_id": 7}}, 'group/repo', self.input)
    # asked twice (e.g. the run's start was sent again): sent once
    reporter.send_input_preview({"id": 42, "input_preview": {"input_id": 7}}, 'group/repo', self.input)
    reporter.finish()
    self.assertEqual(self.server.previews, {('group/repo', 7): JPEG})
    self.assertEqual(self.previews_sent(), [('/api/v1/inputs/7/preview?project=group%2Frepo', JPEG, 'Bearer token')])
    self.make.assert_called_once_with(self.input)

  def test_says_what_the_folder_is(self):
    """The server doesn't see it: the tile's "240 frames" comes from the run"""
    about = {"kind": "sequence", "count": 240, "truncated": False, "each": 0, "format": ".png"}
    self.make.side_effect = lambda path: (JPEG, about)
    self.assertTrue(input_previews.send(self.server.url, 'group/repo', 7, self.input, token='token'))
    headers = {name.lower(): value for name, value in self.server.requests[-1][3].items()}
    self.assertEqual(json.loads(headers['x-qaboard-folder']), about)

  def test_servers_that_hide_integer_ids(self):
    """The input is named by its public id (backend/integer_ids.py)"""
    self.server.close()
    self.server = FakeServer(input_preview='inputpublicidqqq', hide_integer_ids=True)
    reporter = self.reporter()
    reporter.start('runpublicidqqqqq')
    reporter.send_input_preview({"id": 'runpublicidqqqqq', "input_preview": {"input_id": 'inputpublicidqqq'}}, 'group/repo', self.input)
    reporter.finish()
    self.assertEqual(self.server.previews, {('group/repo', 'inputpublicidqqq'): JPEG})

  def test_not_sent_when_the_server_does_not_ask(self):
    reporter = self.reporter()
    reporter.start(42)
    for answer in ({"id": 42}, None, {"input_preview": True}, {"input_preview": {"input_id": "7"}}):
      reporter.send_input_preview(answer, 'group/repo', self.input)
    reporter.send_input_preview({"input_preview": {"input_id": 7}}, 'group/repo', None)
    reporter.finish()
    self.assertEqual(self.previews_sent(), [])
    self.make.assert_not_called()

  def test_no_preview_or_a_refusal_never_fail_the_run(self):
    self.make.side_effect = lambda path: None
    self.assertFalse(input_previews.send(self.server.url, 'group/repo', 7, self.input, token='token'))
    self.assertEqual(self.previews_sent(), [])
    # not an image for the server, an input it doesn't know, a server that is away
    self.make.side_effect = lambda path: (b'not a jpeg', None)
    self.assertFalse(input_previews.send(self.server.url, 'group/repo', 7, self.input, token='token'))
    self.make.side_effect = lambda path: (JPEG, None)
    self.assertFalse(input_previews.send(self.server.url, 'group/repo', 8, self.input, token='token'))
    self.assertFalse(input_previews.send('http://127.0.0.1:9', 'group/repo', 7, self.input, token='token'))
    self.make.side_effect = RuntimeError('a decoder crashed')
    self.assertFalse(input_previews.send(self.server.url, 'group/repo', 7, self.input, token='token'))
    self.assertEqual(self.server.previews, {})
    # the server has one already: nothing to do
    self.make.side_effect = lambda path: (JPEG, None)
    self.assertTrue(input_previews.send(self.server.url, 'group/repo', 7, self.input, token='token'))
    self.assertFalse(input_previews.send(self.server.url, 'group/repo', 7, self.input, token='token'))
