"""
The parameters projects describe for the tuning form (qaboard/params_contract.py, `qa batch --params`), and the
example project that describes its own (examples/tuning-params).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from qaboard.params_contract import TunedParameters, check_answer, describe, group_by_configuration, parse_changes

EXAMPLE = Path(__file__).resolve().parent.parent / 'examples' / 'tuning-params'


def context(configurations, extra_parameters=None):
  return SimpleNamespace(configurations=configurations, extra_parameters=extra_parameters or {})


class TestCheckAnswer(unittest.TestCase):
  def test_keeps_what_follows_the_contract(self):
    answer = {"version": 1, "params": [
      {"key": "A.gain", "type": "Real", "value": 1.0, "min": 0, "max": 16, "description": "gain", "path": ["A"],
       "source": {"path": "configs/base.cfg"}},
      {"key": "A.Mat", "type": "Integer", "shape": [1, 3], "value": [[0, 0, 0]]},
      {"key": "A.__Version__", "type": "Categorical", "value": "1.1.0", "categories": ["1.0.0", "1.1.0"], "structural": True},
      {"key": "A.ro", "type": "Integer", "value": 4, "readonly": True, "default": 8},
    ]}
    params, warnings = check_answer(answer)
    self.assertEqual(warnings, [])
    self.assertEqual(params, answer["params"])

  def test_leaves_out_parameters_without_key_type_or_value(self):
    params, warnings = check_answer({"version": 1, "params": [
      {"type": "Real", "value": 1},
      {"key": "a", "type": "Float", "value": 1},
      {"key": "b", "type": "Real"},
      "c",
      {"key": "d", "type": "Bool", "value": True},
      {"key": "d", "type": "Bool", "value": False},
    ]})
    self.assertEqual(params, [{"key": "d", "type": "Bool", "value": True}])
    self.assertEqual(len(warnings), 5)
    self.assertIn('"type" must be one of', warnings[1])

  def test_drops_optional_fields_of_the_wrong_kind(self):
    params, warnings = check_answer({"version": 1, "params": [
      {"key": "a", "type": "Real", "value": 1, "min": "low", "max": float('inf'), "path": "A", "readonly": "yes"},
    ]})
    self.assertEqual(params, [{"key": "a", "type": "Real", "value": 1}])
    self.assertEqual(len(warnings), 4)

  def test_answers_that_are_not_the_contract(self):
    self.assertEqual(check_answer(None)[0], [])
    self.assertIn("must return a dict", check_answer(None)[1][0])
    params, warnings = check_answer({"version": 1})
    self.assertEqual(params, [])
    self.assertIn('under "params"', warnings[0])

  def test_later_versions_are_read_for_the_fields_we_know(self):
    params, warnings = check_answer({"version": 2, "params": [{"key": "a", "type": "String", "value": "x", "unit": "px"}]})
    self.assertEqual(params, [{"key": "a", "type": "String", "value": "x"}])
    self.assertIn("version 2", warnings[0])


class TestDescribe(unittest.TestCase):
  def test_groups_tests_by_configuration(self):
    contexts = [context(["base.cfg"]), context(["base.cfg", "night.cfg"]), context(["base.cfg"])]
    groups = group_by_configuration(contexts)
    self.assertEqual([(c.configurations, n) for c, n in groups], [(["base.cfg"], 2), (["base.cfg", "night.cfg"], 1)])

  def test_calls_the_hook_once_per_configuration_with_the_changes(self):
    calls = []
    def hook(ctx):
      calls.append((ctx.configurations, ctx.extra_parameters))
      return {"version": 1, "params": [{"key": "A.gain", "type": "Real", "value": len(ctx.configurations)}]}
    contexts = [context(["base.cfg"]), context(["base.cfg"]), context(["base.cfg", "night.cfg"])]
    described = describe(contexts, hook, {"A.__Version__": "1.2.0"})
    self.assertEqual(calls, [(["base.cfg"], {"A.__Version__": "1.2.0"}), (["base.cfg", "night.cfg"], {"A.__Version__": "1.2.0"})])
    self.assertEqual(described["configurations"], [
      {"configs": ["base.cfg"], "tests": 2, "params": [{"key": "A.gain", "type": "Real", "value": 1}]},
      {"configs": ["base.cfg", "night.cfg"], "tests": 1, "params": [{"key": "A.gain", "type": "Real", "value": 2}]},
    ])
    # the tests' own contexts are not changed
    self.assertEqual(contexts[0].extra_parameters, {})

  def test_a_hook_that_raises_is_an_error_of_its_configuration(self):
    def hook(ctx):
      if "night.cfg" in ctx.configurations:
        raise KeyError("night")
      return {"version": 1, "params": []}
    described = describe([context(["base.cfg"]), context(["night.cfg"])], hook)
    self.assertNotIn("error", described["configurations"][0])
    self.assertIn("KeyError", described["configurations"][1]["error"])

  def test_without_a_hook(self):
    self.assertEqual(describe([context(["a"])], None), {"version": 1, "available": False, "configurations": [], "warnings": []})

  def test_parse_changes(self):
    self.assertEqual(parse_changes(None), {})
    self.assertEqual(parse_changes('{"a": 1}'), {"a": 1})
    with self.assertRaises(ValueError):
      parse_changes('[1]')
    with self.assertRaises(ValueError):
      parse_changes('{')


class TestTunedParameters(unittest.TestCase):
  """Tuning parameters go only to the tests that have them"""
  def hook(self, context):
    if context.configurations == ["broken"]:
      raise ValueError("oops")
    version = context.extra_parameters.get("A.__Version__", "1.0")
    params = [{"key": "A.__Version__", "type": "Categorical", "value": version, "categories": ["1.0", "2.0"], "structural": True},
              {"key": "A.gain", "type": "Real", "value": 1}]
    if "night" in context.configurations or version == "2.0":
      params.append({"key": "A.sigma", "type": "Real", "value": 2})
    return {"version": 1, "params": params}

  def test_leaves_out_what_a_test_does_not_have(self):
    tuned = TunedParameters([context(["base"]), context(["base", "night"])], self.hook)
    self.assertEqual(tuned.kept(context(["base"]), {"A.gain": 2, "A.sigma": 3}), {"A.gain": 2})
    self.assertEqual(tuned.kept(context(["base", "night"]), {"A.gain": 2, "A.sigma": 3}), {"A.gain": 2, "A.sigma": 3})

  def test_parameters_described_nowhere_go_everywhere(self):
    tuned = TunedParameters([context(["base"]), context(["base", "night"])], self.hook)
    self.assertEqual(tuned.kept(context(["base"]), {"threshold": 2}), {"threshold": 2})

  def test_structural_values_can_add_parameters(self):
    tuned = TunedParameters([context(["base"]), context(["base", "night"])], self.hook)
    self.assertEqual(tuned.kept(context(["base"]), {"A.__Version__": "2.0", "A.sigma": 3}), {"A.__Version__": "2.0", "A.sigma": 3})

  def test_where_params_fails_tests_get_everything(self):
    tuned = TunedParameters([context(["broken"]), context(["base", "night"])], self.hook)
    self.assertEqual(tuned.kept(context(["broken"]), {"A.sigma": 3}), {"A.sigma": 3})


class TestExampleProject(unittest.TestCase):
  """`qa batch --params` in examples/tuning-params, in a copy (its runs stay out of the checkout)"""
  @classmethod
  def setUpClass(cls):
    cls.folder = Path(tempfile.mkdtemp(prefix='qa-params-'))
    shutil.copytree(EXAMPLE, cls.folder / 'tuning-params')
    cls.root = cls.folder / 'tuning-params'

  @classmethod
  def tearDownClass(cls):
    shutil.rmtree(cls.folder, ignore_errors=True)

  def qa(self, *args, as_json=True):
    env = {k: v for k, v in os.environ.items() if not k.startswith(('QA_', 'QABOARD_', 'CI'))}
    process = subprocess.run([sys.executable, '-c', 'from qaboard.qa import main; main()', '--offline', *args],
                             cwd=self.root, env=env, capture_output=True, encoding='utf-8', timeout=120)
    self.assertEqual(process.returncode, 0, process.stderr)
    return json.loads(process.stdout) if as_json else process

  def test_describes_each_configuration(self):
    described = self.qa('batch', 'night_tests', '--params')
    self.assertTrue(described["available"])
    self.assertEqual(described["warnings"], [])
    base, night = described["configurations"]
    self.assertEqual((base["configs"], base["tests"]), (["base.yaml"], 6))
    self.assertEqual((night["configs"], night["tests"]), (["base.yaml", "night.yaml"], 6))
    by_key = lambda c: {p["key"]: p for p in c["params"]}
    self.assertEqual(by_key(base)["denoise.strength"]["value"], 0.35)
    self.assertEqual(by_key(night)["denoise.strength"]["value"], 0.6)
    self.assertEqual(by_key(night)["denoise.strength"]["source"], {"path": "configs/night.yaml"})
    # the night configuration uses a version of the block with one more parameter
    self.assertNotIn("denoise.chroma_sigma", by_key(base))
    self.assertIn("denoise.chroma_sigma", by_key(night))
    self.assertTrue(by_key(base)["sensor.channels"]["readonly"])
    self.assertEqual(by_key(base)["color.matrix"]["shape"], [3, 3])

  def test_structural_changes_reach_the_hook(self):
    described = self.qa('batch', 'night_tests', '--params', '--params-changes', '{"denoise.__Version__": "1.2.0"}')
    base = described["configurations"][0]
    self.assertIn("denoise.chroma_sigma", {p["key"] for p in base["params"]})

  def test_tuning_a_parameter_only_some_tests_have(self):
    search = json.dumps({"parameter_search": {"denoise.chroma_sigma": [10, 30], "denoise.strength": [0.5]}})
    runs = self.qa('batch', 'night_tests', '--tuning-search', search, '--json', as_json=False)
    runs = json.loads(runs.stdout)["runs"]
    tuned = sorted(json.dumps([r["configurations"], r["extra_parameters"]], sort_keys=True) for r in runs)
    # the night tests run with each value, the others once, without it
    self.assertEqual(len(runs), 6 * 2 + 6)
    self.assertEqual(tuned.count(json.dumps([["base.yaml"], {"denoise.strength": 0.5}], sort_keys=True)), 6)
