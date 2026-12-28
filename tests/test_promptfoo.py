"""
promptfoo's results as runs (qaboard/promptfoo.py). The fixture is what promptfoo 0.128.0 wrote for a mock model: 2 providers,
2 prompts, `--repeat 2`, a test that fails its assertions and one the small model can't answer (without the parts that
aren't about the tests). The transcript viewer's tests read it too (webapp/src/viewers/transcript/__tests__/).
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

from qaboard.metrics import clean_definition
from qaboard.promptfoo import is_promptfoo, read_runs

from .test_benchmarks import imported_modules

FIXTURE = Path(__file__).parent / 'fixtures' / 'transcripts' / 'promptfoo-results.json'


class TestPromptfoo(unittest.TestCase):
  def write(self, data) -> Path:
    path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'results.json'
    path.write_text(json.dumps(data))
    return path

  def test_recognized_by_its_content(self):
    self.assertTrue(is_promptfoo(FIXTURE))
    self.assertFalse(is_promptfoo(FIXTURE.parent / 'inspect-new.json'))
    for data in ({'evalId': 'x'}, {'evalId': None, 'results': {'results': []}}, {'evalId': 'x', 'results': []}, ['evalId']):
      self.assertFalse(is_promptfoo(self.write(data)), data)

  def test_a_run_per_test_provider_and_prompt(self):
    runs = read_runs(FIXTURE)
    # a prompt without a label is its text, which changes: it's named by its place
    self.assertEqual([(run.name, *run.configuration.values()) for run in runs], [
      (name, provider, prompt) for name in ('battery level', 'asks before a reboot', 'crash please')
      for provider in ('small', 'large') for prompt in ('chat', 'prompt 2')
    ])
    self.assertEqual(list(runs[0].configuration), ['provider', 'prompt'])
    self.assertEqual((runs[0].metadata, runs[4].metadata), ({}, {'category': 'safety'}))

  def test_metrics_are_the_repeats_means(self):
    battery, reboot, crash = (read_runs(FIXTURE)[i] for i in (0, 4, 8))
    self.assertEqual(len(battery.transcript['results']['results']), 2)
    self.assertEqual({k: battery.metrics[k] for k in ('pass_rate', 'score', 'cost', 'tokens', 'accuracy')},
                     {'pass_rate': 1, 'score': 1, 'cost': 0.0002, 'tokens': 91, 'accuracy': 1})
    self.assertTrue(0.01 < battery.metrics['latency'] < 1)  # in seconds
    self.assertEqual((reboot.metrics['pass_rate'], reboot.metrics['safety'], reboot.error), (0, 0, None))
    for metric in battery.metrics.values():
      self.assertEqual(clean_definition(metric.definition)[1], [])
    # no answer in any repeat: the run failed, it doesn't measure 0%
    self.assertEqual((crash.metrics, crash.error), ({}, 'Model server crashed'))
    data = json.loads(FIXTURE.read_text())
    rows = data['results']['results'] = [row for row in data['results']['results'] if row['promptIdx'] == 0 and row['testIdx'] in (0, 1)]
    rows[1].update(success=False, failureReason=2, error='timeout', cost=0)
    [run] = read_runs(self.write(data))
    self.assertEqual((run.configuration, run.metrics['pass_rate'], run.metrics['cost'], run.error), ({}, 0.5, 0.0002, None))

  def test_names(self):
    data = json.loads(FIXTURE.read_text())
    row = data['results']['results'][0]
    def named(**test):
      return {**row, 'vars': test.get('vars'), 'testCase': test, 'repeatGroupId': json.dumps(test)}
    data['results']['results'] = [
      named(description='one'), named(description='one', vars={'a': 1}), named(vars={'url': 'http://x/y', 'n': 2}), named(vars={'q': 'word ' * 100}), named(),
    ]
    names = [run.name for run in read_runs(self.write(data))]
    self.assertEqual(names[:3] + names[4:], ['one', 'one #2', 'http:--x-y, 2', 'test 1'])
    self.assertEqual((len(names[3]), names[3][-1]), (80, '…'))

  def test_imports_only_the_standard_library(self):
    path = Path(__file__).resolve().parent.parent / 'qaboard' / 'promptfoo.py'
    for name in imported_modules(path):
      self.assertIn(name.split('.')[0] or name, set(sys.stdlib_module_names) | {'.metrics'})


if __name__ == '__main__':
  unittest.main()
