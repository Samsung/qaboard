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
