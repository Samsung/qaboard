"""
Which changes are within a metric's tolerance, like in the web app (webapp/src/utils/__tests__/tolerance.test.js)
"""
import json
import unittest
from pathlib import Path

from qaboard.tolerance import clean_tolerance, within_tolerance

FIXTURE = json.loads((Path(__file__).parent / 'fixtures' / 'tolerance.json').read_text(encoding='utf-8'))


class TestTolerance(unittest.TestCase):
  def test_clean(self):
    for value, expected in FIXTURE['cleaned']:
      with self.subTest(value=value):
        self.assertEqual(clean_tolerance(value), expected)

  def test_changes(self):
    for case in FIXTURE['changes']:
      with self.subTest(case['what']):
        self.assertEqual(within_tolerance(case['new'], case['ref'], case), case['within'])
    self.assertFalse(within_tolerance(1, 1, None))
