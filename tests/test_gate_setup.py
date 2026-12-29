"""Tests of what helps people set `qa gate` up: --init, --explain, --backtest, and of its JUnit report"""
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml

from qaboard.gate import backtest as gate_backtest, explain as gate_explain, init as gate_init, junit as gate_junit
from qaboard.gate.config import parse_config
from qaboard.gate.report import json_safe
from qaboard.gate.sentences import other_checks, rule_sentences
from qaboard.junit import read_junit

from .test_gate import SHA, TestGateCommand as GateCommand
from .test_gate_like_with_like import changed, check_gate, comparison, reference_runs, run

QA_GATE, SET_UP = GateCommand.qa_gate, GateCommand.setUp
del GateCommand

FIXTURE = json.loads((Path(__file__).parent / 'fixtures' / 'gate-sentences.json').read_text())


class TestSentences(unittest.TestCase):
  def test_as_the_web_app_says_them(self):
    self.assertGreater(len(FIXTURE['cases']), 20)
    for case in FIXTURE['cases']:
      self.assertEqual(rule_sentences(case['rule'], lambda metric: FIXTURE['definitions'].get(metric) or {}), case['sentences'], case['rule'])

  def test_the_other_checks(self):
    self.assertEqual(other_checks({}, 0), ['Fails when a run fails.'])
    self.assertEqual(other_checks({'max_failed_runs': None, 'max_missing_tests': 2, 'require_bit_accuracy': 'strict', 'expect_batches': {'default': ['ci', 'perf']}}, 0), [
      'Waits until there are runs of qa batch ci and qa batch perf with the label default.', "Doesn't fail when runs fail (max_failed_runs: null).",
      "Fails when more than 2 tests of the reference didn't run.", "Fails when a run's output files differ from the reference's, or some are missing."])


def propose(new, ref, recap=None, settings=None, local=None, history=(), **answer):
  local = local or {}
  data = comparison(new, ref, **answer)
  return gate_init.propose(data, 'default', ['default'], 'main', local, {'available_metrics': local}, recap or {}, settings or {}, list(history)), data


def runs_with(metric, values, start=1):
  return [run(start * 100 + i, f'{i}.jpg', **{metric: value}) for i, value in enumerate(values)]


class TestInit(unittest.TestCase):
  def rules(self, metric, new, ref=None, **kwargs):
    proposal, _ = propose(runs_with(metric, new, 2), runs_with(metric, ref if ref is not None else new), **kwargs)
    return [item.rule for item in proposal.rules], proposal

  def test_a_rule_for_each_kind_of_metric(self):
    rules, proposal = self.rules('psnr', [30., 31, 32])
    self.assertEqual((rules, proposal.verdict), ([{'metric': 'psnr', 'max_regression': '1%', 'per_test_max_regression': '5%'}], 'pass'))
    # a guess, and none on each test: the machine's noise isn't known yet
    self.assertEqual(self.rules('latency_mean', [30., 31, 32])[0], [{'metric': 'latency_mean', 'max_regression': '10%'}])
    # perfect on every test
    self.assertEqual(self.rules('unsafe', [0, 0, 0])[0], [{'metric': 'unsafe', 'per_test_max': 0}])
    better = {'smaller_is_better': False}
    self.assertEqual(self.rules('exact', [1, 1], local={'exact': better})[0], [{'metric': 'exact', 'per_test_min': 1}])
    # 0 or 1: the median hides everything
    self.assertEqual(self.rules('solved', [1, 0, 1], local={'solved': better})[0], [{'metric': 'solved', 'max_regression': '5%', 'aggregate': 'mean'}])
    # one test that passes in the reference, and didn't
    _, proposal = self.rules('solved', [0], [1], local={'solved': {'smaller_is_better': True}})
    self.assertIn('one test is 100%', proposal.rules[0].why)
    # counts add up
    self.assertEqual(self.rules('errors', [3, 0, 1], local={'errors': {'smaller_is_better': True, 'aggregation': 'sum'}})[0], [{'metric': 'errors', 'max_regression': '1%', 'aggregate': 'sum'}])
    # nothing says which way is better
    self.assertEqual(self.rules('blob', [3., 4., 5.])[0], [{'metric': 'blob', 'max_change': '1%', 'per_test_max_change': '5%'}])

  def history(self, metric, factors, values=(30., 31, 32)):
    ref = runs_with(metric, values)
    return [comparison(runs_with(metric, [value * factor for value in values], 2), ref) for factor in factors]

  def test_limits_come_from_past_commits(self):
    def limits(metric, factors):
      rules, proposal = self.rules(metric, [30., 31, 32], history=self.history(metric, factors))
      return {k: v for k, v in rules[0].items() if k != 'metric'}, proposal
    # quiet: the lowest limits people would set, for timings too
    for metric in ('psnr', 'latency_mean'):
      self.assertEqual(limits(metric, [1., .998, 1.002, 1.])[0], {'max_regression': '1%', 'per_test_max_regression': '5%'})
    # noisy
    rule, proposal = limits('psnr', [.98, 1.02, .98, 1.02, .98])
    self.assertEqual(rule, {'max_regression': '4%', 'per_test_max_regression': '8%'})
    self.assertEqual(proposal.history, ['pass'] * 5)
    # a commit that was much worse doesn't make it wider
    rule, proposal = limits('psnr', [1., 1., .5, 1., 1.])
    self.assertEqual((rule['max_regression'], proposal.history.count('fail')), ('1%', 1))
    # too few to know
    self.assertEqual(limits('psnr', [.9, .9])[0]['max_regression'], '1%')

  def test_no_limit_on_each_test_when_one_often_moves(self):
    ref = runs_with('psnr', [30., 31, 32])
    history = [comparison(runs_with('psnr', [30. * factor, 31, 32], 2), ref) for factor in (.8, 1, 1, .8, 1, 1, .8)]
    rules, proposal = self.rules('psnr', [30., 31, 32], history=history)
    self.assertEqual(rules, [{'metric': 'psnr', 'max_regression': '1%'}])
    self.assertIn('No limit on each test, one moved by more than 5% in 3 of the last 7 commits', proposal.rules[0].why)

  def test_perfect_metrics_that_often_werent_only_warn(self):
    ref = runs_with('unsafe', [0, 0, 0])
    history = [comparison(runs_with('unsafe', [0, flaky, 0], 2), ref) for flaky in (1, 0, 1, 0)]
    self.assertEqual(self.rules('unsafe', [0, 0, 0], history=history)[0], [{'metric': 'unsafe', 'per_test_max': 0, 'on_fail': 'warn'}])

  def test_no_test_may_be_missing_when_none_was(self):
    ref = reference_runs()
    same, fewer = comparison(changed(ref), ref), comparison(changed(ref)[:-1], ref)
    def gate(new, history):
      proposal, _ = propose(new, ref, history=history)
      text = gate_init.as_yaml(proposal)
      return yaml.safe_load(text)['gate'].get('max_missing_tests'), text
    self.assertEqual(gate(changed(ref), [same] * 3)[0], 0)
    for new, history, why in ((changed(ref), [same] * 2, 'once there are more commits'), (changed(ref), [same, fewer, same], '1 of the last 3 commits left tests out'),
                              (changed(ref)[:-1], [same] * 3, "1 test of the reference didn't run here")):
      limit, text = gate(new, history)
      self.assertIsNone(limit)
      self.assertIn(f'Not set: {why}', text)
    # older servers
    for data in (same, fewer):
      data.pop('reference_only')
    self.assertIn('upgrade it', gate_init.as_yaml(gate_init.propose(same, 'default', ['default'], 'main', {}, {}, {}, {}, [same] * 3)))

  def test_a_commit_that_fails_its_own_gate_is_said(self):
    rules, proposal = self.rules('psnr', [20., 21, 22], [40., 41, 42])
    self.assertEqual(proposal.verdict, 'fail')
    self.assertIn('psnr, median: ', proposal.problems[0])
    # not hidden in a wider limit
    self.assertEqual(rules, [{'metric': 'psnr', 'max_regression': '1%', 'per_test_max_regression': '5%'}])
    self.assertIn('These results fail it', gate_init.verdict_lines(proposal, {'status': 'complete', 'reference': {'id': 'a'}})[0])

  def test_without_a_reference(self):
    proposal, data = propose(reference_runs(), [])
    self.assertEqual([item.rule['metric'] for item in proposal.rules], ['psnr'])
    self.assertIn("There's no reference to compare", gate_init.verdict_lines(proposal, data)[0])

  def test_runs_without_metrics(self):
    proposal, _ = propose([run(1, 'a.jpg')], [run(2, 'a.jpg')])
    self.assertEqual(proposal.rules, [])
    self.assertEqual(yaml.safe_load(gate_init.as_yaml(proposal))['gate'], {'reference': 'main', 'rules': [], 'max_failed_runs': 0})

  def test_failed_runs_are_allowed_when_the_reference_has_them(self):
    ref = [*reference_runs(), run(99, 'broken.jpg', failed=True)]
    proposal, _ = propose(changed(reference_runs()) + [run(98, 'broken.jpg', failed=True)], ref)
    self.assertEqual((proposal.max_failed_runs, proposal.verdict), (1, 'pass'))
    self.assertIn('max_failed_runs: 1  # 1 fails now: lower it once it works', gate_init.as_yaml(proposal))

  def test_owners_choose_the_metrics(self):
    new = [run(i, f'{i}.jpg', psnr=30., latency_mean=3.) for i in range(3)]
    proposal, _ = propose(new, new, settings={'metrics': {'key': ['latency_mean']}})
    self.assertEqual([item.rule['metric'] for item in proposal.rules], ['latency_mean'])
    self.assertIn('Without a rule: psnr', gate_init.as_yaml(proposal))

  def test_names_cant_write_yaml(self):
    """Anyone who sends results chooses the names"""
    for name in ('a: b\n  max_failed_runs: 99', 'x"}\nproject: {name: evil', '- [', '*', 'yes', '12', '1e3', 'été', 'a\u2028b', "it's #1", '\x1b[31mred', '', ' x '):
      new = runs_with(name, [1., 2, 3])
      data = comparison(new, new)
      data['metrics'][name]['label'] = f'{name}\ngate: 1'
      proposal = gate_init.propose(data, 'default', ['default'], 'main', {}, {}, {}, {}, [])
      text = gate_init.as_yaml(proposal)
      config = yaml.safe_load(text)
      self.assertEqual(list(config), ['gate'], text)
      self.assertEqual(config['gate']['max_failed_runs'], 0)
      self.assertEqual({rule['metric'] for rule in config['gate']['rules']}, {name} if name else set())
      self.assertNotIn('\x1b', text)

  def test_the_section_can_be_added_to_a_file_without_a_final_newline(self):
    text = gate_init.as_yaml(propose(reference_runs(), reference_runs())[0])
    for before in ('project: {name: a}', 'project: {name: a}\n', 'project:\n  name: a # a comment'):
      self.assertEqual(sorted(yaml.safe_load(before + text)), ['gate', 'project'])


def explained(gate, data=None, local=None, **known):
  known = gate_explain.Known(local_metrics=local or {}, data=data, label='default' if data else None, **known)
  config = {'gate': gate} if gate is not None else {}
  result = gate_explain.explain(config, 'main', ['default'], known, {})
  json.dumps(json_safe(result), allow_nan=False)
  return result, [f"{p['level']}: {p['message']} {p['fix']}".strip() for p in [*result['problems'], *(p for rule in result['rules'] for p in rule['problems'])]]


class TestExplain(unittest.TestCase):
  def setUp(self):
    self.data = comparison(changed(reference_runs()), reference_runs())

  def test_every_error_at_once_and_what_was_meant(self):
    result, problems = explained({'max_failed': 0, 'rules': [{'metric': 'psnr', 'max_regresion': '1%'}, {'metric': 'psnr', 'max_regression': '1%', 'reference_branch': 'x'}, {'metric': 'psnr', 'min': 3}]})
    self.assertEqual(problems[:2], ['error: gate: unknown keys max_failed. Did you mean max_failed_runs?', 'error: unknown keys max_regresion. Did you mean max_regression?'])
    self.assertEqual((result['errors'], len(result['rules'])), (3, 3))
    self.assertEqual(result['rules'][2]['sentences'], ['Fails when the median of psnr is under 3.'])
    text = gate_explain.render_explained(result)
    self.assertIn("1. Can't be read: {metric: psnr, max_regresion: 1%}\n   error: unknown keys", text)
    self.assertIn('3 errors.', text)

  def test_offline_is_an_error_only_when_its_certain(self):
    result, problems = explained({'rules': [{'metric': 'pnsr', 'max_regression': '1%'}, {'metric': 'other', 'min': 1}]}, local={'psnr': {'smaller_is_better': False}})
    self.assertEqual(result['errors'], 0)
    self.assertEqual(problems[0], "warning: pnsr isn't in your metrics file. Did you mean psnr?")
    self.assertIn('Checked without results', gate_explain.render_explained(result))

  def test_with_results(self):
    _, problems = explained({'rules': [
      {'metric': 'pnsr', 'max_regression': '1%'}, {'metric': 'foo_*', 'min': 1}, {'metric': 'psnr', 'max_regression': '1 ms'}, {'metric': 'psnr', 'min': 1, 'configuration': 'hrad'}]}, self.data)
    self.assertEqual(problems[0], 'error: No run returns pnsr: the gate fails. Did you mean psnr?')
    self.assertIn('error: No metric matches foo_*', problems[1])
    self.assertIn('its unit is dB', problems[2])
    self.assertEqual(problems[3], 'warning: None of these runs has the configuration hrad. Did you mean hard?')

  def test_limits_under_what_the_metric_usually_moves_by(self):
    usual = {'psnr': {'relative': 0.05, 'absolute': 2}}
    _, problems = explained({'rules': [{'metric': 'psnr', 'max_regression': '1%'}, {'metric': 'psnr', 'max_regression': '10%'}, {'metric': 'psnr', 'max_change': '1 dB'}]}, self.data, usual=usual)
    self.assertEqual([p.split(':')[1] for p in problems], [' Its mean usually moves by 5% between commits of the reference', ' Its mean usually moves by 2 dB between commits of the reference'])

  def test_the_median_of_zeros_and_ones(self):
    values = runs_with('unsafe', [0, 1, 0, 0])
    _, problems = explained({'rules': [{'metric': 'unsafe', 'max_regression': '1%'}]}, comparison(values, values))
    self.assertIn('unsafe is 0 or 1', problems[0])
    # 0 everywhere can be anything, e.g. a percentage
    zeros = runs_with('dropped', [0, 0, 0, 0])
    self.assertEqual(explained({'rules': [{'metric': 'dropped', 'max': 0}]}, comparison(zeros, zeros), local={'dropped': {'smaller_is_better': True}})[1], [])

  def test_batches(self):
    known = {'batches': {'nightly': ['perf', 'ci'], 'perf': None, 'ci': None}}
    _, problems = explained({'expect_batches': ['pref', 'ci'], 'rules': [{'metric': 'psnr', 'min': 1, 'batch': 'nightly'}]}, **known)
    self.assertEqual(problems[0], 'error: No batch is named pref in your batches files: the gate waits for its runs forever. Did you mean perf?')
    self.assertIn('error: nightly is an alias', problems[1])

  def test_the_projects_rules(self):
    self.data['project_gate'] = {'rules': [{'metric': 'psnr', 'min': 10}], 'max_failed_runs': 0, 'on_looser_rules': 'fail'}
    # a pattern's metric without a direction, or with another unit, is only a check that can't be decided
    undirected = comparison([{**r, 'metrics': {'psnugget': 1.}} for r in changed(reference_runs())], [{**r, 'metrics': {'psnugget': 1.}} for r in reference_runs()])
    for limit, said in (('1%', 'Nothing says which way is better for psnugget'), ('1 dB', 'it has no unit')):
      for metric, count in (('psn*', 'warnings'), ('psnugget', 'errors')):
        result, problems = explained({'rules': [{'metric': metric, 'max_regression': limit}]}, undirected)
        self.assertTrue(any(said in p for p in problems), problems)
        self.assertGreater(result[count], 0)
        self.assertEqual(result['errors'] > 0, count == 'errors', problems)
    result, problems = explained({'rules': [{'metric': 'psnr', 'max_regression': '1%'}]}, self.data)
    self.assertEqual(problems, [])
    text = gate_explain.render_explained(result)
    self.assertIn("no commit can change them\n1. Fails when the median of psnr is under 10", text)
    self.assertIn('- Fails when a commit loosens', text)

  def test_no_gate_and_no_rules(self):
    self.assertIn('`qa gate --init` writes one', explained(None)[1][0])
    self.assertIn('No rule on metrics', explained({})[1][0])
    # not a list, not a mapping...
    for gate in ('psnr', {'rules': 'psnr'}, {'rules': [3, None]}, []):
      self.assertGreater(explained(gate)[0]['errors'] + explained(gate)[0]['warnings'], 0, gate)


def commit(index, **batch):
  return {'id': f'{index:08x}{0:032x}', 'message': f'commit {index}\n\nbody', 'authored_datetime': '2026-12-01T10:00:00', 'batches': {'default': {'valid_outputs': 6, 'failed_outputs': 0, 'pending_outputs': 0, **batch}}}


class TestBacktest(unittest.TestCase):
  def backtest(self, factors, gate, answers=None, local=None):
    """Each commit's psnr is so many times the one before's, the newest first"""
    ref = reference_runs()
    commits = [commit(i) for i in range(len(factors) + 1)]
    self.asked = []
    def compare(sha, reference):
      index = int(sha[:8], 16)
      self.asked.append((index, int(reference[:8], 16)))
      if index in (answers or {}):
        answer = answers[index]
        return answer if isinstance(answer, tuple) else (comparison(changed(ref, factors[index]), ref, **answer), None)
      return comparison(changed(ref, factors[index]), ref), None
    config = parse_config({'gate': gate})
    results, notes = gate_backtest.backtest(config, gate_backtest.pairs(commits, len(factors), 'default'), 'default', compare, local or {})
    described = gate_backtest.describe(results, notes, 'main', 'default', config, lambda commit, reference: 'https://url')
    json.dumps(json_safe(described), allow_nan=False)
    return described, gate_backtest.render_backtest(described)

  def test_each_commit_and_each_rule(self):
    described, text = self.backtest([1., .9, 1.02, .995, 1., 1.], {'rules': [{'metric': 'psnr', 'max_regression': '1%'}]})
    self.assertEqual([c['verdict'] for c in described['commits']], ['pass', 'fail', 'pass', 'pass', 'pass', 'pass'])
    # one request each, against the one before
    self.assertEqual(sorted(self.asked), [(i, i + 1) for i in range(6)])
    psnr, failed_runs = described['rules']
    self.assertEqual((psnr['checked'], psnr['failed'], psnr['worst']['text'], failed_runs['failed']), (6, 1, '10.0% worse', 0))
    self.assertAlmostEqual(psnr['usual']['value'], 0.0025)
    self.assertIn('of 6 commits: 5 pass, 1 fail.', text)
    self.assertIn('00000001  2026-12-01  commit 1', text)

  def test_limits_that_often_fail(self):
    described, _ = self.backtest([.97, .97, .96, 1., 1.], {'rules': [{'metric': 'psnr', 'max_regression': '1%'}]})
    self.assertEqual(described['rules'][0]['advice'], 'failed 3 of 5. If those changes were fine, with 3% it would have failed 1')

  def test_limits_that_could_be_lower(self):
    factors = [1., .998, 1.002, .999, 1., 1.001]
    described, text = self.backtest(factors, {'rules': [{'metric': 'psnr', 'max_regression': '10%'}]})
    self.assertEqual(described['rules'][0]['could_be'], '1%')
    self.assertIn('lower ones would catch more. psnr, median (1% instead of 10%)', text)
    # what --init would write isn't called too loose
    described, text = self.backtest(factors, {'rules': [{'metric': 'psnr', 'max_regression': '1%', 'per_test_max_regression': '5%'}]})
    self.assertNotIn('would catch more', text)

  def test_no_commit_is_the_worst_when_all_are_equal(self):
    described, text = self.backtest([1., 1., 1.], {'rules': [{'metric': 'psnr', 'per_test_min': 1}, {'metric': 'psnr', 'max_regression': '1%'}]})
    self.assertEqual([rule['worst']['commit'] for rule in described['rules']], [None] * 3)
    self.assertNotIn('(0000000', text)

  def test_commits_that_cant_be_compared(self):
    described, text = self.backtest([1., 1., .5], {'rules': [{'metric': 'psnr', 'max_regression': '1%'}]}, {0: (None, 'QA-Board answered 500'), 1: {'status': 'running', 'messages': ['Some runs are still running']}})
    self.assertEqual([c['verdict'] for c in described['commits']], ['error', 'undecidable', 'fail'])
    self.assertEqual(described['rules'][0]['checked'], 1)
    self.assertIn("not compared  QA-Board answered 500", text)

  def test_metrics_added_since(self):
    ref = reference_runs()
    with_new = [{**r, 'metrics': {**r['metrics'], 'unsafe': 0}} for r in ref]
    full = comparison(changed(with_new), ref)
    described, text = self.backtest([1., 1.], {'rules': [{'metric': 'unsafe', 'per_test_max': 0}]}, {0: (full, None)})
    self.assertEqual([c['verdict'] for c in described['commits']], ['pass', 'pass'])
    self.assertIn("unsafe: not checked on 1 of these commits, that didn't return it.", text)

  def test_the_projects_rules_are_checked_too(self):
    project = {'project_gate': {'rules': [{'metric': 'psnr', 'min': 100}], 'on_looser_rules': 'fail'}}
    described, _ = self.backtest([1., 1.], {'rules': [{'metric': 'psnr', 'max_regression': '1%'}]}, {0: project, 1: project})
    self.assertTrue(described['project_rules'])
    self.assertEqual([c['verdict'] for c in described['commits']], ['fail', 'fail'])
    self.assertEqual(described['rules'][1]['source'], 'project')

  def test_rules_with_their_own_reference_are_left_out(self):
    described, text = self.backtest([1.], {'rules': [{'metric': 'psnr', 'max_regression': '1%', 'reference': 'v1'}]})
    self.assertEqual([rule['kind'] for rule in described['rules']], ['max_failed_runs'])
    self.assertIn('Left out: the rules compared with v1.', text)

  def test_commits_whose_runs_all_failed_arent_references(self):
    commits = [commit(0), commit(1, valid_outputs=0, failed_outputs=6), commit(2)]
    self.assertEqual([(c['id'][7], reference[7]) for c, reference in gate_backtest.pairs(commits, 5, 'default')], [('0', '2'), ('1', '2')])


class TestJUnit(unittest.TestCase):
  def report(self, result):
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / 'reports' / 'gate.xml'
      self.assertIsNone(gate_junit.write_junit(path, gate_junit.junit_report(result, 'http://localhost:5151')))
      return ET.parse(path).getroot(), {case['name']: case['status'] for case in read_junit(path)}

  def test_a_test_per_check(self):
    ref = reference_runs()
    result = check_gate(changed(ref, .9), ref, [
      {'metric': 'psnr', 'max_regression': '1%'}, {'metric': 'psnr', 'max_regression': '20%'}, {'metric': 'psnr', 'per_test_max_regression': '5%', 'on_fail': 'warn'},
      {'metric': 'psnr', 'min': 1}, {'metric': 'psnr', 'max_change': '1%', 'batch': 'perf'}])
    root, cases = self.report(result)
    self.assertEqual(cases, {'psnr, median, 1% worse': 'failed', 'psnr, median, 20% worse': 'passed', 'psnr, each test': 'passed', 'psnr, median, at least 1 dB': 'passed',
                             'psnr, median [perf]': 'skipped', 'failed runs': 'passed'})
    self.assertEqual({key: root.get(key) for key in ('tests', 'failures', 'errors')}, {'tests': '6', 'failures': '1', 'errors': '0'})
    failure = root.find('.//failure')
    self.assertIn('psnr, median: 10.0% worse', failure.text)
    self.assertIn(f'/kitefin/camera-isp/commit/{SHA}?batch=default&filter=id%3A', failure.text)
    self.assertIn('Metrics diff: http', failure.text)
    self.assertIn('Warning: psnr, each test', root.find('.//system-out').text)

  def test_names_are_the_same_from_a_commit_to_the_next(self):
    ref = reference_runs()
    rules = [{'metric': 'psnr', 'per_test_max_regression': '5%'}, {'metric': 'psnr', 'min': 1}]
    self.assertEqual(list(self.report(check_gate(changed(ref), ref, rules))[1]), sorted(self.report(check_gate(changed(ref, .5), ref, rules))[1], key=lambda name: 'each' not in name and 1))

  def test_failed_and_diverged_runs_can_be_opened(self):
    ref = reference_runs()
    new = [{**r, 'is_failed': i == 0, 'data': {**r['data'], **({'not_finite': {'psnr': 12}} if i == 1 else {})}} for i, r in enumerate(changed(ref))]
    root, _ = self.report(check_gate(new, ref, [{'metric': 'psnr', 'min': 1}]))
    diverged, failed = [failure.text for failure in root.iter('failure')]
    self.assertIn('psnr ended NaN or infinite in 1 run: street.jpg (linux, hard)\nstreet.jpg (linux, hard): http', diverged)
    self.assertIn('failed: street.jpg (linux, easy)\nstreet.jpg (linux, easy): http', failed)

  def test_without_results(self):
    _, cases = self.report(check_gate([], [], [{'metric': 'psnr', 'min': 1}]))
    self.assertIn('skipped', cases.values())
    self.assertNotIn('passed', [status for name, status in cases.items() if 'psnr' in name])

  def test_text_from_runs_is_inert(self):
    ref = [run(1, 'a\x00]]><failure/>\x1b.jpg', psnr=40.)]
    root, _ = self.report(check_gate(changed(ref, .5), ref, [{'metric': 'psnr', 'per_test_max_regression': '1%'}]))
    self.assertEqual(len(list(root.iter('failure'))), 1)


class TestSetupCommands(unittest.TestCase):
  qa_gate, _set_up = QA_GATE, SET_UP

  def setUp(self):
    self._set_up()
    ref = reference_runs()
    self.config = (self.dir / 'qaboard.yaml').read_text()
    self.server.responses = [(200, comparison(changed(ref), ref))]
    self.commits = [commit(i) for i in range(4)]
    self.server.routes = {
      '/project/settings': lambda query: (200, {}), '/project/metrics': lambda query: (200, {'branch': 'main', 'metrics': []}),
      '/commits/main': lambda query: (200, self.commits[int(query['offset']):]),
    }

  def without_gate(self):
    # no newline at the end
    (self.dir / 'qaboard.yaml').write_text(self.config[:self.config.index('gate:')].rstrip('\n'))

  def test_init_can_be_appended(self):
    self.without_gate()
    process = self.qa_gate('--init')
    self.assertEqual(process.returncode, 0, process.stderr)
    with (self.dir / 'qaboard.yaml').open('a') as f:
      f.write(process.stdout)
    self.assertEqual(yaml.safe_load((self.dir / 'qaboard.yaml').read_text())['gate']['rules'][0], {'metric': 'psnr', 'max_regression': '1%', 'per_test_max_regression': '5%'})
    self.assertIn('These results pass it', process.stderr)
    self.assertEqual(self.qa_gate().returncode, 0)
    # once
    process = self.qa_gate('--init')
    self.assertEqual((process.returncode, process.stdout), (1, ''))
    self.assertIn('already has a `gate:` section', process.stderr)

  def test_init_without_results(self):
    self.without_gate()
    self.server.responses, self.commits = [(404, {'error': 'No results'})], []
    self.server.routes['/commits'] = lambda query: (200, [])
    process = self.qa_gate('--init')
    self.assertEqual((process.returncode, process.stdout), (2, ''))
    self.assertIn('There are no results to write rules from', process.stderr)

  def test_explain_offline(self):
    process = self.qa_gate('--explain', QABOARD_URL='http://127.0.0.1:9')
    self.assertEqual(process.returncode, 0, process.stderr)
    self.assertIn('1. Fails when the median of psnr is more than 1% worse (lower) than in the reference.', process.stdout)
    self.assertIn('could not reach QA-Board', process.stderr)
    (self.dir / 'qaboard.yaml').write_text(self.config.replace('max_regression: 1%', 'max_regresion: 1%'))
    process = self.qa_gate('--explain', '--json', QABOARD_URL='http://127.0.0.1:9')
    self.assertEqual((process.returncode, json.loads(process.stdout)['errors']), (1, 1))

  def test_explain_says_what_is_checked_even_with_errors(self):
    (self.dir / 'qaboard.yaml').write_text(self.config[:self.config.index('gate:')] + 'gate: {reference: v1, labels: [ci, weekly], max_failed: 0}')
    process = self.qa_gate('--explain', QABOARD_URL='http://127.0.0.1:9')
    self.assertEqual(process.returncode, 1, process.stderr)
    self.assertIn("Checks the CI's results and the results labelled weekly, against v1's.", process.stdout)

  def test_backtest(self):
    process = self.qa_gate('--backtest', '2')
    self.assertEqual(process.returncode, 0, process.stderr)
    self.assertIn('of 2 commits: 2 pass.', process.stdout)
    compared = [(path, query['reference']) for path, query in self.server.requests if path.endswith('/compare')]
    self.assertEqual(sorted(compared), [(f"/api/v1/commit/{self.commits[i]['id']}/compare", self.commits[i + 1]['id']) for i in range(2)])
    result = json.loads(self.qa_gate('--backtest', '2', '--json').stdout)
    self.assertEqual((len(result['commits']), result['counts']['pass']), (2, 2))
    self.commits = self.commits[:1]
    process = self.qa_gate('--backtest', '2')
    self.assertEqual(process.returncode, 2)
    self.assertIn('main has only one commit with results labelled default', process.stderr)

  def test_options_that_dont_go_together(self):
    for args, message in ((['--init', '--explain'], '--init and --explain are different commands'), (['--init', '--wait'], "--init doesn't go with --wait"),
                          (['--backtest', '3', '--commit', SHA], "--backtest doesn't go with --commit"), (['--explain', '--format', 'markdown'], 'no Markdown'),
                          (['--init', '--json'], "--init doesn't go with --json")):
      process = self.qa_gate(*args)
      self.assertEqual((process.returncode, process.stdout), (2, ''), args)
      self.assertIn(message, process.stderr)
    # set for all the CI's commands
    self.assertEqual(self.qa_gate('--explain', QA_GATE_WAIT='1').returncode, 0)

  def test_allow_undecidable(self):
    self.server.responses = [(404, {'error': 'No results'})]
    self.assertEqual(self.qa_gate().returncode, 2)
    process = self.qa_gate('--allow-undecidable', '--json', '--junit', 'reports/gate.xml')
    result = json.loads(process.stdout)
    self.assertEqual((process.returncode, result['verdict'], result['exit_code']), (0, 'undecidable', 0))
    self.assertEqual([case['status'] for case in read_junit(self.dir / 'reports' / 'gate.xml')], ['skipped'])
    # only what can't be decided
    (self.dir / 'qaboard.yaml').write_text(self.config.replace('1%', '1 lightyear'))
    self.server.responses = [(200, comparison(changed(reference_runs()), reference_runs()))]
    process = self.qa_gate('--allow-undecidable', '--junit', 'gate.xml')
    self.assertEqual(process.returncode, 1)
    self.assertEqual([case['status'] for case in read_junit(self.dir / 'gate.xml')], ['failed'])


