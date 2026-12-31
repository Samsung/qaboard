"""
The parameters projects describe for the tuning form: POST /api/v1/tests/params (backend/api/tuning_params.py), its
answers kept in Redis (backend/params_answers.py). With agents: integration_tests/test_agents.py.
"""
import json
import subprocess
from types import SimpleNamespace

import pytest

PARAMS = {"version": 1, "available": True, "warnings": [], "configurations": [
  {"configs": ["base.cfg"], "tests": 1, "params": [{"key": "A.gain", "type": "Real", "value": 1.0, "min": 0, "max": 16}]},
]}


@pytest.fixture
def project(batches_setup, fake_redis, monkeypatch):
  """
  A commit whose entrypoint defines params(context), on a server that runs projects' code. `commands`: what it ran.
  `answers(...)`: what `qa batch --list-params` does next.
  """
  from backend.api import tuning_params
  monkeypatch.setenv("QABOARD_TUNING_RUNNER", "local")
  monkeypatch.setattr(tuning_params, "require_project_access", lambda *args, **kwargs: None)
  monkeypatch.setattr(tuning_params.agents, "wanted", lambda *args: False)
  (batches_setup.artifacts / "qa/main.py").write_text("def params(context):\n  return {}\n")
  batches_setup.commands = []

  def answers(stdout=json.dumps(PARAMS), stderr="", returncode=0):
    def run(cmd, cwd, timeout, env=None):
      batches_setup.commands.append(cmd[-1])
      return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)
    monkeypatch.setattr(tuning_params, "run_with_timeout", run)
  batches_setup.answers = answers
  answers()
  return batches_setup


def ask(app, name="ci", changes=None, groups=None, commit="94d909ca", refresh=False):
  from backend.api.tuning_params import get_params
  body = {"groups": groups or [], **({"changes": changes} if changes is not None else {}), **({"refresh": True} if refresh else {})}
  with app.test_request_context("/api/v1/tests/params", method="POST", query_string={"project": "group/repo", "name": name, "commit": commit}, json=body):
    result = get_params()
    response, status = result if isinstance(result, tuple) else (result, result.status_code)
    return response.get_json(), status


def test_runs_qa_batch_params_once(dummy_app, project):
  first, status = ask(dummy_app)
  assert status == 200 and first["cached"] is False and first["computed_at"]
  assert {k: first[k] for k in PARAMS} == PARAMS
  assert "--list-params --list-inputs" in project.commands[0] and "--batch=ci" in project.commands[0] and "--tuning" not in project.commands[0]
  # asked again, from any worker: Redis has it, and it says when it was described
  second, status = ask(dummy_app)
  assert status == 200 and len(project.commands) == 1
  assert second == {**first, "cached": True}


def test_structural_changes_reach_the_hook(dummy_app, project):
  ask(dummy_app)
  ask(dummy_app, changes={"A.__Version__": "1.2.0"})
  assert len(project.commands) == 2 and "qa --tuning=" in project.commands[1] and "1.2.0" in project.commands[1]


def test_the_same_question_is_asked_once(dummy_app, project):
  from backend.api import tuning
  ask(dummy_app, name=["ci", "both"], groups=["alice"])
  assert "--batch=both --batch=ci" in project.commands[0] and "alice.yml" in project.commands[0]
  # the batches in another order, someone else's empty file
  assert ask(dummy_app, name=["both", "ci"], groups=["bob"])[0]["cached"] is True
  # a file that defines something is another question
  tuning.get_groups_path("group/repo", name="alice").write_text("mine:\n  inputs: [a]\n")
  assert ask(dummy_app, name=["ci", "both"], groups=["alice"])[0]["cached"] is False
  assert ask(dummy_app, name=["ci", "both"], groups=["alice"])[0]["cached"] is True
  assert len(project.commands) == 2


def test_describe_again(dummy_app, project):
  first, _ = ask(dummy_app)
  project.answers(json.dumps({**PARAMS, "warnings": ["changed"]}))
  assert ask(dummy_app)[0]["cached"] is True
  again, _ = ask(dummy_app, refresh=True)
  assert again["cached"] is False and again["warnings"] == ["changed"] and len(project.commands) == 2
  # the next ones get the new answer
  assert ask(dummy_app)[0] == {**again, "cached": True}


@pytest.mark.parametrize("batches", [
  "ci:\n  inputs: [a]\n  configurations: [{on: 1, gain: 2}]\n",  # YAML's true: JSON can't sort these keys
  "ci: &ci\n  inputs: [a]\n  again: *ci\n",
  "ci:\n  inputs: [a]\n.a0: &a0 [x, x, x, x, x, x, x, x, x, x]\n" + "".join(f".a{i}: &a{i} [{', '.join([f'*a{i-1}'] * 10)}]\n" for i in range(1, 12)),
])
def test_any_yaml_is_asked_once(dummy_app, project, batches):
  (project.artifacts / "qa/tests/tests.yaml").write_text(batches)
  assert ask(dummy_app)[0]["cached"] is False
  assert ask(dummy_app)[0]["cached"] is True


@pytest.mark.parametrize("entrypoint", ["../../../../../../../../dev/zero", "qa", "missing.py"])
def test_reads_only_the_artifacts_entrypoint(project, entrypoint):
  from backend.api.tuning import read_entrypoint
  assert read_entrypoint(project.commit, {"project": {"entrypoint": entrypoint}}) is None


def test_a_timeout_does_not_wait_for_daemons():
  import sys
  import time
  from backend.api.tuning import run_with_timeout
  daemon = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'], start_new_session=True); time.sleep(20)"
  started = time.monotonic()
  with pytest.raises(subprocess.TimeoutExpired):
    run_with_timeout([sys.executable, "-c", daemon], cwd="/", timeout=1)
  assert time.monotonic() - started < 15


def change_entrypoint(project, monkeypatch):
  (project.artifacts / "qa/main.py").write_text("def params(context):\n  return {'version': 1, 'params': []}\n")


def change_batches(project, monkeypatch):
  (project.artifacts / "qa/tests/tests.yaml").write_text("ci:\n  inputs: [b]\n")


def change_configuration(project, monkeypatch):
  project.commit.data = {"qatools_config": {**project.config, "tuning": {"defaults": {"strength": 0.5}}}}


def change_artifacts(project, monkeypatch):
  (project.artifacts / "manifests").mkdir()
  (project.artifacts / "manifests/qa.json").write_text(json.dumps({"qa/blocks.py": {"sha256": "1" * 64, "size": 10}}))


def change_contract(project, monkeypatch):
  from qaboard import params_contract
  monkeypatch.setattr(params_contract, "VERSION", params_contract.VERSION + 1)


def change_collections(project, monkeypatch):
  from backend.api import tuning_params
  monkeypatch.setattr(tuning_params, "resolve_collections", lambda *args: {"night": {"inputs": ["a", "b"]}})


@pytest.mark.parametrize("change", [change_entrypoint, change_batches, change_configuration, change_artifacts, change_contract, change_collections])
def test_asks_again_when_what_it_depends_on_changes(dummy_app, project, monkeypatch, change):
  ask(dummy_app)
  assert ask(dummy_app)[0]["cached"] is True
  change(project, monkeypatch)
  data, status = ask(dummy_app)
  assert status == 200 and data["cached"] is False and len(project.commands) == 2


def test_without_a_hook_runs_nothing(dummy_app, project):
  (project.artifacts / "qa/main.py").write_text("def run(context):\n  pass\n")
  data, status = ask(dummy_app)
  assert status == 200 and data["available"] is False and data["warnings"] == [] and project.commands == []


@pytest.mark.parametrize("runner", [None, "lsf"])
def test_needs_a_server_that_runs_projects_code(dummy_app, project, monkeypatch, runner):
  monkeypatch.setenv("QABOARD_TUNING_RUNNER", runner) if runner else monkeypatch.delenv("QABOARD_TUNING_RUNNER")
  data, status = ask(dummy_app)
  assert status == 200 and data["available"] is False and project.commands == []
  assert "doesn't run projects' code" in data["warnings"][0]


def test_refuses_artifacts_outside_of_the_storage(dummy_app, project):
  from backend.storage import UnsafePathError

  def refuses():
    raise UnsafePathError("not in the storage")
  project.commit.check_artifacts_dir = refuses
  data, status = ask(dummy_app)
  assert status == 400 and project.commands == []


def test_who_cannot_run_code_gets_nothing(dummy_app, project, monkeypatch):
  from backend.api import tuning_params
  monkeypatch.setattr(tuning_params, "require_project_access", lambda *args, **kwargs: (tuning_params.jsonify({"error": "no"}), 403))
  assert ask(dummy_app)[1] == 403 and project.commands == []


def test_errors_are_kept_for_a_moment(dummy_app, project, fake_redis):
  from backend import params_answers
  project.answers(stdout="", stderr="Traceback...\nError: No batch named ci\n", returncode=1)
  data, status = ask(dummy_app)
  assert status == 500 and data["error"] == "No batch named ci"
  # whoever waited for the same answer reads the same error, for a few seconds
  project.answers()
  assert ask(dummy_app) == (data, 500) and len(project.commands) == 1
  assert list(fake_redis.ttl.values()) == [params_answers.KEEP_BRIEFLY_SECONDS]
  fake_redis.values.clear()
  assert ask(dummy_app)[1] == 200


def test_a_qa_older_than_params_says_so(dummy_app, project):
  # --list-inputs keeps it from running the batch, and it prints no JSON
  project.answers(stdout="street.txt\n")
  data, status = ask(dummy_app)
  assert status == 500 and "too old" in data["error"]


def test_bad_requests(dummy_app, project):
  assert ask(dummy_app, changes=["not", "a", "dict"])[1] == 400
  assert ask(dummy_app, groups="alice")[1] == 400
  assert project.commands == []


def test_an_ambiguous_commit(dummy_app, project):
  from backend.api import tuning
  tuning.CiCommit.query.filter.return_value.first.return_value = None
  tuning.CiCommit.query.filter.return_value.order_by.return_value.limit.return_value.all.return_value = [
    SimpleNamespace(hexsha="abc123456789aa"), SimpleNamespace(hexsha="abc987654321bb"),
  ]
  data, status = ask(dummy_app, commit="abc")
  assert status == 400 and "Several commits" in data["error"] and project.commands == []


@pytest.mark.parametrize("configuration", [
  {"configs": ["base.cfg"], "tests": 0, "params": []},
  {"configs": ["base.cfg"], "tests": 1, "params": [], "error": "params() raised ValueError: no such block"},
])
def test_answers_that_may_change_soon_are_kept_briefly(dummy_app, project, fake_redis, configuration):
  from backend import params_answers
  project.answers(json.dumps({**PARAMS, "configurations": [configuration]}))
  assert ask(dummy_app)[1] == 200
  assert list(fake_redis.ttl.values()) == [params_answers.KEEP_BRIEFLY_SECONDS]


def test_someone_else_is_computing_it(dummy_app, project):
  """Nobody waits in a request: the form asks again"""
  from backend.api import tuning_params
  other = {}
  run = tuning_params.run_with_timeout

  def while_running(*args, **kwargs):
    other["answer"] = ask(dummy_app)
    return run(*args, **kwargs)
  tuning_params.run_with_timeout = while_running  # (the fixture's monkeypatch restores it)
  assert ask(dummy_app)[1] == 200
  data, status = other["answer"]
  assert status == 202 and data["available"] is False and data["pending"] == {"by": "server", "status": "running", "agent": None}
  assert len(project.commands) == 1
  # nothing stays locked
  assert ask(dummy_app)[0]["cached"] is True


def test_a_process_computes_a_few_at_once(dummy_app, project):
  from backend import params_answers
  with params_answers.computing("a") as a, params_answers.computing("b") as b:
    assert a and b
    assert ask(dummy_app)[1] == 202 and project.commands == []
  assert ask(dummy_app)[1] == 200


def test_too_long(dummy_app, project, monkeypatch):
  from backend.api import tuning_params

  def too_long(cmd, cwd, timeout, env=None):
    # before uWSGI and nginx give up
    assert timeout < 300
    raise subprocess.TimeoutExpired(cmd, timeout)
  monkeypatch.setattr(tuning_params, "run_with_timeout", too_long)
  data, status = ask(dummy_app)
  assert status == 504 and "took more than" in data["error"]


def test_without_redis_the_project_is_asked_each_time(dummy_app, project, fake_redis, monkeypatch):
  import redis
  from backend import hybrid_cache

  def down(*args, **kwargs):
    raise redis.ConnectionError("down")
  failed = []
  monkeypatch.setattr(hybrid_cache, "redis_failed", lambda: failed.append(True))
  for method in ("get", "set", "lock"):
    monkeypatch.setattr(fake_redis, method, down)
  for _ in range(2):
    data, status = ask(dummy_app)
    assert status == 200 and data["cached"] is False
  assert len(project.commands) == 2 and failed


def test_what_others_write_in_redis_is_not_read(dummy_app, project, fake_redis):
  ask(dummy_app)
  [key] = fake_redis.values
  fake_redis.values[key] = b"something else"
  data, status = ask(dummy_app)
  assert status == 200 and data["cached"] is False and len(project.commands) == 2


def test_a_question_json_cannot_say_has_no_key():
  from backend.params_answers import key_of
  itself = {}
  itself["again"] = itself
  assert key_of(itself) is None
  assert key_of({"a": 1, "b": 2}) == key_of({"b": 2, "a": 1}) != key_of({"a": 1, "b": 3})


def test_with_the_real_qa(dummy_app, project, monkeypatch):
  """The names and errors `qa` prints are those we read: the other tests make them up"""
  import shutil
  import sys
  from pathlib import Path
  import yaml
  from backend.api import tuning, tuning_params
  monkeypatch.setattr(tuning_params, "run_with_timeout", tuning.run_with_timeout)
  monkeypatch.setenv("PATH", f"{Path(sys.executable).parent}:/usr/bin:/bin")
  # (not examples/tuning-params: the server's image, where CI runs these tests, doesn't have the examples)
  shutil.rmtree(project.artifacts)
  (project.artifacts / "qa").mkdir(parents=True)
  (project.artifacts / "inputs").mkdir()
  (project.artifacts / "inputs/a.txt").write_text("a")
  config = {
    "project": {"name": "group/repo", "entrypoint": "qa/main.py", "reference_branch": "main"},
    "inputs": {"database": {"linux": "inputs", "windows": "inputs"}, "globs": ["*.txt"], "batches": "qa/batches.yaml"},
  }
  (project.artifacts / "qaboard.yaml").write_text(yaml.safe_dump(config))
  (project.artifacts / "qa/batches.yaml").write_text("night:\n  configurations: [base]\n  inputs: [a.txt]\n")
  (project.artifacts / "qa/main.py").write_text(
    "def run(context): pass\n"
    "def params(context):\n"
    "  described = [{'key': 'version', 'value': '1', 'type': 'Categorical', 'categories': ['1', '2'], 'structural': True}]\n"
    "  if context.params.get('version') == '2':\n"
    "    described.append({'key': 'sigma', 'value': 0.5, 'type': 'Real', 'min': 0, 'max': 1})\n"
    "  return {'version': 1, 'params': described}\n")
  project.commit.data = {"qatools_config": config}
  data, status = ask(dummy_app, name="night", changes={"version": "2"})
  assert status == 200 and data["warnings"] == [], data
  [configuration] = data["configurations"]
  assert [p["key"] for p in configuration["params"]] == ["version", "sigma"]
  assert configuration["configs"] == ["base"] and configuration["tests"] == 1
  data, status = ask(dummy_app, name="nope")
  assert status == 200 and data["available"] is True and data["configurations"] == []
  (project.artifacts / "qa/main.py").write_text("import nope\ndef params(context): pass\n")
  data, status = ask(dummy_app, name="night")
  assert status == 500 and data["error"].endswith("ModuleNotFoundError: No module named 'nope'") and "\n" not in data["error"], data
