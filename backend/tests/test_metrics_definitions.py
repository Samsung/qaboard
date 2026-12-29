"""
Tests for backend/metrics_definitions.py: the metrics runs declare in code, saved in their commit and project.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import backend.metrics_definitions as md
from backend.metrics_definitions import clean_definitions, completed_definitions, merged_definitions, available_metrics, save_metrics_definitions


def test_clean_definitions():
  assert clean_definitions(None) == {}
  assert clean_definitions([{"a": 1}]) == {}
  assert clean_definitions({"a": {"suffix": "%"}, "b": 1, 2: {"label": "Two"}, "c": {}}) == {"a": {"suffix": "%"}, "2": {"label": "Two"}}
  assert clean_definitions({str(i): {"label": "x"} for i in range(5001)}) == {}


def test_clean_definitions_checks_what_clients_send():
  # the endpoint is not authenticated: wrong types would break /compare (and qa gate), prototype keys the web app
  definitions = clean_definitions({
    "psnr": {"target": "30", "smaller_is_better": "false", "suffix": " dB", "unknown": 1},
    "__proto__": {"label": "x"},
    "constructor": {"label": "x"},
    "x" * 201: {"label": "x"},
  })
  assert definitions == {"psnr": {"smaller_is_better": False, "suffix": " dB"}}


def test_clean_definitions_keeps_how_to_chart_metrics():
  # what qaboard.junit sends for its counts: the web app groups, sums and stacks them
  definitions = clean_definitions({
    "failed": {"group": "Tests / unit", "aggregation": "sum", "part_of": "tests", "intent": "danger"},
    "passed": {"group": "Tests//unit", "aggregation": "mean", "part_of": "", "intent": "green", "label": "Passed"},
  })
  assert definitions == {
    "failed": {"group": "Tests/unit", "aggregation": "sum", "part_of": "tests", "intent": "danger"},
    "passed": {"label": "Passed"},
  }


def test_too_many_definitions():
  known = {str(i): {} for i in range(md.MAX_DEFINITIONS)}
  # new metrics are ignored, known ones are still updated
  assert merged_definitions(known, {"new": {"label": "x"}}) is None
  assert merged_definitions(known, {"new": {"label": "x"}, "0": {"label": "zero"}})["0"] == {"label": "zero"}


def test_merged_definitions():
  known = {"a": {"suffix": "%", "target": 1}, "b": {}}
  assert merged_definitions(known, {"a": {"suffix": "%", "target": 1}}) is None
  # replaced as a whole: a target removed from the code is removed
  assert merged_definitions(known, {"a": {"suffix": "%"}, "c": {}}) == {"a": {"suffix": "%"}, "b": {}, "c": {}}
  assert merged_definitions(None, {"a": {}}) == {"a": {}}


def test_available_metrics():
  metrics_file = {"available_metrics": {"psnr": {"label": "PSNR", "smaller_is_better": False}, "loss": {}}}
  merged = available_metrics(metrics_file, {"psnr": {"suffix": " dB"}, "frames": {"smaller_is_better": None}})
  assert merged == {
    "psnr": {"label": "PSNR", "smaller_is_better": False, "suffix": " dB"},
    "loss": {},
    "frames": {"smaller_is_better": None},
  }
  assert metrics_file["available_metrics"]["psnr"] == {"label": "PSNR", "smaller_is_better": False}
  assert available_metrics(None, None) == {}


def make_commit(commit_data=None, project_data=None):
  project = SimpleNamespace(id="isp/denoiser", data=project_data)
  return SimpleNamespace(data=commit_data, project=project)


def run_data(definitions, branch="feature"):
  return {
    "metrics_definitions": definitions,
    "commit_branch": branch,
    "qaboard_config": {"project": {"reference_branch": "main"}},
  }


def test_saves_in_the_commit_and_the_reference_branch():
  session = MagicMock()
  commit = make_commit({"qatools_config": {}}, {"metrics_definitions": {"old": {}}})
  save_metrics_definitions(session, commit, run_data({"psnr": {"smaller_is_better": False}}))
  assert commit.data == {"qatools_config": {}, "metrics_definitions": {"psnr": {"smaller_is_better": False}}}
  # not on the reference branch: the project keeps its definitions
  assert commit.project.data == {"metrics_definitions": {"old": {}}}
  # the row is locked before it's updated
  session.refresh.assert_called_once_with(commit, with_for_update=True)

  save_metrics_definitions(session, commit, run_data({"psnr": {"smaller_is_better": False}}, branch="main"))
  assert commit.project.data == {"metrics_definitions": {"old": {}, "psnr": {"smaller_is_better": False}}}


def test_only_those_who_speak_for_the_reference_branch_change_the_project():
  # a developer can send any branch, and any reference_branch
  commit = make_commit({}, {"metrics_definitions": {"loss": {"smaller_is_better": True}}})
  with patch("backend.sender_trust.speaks_for_branch", return_value=False) as speaks:
    save_metrics_definitions(MagicMock(), commit, run_data({"loss": {"smaller_is_better": False}}, branch="main"))
  speaks.assert_called_once_with("isp/denoiser", "main")
  assert commit.data["metrics_definitions"] == {"loss": {"smaller_is_better": False}}
  assert commit.project.data["metrics_definitions"] == {"loss": {"smaller_is_better": True}}


def test_scripts_can_send_partial_definitions():
  commit = make_commit({"metrics_definitions": {"psnr": {"label": "PSNR", "smaller_is_better": False}}},
                       {"qatools_metrics": {"available_metrics": {"loss": {"label": "Loss"}}}})
  assert completed_definitions({"frames": {"suffix": " f"}, "psnr": {"suffix": " dB"}, "loss": {"suffix": "%"}, "bad": 1}, commit) == {
    # leaving it out would mean "smaller is better"
    "frames": {"suffix": " f", "smaller_is_better": None},
    # what the code said stays
    "psnr": {"label": "PSNR", "smaller_is_better": False, "suffix": " dB"},
    # the metrics file says it: smaller is better
    "loss": {"suffix": "%"},
  }


def test_projects_without_definitions_get_them():
  commit = make_commit(None, None)
  save_metrics_definitions(MagicMock(), commit, run_data({"psnr": {"label": "PSNR"}}))
  assert commit.data == {"metrics_definitions": {"psnr": {"label": "PSNR"}}}
  assert commit.project.data == {"metrics_definitions": {"psnr": {"label": "PSNR"}}}


def test_nothing_new_writes_nothing():
  session = MagicMock()
  definitions = {"psnr": {"suffix": " dB"}}
  commit = make_commit({"metrics_definitions": definitions}, {"metrics_definitions": definitions})
  save_metrics_definitions(session, commit, run_data(definitions, branch="main"))
  save_metrics_definitions(session, commit, run_data({}, branch="main"))
  session.refresh.assert_not_called()
  session.commit.assert_not_called()
