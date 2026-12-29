"""
Metrics declared in code (qaboard/metrics.py): Metric, define_metric and metrics_definitions.json.
"""
import json
import pickle
import tempfile
import unittest
from pathlib import Path


# Imported lazily, like in test_gate.py: importing qaboard reads the configuration of the current directory,
# and the CLI tests import it again from the sample project
def metrics_module():
  from qaboard import metrics
  return metrics


class TestMetrics(unittest.TestCase):
  def setUp(self):
    metrics_module()._declared.clear()
    self.output_dir = Path(tempfile.mkdtemp())

  def tearDown(self):
    metrics_module()._declared.clear()

  def test_metric_is_a_float(self):
    m = metrics_module()
    latency = m.Metric(12, suffix=" ms", smaller_is_better=True)
    self.assertEqual(latency, 12.0)
    self.assertEqual(latency * 2, 24.0)
    self.assertNotIsInstance(latency * 2, m.Metric)
    self.assertEqual(json.dumps({"latency": latency}), '{"latency": 12.0}')
    self.assertEqual(latency.definition, {"suffix": " ms", "smaller_is_better": True})
    self.assertEqual(repr(latency), "Metric(12.0, smaller_is_better=True, suffix=' ms')")
    copy = pickle.loads(pickle.dumps(latency))
    self.assertEqual((copy, copy.definition), (latency, latency.definition))

  def test_metric_none_is_given(self):
    m = metrics_module()
    # None says there is no better direction, while leaving it out says nothing
    self.assertEqual(m.Metric(1, smaller_is_better=None).definition, {"smaller_is_better": None})
    self.assertEqual(m.Metric(1).definition, {})
    with self.assertRaises(TypeError):
      m.Metric(1, smaller_is_beter=True)  # type: ignore

  def test_normalize(self):
    # the same rules for run(), run.log_metrics(), metrics.json and `qa upload`: the table of the docs, "Values"
    m = metrics_module()
    badge = {"text": "v2", "href": "https://example.com"}
    for given, values, definitions in [
      ({"a": 1, "b": True, "c": "ok", "d": None}, {"a": 1, "b": True, "c": "ok", "d": None}, {}),
      ({"a": m.Metric(12.5, suffix=" ms")}, {"a": 12.5}, {"a": {"suffix": " ms"}}),
      ({"a": {"value": 12.5, "suffix": " ms"}}, {"a": 12.5}, {"a": {"suffix": " ms"}}),
      ({"a": {"value": "ship", "label": "Verdict"}}, {"a": "ship"}, {"a": {"label": "Verdict"}}),
      ({"a": {"value": 3}}, {"a": 3}, {}),
      # what the code adds to a value with fields wins
      ({"a": {"value": m.Metric(3, suffix=" s"), "suffix": " ms", "label": "A"}}, {"a": 3}, {"a": {"suffix": " s", "label": "A"}}),
      # nested: definitions are by name
      ({"a": {"p99": m.Metric(12, suffix=" ms"), "n": 3, "cold": {"p99": {"value": 40, "key": True}}}}, {"a/p99": 12, "a/n": 3, "a/cold/p99": 40}, {"a/p99": {"suffix": " ms"}, "a/cold/p99": {"key": True}}),
      # without any field: a dict of metrics, nothing is lost
      ({"a": {"value": 3, "std": 0.1}}, {"a/value": 3, "a/std": 0.1}, {}),
      ({"a": {"value": {"b": 1}}}, {"a/value/b": 1}, {}),
      ({"a": {}}, {}, {}),
      ({"a": badge, "b": {"c": badge}}, {"a": badge, "b/c": badge}, {}),
      ({"a": float("nan"), "b": float("inf"), "c": m.Metric(float("nan"), suffix=" s")}, {"a": None, "b": None, "c": None}, {"c": {"suffix": " s"}}),
      # the last one wins, with its own definition
      ({"a/b": m.Metric(1, suffix=" s"), "a": {"b": 2}}, {"a/b": 2}, {}),
      # not metrics: they stay as they are, at the top only
      ({"params": {"lr": 1}, "missed": ["too dark"], "a": {"params": {"lr": 1}}}, {"params": {"lr": 1}, "missed": ["too dark"], "a/params/lr": 1}, {}),
      ({"params": 25e6, "missed": m.Metric(3, suffix=" faces")}, {"params": 25e6, "missed": 3}, {"missed": {"suffix": " faces"}}),
      ({"a": [1, 2]}, {"a": [1, 2]}, {}),
    ]:
      with self.subTest(given=given):
        self.assertEqual(m.normalize(given, self.fail), (values, definitions))
    self.assertIs(type(m.normalize({"a": m.Metric(1)})[0]["a"]), float)

  def test_normalize_numbers_of_other_libraries(self):
    import decimal
    import numpy as np
    m = metrics_module()
    values, _ = m.normalize({"a": np.float32(0.5), "b": np.array(3), "c": np.bool_(True), "d": np.float64("nan"), "e": decimal.Decimal("1.5"), "f": {"value": np.int64(2), "suffix": "x"}})
    self.assertEqual(json.dumps(values), '{"a": 0.5, "b": 3, "c": true, "d": null, "e": 1.5, "f": 2}')

  def test_normalize_cuts_long_texts(self):
    m, said = metrics_module(), []
    values, _ = m.normalize({"summary": "x" * 501, "a": {"fits": "x" * 500}}, said.append)
    self.assertEqual({k: len(v) for k, v in values.items()}, {"summary": 500, "a/fits": 500})
    self.assertEqual(len(said), 1)
    self.assertIn("The metric summary is cut to 500 characters, of 501: save long texts as files", said[0])

  def test_patterns(self):
    m = metrics_module()
    m.define_metric("ap/*", suffix="%", scale=100, smaller_is_better=False)
    m.define_metric("*/small", label="Small", suffix="!")
    m.define_metric("ap/all", label="mAP", suffix=" %", key=True)
    m.define_metric("*", precision=2)
    self.assertEqual(self.sent({"ap/all": 0.4, "ap/small": 0.2, "ap": 1, "is_failed": False}, metrics_file={"ap": {}}), {
      # a metric's own name wins, whatever the order
      "ap/all": {"suffix": " %", "scale": 100, "smaller_is_better": False, "label": "mAP", "key": True, "precision": 2},
      # then the latest pattern
      "ap/small": {"suffix": "!", "scale": 100, "smaller_is_better": False, "label": "Small", "precision": 2},
      "ap": {"precision": 2},
      "is_failed": {"precision": 2, "smaller_is_better": None},
    })
    # only * is special: benchmarks are named like this
    self.assertEqual(m.definitions_for(["sort[8]/time", "sort8/time"], {"sort[8]*": {"suffix": " ns"}}), {"sort[8]/time": {"suffix": " ns"}})
    # and a metric with a * in its name isn't a pattern
    self.assertEqual(m.definitions_for(["get<int*>", "get<int8>"], {"get<int*>": {"key": True}}), {"get<int*>": {"key": True}})

  def test_metrics_files(self):
    m = metrics_module()
    metrics_json = self.output_dir / 'metrics.json'
    metrics_json.write_text('{"ap": {"cat": {"value": 0.5, "suffix": "%", "sufix": "!"}, "dog": {"value": 0.4, "suffix": "%"}}, "loss": NaN}')
    values, definitions = m.read_metrics_file(metrics_json)
    self.assertEqual(values, {"ap/cat": 0.5, "ap/dog": 0.4, "loss": None})
    # a typo: left out, with a warning
    self.assertEqual(definitions["ap/cat"], {"suffix": "%", "sufix": "!"})
    self.assertEqual(m.resolve_definitions(values, {}, self.output_dir, definitions)["ap/cat"], {"suffix": "%"})
    # metrics_definitions.json < metrics.json < define_metric
    (self.output_dir / 'metrics_definitions.json').write_text('{"ap/*": {"suffix": " /1", "label": "AP", "precision": 3}}')
    m.define_metric("ap/dog", precision=1)
    self.assertEqual(m.resolve_definitions(values, {}, self.output_dir, definitions)["ap/dog"], {"suffix": "%", "label": "AP", "precision": 1})
    for content in ('[1]', '{"half": '):
      metrics_json.write_text(content)
      with self.assertRaises(ValueError):
        m.read_metrics_file(metrics_json)

  def sent(self, metrics, inline=None, metrics_file=None):
    """What `qa` sends to QA-Board at the end of a run"""
    m = metrics_module()
    return m.with_default_direction(m.resolve_definitions(metrics, inline or {}, self.output_dir), metrics_file)

  def test_precedence(self):
    # field by field, code wins: metrics_definitions.json < define_metric < Metric
    m = metrics_module()
    m.define_metric("latency", label="Latency", suffix=" s", smaller_is_better=True)
    m.define_metric("latency", target=15)  # adds to the previous declaration
    (self.output_dir / 'metrics_definitions.json').write_text(json.dumps({
      "latency": {"suffix": " ms", "description": "p99"},
      "psnr": {"suffix": " dB", "smaller_is_better": False},
    }))
    definitions = m.resolve_definitions(
      {"latency": 12.0, "psnr": 30.0, "frames": 10, "is_failed": False},
      {"latency": {"precision": 2, "label": "p99 latency"}},
      self.output_dir,
    )
    self.assertEqual(definitions, {
      "latency": {"label": "p99 latency", "description": "p99", "suffix": " s", "smaller_is_better": True, "target": 15, "precision": 2},
      "psnr": {"suffix": " dB", "smaller_is_better": False},
    })

  def test_only_returned_metrics(self):
    # declaring more metrics than a run returns is harmless: the others are neither sent nor written
    m = metrics_module()
    m.define_metric("psnr", smaller_is_better=False)
    (self.output_dir / 'metrics_definitions.json').write_text('{"ssim": {"smaller_is_better": false}}')
    self.assertEqual(self.sent({"latency": 1.0}, metrics_file={}), {})
    self.assertEqual(m.resolve_definitions({"latency": 1.0}, {}, self.output_dir), {})

  def test_unknown_direction(self):
    # in metrics files, leaving out smaller_is_better means "smaller is better": metrics only declared in code say null
    m = metrics_module()
    m.define_metric("frames", label="Frames")
    m.define_metric("loss", label="Loss")
    definitions = self.sent({"frames": 10, "loss": 0.1}, metrics_file={"loss": {"target": 0.05}})
    self.assertEqual(definitions, {"frames": {"label": "Frames", "smaller_is_better": None}, "loss": {"label": "Loss"}})

  def test_invalid_fields_are_left_out(self):
    m = metrics_module()
    definition, invalid = m.clean_definition({
      "label": "L", "target": "30", "scale": float("nan"), "precision": True, "smaller_is_better": "False",
      "plot_scale": "sqrt", "sufix": "%", "suffix": "x" * 201, "target_passfail": 1,
    })
    self.assertEqual(definition, {"label": "L", "smaller_is_better": False})
    self.assertEqual(sorted(invalid), ["plot_scale", "precision", "scale", "suffix", "sufix", "target", "target_passfail"])
    self.assertEqual(m.clean_definition(None), ({}, ["(not an object)"]))
    # what the run sends
    m.define_metric("psnr", target="30", suffix=" dB")  # type: ignore
    self.assertEqual(self.sent({"psnr": 1.0}, metrics_file={}), {"psnr": {"suffix": " dB", "smaller_is_better": None}})

  def test_charting_fields(self):
    m = metrics_module()
    definition, invalid = m.clean_definition({
      "group": " Benchmarks / codec/encode ", "aggregation": "sum", "part_of": "tests", "intent": "danger",
    })
    self.assertEqual(definition, {"group": "Benchmarks/codec/encode", "aggregation": "sum", "part_of": "tests", "intent": "danger"})
    self.assertEqual(invalid, [])
    for field, value in [
      ("group", ""), ("group", "a//b"), ("group", "/a"), ("group", "a/ "), ("group", "x" * 201), ("group", 1),
      ("aggregation", "mean"), ("aggregation", None), ("part_of", ""), ("part_of", "x" * 201), ("part_of", 3),
      ("intent", "error"), ("intent", None),
    ]:
      self.assertEqual(m.clean_definition({field: value}), ({}, [field]), (field, value))
    # from code
    metric = m.Metric(3, group="Tests", aggregation="sum", part_of="tests", intent="danger")
    self.assertEqual(metric.definition, {"group": "Tests", "aggregation": "sum", "part_of": "tests", "intent": "danger"})
    m.define_metric("loss", group="Training", aggregation="average")
    self.assertEqual(self.sent({"loss": 1.0}, metrics_file={}), {"loss": {"group": "Training", "aggregation": "average", "smaller_is_better": None}})

  def test_tolerance(self):
    m = metrics_module()
    self.assertEqual(m.Metric(31.2, tolerance="2%").definition, {"tolerance": "2%"})
    self.assertEqual(m.clean_definition({"tolerance": " 2.0 %"}), ({"tolerance": "2%"}, []))
    self.assertEqual(m.Metric(31.2, tolerance=0.05).definition, {"tolerance": 0.05})
    m.define_metric("psnr", tolerance=0)
    self.assertEqual(m.declared_metrics(), {"psnr": {"tolerance": 0}})
    for value in ("a lot", -1, True, None):
      self.assertEqual(m.clean_definition({"tolerance": value}), ({}, ["tolerance"]), value)

  def test_key_metrics(self):
    from qaboard import Metric, define_metric
    self.assertEqual(Metric(1, key=True).definition, {'key': True})
    define_metric("psnr", key=True, suffix=" dB")
    # its first argument was named `key` before
    define_metric(key="ssim", label="SSIM")
    self.assertEqual(metrics_module().declared_metrics(), {"psnr": {"key": True, "suffix": " dB"}, "ssim": {"label": "SSIM"}})
    with self.assertRaises(TypeError):
      define_metric(key=True)
    self.assertEqual(metrics_module().clean_definition({"key": "yes"}), ({}, ["key"]))

  def test_numpy_values(self):
    try:
      import numpy as np
    except ImportError:
      self.skipTest("numpy is not installed")
    m = metrics_module()
    definitions = self.sent({"psnr": 1.0}, {"psnr": m.Metric(np.float32(30.5), target=np.float32(2), precision=np.int64(2)).definition}, metrics_file={})
    self.assertEqual(definitions, {"psnr": {"target": 2.0, "precision": 2, "smaller_is_better": None}})
    self.assertEqual(json.dumps(definitions["psnr"]["target"]), "2.0")

  def test_without_metrics_file(self):
    # `available_metrics:` with nothing under it is null
    m = metrics_module()
    m.define_metric("psnr", smaller_is_better=False)
    self.assertEqual(self.sent({"psnr": 1.0}, metrics_file=None), {"psnr": {"smaller_is_better": False}})

  def test_the_run_saves_its_definitions(self):
    # what the run declared, written next to metrics.json: qa sync and qa postprocess read it again
    m = metrics_module()
    path = self.output_dir / 'metrics_definitions.json'
    m.write_definitions_file(self.output_dir, m.resolve_definitions({"is_failed": False}, {}, self.output_dir))
    self.assertFalse(path.exists())  # runs that declare nothing get no file
    m.define_metric("latency", smaller_is_better=True)
    m.define_metric("unused", smaller_is_better=True)
    m.write_definitions_file(self.output_dir, m.resolve_definitions({"latency": 1.0, "frames": 3}, {"frames": {"label": "Frames"}}, self.output_dir))
    self.assertEqual(json.loads(path.read_text()), {"latency": {"smaller_is_better": True}, "frames": {"label": "Frames"}})
    # without the code that declared them, e.g. `qa postprocess` doesn't call run()
    m._declared.clear()
    self.assertEqual(self.sent({"latency": 1.0, "frames": 3}, metrics_file={}), {
      "latency": {"smaller_is_better": True},
      "frames": {"label": "Frames", "smaller_is_better": None},  # not saved: the metrics file can declare it later
    })
    # and the code can change them
    m.define_metric("latency", smaller_is_better=False)
    self.assertEqual(self.sent({"latency": 1.0}), {"latency": {"smaller_is_better": False}})

  def test_a_tolerance_in_another_unit(self):
    m = metrics_module()
    self.assertEqual(m.clean_definition({'suffix': ' dB', 'tolerance': '0.10dB'}), ({'suffix': ' dB', 'tolerance': '0.1 dB'}, []))
    self.assertEqual(m.clean_definition({'suffix': '%', 'tolerance': '2 pts'}), ({'suffix': '%', 'tolerance': '2 pts'}, []))
    self.assertEqual(m.clean_definition({'suffix': ' ms', 'tolerance': '0.1 dB'}), ({'suffix': ' ms'}, ['tolerance']))
    # its unit may be declared elsewhere
    self.assertEqual(m.clean_definition({'tolerance': '0.1 dB'}), ({'tolerance': '0.1 dB'}, []))

  def test_definitions_file(self):
    m = metrics_module()
    self.assertEqual(m.read_definitions_file(self.output_dir), {})
    (self.output_dir / 'metrics_definitions.json').write_text('{"a": {"suffix": "%"}, "b": 1}')
    self.assertEqual(m.read_definitions_file(self.output_dir), {"a": {"suffix": "%"}})
    (self.output_dir / 'metrics_definitions.json').write_text('not json')
    self.assertEqual(m.read_definitions_file(self.output_dir), {})

  def test_public_api(self):
    m = metrics_module()
    import qaboard
    self.assertIs(qaboard.Metric, m.Metric)
    self.assertIs(qaboard.define_metric, m.define_metric)


if __name__ == '__main__':
  unittest.main()
