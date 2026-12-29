"""The site's image readers and formats (qaboard/images.py). How they're used: backend/tests/test_image.py, test_thumbnails.py"""
import json
import unittest
from unittest import mock

from qaboard import images


class TestSiteExtensions(unittest.TestCase):
  def extensions(self, servers, readers=()):
    images.site_extensions.cache_clear()
    self.addCleanup(images.site_extensions.cache_clear)
    with mock.patch.dict('os.environ', {'QABOARD_IMAGE_SERVERS': servers}), mock.patch.object(images, 'site_readers', return_value=readers):
      return images.site_extensions()

  def test_those_of_the_readers_and_of_the_image_servers(self):
    reader = images.Reader('raws', frozenset({'.hex'}), lambda path: None)
    servers = json.dumps({'default': '/iiif/2/', 'raw, .DNG,': '/iiif/raw/'})
    self.assertEqual(self.extensions(servers, (reader,)), {'.hex', '.raw', '.dng'})
    self.assertEqual(self.extensions('{"default": "/iiif/2/"}'), set())

  def test_a_wrong_setting_is_ignored(self):
    for wrong in ('', 'not json', '[]', 'null'):
      self.assertEqual(self.extensions(wrong), set(), wrong)


class TestThumbnailsOfReaders(unittest.TestCase):
  def test_they_say_the_size_of_the_values(self):
    """The picture is small. The server records the full size as the input's: annotations are in its pixels"""
    import numpy as np
    from qaboard import thumbnails
    reader = images.Reader('raws', frozenset({'.hex'}), lambda path: (np.full((400, 600), 100, dtype=np.uint16), {"isBW": True}))
    self.addCleanup(thumbnails.site_decoders.cache_clear)
    thumbnails.site_decoders.cache_clear()
    with mock.patch.object(thumbnails, 'site_readers', return_value=(reader,)), mock.patch.object(thumbnails, 'site_entry_points', return_value=()):
      [(name, decoder)] = thumbnails.site_decoders()
    image = decoder('/data/a.hex', 64)
    self.assertEqual((name, image.info['qaboard_size']), ('raws', (600, 400)))
    self.assertLess(image.size[0], 600)
    self.assertIsNone(decoder('/data/a.png', 64))
