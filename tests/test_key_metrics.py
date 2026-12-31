"""The metrics shown first: the same cases as the web app's (webapp/src/metrics/__tests__/keyMetrics.test.js)"""
import json
import unittest
from pathlib import Path

from qaboard.key_metrics import chosen_metrics, key_metrics, with_owners_definitions, with_key_metrics

CASES = json.loads((Path(__file__).parent / 'fixtures/key-metrics.json').read_text())['cases']


class TestKeyMetrics(unittest.TestCase):
  def test_cases_shared_with_the_web_app(self):
    for case in CASES:
      with self.subTest(case['name']):
        self.assertEqual(key_metrics(with_key_metrics(case['metrics'], case.get('settings')), case['used']), case['expected'])

  def test_a_default_metric_alone_isnt_a_choice_of_metrics(self):
    self.assertEqual(chosen_metrics({'default_metric': 'psnr'}), [])
    self.assertEqual(chosen_metrics({'default_metric': 'psnr', 'summary_metrics': ['ssim', 'psnr']}), ['psnr', 'ssim'])
    self.assertEqual(chosen_metrics(None), [])

  def test_the_owners_choice_replaces_all_the_lists(self):
    metrics = {'default_metric': 'a', 'summary_metrics': ['a'], 'dashboard_metrics': ['a'], 'dashboard_evolution_metrics': ['a'], 'dashboard_breakdown_by_tag': True}
    self.assertEqual(with_key_metrics(metrics, {'key': ['b', 'a']}), {
      'default_metric': 'b', 'main_metrics': ['b', 'a'], 'summary_metrics': ['b', 'a'], 'dashboard_breakdown_by_tag': True, 'available_metrics': {},
    })
    self.assertEqual(with_key_metrics(metrics, None), {**metrics, 'available_metrics': {}})
    self.assertEqual(metrics['default_metric'], 'a')

  def test_the_owners_direction_wins(self):
    declared = {'psnr': {'label': 'PSNR', 'smaller_is_better': True}}
    owners = {'definitions': {'psnr': {'smaller_is_better': False}, 'new': {'smaller_is_better': None}, 'bad': 3}}
    self.assertEqual(with_owners_definitions(declared, owners), {'psnr': {'label': 'PSNR', 'smaller_is_better': False}, 'new': {'smaller_is_better': None}})
    self.assertEqual(declared['psnr']['smaller_is_better'], True)
    # a tolerance doesn't say which way is better
    self.assertEqual(with_owners_definitions({**declared, 'loss': {}}, {'definitions': {name: {'tolerance': '1%'} for name in ('psnr', 'loss', 'new')}}), {
      'psnr': {'label': 'PSNR', 'smaller_is_better': True, 'tolerance': '1%'}, 'loss': {'tolerance': '1%'}, 'new': {'smaller_is_better': None, 'tolerance': '1%'},
    })
    self.assertEqual(with_owners_definitions(None, None), {})
