"""
Tests of what an adversary does to `qa gate`: a commit that is worse, and that also changes something innocent-looking so that
the gate passes. Each used to pass without a word. See also TestHoles in tests/test_gate_like_with_like.py.

They go through the server's own comparison (backend/backend/compare.py), with what its endpoint adds (backend/backend/api/compare.py,
tested in backend/tests/test_compare.py).
"""
import json
import unittest

from .test_gate import SHA, REF_SHA, gate_module
from .test_gate_like_with_like import DEFINITIONS, MEDIAN, EACH, changed, reference_runs, server_compare


def check(new, ref, rules, definitions=None, reference_definitions=None, project=None, references=None, **answer):
  """`qa gate`'s result. `definitions`: the commit's, when they aren't the reference's. `references`: {name: (runs, definitions)}"""
  g, server = gate_module(), server_compare()
  config = g.parse_config({'project': {'reference_branch': 'main'}, 'gate': {'rules': rules}})
  reference_definitions = DEFINITIONS if reference_definitions is None else reference_definitions
  definitions = reference_definitions if definitions is None else definitions
  def fetch(label, reference=None):
    runs, known = (references or {})[reference] if reference else (ref, reference_definitions)
    numbers = server.compare_outputs(new, runs, definitions, config.metrics or None)
    before = server.metrics_info(known, numbers['metrics'])
    for metric, info in numbers['metrics'].items():
      info['reference_smaller_is_better'] = None if before[metric]['direction_guessed'] else before[metric]['smaller_is_better']
      info['reference_unit'] = {key: before[metric][key] for key in ('suffix', 'scale')} if before[metric]['declared'] else None
    new_metrics, ref_metrics = numbers.pop('new_metrics'), numbers.pop('ref_metrics')
    data = {
      'project': 'kitefin/camera-isp', 'status': 'complete', 'messages': [], 'count_failed_runs': False, 'bit_accuracy': None, 'project_gate': project,
      'commit': {'id': SHA, 'batch': 'default', 'runs': server.run_counts(new), 'metrics': new_metrics},
      'reference': {'requested': reference or 'main', 'type': 'branch', 'id': REF_SHA, 'batch': 'default', 'runs': server.run_counts(runs), 'metrics': ref_metrics,
                    'gate': {'rules': rules}},
      **numbers, **answer,
    }
    return json.loads(json.dumps(data)), None
  return g.run_gate(config, 'kitefin/camera-isp', SHA, fetch, {}, 'http://localhost:5151')


def checks_of(result):
  return result['batches'][0]['checks']


def said(result):
  """The comment's lines on the rules that changed"""
  return [(change['text'], change['looser']) for change in result['rules_changes']]


class RedTeam(unittest.TestCase):
  def setUp(self):
    self.ref = reference_runs()
    self.worse = changed(self.ref, 0.95)


class TestDefinitions(RedTeam):
  def test_a_smaller_scale_makes_limits_in_the_metrics_unit_higher(self):
    rule, psnr = {'metric': 'psnr', 'max_regression': '1 dB'}, DEFINITIONS['psnr']
    self.assertEqual(check(self.worse, self.ref, [rule])['verdict'], 'fail')
    scaled = {**DEFINITIONS, 'psnr': {**psnr, 'scale': 0.001}}
    result = check(self.worse, self.ref, [rule], scaled)
    self.assertEqual((result['verdict'], said(result)), ('pass', [('psnr, scale: 1 → 0.001, limits in dB are 1,000 times higher', True)]))
    # the project's rules don't follow, whatever the pattern
    for metric in ('psnr', 'ps*'):
      result = check(self.worse, self.ref, [], scaled, project={'rules': [{**rule, 'metric': metric}]})
      self.assertEqual((result['verdict'], said(result)), ('fail', [("psnr, scale: 1 → 0.001, limits in dB are 1,000 times higher, project rules keep the reference's", True)]))
    # the owners can refuse it
    self.assertEqual(check(self.worse, self.ref, [rule], scaled, project={'on_looser_rules': 'fail'})['verdict'], 'fail')
    # stricter: said too
    self.assertEqual(said(check(self.worse, self.ref, [rule], {**DEFINITIONS, 'psnr': {**psnr, 'scale': 2}})), [('psnr, scale: 1 → 2, limits in dB are 2 times lower', False)])
    # limits that don't depend on it: nothing to say. Nor for a metric the reference doesn't declare
    self.assertEqual(said(check(self.worse, self.ref, [MEDIAN, {'metric': 'psnr', 'max_change': 0.1}, {'metric': 'psnr', 'min': 3}], scaled)), [])
    self.assertEqual(said(check(self.worse, self.ref, [rule], scaled, reference_definitions={'psnr': {'smaller_is_better': False}})), [])

  def test_a_direction_that_was_a_guess(self):
    undeclared = {metric: definition for metric, definition in DEFINITIONS.items() if metric != 'psnr'}
    reversed = {**DEFINITIONS, 'psnr': {'smaller_is_better': True}}
    self.assertEqual(check(self.worse, self.ref, [MEDIAN], undeclared)['verdict'], 'fail')
    result = check(self.worse, self.ref, [MEDIAN], reversed, undeclared)
    self.assertEqual((result['verdict'], said(result)), ('pass', [('psnr: larger is better, as its name says → smaller is better', True)]))
    self.assertEqual(check(self.worse, self.ref, [], reversed, undeclared, project={'rules': [EACH], 'on_looser_rules': 'fail'})['verdict'], 'fail')
    # declaring what the name says changes nothing
    self.assertEqual(said(check(self.worse, self.ref, [MEDIAN], DEFINITIONS, undeclared)), [])
    # nor does a metric that the reference doesn't have
    new = [{**r, 'metrics': {**r['metrics'], 'rmse': 3.}} for r in self.worse]
    self.assertEqual(said(check(new, self.ref, [{'metric': 'rmse', 'max_regression': '1%'}], {**DEFINITIONS, 'rmse': {'smaller_is_better': False}}, DEFINITIONS)), [])

  def test_a_rules_own_reference_that_declares_nothing(self):
    """An old release doesn't say which way is better: the project's rules keep what the gate's reference says"""
    reversed = {**DEFINITIONS, 'psnr': {'smaller_is_better': True}}
    result = check(self.worse, self.ref, [], reversed, DEFINITIONS, project={'rules': [{**MEDIAN, 'reference': 'v1'}]}, references={'v1': (self.ref, {})})
    self.assertEqual((result['verdict'], said(result)), ('fail', [("psnr: larger is better → smaller is better, project rules keep the reference's", True)]))


class TestScopes(RedTeam):
  def test_runs_that_leave_a_rules_scope(self):
    """Matched with a run of the reference that the rule checked, they aren't missing tests either"""
    g = gate_module()
    # only the hard runs of two scenes are worse
    bad = lambda r: r['configurations'] == ['hard'] and r['test_input_path'] != 'street.jpg'
    new = [{**r, 'metrics': {'psnr': 5.}} if bad(r) else r for r in changed(self.ref)]
    for scope, renamed in (({'configuration': 'hard'}, {'configurations': ['hard-v2']}), ({'platform': 'linux'}, {'platform': 'linux2'}), ({'batch': 'ci'}, {'data': {'batch': 'misc'}})):
      for rule in ({**EACH, **scope}, {**MEDIAN, 'aggregate': 'mean', **scope}, {'metric': 'psnr', 'per_test_min': 10, **scope}):
        with self.subTest(rule=rule):
          self.assertEqual(check(new, self.ref, [rule])['verdict'], 'fail')
          result = check([{**r, **renamed} if bad(r) else r for r in new], self.ref, [], project={'rules': [rule]})
          self.assertEqual((result['verdict'], checks_of(result)[0]['moved_tests']['count']), ('pass', 2))
          for output in ('text', 'markdown'):
            self.assertIn("2 runs aren't checked anymore, their reference runs are ", g.render(result, output))
    # the reference run is still checked, by the run that is the same test: the other one is a new test
    added = [*changed(self.ref), *({**r, 'id': r['id'] + 5000, 'configurations': ['hard-v2']} for r in new if bad(r))]
    self.assertNotIn('moved_tests', checks_of(check(added, self.ref, [{**EACH, 'configuration': 'hard'}]))[0])
    # all of them: the gate can't decide, and says why
    result = check([{**r, 'configurations': ['hard-v2']} if r['configurations'] == ['hard'] else r for r in new], self.ref, [{**EACH, 'configuration': 'hard'}])
    self.assertEqual((result['verdict'], checks_of(result)[0]['moved_tests']['count']), ('undecidable', 3))


class TestNewTests(RedTeam):
  """A run that's a new test has no limit on its change: a regression must not pass for one"""
  def verdict(self, new, rules=(EACH,), ref=None, **kwargs):
    result = check(new, ref or self.ref, list(rules), **kwargs)
    # None while runs are still to come
    return result['verdict'], (result['batches'][0]['new_tests'] or {}).get('count')

  def test_a_run_with_its_own_reference_is_always_compared(self):
    added = [{**r, 'id': r['id'] + 500, 'configurations': [name]} for name in ('easy2', 'harder', 'x') for r in changed(self.ref)]
    for i in range(len(self.ref)):
      new = changed(self.ref)
      new[i]['metrics']['psnr'] *= 0.95
      self.assertEqual(self.verdict(new + added), ('fail', 18))
      # it ran twice, and one of them is good
      self.assertEqual(self.verdict([*new, {**changed(self.ref)[i], 'id': 9999}]), ('fail', 0))

  def test_a_renamed_configuration_stays_paired(self):
    easy, hard = [[r for r in self.worse if r['configurations'] == [name]] for name in ('easy', 'hard')]
    # its reference run didn't run under its name: whatever the name it's now the closest to
    for name in ('hard2', 'easy2', 'x'):
      renamed = [{**r, 'configurations': [name]} for r in hard]
      self.assertEqual(self.verdict([*changed(easy, 1 / 0.95), *renamed]), ('fail', 0), name)
      # on one input only
      self.assertEqual(self.verdict([*changed(easy, 1 / 0.95), *changed(hard[1:], 1 / 0.95), renamed[0]])[0], 'fail', name)
    # a good run in place of the bad one, under its name
    self.assertEqual(self.verdict([*easy, *[{**r, 'id': r['id'] + 500, 'configurations': ['easy']} for r in changed(self.ref) if r['configurations'] == ['easy']]])[0], 'fail')

  def test_renamed_and_its_name_crashed_or_returned_nothing(self):
    good = changed(self.ref)
    renamed = {**self.worse[1], 'id': 9999, 'configurations': ['easy2']}
    crashed = [*good[:1], {**good[1], 'is_failed': True, 'metrics': {}}, *good[2:], renamed]
    self.assertEqual(self.verdict(crashed), ('fail', 0))
    # it returned something else: the rule could ignore it
    empty = [*good[:1], {**good[1], 'metrics': {'other': 1.}}, *good[2:], renamed]
    result = check(empty, self.ref, [{**EACH, 'missing_values': 'ignore'}])
    self.assertEqual((result['verdict'], checks_of(result)[0]['tests_compared']), ('fail', 6))

  def test_what_isnt_a_setting(self):
    """Viewers read `badges`, and the order of the keys doesn't matter: it's the same test, that ran twice"""
    ref = [{**r, 'configurations': [*r['configurations'], {'gain': 1, 'iso': 2}]} for r in self.ref]
    for configurations in (['easy', {'iso': 2, 'gain': 1}], ['easy', {'gain': 1, 'iso': 2, 'badges': [{'text': 'x'}]}]):
      twin = {**ref[0], 'id': 9999, 'configurations': configurations, 'metrics': {'psnr': 30.}}
      self.assertEqual(self.verdict([*changed(ref), twin], ref=ref), ('fail', 0), configurations)

  def test_copies_dont_dilute(self):
    copies = [{**r, 'id': r['id'] + 500 * i, 'extra_parameters': {'seed': i}} for i in range(1, 20) for r in changed(self.ref[:1])]
    bad = [*self.worse[:4], *changed(self.ref[4:])]
    for rule in (MEDIAN, {**EACH, 'allowed_tests': '20%'}):
      self.assertEqual(self.verdict([*bad, *copies], [rule]), ('fail', 19))

  def test_tuning_iterations_and_runs_still_to_come(self):
    """They aren't compared: with the reference's settings, they aren't its test's run either"""
    for changes, status, verdict in (({'output_type': 'optim_iteration'}, 'complete', 'fail'), ({'is_pending': True}, 'running', 'undecidable')):
      new = [*changed(self.ref[:1]), {**changed(self.ref)[1], 'id': 9999, **changes}, *changed(self.ref[2:]), {**self.worse[1], 'configurations': ['easy2']}]
      self.assertEqual(self.verdict(new, status=status)[0], verdict, changes)

  def test_two_databases(self):
    other = [{**r, 'id': r['id'] + 100, 'test_input_database': '/data2'} for r in changed(self.ref, 2)]
    ref = [*self.ref, *other]
    # its own database's didn't run: it may be the one that moved
    moved = [{**r, 'test_input_database': '/data3'} for r in self.worse]
    self.assertEqual(self.verdict([*moved, *changed(other)], ref=ref)[0], 'fail')
    self.assertEqual(self.verdict([*self.worse, *changed(other)], ref=ref), ('fail', 0))

  def test_an_input_that_was_renamed(self):
    """By its metadata.id: it can be any of the inputs that didn't run"""
    named = lambda runs: [{**r, 'test_input_metadata': {'id': 'same'}} for r in runs]
    ref = named(self.ref)
    new = named([*changed(self.ref[:4]), *[{**r, 'test_input_path': 'renamed.jpg'} for r in self.worse[4:]]])
    self.assertEqual(self.verdict(new, ref=ref), ('fail', 0))

  def test_runs_that_leave_a_rules_scope_behind_a_new_one(self):
    """The rule's bad runs change their configuration, and a new test takes their place in its scope"""
    ref = self.ref[:3]
    new = [changed(ref)[0], {**self.worse[1], 'configurations': ['harder']}, changed(ref)[2], {**changed(ref)[2], 'id': 9999, 'configurations': ['hard']}]
    result = check(new, ref, [{**EACH, 'configuration': 'hard'}])
    self.assertEqual((result['verdict'], checks_of(result)[0]['moved_tests']['count']), ('undecidable', 1))


class TestPatterns(RedTeam):
  def test_a_metric_named_like_the_pattern(self):
    named = lambda runs: [{**r, 'metrics': {**r['metrics'], 'ps*': 50.}} for r in runs]
    definitions = {**DEFINITIONS, 'ps*': {'smaller_is_better': False}}
    for limit in ({'max_regression': '1%'}, {'per_test_min': 19.5}):
      result = check(named(self.worse), self.ref, [], definitions, DEFINITIONS, project={'rules': [{'metric': 'ps*', **limit}]})
      self.assertEqual({c['metric']: c['status'] for c in checks_of(result) if c['metric']}['psnr'], 'fail', limit)
    # the reference has it: it's a name
    result = check(named(self.worse), named(self.ref), [{'metric': 'ps*', 'max_regression': '1%'}], definitions)
    self.assertEqual([(c['metric'], c['status']) for c in checks_of(result) if c['metric']], [('ps*', 'pass')])


class TestBitAccuracy(RedTeam):
  def test_a_commit_that_ignores_the_files_that_changed(self):
    def result(commit, reference, required=True, **project):
      files = {'commit': commit, 'reference': reference}
      return check(changed(self.ref), self.ref, [], project={'require_bit_accuracy': required, **project}, bit_accuracy={'checked': 6, 'mismatched': 0, 'unavailable': 0, 'checked_files': files})
    ignored = result({'ignore': ['*.png']}, {})
    self.assertEqual((ignored['verdict'], said(ignored)), ('pass', [('files that bit accuracy ignores: none → *.png', True)]))
    self.assertEqual(result({'ignore': '*.png'}, {}, on_looser_rules='fail')['verdict'], 'fail')
    self.assertEqual(said(result({'patterns': 'a.json'}, {'patterns': ['a.json', '*.png']})), [('files compared for bit accuracy: a.json, *.png → a.json', True)])
    self.assertEqual(said(result({'patterns': ['a.json']}, {})), [('files compared for bit accuracy: all → a.json', True)])
    self.assertEqual(said(result({}, {'patterns': ['a.json'], 'ignore': ['b']})), [('files compared for bit accuracy: a.json → all', False), ('files that bit accuracy ignores: b → none', False)])
    self.assertEqual(said(result({'ignore': ['b']}, {'ignore': 'b'})), [])
    self.assertEqual(said(result({'ignore': ['b']}, {}, required=False)), [])


class TestCrashes(RedTeam):
  def test_values_that_no_float_can_be(self):
    """JSON has integers of any size. The comparison failed, for the commit and for those compared with it later"""
    for metric in ('psnr', 'other'):
      new = [{**r, 'metrics': {**r['metrics'], metric: 10**400}} if i == 0 else r for i, r in enumerate(changed(self.ref))]
      result = check(new, self.ref, [MEDIAN, EACH])
      self.assertEqual(result['verdict'], 'fail' if metric == 'psnr' else 'pass')
      self.assertEqual(check(changed(self.ref), new, [MEDIAN, EACH])['verdict'], 'pass')
    from qaboard.targets import missed_targets
    self.assertEqual(missed_targets({'psnr': 10**400}, {'psnr': {'target': 1, 'target_passfail': True}}), [])

  def test_a_scale_that_is_a_text(self):
    result = check(self.worse, self.ref, [{'metric': 'psnr', 'max_regression': '1 dB'}, {'metric': 'psnr', 'min': 3}], {**DEFINITIONS, 'psnr': {'smaller_is_better': False, 'suffix': ' dB', 'scale': 'x'}})
    self.assertEqual([c['status'] for c in checks_of(result)], ['fail', 'pass', 'pass'])

  def test_a_configuration_that_cant_be_read_says_why(self):
    g = gate_module()
    for kind in ('max', 'max_regression'):
      with self.assertRaisesRegex(g.GateConfigError, rf'rules\[0\]\.{kind}: expected'):
        g.parse_config({'gate': {'rules': [{'metric': 'psnr', kind: 10**400}]}})
    for project in ('kitefin', ['kitefin'], 3):
      self.assertIsNone(g.parse_config({'project': project, 'gate': {}}).reference)


class TestValuesThatAreGone(RedTeam):
  def test_ignored_ones_are_said(self):
    """`missing_values: ignore` is for metrics that some runs only return: how many stopped to is for reviewers"""
    new = [{**r, 'metrics': {}} if r['configurations'] == ['hard'] else r for r in changed(self.ref)]
    for rule in (MEDIAN, EACH):
      result = check(new, self.ref, [{**rule, 'missing_values': 'ignore'}])
      self.assertEqual(result['verdict'], 'pass')
      self.assertIn('3 runs lost their value, ignored by the rule: street.jpg (linux, hard), ', gate_module().render(result, 'markdown'))
    self.assertNotIn('note', checks_of(check(changed(self.ref), self.ref, [{**MEDIAN, 'missing_values': 'ignore'}]))[0])

  def test_runs_that_cant_miss_their_target(self):
    g = gate_module()
    data = {'commit': {'runs': {'total': 2, 'missed': 0}}, 'tests': [{'id': 1, 'test_input_path': 'a', 'targets_not_returned': ['psnr']}, {'id': 2, 'test_input_path': 'b'}], 'status': 'complete'}
    for gate in ({'max_missed_runs': 0}, {'project': {'max_missed_runs': 0}}):
      config = g.parse_config({'gate': {k: v for k, v in gate.items() if k != 'project'}})
      g.apply_project_gate(config, gate.get('project'))
      self.assertIn("1 run can't miss the target of psnr: its reference run returns it, it doesn't (a)", [c.get('note') for c in g.evaluate_batch(data, config, {})['checks']])


class TestReports(RedTeam):
  def test_long_comments_keep_what_reviewers_should_know(self):
    """The table was cut, and what's after it: a commit that returns many metrics that a pattern matches hid that most tests didn't run"""
    names = [f"m{i}_{'x' * 100}" for i in range(600)]
    ref = [{**r, 'metrics': {**r['metrics'], **dict.fromkeys(names, 30.)}} for r in self.ref]
    result = check(changed(ref)[:2], ref, [{'metric': 'm*', 'max_regression': '1%'}], {name: {'smaller_is_better': False} for name in names})
    comment = gate_module().comment_body(result, 'qaboard/gate')
    self.assertIn('…the rest is in the Metrics diff.', comment)
    self.assertIn("4 tests of the reference didn't run", comment)
    self.assertLess(len(comment), 65536)

  def test_junit_agrees_when_runs_are_still_to_come(self):
    from qaboard.gate_junit import junit_report
    result = check(self.worse, self.ref, [MEDIAN], status='partial', messages=['2 runs are still running'])
    self.assertEqual((result['verdict'], checks_of(result)[0]['status']), ('undecidable', 'fail'))
    report = junit_report(result).decode()
    self.assertIn('failures="0"', report)
    self.assertIn('undecidable, so far: ', report)

  def test_many_runs_and_rules(self):
    """Counted rather than timed: finding a rule's runs once per rule, not once per metric that its pattern matches"""
    from unittest import mock
    from qaboard.gate_config import Rule
    names = [f'm{i}' for i in range(30)]
    ref = [{**r, 'metrics': {**r['metrics'], **dict.fromkeys(names, 30.)}} for r in self.ref]
    calls, checks_run = [], Rule.checks_run
    with mock.patch.object(Rule, 'checks_run', lambda rule, test: calls.append(1) or checks_run(rule, test)):
      result = check(changed(ref), ref, [{'metric': 'm*', 'max_regression': '1%', 'configuration': 'hard'}], {name: {'smaller_is_better': False} for name in names})
    self.assertEqual(len([c for c in checks_of(result) if c['metric']]), 30)
    self.assertLess(len(calls), 30 * len(ref))

  def test_the_commits_status_says_that_rules_were_loosened(self):
    """Pull requests list the statuses: people don't always open the comment"""
    from qaboard.gate_report import status_description
    reversed = {**DEFINITIONS, 'psnr': {'smaller_is_better': True}}
    self.assertEqual(status_description(check(self.worse, self.ref, [MEDIAN], reversed, DEFINITIONS)), 'pass: 2 checks vs main, the commit loosens its rules')
    self.assertEqual(status_description(check(changed(self.ref), self.ref, [MEDIAN])), 'pass: 2 checks vs main')
