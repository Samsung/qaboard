"""
The parameters projects describe for the tuning form (qaboard/params_contract.py, `qa batch --list-params`), and the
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
from unittest import mock

from qaboard.params_contract import (
  check_answer, check_blocks, check_description, describe, group_by_configuration, has_params_hook, likely_mistakes, read_description,
)

EXAMPLE = Path(__file__).resolve().parent.parent / 'examples' / 'tuning-params'


def context(configurations, extra_parameters=None):
  return SimpleNamespace(configurations=configurations, extra_parameters=extra_parameters or {}, job_options={}, input_metadata={})


class TestCheckAnswer(unittest.TestCase):
  def test_keeps_what_follows_the_contract(self):
    answer = {"version": 1, "params": [
      {"key": "A.gain", "type": "Real", "value": 1.0, "min": 0, "max": 16, "description": "gain", "group": ["A"], "unit": "dB", "step": 0.5,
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
      {"key": "a", "type": float, "value": 1},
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
      {"key": "a", "type": "Real", "value": 1, "min": "low", "max": "high", "step": 0, "group": 1, "readonly": "yes"},
    ]})
    self.assertEqual(params, [{"key": "a", "type": "Real", "value": 1}])
    self.assertEqual(len(warnings), 5)

  def test_fields_sent_as_null_are_fields_the_project_does_not_provide(self):
    # Projects that write the same keys in each entry send null for what they have none of.
    params, warnings = check_answer({"version": 1, "params": [
      {"key": "a", "type": "Real", "value": 1, "min": None, "max": None, "categories": None, "shape": None,
       "description": None, "default": None, "group": None, "source": None, "structural": None,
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

  def test_fields_and_types_for_later_versions_reach_the_web_app(self):
    # the project's qa, an agent's and the server's each check the answer: none hides what the next ones know
    answer = {"version": 1, "params": [{"key": "a", "type": "Json", "value": [1], "widget": "curve"}, {"key": "b", "type": "Real", "value": 1, "maximum": 2}]}
    params, warnings = check_answer(answer)
    self.assertEqual(params, answer["params"])
    self.assertEqual(len(warnings), 1)
    self.assertIn("'Json', not one of", warnings[0])
    self.assertEqual(check_description({"available": True, "configurations": [{"configs": [], "tests": 1, "params": params}]})["configurations"][0]["params"], params)
    # what people check their hook with tells typos
    typo, unknown = likely_mistakes({"configurations": [{"params": params}]})
    self.assertIn('"maximum" isn\'t a field this qa knows: did you mean max?', typo)
    self.assertIn('"widget"', unknown)

  def test_later_versions(self):
    self.assertIn("version 2", check_answer({"version": 2, "params": []})[1][0])

  def test_likely_mistakes(self):
    params = [{"type": "Real", "value": 5, "min": 3, "max": 1}, {"type": "Categorical", "value": "a"}, {"type": "Categorical", "value": "a", "categories": ["b"]},
              {"type": "Real", "value": "0.5"}, {"type": "Integer", "value": 2.5}, {"type": "Bool", "value": 1}, {"type": "Real", "value": 5, "max": 1}]
    fine = [{"type": "Integer", "value": 2.0, "max": 3}, {"type": "Real", "value": None}, {"type": "Integer", "value": [[1, 2]], "shape": [1, 2]}, {"type": "Json", "value": {}}]
    described = {"configurations": [{"params": [{"key": f"p{i}", **p} for i, p in enumerate([*params, *fine])]}] * 2}
    mistakes = likely_mistakes(described)
    self.assertEqual([m.split(":")[0] for m in mistakes], [f"p{i}" for i in range(len(params))])
    self.assertIn("is out of its range", mistakes[-1])

  def test_numpys_values(self):
    class Array:
      def __init__(self, value): self.value = value
      def tolist(self): return self.value
    params, warnings = check_answer({"version": 1, "params": [{"key": "a", "type": "Real", "value": Array([1.5]), "shape": [Array(1)], "max": Array(2)}]})
    self.assertEqual((params, warnings), ([{"key": "a", "type": "Real", "value": [1.5], "shape": [1], "max": 2}], []))

  def test_values_python_code_has(self):
    params, warnings = check_answer({"version": 1, "params": [
      {"key": "a", "type": "Real", "value": [[1, 2]], "shape": (1, 2), "min": float("-inf")}, {"key": "b", "type": "Categorical", "value": "x", "categories": ("x", "y")},
      {"key": "c", "type": "Integer", "value": 0, "max": 10**400}]})
    self.assertEqual(warnings, [])
    self.assertEqual([params[0], params[1]["categories"]], [{"key": "a", "type": "Real", "value": [[1, 2]], "shape": [1, 2]}, ["x", "y"]])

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
                   "params = describe", "params: Hook = describe", "run, params = make_hooks()", "try:\n  from blocks import params\nexcept ImportError:\n  pass",
                   "\ufeffdef params(context): pass",
                   # not this Python's syntax
                   "print 'hello'\ndef params(context):\n  pass\n"):
      self.assertTrue(has_params_hook(source), source)
    for source in (None, "", "def run(context):\n  params = context.params\n", "# def params(context):\n", "class A:\n  def params(self): pass", "params: Hook", "blocks[params] = 1", "from blocks import params as p", "print 'hello'", "params = {'gain': 1}", "params = []"):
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
    for args, expected in (((1, "", "warning: Results stay here\nTraceback...\nerror: Could not import qa/main.py: No module named 'x'\nhint: see\nerror: Could not read its params().\n"), "^Could not import qa/main.py: No module named 'x'$"), ((1, "", "\x1b[31merror:\x1b[0m Broken\n"), "^Broken$"), ((0, "street.txt", ""), "too old"), ((3, "", ""), "exit code 3")):
      with self.assertRaisesRegex(ValueError, expected):
        read_description(*args)


class TestDescribe(unittest.TestCase):
  def test_the_hook_has_no_output_folder(self):
    asked = context(["base"])
    asked.input_path, asked.output_dir = Path("inputs/a.txt"), Path()
    def hook(c):
      self.assertTrue(c.input_path.is_absolute())
      (c.output_dir / "x").write_text("in the project's folder")
    self.assertIn("raised TypeError", describe([asked], hook)["configurations"][0]["error"])
    self.assertEqual(asked.output_dir, Path())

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

  def test_an_answer_that_is_not_the_contract_is_an_error_too(self):
    # not a configuration without parameters, that the server would keep for a week
    for answer in (None, {"version": 1}, {"version": 1, "params": {"a": 1}}):
      configuration = describe([context(["base.cfg"])], lambda ctx: answer)["configurations"][0]
      self.assertIn("params() must return", configuration["error"])

  def test_the_hook_gets_a_copy(self):
    def hook(ctx):
      ctx.configurations.append("more")
      ctx.extra_parameters["nested"]["a"] = 2
      return {"version": 1, "params": []}
    test = context(["base.cfg"], {"nested": {"a": 1}})
    self.assertEqual(describe([test], hook)["configurations"][0]["configs"], ["base.cfg"])
    self.assertEqual((test.configurations, test.extra_parameters), (["base.cfg"], {"nested": {"a": 1}}))

  def test_without_a_hook(self):
    self.assertEqual(describe([context(["a"])], None), {"version": 1, "available": False, "configurations": [], "warnings": []})


class TestExampleProject(unittest.TestCase):
  """`qa batch --list-params` in examples/tuning-params, in a copy (its runs stay out of the checkout)"""
  @classmethod
  def setUpClass(cls):
    cls.folder = Path(tempfile.mkdtemp(prefix='qa-params-'))
    shutil.copytree(EXAMPLE, cls.folder / 'tuning-params')
    cls.root = cls.folder / 'tuning-params'

  @classmethod
  def tearDownClass(cls):
    shutil.rmtree(cls.folder, ignore_errors=True)

  def qa(self, *args, as_json=True, tuning=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(('QA_', 'QABOARD_', 'CI'))}
    # a site package's defaults (e.g. runners.default: lsf) must not decide where this test's runs go
    env['QABOARD_IGNORE_SITE'] = '1'
    process = subprocess.run([sys.executable, '-c', 'from qaboard.qa import main; main()', '--offline', *(['--tuning', tuning] if tuning else []), *args],
                             cwd=self.root, env=env, capture_output=True, encoding='utf-8', timeout=120)
    self.assertEqual(process.returncode, 0, process.stderr)
    return json.loads(process.stdout) if as_json else process

  def test_describes_each_configuration(self):
    described = self.qa('batch', 'night_tests', '--list-params')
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
    described = self.qa('batch', 'night_tests', '--list-params', tuning='{"denoise.__Version__": "1.2.0"}')
    base = described["configurations"][0]
    self.assertIn("denoise.chroma_sigma", {p["key"] for p in base["params"]})

  def test_an_entrypoint_that_fails_to_import_is_not_a_project_without_a_hook(self):
    main = self.root / 'qa' / 'main.py'
    source = main.read_text()
    main.write_text("import missing_sdk\n" + source)
    try:
      with self.assertRaisesRegex(AssertionError, "Could not import the project's entrypoint"):
        self.qa('batch', 'night_tests', '--list-params')
    finally:
      main.write_text(source)

  def test_refuses_what_it_would_ignore(self):
    for args, message in ((['nope'], '"nope" is not a batch'), (['smoke', '--commit', 'HEAD'], "doesn't go with --commit")):
      with self.assertRaisesRegex(AssertionError, message):
        self.qa('batch', *args, '--list-params')

  def test_params_is_not_an_option_of_qa(self):
    # unknown options go to the project's run(): a project's own --params too
    runs = self.qa('batch', 'smoke', '--list', '--params', 'foo')
    self.assertEqual(runs[0]["extra_parameters"]["forwarded_args"], ["--params", "foo"])

  def test_every_test_gets_every_value(self):
    # also the day tests, which don't describe chroma_sigma: params() is only a menu, like for `qa --tuning` and `qa optimize`
    search = json.dumps({"parameter_search": {"denoise.chroma_sigma": [10, 30], "denoise.strength": [0.5]}})
    runs = json.loads(self.qa('batch', 'night_tests', '--tuning-search', search, '--json', as_json=False).stdout)["runs"]
    self.assertEqual(len(runs), 12 * 2)
    for configurations in (["base.yaml"], ["base.yaml", "night.yaml"]):
      sigmas = sorted(r["extra_parameters"]["denoise.chroma_sigma"] for r in runs if r["configurations"] == configurations)
      self.assertEqual(sigmas, [10] * 6 + [30] * 6)
    self.assertEqual({r["is_failed"] for r in runs}, {False})
