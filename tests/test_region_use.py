"""Runs about a region of their input whose code never reads which: qaboard/region_use.py"""
import json
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from qaboard import region_use
from qaboard.entrypoint import entrypoint_module_path
from qaboard.run import RunContext
from tests.environment import outside_ci

REGION = {'type': 'bbox', 'x': 1, 'y': 2, 'w': 3, 'h': 4}

# run()'s body => whether we know that it never got the region
NOT_READ = {
  'nothing': 'return {}',
  'other attributes': 'str(context.input_path); context.output_dir; context.dryrun; context.forwarded_args; context.platform; context.input',
  'all the settings: the region is not one': 'print(context.params, context.configs); flags = {**context.params}',
  'parameters by name': '"gain" in context.extra_parameters, context.extra_parameters.get("strength")',
  'settings by name': 'a = context.params["gain"], context.params.get("strength", 1), "raw" in context.configs, "x" not in context.params',
  'settings by name, from a variable': 'params = context.params\n  gain = params["gain"] if "gain" in params else params.get("strength")',
  'all those of its input': '[a["labels"] for a in context.annotations or []]',
  'in a function it calls': 'return settings(context)\n\ndef settings(c):\n  return c.params["gain"]',
}
UNSURE = {
  'read': 'context.annotation',
  'read by the name of the attribute': 'getattr(context, "annotation")',
  'read by name': 'context.extra_parameters["input_region"]',
  'read by name, or not': 'context.extra_parameters.get("input_region")',
  'for some inputs': 'if context.input_path.name == "b.png": context.annotation',
  'the words, for another process': 'command = "tool --box {input_region}"',
  'passed on': 'command(context.extra_parameters)\n\ndef command(params): pass',
  'merged': 'flags = {**context.extra_parameters}',
  'filtered': 'flags = {k: v for k, v in context.extra_parameters.items() if k == "gain"}',
  'written': 'import json; json.dumps(context.extra_parameters)',
  'by a name we do not know': 'name = "gain"; context.extra_parameters.get(name)',
  'a variable passed on': 'params = context.extra_parameters; params.get("gain"); print(params)',
  'a variable set twice': 'p = context.extra_parameters; p.get("gain"); p = {}',
  'the variables of the function': 'gain = context.extra_parameters.get("gain"); "{gain}".format(**locals())',
  'by the name of the attribute': 'getattr(context, "extra_parameters").get("gain")',
  'in a lambda': '(lambda: context.extra_parameters.get("gain"))()',
  'the whole context': 'context.obj',
  'all its attributes': 'vars(context)',
  'as a dict': 'import dataclasses; dataclasses.asdict(context)',
  'a copy': 'import copy; copy.deepcopy(context)',
  'for another process': 'import pickle; pickle.dumps(context)',
}


class TestWhatRunReads(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.tmp = Path(tmp.name)
    entrypoint_module_path.cache_clear()
    self.addCleanup(entrypoint_module_path.cache_clear)
    path = mock.patch.object(sys, 'path', [*sys.path])
    path.start()
    self.addCleanup(path.stop)
    # these tests have the words `input_region`: as if the project's code was all that is imported
    modules = mock.patch.dict(sys.modules)
    modules.start()
    self.addCleanup(modules.stop)
    here = Path(__file__).resolve().parent
    for name, module in list(sys.modules.items()):
      if here in Path(getattr(module, '__file__', None) or '/').resolve().parents:
        del sys.modules[name]

  def context(self, **extra_parameters):
    context = RunContext(type='default', input_path=self.tmp / 'a.png', database=self.tmp, platform='linux',
                         configurations=['raw', {'gain': 2}], extra_parameters=extra_parameters)
    context.click_context = mock.Mock(obj={'dryrun': False})  # ty: ignore[invalid-assignment]
    region_use.watch(context)
    return context

  def not_read(self, name, body):
    path = self.tmp / f"{abs(hash(name))}.py"
    path.write_text(f"def run(context):\n  {body}\n")
    module = entrypoint_module_path(path)
    context = self.context(input_region=REGION)
    if 'pickle' in body or 'deepcopy' in body:
      # what it holds can't be copied
      context.click_context = None
    module.run(context)
    return region_use.not_read(context, module)

  def test_not_read(self):
    for name, body in NOT_READ.items():
      with self.subTest(name):
        self.assertTrue(self.not_read(name, body))

  def test_no_false_alarm(self):
    for name, body in UNSURE.items():
      with self.subTest(name):
        self.assertFalse(self.not_read(name, body))

  def test_only_for_runs_about_a_region(self):
    for parameters in ({}, {'gain': 1}, {'input_region': 'left'}):
      context = self.context(**parameters)
      self.assertIs(type(context), RunContext)
      self.assertFalse(region_use.not_read(context))

  def test_regions_in_time(self):
    context = self.context(input_region={'type': 'interval', 'start': 12.4, 'end': 15.0})
    self.assertTrue(region_use.not_read(context))
    self.assertIn('region["start"]', region_use.how_to_read(context))
    self.assertIn('"xywh"', region_use.how_to_read(self.context(input_region=REGION)))
    self.assertEqual(context.annotation['region']['start'], 12.4)
    self.assertFalse(region_use.not_read(context))

  def test_the_code_gets_the_same_values(self):
    context = self.context(input_region=REGION)
    self.assertIsInstance(context, RunContext)
    self.assertEqual((context.annotation['region'], context.params, type(context.params)), (REGION, {'gain': 2}, dict))


class TestCommands(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.project = Path(tmp.name)
    (self.project / 'qaboard.yaml').write_text(
      'project: {name: group/crops, entrypoint: main.py}\ninputs: {database: {linux: ., windows: .}, batches: [batches.yaml]}\n')
    (self.project / 'batches.yaml').write_text('all:\n  inputs: [a.txt, b.txt]\n')
    for name in 'ab':
      (self.project / f'{name}.txt').write_text(name)

  def qa(self, body, *args):
    (self.project / 'main.py').write_text(f"def run(context):\n{textwrap.indent(body, '  ')}\n")
    env = outside_ci(prefixes=('QA', 'CI'))
    done = subprocess.run([sys.executable, '-m', 'qaboard', '--offline', '--tuning', json.dumps({'input_region': REGION}), *args],
                          cwd=self.project, env={**env, 'NO_COLOR': '1'}, capture_output=True, encoding='utf-8')
    self.assertEqual(done.returncode, 'raise' in body, done.stderr)
    return done.stderr

  def test_a_batch_says_it_once(self):
    said = self.qa('return {"loss": 1}', 'batch', 'all')
    self.assertEqual(said.count('run() never read'), 1, said)
    self.assertIn('2 of 2 runs are about a region of their input', said)
    self.assertIn('if context.annotation:', said)
    # and each run in its log
    logs = [log.read_text() for log in self.project.glob('output/**/log.txt')]
    self.assertEqual([log.count('run() never read') for log in logs], [1, 1])

  def test_runs_that_read_it_say_nothing(self):
    self.assertNotIn('region', self.qa('context.annotation\nreturn {}', 'batch', 'all').replace('"input_region"', ''))

  def test_a_run_says_it(self):
    self.assertIn('This run is about a region of its input', self.qa('return {}', 'run', '-i', 'a.txt'))
    # it stopped before it could read it
    self.assertNotIn('about a region', self.qa('raise ValueError()', 'run', '-i', 'a.txt'))


if __name__ == '__main__':
  unittest.main()
