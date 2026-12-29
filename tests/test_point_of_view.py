"""
What the commit page says at a glance (qaboard/point_of_view/), on the recorded cases of tests/scripts/point_of_view/cases
"""
import json
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent / 'scripts' / 'point_of_view'
sys.path.insert(0, str(SCRIPTS))
from evaluate import ANSWERS, answer, judge  # noqa: E402
from replay import CASES, ReplayApi, case_names, facts_of_case  # noqa: E402

from qaboard.evidence import answers as evidence  # noqa: E402
from qaboard.point_of_view.facts import change_text, common_change, facts_of, key_metrics_of, run_name, settings_change  # noqa: E402
from qaboard.point_of_view.rules import MAX_DETAILS, view_of  # noqa: E402

# what the rules don't say yet: they don't name the figure-8s among 4 runs that get worse
MISSED = {'slam-trusts-icp'}


class TestRules(unittest.TestCase):
  def test_every_case_says_what_matters(self):
    for name in case_names():
      with self.subTest(name):
        facts = facts_of_case(name)
        missing, false = judge(name, facts, view_of(facts))
        self.assertEqual(false, [])
        if name not in MISSED:
          self.assertEqual(missing, [])

  def test_the_web_app_says_the_same(self):
    # webapp/src/pointOfView/__tests__/parity.test.js reads this file. To update it: tests/scripts/point_of_view/evaluate.py --write
    self.assertEqual(json.loads(ANSWERS.read_text()), {name: answer(name) for name in case_names()})

  def test_it_stays_short(self):
    for name in case_names():
      with self.subTest(name):
        view = view_of(facts_of_case(name))
        self.assertLess(len(view.text), 260)
        self.assertLessEqual(len(view.details), MAX_DETAILS)
        self.assertFalse([d for d in view.details if d in view.text])

  def test_it_describes_and_doesnt_judge(self):
    for name in case_names():
      view = view_of(facts_of_case(name))
      self.assertNotRegex(' '.join([view.text, view.failures, *view.details]).lower(), r'worth|your time|\bship|merge\b|approve|careful')

  def test_failures(self):
    facts = facts_of_case('night-regressions-and-crashes')
    self.assertEqual(view_of(facts).failures, 'They worked in main.')
    # said once: the page has how many next to it
    self.assertNotIn('crash', view_of(facts).text)
    self.assertEqual(view_of(replace(facts, new_failures=1, known_failures=1)).failures, '1 of them worked in main.')
    self.assertEqual(view_of(replace(facts, new_failures=0, known_failures=2)).failures, 'They failed in main too.')
    self.assertEqual(view_of(replace(facts, new_failures=0, known_failures=0)).failures, '')

  def test_quiet_without_key_metrics(self):
    facts = facts_of_case('night-regressions-and-crashes')
    for metrics in ([], [replace(m, main=False) for m in facts.metrics]):
      view = view_of(replace(facts, metrics=metrics))
      self.assertEqual((view.text, view.failures, view.start, view.details), ('', '', None, []))

  def test_no_exchange_without_something_worse(self):
    facts = facts_of_case('fewer-runs-on-purpose')
    self.assertRegex(view_of(replace(facts, removed=2)).text, r'^2 runs of main are gone\. (PSNR|Noise)[^.]* .* improved\.')

  def test_times_vary(self):
    facts = facts_of_case('nothing-moved')
    self.assertEqual(view_of(facts).text, 'No notable change in the metrics.')
    time = replace(facts.metrics[0], label='Runtime', time=True, summary='worse', change='+12%', worse_runs=6, worst_change='+20%', severity=.1)
    view = view_of(replace(facts, metrics=[time]))
    self.assertEqual((view.tone, view.text), ('fine', 'No notable change besides Runtime (+12%): times vary from run to run.'))
    # nothing the page shows in red: nothing to explain
    self.assertEqual(view_of(replace(facts, metrics=[replace(time, summary='same')])).text, 'No notable change in the metrics.')

  def test_as_many_worse_as_better_could_be_chance(self):
    facts = facts_of_case('nothing-moved')
    moved = replace(facts.metrics[0], label='Score', name='Score', main=True, time=False, summary='worse', change='-0.1%', compared=200, worse_runs=4,
                    better_runs=3, worst_change='-2%', best_change='+2%', worst_size=.02, severity=.02, gain=.02, newly_missed=0, mostly=None)
    text = lambda **changes: view_of(replace(facts, runs=200, slices=[], metrics=[replace(moved, **changes)]))  # noqa: E731
    self.assertEqual((text().tone, text().text), ('fine', 'Score moved both ways: worse on 4 of 200 runs, better on 3 (-0.1% for the average).'))
    # not when one explodes, misses its target, or when most get worse
    for changes in ({'worst_size': 3.}, {'newly_missed': 1}, {'worse_runs': 9}):
      with self.subTest(changes):
        self.assertIn('Score got worse on', text(**changes).text)

  def test_quiet_when_a_batch_is_compared_with_itself(self):
    self.assertEqual(view_of(replace(facts_of_case('nothing-moved'), itself=True)).text, '')

  def test_nothing_is_concluded_while_runs_are_unfinished(self):
    view = view_of(facts_of_case('still-running'))
    self.assertEqual((view.tone, view.text, view.details), ('wait', '', []))


class TestFacts(unittest.TestCase):
  TARGETS = {}

  def facts(self, name, tolerance=None, metrics=None):
    case = json.loads((CASES / f'{name}.json').read_text())
    for key, value in self.TARGETS.items():
      case['compare']['metrics'][key]['target'] = value
    for key, value in (tolerance or {}).items():
      case['compare']['metrics'][key]['tolerance'] = value
    return facts_of(ReplayApi(case), evidence.Selection(project=case['project'], commit=case['commit']), metrics)

  def test_key_metrics(self):
    self.assertEqual(key_metrics_of({'default_metric': 'psnr', 'main_metrics': ['ssim'], 'summary_metrics': []}), ['ssim'])
    self.assertEqual(key_metrics_of({'default_metric': 'psnr'}), ['psnr'])
    self.assertEqual(key_metrics_of({'available_metrics': {'psnr': {}}, 'main_metrics': ['is_failed']}), [])
    # the owners' choice
    facts = self.facts('halos-behind-better-psnr', metrics={'main_metrics': ['psnr'], 'summary_metrics': ['psnr']})
    self.assertEqual([m.key for m in facts.metrics if m.main], ['psnr'])
    self.assertEqual(view_of(self.facts('halos-behind-better-psnr', metrics={})).text, '')

  def test_the_projects_tolerance_decides_what_is_small(self):
    self.assertEqual(self.facts('orders-in-the-message').metric('noise').worse_runs, 24)
    self.assertEqual(self.facts('orders-in-the-message', {'noise': '50%'}).metric('noise').worse_runs, 0)
    # and that a time isn't noise
    self.assertTrue(self.facts('latency-noise-only').metric('latency_p99').time)
    self.assertFalse(self.facts('latency-noise-only', {'latency_p99': '1%'}).metric('latency_p99').time)

  def test_a_target_crossed_within_the_tolerance(self):
    missed = lambda tolerance: self.facts('orders-in-the-message', tolerance).metric('noise').newly_missed  # noqa: E731
    case = json.loads((CASES / 'orders-in-the-message.json').read_text())
    cells = [t['metrics']['noise'] for t in case['compare']['tests'] if 'noise' in t['metrics']]
    target = max(c['ref'] for c in cells)
    with patch.dict(self.TARGETS, {'noise': target}):
      self.assertGreater(missed({}), 0)
      self.assertEqual(missed({'noise': '50%'}), 0)

  def test_the_reference_of_the_page_isnt_named_after_its_branch(self):
    # the page sends a commit: it can be a milestone, or an old commit of main
    case = json.loads((CASES / 'fewer-runs-on-purpose.json').read_text())
    self.assertEqual(facts_of(ReplayApi(case), evidence.Selection(project=case['project'], commit=case['commit'])).reference, 'main')
    case['compare']['reference'].update(requested='d' * 40, type='commit')
    facts = facts_of(ReplayApi(case), evidence.Selection(project=case['project'], commit=case['commit']))
    self.assertIn('of the reference are gone.', view_of(replace(facts, removed=2)).text)

  def test_settings_that_changed(self):
    new = {'reference_id': 1, 'platform': 'linux', 'configurations': ['int8', 'size-320'], 'extra_parameters': {'prompt': 'v3', 'badges': [{'text': 'card'}]}}
    change = lambda **mismatch: common_change([settings_change({**new, 'reference_mismatch': mismatch})])  # noqa: E731
    self.assertEqual(change(extra_parameters={'prompt': 'v2'}), 'prompt v3 instead of v2')
    self.assertEqual(change(configurations=['fp32', 'size-320'], platform=None), 'int8 instead of fp32')
    # those in configurations, by name: not as JSON
    isp = lambda gain: {'isp': {'nr': {'gain': gain}, 'awb': 'auto'}}  # noqa: E731
    self.assertEqual(common_change([settings_change({**new, 'configurations': ['base', isp(4)], 'reference_mismatch': {'configurations': ['base', isp(3)]}})]), 'isp.nr.gain 4 instead of 3')
    # links on the cards aren't settings
    self.assertIsNone(change(extra_parameters={'prompt': 'v3', 'badges': []}))
    # other values for each run: only what they are
    several = [settings_change({**new, 'extra_parameters': {'model': m}, 'reference_mismatch': {'extra_parameters': {'model': 'old'}}}) for m in ('a', 'b')]
    self.assertEqual(common_change(several), 'model')

  def test_names_are_short(self):
    runs = [{'test_input_database': '/', 'test_input_path': 'a.png', 'configurations': [c, {'badges': [{'href': 'https://x.example'}]}], 'extra_parameters': {'p': 1}} for c in ('day', 'night')]
    index = evidence.tests_by_name(runs)
    self.assertEqual(run_name(runs[0], index), 'a.png (day)')
    self.assertEqual(evidence.test_name(runs[0], index), 'a.png (day, p=1)')
    # the same configurations: their parameters tell them apart, and nothing else is said
    runs[1] = {**runs[0], 'extra_parameters': {'p': 2}}
    self.assertEqual(run_name(runs[0], evidence.tests_by_name(runs)), 'a.png (p=1)')

  def test_changes_read_like_people_think_of_them(self):
    self.assertEqual(change_text(33, 30, {'suffix': ' dB'}), '+3 dB')
    self.assertEqual(change_text(0.11, 0.04, {'suffix': '%', 'scale': 100}), '+7 pts')
    self.assertEqual(change_text(474, 498, {}), '-24')
    self.assertEqual(change_text(240_000, 4000, {}), '×60')
    self.assertEqual(change_text(1.5, 1.2, {'suffix': ' s'}), '+25%')
    self.assertEqual(change_text(272.4, 1.0, {'suffix': ' ms'}), '×272')
    self.assertEqual(change_text(1, 0, {}), '+1')


if __name__ == '__main__':
  unittest.main()
