"""Directions guessed from metrics' names, the same as the web app's (webapp/src/metrics/__tests__/metricDirections.test.js)"""
import json
import unittest
from pathlib import Path

from qaboard.key_metrics import with_owners_definitions
from qaboard.metric_directions import guessed_direction


class TestGuessedDirection(unittest.TestCase):
  def test_names(self):
    names = json.loads((Path(__file__).parent / 'fixtures' / 'metric-directions.json').read_text(encoding='utf-8'))
    for kind, expected in (('lower', True), ('higher', False), ('unknown', None)):
      self.assertEqual([n for n in names[kind] if guessed_direction(n) is not expected], [], kind)

  def test_what_owners_say_wins(self):
    def rmse(definition):
      return with_owners_definitions({}, {'definitions': {'rmse': definition}})['rmse']
    self.assertEqual(rmse({'smaller_is_better': None}), {'smaller_is_better': None})
    self.assertEqual(rmse({'smaller_is_better': False}), {'smaller_is_better': False})
    self.assertEqual(rmse({'tolerance': '2%'}), {'smaller_is_better': True, 'direction_guessed': True, 'tolerance': '2%'})


if __name__ == '__main__':
  unittest.main()
