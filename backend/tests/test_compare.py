"""
Tests for GET /api/v1/commit/<sha>/compare (backend/api/compare.py) and its numbers (backend/compare.py).

The numbers must be the web app's: tests/fixtures/metrics-compare.json is shared with the web app's tests
(webapp/src/utils/__tests__/compare.test.jsx), that check its Summary and Metrics diff views give the same.
"""
import sys
import json
import datetime
import importlib.util
from pathlib import Path
from random import Random
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.compare import compare_outputs, js_stringify, compare_manifests, one_sided_files, run_counts, metrics_info, matching_output, prepare_output, ReferenceRuns


FIXTURE = json.loads((Path(__file__).resolve().parents[2] / 'tests' / 'fixtures' / 'metrics-compare.json').read_text())
MATCHING = json.loads((Path(__file__).resolve().parents[2] / 'tests' / 'fixtures' / 'matching.json').read_text())
HEXSHA = "0123456789abcdef0123456789abcdef01234567"
REF_HEXSHA = "fedcba9876543210fedcba9876543210fedcba98"


def approx(expected):
  return pytest.approx(expected, rel=1e-12, abs=1e-15)


def fixture_outputs(side):
  return list(FIXTURE[side]['outputs'].values())


def check_summary(metrics, expected):
  for key, numbers in expected.items():
    assert metrics[key]['compared'] == numbers['compared'], key
    for side in ('new', 'ref'):
      assert metrics[key][side]['count'] == numbers[side]['count'], (key, side)
      assert metrics[key][side]['median'] == approx(numbers[side]['median']), (key, side)
      assert metrics[key][side]['value'] == approx(numbers[side]['value']), (key, side)
      if numbers[side]['pass_rate'] is None:
        assert metrics[key][side]['pass_rate'] is None, (key, side)
      else:
        assert metrics[key][side]['pass_rate'] == approx(numbers[side]['pass_rate']), (key, side)
    assert metrics[key]['delta'] == approx(numbers['delta']), key
    assert metrics[key]['delta_relative'] == approx(numbers['delta_relative']), key


def check_diff(tests, expected):
  # the Metrics diff's rows: finished runs that aren't tuning iterations
  assert [str(t['id']) for t in tests] == list(expected)
  for test in tests:
    numbers = expected[str(test['id'])]
    assert test['reference_id'] == numbers['reference_id'], test['id']
    assert test['reference_mismatch'] == numbers['reference_mismatch'], test['id']
    # cells that show a change: both runs have a number
    cells = {k: v for k, v in test['metrics'].items() if v['delta'] is not None}
    assert set(cells) == set(numbers['metrics']), test['id']
    for key, cell in cells.items():
      assert cell['delta'] == approx(numbers['metrics'][key]['delta']), (test['id'], key)
      assert cell['delta_relative'] == approx(numbers['metrics'][key]['delta_relative']), (test['id'], key)


# ==========================================
# The numbers
# ==========================================

def test_same_numbers_as_the_web_app():
  comparison = compare_outputs(fixture_outputs('new'), fixture_outputs('ref'), FIXTURE['available_metrics'])
  check_summary(comparison['metrics'], FIXTURE['expected']['summary'])
  check_diff(comparison['tests'], FIXTURE['expected']['diff'])
  # metrics that are only strings or booleans are not aggregated
  assert set(comparison['metrics']) == {'psnr', 'latency_p99', 'runtime'}


def test_the_order_of_the_runs_does_not_matter():
  comparison = compare_outputs(fixture_outputs('new')[::-1], fixture_outputs('ref')[::-1], FIXTURE['available_metrics'])
  check_summary(comparison['metrics'], FIXTURE['expected']['summary'])
  check_diff(comparison['tests'], FIXTURE['expected']['diff'])


def test_each_test_says_its_batch():
  """For the gate's rules on the runs of some `qa batch`: the batch of qaboard.yaml each run comes from"""
  new = [{**o, 'data': {**(o.get('data') or {}), 'batch': 'perf'}} if o['test_input_path'].startswith('photos/') else o for o in fixture_outputs('new')]
  comparison = compare_outputs(new, fixture_outputs('ref'), FIXTURE['available_metrics'])
  batches = {t['test_input_path']: t['batch'] for t in comparison['tests']}
  assert batches['photos/night.jpg'] == 'perf' and batches['charts/edge.png'] is None
  assert all('batch' in t for t in comparison['tests'])
  # the reference run's, when it's another one
  assert {t['test_input_path'].split('/')[0]: t['reference_batch'] for t in comparison['tests'] if 'reference_batch' in t} == {'photos': None}
  # the numbers don't change
  check_summary(comparison['metrics'], FIXTURE['expected']['summary'])
  check_diff(comparison['tests'], FIXTURE['expected']['diff'])


def test_metrics_definitions():
  comparison = compare_outputs(fixture_outputs('new'), fixture_outputs('ref'), FIXTURE['available_metrics'], metrics=['psnr', 'unknown'])
  assert set(comparison['metrics']) == {'psnr', 'unknown'}
  psnr = comparison['metrics']['psnr']
  assert (psnr['smaller_is_better'], psnr['target'], psnr['suffix'], psnr['label'], psnr['declared']) == (False, 30, ' dB', 'PSNR', True)
  # like the web app, metrics that were not declared don't say which way is better
  unknown = comparison['metrics']['unknown']
  assert (unknown['smaller_is_better'], unknown['declared'], unknown['new']['median'], unknown['delta']) == (None, False, None, None)
  assert metrics_info({'m': {'smaller_is_better': 'False'}}, ['m'])['m']['smaller_is_better'] is False
  # metrics files leave it out when smaller is better, null says neither is
  assert metrics_info({'m': {'label': 'M'}, 'n': None}, ['m', 'n'])['m']['smaller_is_better'] is True
  assert metrics_info({'m': {'label': 'M'}, 'n': None}, ['m', 'n'])['n']['smaller_is_better'] is True
  assert metrics_info({'m': {'smaller_is_better': None}}, ['m'])['m']['smaller_is_better'] is None


def test_failed_runs_count_only_when_asked():
  definitions = FIXTURE['available_metrics']
  comparison = compare_outputs(fixture_outputs('new'), fixture_outputs('ref'), definitions, count_failed=True)
  check_summary(comparison['metrics'], FIXTURE['expected']['summary_with_failed'])
  # they are in the tests either way
  check_diff(comparison['tests'], FIXTURE['expected']['diff'])
  assert [t['id'] for t in comparison['tests'] if t['is_failed']] == [104]
  assert {t['reference_is_failed'] for t in comparison['tests'] if t['reference_id'] is None} == {None}


def test_failed_reference_runs_are_left_out():
  ref = [{**o, 'is_failed': o['id'] == 201} for o in fixture_outputs('ref')]
  comparison = compare_outputs(fixture_outputs('new'), ref, FIXTURE['available_metrics'])
  psnr = comparison['metrics']['psnr']
  # 29, 33, 32, 30 against 29.5, 33, 32.5, 29: neither 101 nor its failed reference count in the averages
  assert (psnr['compared'], psnr['new']['value'], psnr['ref']['value']) == (4, approx(31), approx(31))
  # the gate's medians: over all the new runs that worked, and the reference's that did
  assert (psnr['new']['count'], psnr['ref']['count']) == (5, 4)
  test = next(t for t in comparison['tests'] if t['id'] == 101)
  assert (test['is_failed'], test['reference_is_failed'], test['metrics']['psnr']['delta']) == (False, True, approx(1))


def test_when_every_run_failed_there_are_no_numbers():
  new = [{**o, 'is_failed': True} for o in fixture_outputs('new')]
  psnr = compare_outputs(new, fixture_outputs('ref'), FIXTURE['available_metrics'])['metrics']['psnr']
  assert (psnr['compared'], psnr['new']['value'], psnr['new']['median'], psnr['new']['count'], psnr['new']['pass_rate']) == (0, None, None, 0, None)


def test_undeclared_metrics_are_compared():
  # all the metrics with numbers, declared or not; without a direction there is no pass rate
  comparison = compare_outputs(fixture_outputs('new'), fixture_outputs('ref'), {'psnr': {'smaller_is_better': None, 'target': 30}})
  assert {'psnr', 'latency_p99', 'runtime'} <= set(comparison['metrics'])
  latency = comparison['metrics']['latency_p99']
  assert (latency['declared'], latency['smaller_is_better']) == (False, None)
  assert latency['delta'] == approx(FIXTURE['expected']['summary']['latency_p99']['delta'])
  psnr = comparison['metrics']['psnr']
  assert (psnr['declared'], psnr['smaller_is_better'], psnr['new']['pass_rate'], psnr['direction_guessed']) == (True, None, None, False)


def test_directions_guessed_from_names():
  info = metrics_info({'rmse': {'smaller_is_better': None}, 'mae': {'label': 'MAE'}}, ['rmse', 'mae', 'mse', 'psnr', 'mean'])
  assert {key: (m['smaller_is_better'], m['declared'], m['direction_guessed']) for key, m in info.items()} == {
    'rmse': (None, True, False), 'mae': (True, True, False), 'mse': (True, False, True), 'psnr': (False, False, True), 'mean': (None, False, False),
  }


def test_changes_within_the_tolerance():
  definitions = {**FIXTURE['available_metrics'], 'psnr': {**FIXTURE['available_metrics']['psnr'], 'tolerance': '5%'}}
  comparison = compare_outputs(fixture_outputs('new'), fixture_outputs('ref'), definitions)
  psnr = comparison['metrics']['psnr']
  assert (psnr['tolerance'], psnr['within_tolerance']) == ('5%', True)
  cells = [t['metrics']['psnr'] for t in comparison['tests'] if 'psnr' in t['metrics']]
  assert {c['within_tolerance'] for c in cells} == {True, False}
  assert all(c['within_tolerance'] == (c['ref'] is not None and abs(c['new'] - c['ref']) <= 0.05 * abs(c['ref'])) for c in cells)
  # without a tolerance, cells don't say
  assert (comparison['metrics']['runtime']['tolerance'], comparison['metrics']['runtime']['within_tolerance']) == (None, False)
  assert all('within_tolerance' not in t['metrics'].get('runtime', {}) for t in comparison['tests'])


@pytest.mark.parametrize('case', FIXTURE['expected']['aggregations'])
def test_the_summary_aggregates_metrics_as_their_definition_says(case):
  outputs = lambda values: [{'id': i, 'test_input_path': str(i), 'metrics': {'m': value}} for i, value in enumerate(values)]
  definition = {'aggregation': case['aggregation']} if case['aggregation'] else {}
  metric = compare_outputs(outputs(case['new']), outputs(case['ref']), {'m': definition}, metrics=['m'])['metrics']['m']
  assert metric['aggregation'] == case['used']
  for side in ('new', 'ref'):
    value = case[f'{side}_value']
    assert metric[side]['value'] == (None if value is None else approx(value)), side


@pytest.mark.parametrize('aggregation', ['average', 'median', 'geomean', 'sum'])
def test_the_summary_compares_a_sweep_input_by_input(aggregation):
  sweep = FIXTURE['expected']['sweep']
  outputs = lambda side: [{'id': i, 'test_input_path': path, 'metrics': {'m': value}} for i, (path, value) in enumerate(zip(sweep[f'inputs_{side}'], sweep[side]))]
  metric = compare_outputs(outputs('new'), outputs('ref'), {'m': {'aggregation': aggregation}})['metrics']['m']
  assert {side: metric[side]['value'] for side in ('new', 'ref')} == approx(sweep['values'][aggregation])
  assert metric['compared'] == 4
  # nobody has a reference: the numbers are over all the new runs
  assert compare_outputs(outputs('new'), [], {'m': {}})['metrics']['m']['new']['value'] == 46


def test_the_summary_leaves_out_areas_redrawn_since():
  redrawn = FIXTURE['expected']['redrawn']
  outputs = lambda side: [{
    'id': i, 'test_input_path': 'street.png', 'metrics': {'m': value},
    'extra_parameters': {'input_region': dict(zip(('type', 'x', 'y', 'w', 'h'), ('bbox', *box)))}, 'data': {'annotations': [{'id': 'ab'[i]}]},
  } for i, (box, value) in enumerate(zip(redrawn[f'boxes_{side}'], redrawn[side]))]
  for aggregation in ('average', 'sum'):
    comparison = compare_outputs(outputs('new'), outputs('ref'), {'m': {'aggregation': aggregation}})
    metric = comparison['metrics']['m']
    assert {side: metric[side]['value'] for side in ('new', 'ref')} == redrawn[aggregation]
    assert metric['compared'] == redrawn['compared']
  # the run still says which run it was, and how it differs: the gate decides
  assert comparison['tests'][1]['reference_mismatch']['region']['x'] == 80
  assert comparison['tests'][1]['metrics']['m']['ref'] == 30


def used(digest, *annotations):
  return {'data': {'annotations': list(annotations), 'annotations_used': {'version': 1, 'digest': digest, 'count': len(annotations)}}}


def test_the_summary_leaves_out_annotations_changed_since():
  relabeled = FIXTURE['expected']['relabeled']
  outputs = lambda side: [{'id': i, 'test_input_path': f'{i}.png', 'metrics': {'m': value}, **used(label, {'id': 'ab'[i], 'labels': [label]})}
                          for i, (label, value) in enumerate(zip(relabeled[f'labels_{side}'], relabeled[side]))]
  for aggregation in ('average', 'sum'):
    metric = compare_outputs(outputs('new'), outputs('ref'), {'m': {'aggregation': aggregation}})['metrics']['m']
    assert {side: metric[side]['value'] for side in ('new', 'ref')} == relabeled[aggregation]
    assert metric['compared'] == relabeled['compared']


def test_annotations_that_changed_since_the_reference():
  run = lambda id, path, data: {'id': id, 'test_input_path': path, 'metrics': {'m': id}, **data}
  car, van = {'id': 'a', 'labels': ['car']}, {'id': 'a', 'labels': ['van']}
  comparison = compare_outputs([run(1, 'x', used('new', van)), run(2, 'y', used('same', car)), run(3, 'z', used('new', car))],
                               [run(4, 'x', used('old', car)), run(5, 'y', used('same', car))], {'m': {}})
  assert [test.get('annotations_changed') for test in comparison['tests']] == [{'added': 0, 'removed': 0, 'changed': 1}, None, None]
  # the same test all the same: the run still says which run it was, with its numbers
  assert comparison['tests'][0]['reference_mismatch'] is None and comparison['tests'][0]['metrics']['m']['ref'] == 4
  # but not how they changed
  assert [(test['metrics']['m']['delta'], test['metrics']['m']['delta_relative']) for test in comparison['tests'][:2]] == [(None, None), (-3, -0.6)]
  metric = comparison['metrics']['m']
  assert (metric['delta'], metric['compared'], metric['new']['count'], metric['ref']['count']) == (2.5 - 5, 1, 3, 2)
  # nothing left to compare
  alone = compare_outputs([run(1, 'x', used('new', van))], [run(4, 'x', used('old', car))], {'m': {'tolerance': 1}})
  assert (alone['metrics']['m']['delta'], alone['metrics']['m']['delta_relative'], alone['metrics']['m']['compared']) == (None, None, 0)
  assert alone['metrics']['m']['within_tolerance'] is False and 'within_tolerance' not in alone['tests'][0]['metrics']['m']


def test_the_summary_uses_matched_runs_and_the_gate_all_those_on_the_same_inputs():
  run = lambda id, config, value: {'id': id, 'test_input_path': 'a', 'configurations': [config], 'metrics': {'m': value}}
  # int8 only, against a reference that ran fp32 too
  metric = compare_outputs([run(1, 'int8', 10)], [run(2, 'int8', 8), run(3, 'fp32', 100)], {'m': {'target': 50}})['metrics']['m']
  assert metric['ref'] == {'value': 8, 'pass_rate': 1.0, 'median': 54, 'count': 2}
  # a sweep: the reference's only run counts once
  metric = compare_outputs([run(1, 'x1', 1), run(2, 'x2', 2)], [run(3, 'x1', 5)], {'m': {'aggregation': 'sum'}})['metrics']['m']
  assert (metric['new']['value'], metric['ref']['value']) == (3, 5)


def test_relative_change_uses_the_magnitude_of_the_reference():
  # a metric that is negative: going from -2 to -1 is +50%, not -50%
  new = [{'id': 1, 'test_input_path': 'a', 'metrics': {'gain': -1.0}}]
  ref = [{'id': 2, 'test_input_path': 'a', 'metrics': {'gain': -2.0}}]
  comparison = compare_outputs(new, ref)
  assert comparison['metrics']['gain']['delta_relative'] == approx(0.5)
  # a reference of 0: no relative change can be given
  ref = [{'id': 2, 'test_input_path': 'a', 'metrics': {'gain': 0.0}}]
  assert compare_outputs(new, ref)['metrics']['gain']['delta_relative'] is None
  assert compare_outputs(ref, ref)['metrics']['gain']['delta_relative'] == 0


@pytest.mark.parametrize('new, ref, expected', [
  (2e-6, 1e-6, 1.0),        # a bit error rate that doubles
  (2.5e-12, 5e-12, -0.5),   # a solver's residual
  (-1.0, -2.0, 0.5),
  (2.0, 0.0, None),
  (0.0, 0.0, 0.0),
])
def test_relative_change_of_each_test(new, ref, expected):
  # the same definition as the medians': tiny metrics' changes aren't hidden
  comparison = compare_outputs([{'id': 1, 'test_input_path': 'a', 'metrics': {'m': new}}], [{'id': 2, 'test_input_path': 'a', 'metrics': {'m': ref}}])
  for cell in (comparison['tests'][0]['metrics']['m'], comparison['metrics']['m']):
    assert cell['delta_relative'] == (None if expected is None else approx(expected))


def test_js_stringify():
  assert js_stringify(["base", {"b": 1, "a": [1.5, None, True]}]) == '["base",{"b":1,"a":[1.5,null,true]}]'
  # integer-like keys come first in JavaScript objects
  assert js_stringify({"x": 1, "10": 2, "2": 3}) == '{"2":3,"10":2,"x":1}'
  assert js_stringify({"é": "ü"}) == '{"é":"ü"}'


def test_run_counts():
  outputs = [dict(o) for o in fixture_outputs('new')]
  assert run_counts(outputs) == {'total': 9, 'valid': 7, 'failed': 1, 'missed': 0, 'pending': 1, 'running': 1}
  # like the batches' missed_outputs: among the runs that worked
  for output in outputs:
    if output['is_failed'] or output['is_pending']:
      output['missed'] = [{'reason': 'no output'}]
  assert run_counts(outputs)['missed'] == 0
  worked = [o for o in outputs if not o['is_failed'] and not o['is_pending']]
  worked[0]['missed'] = worked[1]['missed'] = [{'reason': 'too dark'}]
  assert (run_counts(outputs)['missed'], run_counts(outputs)['valid']) == (2, 7)


def test_compare_manifests():
  new = {'out.png': {'md5': 'a'}, 'log.txt': {'md5': 'x'}, 'stages/1.png': {'md5': 'b'}, 'only-new.txt': {'md5': 'c'}, 'regs.txt': {'md5': 'd'}}
  ref = {'out.png': {'md5': 'a'}, 'log.txt': {'md5': 'y'}, 'stages/1.png': {'md5': 'B'}, 'regs.txt': {'md5': 'D'}}
  # logs are never compared, nor files in only one of the runs
  assert compare_manifests(new, ref) == (['regs.txt', 'stages/1.png'], [])
  assert compare_manifests(new, ref, {'patterns': ['*.png']}) == (['stages/1.png'], [])
  assert compare_manifests(new, ref, {'patterns': '*.png', 'ignore': 'stages'}) == ([], [])
  # how to show metrics changes, the outputs don't
  assert compare_manifests({'metrics_definitions.json': {'md5': 'a'}}, {'metrics_definitions.json': {'md5': 'b'}}) == ([], [])


def test_one_sided_files():
  new = {'out.png': {}, 'new.txt': {}, 'log.txt': {}, 'log.k8s.txt': {}, 'debug/a.png': {}}
  ref = {'out.png': {}, 'gone.txt': {}, 'log.dask.txt': {}, 'metrics.json': {}, 'debug/b.png': {}}
  assert one_sided_files(new, ref) == (['debug/b.png', 'gone.txt'], ['debug/a.png', 'new.txt'], False)
  assert one_sided_files(new, ref, {'patterns': '*.txt', 'ignore': ['new']}) == (['gone.txt'], [], True)
  assert one_sided_files(new, ref, {'ignore': 'debug/'}) == (['gone.txt'], ['new.txt'], False)
  # the reference has nothing to check: nothing is gone
  assert one_sided_files(new, {'log.txt': {}}) == ([], ['debug/a.png', 'new.txt', 'out.png'], False)


def test_files_without_hashes_are_never_the_same():
  """e.g. the run was killed: its manifest lists the sizes only"""
  sizes = {'out.png': {'st_size': 1}, 'a.hex': {'st_size': 1}, 'a.raw': {'st_size': 1}, 'run.json': {'st_size': 1}, 'manifest.outputs.json': {'st_size': 1}}
  hashes = {name: {'st_size': 1, 'md5': 'a'} for name in sizes}
  for new, ref in ((sizes, sizes), (sizes, hashes), (hashes, sizes)):
    assert compare_manifests(new, ref) == ([], ['a.hex', 'a.raw', 'out.png'])
  assert compare_manifests(hashes, hashes) == ([], [])
  # another size: another content
  assert compare_manifests({'out.png': {'st_size': 1}}, {'out.png': {'st_size': 2, 'md5': 'a'}}) == (['out.png'], [])


def test_only_the_runs_that_can_match_are_looked_at():
  """ReferenceRuns finds the same reference run as looking at all of them, ties included"""
  random = Random(0)
  ids = [None, 'a', 'b', 1, True, '', ['odd', 'id'], {'odd': 'id'}]
  def runs(n):
    return [prepare_output({
      'id': id, 'is_pending': random.random() < 0.2, 'platform': random.choice(['linux', 'windows']),
      'test_input_database': random.choice(['/db', '/db2']), 'test_input_path': random.choice(['x', 'y', 'z', None]),
      'test_input_metadata': random.choice([None, {'id': random.choice(ids)}]),
      'configurations': random.choice([[], ['base'], ['base', {'gain': 2}]]), 'extra_parameters': random.choice([{}, {'k': 1}]),
    }) for id in range(n)]
  for _ in range(20):
    references = runs(30)
    index = ReferenceRuns(references)
    for run in runs(30):
      assert matching_output(run, index.candidates(run)) == matching_output(run, references)
  # and few of them
  references = [prepare_output({'id': id, 'test_input_path': f'{id}.raw'}) for id in range(1000)]
  run = prepare_output({'id': 1, 'test_input_path': '7.raw'})
  assert [o['id'] for o in ReferenceRuns(references).candidates(run)] == [7]


# ==========================================
# What's gone: tests that didn't run, values that aren't returned
# ==========================================

def run(id, path='a', config=(), value=1.0, **fields):
  metrics = fields.pop('metrics', {'m': value})
  return {'id': id, 'public_id': f'public{id}', 'test_input_database': '/db', 'test_input_path': path, 'platform': 'linux',
          'configurations': list(config), 'extra_parameters': {}, 'metrics': metrics, **fields}


def missing(new, ref, **kwargs):
  return [o['id'] for o in compare_outputs(new, ref, **kwargs)['reference_only']]


@pytest.mark.parametrize('case', MATCHING['cases'], ids=lambda case: case['name'])
def test_matching_like_the_web_app(case):
  def output(id=100, database='/a', path='night/street.png', metadata=None, **more):
    return {'id': id, 'test_input_database': database, 'test_input_path': path, 'test_input_metadata': metadata or {}, 'configurations': ['base'],
            'extra_parameters': {}, 'platform': 'linux', 'metrics': {}, 'is_pending': False, **more}
  for order in (1, -1):
    [test] = compare_outputs([output(**case['run'])], [output(**r) for r in case['references']][::order])['tests']
    assert test['reference_id'] == case['reference_id']
    assert [key for key, value in (test['reference_mismatch'] or {}).items() if value is not None] == case['differs']


def test_tests_say_which_region_of_their_input_they_are_about():
  def area(id, x, labels):
    return run(id, 'a', ['base'], 1.0, extra_parameters={'input_region': {'type': 'bbox', 'x': x, 'y': 0, 'w': 8, 'h': 8}},
               data={'annotations': [{'id': f'box{x}', 'labels': labels}]})
  comparison = compare_outputs([area(1, 0, ['flat', 'sky']), area(2, 50, ['road']), area(3, 90, ['road']), run(4, 'a', ['base'], 1.0)], [area(5, 20, ['tree'])])
  assert [t.get('area') for t in comparison['tests']] == ['flat, sky', 'road 8×8 at (50, 0)', 'road 8×8 at (90, 0)', None]
  assert 'area' not in comparison['tests'][3]
  # new areas, and the reference's that nobody ran
  assert [t['reference_id'] for t in comparison['tests']] == [None] * 4
  assert [(o['id'], o['area']) for o in comparison['reference_only']] == [(5, 'tree')]
  # each area is a test, whose annotation can have been redrawn between two runs of the reference
  redrawn = {**area(7, 0, ['flat', 'sky']), 'data': {'annotations': [{'id': 'box5'}]}}
  assert missing([area(1, 5, ['flat', 'sky'])], [area(5, 5, ['flat', 'sky']), redrawn, area(8, 30, ['tree']), run(9, 'a', ['base'], 1.0)]) == [8, 9]


def test_the_references_tests_that_did_not_run():
  ref = [run(12, 'b', ['hard', {'gain': 2}], 3.0, data={'batch': 'ci', 'params': {'k': 1}}, test_input_metadata={'label': 'B'},
             metrics={'m': 3.0, 'other': 4, 'is_failed': False, 'name': 'x', 'nan': float('nan'), 'null': None}),
         run(11, 'a', ['easy']), run(13, 'a', ['hard'])]
  # an input and a configuration dropped, whatever the order of the runs
  comparison = compare_outputs([run(1, 'a', ['easy'])], ref)
  assert [o['id'] for o in comparison['reference_only']] == [12, 13]
  assert comparison['reference_only'][0] == {
    'id': 12, 'public_id': 'public12', 'test_input_path': 'b', 'test_input_database': '/db', 'label': 'B', 'platform': 'linux',
    'configurations': ['hard', {'gain': 2}], 'extra_parameters': {'k': 1}, 'batch': 'ci', 'metrics': {'m': 3.0, 'other': 4},
  }
  # the metrics asked, even those that the new runs don't have
  assert [o['metrics'] for o in compare_outputs([run(1, 'a', ['easy'])], ref, metrics=['other', 'unknown'])['reference_only']] == [{'other': 4}, {}]
  # nothing in common, no new run, no reference
  assert missing([run(1, 'renamed')], ref) == missing([], ref) == [11, 12, 13]
  assert missing([run(1)], []) == []
  # another platform is another test
  assert missing([run(1)], [run(11), run(12, platform='windows')]) == [12]


def test_the_closest_match_of_a_run_is_not_missing():
  ref = [run(11, 'a', ['v1']), run(12, 'a', ['v1']), run(13, 'a', ['other', 'configuration'])]
  # its configuration was renamed: it's compared with 11, whose rerun isn't missing either
  comparison = compare_outputs([run(1, 'a', ['v2'])], ref)
  assert comparison['tests'][0]['reference_id'] == 11 and comparison['tests'][0]['reference_mismatch']
  assert [o['id'] for o in comparison['reference_only']] == [13]
  # an input that was renamed, with the same id
  assert missing([run(1, 'new-name', test_input_metadata={'id': 7})], [run(11, 'a', test_input_metadata={'id': 7}), run(12, 'a')]) == []


def test_seeds_and_reruns_are_not_missing():
  ref = [run(id, 'a', ['base', {'gain': 1, 'isp': {'awb': 'auto'}}]) for id in range(11, 16)]
  assert missing([run(1, 'a', ['base', {'gain': 1, 'isp': {'awb': 'auto'}}])], ref) == []
  # numbers and keys written another way, and what viewers read, don't make another test; the order of the configurations does
  same = [run(12, 'a', ['base', {'isp': {'awb': 'auto'}, 'gain': 1.0}]), run(13, 'a', ['base', {'gain': 1, 'isp': {'awb': 'auto'}, 'roi': [1, 2]}])]
  assert missing([run(1, 'a', ['base', {'gain': 1, 'isp': {'awb': 'auto'}}])], [ref[0], *same]) == []
  assert missing([run(1, 'a', ['base', 'night'])], [run(11, 'a', ['base', 'night']), run(12, 'a', ['night', 'base'])]) == [12]


@pytest.mark.parametrize('state', [{'is_pending': True}, {'is_pending': True, 'is_running': True}, {'is_failed': True}])
def test_tests_that_failed_or_are_still_running_did_run(state):
  ref = [run(11, 'a'), run(12, 'b'), run(13, 'c', ['v1'])]
  assert missing([run(1, 'a'), run(2, 'b', **state), run(3, 'c', ['v2'], **state)], ref) == []
  # in the reference, only those that worked are missed
  assert missing([run(1, 'a')], [run(11, 'a'), run(12, 'b', **state)]) == []
  assert missing([run(1, 'a')], [run(11, 'a'), run(12, 'b', **state)], count_failed=True) == []


def test_tuning_iterations_are_not_tests():
  assert missing([run(1, 'a')], [run(11, 'a'), run(12, 'b', output_type='optim_iteration')]) == []
  # nor do the commit's stand for its tests
  assert missing([run(1, 'a'), run(2, 'b', output_type='optim_iteration')], [run(11, 'a'), run(12, 'b')]) == [12]


@pytest.mark.parametrize('value', [None, float('nan'), float('inf'), float('-inf'), 'n/a', True])
def test_values_that_are_gone(value):
  [test] = compare_outputs([run(1, metrics={'m': value, 'kept': 1})], [run(11, metrics={'m': 0, 'kept': 2, 'dropped': 3.5, 'text': 'x', 'nan': float('nan')})])['tests']
  # including of metrics that no new run returns
  assert test['lost_metrics'] == {'m': 0, 'dropped': 3.5}
  assert set(test['metrics']) == {'kept'}
  [test] = compare_outputs([run(1, metrics={'m': value})], [run(11, metrics={'m': 0, 'dropped': 3.5})], metrics=['m', 'unknown'])['tests']
  assert test['lost_metrics'] == {'m': 0}


def test_lost_metrics_only_when_there_are_some():
  tests = compare_outputs([run(1, metrics={'m': 1, 'new': 2}), run(2, 'b'), run(3, 'c', metrics={}, is_failed=True)],
                          [run(11), run(13, 'c')])['tests']
  assert [t.get('lost_metrics') for t in tests] == [None, None, {'m': 1.0}]
  assert ['lost_metrics' in t for t in tests] == [False, False, True]


def test_series_that_ended_nan():
  """The SDK sends the last finite value of a training that diverged, and `data.not_finite`"""
  diverged = lambda id, path, metrics, **data: run(id, path, metrics=metrics, data={'not_finite': {'loss': 12}, **data})
  new = [diverged(1, 'a', {'loss': 0.1, 'psnr': 30}), run(2, 'b', metrics={'loss': 0.2}), diverged(3, 'c', {'loss': 0.3}), diverged(4, 'new', {})]
  ref = [run(11, 'a', metrics={'loss': 0.1, 'psnr': 30}), diverged(12, 'b', {'loss': 0.2}), diverged(13, 'c', {'loss': 0.3}), diverged(14, 'd', {'loss': 0.4, 'psnr': 1})]
  comparison = compare_outputs(new, ref)
  tests = comparison['tests']
  assert [(t.get('not_finite'), t.get('reference_not_finite'), t.get('lost_metrics')) for t in tests] == [
    ({'loss': 12}, None, {'loss': 0.1}), (None, {'loss': 12}, None), ({'loss': 12}, {'loss': 12}, None), ({'loss': 12}, None, None)]
  assert ['not_finite' in t for t in tests] == [True, False, True, True]
  # the Metrics diff and the Summary show the last finite values
  assert [t['metrics']['loss']['delta'] for t in tests[:3]] == [0, 0, 0] and comparison['metrics']['loss']['new']['count'] == 3
  # they aren't the reference's results
  assert [o['metrics'] for o in comparison['reference_only']] == [{'psnr': 1}]
  assert (comparison['new_metrics'], comparison['ref_metrics']) == (['psnr', 'loss'], ['loss', 'psnr'])
  assert 'loss' not in compare_outputs(new[:1], ref)['new_metrics']
  # only the metrics asked, and a script can give it a value since
  assert 'not_finite' not in compare_outputs(new, ref, metrics=['psnr'])['tests'][0]
  [test] = compare_outputs([diverged(1, 'a', {'loss': 5}, added_metrics={'loss': {'value': 5}})], ref[:1])['tests']
  assert 'not_finite' not in test and test['lost_metrics'] == {'psnr': 30}


def test_the_metrics_each_side_has():
  new = [run(1, metrics={'m': 1, 'text': 'x'}), run(2, 'b', metrics={'crashed': 1}, is_failed=True), run(3, 'c', metrics={'pending': 1}, is_pending=True)]
  ref = [run(11, metrics={'m': 1, 'dropped': 2}), run(12, 'elsewhere', metrics={'only_there': 3}), run(13, metrics={'crashed': 1}, is_failed=True)]
  for metrics in (None, ['m']):
    comparison = compare_outputs(new, ref, metrics=metrics)
    assert (comparison['new_metrics'], comparison['ref_metrics']) == (['m'], ['m', 'dropped', 'only_there'])
  comparison = compare_outputs(new, ref, count_failed=True)
  assert (comparison['new_metrics'], comparison['ref_metrics']) == (['m', 'crashed'], ['m', 'dropped', 'only_there', 'crashed'])


def test_big_batches_are_compared_quickly(monkeypatch):
  """Sweeps compare the same configurations on every input: each pair of them once, not once per input"""
  from backend import compare
  calls = []
  monkeypatch.setattr(compare, 'config_distance', lambda a, b: calls.append(1) or (0 if a == b else 1))
  sweep = lambda start: [run(start + i, f'{i // 10}', [{'gain': i % 10}]) for i in range(2000)]
  assert missing(sweep(1), sweep(10_000)[:-1]) == []
  assert len(calls) <= 10 * 10 + 1


# ==========================================
# The endpoint
# ==========================================

def make_output(o):
  return SimpleNamespace(id=o['id'], is_pending=o['is_pending'], is_failed=o['is_failed'], to_dict=lambda: o)


def make_commit(hexsha, batches, branch='main', data=None, project=None, id=1):
  commit = SimpleNamespace(
    id=id, hexsha=hexsha, branch=branch, message='message', committer_name='adaeze',
    authored_datetime=datetime.datetime(2026, 10, 1, 12, 0, tzinfo=datetime.timezone.utc),
    data=data or {}, project=project or SimpleNamespace(id='kitefin/camera-isp', data={}), project_id='kitefin/camera-isp',
    batches=[SimpleNamespace(id=(hexsha, label), label=label, data={}, outputs=[make_output(o) for o in outputs]) for label, outputs in batches.items()],
  )
  return commit


@pytest.fixture
def compare_api(monkeypatch):
  """Loads the real backend/api/compare.py, with the database mocked"""
  auth = sys.modules['backend.api.auth']
  monkeypatch.setattr(auth, 'is_authorized_user', MagicMock(return_value=True))
  path = Path(__file__).parent.parent / "backend" / "api" / "compare.py"
  spec = importlib.util.spec_from_file_location("backend.api._compare_under_test", path)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  module.milestones_of = lambda project_id, milestone_id=None: []
  module.runs_of = lambda batches: {b.id: [o.to_dict() for o in b.outputs] for b in batches}
  # the rules the project's owners set in the web app: none
  module.gate_settings = lambda session, project_id: None
  return module


def call(compare_api, dummy_app, commits, query, branch_commit=None):
  """GET the endpoint, with `commits` {sha: commit} in the database"""
  def find_commit(project_id, hexsha):
    return next((c for sha, c in commits.items() if sha.startswith(hexsha)), None)
  compare_api.find_commit = find_commit
  compare_api.find_branch_commit = MagicMock(return_value=branch_commit)
  with dummy_app.test_request_context(f'/api/v1/commit/{HEXSHA}/compare?{query}'):
    response = compare_api.compare_commit(HEXSHA)
    if isinstance(response, tuple):
      response, status_code = response
      response.status_code = status_code
    return response


def test_compare_endpoint_metrics_declared_in_code(compare_api, dummy_app):
  # the definitions from code are merged in the metrics file's, field by field
  data = {
    'qatools_metrics': {'available_metrics': FIXTURE['available_metrics']},
    'metrics_definitions': {'psnr': {'label': 'Peak SNR'}, 'frames': {'smaller_is_better': None}},
  }
  new = make_commit(HEXSHA, {'default': fixture_outputs('new')}, branch='feature', data=data)
  ref = make_commit(REF_HEXSHA, {'default': fixture_outputs('ref')}, id=2)
  metrics = call(compare_api, dummy_app, {HEXSHA: new}, 'project=kitefin/camera-isp&reference=main', branch_commit=ref).get_json()['metrics']
  assert (metrics['psnr']['label'], metrics['psnr']['suffix'], metrics['psnr']['smaller_is_better']) == ('Peak SNR', ' dB', False)
  # the project's, when the commit has none
  project = SimpleNamespace(id='kitefin/camera-isp', data={'metrics_definitions': {'runtime': {'smaller_is_better': None}}})
  new = make_commit(HEXSHA, {'default': fixture_outputs('new')}, branch='feature', data={}, project=project)
  metrics = call(compare_api, dummy_app, {HEXSHA: new}, 'project=kitefin/camera-isp&reference=main', branch_commit=ref).get_json()['metrics']
  assert (metrics['runtime']['declared'], metrics['runtime']['smaller_is_better']) == (True, None)
  assert (metrics['psnr']['declared'], metrics['psnr']['smaller_is_better'], metrics['psnr']['direction_guessed']) == (False, False, True)
  # like the web app (`??`), a commit's empty metrics file counts: the project's definitions don't apply
  new = make_commit(HEXSHA, {'default': fixture_outputs('new')}, branch='feature', data={'qatools_metrics': {}}, project=project)
  metrics = call(compare_api, dummy_app, {HEXSHA: new}, 'project=kitefin/camera-isp&reference=main', branch_commit=ref).get_json()['metrics']
  assert metrics['runtime']['declared'] is False


def test_compare_says_which_way_was_better_at_the_reference(compare_api, dummy_app):
  """For `qa gate`: a commit that says worse is better doesn't change how the project's rules are checked"""
  new = make_commit(HEXSHA, {'default': fixture_outputs('new')}, branch='feature', data={'metrics_definitions': {'psnr': {'smaller_is_better': True}}})
  ref = make_commit(REF_HEXSHA, {'default': fixture_outputs('ref')}, id=2, data={'metrics_definitions': {'psnr': {'smaller_is_better': False}}})
  query = 'project=kitefin/camera-isp&reference=main'
  metrics = call(compare_api, dummy_app, {HEXSHA: new}, query, branch_commit=ref).get_json()['metrics']
  assert (metrics['psnr']['smaller_is_better'], metrics['psnr']['reference_smaller_is_better']) == (True, False)
  # not declared at the reference, a guess doesn't count; or no reference
  undeclared = make_commit(REF_HEXSHA, {'default': fixture_outputs('ref')}, id=2)
  metrics = call(compare_api, dummy_app, {HEXSHA: new}, query, branch_commit=undeclared).get_json()['metrics']
  assert metrics['psnr']['reference_smaller_is_better'] is None
  assert metrics['runtime']['reference_smaller_is_better'] is None
  metrics = call(compare_api, dummy_app, {HEXSHA: new}, query).get_json()['metrics']
  assert metrics['psnr']['reference_smaller_is_better'] is None


def test_compare_says_the_metrics_unit_at_the_reference(compare_api, dummy_app):
  """For `qa gate`: a commit that changes a metric's scale changes what limits like `1 dB` are"""
  def unit(ref_data):
    new = make_commit(HEXSHA, {'default': fixture_outputs('new')}, branch='feature', data={'metrics_definitions': {'psnr': {'suffix': ' dB', 'scale': 0.001}}})
    ref = make_commit(REF_HEXSHA, {'default': fixture_outputs('ref')}, id=2, data=ref_data)
    return call(compare_api, dummy_app, {HEXSHA: new}, 'project=kitefin/camera-isp&reference=main', branch_commit=ref).get_json()['metrics']['psnr']['reference_unit']
  assert unit({'metrics_definitions': {'psnr': {'suffix': ' dB'}}}) == {'suffix': ' dB', 'scale': 1.0}
  assert unit({}) is None


def test_compare_says_what_misses_the_references_targets(compare_api, dummy_app):
  """For `qa gate`: `missed` was saved with the commit's own targets, that it can lower"""
  target = lambda value, **kwargs: {'metrics_definitions': {'psnr': {'label': 'PSNR', 'smaller_is_better': False, 'target': value, 'target_passfail': True, **kwargs}}}
  outputs = fixture_outputs('new')
  def compared(commit_data, ref_data, **query):
    new = make_commit(HEXSHA, {'default': outputs}, branch='feature', data=commit_data)
    ref = make_commit(REF_HEXSHA, {'default': fixture_outputs('ref')}, id=2, data=ref_data)
    # the metrics asked for don't matter
    return call(compare_api, dummy_app, {HEXSHA: new}, 'project=kitefin/camera-isp&reference=main&metrics=runtime', branch_commit=ref).get_json()
  data = compared(target(1), target(1000))
  assert data['target_changes'] == [{'metric': 'psnr', 'label': 'PSNR', 'suffix': '', 'scale': 1.0,
                                     'reference': {'target': 1000, 'smaller_is_better': False}, 'commit': {'target': 1, 'smaller_is_better': False}}]
  values = {o['id']: o['metrics'].get('psnr') for o in outputs}
  found = {t['id']: t['missed_by_reference'] for t in data['tests']}
  assert any(found.values())
  assert found == {id: [{'metric': 'psnr', 'value': values[id], 'target': 1000, 'smaller_is_better': False}] if isinstance(values[id], (int, float)) else None for id in found}
  # a goal isn't a target that runs miss; nor are the same targets a change
  assert compared(target(1000, target_passfail=False), target(1000))['target_changes'][0]['commit'] is None
  assert compared({}, target(1000))['target_changes'][0]['commit'] is None
  assert compared(target(1000), target(1000))['target_changes'] == []
  # a run that doesn't return the metric can't miss its target: said where its reference run does
  assert not any('targets_not_returned' in t for t in data['tests'])
  # (the fixture is shared)
  outputs[:] = json.loads(json.dumps(outputs))
  lost = {o['id']: o for o in outputs}[data['tests'][0]['id']]
  assert isinstance(lost['metrics'].pop('psnr'), (int, float))
  data = compared(target(1), target(1000))
  assert {t['id']: t['targets_not_returned'] for t in data['tests'] if 'targets_not_returned' in t} == {lost['id']: ['psnr']}
  data = compared(target(1), {})
  assert data['target_changes'] == [] and not any(t['missed_by_reference'] for t in data['tests'])


def test_pass_rate_needs_a_numeric_target():
  # e.g. `target: "30"` in a metrics file
  comparison = compare_outputs(fixture_outputs('new'), fixture_outputs('ref'), {'psnr': {'smaller_is_better': False, 'target': '30'}}, metrics=['psnr'])
  assert comparison['metrics']['psnr']['new']['pass_rate'] is None


def test_compare_endpoint(compare_api, dummy_app):
  metrics = {'qatools_metrics': {'available_metrics': FIXTURE['available_metrics']}}
  new = make_commit(HEXSHA, {'default': fixture_outputs('new')}, branch='feature', data=metrics)
  ref = make_commit(REF_HEXSHA, {'default': fixture_outputs('ref')}, id=2)
  response = call(compare_api, dummy_app, {HEXSHA: new}, 'project=kitefin/camera-isp&reference=main', branch_commit=ref)
  assert response.status_code == 200
  data = response.get_json()
  check_summary(data['metrics'], FIXTURE['expected']['summary'])
  check_diff(data['tests'], FIXTURE['expected']['diff'])
  assert data['metrics']['psnr']['smaller_is_better'] is False
  assert data['commit']['id'] == HEXSHA and data['commit']['batch'] == 'default'
  assert data['reference']['id'] == REF_HEXSHA
  assert (data['reference']['type'], data['reference']['requested'], data['reference']['branch']) == ('branch', 'main', 'main')
  # the tuning iteration is not a run of the batch
  assert data['commit']['runs'] == {'total': 8, 'valid': 6, 'failed': 1, 'missed': 0, 'pending': 1, 'running': 1}
  # run 106 is still running
  assert data['status'] == 'running'
  compare_api.find_branch_commit.assert_called_once_with('kitefin/camera-isp', 'main', 'default', new)


def test_compare_says_what_is_gone(compare_api, dummy_app):
  new = make_commit(HEXSHA, {'default': [{**o, 'is_pending': False} for o in (run(1, 'a', metrics={'m': None}, is_failed=False),)]})
  ref = make_commit(REF_HEXSHA, {'default': [{**o, 'is_pending': False} for o in (run(11, 'a', is_failed=False), run(12, 'b', metrics={'m': 2, 'n': 3}, is_failed=False))]}, id=2)
  commits = {HEXSHA: new, REF_HEXSHA: ref}
  data = call(compare_api, dummy_app, commits, f'project=p&reference={REF_HEXSHA[:8]}&metrics=m').get_json()
  assert data['status'] == 'complete'
  assert [(o['id'], o['test_input_path'], o['metrics']) for o in data['reference_only']] == [(12, 'b', {'m': 2})]
  assert data['tests'][0]['lost_metrics'] == {'m': 1.0}
  assert (data['commit']['metrics'], data['reference']['metrics']) == ([], ['m', 'n'])
  # without a reference
  data = call(compare_api, dummy_app, commits, 'project=p&reference=main').get_json()
  assert (data['status'], data['reference_only'], data['reference']['metrics']) == ('missing', [], [])


def test_compare_says_which_runs_miss_their_targets(compare_api, dummy_app):
  psnr = [{'metric': 'psnr', 'value': 28.1, 'target': 30, 'smaller_is_better': False}]
  outputs, ref_outputs = [dict(o) for o in fixture_outputs('new')], [dict(o) for o in fixture_outputs('ref')]
  matched = {int(id): diff['reference_id'] for id, diff in FIXTURE['expected']['diff'].items() if diff['reference_id']}
  id, reference_id = next((id, ref) for id, ref in matched.items() if not next(o for o in outputs if o['id'] == id)['is_failed'])
  next(o for o in outputs if o['id'] == id)['missed'] = psnr
  next(o for o in ref_outputs if o['id'] == reference_id)['missed'] = [{'reason': 'too dark'}]
  new, ref = make_commit(HEXSHA, {'default': outputs}), make_commit(REF_HEXSHA, {'default': ref_outputs}, id=2)
  data = call(compare_api, dummy_app, {HEXSHA: new, REF_HEXSHA: ref}, f'project=p&reference={REF_HEXSHA[:8]}&metrics=psnr').get_json()
  assert (data['commit']['runs']['missed'], data['reference']['runs']['missed']) == (1, 1)
  tests = {t['id']: t for t in data['tests']}
  assert (tests[id]['missed'], tests[id]['reference_missed']) == (psnr, [{'reason': 'too dark'}])
  # `qa gate` tells servers that say it from older ones: the others have the key too
  assert all('missed' in t for t in tests.values()) and [t for t in tests if tests[t]['missed']] == [id]


def test_compare_finished_batches(compare_api, dummy_app):
  outputs = [o for o in fixture_outputs('new') if not o['is_pending']]
  new = make_commit(HEXSHA, {'default': outputs})
  ref = make_commit(REF_HEXSHA, {'default': [o for o in fixture_outputs('ref') if not o['is_pending']]}, id=2)
  data = call(compare_api, dummy_app, {HEXSHA: new, REF_HEXSHA: ref}, f'project=p&reference={REF_HEXSHA[:8]}&metrics=psnr').get_json()
  assert (data['status'], data['messages']) == ('complete', [])
  assert data['reference']['type'] == 'commit' and data['reference']['id'] == REF_HEXSHA
  assert list(data['metrics']) == ['psnr']
  assert data['bit_accuracy'] is None
  # a tuning iteration still running in the reference is not one of its runs: nothing to wait for
  iteration = {**[o for o in fixture_outputs('ref') if not o['is_pending']][0], 'id': 999, 'output_type': 'optim_iteration', 'is_pending': True, 'is_running': True}
  ref = make_commit(REF_HEXSHA, {'default': [o for o in fixture_outputs('ref') if not o['is_pending']] + [iteration]}, id=2)
  data = call(compare_api, dummy_app, {HEXSHA: new, REF_HEXSHA: ref}, f'project=p&reference={REF_HEXSHA[:8]}&metrics=psnr').get_json()
  assert data['status'] == 'complete'
  assert data['reference']['runs']['pending'] == 0


def test_compare_says_which_runs_were_done_again_and_the_references_gate(compare_api, dummy_app):
  """Reviewers want to know when green took several attempts, and when a change loosens the gate's rules"""
  outputs = [dict(o) for o in fixture_outputs('new') if not o['is_pending'] and o.get('output_type') != 'optim_iteration']
  passed, failed, in_place = [o for o in outputs if not o['is_failed']][:2] + [o for o in outputs if not o['is_failed']][2:3]
  passed['data'] = {**(passed.get('data') or {}), 'attempt': 3, 'previous_attempts': [{'attempt': 1, 'status': 'failed'}, {'attempt': 2, 'status': 'unfinished'}]}
  failed['data'] = {**(failed.get('data') or {}), 'attempt': 2, 'previous_attempts': [{'attempt': 1, 'status': 'unfinished'}]}
  in_place['data'] = {**(in_place.get('data') or {}), 'previous_attempts': [{'attempt': 1, 'status': 'success', 'in_place': True}]}
  new = make_commit(HEXSHA, {'default': outputs})
  gate = {'rules': [{'metric': 'psnr', 'max_regression': '1%'}]}
  ref = make_commit(REF_HEXSHA, {'default': [o for o in fixture_outputs('ref') if not o['is_pending']]}, id=2,
                    data={'qatools_config': {'project': {'name': 'p'}, 'gate': gate}})
  data = call(compare_api, dummy_app, {HEXSHA: new, REF_HEXSHA: ref}, f'project=p&reference={REF_HEXSHA[:8]}&metrics=psnr').get_json()
  assert data['commit']['reruns'] == {'runs': 3, 'after_failure': 1, 'after_unfinished': 1}
  attempts = {t['id']: t.get('attempts') for t in data['tests']}
  assert attempts[passed['id']] == {'attempt': 3, 'previous': ['failed', 'unfinished'], 'in_place': False}
  assert attempts[in_place['id']] == {'attempt': 1, 'previous': ['success'], 'in_place': True}
  assert sum(1 for a in attempts.values() if a) == 3
  assert data['reference']['gate'] == gate
  assert data['project_gate'] is None
  # with the rules the project's owners set in the web app, that no commit can change
  compare_api.gate_settings = lambda session, project_id: {'rules': [{'metric': 'psnr', 'min': 30}], 'on_looser_rules': 'fail'} if project_id == 'p' else None
  data = call(compare_api, dummy_app, {HEXSHA: new, REF_HEXSHA: ref}, f'project=p&reference={REF_HEXSHA[:8]}&metrics=psnr').get_json()
  assert data['project_gate'] == {'rules': [{'metric': 'psnr', 'min': 30}], 'on_looser_rules': 'fail'}
  # a reference whose configuration we don't have: no rules to compare with, not the project's latest
  ref.data = {}
  ref.project = SimpleNamespace(id='p', data={'qatools_config': {'gate': gate}})
  data = call(compare_api, dummy_app, {HEXSHA: new, REF_HEXSHA: ref}, f'project=p&reference={REF_HEXSHA[:8]}&metrics=psnr').get_json()
  assert data['reference']['gate'] is None
  # a reference without a gate section had no rules
  ref.data = {'qatools_config': {'project': {'name': 'p'}}}
  data = call(compare_api, dummy_app, {HEXSHA: new, REF_HEXSHA: ref}, f'project=p&reference={REF_HEXSHA[:8]}&metrics=psnr').get_json()
  assert data['reference']['gate'] == {}


def test_ci_names_the_ci_batch(compare_api, dummy_app):
  new = make_commit(HEXSHA, {'default': fixture_outputs('new'), 'tuning': []})
  ref = make_commit(REF_HEXSHA, {'default': fixture_outputs('ref')}, id=2)
  data = call(compare_api, dummy_app, {HEXSHA: new}, 'project=p&batch=ci', branch_commit=ref).get_json()
  assert data['commit']['batch'] == 'default' and data['reference']['batch'] == 'default'
  assert data['metrics']['psnr']['new']['count'] == 5


def test_missing_reference(compare_api, dummy_app):
  new = make_commit(HEXSHA, {'default': fixture_outputs('new')})
  data = call(compare_api, dummy_app, {HEXSHA: new}, 'project=p&reference=main', branch_commit=None).get_json()
  assert data['status'] == 'missing'
  assert data['reference']['id'] is None
  assert 'no commit on the branch "main" has runs in the batch "default"' in data['messages'][0]
  # what can be computed without a reference still is
  assert data['metrics']['psnr']['new']['median'] == 31 and data['metrics']['psnr']['ref']['median'] is None


def test_reference_without_runs(compare_api, dummy_app):
  new = make_commit(HEXSHA, {'default': fixture_outputs('new')})
  ref = make_commit(REF_HEXSHA, {'other': fixture_outputs('ref')}, id=2)
  data = call(compare_api, dummy_app, {HEXSHA: new, REF_HEXSHA: ref}, f'project=p&reference={REF_HEXSHA}').get_json()
  assert (data['status'], data['messages']) == ('missing', ['No runs in the batch "default" of the reference.'])
  failed = [{**o, 'is_failed': True, 'is_pending': False} for o in fixture_outputs('ref')]
  ref = make_commit(REF_HEXSHA, {'default': failed}, id=2)
  data = call(compare_api, dummy_app, {HEXSHA: new, REF_HEXSHA: ref}, f'project=p&reference={REF_HEXSHA}').get_json()
  assert (data['status'], data['messages']) == ('missing', ['All the runs failed in the batch "default" of the reference.'])


def test_missing_batch(compare_api, dummy_app):
  new = make_commit(HEXSHA, {'default': fixture_outputs('new')})
  ref = make_commit(REF_HEXSHA, {'nightly': fixture_outputs('ref')}, id=2)
  data = call(compare_api, dummy_app, {HEXSHA: new}, 'project=p&batch=nightly', branch_commit=ref).get_json()
  assert data['status'] == 'missing'
  assert data['messages'] == ['No runs in the batch "nightly" of this commit.']


def test_milestone_reference(compare_api, dummy_app):
  milestones = [
    SimpleNamespace(id=12, label='v2.4.0', commit_hexsha=REF_HEXSHA, commit_project_id=None, batch='default', filter='', data={}),
    SimpleNamespace(id=11, label='v2.3.0', commit_hexsha='0000000', commit_project_id=None, batch='default', filter='', data={}),
    SimpleNamespace(id=10, label='', commit_hexsha=REF_HEXSHA, commit_project_id=None, batch='nightly', filter='indoor', data={'legacy_key': f'p/{REF_HEXSHA}/nightly'}),
  ]
  compare_api.milestones_of = lambda project_id: milestones
  # by its number in the project (backend/milestone_numbers.py: integration_tests/test_milestone_numbers.py)
  compare_api.find_by_ref = lambda ref, project_id, query=None: next((m for m in milestones if str(m.id) == ref), None)
  new = make_commit(HEXSHA, {'default': fixture_outputs('new')})
  ref = make_commit(REF_HEXSHA, {'default': fixture_outputs('ref')}, id=2)
  data = call(compare_api, dummy_app, {HEXSHA: new, REF_HEXSHA: ref}, 'project=p&reference=v2.4.0').get_json()
  assert (data['reference']['type'], data['reference']['milestone'], data['reference']['id']) == ('milestone', 'v2.4.0', REF_HEXSHA)
  # from its link: /p/milestone/12-v2-4-0
  data = call(compare_api, dummy_app, {HEXSHA: new, REF_HEXSHA: ref}, 'project=p&reference=%2312').get_json()
  assert (data['reference']['type'], data['reference']['id']) == ('milestone', REF_HEXSHA)
  # keys from before October 2026 still work, and we compare with the milestone's batch
  ref_nightly = make_commit(REF_HEXSHA, {'nightly': fixture_outputs('ref')}, id=2)
  data = call(compare_api, dummy_app, {HEXSHA: new, REF_HEXSHA: ref_nightly}, f'project=p&reference=p/{REF_HEXSHA}/nightly').get_json()
  assert (data['reference']['type'], data['reference']['batch']) == ('milestone', 'nightly')
  assert any('filter of the milestone' in m for m in data['messages'])
  assert data['status'] != 'missing'
  data = call(compare_api, dummy_app, {HEXSHA: new, REF_HEXSHA: ref}, 'project=p&reference=v2.3.0').get_json()
  assert (data['status'], data['reference']['id']) == ('missing', None)
  assert data['messages'] == ['The commit of the milestone "v2.3.0" has no results.']


def test_default_reference(compare_api, dummy_app):
  new = make_commit(HEXSHA, {'default': fixture_outputs('new')}, data={'qatools_config': {'project': {'reference_branch': 'develop'}}})
  call(compare_api, dummy_app, {HEXSHA: new}, 'project=p')
  assert compare_api.find_branch_commit.call_args.args[1] == 'develop'
  new.data = {'qatools_config': {'project': {'reference_branch': 'develop'}, 'gate': {'reference': 'release'}}}
  call(compare_api, dummy_app, {HEXSHA: new}, 'project=p')
  assert compare_api.find_branch_commit.call_args.args[1] == 'release'


def test_errors(compare_api, dummy_app):
  assert call(compare_api, dummy_app, {}, 'reference=main').status_code == 400
  assert call(compare_api, dummy_app, {}, 'project=p').status_code == 404
  with dummy_app.test_request_context('/api/v1/commit/main/compare?project=p'):
    assert compare_api.compare_commit('main')[1] == 400
  compare_api.is_authorized_user.return_value = False
  assert call(compare_api, dummy_app, {}, 'project=p').status_code == 403


def test_bit_accuracy(compare_api, dummy_app, tmp_path, monkeypatch):
  monkeypatch.setattr(compare_api, 'is_storage_path', lambda path: True)
  outputs = {}
  for side in ('new', 'ref'):
    for o in fixture_outputs(side):
      output_dir = tmp_path / str(o['id'])
      output_dir.mkdir()
      # run 101's output differs from its reference's, 102 has no manifest
      if o['id'] != 102:
        (output_dir / 'manifest.outputs.json').write_text(json.dumps({'out.png': {'md5': 'changed' if o['id'] == 101 else 'same'}}))
      outputs[o['id']] = o
  new = make_commit(HEXSHA, {'default': fixture_outputs('new')})
  ref = make_commit(REF_HEXSHA, {'default': fixture_outputs('ref')}, id=2)
  for commit in (new, ref):
    for output in commit.batches[0].outputs:
      output.output_dir = tmp_path / str(output.id)
  data = call(compare_api, dummy_app, {HEXSHA: new}, 'project=p&bit_accuracy=true', branch_commit=ref).get_json()
  # 109 has no reference run
  assert data['bit_accuracy'] == {'checked': 5, 'mismatched': 1, 'unavailable': 1, 'missing_files': 0, 'added_files': 0}
  tests = {t['id']: t for t in data['tests']}
  assert (tests[101]['bit_accurate'], tests[101]['bit_accuracy_mismatch']) == (False, ['out.png'])
  assert (tests[102]['bit_accurate'], tests[103]['bit_accurate'], tests[109]['bit_accurate']) == (None, True, None)

  # without the hash of a file, we can't say the run is the same
  (tmp_path / '103' / 'manifest.outputs.json').write_text(json.dumps({'out.png': {'st_size': 3}}))
  data = call(compare_api, dummy_app, {HEXSHA: new}, 'project=p&bit_accuracy=true', branch_commit=ref).get_json()
  assert data['bit_accuracy'] == {'checked': 4, 'mismatched': 1, 'unavailable': 2, 'missing_files': 0, 'added_files': 0}
  tests = {t['id']: t for t in data['tests']}
  assert (tests[103]['bit_accurate'], tests[103]['bit_accuracy_unknown']) == (None, ['out.png'])

  # the reference's manifest lists no file: nothing says the run is the same
  (tmp_path / '103' / 'manifest.outputs.json').write_text(json.dumps({'out.png': {'md5': 'same'}}))
  (tmp_path / str(tests[103]['reference_id']) / 'manifest.outputs.json').write_text('{}')
  data = call(compare_api, dummy_app, {HEXSHA: new}, 'project=p&bit_accuracy=true', branch_commit=ref).get_json()
  tests = {t['id']: t for t in data['tests']}
  assert (tests[103]['bit_accurate'], tests[103]['bit_accuracy_unknown']) == (None, ['out.png'])
  assert data['bit_accuracy']['unavailable'] >= 2
  # neither made files: the same
  (tmp_path / '103' / 'manifest.outputs.json').write_text('{}')
  data = call(compare_api, dummy_app, {HEXSHA: new}, 'project=p&bit_accuracy=true', branch_commit=ref).get_json()
  assert {t['id']: t for t in data['tests']}[103]['bit_accurate'] is True


def test_bit_accuracy_of_files_that_only_one_run_has(compare_api, dummy_app, tmp_path, monkeypatch):
  monkeypatch.setattr(compare_api, 'is_storage_path', lambda path: True)
  done = {'is_pending': False, 'is_failed': False}
  new = make_commit(HEXSHA, {'default': [run(1, 'a', **done), run(2, 'b', **done), run(3, 'c', **done)]})
  ref = make_commit(REF_HEXSHA, {'default': [run(11, 'a', **done), run(12, 'b', **done), run(13, 'c', **done)]}, id=2)
  files = {1: ['out.png', 'new.png'], 11: ['out.png', 'debug.png'], 2: ['log.txt'], 12: ['log.txt', 'out.png'], 3: ['out.png'], 13: ['log.txt']}
  for commit in (new, ref):
    for output in commit.batches[0].outputs:
      output.output_dir = tmp_path / str(output.id)
      output.output_dir.mkdir()
      (output.output_dir / 'manifest.outputs.json').write_text(json.dumps({f: {'md5': 'same'} for f in files[output.id]}))
  data = call(compare_api, dummy_app, {HEXSHA: new}, 'project=p&bit_accuracy=true', branch_commit=ref).get_json()
  keys = ('bit_accurate', 'bit_accuracy_mismatch', 'bit_accuracy_missing', 'bit_accuracy_added')
  assert [tuple(t.get(key) for key in keys) for t in data['tests']] == [
    # like `qa check-bit-accuracy` without --strict
    (True, [], ['debug.png'], ['new.png']),
    # none of the files to check is left
    (False, [], ['out.png'], None),
    (True, [], None, ['out.png']),
  ]
  assert data['bit_accuracy'] == {'checked': 3, 'mismatched': 1, 'unavailable': 0, 'missing_files': 2, 'added_files': 2}


def test_compare_says_which_files_count_for_bit_accuracy(compare_api, dummy_app):
  """For `qa gate`: a commit's qaboard.yaml can ignore the files that changed"""
  compare_api.read_manifest = lambda output: None
  new = make_commit(HEXSHA, {'default': fixture_outputs('new')}, data={'qatools_config': {'bit_accuracy': {'ignore': ['*.png']}}})
  def files(ref_data):
    ref = make_commit(REF_HEXSHA, {'default': fixture_outputs('ref')}, id=2, data=ref_data)
    return call(compare_api, dummy_app, {HEXSHA: new}, 'project=p&bit_accuracy=true', branch_commit=ref).get_json()['bit_accuracy'].get('checked_files')
  assert files({'qatools_config': {}}) == {'commit': {'ignore': ['*.png']}, 'reference': {}}
  # we don't know what the reference's was
  assert files({}) is None


def test_compare_says_the_reference_branches(compare_api, dummy_app):
  """For `qa gate`: a commit that changes `project.reference_branch` chooses what it's compared with"""
  project = SimpleNamespace(id='kitefin/camera-isp', data={'qatools_config': {'project': {'reference_branch': 'develop'}}, 'git': {'default_branch': 'trunk'}})
  new = make_commit(HEXSHA, {'default': fixture_outputs('new')}, project=project, data={'qatools_config': {'project': {'reference_branch': 'worse'}}})
  def branches(ref):
    reference = call(compare_api, dummy_app, {HEXSHA: new}, 'project=kitefin/camera-isp&reference=x', branch_commit=ref).get_json()['reference']
    return tuple(reference[key] for key in ('reference_branch', 'default_branch', 'project_reference_branch'))
  ref_with = lambda config: make_commit(REF_HEXSHA, {'default': fixture_outputs('ref')}, id=2, project=project, data={'qatools_config': config} if config is not None else {})
  assert branches(ref_with({'project': {'reference_branch': 'release'}})) == ('release', 'trunk', 'develop')
  assert branches(ref_with({'project': {}})) == branches(ref_with({'project': None})) == branches(ref_with(None)) == branches(None) == (None, 'trunk', 'develop')
  # a milestone of another project
  other = ref_with({'project': {'reference_branch': 'release'}})
  other.project_id = 'another/project'
  assert branches(other) == (None, 'trunk', 'develop')
  # nobody said: not a guess
  project.data = {'git': {'default_branch': 'trunk'}}
  assert branches(None) == (None, 'trunk', 'trunk')
  project.data = None
  assert branches(None) == (None, None, None)
