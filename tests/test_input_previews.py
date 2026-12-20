"""
Previews of inputs that runs send to servers that don't read the inputs' files (qaboard/input_previews.py,
reporting.RunReporter.send_input_preview). The server is the fake one of test_active_run.py, which answers like
backend/api/inputs.py put_input_preview.
"""
import io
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

  def test_a_folder_is_shown_by_its_first_image(self):
    """Folder inputs (use_parent_folder): a slice of a test set, a sequence"""
    from PIL import Image
    folder = self.folder / 'slices' / 'indoor'
    (folder / 'images').mkdir(parents=True)
    (folder / 'labels.json').write_text('{}')
    Image.new('RGB', (40, 20), (0, 0, 255)).save(folder / 'images' / '2.png')
    Image.new('RGB', (40, 20), (255, 0, 0)).save(folder / 'images' / '10.png')
    self.assertEqual(input_previews.folder_image(folder), folder / 'images' / '10.png')
    # right in the folder first
    Image.new('RGB', (30, 30), (0, 255, 0)).save(folder / 'cover.jpg')
    self.assertEqual(input_previews.folder_image(folder), folder / 'cover.jpg')
    with Image.open(io.BytesIO(input_previews.make(folder))) as preview:
      self.assertEqual(preview.size, (30, 30))
    self.assertIsNone(input_previews.folder_image(self.folder / 'missing'))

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
      with Image.open(io.BytesIO(input_previews.make(raw))) as preview:
        self.assertEqual((preview.format, preview.mode, preview.size), ('JPEG', 'RGB', (600, 400)))
      self.assertEqual(calls, [('broken', str(raw), 1024), ('raw', str(raw), 1024)])
      # what they don't read is left to Pillow
      with Image.open(io.BytesIO(input_previews.make(self.folder / 'a.png'))) as preview:
        self.assertEqual(preview.size, (8, 8))
    self.assertIsNone(input_previews.make(raw))

  def test_images_are_small_jpegs(self):
    from PIL import Image
    Image.new('RGBA', (3000, 1000), (255, 0, 0, 128)).save(self.folder / 'wide.png')
    Image.new('I;16', (64, 32), 40000).save(self.folder / 'deep.tiff')
    for name, size in (('wide.png', (1024, 341)), ('deep.tiff', (64, 32))):
      data = input_previews.make(self.folder / name)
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
    patch = mock.patch.object(input_previews, 'make', side_effect=lambda path: JPEG)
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
    self.make.side_effect = lambda path: b'not a jpeg'
    self.assertFalse(input_previews.send(self.server.url, 'group/repo', 7, self.input, token='token'))
    self.make.side_effect = lambda path: JPEG
    self.assertFalse(input_previews.send(self.server.url, 'group/repo', 8, self.input, token='token'))
    self.assertFalse(input_previews.send('http://127.0.0.1:9', 'group/repo', 7, self.input, token='token'))
    self.make.side_effect = RuntimeError('a decoder crashed')
    self.assertFalse(input_previews.send(self.server.url, 'group/repo', 7, self.input, token='token'))
    self.assertEqual(self.server.previews, {})
    # the server has one already: nothing to do
    self.make.side_effect = lambda path: JPEG
    self.assertTrue(input_previews.send(self.server.url, 'group/repo', 7, self.input, token='token'))
    self.assertFalse(input_previews.send(self.server.url, 'group/repo', 7, self.input, token='token'))
