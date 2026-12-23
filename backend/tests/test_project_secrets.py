"""
Projects' secrets for their integrations (backend/project_secrets.py): where a secret may go, and where it never does.
"""
import base64
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from .test_git_hosts import FakeProjects, response
from .test_security import webhook_proxy, proxy, fake_response  # noqa: F401 (fixture)


def secret(name, value, hosts, scope="group/repo"):
  # encryption.decrypt is the identity in these tests: the "encrypted" value is the value
  return SimpleNamespace(name=name, scope=scope, value_encrypted=value, hosts=hosts, note=None, last_used_at=None, last_used_by_id=None,
                         created_at=None, created_by_id=None, updated_at=None, updated_by_id=None)


@pytest.fixture
def secrets(monkeypatch):
  from backend import project_secrets
  rows = {}
  monkeypatch.setattr(project_secrets, "rows_for", lambda project_id: rows)
  monkeypatch.setattr(project_secrets.encryption, "decrypt", lambda value: value)
  return rows


# ---- templates

def test_parts_of_templates():
  from backend.project_secrets import parts_of
  assert parts_of("https://${host}/x?t=${ secrets.TOKEN }&c=${commit.id.slice(0, 8)}") == [
    ('text', 'https://'), ('value', 'host'), ('text', '/x?t='), ('secret', 'TOKEN'), ('text', '&c='), ('value', 'commit.id.slice(0, 8)'),
  ]
  # like the web app: a "}" in a string doesn't end it, escapes are read
  assert parts_of("${'a}b'}\\${secrets.X}") == [('value', "'a}b'"), ('text', '${secrets.X}')]
  # only ${secrets.NAME} is a secret: anything else is a value the web app can't fill
  assert parts_of("${encodeURIComponent(secrets.TOKEN)}") == [('value', 'encodeURIComponent(secrets.TOKEN)')]


def test_rebuild_puts_secrets_where_the_template_has_them():
  from backend.project_secrets import rebuild, NoMatch
  template = {"url": "https://bench.example.com/${project}/jobs", "headers": {"Authorization": "Bearer ${secrets.BENCH}"}, "json": {"commit": "${commit.id}", "n": 2}}
  sent = {"url": "https://bench.example.com/org/repo/jobs", "headers": {"Authorization": "Bearer ${secrets.BENCH}"}, "json": {"commit": "abc", "n": 2}}
  used = set()
  assert rebuild(template, sent, {"BENCH": "s3cr3t"}, used) == {**sent, "headers": {"Authorization": "Bearer s3cr3t"}}
  assert used == {"BENCH"}
  # a value the browser filled that says ${secrets.X} stays that text: e.g. a branch named so
  used = set()
  attack = {**sent, "json": {"commit": "${secrets.BENCH}", "n": 2}}
  assert rebuild(template, attack, {"BENCH": "s3cr3t"}, used)["json"] == {"commit": "${secrets.BENCH}", "n": 2}
  # and it can't move the secret out of its place
  tricky = {"url": "https://bench.example.com/${secrets.BENCH}/jobs", "headers": {"Authorization": "Bearer ${secrets.BENCH}"}, "json": {"commit": "abc", "n": 2}}
  assert rebuild(template, tricky, {"BENCH": "s3cr3t"}, set())["url"] == "https://bench.example.com/${secrets.BENCH}/jobs"
  # not made from this template
  for other in [
    {**sent, "headers": {"Authorization": "Bearer ${secrets.BENCH}", "X-Other": "1"}},
    {**sent, "json": {"commit": "abc", "n": 3}},
    {**sent, "url": "https://evil.example.com/org/repo/jobs"},
    {**sent, "headers": {"Authorization": "Basic ${secrets.BENCH}"}},
    {k: v for k, v in sent.items() if k != "json"},
  ]:
    with pytest.raises(NoMatch):
      rebuild(template, other, {"BENCH": "s3cr3t"}, set())


def test_rebuild_needs_the_secrets():
  from backend.project_secrets import rebuild, SecretError
  with pytest.raises(SecretError) as e:
    rebuild({"token": "${secrets.MISSING}"}, {"token": "${secrets.MISSING}"}, {}, set())
  assert e.value.reason == "secret_missing"


def test_scrub():
  from backend.project_secrets import scrub, REDACTED
  echoed = b'{"headers": {"Authorization": "Bearer a/b c", "X": "a%2Fb%20c", "Basic": "' + base64.b64encode(b"u:a/b c") + b'"}, "q": "a%2Fb+c"}'
  scrubbed = scrub(echoed, ["a/b c"], ("u", "a/b c")).decode()
  assert "a/b c" not in scrubbed and "a%2Fb" not in scrubbed and "dTph" not in scrubbed
  assert scrubbed.count(REDACTED) == 4


def test_clean_names_hosts_and_values():
  from backend.project_secrets import clean_name, clean_hosts, clean_value, SecretError
  assert clean_name("JENKINS_TOKEN") == "JENKINS_TOKEN"
  assert clean_hosts(["Jenkins.Example.com", "jenkins.example.com.", "hooks.slack.com"]) == ["jenkins.example.com", "hooks.slack.com"]
  assert clean_hosts("a.example.com, b.example.com") == ["a.example.com", "b.example.com"]
  for name in ["token", "1TOKEN", "TO-KEN", "", None, "A" * 65]:
    with pytest.raises(SecretError):
      clean_name(name)
  for hosts in [[], None, ["https://jenkins.example.com"], ["*.example.com"], ["jenkins.example.com:8080"], ["jenkins.example.com/x"], [3]]:
    with pytest.raises(SecretError):
      clean_hosts(hosts)
  for value in ["abc", None, 3, "a${b}c", "x" * 9000]:
    with pytest.raises(SecretError):
      clean_value(value)


def test_scopes_of():
  from backend.project_secrets import scopes_of
  assert scopes_of("group/repo/sub") == ["group/repo/sub", "group/repo", "group"]


# ---- the webhook proxy

BENCH = {"text": "Send to the bench", "webhook": {
  "url": "https://bench.example.com/api/jobs", "method": "POST",
  "headers": {"Authorization": "Bearer ${secrets.BENCH_TOKEN}"}, "json": {"commit": "${commit.id}"},
}}
PROJECT = {"git": {"path_with_namespace": "group/repo", "web_url": "https://gitlab.example.com/group/repo"},
           "qatools_config": {"integrations": [{"text": "Tools", "sub": [BENCH]}]}}
SENT = {**BENCH["webhook"], "json": {"commit": "abc"}}


@pytest.fixture
def with_secrets(webhook_proxy, secrets, monkeypatch):  # noqa: F811
  from flask import g
  monkeypatch.setattr(webhook_proxy, "Project", FakeProjects({"group/repo": PROJECT}))
  monkeypatch.setattr(webhook_proxy, "require_project_access", lambda user_info, project_id, permission='runs.act': None)
  monkeypatch.setattr(webhook_proxy, "audit", MagicMock())
  monkeypatch.setattr(webhook_proxy, "db_session", MagicMock())
  user = SimpleNamespace(id=7, user_name="ada")
  actor = SimpleNamespace(user=user, token=None, has_scope=lambda scope: True)
  real_proxy = webhook_proxy.proxy_webook
  def proxy_webook():
    g.actor = webhook_proxy.actor
    return real_proxy()
  monkeypatch.setattr(webhook_proxy, "proxy_webook", proxy_webook)
  webhook_proxy.actor = actor
  secrets["BENCH_TOKEN"] = secret("BENCH_TOKEN", "s3cr3t-token", ["bench.example.com"])
  return webhook_proxy


def sent_request(integrations):
  return integrations.sent.call_args.args[0]


def test_webhooks_send_the_secrets(with_secrets, secrets, dummy_app):
  with_secrets.sent.return_value = fake_response(200, {"Content-Type": "application/json", "X-Echo": "Bearer s3cr3t-token"},
                                                 b'{"status": "pending", "echo": "s3cr3t-token"}')
  response, status = proxy(with_secrets, dummy_app, SENT)
  assert status == 200
  request = sent_request(with_secrets)
  assert request.headers["Authorization"] == "Bearer s3cr3t-token"
  assert json.loads(request.body) == {"commit": "abc"}
  # never back to the browser
  assert b"s3cr3t" not in response.get_data() and "s3cr3t" not in response.headers["X-Echo"]
  assert json.loads(response.get_data())["status"] == "pending"
  # recorded, and when it was used last
  action, *_ = with_secrets.audit.call_args.args
  assert action == "project_secret.use"
  assert with_secrets.audit.call_args.kwargs["meta"]["secrets"] == ["BENCH_TOKEN"]
  assert secrets["BENCH_TOKEN"].last_used_by_id == 7


def test_webhooks_of_branches_dont_get_secrets(with_secrets, dummy_app):
  # not what the reference branch's qaboard.yaml has: another host, another field, a secret elsewhere
  for body in [
    {**SENT, "url": "https://evil.example.com/api/jobs"},
    {**SENT, "json": {"commit": "abc", "token": "${secrets.BENCH_TOKEN}"}},
    {**SENT, "headers": {"Authorization": "Bearer ${secrets.BENCH_TOKEN}", "X-Copy": "${secrets.BENCH_TOKEN}"}},
    {"url": "https://bench.example.com/api/jobs?t=${secrets.BENCH_TOKEN}"},
  ]:
    response, status = proxy(with_secrets, dummy_app, body)
    assert status == 403 and response.get_json()["reason"] == "secret_untrusted_source", body
  with_secrets.sent.assert_not_called()
  with_secrets.audit.assert_not_called()


def test_secrets_only_go_to_their_hosts(with_secrets, secrets, dummy_app):
  secrets["BENCH_TOKEN"].hosts = ["other.example.com"]
  response, status = proxy(with_secrets, dummy_app, SENT)
  assert status == 403 and response.get_json()["reason"] == "secret_host"
  with_secrets.sent.assert_not_called()


def test_requests_with_secrets_dont_follow_redirects(with_secrets, dummy_app):
  with_secrets.sent.return_value = fake_response(302, {"Location": "https://bench.example.com/login?next=s3cr3t-token"})
  response, status = proxy(with_secrets, dummy_app, SENT)
  assert status == 200
  assert with_secrets.sent.call_count == 1
  data = response.get_json()
  assert data["status_code"] == 302 and "s3cr3t" not in data["redirected_to"]


def test_missing_secrets_are_named(with_secrets, secrets, dummy_app):
  del secrets["BENCH_TOKEN"]
  response, status = proxy(with_secrets, dummy_app, SENT)
  assert status == 400 and response.get_json()["reason"] == "secret_missing" and "BENCH_TOKEN" in response.get_json()["error"]


def test_only_people_send_secrets(with_secrets, dummy_app, monkeypatch):
  with_secrets.actor = SimpleNamespace(user=None, token=None, has_scope=lambda scope: False)
  assert proxy(with_secrets, dummy_app, SENT)[1] == 401
  # tokens that only read or send results, and batches' tokens
  with_secrets.actor = SimpleNamespace(user=SimpleNamespace(id=1), token=SimpleNamespace(), has_scope=lambda scope: scope == "read")
  assert proxy(with_secrets, dummy_app, SENT)[1] == 403
  from backend import tokens
  monkeypatch.setattr(tokens, "is_batch_token", lambda token: True)
  with_secrets.actor = SimpleNamespace(user=SimpleNamespace(id=1), token=SimpleNamespace(), has_scope=lambda scope: True)
  assert proxy(with_secrets, dummy_app, SENT)[1] == 403
  with_secrets.sent.assert_not_called()
  # developers of the project only, even for a GET
  asked = []
  def require_project_access(user_info, project_id, permission='runs.act'):
    asked.append(permission)
    from flask import jsonify
    return jsonify({"error": "You need the developer role", "reason": "missing_role"}), 403
  monkeypatch.setattr(with_secrets, "require_project_access", require_project_access)
  with_secrets.actor = SimpleNamespace(user=SimpleNamespace(id=1), token=None, has_scope=lambda scope: True)
  assert proxy(with_secrets, dummy_app, {"url": "https://bench.example.com/?t=${secrets.BENCH_TOKEN}"})[1] == 403
  assert asked == ["runs.act"]


def test_webhooks_without_secrets_dont_change(with_secrets, dummy_app):
  assert proxy(with_secrets, dummy_app, {"method": "POST", "url": "https://bench.example.com/api/other"})[1] == 200
  assert "Authorization" not in sent_request(with_secrets).headers
  with_secrets.audit.assert_not_called()


# ---- Jenkins

JENKINS = {"text": "Windows build", "jenkins": {"build_url": "http://jenkins/job/x", "params": {"commit": "${commit.id}"}, "token": "${secrets.JENKINS_JOB}"}}


@pytest.fixture
def jenkins(monkeypatch, tmp_path, secrets, dummy_app):
  from flask import g
  from .test_security import load_integrations
  module = load_integrations(monkeypatch, tmp_path, {})
  module.audit = MagicMock()
  module.db_session = MagicMock()
  monkeypatch.setattr(module, "Project", FakeProjects({"group/repo": {"qatools_config": {"integrations": [JENKINS]}}}))
  monkeypatch.setattr(module, "jenkins_credentials", lambda: {"jenkins": {"user": "u", "token": "t"}})
  monkeypatch.setattr(module, "require_project_access", lambda user_info, project_id, permission='runs.act': None)
  monkeypatch.setattr(module, "batch_token_jenkins_limits", lambda *args: None)
  monkeypatch.setattr(module, "time", MagicMock())
  monkeypatch.setattr(module, "jenkins_build_url_allowed", lambda *args, **kwargs: True)
  monkeypatch.setattr(module, "jenkins_job_url_problem", lambda *args, **kwargs: None)
  monkeypatch.setattr(module.server_actions, "refusal", lambda action: None)
  monkeypatch.setattr(module.server_actions, "require", lambda action: None)
  requests = MagicMock()
  trigger = response(status_code=201)
  trigger.headers = {"location": "http://jenkins/queue/item/7/"}
  requests.post.return_value = trigger
  # the queue item lists the build's parameters
  requests.get.return_value = response(json_data={"executable": {"url": "http://jenkins/job/x/12/"}, "params": "\ncommit=abc"})
  monkeypatch.setattr(module, "requests", requests)
  module.http = requests
  def trigger_build(body):
    with dummy_app.test_request_context("/api/v1/jenkins/build/trigger/", method="POST", json=body):
      g.actor = SimpleNamespace(user=SimpleNamespace(id=3), token=None, has_scope=lambda scope: True, allows_project=lambda p: True)
      result = module.jenkins_build_trigger()
    return result if isinstance(result, tuple) else (result, result.status_code)
  module.trigger_build = trigger_build
  secrets["JENKINS_JOB"] = secret("JENKINS_JOB", "job-token-123", ["jenkins"])
  return module


def test_jenkins_jobs_get_their_token(jenkins, secrets):
  body = {**JENKINS["jenkins"], "params": {"commit": "abc"}, "project": "group/repo"}
  response_, status = jenkins.trigger_build(body)
  assert status == 200, response_.get_json()
  assert jenkins.http.post.call_args.kwargs["params"]["token"] == "job-token-123"
  assert b"job-token-123" not in response_.get_data()
  assert [c.args[0] for c in jenkins.audit.call_args_list] == ["project_secret.use", "jenkins.build"]
  # the job's URL from qaboard.yaml in the log, not what was sent
  assert jenkins.audit.call_args.args[3] == "http://jenkins/job/x"


def test_jenkins_jobs_get_their_token_without_waiting_for_the_build(jenkins):
  """`wait: false`, like `project`, isn't in qaboard.yaml: the web app adds it"""
  body = {**JENKINS["jenkins"], "params": {"commit": "abc"}, "project": "group/repo", "wait": False}
  response_, status = jenkins.trigger_build(body)
  assert status == 200 and response_.get_json() == {"status": "pending", "url": "http://jenkins/queue/item/7/api/json"}
  params = jenkins.http.post.call_args.kwargs["params"]
  assert params["token"] == "job-token-123" and "wait" not in params


def test_jenkins_jobs_of_branches_dont_get_tokens(jenkins):
  for body in [
    {"build_url": "http://jenkins/job/mine", "params": {"commit": "abc"}, "token": "${secrets.JENKINS_JOB}", "project": "group/repo"},
    {"build_url": "http://jenkins/job/x", "params": {"commit": "abc", "leak": "${secrets.JENKINS_JOB}"}, "token": "${secrets.JENKINS_JOB}", "project": "group/repo"},
  ]:
    response_, status = jenkins.trigger_build(body)
    assert status == 403 and response_.get_json()["reason"] == "secret_untrusted_source"
  jenkins.http.post.assert_not_called()
