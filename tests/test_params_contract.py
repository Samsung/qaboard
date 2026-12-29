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

from qaboard.params_contract import (
  TunedParameters, check_answer, check_blocks, check_description, describe, group_by_configuration, has_params_hook, parse_changes, read_description,
)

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

  def test_fields_sent_as_null_are_fields_the_project_does_not_provide(self):
    # Projects that write the same keys in each entry send null for what they have none of.
    params, warnings = check_answer({"version": 1, "params": [
      {"key": "a", "type": "Real", "value": 1, "min": None, "max": None, "categories": None, "shape": None,
       "description": None, "default": None, "path": None, "source": None, "structural": None,
       "readonly": None},
    ]})
    self.assertEqual(params, [{"key": "a", "type": "Real", "value": 1}])
    self.assertEqual(warnings, [])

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


  def test_numbers_json_does_not_know(self):
    params, warnings = check_answer({"version": 1, "params": [{"key": "a", "type": "Real", "value": float("nan")}, {"key": "b", "type": "Real", "value": 1}]})
    self.assertEqual([p["key"] for p in params], ["b"])
    self.assertIn("can't be sent as JSON", warnings[0])


class TestCheckBlocks(unittest.TestCase):
  def test_streams_are_names_or_objects(self):
    blocks, warnings = check_blocks([
      {"path": ["sensor"], "outputs": ["raw"]},
      {"path": ["FE", "denoise"], "inputs": ["raw"], "outputs": [{"name": "main", "type": "RAW10", "file": "streams/main.png", "more": 1}], "enabled": False},
      {"path": ["stats"], "inputs": None, "outputs": [], "bypass": "stats.bypass"},
      {"path": ["last"], "bypass": True},
    ])
    self.assertEqual(warnings, [])
    self.assertEqual(blocks, [
      {"path": ["sensor"], "outputs": [{"name": "raw"}]},
      {"path": ["FE", "denoise"], "inputs": [{"name": "raw"}], "outputs": [{"name": "main", "type": "RAW10", "file": "streams/main.png"}], "enabled": False},
      {"path": ["stats"], "outputs": [], "bypass": "stats.bypass"},
      {"path": ["last"]},
    ])
    # checked again by the server: nothing changes
    self.assertEqual(check_blocks(blocks), (blocks, []))

  def test_leaves_out_what_does_not_follow_the_contract(self):
    blocks, warnings = check_blocks([{"path": "sensor"}, "denoise", {"path": []}, {"path": ["a"], "inputs": "raw"}, {"path": ["a"]}])
    self.assertEqual(blocks, [{"path": ["a"]}])
    self.assertEqual(len(warnings), 5)
    self.assertEqual(check_blocks(None), ([], []))
    self.assertEqual((check_blocks({"a": 1})[0], len(check_blocks({"a": 1})[1])), ([], 1))

  def test_go_with_their_configuration(self):
    def hook(ctx):
      return {"version": 1, "params": [{"key": "run.hw", "type": "Bool", "value": True, "flag": True, "label": "Run HW"}], "blocks": [{"path": ["a"]}]}
    described = describe([context(["base"])], hook)
    self.assertEqual(described["configurations"][0]["blocks"], [{"path": ["a"]}])
    self.assertEqual(described["configurations"][0]["params"][0]["label"], "Run HW")
    self.assertEqual(check_description(described), described)


class TestHasParamsHook(unittest.TestCase):
  def test_defined_or_imported_at_the_top_level(self):
    for source in ("def params(context): pass", "async def params(context): pass", "from .blocks import run, params", "from blocks import (\n  run,\n  describe as params,\n)",
                   "params = describe", "try:\n  from blocks import params\nexcept ImportError:\n  pass",
                   # not this Python's syntax
                   "print 'hello'\ndef params(context):\n  pass\n"):
      self.assertTrue(has_params_hook(source), source)
    for source in (None, "", "def run(context):\n  params = context.params\n", "# def params(context):\n", "class A:\n  def params(self): pass", "from blocks import params as p", "print 'hello'"):
      self.assertFalse(has_params_hook(source), source)


class TestReadDescription(unittest.TestCase):
  """What the server and agents accept from the project's environment"""
  answer = {"version": 1, "available": True, "warnings": [], "configurations": [{"configs": ["base"], "tests": 2, "params": [{"key": "a", "type": "Real", "value": 1}]}]}

  def test_checked_again(self):
    self.assertEqual(read_description(0, json.dumps(self.answer), "a warning"), self.answer)
    configuration = {"configs": "base", "tests": -1, "params": [{"key": "a", "type": "Real", "value": 1, "min": "low"}, {"key": "b"}], "html": "<b>"}
    checked = check_description({**self.answer, "configurations": [configuration], "more": 1})
    self.assertEqual(checked["configurations"], [{"configs": [], "tests": 0, "params": [{"key": "a", "type": "Real", "value": 1}]}])
    self.assertEqual(len(checked["warnings"]), 2)
    for answer in (None, [], {}, {"configurations": "x"}, {**self.answer, "configurations": [1]}):
      with self.assertRaises(ValueError):
        check_description(answer)

  def test_why_it_failed(self):
    for args, expected in (((1, "", "Traceback\nError: No batch named ci\n"), "No batch named ci"), ((0, "street.txt", ""), "too old"), ((3, "", ""), "exit code 3")):
      with self.assertRaisesRegex(ValueError, expected):
        read_description(*args)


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

  def test_values_of_a_combination_do_not_reach_the_next_ones(self):
    # `qa batch` puts each combination in its tests' contexts
    test = context(["base"], {"kept": 1})
    seen = []
    tuned = TunedParameters([test], lambda c: seen.append(dict(c.extra_parameters)) or self.hook(c))
    for version in ("2.0", "1.0"):
      test.extra_parameters = {"kept": 1, "A.__Version__": version, "A.gain": 9}
      tuned.kept(test, {"A.__Version__": version, "A.gain": 9})
    self.assertEqual(seen, [{"kept": 1}, {"kept": 1, "A.__Version__": "2.0"}, {"kept": 1, "A.__Version__": "1.0"}])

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
    # a site package's defaults (e.g. runners.default: lsf) must not decide where this test's runs go
    env['QABOARD_IGNORE_SITE'] = '1'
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
    # what the simulation of a run shows: the blocks in order, each reading what one before it writes
    self.assertEqual([b["path"] for b in base["blocks"]], [["sensor"], ["denoise"], ["sharpen"], ["color"]])
    written = set()
    for block in base["blocks"]:
      self.assertLessEqual({s["name"] for s in block["inputs"]}, written)
      written |= {s["name"] for s in block["outputs"]}
    self.assertEqual([p["label"] for p in base["params"] if p.get("flag")], ["Run HW", "Run HAL"])
    self.assertEqual([p["key"] for p in base["params"] if p.get("stop")], ["run.stop_after"])
    self.assertEqual([b.get("bypass") for b in base["blocks"]], [None, "denoise.bypass", "sharpen.bypass", "color.bypass"])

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
