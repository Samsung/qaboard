"""A project's settings, from its Admin pages (docs/rfcs/project-admin.md): the quality gate's project rules"""
from .test_access import team, ingest, PROJECT, SHA  # noqa: F401 (fixtures)

GATE = {"rules": [{"metric": "loss", "max_regression": "5%"}, {"metric": "loss", "max": 2, "aggregate": "max"}],
        "max_failed_runs": 0, "require_bit_accuracy": False, "on_looser_rules": "fail"}


def settings(client):
  response = client.get(f'/api/v1/project/settings?project={PROJECT}')
  assert response.status_code == 200, response.get_json()
  return response.get_json()


def save(client, gate, project=PROJECT):
  return client.post('/api/v1/project/settings/gate', json={"project": project, "gate": gate})


def test_owners_set_the_projects_gate(team):
  # nothing yet: viewers see that, and can't change it
  before = settings(team['carol'])
  assert (before["gate"], before["gate_updated"], before["can_manage"]) == (None, None, False)
  assert save(team['bob'], GATE).status_code == 403

  response = save(team['alice'], GATE)
  assert response.status_code == 200, response.get_json()
  saved = response.get_json()
  assert saved["gate"] == GATE and saved["can_manage"] is True
  assert saved["gate_updated"]["by"] == 'alice' and saved["gate_updated"]["at"].endswith('Z')
  # everyone who sees the project sees the rules it's held to
  assert settings(team['carol'])["gate"] == GATE

  # `qa gate` gets them with the numbers it compares
  compare = team['bob'].get(f'/api/v1/commit/{SHA}/compare?project={PROJECT}').get_json()
  assert compare["project_gate"] == GATE

  # admins are owners of every project; removing the settings
  assert save(team['root'], None).status_code == 200
  assert settings(team['alice'])["gate"] is None
  assert team['bob'].get(f'/api/v1/commit/{SHA}/compare?project={PROJECT}').get_json()["project_gate"] is None


def test_settings_are_validated_like_qaboard_yaml(team):
  alice = team['alice']
  for gate, message in [
    ({"rules": [{"metric": "loss"}]}, "gate.rules[0]: give a limit for loss"),
    ({"rules": [{"metric": "loss", "max_regression": "lots"}]}, "expected a percentage like 5%"),
    ({"rules": [], "reference": "main"}, "gate: unknown keys reference"),
    ({"rules": [], "on_looser_rules": "maybe"}, "gate.on_looser_rules: expected one of warn, fail"),
    ({"rules": [], "max_failed_runs": -1}, "gate.max_failed_runs"),
    ("rules", "gate: expected an object"),
  ]:
    response = save(alice, gate)
    assert response.status_code == 400, (gate, response.get_json())
    assert message in response.get_json()["error"], response.get_json()
  assert alice.post('/api/v1/project/settings/gate', json={"project": PROJECT}).status_code == 400
  assert settings(alice)["gate"] is None
  # defaults: no limit on failed runs from the project, and looser rules are only reported
  saved = save(alice, {"rules": [{"metric": "loss", "min": 0}]}).get_json()["gate"]
  assert saved == {"rules": [{"metric": "loss", "min": 0}], "max_failed_runs": None, "require_bit_accuracy": False, "on_looser_rules": "warn"}


def test_the_page_shows_the_rules_of_qaboard_yaml(team, client):
  """What commits are checked against unless they change it: the gate of the reference branch's configuration"""
  reference = settings(team['alice'])["reference"]
  assert (reference["exists"], reference["has_config"], reference["rules"]) == (True, False, [])
  config = {"project": {"name": PROJECT, "reference_branch": "main"},
            "gate": {"rules": [{"metric": "loss", "max_regression": "10%", "per_test_max_regression": "25%"}], "max_failed_runs": 2}}
  assert ingest(team['bob'], commit_sha="d" * 40, commit_branch="main", qaboard_config=config).status_code == 200
  reference = settings(team['carol'])["reference"]
  defaults = {"configuration": None, "platform": None, "allowed_tests": None, "missing_values": "fail", "reference": None, "on_fail": "fail"}
  assert (reference["branch"], reference["has_gate"], reference["max_failed_runs"], reference["error"]) == ("main", True, 2, None)
  assert reference["rules"] == [
    {"metric": "loss", "kind": "max_regression", "limit": 0.1, "unit": "%", "aggregate": "median", "batch": None, "label": None, "input": None, **defaults},
    {"metric": "loss", "kind": "per_test_max_regression", "limit": 0.25, "unit": "%", "aggregate": None, "batch": None, "label": None, "input": None, **defaults},
  ]


def test_rules_for_some_batches(team):
  """docs/rfcs/gate-scopes-and-comments.md: project rules on the runs of some `qa batch`, and the batches to wait for"""
  alice, bob = team['alice'], team['bob']
  gate = {"rules": [{"metric": "loss", "max_regression": "5%", "batch": "perf"}, {"metric": "loss", "max": 2, "label": ["nightly"]}],
          "max_failed_runs": None, "require_bit_accuracy": False, "expect_batches": {"default": ["ci", "perf"]}, "on_looser_rules": "warn"}
  response = save(alice, gate)
  assert response.status_code == 200, response.get_json()
  assert response.get_json()["gate"] == gate
  assert save(alice, {**gate, "expect_batches": {"default": [1.5]}}).status_code == 400
  # `qa gate` gets them, and which batch each run comes from
  assert ingest(bob, rel_input_path="inputs/b.txt", batch="perf").status_code == 200
  compare = bob.get(f'/api/v1/commit/{SHA}/compare?project={PROJECT}').get_json()
  assert compare["project_gate"] == gate
  batches = {t["test_input_path"]: t["batch"] for t in compare["tests"]}
  assert batches == {"inputs/a.txt": None, "inputs/b.txt": "perf"}


def test_rules_compare_like_with_like(team):
  """docs/rfcs/gate-like-with-like.md: the tests that must run, and rules on several metrics, that allow some tests or only warn"""
  gate = {"rules": [{"metric": ["loss", "latency_*"], "per_test_max_regression": "5%", "allowed_tests": "5%", "configuration": "base", "platform": ["linux"]},
                    {"metric": "loss", "max_regression": "10%", "reference": "last-release", "on_fail": "warn", "missing_values": "ignore"}],
          "max_failed_runs": None, "max_missing_tests": 0, "require_bit_accuracy": False, "on_looser_rules": "warn"}
  response = save(team['alice'], gate)
  assert response.status_code == 200, response.get_json()
  assert response.get_json()["gate"] == gate
  assert team['bob'].get(f'/api/v1/commit/{SHA}/compare?project={PROJECT}').get_json()["project_gate"] == gate
  # the reference branch's own
  config = {"project": {"name": PROJECT}, "gate": {"reference": "main", "max_missing_tests": 2, "rules": gate["rules"]}}
  assert ingest(team['bob'], commit_sha="d" * 40, commit_branch="main", qaboard_config=config).status_code == 200
  reference = settings(team['carol'])["reference"]
  assert (reference["error"], reference["max_missing_tests"]) == (None, 2)
  assert [(r["metric"], r["allowed_tests"], r["configuration"], r["platform"], r["reference"], r["on_fail"], r["missing_values"]) for r in reference["rules"]] == [
    ("loss", "5%", ["base"], ["linux"], None, "fail", "fail"), ("latency_*", "5%", ["base"], ["linux"], None, "fail", "fail"),
    ("loss", None, None, None, "last-release", "warn", "ignore"),
  ]
  assert save(team['alice'], {**gate, "max_missing_tests": -1}).status_code == 400
  # as before: only when it's set
  without = {key: value for key, value in gate.items() if key != "max_missing_tests"}
  assert save(team['alice'], {**gate, "max_missing_tests": None}).get_json()["gate"] == without


def test_changes_are_audited(team):
  alice = team['alice']
  assert save(alice, GATE).status_code == 200
  assert save(alice, {**GATE, "on_looser_rules": "warn"}).status_code == 200
  # saving the same settings is not a change
  assert save(alice, {**GATE, "on_looser_rules": "warn"}).status_code == 200
  events = team['root'].get(f'/api/v1/admin/audit?project={PROJECT}').get_json()["events"]
  events = [e for e in events if e["action"] == 'project_settings.update']
  assert len(events) == 2
  latest = max(events, key=lambda e: e["id"])
  assert latest["changes"] == {"on_looser_rules": {"from": "fail", "to": "warn"}}


def test_owners_script_their_projects_settings_with_their_cli_token(team, make_client):
  """
  `qa api` with an owner's everyday token (`qa auth login`: read, ingest, act; no admin scope): the project's
  settings are theirs to change, the server's aren't.
  """
  from .conftest import new_token, bearer
  token = bearer(new_token(team['alice'], scopes=["read", "ingest", "act"])["token"])
  cli = make_client()
  def call(method, path, body=None):
    return cli.open(path, method=method, json=body, headers=token)
  # Access
  assert call('GET', f'/api/v1/project/access?project={PROJECT}').get_json()["can_manage"] is True
  assert call('POST', '/api/v1/project/access/visibility', {"project": PROJECT, "visibility": "internal"}).status_code == 200
  dave = team['ids']['dave']
  response = call('POST', '/api/v1/project/access/grants', {"project": PROJECT, "subject": {"type": "user", "id": dave}, "role": "viewer"})
  assert response.status_code == 201, response.get_json()
  # Quality gate
  assert call('POST', '/api/v1/project/settings/gate', {"project": PROJECT, "gate": GATE}).status_code == 200
  assert settings(team['carol'])["gate"] == GATE
  # Storage: where its files go, its quotas
  assert call('GET', f'/api/v1/project/storage?scope={PROJECT}').status_code == 200
  assert call('GET', f'/api/v1/storage/quotas/project?project={PROJECT}').status_code == 200
  # Milestones, the project's saved references
  response = call('POST', '/api/v1/milestones', {"project": PROJECT, "commit": SHA, "label": "v1", "shared": True})
  assert response.status_code == 201, response.get_json()
  milestone = response.get_json()["id"]
  assert call('POST', f'/api/v1/milestones/{milestone}', {"label": "v1.0"}).get_json()["label"] == "v1.0"
  # Audit log: what was just done, as alice
  actions = [e["action"] for e in call('GET', f'/api/v1/project/audit?project={PROJECT}').get_json()["events"]]
  assert {"visibility.update", "grant.create", "milestone.create"} <= set(actions), actions
  # the server's settings need the admin scope, and to be an admin
  assert call('GET', '/api/v1/admin/settings').get_json()["reason"] == "not_admin"
  # a read-only token reads the settings, doesn't change them
  read_only = bearer(new_token(team['alice'], scopes=["read"])["token"])
  assert cli.get(f'/api/v1/project/settings?project={PROJECT}', headers=read_only).status_code == 200
  response = cli.post('/api/v1/project/settings/gate', json={"project": PROJECT, "gate": None}, headers=read_only)
  assert response.status_code == 403 and response.get_json()["reason"] == "missing_scope"


METRICS = {"key": ["psnr", "loss"], "definitions": {"psnr": {"smaller_is_better": False}, "loss": {"tolerance": "5%"}}}

def save_metrics(client, metrics):
  return client.post('/api/v1/project/settings/metrics', json={"project": PROJECT, "metrics": metrics})


def test_owners_choose_whether_failed_runs_count(team):
  alice, bob = team['alice'], team['bob']
  assert ingest(bob, rel_input_path="inputs/ok.txt", metrics={"score": 2.0}).status_code == 200
  assert ingest(bob, rel_input_path="inputs/crashed.txt", metrics={"score": 10.0}, is_failed=True).status_code == 200
  def score(query=''):
    answer = bob.get(f'/api/v1/commit/{SHA}/compare?project={PROJECT}{query}').get_json()
    return answer["count_failed_runs"], answer["metrics"]["score"]["new"]["count"], answer["metrics"]["score"]["new"]["value"]
  assert score() == (False, 1, 2.0)
  assert score('&count_failed_runs=true') == (True, 2, 6.0)
  assert save_metrics(alice, {"count_failed_runs": True}).get_json()["metrics"]["count_failed_runs"] is True
  assert score() == (True, 2, 6.0)
  assert score('&count_failed_runs=false') == (False, 1, 2.0)


def test_owners_choose_the_metrics(team):
  alice, bob, carol = team['alice'], team['bob'], team['carol']
  # the code has PSNR the wrong way around
  assert ingest(bob, rel_input_path="inputs/b.txt", metrics={"loss": 2.0, "psnr": 30},
                metrics_definitions={"psnr": {"smaller_is_better": True, "target": 40, "target_passfail": True}}).status_code == 200
  assert save_metrics(bob, METRICS).status_code == 403
  assert alice.post('/api/v1/project/settings/metrics', json={"project": PROJECT}).status_code == 400
  assert "metrics.key" in save_metrics(alice, {"key": "psnr"}).get_json()["error"]
  assert 'metrics_settings' not in carol.get(f'/api/v1/project?project={PROJECT}').get_json()

  saved = save_metrics(alice, METRICS).get_json()
  assert saved["metrics"] == METRICS and saved["metrics_updated"]["by"] == 'alice'
  assert settings(carol)["metrics"] == METRICS and settings(carol)["gate"] is None
  # every page gets them with the project
  assert carol.get(f'/api/v1/project?project={PROJECT}').get_json()["metrics_settings"] == METRICS

  # `qa gate` judges with the owners' direction, whatever the commit says
  compare = bob.get(f'/api/v1/commit/{SHA}/compare?project={PROJECT}').get_json()
  assert compare["metrics"]["psnr"]["smaller_is_better"] is False
  assert (compare["metrics"]["loss"]["tolerance"], compare["metrics"]["loss"]["smaller_is_better"]) == ("5%", None)
  # so do the targets of runs that come after: 30 dB doesn't reach 40
  assert ingest(bob, rel_input_path="inputs/c.txt", metrics={"psnr": 30}, metrics_definitions={"psnr": {"smaller_is_better": True, "target": 40, "target_passfail": True}}).status_code == 200
  tests = {t["test_input_path"]: t["missed"] for t in bob.get(f'/api/v1/commit/{SHA}/compare?project={PROJECT}').get_json()["tests"]}
  assert tests["inputs/b.txt"] is None
  assert [m["metric"] for m in tests["inputs/c.txt"]] == ["psnr"]
  # lists show the first one
  batch = bob.get(f'/api/v1/batches?project={PROJECT}&metrics=default').get_json()[0]
  assert batch["default_metric"] == "psnr"

  # the same settings aren't a change
  assert save_metrics(alice, METRICS).status_code == 200
  assert save_metrics(alice, None).get_json()["metrics"] is None
  events = [e for e in team['root'].get(f'/api/v1/admin/audit?project={PROJECT}').get_json()["events"] if e["action"] == 'project_settings.update']
  assert len(events) == 2
  assert min(events, key=lambda e: e["id"])["changes"]["key"] == {"from": None, "to": ["psnr", "loss"]}


def recap(client):
  response = client.get(f'/api/v1/project/metrics?project={PROJECT}')
  assert response.status_code == 200, response.get_json()
  return response.get_json()


def test_what_the_project_measures(team):
  bob, carol = team['bob'], team['carol']
  # without results on the reference branch, the project's latest
  assert (recap(carol)["batch"]["commit"], recap(carol)["batch"]["is_reference"]) == (SHA, False)
  main = {"commit_branch": "main", "metrics_definitions": {"loss": {"key": True, "suffix": " %"}}}
  assert ingest(bob, commit_sha="d" * 40, commit_authored_datetime="2026-10-02T12:00:00+00:00", metrics={"loss": 1, "verdict": "ship"}, **main).status_code == 200
  assert ingest(bob, commit_sha="d" * 40, commit_authored_datetime="2026-10-02T12:00:00+00:00", rel_input_path="inputs/b.txt", metrics={"loss": 3, "verdict": "hold"}, **main).status_code == 200
  assert ingest(bob, commit_sha="d" * 40, commit_authored_datetime="2026-10-02T12:00:00+00:00", rel_input_path="inputs/c.txt", metrics={"loss": 99}, is_failed=True, **main).status_code == 200
  # a batch still running isn't the latest finished one
  assert ingest(bob, commit_sha="e" * 40, commit_authored_datetime="2026-10-03T12:00:00+00:00", metrics={"loss": 7}, **main).status_code == 200
  assert ingest(bob, commit_sha="e" * 40, commit_authored_datetime="2026-10-03T12:00:00+00:00", rel_input_path="inputs/b.txt", is_pending=True, metrics={}, **main).status_code == 200
  answer = recap(carol)
  assert answer["branch"] == "main"
  assert {k: answer["batch"][k] for k in ("commit", "is_reference", "runs", "more_runs")} == {"commit": "d" * 40, "is_reference": True, "runs": 2, "more_runs": False}
  metrics = {m["metric"]: m for m in answer["metrics"]}
  assert (metrics["loss"]["value"], metrics["loss"]["definition"]["suffix"]) == (2, " %")
  assert metrics["verdict"]["kind"] == "label"
  assert answer["default_key"] == {"source": "code", "metrics": ["loss"]}
  assert metrics["loss"]["usual_change"] is None


def test_how_much_the_metrics_usually_move(team):
  bob, carol = team['bob'], team['carol']
  for i, loss in enumerate([1, 1.1, 1, 1.1, 5]):
    assert ingest(bob, commit_sha=str(i) * 40, commit_branch="main", commit_authored_datetime=f"2026-10-0{i + 2}T12:00:00+00:00",
                  metrics={"loss": loss, "verdict": "ship"}).status_code == 200
  usual = {m["metric"]: m["usual_change"] for m in recap(carol)["metrics"]}
  assert usual["loss"]["changes"] == 4 and round(usual["loss"]["absolute"], 6) == 0.1 and usual["verdict"] is None
