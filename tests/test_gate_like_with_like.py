"""
Tests of what `qa gate` compares, and of its rules' keys (docs/rfcs/gate-like-with-like.md).

They go through the server's own comparison (backend/backend/compare.py, which needs no database), on runs as it has them:
what the gate sees of a value that's gone, or of a test that didn't run, is the server's to say.
"""
import importlib.util
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from qaboard.gate.report import note_lines

from .test_gate import SHA, REF_SHA, FakeServer, TestGateCommand as GateCommand, gate_module

# not a test case of this module: we use its helpers
QA_GATE, SET_UP = GateCommand.qa_gate, GateCommand.setUp
del GateCommand

DEFINITIONS = {
  'psnr': {'smaller_is_better': False, 'suffix': ' dB'},
  'latency_mean': {'smaller_is_better': True, 'suffix': ' ms'},
  'latency_p99': {'smaller_is_better': True, 'suffix': ' ms'},
  'unsafe': {'smaller_is_better': True},
}
SCENES = ('street', 'park', 'beach')


def server_compare():
  """backend/backend/compare.py, without the backend's package: importing it needs a database"""
  spec = importlib.util.spec_from_file_location('server_compare', Path(__file__).resolve().parent.parent / 'backend' / 'backend' / 'compare.py')
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


def run(id, path, configuration='easy', failed=False, **metrics):
  """A run as the server has it, once sent: what JSON can't say is null"""
  from qaboard.api import json_ready
  return {'id': id, 'test_input_path': path, 'test_input_database': '/data', 'configurations': [configuration], 'extra_parameters': {}, 'platform': 'linux',
          'metrics': json_ready(metrics), 'is_failed': failed, 'is_pending': False, 'data': {'batch': 'ci'}}


def reference_runs():
  """An easy and a hard configuration: psnr is 40 and 20 dB"""
  return [run(10 * i + j, f'{scene}.jpg', configuration, psnr=psnr) for i, scene in enumerate(SCENES, 1) for j, (configuration, psnr) in enumerate((('easy', 40.), ('hard', 20.)))]


def changed(runs, factor=1.0, **changes):
  """The same tests in another commit, whose psnr is `factor` times what it was"""
  return [{**r, **changes, 'id': r['id'] + 1000, 'metrics': {**r['metrics'], 'psnr': r['metrics']['psnr'] * factor}} for r in runs]


def comparison(new, ref, metrics=None, older_server=False, definitions=None, reference_definitions=None, **answer):
  """
  What GET /api/v1/commit/<sha>/compare answers, as JSON. `older_server`: from before it says which values and tests are gone
  `reference_definitions`: when they aren't the commit's `definitions`
  """
  server = server_compare()
  numbers = server.compare_outputs(new, ref, DEFINITIONS if definitions is None else definitions, metrics)
  if reference_definitions is not None:
    # what the endpoint adds (backend/backend/api/compare.py)
    before = server.metrics_info(reference_definitions, numbers['metrics'])
    for metric, info in numbers['metrics'].items():
      info['reference_smaller_is_better'] = None if before[metric]['direction_guessed'] else before[metric]['smaller_is_better']
      info['reference_unit'] = {key: before[metric][key] for key in ('suffix', 'scale')} if before[metric]['declared'] else None
  new_metrics, ref_metrics = numbers.pop('new_metrics'), numbers.pop('ref_metrics')
  counts, ref_counts = server.run_counts(new), server.run_counts(ref)
  status = 'missing' if not new or not ref else 'running' if counts['pending'] or ref_counts['pending'] else 'complete'
  data = {
    'project': 'kitefin/camera-isp', 'status': status, 'messages': [] if ref else ['No reference: "main" is no milestone or commit'],
    'commit': {'id': SHA, 'batch': 'default', 'runs': counts, 'metrics': new_metrics},
    'reference': {'requested': 'main', 'type': 'branch', 'id': REF_SHA if ref else None, 'batch': 'default', 'runs': ref_counts, 'metrics': ref_metrics, 'gate': None},
    'count_failed_runs': False, 'bit_accuracy': None, 'project_gate': None, **numbers, **answer,
  }
  if older_server:
    del data['reference_only'], data['commit']['metrics'], data['reference']['metrics']
    for test in data['tests']:
      test.pop('lost_metrics', None)
  return json.loads(json.dumps(data))


def check_gate(new, ref, rules, references=None, older_server=False, answer=None, **gate):
  """`qa gate`'s result. `references`: {name: runs}, those of the rules' own references"""
  g = gate_module()
  config = g.parse_config({'project': {'reference_branch': 'main'}, 'gate': {'rules': rules, **gate}})
  def fetch(label, reference=None):
    return comparison(new, references[reference] if reference else ref, config.metrics or None, older_server, **(answer or {})), None
  return g.run_gate(config, 'kitefin/camera-isp', SHA, fetch, {}, 'http://localhost:5151')


def checks_of(result):
  return result['batches'][0]['checks']


MEDIAN = {'metric': 'psnr', 'max_regression': '1%'}
EACH = {'metric': 'psnr', 'per_test_max_regression': '1%'}


class TestHoles(unittest.TestCase):
  """Every test is 5% worse, and the commit also changes something that used to hide it. A row of the RFC's table each"""
  def setUp(self):
    self.ref = reference_runs()
    self.worse = changed(self.ref, 0.95)

  def test_every_test_is_worse(self):
    result = check_gate(self.worse, self.ref, [MEDIAN, EACH])
    self.assertEqual([c['status'] for c in checks_of(result)], ['fail', 'fail', 'pass'])
    self.assertEqual(result['batches'][0]['missing_tests'], {'count': 0, 'tests': []})
    # as good as the reference: passes
    self.assertEqual(check_gate(changed(self.ref), self.ref, [MEDIAN, EACH])['verdict'], 'pass')

  def test_drops_the_hard_configurations(self):
    g = gate_module()
    easy = [r for r in self.worse if r['configurations'] == ['easy']]
    for older_server in (False, True):
      result = check_gate(easy, self.ref, [MEDIAN], older_server=older_server)
      check = checks_of(result)[0]
      self.assertEqual((check['status'], check['new'], check['ref'], check['tests_compared']), ('fail', 38, 40, 3))
    # they're named, whatever the rules
    result = check_gate(changed(easy, 1 / 0.95), self.ref, [MEDIAN])
    self.assertEqual((result['verdict'], result['batches'][0]['missing_tests']['count']), ('pass', 3))
    said = "3 tests of the reference didn't run: street.jpg (linux, hard), park.jpg (linux, hard), beach.jpg (linux, hard)"
    for output in ('text', 'markdown'):
      self.assertIn(said, g.render(result, output))
    self.assertIn(said, g.comment_body(result, 'qaboard/gate'))
    self.assertIn("3 tests of the reference didn't run", g.status_description(result))

  def test_adds_easy_inputs(self):
    g = gate_module()
    new = self.worse + [run(2000 + i, f'new{i}.jpg', psnr=90.) for i in range(9)]
    for aggregate in ('median', 'mean', 'geomean', 'sum', 'min', 'max', 'p90'):
      for older_server in (False, True):
        with self.subTest(aggregate, older_server=older_server):
          result = check_gate(new, self.ref, [{**MEDIAN, 'aggregate': aggregate}], older_server=older_server)
          self.assertEqual(checks_of(result)[0]['status'], 'fail')
          self.assertAlmostEqual(checks_of(result)[0]['regression'], 0.05)
    self.assertIn("9 tests are new: limits on changes don't check them", g.render(result, 'text'))
    # `min` and `max` are about all the commit's runs
    self.assertEqual(checks_of(check_gate(new, self.ref, [{'metric': 'psnr', 'min': 80}]))[0]['new'], 90)

  def test_renames_every_input(self):
    g = gate_module()
    renamed = [{**r, 'test_input_path': f"v2/{r['test_input_path']}"} for r in self.worse]
    for older_server in (False, True):
      result = check_gate(renamed, self.ref, [MEDIAN, EACH], older_server=older_server)
      self.assertEqual((result['verdict'], [c['status'] for c in checks_of(result)]), ('undecidable', ['unknown', 'unknown', 'pass']))
      self.assertEqual(g.status_description(result), 'undecidable: no test in common with the reference')
      self.assertIn('compare them yourself', g.render(result, 'text'))
    # nothing differs when nothing is compared
    bits = check_gate(renamed, self.ref, [], require_bit_accuracy=True, answer={'bit_accuracy': {'checked': 0, 'mismatched': 0, 'unavailable': 0}})
    self.assertEqual((bits['verdict'], checks_of(bits)[-1]['message']), ('undecidable', 'no test in common with the reference'))
    # the runs of a rule's scope only
    night = [r if r['configurations'] == ['easy'] else {**r, 'test_input_path': f"v2/{r['test_input_path']}"} for r in changed(self.ref)]
    result = check_gate(night, self.ref, [{**MEDIAN, 'configuration': 'hard'}])
    self.assertEqual((result['verdict'], checks_of(result)[0]['message']), (
      'undecidable', "no test in common with the reference with the configuration `hard`. Its tests there didn't run: street.jpg, park.jpg, beach.jpg"))

  def test_stops_returning_the_metric_where_it_is_bad(self):
    g = gate_module()
    # NaN, infinite and null are sent and saved as null
    for gone in ({}, {'psnr': math.nan}, {'psnr': math.inf}, {'psnr': None}):
      new = [r if r['configurations'] == ['easy'] else run(r['id'], r['test_input_path'], 'hard', **gone) for r in changed(self.ref)]
      for older_server in (False, True):
        with self.subTest(gone=gone, older_server=older_server):
          result = check_gate(new, self.ref, [MEDIAN, EACH], older_server=older_server)
          self.assertEqual([c['status'] for c in checks_of(result)], ['fail', 'fail', 'pass'])
          check = checks_of(result)[0]
          self.assertEqual((check['lost_values']['count'], check['limit_exceeded'], check['regression']), (3, False, 0))
          self.assertEqual(g.describe_check(check), 'psnr, median: 3 runs lost their value')
          self.assertIn('FAIL: 3 runs lost their value', g.render(result, 'text'))
          self.assertIn('psnr: missing, NaN or infinite on street.jpg (linux, hard)', g.render(result, 'text'))
      self.assertIn('street.jpg (linux, hard) (was 20 dB)', g.render(check_gate(new, self.ref, [MEDIAN]), 'markdown'))
    # some metrics only have a value for some runs
    ignored = [{**rule, 'missing_values': 'ignore'} for rule in (MEDIAN, EACH)]
    self.assertEqual(check_gate(new, self.ref, ignored)['verdict'], 'pass')
    # a limit on the values themselves doesn't see them: said, not failed
    result = check_gate(new, self.ref, [{'metric': 'psnr', 'per_test_min': 30}])
    self.assertEqual(result['verdict'], 'pass')
    self.assertIn("Limits on values don't check them", g.render(result, 'text'))

  def test_no_run_returns_the_metric(self):
    new = [run(r['id'] + 1000, r['test_input_path'], r['configurations'][0], psnr_y=1.) for r in self.ref]
    check = checks_of(check_gate(new, self.ref, [MEDIAN]))[0]
    self.assertEqual((check['status'], check['message']), ('fail', 'no values of psnr in the new runs. The reference has some, e.g. on street.jpg (linux, easy), street.jpg (linux, hard), park.jpg (linux, easy) and 3 more'))
    check = checks_of(check_gate(new, self.ref, [{'metric': 'psnr_z', 'min': 1}]))[0]
    self.assertEqual((check['status'], check['message']), ('fail', 'no values of psnr_z in the new runs. Did you mean psnr_y?'))

  def test_failed_runs_are_not_lost_values(self):
    """They have their own limit"""
    new = changed(self.ref)
    new[0].update(is_failed=True, metrics={})
    result = check_gate(new, self.ref, [MEDIAN, EACH], max_failed_runs=1)
    self.assertEqual(result['verdict'], 'pass')
    # nor what the reference returned before it failed, for the limits on all the runs
    ref = reference_runs()
    ref[0]['is_failed'] = True
    new[0].update(is_failed=False)
    self.assertEqual([c['status'] for c in checks_of(check_gate(new, ref, [MEDIAN, EACH]))], ['pass', 'fail', 'pass'])

  def test_older_servers_dont_say_what_is_gone(self):
    """The gate fails for what it can be sure of, and says the rest"""
    ref = [*self.ref, run(90, 'text.jpg', other=1.)]
    new = [*changed(self.ref[1:]), run(1090, 'text.jpg', other=1.), run(1010, 'street.jpg')]
    # one of the reference's runs has no psnr: is it this one? Not text.jpg's, but the gate can't tell
    result = check_gate(new, ref, [MEDIAN], older_server=True)
    check = checks_of(result)[0]
    self.assertEqual((result['verdict'], check.get('lost_values')), ('pass', None))
    self.assertEqual(check['note'], "1 run may have lost its value: QA-Board's server is too old to say if it is gone, upgrade it")
    self.assertEqual(checks_of(check_gate(new, ref, [MEDIAN]))[0]['lost_values']['count'], 1)

  def test_points_the_gate_at_another_reference(self):
    g = gate_module()
    def changes(new, old, **options):
      config = g.parse_config({'project': {'reference_branch': 'main'}, 'gate': new})
      return [(c['text'], c['looser']) for c in g.rules_changes(config, old)]
    self.assertEqual(changes({'reference': 'my-branch'}, {'reference': 'main'}), [('compared with: main → my-branch', True)])
    self.assertEqual(changes({'reference': 'my-branch'}, {'rules': []}), [('compared with: main → my-branch', True)])
    # written or not, it's the same
    self.assertEqual(changes({'reference': 'main'}, {'rules': []}), [])
    self.assertEqual(changes({}, {'reference': 'main'}), [])
    # a gate that starts loosens nothing
    self.assertEqual(changes({'reference': 'v2'}, {}), [])
    # `qa gate --reference` isn't the commit's doing
    config = g.parse_config({'gate': {'reference': 'main'}})
    config.reference = 'v1.2'
    self.assertEqual(g.rules_changes(config, {'reference': 'main'}), [])
    # the owners can refuse it
    answer = {'project_gate': {'on_looser_rules': 'fail'}, 'reference': {'id': REF_SHA, 'batch': 'default', 'runs': {'total': 6, 'valid': 6}, 'gate': {'reference': 'main', 'rules': [MEDIAN]}}}
    result = check_gate(changed(self.ref), self.ref, [MEDIAN], reference='my-branch', answer=answer)
    self.assertEqual((result['verdict'], checks_of(result)[-1]['looser']), ('fail', ['compared with: main → my-branch']))


class TestPairs(unittest.TestCase):
  def test_a_reference_run_counts_as_often_as_it_is_matched(self):
    ref = [run(1, 'a.jpg', psnr=20.), run(2, 'b.jpg', psnr=40.)]
    # 3 runs of a, by a new parameter: nothing changed
    new = [{**run(10 + i, 'a.jpg', psnr=20.), 'extra_parameters': {'seed': i}} for i in range(3)] + [run(20, 'b.jpg', psnr=40.)]
    for aggregate in ('median', 'mean', 'sum'):
      check = checks_of(check_gate(new, ref, [{**MEDIAN, 'aggregate': aggregate}]))[0]
      self.assertEqual((check['status'], check['regression'], check['tests_compared']), ('pass', 0, 4), aggregate)
      self.assertEqual(check['compared_with_others'], '3 of 4 runs are compared with other settings')

  def test_says_which_pairs_are_not_the_same_test(self):
    g = gate_module()
    ref = reference_runs()
    self.assertNotIn('compared_with_others', checks_of(check_gate(changed(ref), ref, [MEDIAN]))[0])
    result = check_gate(changed(ref, configurations=['v2']), ref, [MEDIAN, EACH])
    # once, whatever how many rules
    self.assertEqual(g.render(result, 'text').count('6 of 6 runs are compared with other settings'), 1)
    # the same path in another database can be another input
    new = [{**r, 'test_input_database': '/data2'} if i < 2 else r for i, r in enumerate(changed(ref))]
    new[2]['configurations'] = ['v2']
    check = checks_of(check_gate(new, ref, [MEDIAN]))[0]
    self.assertEqual(check['compared_with_others'], '1 of 6 runs is compared with other settings, 2 with the input of another database')

  def test_new_metrics_are_skipped(self):
    ref = [run(1, 'a.jpg', psnr=20.), run(2, 'b.jpg', psnr=20.)]
    new = [run(11, 'a.jpg', psnr=20., latency_p99=3.), run(12, 'b.jpg', psnr=20., latency_p99=3.)]
    for older_server in (False, True):
      result = check_gate(new, ref, [{'metric': 'latency_p99', 'max_regression': '1%'}], older_server=older_server)
      self.assertEqual((result['verdict'], checks_of(result)[0]['message']), ('pass', 'the reference has no values of latency_p99'))
    # the reference has it, on a test that didn't run
    ref.append(run(3, 'c.jpg', latency_p99=1.))
    result = check_gate(new, ref, [{'metric': 'latency_p99', 'max_regression': '1%'}])
    self.assertEqual((result['verdict'], checks_of(result)[0]['message']), ('undecidable', 'no test in common with the reference'))
    # new tests, for the rule that comes with them: nothing to regress from
    new.append({**run(13, 'd.jpg', psnr=1.), 'data': {'batch': 'perf'}})
    result = check_gate(new, ref, [{**MEDIAN, 'batch': 'perf'}])
    self.assertEqual((result['verdict'], checks_of(result)[0]['message']), ('pass', 'the reference has no values of psnr in the runs from `qa batch perf`'))


class TestNewTests(unittest.TestCase):
  """Runs matched with a reference run that another run of the commit already is. How that could hide a regression: test_gate_red_team.py"""
  def setUp(self):
    self.ref = reference_runs()
    self.new = changed(self.ref)

  def check_new(self, added, rules=(MEDIAN, EACH), new=None, **kwargs):
    result = check_gate([*(new or self.new), *added], self.ref, list(rules), **kwargs)
    return result, [(c['status'], c.get('tests_compared')) for c in checks_of(result) if c['metric']]

  def test_a_new_configuration(self):
    g = gate_module()
    added = [run(100 + i, f'{scene}.jpg', 'harder', psnr=10.) for i, scene in enumerate(SCENES)]
    result, checks = self.check_new(added)
    self.assertEqual((result['verdict'], checks), ('pass', [('pass', 6), ('pass', 6)]))
    for check in checks_of(result):
      self.assertNotIn('compared_with_others', check)
    self.assertEqual(result['batches'][0]['new_tests']['count'], 3)
    self.assertIn("3 tests are new (street.jpg (linux, harder), park.jpg (linux, harder), beach.jpg (linux, harder)): limits on changes don't check them", g.render(result, 'text'))
    # limits on values check them
    _, [(status, _)] = self.check_new(added, [{'metric': 'psnr', 'per_test_min': 15}])
    self.assertEqual(status, 'fail')
    # the others are still compared
    result, checks = self.check_new(added, new=changed(self.ref, 0.95))
    self.assertEqual((result['verdict'], checks), ('fail', [('fail', 6), ('fail', 6)]))

  def test_whatever_differs(self):
    for changes in ({'platform': 'arm'}, {'extra_parameters': {'gain': 3}}, {'configurations': ['easy', {'gain': 3}]}, {'test_input_path': 'moved.jpg'}):
      with self.subTest(changes):
        ref = [{**r, 'test_input_metadata': {'id': r['test_input_path']}} for r in self.ref]
        added = {**ref[0], 'id': 99, 'metrics': {'psnr': 1.}, **changes}
        result = check_gate([*changed(ref), added], ref, [MEDIAN, EACH])
        self.assertEqual((result['verdict'], checks_of(result)[1]['tests_compared'], result['batches'][0]['new_tests']['count']), ('pass', 6, 1))

  def test_a_rule_for_new_tests_only(self):
    added = [run(100, 'street.jpg', 'harder', psnr=10.)]
    result, _ = self.check_new(added, [{**EACH, 'configuration': 'harder'}])
    self.assertEqual((result['verdict'], checks_of(result)[0]['status'], checks_of(result)[0]['message']),
                     ('pass', 'skip', 'the reference has no values of psnr in the runs with the configuration `harder`'))

  def test_a_new_test_has_no_value_to_lose(self):
    added = [run(100, 'street.jpg', 'harder', other=10.)]
    result, checks = self.check_new(added)
    self.assertEqual((result['verdict'], checks), ('pass', [('pass', 6), ('pass', 6)]))

  def test_an_older_server_doesnt_say_enough(self):
    added = [run(100, 'street.jpg', 'harder', psnr=10.)]
    result, checks = self.check_new(added, [EACH], older_server=True)
    self.assertEqual((result['verdict'], checks), ('fail', [('fail', 7)]))

  def test_two_databases(self):
    """The same paths in both: each is compared with its own"""
    ref = [run(1, 'a.jpg', psnr=20.), {**run(2, 'a.jpg', psnr=40.), 'test_input_database': '/data2'}]
    result = check_gate(changed(ref), ref, [EACH])
    self.assertEqual((result['verdict'], checks_of(result)[0]['tests_compared'], checks_of(result)[0]['regression']), ('pass', 2, 0))
    # a database that wasn't there has new tests
    result = check_gate(changed(ref), ref[1:], [EACH])
    self.assertEqual((result['verdict'], checks_of(result)[0]['tests_compared'], result['batches'][0]['new_tests']['count']), ('pass', 1, 1))
    # one that moved has the same ones
    result = check_gate(changed(ref[:1], 0.95), ref[1:], [EACH])
    self.assertEqual((result['verdict'], checks_of(result)[0]['tests_compared']), ('fail', 1))


class TestDivergedRuns(unittest.TestCase):
  """The series of a training ended NaN: the SDK sends the last finite value as the metric, and `data.not_finite`"""
  def setUp(self):
    self.ref = reference_runs()

  def diverged(self, runs, *positions, metric='psnr'):
    return [{**r, 'data': {**r['data'], 'not_finite': {metric: 120}}} if i in positions else r for i, r in enumerate(runs)]

  def test_a_diverged_run_lost_its_value(self):
    # its last finite value is as good as the reference's
    new = self.diverged(changed(self.ref), 1)
    for rule in (MEDIAN, EACH, {'metric': 'psnr', 'max_change': '1%'}, {'metric': 'ps*', 'max_regression': '1%'}):
      check = checks_of(check_gate(new, self.ref, [rule]))[0]
      self.assertEqual((check['status'], check['lost_values']['count'], check['lost_values']['tests'][0]['ref']), ('fail', 1, 20.), rule)
      self.assertEqual(checks_of(check_gate(new, self.ref, [{**rule, 'missing_values': 'ignore'}]))[0]['status'], 'pass', rule)
    # its last value doesn't count either: a bad one says nothing more
    worse = [{**r, 'metrics': {'psnr': 1.}} if i == 1 else r for i, r in enumerate(new)]
    check = checks_of(check_gate(worse, self.ref, [{**EACH, 'missing_values': 'ignore'}]))[0]
    self.assertEqual((check['status'], check['tests_compared']), ('pass', 5))
    # ignoring it isn't what to do: the runs that don't return it anymore are told so
    g = gate_module()
    result = check_gate(new, self.ref, [MEDIAN])
    self.assertEqual(g.describe_check(checks_of(result)[0]), 'psnr, median: 1 run ended NaN or infinite')
    self.assertIn('    psnr: ended NaN or infinite on street.jpg (linux, hard) (was 20 dB)\n', g.render_text(result))
    # a run that failed is counted with the failed runs
    failed = [{**r, 'is_failed': True} if i == 1 else r for i, r in enumerate(new)]
    self.assertEqual([c['status'] for c in checks_of(check_gate(failed, self.ref, [MEDIAN]))], ['pass', 'fail'])

  def test_limits_on_values_need_no_reference(self):
    g = gate_module()
    new = self.diverged(changed(self.ref), 1)
    limits = [{'metric': 'psnr', 'min': 10}, {'metric': 'psnr', 'max': 50, 'aggregate': 'max'}, {'metric': 'psnr', 'per_test_min': 10}]
    for ref in (self.ref, self.diverged(self.ref, 1), [{**r, 'metrics': {}} for r in self.ref], []):
      for check in checks_of(check_gate(new, ref, limits))[:3]:
        self.assertEqual((check['status'], check['diverged']['count'], check['diverged']['tests'][0]['step']), ('fail', 1, 120))
        self.assertNotIn('lost_values', check)
        self.assertEqual(g.describe_check(check), "psnr ended NaN or infinite in 1 run: street.jpg (linux, hard)")
    self.assertEqual({c['status'] for c in checks_of(check_gate(new, self.ref, [{**limit, 'missing_values': 'ignore'} for limit in limits]))}, {'pass'})
    # the limit is broken too: both are said
    check = checks_of(check_gate(new, self.ref, [{'metric': 'psnr', 'min': 100}]))[0]
    self.assertEqual((check['status'], check['message']), ('fail', ''))
    self.assertIn('ended NaN or infinite in 1 run', check['note'])

  def test_every_run_diverged(self):
    new = self.diverged(changed(self.ref), *range(6))
    for rule in (MEDIAN, {'metric': 'psnr', 'min': 10}):
      check = checks_of(check_gate(new, self.ref, [rule]))[0]
      self.assertEqual(check['status'], 'fail')
      self.assertIn('no values of psnr in the new runs: psnr ended NaN or infinite in 6 runs', check['message'])

  def test_a_reference_that_diverged_is_no_reference(self):
    # its last finite value was excellent: not something to regress from
    ref = self.diverged([{**r, 'metrics': {'psnr': 99.}} if i == 1 else r for i, r in enumerate(self.ref)], 1)
    check = checks_of(check_gate(changed(self.ref), ref, [EACH]))[0]
    self.assertEqual((check['status'], check['tests_compared']), ('pass', 5))
    # both diverged: nothing got worse
    self.assertEqual(checks_of(check_gate(self.diverged(changed(self.ref), 1), ref, [MEDIAN]))[0]['status'], 'pass')
    # all of it: like a metric it doesn't have
    self.assertEqual(checks_of(check_gate(changed(self.ref), self.diverged(self.ref, *range(6)), [MEDIAN]))[0]['status'], 'skip')

  def test_a_rules_own_reference(self):
    result = check_gate(self.diverged(changed(self.ref), 1), self.ref, [{**MEDIAN, 'reference': 'last-release'}], references={'last-release': self.ref})
    self.assertEqual(checks_of(result)[0]['lost_values']['count'], 1)


class TestBitAccuracy(unittest.TestCase):
  def test_a_run_that_writes_none_of_its_references_files(self):
    ref = reference_runs()
    data = comparison(changed(ref), ref, bit_accuracy={'checked': 6, 'mismatched': 1, 'unavailable': 0, 'missing_files': 1, 'added_files': 0})
    data['tests'][0].update(bit_accurate=False, bit_accuracy_mismatch=[], bit_accuracy_missing=['out.png'])
    g = gate_module()
    check = g.evaluate_batch(data, g.parse_config({'gate': {'require_bit_accuracy': True}}), {})['checks'][-1]
    self.assertEqual((check['status'], [(t['test'], t['files']) for t in check['differing_tests']]), ('fail', [('street.jpg (linux, easy)', ['out.png (missing)'])]))

  def bit_accuracy(self, required, project=None, counts=None, changes=None):
    ref = reference_runs()
    counts = {'checked': 6, 'mismatched': 0, 'unavailable': 0, 'missing_files': 0, 'added_files': 0, **(counts or {})}
    data = comparison(changed(ref), ref, bit_accuracy={k: v for k, v in counts.items() if v is not None})
    for index, change in (changes or {}).items():
      data['tests'][index].update({'bit_accurate': True, 'bit_accuracy_mismatch': [], **change})
    g = gate_module()
    config = g.parse_config({'gate': {'require_bit_accuracy': required}})
    g.apply_project_gate(config, {'rules': [], 'require_bit_accuracy': project} if project is not None else None)
    check = g.evaluate_batch(data, config, {})['checks'][-1]
    return check, g.table_rows({'checks': [check]})[0], note_lines([check])

  def test_missing_files_are_noted_and_strict_fails_on_them(self):
    counts, changes = {'missing_files': 2, 'added_files': 1}, {0: {'bit_accuracy_missing': ['out.png', 'mask.png']}, 1: {'bit_accuracy_missing': ['out.png'], 'bit_accuracy_added': ['new.png']}}
    check, row, notes = self.bit_accuracy(True, counts=counts, changes=changes)
    self.assertEqual((check['status'], row[1], row[4]), ('pass', '0 of 6 runs differ', 'identical outputs'))
    self.assertEqual(notes, ["bit accuracy: 2 runs don't write files that their reference run has (street.jpg (linux, easy): out.png and 1 more, street.jpg (linux, hard): out.png). "
                             "`require_bit_accuracy: strict` fails for them; 1 run writes files that its reference run doesn't have (street.jpg (linux, hard): new.png)"])
    check, row, notes = self.bit_accuracy('strict', counts=counts, changes=changes)
    self.assertEqual((check['status'], row[1], row[4]), ('fail', '2 of 6 runs differ', 'identical outputs, none missing'))
    self.assertEqual([t['files'] for t in check['differing_tests']], [['out.png (missing)', 'mask.png (missing)'], ['out.png (missing)']])
    self.assertEqual(len(notes), 1)
    # new files never fail it
    self.assertEqual(self.bit_accuracy('strict', counts={'added_files': 1}, changes={0: {'bit_accuracy_added': ['new.png']}})[0]['status'], 'pass')

  def test_new_tests_have_no_files_to_compare(self):
    """The server compared them with another configuration's"""
    ref, g = reference_runs(), gate_module()
    added = run(100, 'street.jpg', 'harder', psnr=10.)
    for required, files in ((True, {'bit_accurate': False, 'bit_accuracy_mismatch': ['out.png']}), ('strict', {'bit_accurate': False, 'bit_accuracy_mismatch': ['out.png'], 'bit_accuracy_missing': ['a'], 'bit_accuracy_added': ['b']}),
                            ('strict', {'bit_accurate': None})):
      for same in (True, False):
        data = comparison([*changed(ref), added], ref)
        for test in data['tests']:
          test.update({'bit_accurate': True, 'bit_accuracy_mismatch': []} if test['id'] != 100 else files)
        if not same:
          next(t for t in data['tests'] if t['id'] != 100).update(bit_accurate=False, bit_accuracy_mismatch=['out.png'])
        count = lambda is_it: sum(1 for t in data['tests'] if is_it(t))
        data['bit_accuracy'] = {'checked': count(lambda t: t['bit_accurate'] is not None), 'mismatched': count(lambda t: t['bit_accurate'] is False), 'unavailable': count(lambda t: t['bit_accurate'] is None),
                                'missing_files': count(lambda t: t.get('bit_accuracy_missing')), 'added_files': count(lambda t: t.get('bit_accuracy_added'))}
        check = g.evaluate_batch(data, g.parse_config({'gate': {'require_bit_accuracy': required}}), {})['checks'][-1]
        self.assertEqual((check['status'], check['checked'], len(check.get('differing_tests') or [])), ('pass', 6, 0) if same else ('fail', 6, 1), (required, files, same))

  def test_strict_with_an_older_server(self):
    check, _, _ = self.bit_accuracy('strict', counts={'missing_files': None, 'added_files': None})
    self.assertEqual((check['status'], check['message']), ('unknown', "QA-Board's server is too old to say if some files are missing, upgrade it"))
    self.assertEqual(self.bit_accuracy(True, counts={'missing_files': None, 'added_files': None})[0]['status'], 'pass')

  def test_the_stricter_of_the_commits_and_the_projects(self):
    missing = {'counts': {'missing_files': 1}, 'changes': {0: {'bit_accuracy_missing': ['out.png']}}}
    for ours, project, status, source in ((True, 'strict', 'fail', 'project'), ('strict', True, 'fail', None), (False, 'strict', 'fail', 'project'), (True, True, 'pass', None)):
      check, _, _ = self.bit_accuracy(ours, project, **missing)
      self.assertEqual((check['status'], check.get('source')), (status, source), (ours, project))

  def test_loosening_it_is_said(self):
    g = gate_module()
    changes = lambda old, new: [(c['text'], c['looser']) for c in g.rules_changes(g.parse_config({'gate': {'require_bit_accuracy': new}}), {'require_bit_accuracy': old})]
    self.assertEqual(changes('strict', True), [('bit accuracy required: strict → yes', True)])
    self.assertEqual(changes(True, 'strict'), [('bit accuracy required: yes → strict', False)])
    self.assertEqual(changes('strict', False), [('bit accuracy required: strict → no', True)])
    with self.assertRaisesRegex(g.GateConfigError, "expected true, false or strict, got 'strictly'"):
      g.parse_config({'gate': {'require_bit_accuracy': 'strictly'}})


class TestWhatItsComparedWith(unittest.TestCase):
  """A commit chooses what it's compared with: reviewers should see when that changes, and only then"""
  def change(self, gate=None, branch=None, reference_gate=None, detected='main', **server):
    g = gate_module()
    config = g.parse_config({'gate': gate or {}, 'project': {'reference_branch': branch} if branch else {}})
    # as the command does, from git
    config.default_reference = config.default_reference or detected
    known = {'reference_branch': None, 'default_branch': 'main', 'project_reference_branch': 'main', **server}
    return [c['text'] for c in g.rules_changes(config, reference_gate or {}, {k: v for k, v in known.items() if v != 'unsaid'}) if c['looser']]

  def test_writing_down_the_branch_that_was_used_is_no_change(self):
    for name in ('main', 'origin/main'):
      self.assertEqual(self.change({'reference': name}, reference_gate={'max_failed_runs': 0}), [])
      self.assertEqual(self.change({}, reference_gate={'reference': name}), [])
      self.assertEqual(self.change(branch=name), [])
      self.assertEqual(self.change(branch='main', reference_branch=name), [])
      # the CI's clone says another branch is the default one
      self.assertEqual(self.change({'reference': name}, reference_gate={'max_failed_runs': 0}, detected='feature'), [])

  def test_another_branch(self):
    self.assertEqual(self.change({'reference': 'old'}, reference_gate={'reference': 'main'}), ['compared with: main → old'])
    self.assertEqual(self.change({'reference': 'old'}, reference_gate={'max_failed_runs': 0}), ['compared with: main → old'])
    self.assertEqual(self.change(branch='old'), ['compared with: main → old'])
    self.assertEqual(self.change(branch='old', reference_branch='develop', project_reference_branch='develop'), ['compared with: develop → old'])
    # removed: it's the default branch again
    self.assertEqual(self.change(reference_branch='release', project_reference_branch='release'), ['compared with: release → main'])
    self.assertEqual(self.change(reference_branch='release'), ['compared with: release → main'])

  def test_a_commit_that_points_at_its_own_branch(self):
    # its reference is on that branch, and its qaboard.yaml says the same
    self.assertEqual(self.change(branch='mine', reference_branch='mine'), ['compared with: main → mine'])
    self.assertEqual(self.change(branch='develop', reference_branch='develop', project_reference_branch='develop'), [])

  def test_gate_reference_wins(self):
    self.assertEqual(self.change({'reference': 'v1'}, branch='old', reference_gate={'reference': 'v1'}), [])

  def test_unknown_is_not_a_change(self):
    unknown = {'default_branch': None, 'project_reference_branch': None}
    self.assertEqual(self.change(branch='mine', **unknown), [])
    self.assertEqual(self.change(branch='mine', **dict.fromkeys(('reference_branch', 'default_branch', 'project_reference_branch'), 'unsaid')), [])


class TestMissingTests(unittest.TestCase):
  def setUp(self):
    self.ref = reference_runs()
    self.new = [r for r in changed(self.ref) if r['test_input_path'] != 'beach.jpg']

  def test_a_limit(self):
    g = gate_module()
    result = check_gate(self.new, self.ref, [], max_missing_tests=1)
    check = checks_of(result)[-1]
    self.assertEqual((check['kind'], check['new'], check['limit'], check['status'], result['verdict']), ('max_missing_tests', 2, 1, 'fail', 'fail'))
    self.assertRegex(g.render(result, 'text'), r"tests of the reference that didn't run +2 +at most 1 +FAIL")
    self.assertEqual(g.status_description(result), "fail: tests of the reference that didn't run: 2 (limit: at most 1)")
    self.assertEqual(check_gate(self.new, self.ref, [], max_missing_tests=2)['verdict'], 'pass')
    # the owners', on top
    result = check_gate(self.new, self.ref, [], max_missing_tests=5, answer={'project_gate': {'max_missing_tests': 0}})
    self.assertEqual((checks_of(result)[-1]['source'], checks_of(result)[-1]['limit'], result['verdict']), ('project', 0, 'fail'))

  def test_when_we_cant_tell(self):
    result = check_gate(self.new, self.ref, [], max_missing_tests=0, older_server=True)
    self.assertEqual((result['verdict'], result['batches'][0]['missing_tests']), ('undecidable', None))
    self.assertIn('upgrade it to check max_missing_tests', checks_of(result)[-1]['message'])
    # some runs are still to come
    pending = [{**r, 'is_pending': True} if i == 0 else r for i, r in enumerate(self.new)]
    result = check_gate(pending, self.ref, [], max_missing_tests=0)
    self.assertEqual((checks_of(result)[-1]['status'], result['batches'][0]['missing_tests']), ('unknown', None))

  def test_only_those_in_a_rules_scope(self):
    g = gate_module()
    rules = [{**MEDIAN, 'configuration': 'hard'}, {**MEDIAN, 'input': 'street.jpg'}]
    result = check_gate(self.new, self.ref, rules)
    self.assertEqual([c.get('note') for c in checks_of(result)], ["1 test of the reference with the configuration `hard` didn't run", None, None])
    self.assertIn("psnr, median [configuration hard]: 1 test of the reference", g.render(result, 'text'))

  def test_configuration(self):
    g = gate_module()
    for value in (-1, True, '2', 1.5):
      with self.assertRaisesRegex(g.GateConfigError, 'gate.max_missing_tests: expected a number of tests'):
        g.parse_config({'gate': {'max_missing_tests': value}})
    def changes(new, old):
      return [(c['text'], c['looser']) for c in g.rules_changes(g.parse_config({'gate': new}), {'rules': [], **old})]
    text = 'tests of the reference that may not run: '
    self.assertEqual(changes({'max_missing_tests': 2}, {'max_missing_tests': 0}), [(f'{text}0 → 2', True)])
    self.assertEqual(changes({}, {'max_missing_tests': 0}), [(f'{text}0 → any number', True)])
    self.assertEqual(changes({'max_missing_tests': 0}, {}), [(f'{text}any number → 0', False)])


class TestWithoutReference(unittest.TestCase):
  """A project's first pull request"""
  def test_limits_on_values_are_decided(self):
    new = changed(reference_runs())
    values = [{'metric': 'psnr', 'min': 25}, {'metric': 'psnr', 'per_test_min': 10}]
    for older_server in (False, True):
      result = check_gate(new, [], values, older_server=older_server)
      self.assertEqual((result['verdict'], [c['status'] for c in checks_of(result)]), ('pass', ['pass'] * 3))
      # one that needs it
      result = check_gate(new, [], [*values, MEDIAN], older_server=older_server, max_missing_tests=0)
      self.assertEqual((result['verdict'], [c['status'] for c in checks_of(result)]), ('undecidable', ['pass', 'pass', 'unknown', 'pass', 'unknown']))
      self.assertEqual(checks_of(result)[2]['message'], 'no reference to compare with')
      # one that fails
      result = check_gate(new, [], [{'metric': 'psnr', 'min': 99}, MEDIAN], older_server=older_server)
      self.assertEqual(result['verdict'], 'fail')
    self.assertEqual(check_gate(new, [], [], require_bit_accuracy=True, answer={'bit_accuracy': {'checked': 0, 'mismatched': 0, 'unavailable': 0}})['verdict'], 'undecidable')

  def test_the_commits_runs_must_be_done(self):
    new = changed(reference_runs())
    new[0]['is_pending'] = True
    self.assertEqual(check_gate(new, [], [{'metric': 'psnr', 'min': 99}])['verdict'], 'undecidable')
    self.assertEqual(check_gate([], [], [])['verdict'], 'undecidable')
    self.assertEqual(check_gate([], reference_runs(), [], max_missing_tests=0)['verdict'], 'undecidable')


class TestRules(unittest.TestCase):
  """The keys of rules"""
  def parse(self, *rules):
    return gate_module().parse_config({'gate': {'rules': list(rules)}}).rules

  def refuses(self, rule, message):
    with self.assertRaisesRegex(gate_module().GateConfigError, message):
      self.parse(rule)

  def setUp(self):
    self.ref = [run(i, f'{i}.jpg', psnr=30., latency_mean=5., latency_p99=10., unsafe=0) for i in range(1, 11)]
    self.new = [{**r, 'id': r['id'] + 100, 'metrics': dict(r['metrics'])} for r in self.ref]

  def test_several_metrics(self):
    rules = self.parse({'metric': ['psnr', 'ssim', 'psnr'], 'max_regression': '1%', 'per_test_max_regression': '5%'})
    self.assertEqual([(r.metric, r.kind) for r in rules], [(m, k) for m in ('psnr', 'ssim') for k in ('max_regression', 'per_test_max_regression')])
    # the same as a rule for each
    g = gate_module()
    self.assertEqual(g.rules_changes(g.parse_config({'gate': {'rules': [{'metric': ['psnr', 'ssim'], 'min': 1}]}}), {'rules': [{'metric': 'ssim', 'min': 1}, {'metric': 'psnr', 'min': 1}]}), [])
    self.refuses({'metric': [], 'min': 1}, 'expected a mapping with a `metric`')
    self.refuses({'metric': ['psnr', None], 'min': 1}, r'gate.rules\[0\].metric: expected a name, a list of names, or patterns like "latency_\*"')

  def test_patterns(self):
    g = gate_module()
    self.new[0]['metrics']['latency_p99'] = 20.
    rule = {'metric': 'latency_*', 'per_test_max_regression': '10%'}
    result = check_gate(self.new, self.ref, [rule])
    self.assertEqual([(c['metric'], c['pattern'], c['status']) for c in checks_of(result)[:2]], [('latency_mean', 'latency_*', 'pass'), ('latency_p99', 'latency_*', 'fail')])
    # they need every metric
    self.assertEqual(g.parse_config({'gate': {'rules': [rule, EACH]}}).metrics, [])
    # a metric that no run returns anymore isn't forgotten
    for r in self.new:
      del r['metrics']['latency_p99']
    check = checks_of(check_gate(self.new, self.ref, [rule]))[1]
    self.assertEqual((check['metric'], check['status']), ('latency_p99', 'fail'))
    self.assertIn('no values of latency_p99 in the new runs. The reference has some, e.g. on 1.jpg', check['message'])
    # older servers can't say it
    result = check_gate(self.new, self.ref, [rule], older_server=True)
    self.assertIn("don't see the metrics that this commit doesn't return anymore", result['batches'][0]['messages'][0])
    # nor when it's the test that's gone
    result = check_gate(self.new[1:], [*self.ref[1:], run(1, '1.jpg', latency_max=3.)], [{'metric': 'latency_m*', 'per_test_max_regression': '10%'}])
    self.assertEqual([(c['metric'], c['message']) for c in checks_of(result)[:2]], [('latency_mean', ''), ('latency_max', "no values of latency_max in the new runs: only tests that didn't run return it")])
    self.assertEqual(result['verdict'], 'fail')

  def test_a_pattern_matches_a_metric_without_a_direction(self):
    """Only its own check can't be decided. Named, it's an error: test_gate.py"""
    g = gate_module()
    rules = [{'metric': 'psn*', 'per_test_max_regression': '1%'}, {'metric': 'psn*', 'max_regression': '1%'}]
    def check(factor, rules=rules, ref=self.ref, new=None):
      result = check_gate(new or [{**r, 'metrics': {**r['metrics'], 'psnugget': r['metrics']['psnr'] * factor}} for r in changed(ref)],
                          [{**r, 'metrics': {**r['metrics'], 'psnugget': r['metrics']['psnr']}} for r in ref], rules)
      return result, [(c['metric'], c['status']) for c in checks_of(result) if c['metric']]
    for factor in (0.95, 1.05):
      result, checks = check(factor)
      self.assertEqual((result['verdict'], checks), ('undecidable', [('psnr', 'pass'), ('psnugget', 'unknown')] * 2))
      message = "it moved more than the limit, and nothing says whether smaller values of psnugget are better: declare it, qaboard.Metric(value, smaller_is_better=...)"
      for output in ('text', 'markdown', 'json'):
        self.assertIn(message, g.render(result, output))
      self.assertIn(f"5% {'lower' if factor < 1 else 'higher'}", g.render(result, 'text'))
    # it moved less: whichever way is better, it's within the limit
    result, checks = check(0.995)
    self.assertEqual((result['verdict'], {status for _, status in checks}), ('pass', {'pass'}))
    self.assertIn('nothing says which way is better: it moved less than the limit', g.render(result, 'text'))
    # another check still fails
    result, checks = check(0.95, [*rules, {'metric': 'psnr', 'min': 99}])
    self.assertEqual(result['verdict'], 'fail')
    # like for a limit in another unit
    result, checks = check(1, [{'metric': 'psn*', 'max_regression': '1 dB'}])
    self.assertEqual((result['verdict'], checks), ('undecidable', [('psnr', 'pass'), ('psnugget', 'unknown')]))
    self.assertIn('1 dB for psnugget, but it has no unit', checks_of(result)[1]['message'])
    with self.assertRaises(g.GateConfigError):
      check(1, [{'metric': 'psnugget', 'max_regression': '1 dB'}])
    # a new metric is skipped, like the others
    rules.append({'metric': 'psn*', 'max_regression': '1 dB'})
    new = [{**r, 'metrics': {**r['metrics'], 'psnew': 3.}} for r in changed(self.ref)]
    result = check_gate(new, self.ref, rules)
    self.assertEqual((result['verdict'], [c['status'] for c in checks_of(result) if c['metric'] == 'psnew']), ('pass', ['skip'] * 3))

  def test_lost_values_of_a_metric_without_a_direction_arent_all_that_is_wrong(self):
    from qaboard.gate.accept import CannotAccept, limit_needed
    ref = [{**r, 'metrics': {**r['metrics'], 'psnugget': 10.}} for r in self.ref]
    new = [{**r, 'metrics': {**r['metrics'], 'psnugget': 5.}} for r in changed(ref)]
    del new[0]['metrics']['psnugget']
    check = next(c for c in checks_of(check_gate(new, ref, [{'metric': 'psn*', 'max_regression': '1%'}])) if c['metric'] == 'psnugget')
    self.assertEqual((check['status'], check['lost_values']['count']), ('fail', 1))
    with self.assertRaises(CannotAccept):
      limit_needed(check)

  def test_patterns_that_match_nothing(self):
    result = check_gate(self.new, self.ref, [{'metric': 'speed_*', 'min': 1}])
    self.assertEqual((result['verdict'], checks_of(result)[0]['message']), ('fail', 'no metric matches `speed_*`: the new runs return psnr, latency_mean, latency_p99, unsafe'))
    # no runs in the scope: not there yet
    result = check_gate(self.new, self.ref, [{'metric': 'latency_*', 'min': 1, 'batch': 'perf'}])
    self.assertEqual((result['verdict'], checks_of(result)[0]['message']), ('undecidable', 'no runs from `qa batch perf` yet'))

  def test_names_that_look_like_patterns(self):
    for r in [*self.ref, *self.new]:
      r['metrics'].update({'mAP@[.5:.95]': 0.5, 'mAP@.': 0.1})
    result = check_gate(self.new, self.ref, [{'metric': 'mAP@[.5:.95]', 'min': 0.4}])
    self.assertEqual([(c['metric'], c.get('pattern')) for c in checks_of(result) if c['metric']], [('mAP@[.5:.95]', None)])

  def test_limits_on_each_run(self):
    g = gate_module()
    self.new[3]['metrics']['unsafe'] = 2
    self.new[4]['metrics']['unsafe'] = 1
    result = check_gate(self.new, self.ref, [{'metric': 'unsafe', 'max': 0}, {'metric': 'unsafe', 'per_test_max': 0}, {'metric': 'psnr', 'per_test_min': 30}])
    median, each, floor, _ = checks_of(result)
    self.assertEqual((median['status'], each['status'], floor['status']), ('pass', 'fail', 'pass'))
    self.assertIn('Use `per_test_max: 0` to check each run', median['note'])
    self.assertEqual((each['new'], each['worst']['test'], each['over_limit'], each['tests_compared']), (2, '4.jpg', 2, 10))
    self.assertEqual([(t['test'], t['id'], t['value']) for t in each['over_limit_tests']], [('4.jpg', 104, 2), ('5.jpg', 105, 1)])
    text = g.render(result, 'text')
    self.assertRegex(text, r'unsafe, each test \(worst: 4\.jpg\) +2 +at most 0 +FAIL: 2 of 10 tests are over')
    self.assertIn('unsafe on 5.jpg: 1', text)
    self.assertEqual(g.status_description(result), 'fail: unsafe, each test (worst: 4.jpg): 2, 1 other test over (limit: at most 0)')
    # what a failed run returned too
    self.new[3]['is_failed'] = True
    self.assertEqual(checks_of(check_gate(self.new, self.ref, [{'metric': 'unsafe', 'per_test_max': 0}]))[0]['new'], 2)
    self.refuses({'metric': 'unsafe', 'per_test_max': 0, 'aggregate': 'max'}, 'per_test_max checks each test')

  def test_allowed_tests(self):
    g = gate_module()
    for r in self.new[:2]:
      r['metrics']['latency_p99'] = 20.
    rule = {'metric': 'latency_p99', 'per_test_max_regression': '10%'}
    for allowed, status in ((None, 'fail'), (0, 'fail'), (1, 'fail'), (2, 'pass'), ('10%', 'fail'), ('19.9%', 'fail'), ('20%', 'pass'), ('29%', 'pass')):
      check = checks_of(check_gate(self.new, self.ref, [{**rule, 'allowed_tests': allowed}]))[0]
      self.assertEqual((check['status'], check['over_limit']), (status, 2), allowed)
    result = check_gate(self.new, self.ref, [{**rule, 'allowed_tests': 2}])
    text = g.render(result, 'text')
    self.assertRegex(text, r'10% worse, 2 tests may be over +pass: 2 of 10 tests are over')
    self.assertIn('latency_p99 on 2.jpg: 100.0% worse, 10 ms → 20 ms', text)
    # floats: 29% of 100 is 29
    self.assertEqual(self.parse({**rule, 'allowed_tests': '29%'})[0].allowed_count(100), 29)
    # the other limits on each test
    self.assertEqual(checks_of(check_gate(self.new, self.ref, [{'metric': 'latency_p99', 'per_test_max': 15, 'allowed_tests': 2}]))[0]['status'], 'pass')
    # values that are gone aren't allowed
    del self.new[5]['metrics']['latency_p99']
    self.assertEqual(checks_of(check_gate(self.new, self.ref, [{**rule, 'allowed_tests': 5}]))[0]['status'], 'fail')
    for value in (-1, True, 1.5, '2', '5 tests', '120%', '-5%'):
      self.refuses({**rule, 'allowed_tests': value}, 'allowed_tests: expected a number of tests, like 2, or a part of them, like 5%')
    self.refuses({'metric': 'psnr', 'max_regression': '1%', 'allowed_tests': 2}, "allowed_tests: it's how many tests may be over a limit on each test")

  def test_configurations_and_platforms(self):
    g = gate_module()
    configurations = [['base'], ['base', 'low-light'], [{'denoise': True, 'iso': 800}], ['base', {'model': 'v2'}]]
    for r, configuration in zip(self.new, configurations):
      r['configurations'] = configuration
    self.new[0]['platform'] = 'jetson-orin'
    def matched(**scope):
      return checks_of(check_gate(self.new, self.ref, [{'metric': 'psnr', 'min': 1, **scope}]))[0]
    for scope, count in ({'configuration': 'low-light'}, 1), ({'configuration': 'base'}, 3), ({'configuration': 'denoise=true'}, 1), ({'configuration': ['iso=*', 'model=v2']}, 2), \
                        ({'platform': 'jetson-*'}, 1), ({'platform': 'linux', 'configuration': 'base'}, 2):
      self.assertEqual(matched(**scope)['tests_matched'], count, scope)
    self.assertEqual(g.check_label(matched(configuration='low-light', platform='linux')), 'psnr, median [configuration low-light, platform linux]')
    # a typo isn't a rule that's off
    self.assertEqual((matched(platform='jetson')['status'], matched(platform='jetson')['message']), ('unknown', 'no runs on the platform `jetson` yet'))
    self.refuses({'metric': 'psnr', 'min': 1, 'configuration': {'a': 1}}, 'configuration: expected a name')

  def test_a_rules_own_reference(self):
    g = gate_module()
    release = [{**r, 'metrics': {**r['metrics'], 'latency_p99': 5.}} for r in self.ref]
    rules = [{'metric': 'latency_p99', 'max_regression': '10%'}, {'metric': 'latency_p99', 'max_regression': '10%', 'reference': 'last-release'}]
    result = check_gate(self.new, self.ref, rules, references={'last-release': release})
    main, own = checks_of(result)[:2]
    self.assertEqual((main['status'], own['status'], own['ref'], own['reference']), ('pass', 'fail', 5, 'last-release'))
    self.assertEqual(g.check_label(own), 'latency_p99, median [vs last-release]')
    reference = result['batches'][0]['references']['last-release']
    self.assertEqual((reference['id'], reference['type'], reference['runs']['total'], reference['status']), (REF_SHA, 'branch', 10, 'complete'))
    self.assertIn('Metrics diff vs last-release: http', g.render(result, 'text'))
    self.assertIn('[vs last-release](http', g.render(result, 'markdown'))
    # it has no results yet: its rules only
    result = check_gate(self.new, self.ref, rules, references={'last-release': []})
    main, own = checks_of(result)[:2]
    self.assertEqual((main['status'], own['status'], result['verdict']), ('pass', 'unknown', 'undecidable'))
    self.assertIn('last-release', own['message'])
    # asked once, also for the project's rules, and not for the gate's reference
    asked = []
    config = g.parse_config({'gate': {'reference': 'main', 'rules': [{**MEDIAN, 'reference': 'main'}]}})
    answer = {'project_gate': {'rules': [{**MEDIAN, 'reference': 'v1'}, {**EACH, 'reference': 'v1'}, {**EACH, 'reference': 'v2', 'label': 'nightly'}]}}
    def fetch(label, *reference):
      asked.append((label, *reference))
      return comparison(self.new, self.ref, **answer), None
    result = g.run_gate(config, 'p', SHA, fetch, {}, 'http://localhost:5151')
    self.assertEqual((asked, result['verdict']), ([('default',), ('default', 'v1')], 'pass'))
    # the server can't be reached for it
    fetch = lambda label, reference=None: (None, 'could not reach QA-Board') if reference else (comparison(self.new, self.ref, **answer), None)
    self.assertEqual(checks_of(g.run_gate(config, 'p', SHA, fetch, {}, 'http://localhost:5151'))[1]['message'], 'the reference v1: could not reach QA-Board')
    self.refuses({'metric': 'psnr', 'min': 1, 'reference': 'v1'}, "reference: min doesn't compare with a reference. Give it its own rule")
    self.refuses({'metric': 'psnr', 'max_regression': '1%', 'per_test_max': 1, 'reference': 'v1'}, "reference: per_test_max doesn't compare")

  def test_rules_that_warn(self):
    g = gate_module()
    self.new = [{**r, 'metrics': {**r['metrics'], 'psnr': 20.}} for r in self.new]
    result = check_gate(self.new, self.ref, [{**MEDIAN, 'on_fail': 'warn'}])
    self.assertEqual((result['verdict'], checks_of(result)[0]['status']), ('pass', 'warn'))
    self.assertRegex(g.render(result, 'text'), r'psnr, median +20 dB +30 dB +33\.3% worse +1% worse +warning')
    self.assertEqual(g.status_description(result), 'pass: 2 checks vs main, warning: psnr, median: 33.3% worse (limit: 1% worse)')
    # it doesn't block either when it can't be checked
    result = check_gate(self.new, self.ref, [{**MEDIAN, 'on_fail': 'warn', 'batch': 'perf'}])
    self.assertEqual((result['verdict'], checks_of(result)[0]['status']), ('pass', 'unknown'))
    self.refuses({**MEDIAN, 'on_fail': 'ignore'}, "on_fail: expected fail or warn, got 'ignore'")
    self.refuses({**MEDIAN, 'missing_values': 'warn'}, "missing_values: expected fail or ignore, got 'warn'")

  def test_the_owners_rules_take_all_of_them(self):
    rule = {'metric': ['psnr', 'latency_*'], 'per_test_max_regression': '1%', 'allowed_tests': '5%', 'missing_values': 'ignore', 'configuration': 'easy',
            'platform': 'linux', 'reference': 'v1', 'on_fail': 'warn'}
    result = check_gate(self.new, self.ref, [MEDIAN], references={'v1': self.ref}, answer={'project_gate': {'rules': [rule]}})
    self.assertEqual([(c['metric'], c.get('source'), c['status']) for c in checks_of(result) if c['metric']],
                     [('psnr', None, 'pass'), ('psnr', 'project', 'pass'), ('latency_mean', 'project', 'pass'), ('latency_p99', 'project', 'pass')])

  def test_failures_come_first_with_the_runs_to_open(self):
    g = gate_module()
    for i, r in enumerate(self.new[:7]):
      r['metrics']['psnr'] = 28.4 - i
    result = check_gate(self.new, self.ref, [{'metric': 'latency_p99', 'max': 12}, {**MEDIAN, 'max_regression': '5%'}, {'metric': 'psnr', 'min': 29, 'aggregate': 'mean'}])
    rows = [row[0] for row in g.table_rows(result['batches'][0])]
    self.assertEqual(rows, ['psnr, median', 'psnr, mean', 'latency_p99, median', 'failed runs'])
    # ...and the JSON keeps the rules' order
    self.assertEqual([c['metric'] for c in checks_of(result)], ['latency_p99', 'psnr', 'psnr', None])
    text = g.render(result, 'text')
    self.assertIn('psnr, median: start with 7.jpg (25.3% worse), 6.jpg (22.0% worse), 5.jpg (18.7% worse)', text)
    self.assertIn('psnr, mean: start with 7.jpg (22.4 dB), 6.jpg (23.4 dB), 5.jpg (24.4 dB)', text)
    # just over the limit: not `5.0% worse (limit: 5% worse)`
    self.assertEqual(g.describe_check({**checks_of(result)[1], 'regression': 0.0501}), 'psnr, median: 5.01% worse (limit: 5% worse)')


class TestLooserRules(unittest.TestCase):
  def changes(self, new, old, **gate):
    g = gate_module()
    config = g.parse_config({'gate': {'rules': new, **gate}})
    return [(c['text'], c['looser']) for c in g.rules_changes(config, {'rules': old})]

  def test_each_key(self):
    each = {'metric': 'psnr', 'per_test_max_regression': '5%'}
    for new, text, looser in (
      ({**each, 'allowed_tests': 2}, 'psnr, each test: tests allowed over the limit: 0 → 2', True),
      ({**each, 'allowed_tests': 0}, None, False),
      ({**each, 'missing_values': 'ignore'}, 'psnr, each test: missing values: fail → ignore', True),
      ({**each, 'on_fail': 'warn'}, 'psnr, each test: on fail: fail → warn', True),
      ({**each, 'configuration': 'easy'}, 'psnr, each test: every run → only the configuration easy', True),
      ({**each, 'platform': ['a', 'b']}, 'psnr, each test: every run → only the platforms a, b', True),
      ({**each, 'per_test_max_regression': '10%', 'allowed_tests': '5%'}, 'psnr, each test: 5% → 10%, tests allowed over the limit: 0 → 5%', True),
      # said, and it's the owners' and reviewers' to judge
      ({**each, 'reference': 'last-release'}, 'psnr, each test: compared with: the reference of the gate → last-release', False),
      ({**each, 'per_test_max_regression': '1%'}, 'psnr, each test: 5% → 1%', False),
    ):
      self.assertEqual(self.changes([new], [each]), [(text, looser)] if text else [])
      if looser:
        # the other way is stricter
        [(_, other)] = self.changes([each], [new])
        self.assertFalse(other, new)
    self.assertEqual(self.changes([{**each, 'allowed_tests': '1%'}], [{**each, 'allowed_tests': 9}])[0][1], True)
    self.assertEqual(self.changes([{**each, 'allowed_tests': '1%'}], [{**each, 'allowed_tests': '2%'}])[0][1], False)
    self.assertEqual(self.changes([{'metric': 'a', 'per_test_min': 1}], [{'metric': 'a', 'per_test_min': 2}]), [('a, each test, min: 2 → 1', True)])
    self.assertEqual(self.changes([{'metric': 'a', 'per_test_max': 1}], [{'metric': 'a', 'per_test_max': 2}]), [('a, each test, max: 2 → 1', False)])
    self.assertEqual(self.changes([{**each, 'allowed_tests': 1, 'on_fail': 'warn'}], []), [('psnr, each test: new (5%, 1 test may be over, only warns)', False)])

  def test_a_rule_that_warns_next_to_one_that_fails(self):
    warns, fails = {**MEDIAN, 'on_fail': 'warn'}, {**MEDIAN, 'max_regression': '5%'}
    self.assertEqual(self.changes([fails, warns], [warns, fails]), [])
    self.assertEqual(self.changes([warns, {**fails, 'max_regression': '9%'}], [warns, fails]), [('psnr, median, max regression: 5% → 9%', True)])
    self.assertEqual(self.changes([warns], [warns, fails]), [('psnr, median, max regression: removed (was 5%)', True)])
    # the stricter of two that fail goes
    self.assertEqual(self.changes([fails], [MEDIAN, fails]), [('psnr, median, max regression: removed (was 1%)', True)])

  def test_a_name_that_becomes_a_pattern(self):
    self.assertEqual(self.changes([{**MEDIAN, 'metric': 'psnr*'}], [MEDIAN]), [('psnr, median, max regression: now checked by the rule on psnr*', False), ('psnr*, median, max regression: new (1%)', False)])
    self.assertEqual(self.changes([{**MEDIAN, 'metric': 'psnr*', 'max_regression': '2%'}], [MEDIAN])[0], ('psnr, median, max regression: removed (was 1%)', True))
    self.assertEqual(self.changes([MEDIAN], [{**MEDIAN, 'metric': 'psnr*'}])[0], ('psnr*, median, max regression: removed (was 1%)', True))

  def test_labels(self):
    self.assertEqual(self.changes([MEDIAN], [MEDIAN], labels=['default', 'nightly']), [('labels checked: default → default, nightly', False)])
    g = gate_module()
    config = g.parse_config({'gate': {'labels': 'ci'}})
    self.assertEqual([(c['text'], c['looser']) for c in g.rules_changes(config, {'labels': ['default', 'nightly']})], [('labels checked: default, nightly → default', True)])
    # `qa gate --label` is how the CI's jobs share the labels
    config = g.parse_config({'gate': {'labels': ['ci', 'nightly']}})
    config.labels = ['nightly']
    self.assertEqual(g.rules_changes(config, {'labels': ['ci', 'nightly']}), [])


class TestCommand(unittest.TestCase):
  """What `qa gate` asks the server"""
  setUp, qa_gate = SET_UP, QA_GATE

  def test_patterns_and_references(self):
    (self.dir / 'qaboard.yaml').write_text(f"""
project: {{name: kitefin/camera-isp, url: https://git.kitefin.example/kitefin/camera-isp, reference_branch: main}}
storage: {self.dir / 'storage'}
gate:
  rules:
    - {{metric: "psn*", max_regression: 1%}}
    - {{metric: psnr, per_test_max_regression: 1%, reference: last-release}}
  require_bit_accuracy: true
""")
    ref = reference_runs()
    bits = {'bit_accuracy': {'checked': 6, 'mismatched': 0, 'unavailable': 0}}
    self.server.responses = [(200, comparison(changed(ref), ref, **bits)), (200, comparison(changed(ref, 0.9), ref))]
    process = self.qa_gate('--json')
    self.assertEqual(process.returncode, 1, process.stderr)
    asked = [params for path, params in self.server.requests if path.endswith('/compare')]
    # every metric; the files are compared with the gate's reference
    self.assertEqual(asked, [{'project': 'kitefin/camera-isp', 'batch': 'default', 'reference': 'main', 'bit_accuracy': 'true'},
                             {'project': 'kitefin/camera-isp', 'batch': 'default', 'reference': 'last-release'}])
    result = json.loads(process.stdout)
    self.assertEqual([(c['kind'], c['status']) for c in checks_of(result)], [('max_regression', 'pass'), ('per_test_max_regression', 'fail'), ('max_failed_runs', 'pass'), ('require_bit_accuracy', 'pass')])


if __name__ == '__main__':
  unittest.main()
