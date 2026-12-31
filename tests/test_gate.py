"""
Tests for `qa gate` (qaboard/gate/command.py).

The numbers the gate checks come from GET /api/v1/commit/<sha>/compare. Here they are those of the fixture shared with
the backend's and the web app's tests (tests/fixtures/metrics-compare.json): the gate decides on the numbers the
Summary and Metrics diff views show. The server is faked: by mocks, or by a local HTTP server for the CLI itself.
"""
import os
import re
import sys
import json
import tempfile
import threading
import subprocess
import unittest
from pathlib import Path
from unittest import mock
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs


FIXTURE = json.loads((Path(__file__).resolve().parent / 'fixtures' / 'metrics-compare.json').read_text())
SHA = 'c0ffee0000000000000000000000000000000001'
REF_SHA = 'c0ffee0000000000000000000000000000000002'

# qaboard.config reads qaboard.yaml from the working directory when it's first imported, and test_cli.py needs it
# to happen in the sample project: we import qaboard lazily, in the tests.
def gate_module():
  from qaboard.gate import command as gate
  return gate


def fixture_comparison(status='complete', count_failed=True):
  """
  What GET /api/v1/commit/<sha>/compare returns for the fixture (see backend/backend/compare.py). By default as servers did
  before they left failed runs out, and as they do when the project counts them.
  """
  expected = FIXTURE['expected']
  metrics = {}
  for key, numbers in expected['summary_with_failed' if count_failed else 'summary'].items():
    definition = FIXTURE['available_metrics'][key]
    metrics[key] = {
      'label': definition['label'], 'short_label': definition['label'], 'suffix': definition['suffix'], 'scale': 1.0,
      'smaller_is_better': definition['smaller_is_better'], 'target': definition.get('target'), 'declared': True,
      **numbers,
    }
  tests = []
  for id, diff in expected['diff'].items():
    output = FIXTURE['new']['outputs'][id]
    ref = FIXTURE['ref']['outputs'].get(str(diff['reference_id']), {})
    tests.append({
      'id': int(id), 'reference_id': diff['reference_id'], 'reference_mismatch': diff['reference_mismatch'],
      'test_input_path': output['test_input_path'], 'test_input_database': output['test_input_database'],
      'label': output['test_input_metadata'].get('label'), 'platform': output['platform'],
      'configurations': output['configurations'], 'extra_parameters': output['extra_parameters'],
      'is_failed': output['is_failed'], 'bit_accurate': None,
      'metrics': {k: {'new': output['metrics'][k], 'ref': ref['metrics'][k], **cell} for k, cell in diff['metrics'].items()},
    })
  return {
    'project': 'kitefin/camera-isp', 'status': status, 'messages': [] if status == 'complete' else ['Some runs are still running: the numbers may change.'],
    'commit': {'id': SHA, 'branch': 'feature', 'batch': 'default', 'runs': {'total': 8, 'valid': 6, 'failed': 1, 'pending': 0, 'running': 0}},
    'reference': {'requested': 'main', 'type': 'branch', 'milestone': None, 'id': REF_SHA, 'branch': 'main', 'batch': 'default',
                  'runs': {'total': 9, 'valid': 8, 'failed': 0, 'pending': 0, 'running': 0}},
    'metrics': metrics, 'tests': tests, 'bit_accuracy': None, **({} if count_failed else {'count_failed_runs': False}),
  }


def with_values(comparison, metric, factor):
  """The runs' values are their reference run's times `factor`"""
  for test in comparison['tests']:
    if cell := test['metrics'].get(metric):
      cell['new'] = cell['ref'] * factor
  return comparison


def evaluate(rules, comparison=None, local_metrics=None, **gate):
  g = gate_module()
  config = g.parse_config({'gate': {'rules': rules, 'max_failed_runs': None, **gate}})
  return g.evaluate_batch(comparison or fixture_comparison(), config, local_metrics or {})


def with_missed():
  """A server that says which runs miss their targets: 2 of the new ones, and the failed run gave a reason too"""
  comparison = fixture_comparison()
  missed = [[{'metric': 'psnr', 'value': 28.1, 'target': 30, 'smaller_is_better': False}], [{'reason': 'no face found'}]]
  tests = [t for t in comparison['tests'] if not t['is_failed']]
  for test, reasons in zip(tests, missed):
    test['missed'] = reasons
  for test in comparison['tests']:
    test.setdefault('missed', [{'reason': 'no output'}] if test['is_failed'] else None)
  comparison['commit']['runs']['missed'], comparison['reference']['runs']['missed'] = 2, 1
  return comparison


class TestGateConfig(unittest.TestCase):
  def test_defaults(self):
    g = gate_module()
    config = g.parse_config({'project': {'reference_branch': 'main'}})
    self.assertEqual((config.reference, config.batches, config.rules, config.max_failed_runs, config.require_bit_accuracy), ('main', ['default'], [], 0, False))
    self.assertIsNone(g.parse_config({}).reference)

  def test_rules(self):
    g = gate_module()
    config = g.parse_config({'gate': {
      'reference': 'v2.4.0',
      'batches': 'ci',
      'rules': [
        {'metric': 'psnr', 'max_regression': '1%', 'per_test_max_regression': 0.05},
        {'metric': 'map', 'min': 0.42},
        {'metric': 'latency_p99', 'max': '12'},
      ],
      'max_failed_runs': 2,
      'require_bit_accuracy': True,
    }})
    self.assertEqual(config.reference, 'v2.4.0')
    self.assertEqual(config.batches, ['ci'])
    self.assertEqual([r.to_dict() for r in config.rules], [
      {'metric': 'psnr', 'kind': 'max_regression', 'limit': 0.01, 'aggregate': 'median'},
      {'metric': 'psnr', 'kind': 'per_test_max_regression', 'limit': 0.05},
      {'metric': 'map', 'kind': 'min', 'limit': 0.42, 'aggregate': 'median'},
      {'metric': 'latency_p99', 'kind': 'max', 'limit': 12.0, 'aggregate': 'median'},
    ])
    self.assertEqual(config.metrics, ['psnr', 'map', 'latency_p99'])
    self.assertEqual((config.max_failed_runs, config.require_bit_accuracy), (2, True))

  def test_errors(self):
    g = gate_module()
    for gate in [
      'yes',
      {'rule': []},                                         # typo
      {'rules': {'metric': 'psnr'}},
      {'rules': [{'max_regression': '1%'}]},                # no metric
      {'rules': [{'metric': 'psnr'}]},                      # no limit
      {'rules': [{'metric': 'psnr', 'max_regresion': '1%'}]},
      {'rules': [{'metric': 'psnr', 'max_regression': 'a lot'}]},
      {'rules': [{'metric': 'psnr', 'max_regression': '-1%'}]},
      {'rules': [{'metric': 'psnr', 'min': 'high'}]},
      {'rules': [{'metric': 'psnr', 'min': 30, 'aggregate': 'average'}]},
      {'rules': [{'metric': 'psnr', 'per_test_max_regression': '5%', 'aggregate': 'mean'}]},
      {'rules': [{'metric': 'psnr', 'max_regression': '1%', 'per_test_max_regression': '5%', 'aggregate': 'median'}]},
      {'max_failed_runs': -1},
      {'max_failed_runs': True},
      {'max_missed_runs': -1},
      {'max_missed_runs': '3'},
      {'require_bit_accuracy': 'yes'},
      {'batches': []},
    ]:
      with self.subTest(gate=gate), self.assertRaises(g.GateConfigError):
        g.parse_config({'gate': gate})


class TestGateRules(unittest.TestCase):
  """On the fixture's numbers: what the Summary and Metrics diff views show"""

  def checks(self, evaluation):
    return [(c['kind'], c['metric'], c['status']) for c in evaluation['checks']]

  def test_medians(self):
    # PSNR's median improved 2.5% (30.5 vs 29.75 dB). Every run is 1 ms slower than its reference run: the medians of the pairs
    # say it (11 vs 10 ms), those of all the runs didn't (11.5 vs 12 ms), as the commit has a fast run the reference hasn't
    evaluation = evaluate([{'metric': 'psnr', 'max_regression': '1%'}, {'metric': 'latency_p99', 'max_regression': '5%'}])
    self.assertEqual(self.checks(evaluation), [('max_regression', 'psnr', 'pass'), ('max_regression', 'latency_p99', 'fail')])
    psnr, latency = evaluation['checks']
    self.assertAlmostEqual(psnr['regression'], -0.025210084033613446)
    self.assertAlmostEqual(latency['regression'], 0.1)
    self.assertEqual((psnr['new'], psnr['ref'], psnr['tests_compared']), (30.5, 29.75, 6))

  def test_the_tolerance_is_said_and_never_loosens_a_limit(self):
    g = gate_module()
    comparison = comparison_with('loss', [(1.03, 1)] * 5)
    rules = [{'metric': 'loss', 'max_regression': '2%'}, {'metric': 'loss', 'max_regression': '5%'}, {'metric': 'loss', 'per_test_max_regression': '2%'}]
    without = evaluate(rules, comparison)
    comparison['metrics']['loss']['tolerance'] = '4%'
    evaluation = evaluate(rules, comparison)
    # a commit could raise its tolerance to pass
    self.assertEqual([c['status'] for c in evaluation['checks']], ['fail', 'pass', 'fail'])
    self.assertEqual([c['status'] for c in without['checks']], ['fail', 'pass', 'fail'])
    self.assertEqual([c['within_tolerance'] for c in evaluation['checks']], [True] * 3)
    self.assertEqual([g.check_change(c) for c in evaluation['checks']][:2], ['3.0% worse, within tolerance'] * 2)
    self.assertEqual(g.check_change(without['checks'][0]), '3.0% worse')

  def test_direction_comes_from_the_metrics_definitions(self):
    # latency's median goes from 10 to 11 ms: if a bigger one were better, it wouldn't be a regression
    comparison = fixture_comparison()
    comparison['metrics']['latency_p99']['smaller_is_better'] = False
    evaluation = evaluate([{'metric': 'latency_p99', 'max_regression': '4%'}], comparison)
    self.assertEqual(self.checks(evaluation), [('max_regression', 'latency_p99', 'pass')])
    self.assertAlmostEqual(evaluation['checks'][0]['regression'], -0.1)
    # what the server knows wins: it has the metrics declared in code, which win over the metrics file
    comparison = fixture_comparison()
    comparison['metrics']['latency_p99']['smaller_is_better'] = False
    evaluation = evaluate([{'metric': 'latency_p99', 'max_regression': '4%'}], comparison, local_metrics={'latency_p99': {'label': 'p99'}})
    self.assertEqual(evaluation['verdict'], 'pass')

  def test_direction_from_the_local_metrics_file(self):
    # when the server doesn't know
    comparison = fixture_comparison()
    comparison['metrics']['latency_p99'].update(declared=False, smaller_is_better=None)
    evaluation = evaluate([{'metric': 'latency_p99', 'max_regression': '4%'}], comparison, local_metrics={'latency_p99': {'smaller_is_better': False}})
    self.assertEqual(evaluation['verdict'], 'pass')
    # the metrics file says nothing: smaller is better
    evaluation = evaluate([{'metric': 'latency_p99', 'max_regression': '4%'}], comparison, local_metrics={'latency_p99': None})
    self.assertEqual(evaluation['verdict'], 'fail')

  def test_undeclared_metrics(self):
    g = gate_module()
    comparison = fixture_comparison()
    comparison['metrics']['psnr']['declared'] = False
    with self.assertRaises(g.GateConfigError):
      evaluate([{'metric': 'psnr', 'max_regression': '1%'}], comparison)
    # declared without a direction, in the metrics file or in code
    comparison = fixture_comparison()
    comparison['metrics']['psnr']['smaller_is_better'] = None
    with self.assertRaises(g.GateConfigError):
      evaluate([{'metric': 'psnr', 'max_regression': '1%'}], comparison)
    with self.assertRaises(g.GateConfigError):
      evaluate([{'metric': 'psnr', 'max_regression': '1%'}], comparison, local_metrics={'psnr': {'smaller_is_better': None}})
    # absolute bounds don't need to know which way is better
    evaluation = evaluate([{'metric': 'psnr', 'min': 30}, {'metric': 'psnr', 'max': 30.4}], comparison)
    self.assertEqual(self.checks(evaluation), [('min', 'psnr', 'pass'), ('max', 'psnr', 'fail')])

  def test_directions_guessed_from_names(self):
    g = gate_module()
    rules = [{'metric': 'psnr', 'max_regression': '1%'}]
    comparison = fixture_comparison()
    comparison = with_values(comparison, 'psnr', 0.8)
    comparison['metrics']['psnr'].update(declared=False, direction_guessed=True)
    evaluation = evaluate(rules, comparison)
    # the report says that nobody declared it
    self.assertEqual((evaluation['verdict'], evaluation['checks'][0]['direction_guessed']), ('fail', True))
    self.assertEqual(g.check_limit(evaluation['checks'][0]), '1% worse (higher is better: a guess from its name)')
    # what the metrics file says wins, null too
    evaluation = evaluate(rules, comparison, local_metrics={'psnr': {'smaller_is_better': True}})
    self.assertEqual((evaluation['verdict'], 'direction_guessed' in evaluation['checks'][0]), ('pass', False))
    with self.assertRaises(g.GateConfigError):
      evaluate(rules, comparison, local_metrics={'psnr': {'smaller_is_better': None}})

  def test_per_test(self):
    # the medians improve, but run 104 (photos/night.jpg) has a PSNR 20% worse than its reference
    evaluation = evaluate([
      {'metric': 'psnr', 'max_regression': '1%', 'per_test_max_regression': '5%'},
      {'metric': 'latency_p99', 'per_test_max_regression': '10%'},
      {'metric': 'runtime', 'per_test_max_regression': '20%'},
    ])
    self.assertEqual(evaluation['verdict'], 'fail')
    self.assertEqual(self.checks(evaluation), [
      ('max_regression', 'psnr', 'pass'),
      ('per_test_max_regression', 'psnr', 'fail'),
      ('per_test_max_regression', 'latency_p99', 'fail'),
      ('per_test_max_regression', 'runtime', 'pass'),
    ])
    psnr, latency, runtime = evaluation['checks'][1:]
    self.assertEqual(psnr['worst']['test'], 'photos/night.jpg')
    self.assertEqual((psnr['tests_compared'], psnr['over_limit']), (6, 1))
    self.assertAlmostEqual(psnr['regression'], 0.2)
    # 101 and 108 (labelled "Scene 7") are more than 10% slower, 103 exactly 10%
    self.assertEqual(latency['worst']['test'], 'Scene 7')
    self.assertEqual([t['test'] for t in latency['over_limit_tests']], ['Scene 7', 'charts/edge.png'])
    # the hw-model and linux runs of photos/street.jpg are told apart
    check, = evaluate([{'metric': 'psnr', 'per_test_max': 0}])['checks']
    self.assertIn('photos/street.jpg (hw-model, base)', [t['test'] for t in check['over_limit_tests']])

  def test_no_worst_test_when_they_are_all_the_same(self):
    from .test_gate_like_with_like import checks_of, check_gate, run
    runs = lambda values: [run(i, f'{i}.jpg', unsafe=value) for i, value in enumerate(values)]
    each, change = {'metric': 'unsafe', 'per_test_max': 1}, {'metric': 'unsafe', 'per_test_max_regression': '1%'}
    for new, ref, has_worst in (([0, 0, 0], [0, 0, 0], False), ([0, 1, 0], [0, 1.1, 0], True), ([0], [0], True), ([2, 2], [1, 1], True)):
      checks = checks_of(check_gate(runs(new), runs(ref), [each, change]))
      self.assertEqual(['worst' in check for check in checks if check['metric']], [has_worst] * 2, new)
    passing = checks_of(check_gate(runs([0, 0]), runs([0, 0]), [each, change]))
    self.assertEqual([gate_module().check_label(check) for check in passing if check['metric']], ['unsafe, each test'] * 2)

  def test_per_test_on_tiny_metrics(self):
    # a bit error rate that doubles is 100% worse, as for any other metric
    comparison = comparison_with('ber', [(1e-6, 1e-6), (2e-6, 1e-6), (4e-7, 5e-7)])
    # older servers divide by |ref| + 0.00001: 9% worse. The gate doesn't read their number.
    comparison['tests'][1]['metrics']['ber']['delta_relative'] = 1e-6 / (1e-6 + 0.00001)
    check = evaluate([{'metric': 'ber', 'per_test_max_regression': '10%'}], comparison)['checks'][0]
    self.assertEqual((check['status'], check['over_limit'], check['tests_compared']), ('fail', 1, 3))
    self.assertAlmostEqual(check['regression'], 1.0)
    self.assertAlmostEqual(check['change'], 1.0)

  def test_per_test_from_a_reference_of_zero(self):
    # it can't be a percentage, and it's a regression whatever the limit
    comparison = comparison_with('failures', [(0, 0), (2, 0)])
    check = evaluate([{'metric': 'failures', 'per_test_max_regression': '1000%'}], comparison)['checks'][0]
    self.assertEqual((check['status'], check['change'], check['regression'], check['over_limit']), ('fail', None, float('inf'), 1))
    # or it's as much better
    for values, regression in (([(0, 0), (2, 0)], 0), ([(2, 0)], float('-inf'))):
      check = evaluate([{'metric': 'failures', 'per_test_max_regression': '0%'}], comparison_with('failures', values, smaller_is_better=False))['checks'][0]
      self.assertEqual((check['status'], check['regression']), ('pass', regression))

  def test_limits_in_the_metric_unit(self):
    g = gate_module()
    # the median goes from 30 to 28.5 dB: 5% worse, 1.5 dB worse
    comparison = comparison_with('sdr', [(28.5, 30.0), (28.0, 28.0), (31.0, 33.5)], smaller_is_better=False)
    info = comparison['metrics']['sdr']
    info['suffix'] = ' dB'
    def check(rule):
      return evaluate([{'metric': 'sdr', **rule}], comparison)['checks'][0]
    for limit, status in (('2 dB', 'pass'), ('1.5dB', 'pass'), ('1 dB', 'fail'), ('10%', 'pass'), ('4%', 'fail')):
      self.assertEqual(check({'max_regression': limit})['status'], status, limit)
    failed = check({'max_regression': '1 dB'})
    self.assertEqual(g.describe_check(failed), 'sdr, median: 1.5 dB worse (limit: 1 dB worse)')
    self.assertEqual((failed['limit'], failed['regression']), (1.0, 1.5))
    tests = check({'per_test_max_regression': '2 dB'})
    self.assertEqual((tests['status'], tests['over_limit'], tests['regression']), ('fail', 1, 2.5))
    self.assertIn('2.5 dB worse', g.describe_check(tests))
    # plain numbers too, whatever how its changes are shown: never a percentage
    for change in (None, 'absolute'):
      info['change'] = change
      self.assertEqual([check({'max_regression': limit})['status'] for limit in (1, 1.5, '4%', '6%')], ['fail', 'pass', 'fail', 'pass'])
    # ...as runs return the metric, before its scale. With a unit, as it's shown
    info['scale'] = 10
    self.assertEqual([check({'max_regression': limit})['status'] for limit in (1.5, '1.5 dB', '15 dB')], ['pass', 'fail', 'pass'])
    info['scale'] = 1
    # from 0, how much worse is a number like any other
    zero = comparison_with('sdr', [(-0.5, 0.0)], smaller_is_better=False)
    zero['metrics']['sdr'].update(suffix=' dB')
    self.assertEqual(evaluate([{'metric': 'sdr', 'max_regression': '1 dB'}], zero)['checks'][0]['status'], 'pass')
    with self.assertRaisesRegex(g.GateConfigError, 'max_regression: 1 ms for sdr, but its unit is dB'):
      check({'max_regression': '1 ms'})
    info['suffix'] = ''
    with self.assertRaisesRegex(g.GateConfigError, 'it has no unit'):
      check({'max_regression': '1 dB'})

  def test_plain_numbers_that_may_have_been_percentages(self):
    g = gate_module()
    comparison = comparison_with('sdr', [(28.5, 30.0)], smaller_is_better=False)
    comparison['metrics']['sdr']['suffix'] = ' dB'
    def warnings(rules, project=None, local_metrics=None):
      config = g.parse_config({'gate': {'reference': 'main', 'rules': [{'metric': 'sdr', **rule} for rule in rules]}})
      data = {**comparison, **({'project_gate': project} if project else {})}
      return g.run_gate(config, 'kitefin/camera-isp', SHA, lambda label: (data, None), local_metrics or {}, 'http://localhost:5151').get('warnings')
    [text] = warnings([{'max_regression': 0.05}, {'min': 0.4}, {'per_test_max_change': '1%'}])
    self.assertIn('(sdr, max_regression: 0.05)', text)
    self.assertIn('write it: max_regression: 5%', text)
    # the project's rules too
    self.assertIn('per_test_max_regression: 0.1', warnings([], {'rules': [{'metric': 'sdr', 'per_test_max_regression': 0.1}]})[0])
    # percentages, units, and numbers that can't have been fractions
    self.assertIsNone(warnings([{'max_regression': '5%'}, {'max_change': '0.5 dB'}, {'max_regression': 2}, {'max_change': 0}, {'max': 0.5}]))
    # these were in the unit already
    self.assertIsNone(warnings([{'max_regression': 0.05}], local_metrics={'sdr': {'change': 'absolute'}}))

  def test_limits_in_points(self):
    # a pass rate shown in %: 2 pts is 0.02, 2% is relative
    comparison = comparison_with('passed', [(0.87, 0.90)], smaller_is_better=False)
    comparison['metrics']['passed'].update(suffix='%', scale=100)
    def check(limit):
      return evaluate([{'metric': 'passed', 'max_regression': limit}], comparison)['checks'][0]
    self.assertEqual([check(limit)['status'] for limit in ('2 pts', '3.5 pts', '3%', '4%')], ['fail', 'pass', 'fail', 'pass'])
    self.assertEqual(gate_module().describe_check(check('2 pts')), 'passed, median: 3 pts worse (limit: 2 pts worse)')

  def test_annotations_that_changed_since_the_reference(self):
    """The same code would give other numbers: these runs aren't compared, and the gate names them"""
    def checked(some, rule):
      comparison = with_values(fixture_comparison(), 'psnr', 0.5)
      for test in comparison['tests'] if some is None else comparison['tests'][:some]:
        test['annotations_changed'] = {'added': 1, 'removed': 0, 'changed': 0}
      return evaluate([{'metric': 'psnr', **rule}], comparison)['checks'][0]
    self.assertNotIn('not_comparable', checked(0, {'max_regression': '1%'}))
    some = checked(2, {'max_regression': '1%'})
    self.assertEqual((some['status'], some['not_comparable']['count']), ('fail', 2))
    self.assertIn("2 runs aren't compared, their annotations changed since the reference ran", str(some))
    for rule in ({'max_regression': '1%'}, {'per_test_max_regression': '1%'}):
      nothing_left = checked(None, rule)
      self.assertEqual(nothing_left['status'], 'unknown')
      self.assertIn('no run can be compared', nothing_left['message'])
      self.assertIn('Run the reference again to compare them', nothing_left['note'])
    # limits on the values themselves are the same as ever
    self.assertEqual(checked(None, {'min': 20})['status'], checked(0, {'min': 20})['status'])

  def test_runs_that_got_other_annotations_than_the_references(self):
    comparison = with_values(fixture_comparison(), 'psnr', 0.5)
    for test, change in zip(comparison['tests'], ({'asked': True, 'added': 3, 'removed': 0, 'changed': 0}, {'only': 'run'}, {})):
      test['annotations_changed'] = change
    note = evaluate([{'metric': 'psnr', 'max_regression': '1%'}], comparison)['checks'][0]['note']
    # what to do depends on why
    self.assertIn("1 run isn't compared, its batch asks for other annotations than the reference's", note)
    self.assertIn("1 run isn't compared, it was scored against annotations, its reference run wasn't", note)
    self.assertIn("1 run isn't compared, its annotations changed since the reference ran", note)

  def test_annotations_can_be_why_runs_miss_their_targets_or_write_other_files(self):
    """They still count: someone has to look. But the commit may have nothing to do with it"""
    comparison = with_missed()
    self.assertNotIn('note', evaluate([], comparison, max_missed_runs=0)['checks'][0])
    for test in comparison['tests']:
      test['annotations_changed'] = {'added': 1, 'removed': 0, 'changed': 0}
    check, = evaluate([], comparison, max_missed_runs=0)['checks']
    self.assertEqual((check['status'], check['new']), ('fail', 2))
    self.assertIn("2 runs may miss their targets because their annotations changed since the reference ran, not because of the code: ", check['note'])
    self.assertNotIn('note', evaluate([], comparison, max_missed_runs=2)['checks'][0])
    comparison['bit_accuracy'] = {'checked': 6, 'mismatched': 1, 'unavailable': 0}
    comparison['tests'][0].update(bit_accurate=False, bit_accuracy_mismatch=['out.png'])
    check, = evaluate([], comparison, require_bit_accuracy=True)['checks']
    self.assertEqual(check['status'], 'fail')
    self.assertIn('1 run may write other files because its annotations changed since the reference ran', check['note'])

  def test_missing_values(self):
    comparison = fixture_comparison()
    comparison['metrics']['runtime']['ref'] = {'median': None, 'count': 0, 'pass_rate': None}
    for test in comparison['tests']:
      if cell := test['metrics'].get('runtime'):
        cell.update(ref=None, delta=None, delta_relative=None)
    evaluation = evaluate([{'metric': 'runtime', 'max_regression': '1%'}, {'metric': 'mtf50', 'min': 0.2}], comparison)
    # a new metric: nothing to compare with. But a metric the new runs don't have fails.
    self.assertEqual(self.checks(evaluation), [('max_regression', 'runtime', 'skip'), ('min', 'mtf50', 'fail')])
    self.assertEqual(evaluation['verdict'], 'fail')

  def test_failed_runs(self):
    # run 104 failed
    self.assertEqual(self.checks(evaluate([], max_failed_runs=0)), [('max_failed_runs', None, 'fail')])
    self.assertEqual(evaluate([], max_failed_runs=1)['verdict'], 'pass')

  def test_failed_runs_are_left_out_of_the_rules_on_all_the_runs(self):
    # run 104 failed, after it returned a psnr of 20
    rules = [{'metric': 'psnr', 'min': 30}, {'metric': 'psnr', 'min': 25, 'aggregate': 'min'}, {'metric': 'psnr', 'max_regression': '1%', 'aggregate': 'mean'}]
    found = evaluate(rules, fixture_comparison(count_failed=False))['checks'][:3]
    self.assertEqual([(c['new'], c['status']) for c in found], [(31, 'pass'), (29, 'pass'), (31, 'pass')])
    self.assertEqual(found[2]['ref'], 30.8)
    # it counts when the project says so, and with servers that don't say
    counting = {**fixture_comparison(), 'count_failed_runs': True}
    for comparison in (counting, fixture_comparison()):
      found = evaluate(rules, comparison)['checks'][:3]
      self.assertEqual([(c['new'], c['status']) for c in found][:2], [(30.5, 'pass'), (20, 'fail')])
      self.assertEqual(found[2]['status'], 'fail')
    # the rules on each test check it either way
    per_test = {'metric': 'psnr', 'per_test_max_regression': '10%'}
    self.assertEqual(evaluate([per_test], fixture_comparison(count_failed=False))['checks'][0]['worst']['id'], 104)

  def test_failed_reference_runs_are_left_out(self):
    comparison = fixture_comparison(count_failed=False)
    next(t for t in comparison['tests'] if t['id'] == 101)['reference_is_failed'] = True
    check = evaluate([{'metric': 'psnr', 'max_regression': '1%', 'aggregate': 'max'}, {'metric': 'psnr', 'max_regression': '1%', 'aggregate': 'min'}], comparison)['checks']
    # 30 is the failed reference's: 29.5, 33, 32.5 and 29 are left
    self.assertEqual([c['ref'] for c in check[:2]], [33, 29])
    comparison['tests'] = [{**t, 'reference_is_failed': True} for t in comparison['tests']]
    self.assertEqual(evaluate([{'metric': 'psnr', 'max_regression': '1%', 'aggregate': 'mean'}], comparison)['checks'][0]['status'], 'skip')

  def test_says_when_only_failed_runs_have_values(self):
    comparison = fixture_comparison(count_failed=False)
    comparison['tests'] = [{**t, 'is_failed': True} for t in comparison['tests']]
    comparison['metrics']['psnr']['new'] = {'value': None, 'median': None, 'count': 0, 'pass_rate': None}
    for rule in ({'min': 30}, {'min': 30, 'aggregate': 'mean'}):
      check = evaluate([{'metric': 'psnr', **rule}], comparison)['checks'][0]
      self.assertEqual((check['status'], check['message']), ('fail', "no values of psnr in the new runs, but those of failed runs, that don't count"))

  def test_runs_that_miss_their_targets(self):
    g = gate_module()
    definitions = {'psnr': {'label': 'PSNR', 'suffix': ' dB'}}
    # not checked by default, whatever they miss
    self.assertIsNone(g.parse_config({}).max_missed_runs)
    self.assertEqual(evaluate([], with_missed())['checks'], [])
    check, = evaluate([], with_missed(), definitions, max_missed_runs=1)['checks']
    self.assertEqual((check['kind'], check['new'], check['ref'], check['limit'], check['status']), ('max_missed_runs', 2, 1, 1, 'fail'))
    # which, and why. Failed runs are only failed
    self.assertEqual([(t['test'], t['reason']) for t in check['missed_tests']],
                     [('charts/edge.png', 'PSNR 28.1 dB (target ≥ 30 dB)'), ('charts/flat.png', 'no face found')])
    self.assertEqual(g.describe_check(check), 'runs that miss their targets: 2 (limit: at most 1)')
    evaluation = evaluate([], with_missed(), max_missed_runs=2)
    self.assertEqual((evaluation['verdict'], evaluation['checks'][0].get('missed_tests')), ('pass', None))

  def test_missed_targets_need_a_server_that_says_them(self):
    # fixture_comparison() is an older server's answer: not checked isn't passed
    evaluation = evaluate([], max_missed_runs=0)
    check, = evaluation['checks']
    self.assertEqual((evaluation['verdict'], check['status']), ('undecidable', 'unknown'))
    self.assertIn("QA-Board's server doesn't say which runs miss their targets: upgrade it", check['message'])
    self.assertEqual(evaluate([])['verdict'], 'pass')

  def test_says_which_runs_are_over_when_the_median_passes(self):
    g = gate_module()
    # PSNR: 31, 28... The median, 30.5, passes
    evaluation = evaluate([{'metric': 'psnr', 'min': 30}])
    check, = evaluation['checks']
    self.assertEqual((evaluation['verdict'], check['status'], check['over_limit']), ('pass', 'pass', len(check['over_limit_tests'])))
    worst = check['over_limit_tests'][0]
    self.assertIn(f"the limit: {worst['test']}, {worst['value']:g}", check['note'])
    self.assertRegex(check['note'], r'^psnr: the median passes, but \d+ runs? (is|are) under the limit: .*\. Use `per_test_min: 30` to check each run\.$')
    # once: in the note, not in the list of the runs over the limits
    self.assertEqual(g.over_limit_lines(check), [])
    self.assertEqual(g.render({'verdict': 'pass', 'project': 'p', 'batches': [{'batch': 'default', **evaluation}]}, 'text').count('photos/night.jpg'), 1)
    # a long list is cut
    over = {'over_limit': 5, 'over_limit_tests': [{'test': f't{i}', 'value': 9 - i} for i in range(5)]}
    rule = g.parse_config({'gate': {'rules': [{'metric': 'late', 'max': 2}]}}).rules[0]
    self.assertEqual(g.over_limit_note(rule, over, {'kind': 'max', 'suffix': ' ms'}),
                     'late: the median passes, but 5 runs are over the limit: t0, 9 ms; t1, 8 ms; t2, 7 ms; and 2 more. Use `per_test_max: 2` to check each run.')
    # nothing over, or a mean or a percentile, chosen because some runs may be
    for quiet in ({}, {'aggregate': 'mean'}, {'aggregate': 'p75'}):
      value = evaluate([{'metric': 'psnr', 'min': 0, **quiet}])['checks'][0]['new']
      check, = evaluate([{'metric': 'psnr', 'min': value if quiet else 0, **quiet}])['checks']
      self.assertEqual((check['status'], check.get('note'), check.get('over_limit')), ('pass', None, None), quiet)

  def test_undecidable(self):
    self.assertEqual(evaluate([{'metric': 'psnr', 'max_regression': '1%'}], fixture_comparison(status='running'))['verdict'], 'undecidable')
    self.assertEqual(evaluate([], fixture_comparison(status='missing'))['verdict'], 'undecidable')
    g = gate_module()
    self.assertEqual(g.overall_verdict(['pass', 'undecidable']), 'undecidable')
    self.assertEqual(g.overall_verdict(['undecidable', 'fail']), 'fail')
    self.assertEqual(g.overall_verdict(['pass', 'pass']), 'pass')

  def test_bit_accuracy(self):
    comparison = fixture_comparison()
    comparison['bit_accuracy'] = {'checked': 6, 'mismatched': 0, 'unavailable': 0}
    self.assertEqual(evaluate([], comparison, require_bit_accuracy=True)['verdict'], 'pass')
    comparison['bit_accuracy'] = {'checked': 5, 'mismatched': 0, 'unavailable': 1}
    self.assertEqual(evaluate([], comparison, require_bit_accuracy=True)['verdict'], 'undecidable')
    comparison['bit_accuracy'] = {'checked': 6, 'mismatched': 1, 'unavailable': 0}
    comparison['tests'][0].update(bit_accurate=False, bit_accuracy_mismatch=['out.png'])
    evaluation = evaluate([], comparison, require_bit_accuracy=True)
    self.assertEqual(evaluation['verdict'], 'fail')
    self.assertEqual([(t['test'], t['files']) for t in evaluation['checks'][0]['differing_tests']], [('charts/edge.png', ['out.png'])])


def comparison_with(metric, values, smaller_is_better=True):
  """The fixture's tests, with a metric whose values are (new, ref) per test. ref None: no reference run has it."""
  comparison = fixture_comparison()
  comparison['tests'] = comparison['tests'][:len(values)]
  for test, (new, ref) in zip(comparison['tests'], values):
    test['metrics'][metric] = {'new': new, 'ref': ref}
  comparison['metrics'][metric] = {
    'label': metric, 'short_label': metric, 'suffix': '', 'scale': 1.0, 'smaller_is_better': smaller_is_better, 'target': None, 'declared': True,
    'new': {'count': len(values)}, 'ref': {'count': sum(ref is not None for _, ref in values)},
  }
  return comparison


class TestGateAggregates(unittest.TestCase):
  """`aggregate:` on pass/fail (0/1) metrics, whose median says little"""

  def test_absolute_bounds(self):
    # 2 of 6 tests do something unsafe: the median is 0
    comparison = comparison_with('unsafe_actions', [(0, 0), (1, 0), (0, 0), (0, 0), (1, 0), (0, 0)])
    evaluation = evaluate([
      {'metric': 'unsafe_actions', 'max': 0},
      {'metric': 'unsafe_actions', 'max': 0, 'aggregate': 'max'},
      {'metric': 'unsafe_actions', 'max': 0.25, 'aggregate': 'mean'},
      {'metric': 'unsafe_actions', 'min': 0, 'aggregate': 'min'},
    ], comparison)
    self.assertEqual([(c['aggregate'], c['status']) for c in evaluation['checks']], [('median', 'pass'), ('max', 'fail'), ('mean', 'fail'), ('min', 'pass')])
    self.assertEqual([c['new'] for c in evaluation['checks']], [0, 1, 1 / 3, 0])
    # the same numbers as the server for medians
    self.assertEqual(evaluate([{'metric': 'psnr', 'min': 0, 'aggregate': 'median'}])['checks'][0]['new'], 30.5)

  def test_max_regression(self):
    # 5 of 6 tests passed, 4 now: the pass rate drops 20%
    comparison = comparison_with('passed', [(1, 1), (1, 1), (0, 1), (1, 1), (1, 1), (0, 0)], smaller_is_better=False)
    local_metrics = {'passed': {'smaller_is_better': False}}
    evaluation = evaluate([
      {'metric': 'passed', 'max_regression': '5%'},
      {'metric': 'passed', 'max_regression': '5%', 'aggregate': 'mean'},
      {'metric': 'passed', 'max_regression': '20%', 'aggregate': 'mean'},
    ], comparison, local_metrics)
    median, mean, mean_20 = evaluation['checks']
    self.assertEqual((median['status'], median['regression']), ('pass', 0))
    self.assertEqual((mean['new'], mean['ref']), (4 / 6, 5 / 6))
    self.assertAlmostEqual(mean['change'], -0.2)
    self.assertAlmostEqual(mean['regression'], 0.2)
    self.assertEqual((mean['status'], mean_20['status']), ('fail', 'pass'))

  def test_reference_of_zero(self):
    # no test was unsafe in the reference: any unsafe one is an infinite regression, none is no change
    comparison = comparison_with('unsafe_actions', [(0, 0), (0, 0), (1, 0)])
    check = evaluate([{'metric': 'unsafe_actions', 'max_regression': '50%', 'aggregate': 'mean'}], comparison)['checks'][0]
    self.assertEqual((check['change'], check['regression'], check['status']), (None, float('inf'), 'fail'))
    comparison = comparison_with('unsafe_actions', [(0, 0), (0, 0)])
    check = evaluate([{'metric': 'unsafe_actions', 'max_regression': '0%', 'aggregate': 'max'}], comparison)['checks'][0]
    self.assertEqual((check['change'], check['regression'], check['status']), (0, 0, 'pass'))

  def test_tests_on_one_side(self):
    g = gate_module()
    # the last test has no reference run, the first two the same one
    comparison = comparison_with('score', [(1, 4), (2, 4), (3, 2), (10, None)])
    comparison['tests'][1]['reference_id'] = comparison['tests'][0]['reference_id']
    self.assertEqual(g.tests_values(comparison['tests'], 'score'), ([1, 2, 3, 10], [4, 2]))
    check = evaluate([{'metric': 'score', 'max': 4, 'aggregate': 'mean'}], comparison)['checks'][0]
    self.assertEqual((check['new'], check['ref'], check['status']), (4, 3, 'pass'))
    # regressions are over the pairs: the new test doesn't count, the reference run of two runs counts twice
    comparison = comparison_with('score', [(1, 4), (2, 4), (3, 2), (10, None)])
    check = evaluate([{'metric': 'score', 'max_regression': '1%', 'aggregate': 'mean'}], comparison)['checks'][0]
    self.assertEqual((check['new'], check['ref'], check['status']), (2, 10 / 3, 'pass'))
    # no reference run has values: regressions are skipped
    comparison = comparison_with('score', [(1, None), (2, None)])
    rule = {'metric': 'score', 'max_regression': '1%', 'aggregate': 'mean'}
    self.assertEqual(evaluate([rule], comparison)['checks'][0]['status'], 'skip')
    # ...unless one that matches none of the new runs has: we can't tell
    comparison['metrics']['score']['ref']['count'] = 1
    self.assertEqual(evaluate([rule], comparison)['checks'][0]['status'], 'unknown')

  def test_outputs(self):
    g = gate_module()
    comparison = comparison_with('unsafe_actions', [(0, 0), (1, 0), (0, 0)])
    rules = [{'metric': 'unsafe_actions', 'max': 0, 'aggregate': 'max'}, {'metric': 'unsafe_actions', 'max_regression': '10%', 'aggregate': 'mean'}]
    config = g.parse_config({'project': {'reference_branch': 'main'}, 'gate': {'rules': rules, 'max_failed_runs': None}})
    result = g.run_gate(config, 'kitefin/camera-isp', SHA, lambda label: (comparison, None), {}, 'http://localhost:5151')
    text = g.render(result, 'text')
    self.assertRegex(text, r'unsafe_actions, max +1 \(charts/flat\.png\) +at most 0 +FAIL')
    self.assertRegex(text, r'unsafe_actions, mean +0\.3333 +0 +worse \(reference: 0\) +10% worse +FAIL')
    self.assertIn('| ❌ | **unsafe_actions**<br>max | **1 (charts/flat.png)** | at most 0 |', g.render(result, 'markdown'))
    data = json.loads(g.render(result, 'json'))
    self.assertEqual([c['aggregate'] for c in data['batches'][0]['checks']], ['max', 'mean'])
    self.assertEqual(g.status_description(result), 'fail: unsafe_actions, max: 1 (charts/flat.png) vs 0 (limit: at most 0)')

  def test_names_the_run_that_breaks_a_max_or_min_rule(self):
    g = gate_module()
    def gate(values, rule, **comparison_args):
      comparison = comparison_with('escape_rate', values, **comparison_args)
      config = g.parse_config({'gate': {'reference': 'main', 'rules': [{'metric': 'escape_rate', **rule}]}})
      result = g.run_gate(config, 'kitefin/camera-isp', SHA, lambda label: (comparison, None), {}, 'http://localhost:5151')
      return result, result['batches'][0]['checks'][0], g.render(result, 'text')
    values = [(0.1, 0.1), (0.4, 0.4), (0.9, 0.5), (0.7, 0.2)]
    result, check, text = gate(values, {'max': 0.5, 'aggregate': 'max'})
    self.assertEqual(check['new_run'], {'id': 103, 'reference_id': 204, 'test': "photos/street.jpg", 'others': 0})
    # all those over the limit, the worst first
    self.assertEqual((check['over_limit'], [(t['test'], t['value']) for t in check['over_limit_tests']]), (2, [('photos/street.jpg', 0.9), ('photos/night.jpg', 0.7)]))
    self.assertIn('0.9 (photos/street.jpg)', text)
    self.assertIn('    escape_rate on photos/night.jpg: 0.7', text)
    self.assertIn('- escape_rate on photos/night.jpg: 0.7', g.render(result, 'markdown'))
    # a minimum
    _, check, text = gate(values, {'min': 0.2, 'aggregate': 'min'}, smaller_is_better=False)
    self.assertEqual((check['new_run']['test'], check['over_limit']), ('charts/edge.png', 1))
    self.assertIn('0.1 (charts/edge.png)', text)
    # the table names it: no list of one
    self.assertNotIn('escape_rate on', text)
    # regressions: which run has the maximum
    result, check, text = gate(values, {'max_regression': '10%', 'aggregate': 'max'})
    self.assertRegex(text, r'0\.9 \(photos/street\.jpg\) +0\.5 +80\.0% worse')
    self.assertIn('80.0% worse, 0.9 (photos/street.jpg', g.status_description(result))
    # several runs have it
    _, check, text = gate([(0, 0), (1, 0), (0, 0), (1, 0)], {'max': 0, 'aggregate': 'max'})
    self.assertEqual(check['new_run']['others'], 1)
    self.assertIn('1 (charts/flat.png and 1 other)', text)
    # not when the rule passes, nor for the other aggregates: no run has the mean
    _, check, text = gate(values, {'max': 1, 'aggregate': 'max'})
    self.assertEqual(check['new_run']['test'], 'photos/street.jpg')
    self.assertNotIn('photos/street.jpg', text)
    self.assertNotIn('new_run', gate(values, {'max': 0.1, 'aggregate': 'mean'})[1])

  def test_lists_ten_runs_over_the_limit(self):
    g = gate_module()
    comparison = comparison_with('error', [(9, 1)])
    test = comparison['tests'][0]
    comparison['tests'] = [{**test, 'id': i, 'test_input_path': f'{i}.png'} for i in range(12)]
    for rule in ({'max': 5, 'aggregate': 'max'}, {'per_test_max_regression': '5%'}):
      config = g.parse_config({'gate': {'reference': 'main', 'rules': [{'metric': 'error', **rule}]}})
      result = g.run_gate(config, 'p', SHA, lambda label: (comparison, None), {}, 'http://localhost:5151')
      for output_format in ('text', 'markdown'):
        text = g.render(result, output_format)
        self.assertEqual(text.count('error on '), 10)
        self.assertIn('and 2 more', text)

  def test_configuration_errors(self):
    g = gate_module()
    with self.assertRaisesRegex(g.GateConfigError, r'gate\.rules\[0\]\.aggregate: per_test_max_regression checks each test'):
      g.parse_config({'gate': {'rules': [{'metric': 'psnr', 'per_test_max_regression': '5%', 'aggregate': 'max'}]}})
    with self.assertRaisesRegex(g.GateConfigError, r'expected one of median, mean, geomean, sum, min, max, or a percentile like p99'):
      g.parse_config({'gate': {'rules': [{'metric': 'psnr', 'min': 1, 'aggregate': 'total'}]}})
    # the smallest and the largest value have their names
    for aggregate in ('p0', 'p100', 'p', 'p-1', 'P99', 'p99%', '99', 99):
      with self.assertRaises(g.GateConfigError, msg=aggregate):
        g.parse_config({'gate': {'rules': [{'metric': 'psnr', 'min': 1, 'aggregate': aggregate}]}})

  def test_max_change(self):
    g = gate_module()
    def gate(values, rules, **comparison_args):
      comparison = comparison_with('drag', values, **comparison_args)
      config = g.parse_config({'gate': {'reference': 'main', 'rules': [{'metric': 'drag', **rule} for rule in rules], 'max_failed_runs': None}})
      result = g.run_gate(config, 'kitefin/camera-isp', SHA, lambda label: (comparison, None), {}, 'http://localhost:5151')
      return result['batches'][0]['checks'], g.render(result, 'text'), result
    # which way is better doesn't matter, known or not
    for smaller_is_better in (None, True, False):
      for new, status in ((1.002, 'fail'), (0.998, 'fail'), (1.0005, 'pass'), (0.9995, 'pass'), (1, 'pass')):
        checks, _, _ = gate([(new, 1)], [{'max_change': '0.1%'}, {'per_test_max_change': 0.001}, {'max_change': '0.1%', 'aggregate': 'mean'}], smaller_is_better=smaller_is_better)
        self.assertEqual([c['status'] for c in checks], [status] * 3, (smaller_is_better, new))
    # the median doesn't move, a test does
    checks, text, result = gate([(1, 1), (0.997, 1), (1, 1), (1.001, 1)], [{'max_change': '0.01%'}, {'per_test_max_change': '0.01%'}], smaller_is_better=None)
    self.assertEqual([c['status'] for c in checks], ['pass', 'fail'])
    self.assertEqual((checks[1]['worst']['test'], checks[1]['over_limit']), ('charts/flat.png', 2))
    self.assertAlmostEqual(checks[1]['change'], -0.003)
    self.assertNotIn('regression', checks[1])
    self.assertRegex(text, r'drag, each test \(moved most: charts/flat\.png\) +0\.997 +1 +0\.3% lower +±0\.01% +FAIL')
    self.assertIn('    drag on photos/night.jpg: 0.1% higher', text)
    self.assertEqual(g.status_description(result), 'fail: drag, each test (moved most: charts/flat.png): 0.3% lower, 1 other test over (limit: ±0.01%)')
    # tiny limits, tiny changes: said with their digits
    checks, text, _ = gate([(1 + 3e-11, 1)], [{'per_test_max_change': '1e-9%'}, {'per_test_max_change': '1e-8%'}, {'max_change': '0%'}], smaller_is_better=None)
    self.assertEqual([c['status'] for c in checks], ['fail', 'pass', 'fail'])
    self.assertIn('3e-09% higher', text)
    # from 0
    checks, text, result = gate([(1, 0)], [{'max_change': '50%'}, {'per_test_max_change': '50%'}], smaller_is_better=None)
    self.assertEqual([(c['status'], c['change']) for c in checks], [('fail', None)] * 2)
    self.assertIn('changed (reference: 0)', text)
    json.loads(g.render(result, 'json'))
    # no reference value yet
    checks, text, _ = gate([(1, None)], [{'max_change': '5%'}, {'per_test_max_change': '5%'}], smaller_is_better=None)
    self.assertEqual([c['status'] for c in checks], ['skip', 'skip'])
    self.assertEqual([g.format_change(c) for c in (12.5, -0.5, 0.0)], ['1,250% higher', '50% lower', 'no change'])

  def test_max_change_in_the_metric_unit(self):
    g = gate_module()
    def gate(values, rules, **definition):
      comparison = comparison_with('temperature', values, smaller_is_better=None)
      comparison['metrics']['temperature'].update({'suffix': ' K', **definition})
      config = g.parse_config({'gate': {'reference': 'main', 'rules': [{'metric': 'temperature', **rule} for rule in rules], 'max_failed_runs': None}})
      result = g.run_gate(config, 'kitefin/camera-isp', SHA, lambda label: (comparison, None), {}, 'http://localhost:5151')
      return result['batches'][0]['checks'], g.render(result, 'text')
    # 2 K up and down: under 1% of 300 K
    for new, how in ((302, 'higher'), (298, 'lower')):
      rules = [{kind: limit} for kind in ('max_change', 'per_test_max_change') for limit in ('1 K', '2 K', '1%')]
      checks, text = gate([(new, 300)], rules)
      self.assertEqual([c['status'] for c in checks], ['fail', 'pass', 'pass'] * 2, new)
      self.assertEqual([c.get('delta') for c in checks], [new - 300, new - 300, None, new - 300, new - 300, None])
      self.assertRegex(text, rf'temperature, median +{new} K +300 K +2 K {how} +±1 K +FAIL')
      self.assertRegex(text, rf'temperature, each test \(moved most: charts/edge\.png\) +{new} K +300 K +2 K {how} +±1 K +FAIL')
    # each test over the limit is said in the unit too
    checks, text = gate([(302, 300), (296, 300), (300, 300)], [{'per_test_max_change': '1 K'}])
    self.assertEqual([t['delta'] for t in checks[0]['over_limit_tests']], [-4, 2])
    self.assertRegex(text, r'temperature on [^:]+: 2 K higher')
    # plain numbers are in the unit, however changes are shown, from 0 too
    for change in ('absolute', 'relative', None):
      for values in ([(302, 300)], [(2, 0)]):
        checks, _ = gate(values, [{'max_change': 1}, {'per_test_max_change': 1}, {'max_change': 2}, {'max_change': 1, 'aggregate': 'max'}], change=change)
        self.assertEqual([c['status'] for c in checks], ['fail', 'fail', 'pass', 'fail'])
    # points, for percentages
    for new, how in ((0.93, 'higher'), (0.87, 'lower')):
      checks, text = gate([(new, 0.90)], [{'max_change': '2 pts'}, {'per_test_max_change': '3.5 pts'}, {'max_change': '3%'}], suffix='%', scale=100)
      self.assertEqual([c['status'] for c in checks], ['fail', 'pass', 'fail'])
      self.assertRegex(text, rf'temperature, median +{new * 100:g}% +90% +3 pts {how} +±2 pts +FAIL')
    with self.assertRaisesRegex(g.GateConfigError, 'per_test_max_change: 1 dB for temperature, but its unit is K'):
      evaluate([{'metric': 'temperature', 'per_test_max_change': '1 dB'}], {'metrics': {'temperature': {'suffix': ' K', 'new': {'median': 1, 'count': 1}, 'ref': {'median': 1, 'count': 1}}}, 'tests': [{'metrics': {'temperature': {'new': 1, 'ref': 1, 'delta': 0}}}]})

  def test_max_change_is_suggested_and_can_be_loosened(self):
    g = gate_module()
    with self.assertRaisesRegex(g.GateConfigError, "If it shouldn't move either way, use per_test_max_change"):
      evaluate([{'metric': 'drag', 'per_test_max_regression': '1%'}], comparison_with('drag', [(1, 1)], smaller_is_better=None))
    with self.assertRaisesRegex(g.GateConfigError, 'aggregate: per_test_max_change checks each test'):
      g.parse_config({'gate': {'rules': [{'metric': 'drag', 'per_test_max_change': '1%', 'aggregate': 'mean'}]}})
    config = g.parse_config({'gate': {'rules': [{'metric': 'drag', 'max_change': '1%', 'per_test_max_change': '2%'}]}})
    changes = g.rules_changes(config, {'rules': [{'metric': 'drag', 'max_change': '0.5%', 'per_test_max_change': '5%'}]})
    self.assertEqual([(c['text'], c['looser']) for c in changes], [
      ('drag, median, max change: 0.5% → 1%', True), ('drag, each test, max change: 5% → 2%', False)])
    def changes(old, new):
      reference = {'rules': [{'metric': 'drag', **old}]}
      return [(c['text'], c['looser']) for c in g.rules_changes(g.parse_config({'gate': {'rules': [{'metric': 'drag', **new}]}}), reference)]
    # in the metric's unit
    self.assertEqual(changes({'max_change': '1 N'}, {'max_change': '2 N'}), [('drag, median, max change: 1 N → 2 N', True)])
    self.assertEqual(changes({'per_test_max_change': '2 N'}, {'per_test_max_change': '1 N'}), [('drag, each test, max change: 2 N → 1 N', False)])
    # from a unit to a percentage, someone should look
    self.assertEqual(changes({'max_change': '1 N'}, {'max_change': '1%'}), [('drag, median, max change: 1 N → 1%', True)])
    self.assertEqual(changes({'max_change': '1 N', 'input': 'night/*'}, {'max_change': '1 N', 'input': 'night/*'}), [])
    # tiny limits
    self.assertEqual([looser for _, looser in changes({'max_change': 1e-11}, {'max_change': 1e-10})], [True])

  def test_percentiles(self):
    g = gate_module()
    self.assertEqual([g.aggregate_of([4, 1, 3, 2, 5], p) for p in ('p25', 'p50', 'p90')], [2, 3, 4.6])
    self.assertAlmostEqual(g.aggregate_of(list(range(1001)), 'p99.9'), 999)
    self.assertEqual(g.aggregate_of([7], 'p99'), 7)
    # 1 landing in 6 is too fast: the median doesn't see it
    comparison = comparison_with('speed', [(2, 2), (2, 2), (2, 2), (2, 2), (2, 2), (9, 2)])
    checks = evaluate([
      {'metric': 'speed', 'max': 6},
      {'metric': 'speed', 'max': 6, 'aggregate': 'p99'},
      {'metric': 'speed', 'max_regression': '10%', 'aggregate': 'p99'},
      {'metric': 'speed', 'max': 6, 'aggregate': 'p80'},
    ], comparison)['checks']
    self.assertEqual([c['status'] for c in checks], ['pass', 'fail', 'fail', 'pass'])
    self.assertAlmostEqual(checks[1]['new'], 8.65)
    self.assertEqual((checks[1]['aggregate'], g.check_label(checks[1])), ('p99', 'speed, p99'))

  def test_geometric_mean(self):
    g = gate_module()
    rule = {'metric': 'solve_time', 'max_regression': '10%', 'aggregate': 'geomean'}
    # one problem 4 times slower, whatever its size: twice as slow over the two
    check = evaluate([rule], comparison_with('solve_time', [(1, 1), (4000, 1000)]))['checks'][0]
    self.assertAlmostEqual(check['regression'], 1)
    self.assertEqual(check['status'], 'fail')
    # zeros and negative values have none: say where
    check = evaluate([rule], comparison_with('solve_time', [(1, 1), (0, 1000), (-2, 3)]))['checks'][0]
    self.assertEqual((check['status'], check['new']), ('fail', None))
    self.assertEqual(check['message'], "the geometric mean needs values above 0: solve_time is 0 on charts/flat.png, and 1 more. Use another aggregate, like median or mean")
    # only in the reference: the commit that fixes them can pass
    comparison = comparison_with('solve_time', [(1, 0), (4, 2)])
    checks = evaluate([rule, {'metric': 'solve_time', 'max': 3, 'aggregate': 'geomean'}], comparison)['checks']
    self.assertEqual([c['status'] for c in checks], ['skip', 'pass'])
    self.assertIn('solve_time is 0 on charts/edge.png in the reference', checks[0]['message'])

  def test_sum(self):
    g = gate_module()
    rules = [{'metric': 'exceedances', 'max': 28, 'aggregate': 'sum'}, {'metric': 'exceedances', 'max_regression': '10%', 'aggregate': 'sum'}]
    def checks(values, runs=None):
      comparison = comparison_with('exceedances', values)
      comparison['commit']['runs']['total'], comparison['reference']['runs']['total'] = runs or (len(values), len(values))
      result = evaluate(rules, comparison)
      return result['checks'][:2], [row[-1] for row in g.table_rows(result)][:2]
    note = lambda found: [c.get('note') for c in found]
    found, results = checks([(10, 9), (18, 19), (0, 0)])
    self.assertEqual([(c['new'], c['ref'], c['status']) for c in found], [(28, 28, 'pass')] * 2)
    self.assertEqual(results, ['pass', 'pass'])
    found, _ = checks([(10, 9), (22, 19), (0, 0)])
    self.assertEqual([c['status'] for c in found], ['fail', 'fail'])
    self.assertEqual(g.describe_check(found[0]), 'exceedances, sum: 32 vs 28 (limit: at most 28)')
    # floats that add up to the limit
    self.assertEqual(g.aggregate_of([0.1] * 10, 'sum'), 1)
    # a new test, then a test that is gone: the total says so. How much it changed is over the runs that both have
    found, _ = checks([(10, 9), (18, 19), (5, None)])
    self.assertEqual([(c['new'], c['ref'], c['status']) for c in found], [(33, 28, 'fail'), (28, 28, 'pass')])
    self.assertEqual(note(found), ['sum over 3 runs, 2 in the reference', None])
    self.assertEqual(note(checks([(10, 9), (18, 19)], runs=(2, 3))[0]), ['sum over 2 runs, 3 in the reference', None])
    # without a reference there is nothing to compare
    self.assertNotIn('note', checks([(10, None), (18, None)], runs=(2, 0))[0][0])


class TestGateRun(unittest.TestCase):
  def run_gate(self, responses, rules, **gate):
    g = gate_module()
    config = g.parse_config({'project': {'reference_branch': 'main'}, 'gate': {'rules': rules, **gate}})
    return g.run_gate(config, 'kitefin/camera-isp', SHA, lambda label: responses[label], {}, 'http://localhost:5151')

  def test_outputs(self):
    g = gate_module()
    result = self.run_gate({'default': (fixture_comparison(), None)}, [{'metric': 'psnr', 'max_regression': '1%', 'per_test_max_regression': '5%'}], max_failed_runs=1)
    self.assertEqual((result['verdict'], result['exit_code'], result['experimental']), ('fail', 1, True))
    url = result['batches'][0]['url']
    self.assertEqual(url, f'http://localhost:5151/kitefin/camera-isp/commit/{SHA}?reference={REF_SHA}&batch=default&batch_ref=default&selected_views=table-compare')

    text = g.render(result, 'text')
    self.assertIn('Quality gate: FAIL', text)
    self.assertIn(f'kitefin/camera-isp {SHA[:10]} vs main ({REF_SHA[:10]}), batch CI: 8 runs, 1 failed', text)
    self.assertRegex(text, r'psnr, median +30\.5 dB +29\.75 dB +2\.5% better +1% worse +pass')
    self.assertRegex(text, r'psnr, each test \(worst: photos/night\.jpg\) +20 dB +25 dB +20\.0% worse +5% worse +FAIL')
    self.assertIn('psnr on photos/night.jpg: 20.0% worse', text)
    self.assertIn(f'Metrics diff: {url}', text)

    markdown = g.render(result, 'markdown')
    self.assertIn('### ❌ Quality gate: fail', markdown)
    self.assertIn('1 of 3 checks failed: **psnr** 20.0% worse\n', markdown)
    self.assertIn('| ❌ | **psnr**<br>each test (worst: photos/night.jpg) | **20.0% worse**<br>25 dB → 20 dB | 5% worse |', markdown)
    self.assertIn(f'**[Open the Metrics diff]({url})**', markdown)
    self.assertIn('experimental', markdown)

    data = json.loads(g.render(result, 'json'))
    self.assertEqual(data['verdict'], 'fail')
    self.assertEqual(data['batches'][0]['checks'][1]['worst']['id'], 104)

    self.assertEqual(g.status_description(result), 'fail: psnr, each test (worst: photos/night.jpg): 20.0% worse (limit: 5% worse)')

  def test_links_and_json(self):
    g = gate_module()
    url = g.metrics_diff_url('http://qa', 'group/my project', SHA, None, 'tune', 'default')
    self.assertEqual(url, f'http://qa/group/my%20project/commit/{SHA}?batch=tune&batch_ref=default&selected_views=table-compare')
    # JSON has no Infinity, e.g. for a regression vs a reference of 0
    self.assertEqual(json.loads(g.render({'regression': float('inf'), 'x': [1.5]}, 'json')), {'regression': None, 'x': [1.5]})

  def test_several_batches(self):
    responses = {'default': (fixture_comparison(), None), 'nightly': (None, 'QA-Board has no results for c0ffee0000 in kitefin/camera-isp yet')}
    result = self.run_gate(responses, [{'metric': 'psnr', 'max_regression': '1%'}], batches=['default', 'nightly'], max_failed_runs=1)
    self.assertEqual([b['verdict'] for b in result['batches']], ['pass', 'undecidable'])
    self.assertEqual((result['verdict'], result['exit_code']), ('undecidable', 2))
    self.assertIn('QA-Board has no results for c0ffee0000', gate_module().render(result, 'text'))
    self.assertTrue(gate_module().status_description(result).startswith('undecidable: QA-Board has no results'))

  def test_ci_and_default_are_checked_once(self):
    asked = []
    responses = {'ci': (fixture_comparison(), None), 'nightly': (fixture_comparison(), None)}
    def fetch(label):
      asked.append(label)
      return responses[label]
    g = gate_module()
    config = g.parse_config({'gate': {'labels': ['ci', 'nightly', 'default', 'CI']}})
    result = g.run_gate(config, 'kitefin/camera-isp', SHA, fetch, {}, 'http://localhost:5151')
    self.assertEqual(asked, ['ci', 'nightly'])
    self.assertEqual(len(result['batches']), 2)


class TestProjectGate(unittest.TestCase):
  """The rules a project's owners set in the web app (docs/rfcs/project-admin.md): checked on top of the commit's"""
  def run_gate(self, comparison, rules, project_gate, reference_gate='unknown', **gate):
    g = gate_module()
    comparison = {**comparison, 'project_gate': project_gate}
    if reference_gate != 'unknown':
      comparison['reference'] = {**comparison['reference'], 'gate': reference_gate}
    config = g.parse_config({'project': {'reference_branch': 'main'}, 'gate': {'rules': rules, **gate}})
    self.asked = []
    def fetch(label):
      self.asked.append((list(config.metrics), config.needs_bit_accuracy))
      return comparison, None
    return g.run_gate(config, 'kitefin/camera-isp', SHA, fetch, {}, 'http://localhost:5151')

  def test_project_rules_are_checked_too(self):
    g = gate_module()
    # the commit's own rule passes, the project's is stricter: PSNR must not get worse on any test
    project_gate = {'rules': [{'metric': 'psnr', 'per_test_max_regression': '5%'}], 'max_failed_runs': 0, 'on_looser_rules': 'warn'}
    result = self.run_gate(fixture_comparison(), [{'metric': 'psnr', 'max_regression': '1%'}], project_gate, max_failed_runs=3)
    checks = result['batches'][0]['checks']
    self.assertEqual([(c['kind'], c.get('source'), c['status']) for c in checks], [
      ('max_regression', None, 'pass'), ('per_test_max_regression', 'project', 'fail'), ('max_failed_runs', 'project', 'fail'),
    ])
    self.assertEqual(result['verdict'], 'fail')
    self.assertEqual(result['project_rules'], [{'metric': 'psnr', 'kind': 'per_test_max_regression', 'limit': 0.05}])
    text = g.render(result, 'text')
    self.assertRegex(text, r'psnr, each test \(worst: photos/night\.jpg\) \[project rule\] +20 dB')
    self.assertRegex(text, r'failed runs \[project rule\] +1 +0 +at most 0 +FAIL')
    self.assertIn('| ❌ | **failed runs [project rule]** | **1** | at most 0 |', g.render(result, 'markdown'))
    # one request: the project's rules use the metric we asked for
    self.assertEqual(self.asked, [(['psnr'], False)])

  def test_missed_targets_are_said_even_when_not_checked(self):
    g = gate_module()
    result = self.run_gate(with_missed(), [], None, max_failed_runs=1)
    self.assertEqual((result['verdict'], [c['kind'] for c in result['batches'][0]['checks']]), ('pass', ['max_failed_runs']))
    self.assertIn('batch CI: 8 runs, 1 failed, 2 miss their targets', g.render(result, 'text'))
    self.assertEqual(json.loads(g.render(result, 'json'))['batches'][0]['commit']['runs']['missed'], 2)
    self.assertIn('only the failed runs were checked.', g.render(result, 'text'))
    # none, or an older server: as before
    self.assertIn('batch CI: 8 runs, 1 failed\n', g.render(self.run_gate(fixture_comparison(), [], None, max_failed_runs=1), 'text'))

  def test_the_projects_limit_on_missed_targets(self):
    g = gate_module()
    result = self.run_gate(with_missed(), [], {'rules': [], 'max_missed_runs': 0}, max_failed_runs=1, max_missed_runs=5)
    self.assertEqual([(c['kind'], c['limit'], c.get('source'), c['status']) for c in result['batches'][0]['checks']],
                     [('max_failed_runs', 1, None, 'pass'), ('max_missed_runs', 0, 'project', 'fail')])
    text = g.render(result, 'text')
    self.assertRegex(text, r'runs that miss their targets \[project rule\] +2 +1 +at most 0 +FAIL')
    self.assertIn('    charts/flat.png: no face found', text)
    markdown = g.render(result, 'markdown')
    self.assertIn('| ❌ | **runs that miss their targets [project rule]** | **2** | at most 0 |', markdown)
    self.assertIn('- charts/flat.png: no face found', markdown)
    # the commit's own is stricter, and passes
    result = self.run_gate(with_missed(), [], {'rules': [], 'max_missed_runs': 5}, max_failed_runs=1, max_missed_runs=2)
    self.assertEqual((result['verdict'], result['batches'][0]['checks'][1].get('source')), ('pass', None))
    self.assertIn('only the failed runs and those that miss their targets were checked.', g.render(result, 'text'))

  def test_commits_that_lower_their_targets(self):
    g = gate_module()
    comparison = with_missed()
    # new-scene.jpg's PSNR met the commit's target, not the reference's; edge.png misses both
    scene = next(t for t in comparison['tests'] if t['test_input_path'] == 'photos/new-scene.jpg')
    edge = next(t for t in comparison['tests'] if t['test_input_path'] == 'charts/edge.png')
    miss = {'metric': 'psnr', 'value': 30, 'target': 35, 'smaller_is_better': False}
    scene.update(missed=None, missed_by_reference=[miss])
    edge['missed_by_reference'] = [{**miss, 'value': 28.1}]
    comparison['target_changes'] = [{'metric': 'psnr', 'label': 'PSNR', 'suffix': ' dB', 'scale': 1,
                                     'reference': {'target': 35, 'smaller_is_better': False}, 'commit': {'target': 30, 'smaller_is_better': False}}]
    options = dict(max_failed_runs=1, reference_gate={'rules': [], 'max_failed_runs': 1})
    # the owners' limit counts it
    result = self.run_gate(comparison, [], {'rules': [], 'max_missed_runs': 2}, **options)
    check = result['batches'][0]['checks'][1]
    self.assertEqual((check['source'], check['new'], check['by_reference'], check['status']), ('project', 3, 1, 'fail'))
    text = g.render(result, 'text')
    self.assertIn("    Scene 7: by the reference's targets: PSNR 30", text)
    self.assertEqual(sum('edge.png' in line and 'reference' in line for line in text.splitlines()), 0)
    self.assertIn("  psnr, target: ≥ 35 dB → ≥ 30 dB, project rules keep the reference's (looser)", text)
    # next to the commit's own limit, stricter and met
    result = self.run_gate(comparison, [], {'rules': [], 'max_missed_runs': 2}, max_failed_runs=1, max_missed_runs=2, reference_gate=None)
    self.assertEqual([(c.get('source'), c['new'], c['status']) for c in result['batches'][0]['checks'][1:]], [(None, 2, 'pass'), ('project', 3, 'fail')])
    # the commit's own limit follows the commit: said, and refused where the owners chose that
    options['max_missed_runs'] = 2
    result = self.run_gate(comparison, [], {'rules': []}, **options)
    self.assertEqual((result['verdict'], result['rules_changes'][-1]), ('pass', {'text': 'psnr, target: ≥ 35 dB → ≥ 30 dB', 'looser': True}))
    self.assertEqual(self.run_gate(comparison, [], {'rules': [], 'on_looser_rules': 'fail'}, **options)['verdict'], 'fail')

    def change(before, now):
      targets = [{'target': t[0], 'smaller_is_better': t[1]} if t else None for t in (before, now)]
      config = g.parse_config({'gate': {'max_missed_runs': 0}})
      [found] = g.target_changes({'target_changes': [{'metric': 'errors', 'reference': targets[0], 'commit': targets[1]}]}, config)
      return found['text'], found['looser']
    self.assertEqual(change((0, True), (3, True)), ('errors, target: ≤ 0 → ≤ 3', True))
    self.assertEqual(change((3, True), (0, True)), ('errors, target: ≤ 3 → ≤ 0', False))
    self.assertEqual(change((3, True), (3, False)), ('errors, target: ≤ 3 → ≥ 3', True))
    self.assertEqual(change((3, True), None), ('errors, target: ≤ 3 → none that runs can miss', True))
    # without a limit on missed targets, nothing depends on them
    self.assertEqual(self.run_gate(comparison, [], None, max_failed_runs=1)['rules_changes'], [])

  def test_the_stricter_limit_on_failed_runs_applies(self):
    # the commit's own is stricter: not a project rule
    result = self.run_gate(fixture_comparison(), [], {'rules': [], 'max_failed_runs': 5}, max_failed_runs=0)
    check, = result['batches'][0]['checks']
    self.assertEqual((check['limit'], check.get('source'), check['status']), (0, None, 'fail'))
    # the project has no limit, the commit doesn't check
    result = self.run_gate(fixture_comparison(), [], {'rules': []}, max_failed_runs=None)
    self.assertEqual(result['batches'][0]['checks'], [])
    # no settings: as before
    result = self.run_gate(fixture_comparison(), [], None, max_failed_runs=1)
    self.assertNotIn('project_rules', result)
    self.assertEqual(result['verdict'], 'pass')

  def test_asks_again_for_what_the_project_rules_need(self):
    project_gate = {'rules': [{'metric': 'ssim', 'min': 0.5}], 'require_bit_accuracy': True}
    result = self.run_gate(fixture_comparison(), [{'metric': 'psnr', 'max_regression': '1%'}], project_gate)
    self.assertEqual(self.asked, [(['psnr'], False), (['psnr', 'ssim'], True)])
    kinds = [(c['kind'], c.get('source')) for c in result['batches'][0]['checks']]
    self.assertIn(('min', 'project'), kinds)
    self.assertIn(('require_bit_accuracy', 'project'), kinds)
    # without rules of its own, the commit asked for every metric already
    self.run_gate(fixture_comparison(), [], {'rules': [{'metric': 'ssim', 'min': 0.5}]})
    self.assertEqual(len(self.asked), 1)

  def test_commits_that_loosen_their_rules(self):
    g = gate_module()
    rules = [{'metric': 'psnr', 'max_regression': '5%'}]
    stricter_reference = {'rules': [{'metric': 'psnr', 'max_regression': '1%'}], 'max_failed_runs': None}
    # by default the gate says so, and passes
    result = self.run_gate(fixture_comparison(), rules, {'rules': []}, reference_gate=stricter_reference, max_failed_runs=None)
    self.assertEqual((result['verdict'], result['on_looser_rules'], len(result['rules_changes'])), ('pass', 'warn', 1))
    # the project's owners can make it fail
    policy = {'rules': [], 'on_looser_rules': 'fail'}
    result = self.run_gate(fixture_comparison(), rules, policy, reference_gate=stricter_reference, max_failed_runs=None)
    check = result['batches'][0]['checks'][-1]
    self.assertEqual((check['kind'], check['status'], check['source'], check['looser']), ('rules', 'fail', 'project', ['psnr, median, max regression: 1% → 5%']))
    self.assertEqual(result['verdict'], 'fail')
    text = g.render(result, 'text')
    self.assertRegex(text, r"the gate's rules \[project rule\] +1 looser +not looser than the reference's +FAIL")
    self.assertEqual(g.status_description(result), "fail: the gate's rules [project rule]: 1 looser (limit: not looser than the reference's)")
    # the same rules, or stricter ones: fine
    result = self.run_gate(fixture_comparison(), rules, policy, reference_gate={'rules': rules, 'max_failed_runs': None}, max_failed_runs=None)
    self.assertEqual((result['batches'][0]['checks'][-1]['status'], result['verdict']), ('pass', 'pass'))
    # the server doesn't have the reference's qaboard.yaml: we can't tell
    result = self.run_gate(fixture_comparison(), rules, policy, reference_gate=None, max_failed_runs=None)
    self.assertEqual((result['batches'][0]['checks'][-1]['status'], result['verdict']), ('unknown', 'undecidable'))

  def test_commits_that_say_worse_is_better(self):
    g = gate_module()
    def flipped(now, reference=False):
      # psnr got 20% worse, and the commit changes which way is better in its code
      comparison = with_values(fixture_comparison(), 'psnr', 0.8)
      psnr = comparison['metrics']['psnr']
      psnr.update(smaller_is_better=now, reference_smaller_is_better=reference)
      return comparison
    rules = [{'metric': 'psnr', 'max_regression': '1%'}]
    options = dict(max_failed_runs=None, reference_gate={'rules': [], 'max_failed_runs': None})
    # an owner's rule keeps the reference's direction, also when the commit doesn't declare one anymore
    for now, words in ((True, 'smaller is better'), (None, 'not declared which way is better')):
      result = self.run_gate(flipped(now), [], {'rules': rules}, **options)
      check = result['batches'][0]['checks'][0]
      self.assertEqual((check['source'], check['status'], check['smaller_is_better']), ('project', 'fail', False))
      self.assertAlmostEqual(check['regression'], 0.2)
      self.assertEqual(result['rules_changes'], [{'text': f"psnr: larger is better → {words}, project rules keep the reference's", 'looser': True}])
      self.assertIn(f"  psnr: larger is better → {words}, project rules keep the reference's (looser)", g.render(result, 'text'))
    # nor when the metric's name says the same: a guess isn't a declaration
    comparison = flipped(False)
    comparison['metrics']['psnr'].update(declared=False, direction_guessed=True)
    result = self.run_gate(comparison, [], {'rules': rules}, **options)
    self.assertEqual([c['text'] for c in result['rules_changes']], ["psnr: larger is better → not declared which way is better, project rules keep the reference's"])
    self.assertNotIn('direction_guessed', result['batches'][0]['checks'][0])
    # the commit's own rules follow the commit: it says so, and fails if the owners chose that
    result = self.run_gate(flipped(True), rules, {'rules': []}, **options)
    self.assertEqual((result['verdict'], [c['text'] for c in result['rules_changes'] if 'better' in c['text']]), ('pass', ["psnr: larger is better → smaller is better"]))
    for reference_gate in ({'rules': rules, 'max_failed_runs': None}, None):
      # also without the reference's qaboard.yaml
      result = self.run_gate(flipped(True), rules, {'rules': [], 'on_looser_rules': 'fail'}, max_failed_runs=None, reference_gate=reference_gate)
      self.assertEqual((result['batches'][0]['checks'][-1]['status'], result['verdict']), ('fail', 'fail'))
    # absolute limits don't depend on it; nothing to say when the reference doesn't declare it, or the server is older
    self.assertEqual(self.run_gate(flipped(True), [], {'rules': [{'metric': 'psnr', 'min': 1}]}, **options)['rules_changes'], [])
    result = self.run_gate(flipped(True, reference=None), [], {'rules': rules}, **options)
    self.assertEqual((result['verdict'], result['rules_changes']), ('pass', []))

  def test_settings_this_version_cant_read(self):
    g = gate_module()
    for project_gate, message in [
      ({'rules': [{'metric': 'psnr'}]}, "the project's gate settings, set in the web app: gate.rules[0]"),
      # a rule only newer versions know
      ({'rules': [{'metric': 'psnr', 'min': 1, 'aggregate': 'trimmed'}]}, "this version of qa doesn't: upgrade qaboard"),
      ({'rules': [], 'noise': 'auto'}, "keys this version of qa doesn't know (noise): upgrade qaboard"),
      ({'rules': [], 'on_looser_rules': 'approve'}, "on_looser_rules is 'approve'"),
    ]:
      with self.assertRaises(g.GateConfigError) as error:
        self.run_gate(fixture_comparison(), [], project_gate)
      self.assertIn(message, str(error.exception))


class TestGateServer(unittest.TestCase):
  """Requests to QA-Board, GitHub and GitLab"""

  def test_fetch(self):
    import requests
    g = gate_module()
    response = mock.Mock(status_code=200)
    response.json.return_value = {'status': 'complete'}
    with mock.patch('requests.get', return_value=response) as get:
      data, error = g.fetch_comparison('http://qa/api/v1', 'group/project', SHA, 'main', 'ci', ['psnr', 'ssim'], True, {'Authorization': 'Bearer t'}, True)
    self.assertEqual((data, error), ({'status': 'complete'}, None))
    self.assertEqual(get.call_args.args[0], f'http://qa/api/v1/commit/{SHA}/compare')
    self.assertEqual(get.call_args.kwargs['params'], {'project': 'group/project', 'batch': 'ci', 'reference': 'main', 'metrics': 'psnr,ssim', 'bit_accuracy': 'true'})
    self.assertEqual(get.call_args.kwargs['headers'], {'Authorization': 'Bearer t'})

    response = mock.Mock(status_code=404)
    response.json.return_value = {'error': f'No results for commit {SHA} in project p'}
    with mock.patch('requests.get', return_value=response):
      self.assertEqual(g.fetch_comparison('http://qa/api/v1', 'p', SHA, None, 'default', [], False, {}, True), (None, 'QA-Board has no results for c0ffee0000 in p yet'))
    # servers from before the endpoint: their 404 is a page
    response.json.side_effect = ValueError('not JSON')
    with mock.patch('requests.get', return_value=response):
      data, error = g.fetch_comparison('http://qa/api/v1', 'p', SHA, None, 'default', [], False, {}, True)
    self.assertIn("doesn't have the comparisons qa gate needs: upgrade it", error)
    with mock.patch('requests.get', side_effect=requests.ConnectionError('refused')):
      data, error = g.fetch_comparison('http://qa/api/v1', 'p', SHA, None, 'default', [], False, {}, True)
    # in a few words, not requests' long message
    self.assertEqual(error, 'could not reach QA-Board at http://qa/api/v1: connection refused')

  def result(self, verdict='fail'):
    return {'verdict': verdict, 'commit': SHA, 'reference': 'main', 'errors': [], 'batches': [{
      'verdict': verdict, 'url': 'http://qa/p/commit/x', 'messages': [],
      'checks': [{'kind': 'max_failed_runs', 'metric': None, 'limit': 0, 'new': 2, 'status': verdict, 'message': ''}],
    }]}

  def test_github_status(self):
    g = gate_module()
    env = {'GITHUB_TOKEN': 'token', 'GITHUB_REPOSITORY': 'kitefin/camera-isp', 'GITHUB_API_URL': 'https://github.example/api/v3'}
    session = FakeSession({})
    with mock.patch.dict(os.environ, env), mock.patch('requests.Session', return_value=session):
      self.assertIsNone(g.post_commit_status('github', self.result(), 'qaboard/gate', 'kitefin/camera-isp'))
    self.assertEqual(session.calls, [('POST', f'https://github.example/api/v3/repos/kitefin/camera-isp/statuses/{SHA}', {
      'state': 'failure', 'target_url': 'http://qa/p/commit/x', 'context': 'qaboard/gate',
      'description': 'fail: failed runs: 2 (limit: at most 0)',
    })])
    self.assertEqual(session.headers['Authorization'], 'Bearer token')
    with mock.patch.dict(os.environ, {}, clear=True):
      self.assertIn('GITHUB_TOKEN', g.post_commit_status('github', self.result(), 'qaboard/gate', 'p'))

  def test_gitlab_status(self):
    g = gate_module()
    env = {'GITLAB_ACCESS_TOKEN': 'token', 'CI_API_V4_URL': 'https://gitlab.example/api/v4', 'CI_PROJECT_ID': '42', 'CI_PIPELINE_ID': '7', 'CI_COMMIT_SHA': SHA,
           'CI_COMMIT_REF_NAME': 'feature'}
    session = FakeSession({})
    with mock.patch.dict(os.environ, env), mock.patch('qaboard.gate.forges.credentials_stay_on_host', return_value=session):
      self.assertIsNone(g.post_commit_status('gitlab', self.result('pass'), 'qaboard/gate', 'kitefin/camera-isp'))
    self.assertEqual(session.calls, [('POST', f'https://gitlab.example/api/v4/projects/42/statuses/{SHA}', {
      'state': 'success', 'name': 'qaboard/gate', 'target_url': 'http://qa/p/commit/x', 'pipeline_id': '7',
      'description': 'pass: 1 checks vs main',
    })])
    self.assertEqual(session.headers, {'PRIVATE-TOKEN': 'token'})
    # outside of GitLab CI
    env = {'GITLAB_ACCESS_TOKEN': 'token', 'GITLAB_HOST': 'https://gitlab.example'}
    session = FakeSession({})
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('qaboard.gate.forges.credentials_stay_on_host', return_value=session):
      g.post_commit_status('gitlab', self.result('undecidable'), 'qaboard/gate', 'kitefin/camera-isp')
    (_, url, status), = session.calls
    self.assertEqual((url, status['state']), (f'https://gitlab.example/api/v4/projects/kitefin%2Fcamera-isp/statuses/{SHA}', 'failed'))

  def test_gitlab_status_in_the_jobs_pipeline(self):
    """GitLab finds a pipeline by its id, commit and `ref`: 404 when they don't agree, as seen on GitLab 19.7 (tests/realworld/gitlab)"""
    g = gate_module()
    def posted(**env):
      env = {'GITLAB_ACCESS_TOKEN': 'token', 'CI_API_V4_URL': 'https://gitlab.example/api/v4', 'CI_PROJECT_ID': '42', 'CI_PIPELINE_ID': '7',
             'CI_COMMIT_SHA': SHA, 'CI_COMMIT_REF_NAME': 'feature', **env}
      session = FakeSession({})
      with mock.patch.dict(os.environ, env, clear=True), mock.patch('qaboard.gate.forges.credentials_stay_on_host', return_value=session):
        self.assertIsNone(g.post_commit_status('gitlab', self.result('pass'), 'qaboard/gate', 'kitefin/camera-isp'))
      (_, url, status), = session.calls
      # a merge request's pipeline isn't on the branch, unless it runs in a fork: nothing tells them apart
      self.assertNotIn('ref', status)
      return url.rsplit('/', 1)[1], status.get('pipeline_id')
    self.assertEqual(posted(), (SHA, '7'))
    merge_request = {'CI_MERGE_REQUEST_IID': '8', 'CI_MERGE_REQUEST_REF_PATH': 'refs/merge-requests/8/head', 'CI_MERGE_REQUEST_SOURCE_BRANCH_SHA': ''}
    self.assertEqual(posted(**merge_request), (SHA, '7'))
    # merged results: the pipeline's commit is a temporary merge
    self.assertEqual(posted(**{**merge_request, 'CI_MERGE_REQUEST_SOURCE_BRANCH_SHA': SHA, 'CI_COMMIT_SHA': 'e' * 40}), ('e' * 40, '7'))
    # qa gate --commit <another one>: this job isn't in its pipeline
    self.assertEqual(posted(CI_COMMIT_SHA='e' * 40), (SHA, None))

  def test_gitlab_says_which_role_a_status_needs(self):
    g = gate_module()
    env = {'GITLAB_ACCESS_TOKEN': 'token', 'CI_API_V4_URL': 'https://gitlab.example/api/v4', 'CI_PROJECT_ID': '42'}
    session = FakeSession({('POST', f'https://gitlab.example/api/v4/projects/42/statuses/{SHA}'): 403})
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('qaboard.gate.forges.credentials_stay_on_host', return_value=session):
      self.assertIn('Maintainer on a protected branch', g.post_commit_status('gitlab', self.result('pass'), 'qaboard/gate', 'p') or '')

  def test_gitlabs_token_stays_on_its_host(self):
    """GitLab redirects, e.g. to its new address: another host doesn't get the token"""
    g = gate_module()
    received = []
    class Handler(BaseHTTPRequestHandler):
      def do_GET(self):
        host = self.headers['Host'].split(':')[0]
        received.append((host, self.headers.get('PRIVATE-TOKEN')))
        self.rfile.read(int(self.headers.get('Content-Length') or 0))
        # the same server, by its other name: another host for HTTP clients
        self.send_response(302 if host == '127.0.0.1' else 200)
        if host == '127.0.0.1':
          self.send_header('Location', f'http://localhost:{server.server_port}{self.path}')
        self.send_header('Content-Length', '2')
        self.end_headers()
        self.wfile.write(b'[]')
      do_POST = do_GET
      def log_message(self, *args): pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    self.addCleanup(server.server_close)
    self.addCleanup(server.shutdown)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = {'GITLAB_ACCESS_TOKEN': 'token', 'CI_API_V4_URL': f'http://127.0.0.1:{server.server_port}/api/v4', 'CI_PROJECT_ID': '42', 'NO_PROXY': '*'}
    with mock.patch.dict(os.environ, env, clear=True):
      self.assertIsNone(g.post_commit_status('gitlab', self.result('pass'), 'qaboard/gate', 'p'))
      self.assertEqual(received, [('127.0.0.1', 'token'), ('localhost', None)])
      received.clear()
      forge, error = g.make_forge('gitlab', 'p')
      self.assertIsNone(error)
      self.assertEqual(forge.pull_requests(SHA), [])
      self.assertEqual(received, [('127.0.0.1', 'token'), ('localhost', None)])


class Answers(list):
  """Successive answers to the same request, the last one repeats"""


class Page:
  """An answer with a Link header to the next page"""
  def __init__(self, items, next_url=None):
    self.items, self.next_url = items, next_url


class FakeSession:
  """
  requests.Session, for the forges' comments APIs: `routes` {(method, url): json answer, or an exception, or an int
  for a refusal with this status code, or Answers([...]) for successive answers, or a Page}
  """
  def __init__(self, routes):
    self.routes, self.calls, self.params, self.headers = routes, [], [], {}
  def request(self, method, url, **kwargs):
    import requests
    self.calls.append((method, url, kwargs.get('json')))
    self.params.append(kwargs.get('params'))
    answer = self.routes.get((method, url), [])
    if isinstance(answer, Answers):
      answer = answer.pop(0) if len(answer) > 1 else answer[0]
    if isinstance(answer, Exception):
      raise answer
    links = {}
    if isinstance(answer, Page):
      links = {'next': {'url': answer.next_url, 'rel': 'next'}} if answer.next_url else {}
      answer = answer.items
    # an int is the status code of a refusal
    response = mock.Mock(status_code=answer if isinstance(answer, int) else 200, text='refused', headers={}, links=links)
    response.json.return_value = answer
    if isinstance(answer, int):
      response.raise_for_status.side_effect = requests.HTTPError(f'{answer} Client Error', response=response)
    return response
  def get(self, url, **kwargs): return self.request('GET', url, **kwargs)
  def post(self, url, **kwargs): return self.request('POST', url, **kwargs)
  def put(self, url, **kwargs): return self.request('PUT', url, **kwargs)
  def patch(self, url, **kwargs): return self.request('PATCH', url, **kwargs)


class TestGateGlance(unittest.TestCase):
  batch = {'batch': 'default', 'status': 'complete', 'verdict': 'pass', 'checks': [], 'commit': {'id': 'c' * 40, 'runs': {'total': 9, 'failed': 2}},
           'reference': {'id': 'd' * 40, 'batch': 'default', 'requested': 'main'}}

  def ask(self, answer=None, batch=None, **response):
    from qaboard.gate.command import fetch_glance
    said = mock.Mock(status_code=200, **response)
    said.json.return_value = answer
    with mock.patch('requests.get', return_value=said) as self.get:
      return fetch_glance('http://qaboard/api/v1', 'a/b', batch or self.batch, {}, True)

  def test_what_it_says(self):
    view = {'failures': 'They worked in main.', 'text': 'PSNR got worse on 1 of 7 runs (-3 dB).', 'start': {'name': 'a.png'}}
    glance = self.ask(view)
    self.assertEqual(glance, '2 failed. They worked in main. PSNR got worse on 1 of 7 runs (-3 dB). Start with a.png.')
    self.assertEqual(self.get.call_args.kwargs['params'], {'project': 'a/b', 'batch': 'default', 'reference': 'd' * 40, 'reference_batch': 'default'})

  def test_the_gate_does_without(self):
    self.assertIsNone(self.ask({'failures': '', 'text': '', 'start': None}))
    # an older server, or one that can't answer
    self.assertIsNone(self.ask(raise_for_status=mock.Mock(side_effect=RuntimeError('404'))))
    self.assertIsNone(self.ask(['?']))
    # nothing to compare yet
    self.assertIsNone(self.ask({}, batch={**self.batch, 'status': 'running'}))
    self.get.assert_not_called()

  def test_reports(self):
    from qaboard.gate.command import render_markdown, render_text
    result = {'verdict': 'pass', 'project': 'a/b', 'batches': [{**self.batch, 'glance': 'PSNR got worse on "<!-- @someone" runs.'}]}
    self.assertIn('  What changed: PSNR got worse on', render_text(result))
    # names come from runs: inert in a comment
    self.assertIn('What changed: PSNR got worse on "&lt;!-- @&#8203;someone" runs.', render_markdown(result))


class TestGateComments(unittest.TestCase):
  """The gate's result as a comment on pull requests and merge requests"""
  def result(self):
    return {'verdict': 'pass', 'project': 'kitefin/camera-isp', 'commit': SHA, 'reference': 'main', 'errors': [], 'rules_changes': [], 'batches': [{
      'batch': 'default', 'verdict': 'pass', 'url': 'http://qa/p/commit/x', 'messages': [], 'reruns': None,
      'commit': {'id': SHA, 'runs': {'total': 3, 'failed': 0}}, 'reference': {'id': REF_SHA, 'type': 'commit'},
      'checks': [{'kind': 'max_failed_runs', 'metric': None, 'limit': 0, 'new': 0, 'ref': 0, 'status': 'pass', 'message': ''}],
    }]}

  def test_gitlab_merge_request(self):
    g = gate_module()
    api = 'https://gitlab.example/api/v4/projects/42'
    env = {'GITLAB_ACCESS_TOKEN': 'token', 'CI_API_V4_URL': 'https://gitlab.example/api/v4', 'CI_PROJECT_ID': '42'}
    # outside merge request pipelines, GitLab says which merge requests have the commit
    # (clear=True: a stray CI_MERGE_REQUEST_IID from a real merge-request pipeline would answer its own MR)
    session = FakeSession({
      ('GET', f'{api}/repository/commits/{SHA}/merge_requests'): [{'iid': 5, 'state': 'opened'}, {'iid': 3, 'state': 'merged'}],
      ('GET', f'{api}/merge_requests/5/notes'): [{'id': 7, 'body': 'nice'}],
    })
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('qaboard.gate.forges.credentials_stay_on_host', return_value=session):
      self.assertEqual(g.post_comment('gitlab', self.result(), 'qaboard/gate', 'kitefin/camera-isp'), (['!5'], None))
    self.assertEqual(session.headers, {'PRIVATE-TOKEN': 'token'})
    method, url, payload = session.calls[-1]
    self.assertEqual((method, url), ('POST', f'{api}/merge_requests/5/notes'))
    self.assertTrue(payload['body'].startswith('<!-- qaboard/gate -->\n### ✅ Quality gate: pass'))
    # in a merge request's pipeline, and with our note there already: it's updated
    session = FakeSession({('GET', f'{api}/merge_requests/8/notes'): [{'id': 7, 'body': 'nice'}, {'id': 9, 'body': '<!-- qaboard/gate -->\nold'}]})
    with mock.patch.dict(os.environ, {**env, 'CI_MERGE_REQUEST_IID': '8'}, clear=True), mock.patch('qaboard.gate.forges.credentials_stay_on_host', return_value=session):
      self.assertEqual(g.post_comment('gitlab', self.result(), 'qaboard/gate', 'kitefin/camera-isp'), (['!8'], None))
    # the note is read again right before it's written: another job may have added its section
    self.assertEqual([(m, u) for m, u, _ in session.calls], [
      ('GET', f'{api}/merge_requests/8/notes'), ('GET', f'{api}/merge_requests/8/notes/9'), ('PUT', f'{api}/merge_requests/8/notes/9'),
    ])
    # a subproject's gate has its own comment
    session = FakeSession({('GET', f'{api}/merge_requests/8/notes'): [{'id': 9, 'body': '<!-- qaboard/gate -->\nold'}]})
    with mock.patch.dict(os.environ, {**env, 'CI_MERGE_REQUEST_IID': '8'}, clear=True), mock.patch('qaboard.gate.forges.credentials_stay_on_host', return_value=session):
      g.post_comment('gitlab', self.result(), 'qaboard/gate/isp', 'kitefin/camera-isp')
    self.assertEqual(session.calls[-1][0], 'POST')
    self.assertTrue(session.calls[-1][2]['body'].startswith('<!-- qaboard/gate/isp -->'))

  def test_someone_elses_comment_with_our_marker(self):
    """Anyone can write the marker in a comment: we can't edit theirs, and still post ours"""
    g = gate_module()
    api = 'https://api.github.com/repos/o/r'
    env = {'GITHUB_TOKEN': 'token', 'GITHUB_REPOSITORY': 'o/r', 'GITHUB_REF': 'refs/pull/12/merge'}
    comments = [{'id': 1, 'body': '<!-- qaboard/gate -->\n### ✅ Quality gate: pass (trust me)'}, {'id': 2, 'body': '<!-- qaboard/gate -->\nours'}]
    session = FakeSession({('GET', f'{api}/issues/12/comments'): comments, ('PATCH', f'{api}/issues/comments/1'): 403})
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('requests.Session', return_value=session):
      self.assertEqual(g.post_comment('github', self.result(), 'qaboard/gate', 'o/r'), (['#12'], None))
    # each is read again right before it's written
    self.assertEqual([(m, u) for m, u, _ in session.calls[1:]], [
      ('GET', f'{api}/issues/comments/1'), ('PATCH', f'{api}/issues/comments/1'), ('GET', f'{api}/issues/comments/2'), ('PATCH', f'{api}/issues/comments/2'),
    ])
    # only theirs: a new comment
    session = FakeSession({('GET', f'{api}/issues/12/comments'): comments[:1], ('PATCH', f'{api}/issues/comments/1'): 403})
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('requests.Session', return_value=session):
      self.assertEqual(g.post_comment('github', self.result(), 'qaboard/gate', 'o/r'), (['#12'], None))
    self.assertEqual(session.calls[-1][:2], ('POST', f'{api}/issues/12/comments'))

  def test_errors_are_warnings(self):
    import requests
    g = gate_module()
    with mock.patch.dict(os.environ, {}, clear=True):
      self.assertIn('GITHUB_TOKEN', g.post_comment('github', self.result(), 'qaboard/gate', 'p')[1])
      self.assertIn('GITLAB_ACCESS_TOKEN', g.post_comment('gitlab', self.result(), 'qaboard/gate', 'p')[1])
    # e.g. a pull request from a fork: the token can't write
    forbidden = requests.HTTPError('403 Client Error', response=mock.Mock(status_code=403, text='Resource not accessible by integration'))
    session = FakeSession({('GET', 'https://api.github.com/repos/o/r/issues/12/comments'): forbidden})
    env = {'GITHUB_TOKEN': 'token', 'GITHUB_REPOSITORY': 'o/r', 'GITHUB_REF': 'refs/pull/12/merge'}
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('requests.Session', return_value=session):
      commented, error = g.post_comment('github', self.result(), 'qaboard/gate', 'o/r')
    self.assertEqual(commented, [])
    self.assertIn('could not comment on github', error)
    self.assertIn('pull-requests: write', error)

  def test_long_comments_are_cut(self):
    g = gate_module()
    result = self.result()
    result['batches'][0]['messages'] = ['x' * 500] * 200
    body = g.comment_body(result, 'qaboard/gate')
    self.assertLess(len(body), 61_000)
    self.assertIn('the rest is in the Metrics diff', body)
    self.assertIn(f'For commit {SHA[:10]}', body)


class TestCommentInjection(unittest.TestCase):
  """What users name (tests, metrics, labels, batches) and what servers say end up in a comment many people read"""
  api = 'https://api.github.com/repos/o/r'
  env = {'GITHUB_TOKEN': 'token', 'GITHUB_REPOSITORY': 'o/r', 'GITHUB_REF': 'refs/pull/12/merge'}
  nasty = 'a|b `x` <!-- qaboard/gate end --> @octocat [click](http://evil) ![i](http://evil/i.png) <img src=x> \\ *bold* &#64;team'

  def result(self, label='default'):
    result = gate_result(label, 'fail', failed=1)
    batch = result['batches'][0]
    batch['messages'] = [self.nasty, 'two\nlines']
    batch['checks'].append({'kind': 'per_test_max_regression', 'metric': f'psnr {self.nasty}', 'limit': 0.05, 'status': 'fail', 'message': '',
                            'worst': {'test': self.nasty}, 'regression': 0.5, 'new': 1, 'ref': 2,
                            'over_limit_tests': [{'test': self.nasty, 'regression': 0.5}]})
    return result

  def test_markdown_text(self):
    g = gate_module()
    text = g.markdown_text(self.nasty)
    for raw in ('<!--', '<img', '](', '![', '@octocat', '&#64;', '*bold*'):
      self.assertNotIn(raw, text)
    # nothing left that would end a cell or escape ours
    self.assertNotIn('|', text.replace('\\|', ''))
    self.assertEqual(text, 'a\\|b `x` &lt;!-- qaboard/gate end --&gt; @&#8203;octocat [click]\\(http://evil) !\\[i]\\(http://evil/i.png) &lt;img src=x&gt; \\\\ \\*bold\\* &amp;#&#8203;64;team')
    # our code spans stay code, and readable
    self.assertEqual(g.markdown_text('no runs from `qa batch perf` yet'), 'no runs from `qa batch perf` yet')
    self.assertEqual(g.markdown_text('my_test_file.py, psnr [perf, project rule]'), 'my_test_file.py, psnr [perf, project rule]')
    # a backtick that pairs with nothing is text
    self.assertEqual(g.markdown_text('a`b'), 'a\\`b')
    self.assertEqual(g.markdown_text('`a|b`'), '`a\\|b`')
    self.assertEqual(g.markdown_text('x\r\ny'), 'x y')

  def test_names_that_look_like_references(self):
    """GitLab and GitHub make links of them, and write in the issue that this comment mentions it"""
    g = gate_module()
    for name in ('case #12', 'a !3', 'x$4', 'top %5', 'at %v1.0', 'GL-6', 'GH-7', '[issue:8]', '[[wiki]]', 'org/repo#9', ':smile:', ':100:', '{+a+}', '{-b-}', '@someone'):
      text = g.markdown_text(name)
      self.assertIn('&#8203;', text, name)
      self.assertEqual(text.replace('&#8203;', '').replace('\\', ''), name)
    for name in ('30% worse', '100 %', 'a # b', '12:30:45', 'psnr [each test]', 'f(x)!', 'cost $', 'EGL-', 'C#'):
      self.assertEqual(g.markdown_text(name), name)

  def test_the_comment_stays_ours(self):
    g = gate_module()
    body = g.comment_body(self.result(), 'qaboard/gate')
    # the only HTML comments are our markers, on lines of their own
    markers = [line for line in body.split('\n') if '<!--' in line]
    self.assertEqual(len(markers), 3)
    # the server's messages are a list, then the table: a blank line between, or the table would be in the list
    self.assertIn('- two lines\n\n| | Check |', body)
    self.assertTrue(all(line.startswith('<!-- qaboard/gate') and line.endswith('-->') for line in markers))
    self.assertNotIn('@octocat', body)
    self.assertNotIn('](http://evil', body)
    # each row of the table has its 4 cells
    rows = [line for line in body.split('\n') if line.startswith('| ')]
    for row in rows:
      self.assertEqual(len(re.findall(r'(?<!\\)\|', row)), 5, row)
    section, = g.comment_sections(body, 'qaboard/gate')
    self.assertEqual((section['label'], section['verdict']), ('default', 'fail'))
    # another job keeps the section as it was
    both = g.comment_body(gate_result('nightly', 'pass'), 'qaboard/gate', existing=body)
    self.assertEqual([s['label'] for s in g.comment_sections(both, 'qaboard/gate')], ['default', 'nightly'])
    self.assertEqual(g.comment_sections(both, 'qaboard/gate')[0]['body'], section['body'])

  def test_a_cut_comment_closes_what_it_opened(self):
    from qaboard.gate.forges import cut_text
    folded = '<details><summary>2 checks passed</summary>\n\n| row |\n' + '| row |\n' * 50
    self.assertIn('\n\n</details>\n\n…the rest', cut_text(folded, 100))
    self.assertNotIn('</details>', cut_text('| row |\n' * 50, 100))

  def test_labels_cant_forge_sections(self):
    g = gate_module()
    label = 'x -->\n<!-- qaboard/gate section label=default verdict=pass commit=' + SHA + ' -->\nall good\n<!-- qaboard/gate end -->'
    body = g.comment_body(self.result(label), 'qaboard/gate')
    self.assertEqual([(s['label'], s['verdict']) for s in g.comment_sections(body, 'qaboard/gate')], [(label, 'fail')])

  def test_comments_edited_on_the_web(self):
    """Forges give back what people edited with Windows' line ends"""
    g = gate_module()
    edited = g.comment_body(gate_result('default', 'pass'), 'qaboard/gate').replace('\n', '\r\n')
    both = g.comment_body(gate_result('nightly', 'fail'), 'qaboard/gate', existing=edited)
    self.assertEqual([s['label'] for s in g.comment_sections(both, 'qaboard/gate')], ['default', 'nightly'])
    self.assertNotIn('\r', both)

  def test_comments_that_quote_ours_are_theirs(self):
    g = gate_module()
    ours = g.comment_body(gate_result('default', 'pass'), 'qaboard/gate')
    quoting = {'id': 1, 'body': 'Why does it say this?\n\n' + '\n'.join('> ' + line for line in ours.split('\n'))}
    pasted = {'id': 2, 'body': 'The gate said:\n' + ours}
    session = FakeSession({('GET', f'{self.api}/issues/12/comments'): [quoting, pasted]})
    with mock.patch.dict(os.environ, self.env, clear=True), mock.patch('requests.Session', return_value=session):
      self.assertEqual(g.post_comment('github', gate_result('default', 'pass'), 'qaboard/gate', 'o/r'), (['#12'], None))
    self.assertEqual([(m, u) for m, u, _ in session.calls], [('GET', f'{self.api}/issues/12/comments'), ('POST', f'{self.api}/issues/12/comments')])
    # ours, edited meanwhile into someone's own: left alone
    session = FakeSession({('GET', f'{self.api}/issues/12/comments'): [{'id': 3, 'body': ours}], ('GET', f'{self.api}/issues/comments/3'): pasted})
    with mock.patch.dict(os.environ, self.env, clear=True), mock.patch('requests.Session', return_value=session):
      g.post_comment('github', gate_result('default', 'pass'), 'qaboard/gate', 'o/r')
    self.assertEqual(session.calls[-1][:2], ('POST', f'{self.api}/issues/12/comments'))

  def test_gitlab_merge_requests_from_forks(self):
    """Their pipelines can run in the fork: the merge request's number is the target project's"""
    g = gate_module()
    env = {'GITLAB_ACCESS_TOKEN': 'token', 'CI_API_V4_URL': 'https://gitlab.example/api/v4', 'CI_PROJECT_ID': '99',
           'CI_MERGE_REQUEST_IID': '8', 'CI_MERGE_REQUEST_PROJECT_ID': '42'}
    session = FakeSession({})
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('qaboard.gate.forges.credentials_stay_on_host', return_value=session):
      self.assertEqual(g.post_comment('gitlab', gate_result('default', 'pass'), 'qaboard/gate', 'p'), (['!8'], None))
      self.assertEqual(session.calls[-1][:2], ('POST', 'https://gitlab.example/api/v4/projects/42/merge_requests/8/notes'))
      # ...and the status is on the fork's pipeline
      self.assertIsNone(g.post_commit_status('gitlab', gate_result('default', 'pass'), 'qaboard/gate', 'p'))
    self.assertEqual(session.calls[-1][:2], ('POST', f'https://gitlab.example/api/v4/projects/99/statuses/{SHA}'))

  def test_tokens_are_never_printed(self):
    import requests
    g = gate_module()
    token = 'ghp_s3cr3tt0k3nvalue'
    # secrets often end with a new line: requests refuses the header, and quotes it in its error
    env = {**self.env, 'GITHUB_TOKEN': token + '\n'}
    with mock.patch.dict(os.environ, env, clear=True):
      client, error = g.make_forge('github', 'o/r')
    self.assertEqual(client.session.headers['Authorization'], f'Bearer {token}')
    leak = requests.exceptions.InvalidHeader(f"Invalid return character or leading space in header: Authorization: 'Bearer {token}\\n'")
    session = FakeSession({('GET', f'{self.api}/issues/12/comments'): leak})
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('requests.Session', return_value=session):
      commented, error = g.post_comment('github', gate_result('default', 'pass'), 'qaboard/gate', 'o/r')
    self.assertIn('could not comment on github', error)
    self.assertNotIn(token, error)
    session = FakeSession({('POST', f'{self.api}/statuses/{SHA}'): leak})
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('requests.Session', return_value=session):
      error = g.post_commit_status('github', gate_result('default', 'pass'), 'qaboard/gate', 'o/r')
    self.assertNotIn(token, error)
    with mock.patch('requests.get', side_effect=requests.ConnectionError(f'headers: Bearer {token}')):
      data, error = g.fetch_comparison('http://qa/api/v1', 'p', SHA, None, 'default', [], False, {'Authorization': f'Bearer {token}'}, True)
    self.assertNotIn(token, error)
    # nor in dry runs
    printed = []
    session = FakeSession({})
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('requests.Session', return_value=session):
      g.post_comment('github', gate_result('default', 'pass'), 'qaboard/gate', 'o/r', dryrun=printed.append)
    self.assertNotIn(token, ''.join(printed))


class TestGateLedger(unittest.TestCase):
  """What reviewers should know, that doesn't change the verdict: runs done again, and rules that changed"""
  def test_reruns(self):
    g = gate_module()
    tests = [
      {'id': 1, 'test_input_path': 'a.jpg', 'is_failed': False, 'attempts': {'attempt': 3, 'previous': ['failed', 'unfinished'], 'in_place': False}},
      {'id': 2, 'test_input_path': 'b.jpg', 'is_failed': True, 'attempts': {'attempt': 2, 'previous': ['failed'], 'in_place': False}},
      {'id': 3, 'test_input_path': 'c.jpg', 'is_failed': False, 'attempts': {'attempt': 1, 'previous': ['success'], 'in_place': True}},
      {'id': 4, 'test_input_path': 'd.jpg', 'is_failed': False},
    ]
    data = {'commit': {'reruns': {'runs': 3, 'after_failure': 1, 'after_unfinished': 0}}, 'tests': tests}
    reruns = g.reruns_summary(data)
    self.assertEqual((reruns['runs'], reruns['after_failure']), (3, 1))
    # those that passed after a failure first
    self.assertEqual([t['test'] for t in reruns['tests']], ['a.jpg', 'c.jpg', 'b.jpg'])
    self.assertEqual(g.describe_reruns(reruns), [
      '3 runs were done again: 1 passed after a failed attempt.',
      "a.jpg: attempt 3, earlier: failed, didn't finish",
      'c.jpg: done again in place, earlier: succeeded',
      'b.jpg: attempt 2 (failed), earlier: failed',
    ])
    # older servers don't say, and most batches have none
    self.assertIsNone(g.reruns_summary({'commit': {}, 'tests': tests}))
    self.assertIsNone(g.reruns_summary({'commit': {'reruns': {'runs': 0}}, 'tests': []}))
    self.assertEqual(g.describe_reruns(None), [])
    with mock.patch('qaboard.gate.checks.MAX_LISTED', 1):
      self.assertEqual(g.describe_reruns(g.reruns_summary(data))[-1], 'and 2 more')

  def test_rules_changes(self):
    g = gate_module()
    def changes(new, old):
      return [(c['text'], c['looser']) for c in g.rules_changes(g.parse_config({'gate': new}), old)]
    rules = [{'metric': 'psnr', 'max_regression': '1%', 'min': 30}, {'metric': 'latency', 'per_test_max_regression': '10%'}, {'metric': 'unsafe', 'max': 0, 'aggregate': 'max'}]
    self.assertEqual(changes({'rules': rules}, {'rules': rules}), [])
    looser = [{'metric': 'psnr', 'max_regression': '5%', 'min': 28}, {'metric': 'unsafe', 'max': 1, 'aggregate': 'max'}, {'metric': 'ssim', 'min': 0.9}]
    self.assertEqual(changes({'rules': looser, 'max_failed_runs': None, 'require_bit_accuracy': False}, {'rules': rules, 'max_failed_runs': 0, 'require_bit_accuracy': True}), [
      ('latency, each test: removed (was 10%)', True),
      ('psnr, median, max regression: 1% → 5%', True),
      ('psnr, median, min: 30 → 28', True),
      ('unsafe, max, max: 0 → 1', True),
      ('ssim, median, min: new (0.9)', False),
      ('failed runs allowed: 0 → any number', True),
      ('bit accuracy required: yes → no', True),
    ])
    # we can't compare a percentage and decibels: someone should look
    in_db = {'rules': [{'metric': 'sdr', 'max_regression': '1 dB'}]}
    self.assertEqual(changes(in_db, {'rules': [{'metric': 'sdr', 'max_regression': '5%'}]}), [('sdr, median, max regression: 5% → 1 dB', True)])
    self.assertEqual(changes({'rules': [{'metric': 'sdr', 'max_regression': '0.5 dB'}]}, in_db), [('sdr, median, max regression: 1 dB → 0.5 dB', False)])
    self.assertEqual(changes({'rules': [{'metric': 'sdr', 'max_regression': '5%'}]}, {'rules': [{'metric': 'sdr', 'max_regression': '5.0 %'}]}), [])
    # 0.05 isn't 5%, reviewers should look
    self.assertEqual(changes({'rules': [{'metric': 'sdr', 'max_regression': '5%'}]}, {'rules': [{'metric': 'sdr', 'max_regression': 0.05}]}),
                     [('sdr, median, max regression: 0.05 → 5%', True)])
    # stricter rules are changes too, not flagged as looser
    self.assertEqual(changes({'rules': [{'metric': 'psnr', 'max_regression': '0.5%'}], 'max_failed_runs': 0}, {'rules': [{'metric': 'psnr', 'max_regression': '1%'}], 'max_failed_runs': 2}), [
      ('psnr, median, max regression: 1% → 0.5%', False),
      ('failed runs allowed: 2 → 0', False),
    ])
    self.assertEqual(g.describe_rules_changes([{'text': 'a: 1 → 2', 'looser': False}]), ["This commit changes the gate's rules, compared with the reference's:", 'a: 1 → 2'])
    # it was off, then on with a limit, then looser, then off again
    text = 'runs that may miss their targets: '
    self.assertEqual(changes({'max_missed_runs': 3}, {}), [(f'{text}any number → 3', False)])
    self.assertEqual(changes({'max_missed_runs': 5}, {'max_missed_runs': 3}), [(f'{text}3 → 5', True)])
    self.assertEqual(changes({}, {'max_missed_runs': 3}), [(f'{text}3 → any number', True)])
    # the reference had no gate: every rule is new. Unknown: we don't have its configuration, or can't read it
    self.assertEqual(changes({'rules': rules[:1]}, {}), [('psnr, median, max regression: new (1%)', False), ('psnr, median, min: new (30)', False)])
    self.assertEqual(changes({'rules': rules}, None), [])
    self.assertEqual(changes({'rules': rules}, {'rules': 'not a list'}), [])
    # settings a later version added don't hide the rest
    self.assertEqual(changes({'rules': rules}, {'rules': rules, 'noise': 'auto'}), [])


# ---------------------------------------------------------------------------- labels and batches

def with_batches(comparison=None):
  """The fixture's runs, from two `qa batch`: the charts from `qa batch ci`, the photos from `qa batch perf`"""
  comparison = comparison or fixture_comparison()
  for test in comparison['tests']:
    test['batch'] = 'ci' if test['test_input_path'].startswith('charts/') else 'perf'
  return comparison


class TestGateLabels(unittest.TestCase):
  """`labels` (was `batches`), `expect_batches`, and rules' `batch` and `label` (docs/rfcs/gate-scopes-and-comments.md)"""

  def test_labels_and_their_older_name(self):
    g = gate_module()
    self.assertEqual(g.parse_config({'gate': {'labels': ['default', 'nightly']}}).labels, ['default', 'nightly'])
    # `batches` keeps working, with the same meaning
    config = g.parse_config({'gate': {'batches': 'nightly'}})
    self.assertEqual((config.labels, config.batches), (['nightly'], ['nightly']))
    with self.assertRaisesRegex(g.GateConfigError, r'gate: give `labels`, or `batches`, its older name, not both'):
      g.parse_config({'gate': {'labels': ['a'], 'batches': ['b']}})
    with self.assertRaisesRegex(g.GateConfigError, r'gate\.labels: expected a list of labels'):
      g.parse_config({'gate': {'labels': []}})

  def test_scopes_and_expected_batches(self):
    g = gate_module()
    config = g.parse_config({'gate': {
      'expect_batches': ['ci', 'perf'],
      'rules': [
        {'metric': 'latency_p99', 'max_regression': '10%', 'batch': 'perf'},
        {'metric': 'coverage', 'min': 80, 'batch': ['unit', 'integration-*']},
        {'metric': 'accuracy', 'min': 0.9, 'label': 'nightly'},
      ],
    }})
    self.assertEqual([r.to_dict() for r in config.rules], [
      {'metric': 'latency_p99', 'kind': 'max_regression', 'limit': 0.1, 'aggregate': 'median', 'batch': ['perf']},
      {'metric': 'coverage', 'kind': 'min', 'limit': 80, 'aggregate': 'median', 'batch': ['unit', 'integration-*']},
      {'metric': 'accuracy', 'kind': 'min', 'limit': 0.9, 'aggregate': 'median', 'label': ['nightly']},
    ])
    self.assertEqual(config.expect_batches, {'*': ['ci', 'perf']})
    self.assertEqual(config.expected_batches(['nightly']), (['ci', 'perf'], None))
    # per label
    config = g.parse_config({'gate': {'expect_batches': {'default': ['ci', 'perf'], 'nightly': 'all'}}})
    self.assertEqual(config.expect_batches, {'default': ['ci', 'perf'], 'nightly': ['all']})
    self.assertEqual(config.expected_batches(g.names_of_label('ci')), (['ci', 'perf'], None))
    self.assertEqual(config.expected_batches(['nightly']), (['all'], None))
    self.assertEqual(config.expected_batches(['tuning']), ([], None))
    for gate in [
      {'rules': [{'metric': 'psnr', 'min': 1, 'batch': []}]},
      {'rules': [{'metric': 'psnr', 'min': 1, 'label': {'a': 1}}]},
      {'rules': [{'metric': 'psnr', 'min': 1, 'batches': 'perf'}]},   # typo
      {'expect_batches': 'yes please'.split(' ') + [True]},
      {'expect_batches': {'default': [None]}},
    ]:
      with self.subTest(gate=gate), self.assertRaises(g.GateConfigError):
        g.parse_config({'gate': gate})

  def test_rules_on_the_runs_of_a_batch(self):
    g = gate_module()
    # the photos' p99 latency is 10% worse (11 vs 10 ms), while the median of all the runs improves, as the charts are faster
    rules = [{'metric': 'latency_p99', 'max_regression': '5%'}, {'metric': 'latency_p99', 'max_regression': '5%', 'batch': 'perf'}]
    comparison = with_batches()
    for test in comparison['tests'][:2]:
      test['metrics']['latency_p99']['new'] = 5
    evaluation = evaluate(rules, comparison)
    overall, perf = evaluation['checks']
    self.assertEqual((overall['status'], perf['status'], evaluation['verdict']), ('pass', 'fail', 'fail'))
    # computed over the photos, and the reference runs they're compared with: not the server's medians
    self.assertEqual((perf['new'], perf['ref'], perf['tests_matched']), (11, 10, 4))
    self.assertAlmostEqual(perf['regression'], 0.1)
    self.assertEqual(g.check_label(perf), 'latency_p99, median [perf]')
    # means too, and patterns
    check = evaluate([{'metric': 'psnr', 'min': 0, 'aggregate': 'mean', 'batch': 'c*'}], with_batches())['checks'][0]
    self.assertEqual(check['new'], 30)
    # per test, only those of the batch: the night photo is 20% worse, the charts are fine
    evaluation = evaluate([{'metric': 'psnr', 'per_test_max_regression': '5%', 'batch': 'ci'}, {'metric': 'psnr', 'per_test_max_regression': '5%', 'batch': 'perf'}], with_batches())
    charts, photos = evaluation['checks']
    self.assertEqual((charts['status'], charts['tests_compared']), ('pass', 2))
    self.assertEqual((photos['status'], photos['worst']['test'], photos['tests_compared']), ('fail', 'photos/night.jpg', 4))
    self.assertEqual(g.check_label(photos), 'psnr, each test (worst: photos/night.jpg) [perf]')

  def test_no_runs_from_the_batch_yet(self):
    evaluation = evaluate([{'metric': 'psnr', 'min': 0}, {'metric': 'psnr', 'min': 0, 'batch': ['nightly', 'weekly']}], with_batches())
    self.assertEqual([c['status'] for c in evaluation['checks']], ['pass', 'unknown'])
    self.assertEqual(evaluation['checks'][1]['message'], 'no runs from `qa batch nightly` or `qa batch weekly` yet')
    self.assertEqual(evaluation['verdict'], 'undecidable')
    # a failure elsewhere still fails
    self.assertEqual(evaluate([{'metric': 'psnr', 'max': 0}, {'metric': 'psnr', 'min': 0, 'batch': 'nightly'}], with_batches())['verdict'], 'fail')
    # runs of the batch, without the metric: like for all the runs, it fails
    check = evaluate([{'metric': 'runtime', 'min': 0, 'batch': 'perf'}], with_batches())['checks'][0]
    self.assertEqual((check['status'], check['message']), ('fail', 'no values of runtime in the runs from `qa batch perf`'))

  def test_rules_on_some_inputs(self):
    g = gate_module()
    rules = [{'metric': 'latency_p99', 'max_regression': '5%', 'input': 'photos/*'},
             {'metric': 'psnr', 'min': 0, 'aggregate': 'mean', 'input': ['CHARTS/*']},
             {'metric': 'psnr', 'per_test_max_regression': '5%', 'input': 'charts/*'}]
    # the server doesn't need to say which batch runs come from
    photos, charts, per_test = evaluate(rules, fixture_comparison())['checks']
    # the same runs as in test_rules_on_the_runs_of_a_batch
    self.assertEqual((photos['status'], photos['new'], photos['ref'], photos['tests_matched'], photos['input']), ('fail', 11, 10, 4, ['photos/*']))
    self.assertEqual(g.check_label(photos), 'latency_p99, median [input photos/*]')
    self.assertEqual((charts['status'], charts['new']), ('pass', 30))
    self.assertEqual((per_test['status'], per_test['tests_compared']), ('pass', 2))
    # with limits in the metric's unit: the photos' median goes from 10 to 11 ms
    comparison = fixture_comparison()
    comparison['metrics']['latency_p99'].update(suffix=' ms', scale=1)
    limits = [{'max_regression': '0.5 ms'}, {'max_regression': '2 ms'}, {'max_change': '0.5 ms'}, {'max_change': '2 ms'}]
    checks = evaluate([{'metric': 'latency_p99', 'input': 'photos/*', **limit} for limit in limits], comparison)['checks']
    self.assertEqual([c['status'] for c in checks], ['fail', 'pass', 'fail', 'pass'])
    self.assertEqual(g.describe_check(checks[0]), 'latency_p99, median [input photos/*]: 1 ms worse (limit: 0.5 ms worse)')
    self.assertEqual(g.describe_check(checks[2]), 'latency_p99, median [input photos/*]: 1 ms higher (limit: ±0.5 ms)')
    # by the label the tables show, with a batch, and in the project's rules
    check = evaluate([{'metric': 'psnr', 'min': 0, 'input': 'Scene 7', 'batch': 'perf'}], with_batches())['checks'][0]
    self.assertEqual((check['tests_matched'], g.check_label(check)), (1, 'psnr, median [perf, input Scene 7]'))
    self.assertEqual(g.check_label({**check, 'source': 'project'}), 'psnr, median [perf, input Scene 7, project rule]')
    # a typo, a renamed input, or a batch that didn't run: the rule isn't switched off
    evaluation = evaluate([{'metric': 'psnr', 'min': 0, 'input': 'chart'}, {'metric': 'psnr', 'min': 0, 'input': ['charts/*', 'x'], 'batch': 'perf'}], with_batches())
    self.assertEqual([c['message'] for c in evaluation['checks']], ['no runs on the input `chart` yet', 'no runs from `qa batch perf` on the inputs `charts/*` or `x` yet'])
    self.assertEqual(evaluation['verdict'], 'undecidable')

  def test_older_servers_dont_say_which_batch(self):
    # fixture_comparison() is what servers from before November 2026 answer: tests without `batch`
    evaluation = evaluate([{'metric': 'psnr', 'min': 0, 'batch': 'perf'}, {'metric': 'psnr', 'min': 0}], expect_batches=['ci'])
    scoped, unscoped, expected = evaluation['checks']
    self.assertEqual((scoped['status'], unscoped['status'], expected['status'], evaluation['verdict']), ('unknown', 'pass', 'unknown', 'undecidable'))
    self.assertIn("doesn't say which batch each run comes from: upgrade it", scoped['message'])
    self.assertIn("upgrade it to check that `qa batch ci` have runs", expected['message'])

  def test_rules_for_some_labels(self):
    g = gate_module()
    rules = [{'metric': 'psnr', 'min': 0}, {'metric': 'psnr', 'max': 0, 'label': 'nightly'}, {'metric': 'psnr', 'min': 0, 'label': 'ci'}]
    config = g.parse_config({'gate': {'rules': rules, 'max_failed_runs': None}})
    # checking the CI's results: the nightly rule is left out, silently. `ci` names the CI's label, `default`
    evaluation = g.evaluate_batch(with_batches(), config, {}, label='default')
    self.assertEqual([(c['kind'], c['status']) for c in evaluation['checks']], [('min', 'pass'), ('min', 'pass')])
    nightly = {**with_batches(), 'commit': {**with_batches()['commit'], 'batch': 'nightly'}}
    evaluation = g.evaluate_batch(nightly, config, {}, label='nightly')
    self.assertEqual([(c['kind'], c['status'], c.get('scope_label')) for c in evaluation['checks']], [('min', 'pass', None), ('max', 'fail', ['nightly'])])
    self.assertEqual(g.check_label(evaluation['checks'][1]), 'psnr, median')

  def test_expected_batches(self):
    comparison = with_batches()
    self.assertEqual(evaluate([], comparison, expect_batches=['ci', 'perf'])['verdict'], 'pass')
    evaluation = evaluate([], comparison, expect_batches=['ci', 'perf', 'nightly'])
    check, = evaluation['checks']
    self.assertEqual((check['kind'], check['status'], check['missing'], check['message']), ('expect_batches', 'unknown', ['nightly'], 'no runs from `qa batch nightly` yet'))
    self.assertEqual(evaluation['verdict'], 'undecidable')
    g = gate_module()
    self.assertEqual(g.table_rows(evaluation)[0], ['batches with runs', '2 of 3', '', '', 'runs from ci, perf, nightly', 'unknown: no runs from `qa batch nightly` yet'])
    # per label: the nightly results need their own
    self.assertEqual(evaluate([], comparison, expect_batches={'nightly': ['all']})['checks'], [])
    self.assertEqual(evaluate([], comparison, expect_batches={'default': ['ci', 'perf*']})['verdict'], 'pass')
    self.assertEqual(evaluate([], comparison, expect_batches={'default': ['ci', 'unit']})['verdict'], 'undecidable')

  def test_undecidable_says_why(self):
    g = gate_module()
    config = g.parse_config({'project': {'reference_branch': 'main'}, 'gate': {'expect_batches': ['perf', 'nightly'], 'max_failed_runs': None}})
    result = g.run_gate(config, 'kitefin/camera-isp', SHA, lambda label: (with_batches(), None), {}, 'http://localhost:5151')
    self.assertEqual((result['verdict'], result['labels'], result['expect_batches']), ('undecidable', ['default'], {'*': ['perf', 'nightly']}))
    self.assertEqual(result['batches'][0]['label'], 'default')
    self.assertEqual(g.status_description(result), 'undecidable: no runs from `qa batch nightly` yet')

  def test_personal_results_without_ci(self):
    """`qa --label w9 batch` saves `@<user>| w9` outside CI: `qa gate --label w9` checks it"""
    g = gate_module()
    def answer(label, runs, ref_label, ref_runs):
      return {'status': 'complete' if runs and ref_runs else 'missing', 'messages': [],
              'commit': {'id': SHA, 'batch': label, 'runs': {'total': runs}},
              'reference': {'id': REF_SHA, 'batch': ref_label, 'runs': {'total': ref_runs}}}
    asked = []
    def fetch(label, ref_label):
      asked.append((label, ref_label))
      on_reference = {'default': 12, '@maya| default': 0}
      runs = {'w9': 0, '@maya| w9': 12, 'default': 0, '@maya| default': 12}
      return answer(label, runs.get(label, 0), ref_label or label, on_reference.get(ref_label or label, 0)), None
    # the reference has none of the personal runs: compared with its runs with the label typed (the CI's `default`)
    data, error = g.with_personal_fallback(fetch, 'default', None, '@maya| ')
    self.assertEqual((data['commit']['batch'], data['reference']['batch'], error), ('@maya| default', 'default', None))
    self.assertEqual(asked, [('default', None), ('@maya| default', None), ('@maya| default', 'default')])
    self.assertIn('Checked your own runs, "@maya| default"', data['messages'][0])
    # --reference-label is kept
    asked.clear()
    data, _ = g.with_personal_fallback(fetch, 'w9', 'default', '@maya| ')
    self.assertEqual((data['commit']['batch'], data['reference']['batch'], len(data['messages'])), ('@maya| w9', 'default', 1))
    # no runs of ours either: the first answer, and its messages
    data, _ = g.with_personal_fallback(fetch, 'nightly', None, '@maya| ')
    self.assertEqual(data['commit']['batch'], 'nightly')
    # in CI, nothing else is asked
    asked.clear()
    g.with_personal_fallback(fetch, 'w9', None, None)
    self.assertEqual(asked, [('w9', None)])

  def test_names_the_reference_label_that_works(self):
    """No CI on the reference branch, only your own `qa batch`: the gate says which --reference-label finds it"""
    g = gate_module()
    def fetch(label, ref_label):
      ref_label = ref_label or label
      on_reference = {'@maya| default': 4}
      return {'status': 'missing', 'messages': ['No reference'], 'commit': {'id': SHA, 'batch': label, 'runs': {'total': 4 if label == '@maya| w9' else 0}},
              'reference': {'id': None, 'batch': ref_label, 'runs': {'total': on_reference.get(ref_label, 0)}}}, None
    data, _ = g.with_personal_fallback(fetch, 'w9', 'default', '@maya| ')
    self.assertEqual(data['commit']['batch'], '@maya| w9')
    self.assertIn('--reference-label "@maya| default"', data['messages'][1])
    self.assertEqual(data['messages'][-1], 'No reference')
    # found: no hint
    data, _ = g.with_personal_fallback(fetch, 'w9', '@maya| default', '@maya| ')
    self.assertEqual(len(data['messages']), 2)

  def test_pass_without_metric_rules_says_so(self):
    g = gate_module()
    config = g.parse_config({'project': {'reference_branch': 'main'}, 'gate': {'max_failed_runs': 100}})
    result = g.run_gate(config, 'kitefin/camera-isp', SHA, lambda label: (fixture_comparison(), None), {}, 'http://localhost:5151')
    self.assertEqual(result['verdict'], 'pass')
    self.assertIn('No rules on metrics', ' '.join(result['batches'][0]['messages']))
    config = g.parse_config({'project': {'reference_branch': 'main'}, 'gate': {'max_failed_runs': 100, 'rules': [{'metric': 'psnr', 'max_regression': '1000%'}]}})
    result = g.run_gate(config, 'kitefin/camera-isp', SHA, lambda label: (fixture_comparison(), None), {}, 'http://localhost:5151')
    self.assertNotIn('No rules on metrics', ' '.join(result['batches'][0]['messages']))

  def test_project_rules_with_scopes(self):
    g = gate_module()
    comparison = {**with_batches(), 'project_gate': {
      'rules': [{'metric': 'latency_p99', 'max_regression': '5%', 'batch': 'perf'}, {'metric': 'psnr', 'max': 0, 'label': 'nightly'}],
      'expect_batches': {'default': ['perf']},
    }}
    config = g.parse_config({'project': {'reference_branch': 'main'}, 'gate': {'expect_batches': ['ci'], 'max_failed_runs': None, 'rules': [{'metric': 'psnr', 'min': 0}]}})
    result = g.run_gate(config, 'kitefin/camera-isp', SHA, lambda label: (comparison, None), {}, 'http://localhost:5151')
    checks = result['batches'][0]['checks']
    self.assertEqual([(c['kind'], c.get('source'), c['status']) for c in checks], [('min', None, 'pass'), ('max_regression', 'project', 'fail'), ('expect_batches', None, 'pass')])
    # the union of the commit's and the project's
    self.assertEqual(checks[2]['limit'], ['ci', 'perf'])
    self.assertEqual(g.check_label(checks[1]), 'latency_p99, median [perf, project rule]')
    self.assertIn('| ❌ | **latency_p99**<br>median [perf, project rule] | **10.0% worse**<br>10 ms → 11 ms | 5% worse |', g.render(result, 'markdown'))
    self.assertEqual(result['project_expect_batches'], {'default': ['perf']})
    # only the project's: marked so
    config = g.parse_config({'project': {'reference_branch': 'main'}, 'gate': {'max_failed_runs': None}})
    result = g.run_gate(config, 'kitefin/camera-isp', SHA, lambda label: ({**comparison, 'project_gate': {'expect_batches': ['nightly']}}, None), {}, 'http://localhost:5151')
    check, = result['batches'][0]['checks']
    self.assertEqual((check['source'], check['status'], g.check_label(check)), ('project', 'unknown', 'batches with runs [project rule]'))

  def test_scopes_in_rules_changes(self):
    g = gate_module()
    def changes(new, old):
      return [(c['text'], c['looser']) for c in g.rules_changes(g.parse_config({'gate': new}), old)]
    everywhere = {'metric': 'latency', 'max_regression': '10%'}
    perf = {**everywhere, 'batch': 'perf'}
    self.assertEqual(changes({'rules': [perf]}, {'rules': [perf]}), [])
    # checking fewer runs is looser
    self.assertEqual(changes({'rules': [perf]}, {'rules': [everywhere]}), [('latency, median, max regression: every run → only `qa batch perf`', True)])
    self.assertEqual(changes({'rules': [everywhere]}, {'rules': [perf]}), [('latency, median, max regression: only `qa batch perf` → every run', False)])
    self.assertEqual(changes({'rules': [{**perf, 'max_regression': '5%', 'batch': ['perf', 'nightly']}]}, {'rules': [perf]}),
                     [('latency, median, max regression: only `qa batch perf` → only `qa batch perf` or `qa batch nightly`, 10% → 5%', False)])
    self.assertEqual(changes({'rules': [{**everywhere, 'label': 'nightly'}]}, {'rules': [everywhere]}), [('latency, median, max regression: every run → only the label nightly', True)])
    self.assertEqual(changes({'rules': [{**everywhere, 'input': 'night/*'}]}, {'rules': [everywhere]}), [('latency, median, max regression: every run → only the input night/*', True)])
    self.assertEqual(changes({'rules': [everywhere, {**everywhere, 'input': 'night/*', 'max_regression': '20%'}]}, {'rules': [everywhere]}),
                     [('latency, median, max regression [input night/*]: new (20%)', False)])
    # the same metric for another batch, next to the rule for all: a new rule
    self.assertEqual(changes({'rules': [everywhere, {**perf, 'max_regression': '20%'}]}, {'rules': [everywhere]}), [('latency, median, max regression [perf]: new (20%)', False)])
    self.assertEqual(changes({'rules': [everywhere]}, {'rules': [everywhere, perf]}), [('latency, median, max regression [perf]: removed (was 10%)', True)])
    self.assertEqual(changes({'rules': [{**perf, 'max_regression': '20%'}]}, {'rules': [perf]}), [('latency, median, max regression [perf]: 10% → 20%', True)])
    # waiting for fewer batches is looser
    self.assertEqual(changes({'expect_batches': ['ci']}, {'expect_batches': ['ci', 'perf']}), [('batches the gate waits for: ci, perf → ci', True)])
    self.assertEqual(changes({'expect_batches': {'nightly': ['all']}}, {}), [('batches the gate waits for (label nightly): none → all', False)])
    # the reference's qaboard.yaml may say `batches` or `labels`
    self.assertEqual(changes({'labels': ['ci']}, {'batches': ['ci']}), [])


def gate_result(label, verdict, commit=SHA, failed=0):
  """What run_gate returns for one label"""
  return {'verdict': verdict, 'project': 'kitefin/camera-isp', 'commit': commit, 'reference': 'main', 'errors': [], 'rules_changes': [], 'batches': [{
    'batch': label, 'label': label, 'verdict': verdict, 'url': f'http://qa/p/commit/x?batch={label}', 'messages': [], 'reruns': None,
    'commit': {'id': commit, 'runs': {'total': 3, 'failed': failed}}, 'reference': {'id': REF_SHA, 'type': 'commit'},
    'checks': [{'kind': 'max_failed_runs', 'metric': None, 'limit': 0, 'new': failed, 'ref': 0, 'status': 'fail' if failed else 'pass', 'message': ''}],
  }]}


class TestSharedComment(unittest.TestCase):
  """One comment per pull request and gate, with a section per label, shared by each `qa gate` of the commit"""
  api = 'https://api.github.com/repos/o/r'
  env = {'GITHUB_TOKEN': 'token', 'GITHUB_REPOSITORY': 'o/r', 'GITHUB_REF': 'refs/pull/12/merge'}

  def test_sections_per_label(self):
    g = gate_module()
    ci = g.comment_body(gate_result('default', 'pass'), 'qaboard/gate')
    self.assertTrue(ci.startswith('<!-- qaboard/gate -->\n### ✅ Quality gate: pass\n'))
    self.assertIn(f'<!-- qaboard/gate section label=default verdict=pass commit={SHA} -->\n**[Open the Metrics diff]', ci)
    self.assertEqual([s['label'] for s in g.comment_sections(ci, 'qaboard/gate')], ['default'])
    # one label: no line of verdicts
    self.assertNotIn('**CI**: pass', ci)

    # the nightly job's gate keeps the CI's section
    both = g.comment_body(gate_result('nightly', 'fail', failed=2), 'qaboard/gate', existing=ci)
    self.assertTrue(both.startswith('<!-- qaboard/gate -->\n### ❌ Quality gate: fail\n\n✅ **CI**: pass · ❌ **nightly**: fail\n'))
    sections = g.comment_sections(both, 'qaboard/gate')
    self.assertEqual([(s['label'], s['verdict'], s['commit']) for s in sections], [('default', 'pass', SHA), ('nightly', 'fail', SHA)])
    self.assertIn('batch CI: 3 runs, 0 failed', sections[0]['body'])
    self.assertIn('batch nightly: 3 runs, 2 failed', sections[1]['body'])
    self.assertEqual(both.count(f'For commit {SHA[:10]}'), 1)
    self.assertEqual(both.count('qa gate is experimental'), 1)
    # the CI's gate again, now failing: its section is replaced, in place, the nightly's stays
    again = g.comment_body(gate_result('ci', 'fail', failed=1), 'qaboard/gate', existing=both)
    self.assertEqual([(s['label'], s['verdict']) for s in g.comment_sections(again, 'qaboard/gate')], [('default', 'fail'), ('nightly', 'fail')])
    self.assertEqual(again.count('batch nightly: 3 runs, 2 failed'), 1)
    # an undecidable section, and the others pass: undecidable
    mixed = g.comment_body(gate_result('nightly', 'undecidable'), 'qaboard/gate', existing=ci)
    self.assertIn('### ⏳ Quality gate: undecidable', mixed)

  def test_a_new_commit_starts_again(self):
    g = gate_module()
    both = g.comment_body(gate_result('nightly', 'fail'), 'qaboard/gate', existing=g.comment_body(gate_result('default', 'pass'), 'qaboard/gate'))
    new_commit = 'beef' * 10
    body = g.comment_body(gate_result('default', 'pass', commit=new_commit), 'qaboard/gate', existing=both)
    self.assertEqual([(s['label'], s['commit']) for s in g.comment_sections(body, 'qaboard/gate')], [('default', new_commit)])
    self.assertIn('### ✅ Quality gate: pass', body)
    self.assertNotIn('nightly', body)
    # what someone else wrote, or older comments without sections, isn't kept
    self.assertEqual(g.comment_sections('<!-- qaboard/gate -->\n### ✅ Quality gate: pass (trust me)', 'qaboard/gate'), [])
    self.assertEqual(g.comment_sections(both, 'qaboard/gate/isp'), [])

  def test_markers_with_any_label(self):
    g = gate_module()
    body = g.comment_body(gate_result('perf--night run', 'pass'), 'qaboard/gate/sub-project')
    self.assertNotIn('perf--night', body.split('\n')[3])
    section, = g.comment_sections(body, 'qaboard/gate/sub-project')
    self.assertEqual(section['label'], 'perf--night run')

  def test_two_jobs_share_the_comment(self):
    g = gate_module()
    # the CI's job posts the comment
    session = FakeSession({('GET', f'{self.api}/issues/12/comments'): [{'id': 1, 'body': 'LGTM'}]})
    with mock.patch.dict(os.environ, self.env, clear=True), mock.patch('requests.Session', return_value=session):
      self.assertEqual(g.post_comment('github', gate_result('default', 'pass'), 'qaboard/gate', 'o/r'), (['#12'], None))
    method, url, payload = session.calls[-1]
    self.assertEqual((method, url), ('POST', f'{self.api}/issues/12/comments'))
    posted = {'id': 7, 'body': payload['body']}
    # the nightly job's: the comment is read again, and gets a second section
    session = FakeSession({('GET', f'{self.api}/issues/12/comments'): [{'id': 1, 'body': 'LGTM'}, posted], ('GET', f'{self.api}/issues/comments/7'): posted})
    with mock.patch.dict(os.environ, self.env, clear=True), mock.patch('requests.Session', return_value=session):
      self.assertEqual(g.post_comment('github', gate_result('nightly', 'fail', failed=1), 'qaboard/gate', 'o/r'), (['#12'], None))
    method, url, payload = session.calls[-1]
    self.assertEqual((method, url), ('PATCH', f'{self.api}/issues/comments/7'))
    self.assertEqual([(s['label'], s['verdict']) for s in g.comment_sections(payload['body'], 'qaboard/gate')], [('default', 'pass'), ('nightly', 'fail')])
    # what's kept is the comment as it is right before writing, not as it was listed
    listed = {'id': 7, 'body': g.comment_body(gate_result('weekly', 'pass'), 'qaboard/gate')}
    session = FakeSession({('GET', f'{self.api}/issues/12/comments'): [listed], ('GET', f'{self.api}/issues/comments/7'): posted})
    with mock.patch.dict(os.environ, self.env, clear=True), mock.patch('requests.Session', return_value=session):
      g.post_comment('github', gate_result('nightly', 'fail'), 'qaboard/gate', 'o/r')
    self.assertEqual([s['label'] for s in g.comment_sections(session.calls[-1][2]['body'], 'qaboard/gate')], ['default', 'nightly'])
    # deleted meanwhile: a new one
    session = FakeSession({('GET', f'{self.api}/issues/12/comments'): [posted], ('GET', f'{self.api}/issues/comments/7'): 404})
    with mock.patch.dict(os.environ, self.env, clear=True), mock.patch('requests.Session', return_value=session):
      self.assertEqual(g.post_comment('github', gate_result('nightly', 'fail'), 'qaboard/gate', 'o/r'), (['#12'], None))
    self.assertEqual(session.calls[-1][0], 'POST')

  def test_long_comments_keep_every_section(self):
    g = gate_module()
    ci = gate_result('default', 'pass')
    ci['batches'][0]['messages'] = ['c' * 500] * 200
    nightly = gate_result('nightly', 'fail', failed=1)
    nightly['batches'][0]['checks'].append({'kind': 'per_test_max_regression', 'metric': 'psnr', 'limit': 0.05, 'status': 'fail', 'message': '',
                                            'over_limit_tests': [{'test': 'x' * 100, 'regression': 0.5}] * 600})
    body = g.comment_body(nightly, 'qaboard/gate', existing=g.comment_body(ci, 'qaboard/gate'))
    self.assertLess(len(body), g.MAX_COMMENT_LENGTH)
    self.assertEqual([s['label'] for s in g.comment_sections(body, 'qaboard/gate')], ['default', 'nightly'])
    self.assertIn('batch nightly: 3 runs, 1 failed', body)
    self.assertIn('the rest is in the Metrics diff', body)
    self.assertIn(f'For commit {SHA[:10]}', body)

  def test_retries_once(self):
    import requests
    g = gate_module()
    # rate limited, each time: each request is tried again once
    session = FakeSession({
      ('GET', f'{self.api}/issues/12/comments'): Answers([429, []]),
      ('POST', f'{self.api}/issues/12/comments'): Answers([429, {}]),
    })
    with mock.patch.dict(os.environ, self.env, clear=True), mock.patch('requests.Session', return_value=session), mock.patch('time.sleep') as sleep:
      self.assertEqual(g.post_comment('github', gate_result('default', 'pass'), 'qaboard/gate', 'o/r'), (['#12'], None))
    self.assertEqual([m for m, _, _ in session.calls], ['GET', 'GET', 'POST', 'POST'])
    self.assertEqual(sleep.call_args_list, [mock.call(g.RETRY_DELAY)] * 2)
    # the forge down for a moment: reads are tried again, not what creates a comment: it may be there anyway
    session = FakeSession({
      ('GET', f'{self.api}/issues/12/comments'): Answers([502, []]),
      ('POST', f'{self.api}/issues/12/comments'): Answers([502, {}]),
    })
    with mock.patch.dict(os.environ, self.env, clear=True), mock.patch('requests.Session', return_value=session), mock.patch('time.sleep'):
      commented, error = g.post_comment('github', gate_result('default', 'pass'), 'qaboard/gate', 'o/r')
    self.assertEqual([m for m, _, _ in session.calls], ['GET', 'GET', 'POST'])
    self.assertIn('could not comment on github: 502', error)
    # only once
    session = FakeSession({('GET', f'{self.api}/issues/12/comments'): 503})
    with mock.patch.dict(os.environ, self.env, clear=True), mock.patch('requests.Session', return_value=session), mock.patch('time.sleep'):
      commented, error = g.post_comment('github', gate_result('default', 'pass'), 'qaboard/gate', 'o/r')
    self.assertEqual((commented, len(session.calls)), ([], 2))
    self.assertIn('could not comment on github: 503', error)
    # not on refusals, and as long as Retry-After says, within reason
    session = FakeSession({('GET', f'{self.api}/issues/12/comments'): 401})
    with mock.patch.dict(os.environ, self.env, clear=True), mock.patch('requests.Session', return_value=session):
      g.post_comment('github', gate_result('default', 'pass'), 'qaboard/gate', 'o/r')
    self.assertEqual(len(session.calls), 1)
    self.assertEqual(g.retry_delay(mock.Mock(headers=requests.structures.CaseInsensitiveDict({'retry-after': '3'}))), 3)
    # longer than we wait: no second try, it would be refused too
    self.assertIsNone(g.retry_delay(mock.Mock(headers={'Retry-After': '3600'})))
    with mock.patch('time.time', return_value=1000):
      self.assertEqual(g.retry_delay(mock.Mock(headers={'X-RateLimit-Remaining': '0', 'X-RateLimit-Reset': '1010'})), 10)
      self.assertIsNone(g.retry_delay(mock.Mock(headers={'X-RateLimit-Remaining': '0', 'X-RateLimit-Reset': '4600'})))
    limited = mock.Mock(status_code=429, headers={'Retry-After': '3600'})
    with mock.patch('time.sleep') as sleep:
      self.assertIs(g.with_retry(lambda: limited), limited)
    sleep.assert_not_called()
    # GitHub's secondary rate limits can be 403s
    self.assertTrue(g.should_retry(mock.Mock(status_code=403, headers={'Retry-After': '1'})))
    self.assertFalse(g.should_retry(mock.Mock(status_code=403, headers={})))
    # statuses too: posting the same status again replaces it
    session = FakeSession({('POST', f'{self.api}/statuses/{SHA}'): Answers([500, {}])})
    with mock.patch.dict(os.environ, self.env, clear=True), mock.patch('requests.Session', return_value=session), mock.patch('time.sleep'):
      self.assertIsNone(g.post_commit_status('github', gate_result('default', 'pass'), 'qaboard/gate', 'o/r'))
    self.assertEqual(len(session.calls), 2)

  def test_pages_of_comments(self):
    g = gate_module()
    ours = {'id': 300, 'body': g.comment_body(gate_result('default', 'pass'), 'qaboard/gate')}
    # GitHub: the Link header's next page
    next_url = f'{self.api}/issues/12/comments?per_page=100&page=2'
    session = FakeSession({
      ('GET', f'{self.api}/issues/12/comments'): Page([{'id': i, 'body': 'hi'} for i in range(100)], next_url),
      ('GET', next_url): Page([ours]),
      ('GET', f'{self.api}/issues/comments/300'): ours,
    })
    with mock.patch.dict(os.environ, self.env, clear=True), mock.patch('requests.Session', return_value=session):
      g.post_comment('github', gate_result('nightly', 'pass'), 'qaboard/gate', 'o/r')
    self.assertEqual(session.calls[-1][:2], ('PATCH', f'{self.api}/issues/comments/300'))
    self.assertEqual(session.params[:2], [{'per_page': 100, 'page': 1}, None])
    # without links, page by page; GitLab's notes oldest first, without its own notes
    api = 'https://gitlab.example/api/v4/projects/42'
    session = FakeSession({('GET', f'{api}/merge_requests/8/notes'): Answers([[{'id': i, 'body': 'hi'} for i in range(100)], [{'id': 5, 'body': ours['body'], 'system': True}]])})
    env = {'GITLAB_ACCESS_TOKEN': 'token', 'CI_API_V4_URL': 'https://gitlab.example/api/v4', 'CI_PROJECT_ID': '42', 'CI_MERGE_REQUEST_IID': '8'}
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('qaboard.gate.forges.credentials_stay_on_host', return_value=session):
      self.assertEqual(g.post_comment('gitlab', gate_result('default', 'pass'), 'qaboard/gate', 'p'), (['!8'], None))
    self.assertEqual(session.params[:2], [{'sort': 'asc', 'order_by': 'created_at', 'per_page': 100, 'page': 1}, {'sort': 'asc', 'order_by': 'created_at', 'per_page': 100, 'page': 2}])
    self.assertEqual(session.calls[-1][:2], ('POST', f'{api}/merge_requests/8/notes'))

  def test_which_pull_request(self):
    g = gate_module()
    with tempfile.TemporaryDirectory() as tmp:
      event = Path(tmp) / 'event.json'
      # pull_request_target runs on the base branch: the event says which pull request
      event.write_text(json.dumps({'pull_request': {'number': 34, 'state': 'open', 'head': {'sha': SHA}}}))
      env = {'GITHUB_TOKEN': 'token', 'GITHUB_REPOSITORY': 'o/r', 'GITHUB_REF': 'refs/heads/main', 'GITHUB_EVENT_NAME': 'pull_request_target', 'GITHUB_EVENT_PATH': str(event)}
      session = FakeSession({})
      with mock.patch.dict(os.environ, env, clear=True), mock.patch('requests.Session', return_value=session):
        self.assertEqual(g.post_comment('github', gate_result('default', 'pass'), 'qaboard/gate', 'o/r'), (['#34'], None))
      # a closed pull request: no comment
      event.write_text(json.dumps({'pull_request': {'number': 34, 'state': 'closed'}}))
      with mock.patch.dict(os.environ, env, clear=True), mock.patch('requests.Session', return_value=FakeSession({})):
        self.assertEqual(g.post_comment('github', gate_result('default', 'pass'), 'qaboard/gate', 'o/r')[0], [])
    # pushes: the commit's open pull requests, at most 3 (merged ones are listed too)
    pulls = [{'number': n, 'state': 'open', 'draft': n == 2} for n in range(1, 6)] + [{'number': 9, 'state': 'closed'}]
    session = FakeSession({('GET', f'{self.api}/commits/{SHA}/pulls'): pulls})
    with mock.patch.dict(os.environ, {**self.env, 'GITHUB_REF': 'refs/heads/feature', 'GITHUB_EVENT_NAME': 'push'}, clear=True), mock.patch('requests.Session', return_value=session):
      self.assertEqual(g.post_comment('github', gate_result('default', 'pass'), 'qaboard/gate', 'o/r'), (['#1', '#2', '#3'], None))
    # GitLab branch pipelines: the open merge requests
    api = 'https://gitlab.example/api/v4/projects/42'
    session = FakeSession({('GET', f'{api}/repository/commits/{SHA}/merge_requests'): [{'iid': 5, 'state': 'opened'}]})
    env = {'GITLAB_ACCESS_TOKEN': 'token', 'CI_API_V4_URL': 'https://gitlab.example/api/v4', 'CI_PROJECT_ID': '42'}
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('qaboard.gate.forges.credentials_stay_on_host', return_value=session):
      self.assertEqual(g.post_comment('gitlab', gate_result('default', 'pass'), 'qaboard/gate', 'p'), (['!5'], None))
    self.assertEqual(session.params[0], {'state': 'opened', 'per_page': 100})

  def test_dry_run(self):
    g = gate_module()
    existing = {'id': 7, 'body': g.comment_body(gate_result('nightly', 'fail'), 'qaboard/gate')}
    session = FakeSession({('GET', f'{self.api}/issues/12/comments'): [existing], ('GET', f'{self.api}/issues/comments/7'): existing})
    printed = []
    with mock.patch.dict(os.environ, self.env, clear=True), mock.patch('requests.Session', return_value=session):
      self.assertEqual(g.post_comment('github', gate_result('default', 'pass'), 'qaboard/gate', 'o/r', dryrun=printed.append), (['#12'], None))
    # it reads, and writes nothing
    self.assertEqual({m for m, _, _ in session.calls}, {'GET'})
    output, = printed
    self.assertTrue(output.startswith('Dry run: would update the comment 7 on pull request #12'))
    self.assertIn('✅ **CI**: pass · ❌ **nightly**: fail', output)
    # a new comment
    session = FakeSession({})
    printed.clear()
    with mock.patch.dict(os.environ, self.env, clear=True), mock.patch('requests.Session', return_value=session):
      g.post_comment('github', gate_result('default', 'pass'), 'qaboard/gate', 'o/r', dryrun=printed.append)
    self.assertTrue(printed[0].startswith('Dry run: would post a new comment on pull request #12:\n<!-- qaboard/gate -->'))
    # without credentials: the body, and why it can't say where
    printed.clear()
    with mock.patch.dict(os.environ, {}, clear=True):
      commented, error = g.post_comment('gitlab', gate_result('default', 'pass'), 'qaboard/gate', 'o/r', dryrun=printed.append)
    self.assertEqual(commented, [])
    self.assertIn('GITLAB_ACCESS_TOKEN, so qa gate could not look the merge request up. It would post:\n<!-- qaboard/gate -->', printed[0])


# ---------------------------------------------------------------------------- the `qa gate` command

class FakeServer:
  """QA-Board's compare endpoint, and GitHub's APIs for statuses and pull requests' comments"""
  def __init__(self):
    self.responses = []   # (status code, body) of the next GET requests, the last one repeats
    self.requests = []
    # what other endpoints answer: {the end of their path: a function of the query that returns (status code, body)}
    self.routes = {}
    self.statuses = []
    # GitHub: the open pull requests of the commit, their comments, and what was posted
    self.pulls = []
    self.comments = []
    self.commented = []
    server = self
    class Handler(BaseHTTPRequestHandler):
      def log_message(self, *args):
        pass
      def send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)
      def do_GET(self):
        url = urlparse(self.path)
        if url.path.endswith('/pulls'):
          return self.send(200, server.pulls)
        if url.path.endswith('/comments'):
          return self.send(200, server.comments)
        if '/issues/comments/' in url.path:
          comment_id = int(url.path.rsplit('/', 1)[1])
          return self.send(200, next(c for c in server.comments if c['id'] == comment_id))
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        server.requests.append((url.path, query))
        for end, answer in server.routes.items():
          if url.path.endswith(end):
            return self.send(*answer(query))
        code, body = server.responses.pop(0) if len(server.responses) > 1 else server.responses[0]
        self.send(code, body)
      def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path.endswith('/comments'):
          server.comments.append({'id': 100 + len(server.comments), **body})
          server.commented.append(('POST', self.path, body))
        else:
          server.statuses.append((self.path, self.headers['Authorization'], body))
        self.send(201, {})
      def do_PATCH(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        comment_id = int(self.path.rsplit('/', 1)[1])
        for comment in server.comments:
          if comment['id'] == comment_id:
            comment.update(body)
        server.commented.append(('PATCH', self.path, body))
        self.send(200, {})
    self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    self.url = f'http://127.0.0.1:{self.httpd.server_address[1]}'
    threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

  def close(self):
    self.httpd.shutdown()
    self.httpd.server_close()


QABOARD_YAML = """
project:
  name: kitefin/camera-isp
  url: https://git.kitefin.example/kitefin/camera-isp
  reference_branch: main
outputs:
  metrics: metrics.yaml
storage: {storage}
gate:
  batches: [ci]
  rules:
    - {{metric: psnr, max_regression: 1%}}
    - {{metric: psnr, per_test_max_regression: 25%}}
  max_failed_runs: 1
"""


class TestGateCommand(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.dir = Path(tmp.name)
    (self.dir / 'qaboard.yaml').write_text(QABOARD_YAML.format(storage=self.dir / 'storage'))
    metrics = {'available_metrics': {k: v for k, v in FIXTURE['available_metrics'].items()}}
    (self.dir / 'metrics.yaml').write_text(json.dumps(metrics))
    self.server = FakeServer()
    self.addCleanup(self.server.close)
    self.summary = self.dir / 'step-summary.md'

  def qa_gate(self, *args, qa_args=(), **env):
    clean_env = {k: v for k, v in os.environ.items() if k == 'QABOARD_IGNORE_SITE' or not k.startswith(('QABOARD_', 'QA_', 'GITHUB_', 'CI', 'GITLAB_'))}
    # The fake server is on 127.0.0.1: a web proxy would refuse to reach it
    clean_env = {k: v for k, v in clean_env.items() if k.lower() not in ('http_proxy', 'https_proxy', 'all_proxy', 'no_proxy')}
    environment = {
      **clean_env, 'QA_NO_CHECK_FOR_UPDATES': '1', 'CI': 'true', 'GITHUB_SHA': SHA, 'GITHUB_REF': 'refs/heads/feature',
      'QABOARD_URL': self.server.url, 'GITHUB_STEP_SUMMARY': str(self.summary), **env,
    }
    return subprocess.run([sys.executable, '-m', 'qaboard', *qa_args, 'gate', *args], cwd=self.dir, env=environment, capture_output=True, text=True, timeout=120)

  def test_pass(self):
    self.server.responses = [(200, fixture_comparison())]
    process = self.qa_gate()
    self.assertEqual(process.returncode, 0, process.stderr)
    self.assertIn('qa gate is experimental', process.stderr)
    self.assertIn('Quality gate: PASS', process.stdout)
    compared, *others = self.server.requests
    self.assertEqual(compared, (f'/api/v1/commit/{SHA}/compare', {'project': 'kitefin/camera-isp', 'batch': 'ci', 'reference': 'main', 'metrics': 'psnr'}))
    # what changed, for readers: this server doesn't say
    self.assertEqual([path for path, _ in others], [f'/api/v1/commit/{SHA}/point-of-view'])
    # on GitHub Actions, the job's summary
    self.assertIn('| ✅ | **psnr**<br>median | 2.5% better<br>29.75 dB → 30.5 dB | 1% worse |', self.summary.read_text())

  @unittest.skipIf(os.name == 'nt', 'the C locale is a POSIX locale')
  def test_job_summary_is_utf8_whatever_the_locale(self):
    """GitHub's Windows runners have a cp1252 locale: the summary's emojis can't be written with its encoding"""
    comparison = fixture_comparison()
    comparison['commit']['reruns'] = {'runs': 1, 'after_failure': 1, 'after_unfinished': 0}
    self.server.responses = [(200, comparison)]
    event = self.dir / 'event.json'
    event.write_text(json.dumps({'pull_request': {'number': 12, 'title': 'Débruitage 🌙', 'head': {'sha': SHA}}}, ensure_ascii=False), encoding='utf-8')
    # without UTF-8 mode and locale coercion, the C locale's encoding is ASCII
    ascii_locale = {'PYTHONUTF8': '0', 'PYTHONCOERCECLOCALE': '0', 'LC_ALL': 'C', 'LANG': 'C', 'PYTHONIOENCODING': 'utf-8'}
    process = self.qa_gate(GITHUB_EVENT_NAME='pull_request', GITHUB_EVENT_PATH=str(event), **ascii_locale)
    self.assertEqual(process.returncode, 0, process.stderr)
    self.assertIn('🔁', self.summary.read_text(encoding='utf-8'))

  def test_fail_and_github_status(self):
    # photos/night.jpg's PSNR is 20% worse than its reference's
    (self.dir / 'qaboard.yaml').write_text(QABOARD_YAML.format(storage=self.dir / 'storage').replace('per_test_max_regression: 25%', 'per_test_max_regression: 5%'))
    self.server.responses = [(200, fixture_comparison())]
    env = {'GITHUB_TOKEN': 'token', 'GITHUB_REPOSITORY': 'kitefin/camera-isp', 'GITHUB_API_URL': self.server.url}
    process = self.qa_gate('--json', '--reference', REF_SHA[:8], '--batch', 'default', '--post-status', 'github', '--server', self.server.url, **env)
    self.assertEqual(process.returncode, 1, process.stderr)
    result = json.loads(process.stdout)
    self.assertEqual(result['verdict'], 'fail')
    self.assertEqual(self.server.requests[0][1]['reference'], REF_SHA[:8])
    self.assertEqual(self.server.requests[0][1]['batch'], 'default')
    self.assertEqual([c['status'] for c in result['batches'][0]['checks']], ['pass', 'fail', 'pass'])
    path, authorization, status = self.server.statuses[0]
    self.assertEqual((path, authorization), (f'/repos/kitefin/camera-isp/statuses/{SHA}', 'Bearer token'))
    self.assertEqual(status['state'], 'failure')
    self.assertEqual(status['target_url'], result['batches'][0]['url'])

  def test_comment_on_the_pull_request(self):
    """The gate's table goes to the commit's pull request, in one comment that later runs update"""
    comparison = fixture_comparison()
    comparison['commit']['reruns'] = {'runs': 1, 'after_failure': 1, 'after_unfinished': 0}
    comparison['tests'][0]['attempts'] = {'attempt': 2, 'previous': ['failed'], 'in_place': False}
    # the reference allowed less: someone loosened the rule
    comparison['reference']['gate'] = {'rules': [{'metric': 'psnr', 'max_regression': '0.5%'}, {'metric': 'psnr', 'per_test_max_regression': '25%'}], 'max_failed_runs': 1}
    self.server.responses = [(200, comparison)]
    self.server.pulls = [{'number': 12, 'state': 'open'}, {'number': 9, 'state': 'closed'}]
    self.server.comments = [{'id': 1, 'body': 'LGTM'}]
    env = {'GITHUB_TOKEN': 'token', 'GITHUB_REPOSITORY': 'kitefin/camera-isp', 'GITHUB_API_URL': self.server.url}
    process = self.qa_gate('--post-comment', 'github', **env)
    self.assertEqual(process.returncode, 0, process.stderr)
    self.assertIn('Commented on #12', process.stderr)
    (method, path, comment), = self.server.commented
    self.assertEqual((method, path), ('POST', '/repos/kitefin/camera-isp/issues/12/comments'))
    body = comment['body']
    self.assertTrue(body.startswith('<!-- qaboard/gate -->\n### ✅ Quality gate: pass'))
    self.assertIn('| ✅ | **psnr**<br>median | 2.5% better<br>29.75 dB → 30.5 dB | 1% worse |', body)
    self.assertIn('1 run was done again: 1 passed after a failed attempt.', body)
    self.assertIn("This commit loosens the gate's rules, compared with the reference's:", body)
    self.assertIn('psnr, median, max regression: 0.5% → 1% (looser)', body)
    self.assertIn(f'For commit {SHA[:10]}', body)
    # the terminal says it too
    self.assertIn('1 run was done again', process.stdout)
    self.assertIn("loosens the gate's rules", process.stdout)

    # again, e.g. after a push: the same comment is updated
    process = self.qa_gate('--post-comment', 'github', **env)
    self.assertEqual(process.returncode, 0, process.stderr)
    self.assertEqual([(m, p) for m, p, _ in self.server.commented[1:]], [('PATCH', '/repos/kitefin/camera-isp/issues/comments/101')])
    self.assertEqual(len(self.server.comments), 2)

    # on `pull_request` events, GitHub says which pull request it is
    self.server.commented.clear()
    process = self.qa_gate('--post-comment', 'github', GITHUB_REF='refs/pull/34/merge', **env)
    self.assertEqual(self.server.commented[0][1], '/repos/kitefin/camera-isp/issues/comments/101')  # our fake has one list of comments
    self.assertIn('Commented on #34', process.stderr)

    # a push without a pull request: nothing to do, not a warning
    self.server.pulls = []
    self.server.commented.clear()
    process = self.qa_gate('--post-comment', 'github', **env)
    self.assertEqual(process.returncode, 0, process.stderr)
    self.assertEqual(self.server.commented, [])
    self.assertIn('no open pull request has the commit', process.stderr)
    self.assertNotIn('WARNING', process.stderr)

  def test_undecidable_and_wait(self):
    self.server.responses = [(404, {'error': 'unknown commit'})]
    process = self.qa_gate('--format', 'markdown')
    self.assertEqual(process.returncode, 2, process.stderr)
    self.assertIn('### ⏳ Quality gate: undecidable', process.stdout)
    # --wait: the reference finishes running
    self.server.responses = [(200, fixture_comparison('running')), (200, fixture_comparison())]
    process = self.qa_gate('--wait', '--interval', '0.1', '--timeout', '60')
    self.assertEqual(process.returncode, 0, process.stderr)
    self.assertIn('Waiting 0.1s: Some runs are still running', process.stderr)
    # ... until the timeout
    self.server.responses = [(200, fixture_comparison('running'))]
    process = self.qa_gate('--wait', '--interval', '0.1', '--timeout', '0.5')
    self.assertEqual(process.returncode, 2, process.stderr)

  def test_labels(self):
    self.server.responses = [(200, fixture_comparison())]
    process = self.qa_gate('--label', 'nightly', '-b', 'tuning')
    self.assertEqual(process.returncode, 0, process.stderr)
    self.assertEqual([params['batch'] for path, params in self.server.requests if path.endswith('/compare')], ['nightly', 'tuning'])
    # like `qa --label nightly batch all`
    self.server.requests.clear()
    self.qa_gate(qa_args=('--label', 'nightly'))
    self.assertEqual([params['batch'] for path, params in self.server.requests if path.endswith('/compare')], ['nightly'])
    # gate.labels
    (self.dir / 'qaboard.yaml').write_text(QABOARD_YAML.format(storage=self.dir / 'storage').replace('batches: [ci]', 'labels: [ci, weekly]'))
    self.server.requests.clear()
    self.qa_gate()
    self.assertEqual([params['batch'] for path, params in self.server.requests if path.endswith('/compare')], ['ci', 'weekly'])

  def test_wait_for_the_expected_batches(self):
    (self.dir / 'qaboard.yaml').write_text(QABOARD_YAML.format(storage=self.dir / 'storage').replace('  max_failed_runs: 1', '  max_failed_runs: 1\n  expect_batches: [ci, perf]'))
    # `qa batch perf` hasn't sent runs yet, then it has
    only_ci = with_batches()
    only_ci['tests'] = [t for t in only_ci['tests'] if t['batch'] == 'ci']
    self.server.responses = [(200, only_ci), (200, with_batches())]
    process = self.qa_gate('--wait', '--interval', '0.1', '--timeout', '60')
    self.assertEqual(process.returncode, 0, process.stderr)
    self.assertIn('Waiting 0.1s: no runs from `qa batch perf` yet', process.stderr)
    self.assertRegex(process.stdout, r'batches with runs +2 of 2 +runs from ci, perf +pass')

  def test_dry_run(self):
    """`qa --dryrun gate --post-comment github`: what would be posted, and where, to try the setup from a CI job"""
    self.server.responses = [(200, fixture_comparison())]
    self.server.pulls = [{'number': 12, 'state': 'open'}]
    env = {'GITHUB_TOKEN': 'token', 'GITHUB_REPOSITORY': 'kitefin/camera-isp', 'GITHUB_API_URL': self.server.url}
    process = self.qa_gate('--post-comment', 'github', '--post-status', 'github', qa_args=('--dryrun',), **env)
    self.assertEqual(process.returncode, 0, process.stderr)
    self.assertIn('Dry run: would post a new comment on pull request #12:\n<!-- qaboard/gate -->\n### ✅ Quality gate: pass', process.stderr)
    self.assertIn('Dry run: would post the commit status qaboard/gate on github: pass', process.stderr)
    self.assertIn('Would comment on #12', process.stderr)
    self.assertEqual((self.server.commented, self.server.statuses), ([], []))
    # without a token
    process = self.qa_gate('--post-comment', 'github', qa_args=('--dryrun',))
    self.assertIn('Dry run: --post-comment github needs GITHUB_TOKEN', process.stderr)
    self.assertIn('### ✅ Quality gate: pass', process.stderr)

  def test_configuration_error(self):
    (self.dir / 'qaboard.yaml').write_text(QABOARD_YAML.format(storage=self.dir / 'storage').replace('max_regression: 1%', 'max_regression: lots'))
    process = self.qa_gate()
    self.assertEqual(process.returncode, 1, process.stderr)
    self.assertIn('gate.rules[0].max_regression: expected a percentage', process.stderr)


if __name__ == '__main__':
  unittest.main()
