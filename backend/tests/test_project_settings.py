"""Tests for backend/project_settings.py: what owners set from a project's Admin pages"""
import pytest

from backend.project_settings import METRICS_KEYS, SettingsError, clean_gate, clean_metrics, describe_yaml_gate, gate_changes


def test_clean_gate():
  assert clean_gate(None) is None
  assert clean_gate({}) == {"rules": [], "max_failed_runs": None, "require_bit_accuracy": False, "on_looser_rules": "warn"}
  gate = {"rules": [{"metric": "psnr", "max_regression": "1%", "min": 30}], "max_failed_runs": 0, "require_bit_accuracy": True, "on_looser_rules": "fail"}
  # stored as written: the page shows what its owner typed
  assert clean_gate(gate) == gate
  # missing files fail too: not only `true`
  assert clean_gate({"require_bit_accuracy": "strict"})["require_bit_accuracy"] == "strict"
  with pytest.raises(SettingsError, match="expected true, false or strict"):
    clean_gate({"require_bit_accuracy": "very"})
  # rules for some batches or labels, and the batches the gate waits for: as written
  scoped = {"rules": [{"metric": "latency", "max_regression": "10%", "batch": "perf"}, {"metric": "accuracy", "min": 0.9, "label": ["nightly"]}],
            "max_failed_runs": None, "require_bit_accuracy": False, "expect_batches": {"default": ["ci", "perf"]}, "on_looser_rules": "warn"}
  assert clean_gate(scoped) == scoped
  assert clean_gate({"expect_batches": ["perf"]})["expect_batches"] == ["perf"]
  assert "expect_batches" not in clean_gate({"expect_batches": []})
  # only when set: an older `qa gate` would refuse a key it doesn't know
  assert clean_gate({"max_missed_runs": 0})["max_missed_runs"] == 0
  assert "max_missed_runs" not in clean_gate({"max_missed_runs": None})
  assert clean_gate({"max_missing_tests": 0})["max_missing_tests"] == 0
  assert "max_missing_tests" not in clean_gate({"max_missing_tests": None}) and "max_missing_tests" not in clean_gate({})
  # who may accept what breaks the rules, from a pull request: nobody until owners say so (qaboard/gate/accept.py)
  assert clean_gate({"accept": "others"})["accept"] == "others"
  assert "accept" not in clean_gate({"accept": None}) and "accept" not in clean_gate({})
  # docs/rfcs/gate-like-with-like.md: as written too
  rules = [{"metric": ["psnr", "latency_*"], "per_test_max_regression": "5%", "allowed_tests": "5%", "configuration": "low-light", "platform": ["jetson-*"],
            "missing_values": "ignore", "reference": "last-release", "on_fail": "warn"}, {"metric": "unsafe", "per_test_max": 0, "allowed_tests": 1}]
  assert clean_gate({"rules": rules})["rules"] == rules
  for bad, message in [
    ({"max_missed_runs": -1}, "gate.max_missed_runs"),
    ({"max_missed_runs": "a few"}, "gate.max_missed_runs"),
    ({"max_missing_tests": -1}, "gate.max_missing_tests"),
    ({"accept": "everyone"}, "gate.accept: expected write, others or never"),
    ({"accept": True}, "gate.accept"),
    ({"max_missing_tests": True}, "gate.max_missing_tests"),
    ({"rules": [{"metric": "psnr", "max_regression": "1%", "allowed_tests": 2}]}, "gate.rules[0].allowed_tests"),
    ({"rules": [{"metric": "psnr", "min": 1, "on_fail": "shout"}]}, "gate.rules[0].on_fail: expected fail or warn"),
    ({"rules": [{"metric": "psnr", "min": 1, "missing_values": "maybe"}]}, "gate.rules[0].missing_values"),
    ({"rules": [{"metric": "psnr", "min": 1, "reference": "v1"}]}, "gate.rules[0].reference"),
    ([], "expected an object"),
    ({"rules": [{"metric": "psnr", "min": 1, "batch": []}]}, "gate.rules[0].batch: expected a name"),
    ({"expect_batches": {"default": [True]}}, "gate.expect_batches.default"),
    ({"labels": ["nightly"]}, "unknown keys labels"),
    ({"batches": ["ci"]}, "unknown keys batches"),
    ({"rules": [{"metric": "psnr", "aggregate": "mean", "per_test_max_regression": "5%"}]}, "per_test_max_regression checks each test"),
    ({"rules": [{"metric": "psnr", "min": 1}] * 201}, "at most 200 rules"),
    ({"require_bit_accuracy": "yes"}, "gate.require_bit_accuracy"),
    # every comparison sends them: not megabytes of names
    ({"rules": [{"metric": "psnr", "min": 1, "batch": ["x" * 1000] * 100}]}, "too long, at most 64 KB"),
  ]:
    with pytest.raises(SettingsError) as error:
      clean_gate(bad)
    assert message in str(error.value)


# what a rule's row says when the rule doesn't
DEFAULTS = {"configuration": None, "platform": None, "allowed_tests": None, "missing_values": "fail", "reference": None, "on_fail": "fail"}


def test_describe_yaml_gate():
  assert describe_yaml_gate(None)["has_config"] is False
  described = describe_yaml_gate({"project": {"reference_branch": "main"}})
  # a qaboard.yaml without a gate: `qa gate` would only check failed runs, the page says there are no rules
  assert (described["has_config"], described["has_gate"], described["rules"], described["max_failed_runs"], described["reference"]) == (True, False, [], None, "main")
  described = describe_yaml_gate({"gate": {"reference": "v1.0", "batches": "ci", "rules": [{"metric": "psnr", "min": 30, "aggregate": "min"}]}})
  assert described["rules"] == [{"metric": "psnr", "kind": "min", "limit": 30.0, "aggregate": "min", "batch": None, "label": None, "input": None, **DEFAULTS}]
  assert (described["reference"], described["batches"], described["max_failed_runs"], described["error"]) == ("v1.0", ["ci"], 0, None)
  assert (described["labels"], described["expect_batches"]) == (["ci"], {})
  assert described["max_missed_runs"] is None
  assert describe_yaml_gate({"gate": {"max_missed_runs": 4}})["max_missed_runs"] == 4
  assert (described["max_missing_tests"], describe_yaml_gate({"gate": {"max_missing_tests": 0}})["max_missing_tests"]) == (None, 0)
  assert (described["accept"], describe_yaml_gate({"gate": {"accept": "never"}})["accept"]) == (None, "never")
  # a row per metric, with what the rule says of itself
  described = describe_yaml_gate({"gate": {"rules": [
    {"metric": ["psnr", "ssim_*"], "max_change": "1%", "per_test_max_change": 0.5, "allowed_tests": "5%", "configuration": "low-light", "platform": "jetson-*",
     "missing_values": "ignore", "reference": "last-release", "on_fail": "warn"}]}})
  own = {"configuration": ["low-light"], "platform": ["jetson-*"], "missing_values": "ignore", "reference": "last-release", "on_fail": "warn"}
  assert [(r["metric"], r["kind"], r["allowed_tests"]) for r in described["rules"]] == [
    ("psnr", "max_change", None), ("psnr", "per_test_max_change", "5%"), ("ssim_*", "max_change", None), ("ssim_*", "per_test_max_change", "5%")]
  assert all(own.items() <= r.items() for r in described["rules"])
  # rules have their scope, and the page shows which batches the gate waits for
  described = describe_yaml_gate({"gate": {"labels": ["default", "nightly"], "expect_batches": ["ci", "perf"],
                                           "rules": [{"metric": "latency", "max_regression": "10%", "batch": "perf", "label": "default", "input": "night/*"}]}})
  assert described["rules"] == [{"metric": "latency", "kind": "max_regression", "limit": 0.1, "unit": "%", "aggregate": "median", "batch": ["perf"], "label": ["default"], "input": ["night/*"], **DEFAULTS}]
  assert (described["labels"], described["batches"], described["expect_batches"]) == (["default", "nightly"], ["default", "nightly"], {"*": ["ci", "perf"]})
  # in the metric's unit
  described = describe_yaml_gate({"gate": {"rules": [{"metric": "sdr", "max_regression": "1 dB", "per_test_max_change": "2dB"}]}})
  assert [(r["kind"], r["limit"], r["unit"]) for r in described["rules"]] == [("max_regression", 1.0, "dB"), ("per_test_max_change", 2.0, "dB")]
  # what `qa gate` would say of a broken section
  described = describe_yaml_gate({"gate": {"rules": "all of them"}})
  assert described["rules"] == [] and "gate.rules: expected a list" in described["error"]


def test_gate_changes():
  before = {"rules": [{"metric": "psnr", "min": 30}], "max_failed_runs": 0, "require_bit_accuracy": False, "on_looser_rules": "warn"}
  assert gate_changes(before, before) == {}
  assert gate_changes(None, before)["rules"] == {"from": None, "to": before["rules"]}
  assert gate_changes(before, {**before, "max_failed_runs": None}) == {"max_failed_runs": {"from": 0, "to": None}}
  assert gate_changes(before, {**before, "max_missed_runs": 2}) == {"max_missed_runs": {"from": None, "to": 2}}
  assert gate_changes(before, {**before, "max_missing_tests": 0}) == {"max_missing_tests": {"from": None, "to": 0}}
  assert set(gate_changes(before, None)) == {"rules", "max_failed_runs", "require_bit_accuracy", "on_looser_rules"}


def test_clean_metrics():
  assert clean_metrics(None) is None
  # nothing set: as if the owners never opened the page
  assert clean_metrics({}) is None and clean_metrics({"key": [], "definitions": {}}) is None
  metrics = {"key": ["runtime", "psnr", "runtime"], "definitions": {"psnr": {"smaller_is_better": False}, "frames": {"smaller_is_better": None}}}
  assert clean_metrics(metrics) == {**metrics, "key": ["runtime", "psnr"]}
  assert clean_metrics({"key": ["psnr"]}) == {"key": ["psnr"], "definitions": {}}
  tolerances = {"psnr": {"tolerance": 0.05}, "runtime": {"tolerance": " 2.0 %", "smaller_is_better": True}}
  assert clean_metrics({"definitions": tolerances})["definitions"] == {"psnr": {"tolerance": 0.05}, "runtime": {"tolerance": "2%", "smaller_is_better": True}}
  assert clean_metrics({"count_failed_runs": True}) == {"key": [], "definitions": {}, "count_failed_runs": True}
  assert clean_metrics({"count_failed_runs": False}) is None
  for bad, message in [
    ([], "expected an object"),
    ({"count_failed_runs": "no"}, "metrics.count_failed_runs: expected"),
    ({"keys": ["psnr"]}, "unknown keys keys"),
    ({"key": "psnr"}, "metrics.key: expected a list"),
    ({"key": ["psnr", 3]}, "metrics.key: expected the name of a metric"),
    ({"key": ["__proto__"]}, "metrics.key: expected the name"),
    ({"key": [f"m{i}" for i in range(21)]}, "at most 20"),
    ({"definitions": ["psnr"]}, "metrics.definitions: expected an object"),
    ({"definitions": {"psnr": {"smaller_is_better": "no"}}}, "metrics.definitions.psnr.smaller_is_better: expected"),
    ({"definitions": {"psnr": {"smaller_is_better": 1}}}, "metrics.definitions.psnr.smaller_is_better: expected"),
    ({"definitions": {"psnr": {"smaller_is_better": True, "target": 3}}}, "metrics.definitions.psnr: expected"),
    ({"definitions": {"psnr": {}}}, "metrics.definitions.psnr: expected"),
    ({"definitions": {"psnr": {"tolerance": "a lot"}}}, "metrics.definitions.psnr.tolerance: expected"),
    ({"definitions": {"psnr": {"tolerance": None}}}, "metrics.definitions.psnr.tolerance: expected"),
  ]:
    with pytest.raises(SettingsError) as error:
      clean_metrics(bad)
    assert message in str(error.value), bad
  assert gate_changes(None, clean_metrics({"key": ["psnr"]}), METRICS_KEYS) == {"key": {"from": None, "to": ["psnr"]}, "definitions": {"from": None, "to": {}}}
  assert gate_changes(clean_metrics({"key": ["psnr"]}), clean_metrics({"key": ["psnr"], "count_failed_runs": True}), METRICS_KEYS) == {"count_failed_runs": {"from": None, "to": True}}
