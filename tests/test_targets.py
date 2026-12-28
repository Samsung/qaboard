"""Whether runs miss their targets: the rules `qa` and the server share (qaboard/targets.py)"""
import json
import unittest

from click.testing import CliRunner

from qaboard.targets import MAX_REASON_LENGTH, MAX_REASONS, as_reasons, count_text, describe, missed_targets, split_reasons


class TestReasons(unittest.TestCase):
  def test_counts(self):
    self.assertEqual([count_text(n) for n in (0, 1, 3)], ['0 miss their targets', '1 misses its targets', '3 miss their targets'])

  def test_texts(self):
    self.assertEqual(as_reasons('no face found'), ['no face found'])
    self.assertEqual(as_reasons([' no  face\nfound', 'blurry', 'blurry', '']), ['no face found', 'blurry'])
    self.assertEqual(as_reasons(''), [])
    self.assertEqual(as_reasons([]), [])

  def test_other_values_are_not_reasons(self):
    for value in (None, 3, 0.5, True, False, {'reason': 'x'}, ['x', 3]):
      self.assertIsNone(as_reasons(value), value)

  def test_limits(self):
    self.assertEqual(len(as_reasons('x' * 5000)[0]), MAX_REASON_LENGTH)
    self.assertEqual(len(as_reasons([str(i) for i in range(500)])), MAX_REASONS)

  def test_a_metric_named_missed_stays_a_metric(self):
    self.assertEqual(split_reasons({'missed': 3, 'a': 1}), ({'missed': 3, 'a': 1}, []))
    self.assertEqual(split_reasons({'missed': 'dark', 'a': 1}), ({'a': 1}, ['dark']))
    self.assertEqual(split_reasons({'missed': '', 'a': 1}), ({'a': 1}, []))


class TestTargets(unittest.TestCase):
  def missed(self, value, **definition):
    return [m['metric'] for m in missed_targets({'m': value}, {'m': {'target': 30, 'target_passfail': True, **definition}})]

  def test_direction(self):
    self.assertEqual(self.missed(28, smaller_is_better=False), ['m'])
    self.assertEqual(self.missed(31, smaller_is_better=False), [])
    self.assertEqual(self.missed(31, smaller_is_better=True), ['m'])
    self.assertEqual(self.missed(28, smaller_is_better=True), [])
    # as everywhere in metrics files
    self.assertEqual(self.missed(31), ['m'])
    self.assertEqual(self.missed(31, smaller_is_better=None), [])

  def test_reaching_the_target_is_enough(self):
    self.assertEqual(self.missed(30, smaller_is_better=False), [])
    self.assertEqual(self.missed(30, smaller_is_better=True), [])

  def test_a_goal_is_not_a_verdict(self):
    self.assertEqual(self.missed(31, target_passfail=False), [])
    self.assertEqual(missed_targets({'m': 31}, {'m': {'target': 30}}), [])

  def test_what_cannot_be_compared(self):
    for value in (None, 'high', float('nan'), True):
      self.assertEqual(self.missed(value), [], value)
    self.assertEqual(self.missed(31, target=None), [])
    self.assertEqual(missed_targets({}, {'m': {'target': 30, 'target_passfail': True}}), [])
    self.assertEqual(missed_targets({'m': 31}, {'m': 'not a definition'}), [])
    self.assertEqual(missed_targets({'m': 31}, None), [])

  def test_in_words(self):
    definitions = {
      'psnr': {'label': 'PSNR', 'suffix': ' dB', 'smaller_is_better': False, 'target': 30, 'target_passfail': True},
      'rate': {'scale': 100, 'suffix': '%', 'target': 0.05, 'target_passfail': True},
    }
    missed = missed_targets({'psnr': 28.123456, 'rate': 0.0712}, definitions)
    self.assertEqual(describe([{'metric': 'failed', 'value': 3, 'target': 0, 'smaller_is_better': True}]), 'failed 3 (target 0)')
    self.assertEqual(describe([{'reason': 'too dark'}, *missed], definitions), 'too dark, PSNR 28.12 dB (target ≥ 30 dB), rate 7.12% (target ≤ 5%)')


class TestSummary(unittest.TestCase):
  """What `qa run` prints at the end: the metrics on stdout, the verdict on stderr"""
  def summary(self, metrics, definitions=None):
    import click
    from qaboard.qa import print_metrics
    command = click.Command('summary', callback=lambda: print_metrics(metrics, definitions))
    return CliRunner().invoke(command, catch_exceptions=False)

  def test_misses(self):
    result = self.summary({'is_failed': False, 'psnr': 28, 'missed': 'no face found'}, {'psnr': {'smaller_is_better': False, 'target': 30, 'target_passfail': True}})
    self.assertEqual(result.exit_code, 0)
    self.assertIn('The run misses its targets: no face found, psnr 28 (target ≥ 30)', result.stderr)
    self.assertEqual(json.loads(result.stdout.splitlines()[-1])['psnr'], 28)

  def test_failed_runs_are_only_failed(self):
    result = self.summary({'is_failed': True, 'missed': 'no face found'})
    self.assertIn('failed', result.stderr)
    self.assertNotIn('misses', result.stderr)

  def test_without_a_reason(self):
    result = self.summary({'is_failed': False, 'missed': True})
    self.assertIn("can't be true", result.stderr)
    self.assertNotIn('misses its targets:', result.stderr)
    # a metric that happens to have the name
    self.assertNotIn('missed', self.summary({'is_failed': False, 'missed': 3}).stderr)
