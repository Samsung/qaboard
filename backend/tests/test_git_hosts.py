"""
Tests for backend/git_hosts: configuration, webhooks normalization, avatars, CI integrations.
Security properties (tokens and webhook secrets) are tested in test_security.py
"""
import json
from unittest.mock import MagicMock, patch

import pytest

from .git_payloads import gitlab_push, github_push, gitea_push, bitbucket_push


def hosts_from(env, strict=False):
  from backend.git_hosts import load_git_hosts
  return load_git_hosts(lambda key, default=None: env.get(key, default), strict=strict)


# ==========================================
# Configuration
# ==========================================

def test_defaults_are_backward_compatible():
  hosts = hosts_from({})
  assert [(h.type, h.url) for h in hosts] == [("gitlab", "https://gitlab.com"), ("github", "https://github.com")]
  assert hosts.default.url == "https://gitlab.com"

  hosts = hosts_from({"GITLAB_HOST": "http://gitlab-srv/", "QABOARD_GITLAB_HOSTS": "gitlab-alias.example.com,http://gitlab3", "QABOARD_GITHUB_HOSTS": "github.corp.example.com"})
  assert [(h.type, h.url) for h in hosts] == [
    ("gitlab", "http://gitlab-srv"), ("gitlab", "http://gitlab3"),
    ("github", "https://github.com"), ("github", "https://github.corp.example.com"),
  ]
  assert not hosts.errors
  assert hosts.default.url == "http://gitlab-srv"
  assert hosts.default.api_url == "http://gitlab-srv/api/v4"
  # Hostnames in QABOARD_GITLAB_HOSTS are other names of GITLAB_HOST, like before: same token, scheme, users
  assert hosts.find("https://gitlab-alias.example.com/group/repo") is hosts.default
  assert hosts.for_repo({"web_url": "https://gitlab-alias.example.com/group/repo"}).clone_url("group/repo") == "http://gitlab-srv/group/repo"
  assert hosts.find("https://github.corp.example.com/x").api_url == "https://github.corp.example.com/api/v3"
  assert hosts.find("github.com").api_url == "https://api.github.com"
  # Without a scheme in QABOARD_GITHUB_HOSTS, we use the repositories' scheme, like before
  ghe = lambda web_url: hosts.for_repo({"hosting_type": "github", "web_url": web_url})
  assert ghe("https://github.corp.example.com/org/repo").clone_url("org/repo") == "https://github.corp.example.com/org/repo"
  assert ghe("http://github.corp.example.com/org/repo").clone_url("org/repo") == "http://github.corp.example.com/org/repo"
  assert ghe("http://github.corp.example.com/org/repo").api_url == "http://github.corp.example.com/api/v3"
  assert hosts.for_repo({"hosting_type": "github", "host": "https://github.corp.example.com", "web_url": "http://github.corp.example.com/org/repo"}).url == "http://github.corp.example.com"
  # ...but not for github.com
  assert ghe("http://github.com/org/repo").url == "https://github.com"


def test_legacy_settings_are_normalized():
  # GITLAB_HOST without a scheme
  hosts = hosts_from({"GITLAB_HOST": "gitlab-srv", "GITLAB_ACCESS_TOKEN": "t"})
  assert (hosts.default.url, hosts.default.token, hosts.errors) == ("https://gitlab-srv", "t", [])
  # Credentials in GITLAB_HOST: used if there's no token, never shown
  hosts = hosts_from({"GITLAB_HOST": "https://user:p%40ss@gitlab.example.com:8080/"})
  assert (hosts.default.url, hosts.default.token) == ("https://gitlab.example.com:8080", "user:p@ss")
  assert "p@ss" not in json.dumps(hosts.public())
  hosts = hosts_from({"GITLAB_HOST": "https://user:pass@gitlab.example.com", "GITLAB_ACCESS_TOKEN": "t"})
  assert (hosts.default.url, hosts.default.token) == ("https://gitlab.example.com", "t")


@pytest.mark.parametrize("env", [
  {"GITLAB_HOST": "ftp://gitlab.example.com"},
  {"GITLAB_HOST": "https://gitlab.example.com:port"},
  {"QABOARD_GITLAB_HOSTS": "ftp://gitlab2"},
  {"QABOARD_GIT_HOSTS": "/does/not/exist.yaml"},
  {"QABOARD_GIT_HOSTS": '[{"type": "gitlab", "url": "https://gitlab.example.com", "token_env": "GITLAB_ACCESS_TOKEN", "typo": 1}]'},
])
def test_invalid_settings_dont_stop_the_server(env):
  hosts = hosts_from({"GITLAB_ACCESS_TOKEN": "gitlab-token", **env})
  assert hosts.errors
  assert hosts.default
  # We never guess where GITLAB_ACCESS_TOKEN should go
  tokens = {h.url: h.token for h in hosts}
  if "QABOARD_GITLAB_HOSTS" in env: # like before, without GITLAB_HOST: gitlab.com
    assert tokens == {"https://gitlab.com": "gitlab-token", "https://github.com": ""}
  else:
    assert "gitlab-token" not in tokens.values()
  with pytest.raises(ValueError):
    hosts_from({"GITLAB_ACCESS_TOKEN": "gitlab-token", **env}, strict=True)


def test_gitlab_and_github_hosts_with_the_same_hostname():
  # e.g. GITLAB_HOST was a GitHub Enterprise server
  hosts = hosts_from({"GITLAB_HOST": "https://ghe.example.com", "QABOARD_GITHUB_HOSTS": "ghe.example.com", "GITHUB_ACCESS_TOKEN": "gh"})
  assert [(h.type, h.url) for h in hosts] == [("gitlab", "https://ghe.example.com"), ("github", "https://github.com"), ("github", "https://ghe.example.com")]
  github = hosts.for_repo({"hosting_type": "github", "web_url": "https://ghe.example.com/org/repo"})
  assert (github.type, github.token) == ("github", "gh")
  assert hosts.find("https://ghe.example.com/org/repo", "github") is github
  assert hosts.for_repo({"web_url": "https://ghe.example.com/org/repo"}) is hosts.default


def test_stored_hosts_that_are_not_configured_anymore():
  # e.g. the migration that describes hosts ran without GITLAB_HOST: it wrote gitlab.com
  hosts = hosts_from({"GITLAB_HOST": "http://gitlab-srv"})
  git = {"hosting_type": "gitlab", "host": "https://gitlab.com", "web_url": "http://gitlab-srv/group/repo"}
  assert hosts.for_repo(git) is hosts.default
  assert hosts.for_repo({**git, "web_url": "http://unknown-alias/group/repo"}) is hosts.default


def test_repositories_on_unknown_hosts_are_not_cloned_from_the_implicit_gitlab_com():
  from backend.git_hosts import UntrustedHost
  # e.g. a demo project whose qaboard.yaml says project.url: https://git.kitefin.example/kitefin/camera-isp:
  # without hosts configured, we used to clone gitlab.com/kitefin/camera-isp, someone else's repository (or nothing)
  hosts = hosts_from({})
  assert hosts.implicit_default
  with pytest.raises(UntrustedHost):
    hosts.for_repo({}, "https://git.kitefin.example/kitefin/camera-isp")
  with pytest.raises(UntrustedHost):
    hosts.for_repo({"web_url": "https://git.kitefin.example/kitefin/camera-isp"})
  with pytest.raises(UntrustedHost):
    hosts.for_repo({}, "git@git.kitefin.example:kitefin/camera-isp.git")
  assert hosts.for_repo({}, "https://gitlab.com/a/b").url == "https://gitlab.com"
  assert hosts.for_repo({}, "git@github.com:a/b.git").url == "https://github.com"
  # what we know nothing about, or that is not a URL, still defaults to gitlab.com
  assert hosts.for_repo({}) is hosts.default
  assert hosts.for_repo({}, "a/b") is hosts.default
  # Admins who set GITLAB_HOST keep the fallback (aliases, renamed servers...)
  hosts = hosts_from({"GITLAB_HOST": "http://gitlab-srv"})
  assert not hosts.implicit_default
  assert hosts.for_repo({}, "https://unknown-alias/group/repo") is hosts.default


def test_server_tokens_only_come_from_the_environment(monkeypatch):
  import qaboard.site_config as site_config
  from backend.git_hosts import load_git_hosts
  for name in ("GITLAB_HOST", "GITLAB_ACCESS_TOKEN", "GITHUB_ACCESS_TOKEN", "QABOARD_GIT_HOSTS", "QABOARD_WEBHOOK_SECRET", "QABOARD_AVATAR_URL", "QABOARD_GITLAB_HOSTS", "QABOARD_GITHUB_HOSTS"):
    monkeypatch.delenv(name, raising=False)
  # e.g. QA_SECRETS has the CI's token, for the CLI
  monkeypatch.setattr(site_config, "secrets", {"GITLAB_ACCESS_TOKEN": "ci-token", "GITLAB_HOST": "https://gitlab-for-the-cli"})
  monkeypatch.setattr(site_config, "_site_defaults", {"GITLAB_HOST": "https://gitlab.example.com", "GITHUB_ACCESS_TOKEN": "site-token", "QABOARD_AVATAR_URL": "https://avatars/{user_name}.jpg"})
  hosts = load_git_hosts()
  assert (hosts.default.url, hosts.default.token, hosts.default.user_avatar_url) == ("https://gitlab.example.com", "", "https://avatars/{username}.jpg")
  assert hosts.find("github.com").token == ""
  monkeypatch.setenv("GITLAB_ACCESS_TOKEN", "server-token")
  monkeypatch.setenv("QABOARD_GIT_HOSTS", '[{"type": "gitea", "url": "https://codeberg.org", "token_env": "GITEA_TOKEN"}]')
  monkeypatch.setitem(site_config._site_defaults, "GITEA_TOKEN", "site-token")
  monkeypatch.setenv("GITEA_TOKEN", "gitea-token")
  hosts = load_git_hosts()
  assert hosts.default.token == "server-token"
  assert hosts.find("codeberg.org").token == "gitea-token"


def test_configured_hosts(tmp_path):
  config = [
    {"type": "github", "url": "https://github.com", "token": "gh"},
    {"type": "forgejo", "url": "https://codeberg.org", "name": "Codeberg"},
    {"type": "gitlab", "url": "https://gitlab.example.com", "hostnames": ["gitlab-srv", "git@gitlab-alias"]},
    {"type": "generic", "url": "https://git.example.com"},
  ]
  hosts = hosts_from({"QABOARD_GIT_HOSTS": json.dumps(config)})
  # Without GITLAB_HOST, the first host is the default, and we don't add gitlab.com
  assert hosts.default.url == "https://github.com"
  assert [h.url for h in hosts] == ["https://github.com", "https://codeberg.org", "https://gitlab.example.com", "https://git.example.com"]
  assert hosts.public()[1] == {"type": "gitea", "url": "https://codeberg.org", "name": "Codeberg"}
  assert hosts.find("http://gitlab-srv/group/repo").url == "https://gitlab.example.com"
  assert hosts.find("git@gitlab-alias:group/repo.git").url == "https://gitlab.example.com"
  assert hosts.find("https://gitlab-srv/group/repo", type="github") is None
  assert hosts.find("https://codeberg.org/x/y", type="forgejo").type == "gitea"
  assert hosts.find("https://unknown.example.com/x") is None

  # GITLAB_HOST stays the default
  hosts = hosts_from({"QABOARD_GIT_HOSTS": json.dumps(config), "GITLAB_HOST": "https://gitlab.example.com", "GITLAB_ACCESS_TOKEN": "gl"})
  assert hosts.default.url == "https://gitlab.example.com"
  assert hosts.default.token == "gl"
  assert len(hosts.hosts) == 4

  # From a file
  path = tmp_path / "git-hosts.yaml"
  path.write_text("- type: gitea\n  url: https://gitea.example.com\n  webhook_secret_env: GITEA_SECRET\n")
  hosts = hosts_from({"QABOARD_GIT_HOSTS": str(path), "GITEA_SECRET": "s", "QABOARD_WEBHOOK_SECRET": "global"})
  assert hosts.default.url == "https://gitea.example.com"
  assert hosts.default.webhook_secret == "s"
  assert hosts.find("github.com").webhook_secret == "global"


@pytest.mark.parametrize("config", [
  '{"type": "github"}', '[{"type": "svn", "url": "https://svn.example.com"}]', '[{"type": "github"}]',
  '[{"type": "github", "url": "ftp://github.com"}]', '[{"type": "github", "url": "https://user:pass@github.com"}]',
  '[{"type": "github", "url": "https://github.com", "unknown_option": 1}]',
])
def test_invalid_configurations(config):
  with pytest.raises(ValueError):
    hosts_from({"QABOARD_GIT_HOSTS": config}, strict=True)
  # The server still starts (and migrations run), but refuses webhooks
  assert hosts_from({"QABOARD_GIT_HOSTS": config}).errors


def test_hostname_of():
  from backend.git_hosts.base import hostname_of
  assert hostname_of("https://GitLab.example.com:8080/group/repo") == "gitlab.example.com"
  assert hostname_of("git@github.com:org/repo.git") == "github.com"
  assert hostname_of("ssh://git@gitlab-srv:2222/x/y") == "gitlab-srv"
  assert hostname_of("gitlab-srv:8080") == "gitlab-srv"
  assert hostname_of("gitlab-srv") == "gitlab-srv"
  assert hostname_of(None) is None
  assert hostname_of("") is None


def test_hosts_of_repositories():
  hosts = hosts_from({"GITLAB_HOST": "https://gitlab.example.com", "QABOARD_GIT_HOSTS": json.dumps([{"type": "gitea", "url": "https://codeberg.org"}])})
  host = lambda git, project_url=None: hosts.for_repo(git, project_url).url
  # Migrated data
  assert host({"hosting_type": "github", "host": "https://github.com", "web_url": "https://github.com/a/b"}) == "https://github.com"
  # Older data
  assert host({"hosting_type": "github", "web_url": "https://github.com/a/b"}) == "https://github.com"
  assert host({"web_url": "https://codeberg.org/a/b"}) == "https://codeberg.org"
  assert host({"web_url": "https://gitlab-alias/a/b"}) == "https://gitlab.example.com"
  assert host({}) == "https://gitlab.example.com"
  assert host(None) == "https://gitlab.example.com"
  assert host({"hosting_type": "github"}) == "https://github.com"
  # Projects created by the CLI, with project.url in qaboard.yaml
  assert host({"path_with_namespace": "a/b"}, "git@codeberg.org:a/b.git") == "https://codeberg.org"
  with pytest.raises(ValueError):
    hosts.for_repo({"hosting_type": "bitbucket"})

  assert hosts.describe({"web_url": "https://codeberg.org/a/b"}) == {"web_url": "https://codeberg.org/a/b", "hosting_type": "gitea", "host": "https://codeberg.org"}
  assert hosts.describe({"hosting_type": "github", "web_url": "https://unknown/a/b"}) == {"hosting_type": "github", "web_url": "https://unknown/a/b"}


# ==========================================
# Push webhooks
# ==========================================

def test_gitlab_push():
  from backend.git_hosts import GitLabHost
  payload = gitlab_push()
  push = GitLabHost.parse_push(payload, {})
  assert push["ref"] == "refs/heads/feature/x"
  assert push["checkout_sha"] == payload["checkout_sha"]
  # we keep all of GitLab's fields
  assert push["project"] == payload["project"]
  assert {"name": "Jane Doe", "email": "jane@example.com"} in push["committers"]
  assert {"name": "John Smith", "username": "jsmith", "email": "john@example.com", "avatar_url": payload["user_avatar"]} in push["committers"]
  assert GitLabHost.parse_push({**payload, "object_kind": "merge_request"}, {}) is None
  assert GitLabHost("https://gitlab.example.com").describe(push["project"])["hosting_type"] == "gitlab"


SAME_SHAPE = {"path_with_namespace", "web_url", "name", "description", "avatar_url", "default_branch", "namespace"}

def test_github_push():
  from backend.git_hosts import GitHubHost
  push = GitHubHost.parse_push(github_push(), {"X-GitHub-Event": "push"})
  assert push["ref"] == "refs/heads/main"
  assert push["checkout_sha"] == "6113728f27ae82c7b1a177c8d03f9e96e0adf246"
  assert SAME_SHAPE <= set(push["project"])
  assert push["project"]["path_with_namespace"] == "org/repo"
  assert push["project"]["web_url"] == "https://github.com/org/repo"
  assert push["project"]["default_branch"] == "main"
  assert push["project"]["avatar_url"] == "https://avatars.githubusercontent.com/u/1?v=4"
  # the sender's avatar
  assert {"name": "The Octocat", "email": "octocat@github.com", "username": "octocat", "avatar_url": "https://avatars.githubusercontent.com/u/583231?v=4"} in push["committers"]
  assert GitHubHost.parse_push(github_push(), {"X-GitHub-Event": "ping"}) is None
  deleted = {**github_push(), "deleted": True, "after": "0" * 40}
  assert GitHubHost.parse_push(deleted, {})["checkout_sha"] is None


def test_gitea_push():
  from backend.git_hosts import GiteaHost
  push = GiteaHost.parse_push(gitea_push(), {"X-Gitea-Event": "push"})
  assert SAME_SHAPE <= set(push["project"])
  assert push["project"]["web_url"] == "https://codeberg.org/org/repo"
  assert push["project"]["avatar_url"] == "https://codeberg.org/avatars/1"
  assert push["checkout_sha"] == "bffeb74224043ba2feb48d137756c8a9331c449a"
  assert {"name": "Gitea User", "email": "gitea@example.com", "username": "gitea", "avatar_url": "https://codeberg.org/avatars/2"} in push["committers"]
  assert GiteaHost.parse_push(gitea_push(), {"X-Forgejo-Event": "issues"}) is None
  assert GiteaHost.parse_push({**gitea_push(), "after": "0" * 40}, {})["checkout_sha"] is None


def test_bitbucket_push():
  from backend.git_hosts import BitbucketHost
  push = BitbucketHost.parse_push(bitbucket_push(), {"X-Event-Key": "repo:push"})
  assert SAME_SHAPE <= set(push["project"])
  assert push["ref"] == "refs/heads/main"
  assert push["checkout_sha"] == "709d658dc5b6d6afcd46049c2f332ee3f515a67d"
  assert push["project"]["web_url"] == "https://bitbucket.org/workspace/repo"
  assert push["project"]["namespace"] == "workspace"
  assert {"name": "Emma", "email": "emma@example.com", "username": "emma", "avatar_url": None} in push["committers"]
  assert BitbucketHost.parse_push(bitbucket_push(), {"X-Event-Key": "pullrequest:created"}) is None
  deleted = bitbucket_push()
  deleted["push"]["changes"][0]["new"] = None
  assert BitbucketHost.parse_push(deleted, {})["checkout_sha"] is None


def test_branch_from_ref():
  from backend.git_hosts.base import branch_from_ref
  assert branch_from_ref("refs/heads/feature/x") == "feature/x"
  assert branch_from_ref("refs/tags/v1.0") == "v1.0"


# ==========================================
# Avatars
# ==========================================

class FakeRedis:
  def __init__(self):
    self.hashes = {}
  def hmget(self, key, fields):
    return [self.hashes.get(key, {}).get(f) for f in fields]
  def hset(self, key, mapping):
    self.hashes.setdefault(key, {}).update({k: v.encode() for k, v in mapping.items()})
  def hgetall(self, key):
    return {k.encode(): v for k, v in self.hashes.get(key, {}).items()}


@pytest.fixture
def committers(monkeypatch):
  from backend.git_hosts import committers
  monkeypatch.setattr(committers, "redis_client", FakeRedis())
  monkeypatch.setattr(committers, "_committers", {})
  return committers


def test_committers_are_shared_between_workers(committers, monkeypatch):
  committers.remember([{"name": "The Octocat", "username": "octocat", "email": "[REDACTED]"}], host_url="https://github.com")
  assert committers.lookup("the octocat") == {"username": "octocat", "host": "https://github.com"}
  # another worker
  monkeypatch.setattr(committers, "_committers", {})
  monkeypatch.setattr(committers, "_loaded_at", -float("inf"))
  assert committers.lookup("The Octocat") == {"username": "octocat", "host": "https://github.com"}
  # the CLI can't overwrite what webhooks told us
  committers.remember([{"name": "The Octocat", "username": "evil", "email": "octocat@github.com"}], overwrite=False)
  assert committers.lookup("The Octocat") == {"username": "octocat", "host": "https://github.com", "email": "octocat@github.com"}


def test_avatars(committers):
  from backend.git_hosts import GitHubHost, GiteaHost, GitHost
  from backend.git_hosts.base import gravatar_url
  github = GitHubHost("https://github.com")
  assert github.avatar_url("Unknown") == ""
  assert github.avatar_url("Octocat", {"username": "octocat", "host": "https://github.com"}) == "https://github.com/octocat.png"
  assert github.avatar_url("Octocat", {"username": "octocat", "host": "https://github.com", "avatar_url": "https://avatars/1"}) == "https://avatars/1"
  # usernames from other hosts mean nothing here
  assert github.avatar_url("Octocat", {"username": "octocat", "host": "https://codeberg.org", "email": "o@example.com"}) == gravatar_url("o@example.com")
  assert GiteaHost("https://codeberg.org").avatar_url("x", {"username": "x", "host": "https://codeberg.org"}) == "https://codeberg.org/user/avatar/x/-1"
  assert GitHost("https://git.example.com", user_avatar_url="https://avatars.example.com/{username}.jpg").avatar_url("x", {"username": "x", "host": "https://git.example.com"}) == "https://avatars.example.com/x.jpg"
  assert gravatar_url(" O@Example.com") == gravatar_url("o@example.com")


def test_gitlab_avatars(committers, monkeypatch):
  from backend.git_hosts import gitlab, GitLabHost
  users = {
    "jane doe": {"username": "jdoe", "avatar_url": "https://gitlab.example.com/uploads/jdoe.png"},
    "john smith": {"username": "jsmith", "avatar_url": "https://www.gravatar.com/avatar/123", "identities": [{"extern_uid": "cn=jsmith,ou=users"}]},
    "guest user": {"username": "guest", "avatar_url": "https://www.gravatar.com/avatar/456", "identities": [{"extern_uid": "cn=guest,ou=guests"}]},
  }
  fetch = MagicMock(return_value=users)
  monkeypatch.setattr(gitlab, "gitlab_users", fetch)
  host = GitLabHost("https://gitlab.example.com", token="t", user_avatar_url="https://avatars.example.com/{username}.jpg")
  assert host.avatar_url("Jane Doe") == "https://gitlab.example.com/uploads/jdoe.png"
  assert host.avatar_url("John Smith") == "https://avatars.example.com/jsmith.jpg"
  assert host.avatar_url("Guest User") == "https://www.gravatar.com/avatar/456"
  assert host.avatar_url("Nobody", {"email": "nobody@example.com"}).startswith("https://www.gravatar.com/avatar/")
  # once per name (gitlab_users is cached)
  assert host.avatar_url("Jane Doe") == "https://gitlab.example.com/uploads/jdoe.png"
  assert fetch.call_count == 4
  # Without a token we don't call GitLab
  assert GitLabHost("https://gitlab.example.com").avatar_url("Jane Doe") == ""
  # If GitLab is down, we don't retry for every commit
  fetch.side_effect = ConnectionError("down")
  host = GitLabHost("https://gitlab.example.com", token="t")
  assert host.avatar_url("Jane Doe") == ""
  assert host.avatar_url("John Smith") == ""
  assert fetch.call_count == 5


def test_committer_avatar_url(committers, monkeypatch):
  import backend.git_hosts as git_hosts
  monkeypatch.setattr(git_hosts, "git_hosts", hosts_from({}))
  committers.remember([{"name": "The Octocat", "username": "octocat"}], host_url="https://github.com")
  github_project = {"hosting_type": "github", "host": "https://github.com", "web_url": "https://github.com/org/repo"}
  assert git_hosts.committer_avatar_url("The Octocat", github_project) == "https://github.com/octocat.png"
  assert git_hosts.committer_avatar_url("The Octocat", {"hosting_type": "github", "web_url": "https://unknown/org/repo"}) == ""
  assert git_hosts.committer_avatar_url(None, github_project) == ""


# ==========================================
# CI integrations
# ==========================================


class FakeProjects:
  """Stands for the Project model: Project.query.filter(Project.id == id).one_or_none()"""
  def __init__(self, projects=None):
    from types import SimpleNamespace
    self.projects = {id: SimpleNamespace(id=id, id_git="/".join(id.split("/")[:2]), data=data) for id, data in (projects or {}).items()}
    fake = self
    class Column:
      def __eq__(self, value):
        return value
    self.id = Column()
    self.data = Column()
    class Query:
      def filter(self, project_id):
        return SimpleNamespace(one_or_none=lambda: fake.projects.get(project_id))
    self.query = Query()


GITHUB_PROJECT = {
  "git": {"hosting_type": "github", "host": "https://github.com", "path_with_namespace": "org/repo", "web_url": "https://github.com/org/repo"},
  "qatools_config": {"integrations": [
    {"text": "Docs", "href": "https://example.com"},
    {"text": "CI", "sub": [
      {"text": "Benchmark", "githubActions": {"workflow": "bench.yml", "inputs": {"commit": "${commit.id}"}}},
      {"text": "Nightly", "githubActions": {"workflow": "nightly-${branch}.yml", "ref": "main"}},
    ]},
  ]},
}


@pytest.fixture
def integrations(monkeypatch, tmp_path):
  """Loads the real backend/api/integrations.py"""
  import sys
  import types
  import importlib.util
  from pathlib import Path
  monkeypatch.setenv("QABOARD_DATA_DIR", str(tmp_path))
  monkeypatch.setitem(sys.modules, "backend.config", types.SimpleNamespace(qaboard_data_dir=tmp_path))
  path = Path(__file__).parent.parent / "backend" / "api" / "integrations.py"
  spec = importlib.util.spec_from_file_location("backend.api._integrations_under_test", path)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  module.git_hosts = hosts_from({"GITHUB_ACCESS_TOKEN": "gh", "GITLAB_HOST": "https://gitlab.example.com"})
  module.time = MagicMock() # no sleeping
  module.time.time.return_value = 1000.0
  module.Project = FakeProjects({
    "org/repo": GITHUB_PROJECT,
    "org/repo/sub": GITHUB_PROJECT, # subprojects share the repository's git data
    "secret": GITHUB_PROJECT,
    "group/gitlab-repo": {"git": {"path_with_namespace": "group/gitlab-repo", "web_url": "https://gitlab.example.com/group/gitlab-repo"}, "qatools_config": {
      "integrations": [*GITHUB_PROJECT["qatools_config"]["integrations"], {"text": "Deploy", "gitlabCI": {"job_name": "deploy"}}],
    }},
  })
  module.can = lambda permission, project: project != "secret"
  module.setting = MagicMock(side_effect=lambda key: {"ingest.auth": "off", "auth.allowed_origins": [], "jenkins.anonymous_jobs": [], "jenkins.build_token": None}[key])
  module.audit = MagicMock()
  module.db_session = MagicMock()
  # Without a user, only the Jenkins jobs the projects' qaboard.yaml list can be started
  declared = {"runners": {"jenkins": {"build_url": "http://jenkins/job/x/"}}, "integrations": [{"text": "Build", "jenkins": {"build_url": "http://jenkins:8080/job/${project_name}"}}]}
  module.db_session.query.return_value.all.return_value = [({"qatools_config": declared},), (None,), ({"qatools_config": {"runners": "invalid"}},)]
  return module


def response(status_code=200, json_data=None):
  r = MagicMock(status_code=status_code, ok=status_code < 400, headers={})
  r.json.return_value = json_data
  r.content = json.dumps(json_data).encode()
  return r


def call(integrations, dummy_app, handler, params):
  with dummy_app.test_request_context("/api/v1/github/workflow", method="POST", json=params):
    result = getattr(integrations, handler)()
  return result if isinstance(result, tuple) else (result, result.status_code)


RUN = {"id": 42, "status": "completed", "conclusion": "success", "html_url": "https://github.com/org/repo/actions/runs/42", "name": "Benchmark"}

def test_workflow_run_status(integrations):
  status = lambda **run: integrations.workflow_run_status({**RUN, **run})["status"]
  assert integrations.workflow_run_status(None) == {"status": "manual"}
  assert integrations.workflow_run_status(RUN)["web_url"] == RUN["html_url"]
  assert status() == "success"
  assert status(conclusion="failure") == "failed"
  assert status(conclusion="timed_out") == "failed"
  assert status(conclusion="cancelled") == "canceled"
  assert status(conclusion="skipped") == "skipped"
  assert status(status="in_progress", conclusion=None) == "running"
  assert status(status="queued", conclusion=None) == "pending"


def test_matches_template(integrations):
  matches = integrations.matches_template
  assert matches("bench.yml", "bench.yml")
  assert not matches("bench.yml", "deploy.yml")
  assert matches("${commit.id}", "abc")
  assert matches("nightly-${project}.yml", "nightly-org/repo.yml")
  assert not matches("nightly-${project}.yml", "deploy.yml")
  assert not matches("a${x}b${y}c", "ac")
  assert matches("a${x}b${y}c", "abc")
  assert matches(12345, "12345") and matches("12345", 12345)
  assert not matches("x", None) and not matches("${x", "x")
  # linear, whatever qaboard.yaml says
  import time
  start = time.monotonic()
  assert not matches("${a}x" * 5000 + "y", "x" * 100_000)
  assert time.monotonic() - start < 2


def test_github_workflow_status(integrations, dummy_app, monkeypatch):
  github = integrations.git_hosts.find("github.com")
  api = MagicMock(return_value=response(json_data={"workflow_runs": [RUN]}))
  monkeypatch.setattr(github, "api", api)
  params = {"project": "org/repo/sub", "host": "https://github.com", "repo": "org/repo", "workflow": "bench.yml", "commit_id": "abc"}
  data = call(integrations, dummy_app, "github_workflow_run", params)[0].get_json()
  assert data["status"] == "success" and data["id"] == 42
  api.assert_called_once_with("GET", "/repos/org/repo/actions/workflows/bench.yml/runs", params={"head_sha": "abc", "per_page": 1})

  # The run we started, that we didn't find yet: on its branch, not by commit
  api.reset_mock()
  data = call(integrations, dummy_app, "github_workflow_run", {**params, "ref": "main", "dispatched_at": "2026-10-06T12:00:00Z"})[0].get_json()
  assert data["id"] == 42
  api.assert_called_once_with("GET", "/repos/org/repo/actions/workflows/bench.yml/runs", params={"event": "workflow_dispatch", "branch": "main", "created": ">=2026-10-06T12:00:00Z", "per_page": 1})
  api.reset_mock(return_value=True)
  api.return_value = response(json_data={"workflow_runs": []})
  data = call(integrations, dummy_app, "github_workflow_run", {**params, "ref": "main", "dispatched_at": "2026-10-06T12:00:00Z"})[0].get_json()
  assert data == {"status": "pending", "dispatched_at": "2026-10-06T12:00:00Z"}
  assert call(integrations, dummy_app, "github_workflow_run", {**params, "ref": "main", "dispatched_at": "2026-10-06&x=1"})[1] == 400
  api.reset_mock()

  # Tokens are not sent to unknown hosts, and users only see the workflows of the projects they can access
  for bad in [
    {"host": "https://attacker.example.com"}, {"repo": "../../user"}, {"repo": "other/repo"}, {"project": None},
    {"project": "unknown"}, {"project": "secret"}, {"project": "group/gitlab-repo", "repo": "group/gitlab-repo"},
    {"workflow": "deploy.yml"}, {"workflow": "../../../user/repos"},
  ]:
    assert call(integrations, dummy_app, "github_workflow_run", {**params, **bad})[1] in (400, 403, 404), bad
  api.assert_not_called()


def test_github_workflow_dispatch(integrations, dummy_app, monkeypatch):
  github = integrations.git_hosts.find("github.com")
  api = MagicMock(side_effect=[response(204), response(json_data={"workflow_runs": []}), response(json_data={"workflow_runs": [{**RUN, "status": "queued", "conclusion": None}]})])
  monkeypatch.setattr(github, "api", api)
  params = {"project": "org/repo", "host": "https://github.com", "repo": "org/repo", "workflow": "bench.yml", "ref": "feature", "inputs": {"commit": "abc"}}
  data = call(integrations, dummy_app, "github_workflow_dispatch", params)[0].get_json()
  assert data["status"] == "pending" and data["id"] == 42
  method, path = api.call_args_list[0].args
  assert (method, path) == ("POST", "/repos/org/repo/actions/workflows/bench.yml/dispatches")
  assert api.call_args_list[0].kwargs["json"] == {"ref": "feature", "inputs": {"commit": "abc"}}

  # We didn't find the run: the web app sends us back when it was dispatched
  api.side_effect = None
  api.return_value = response(json_data={"workflow_runs": []})
  data = call(integrations, dummy_app, "github_workflow_dispatch", params)[0].get_json()
  assert data["status"] == "pending" and data["dispatched_at"].endswith("Z")

  # Only the workflows (inputs, refs) of the project's qaboard.yaml, on its repository, for users who can access it
  api.reset_mock()
  nightly = {**params, "workflow": "nightly-main.yml", "inputs": {}, "ref": "main"}
  for bad in [
    {"project": None}, {"project": "secret"}, {"repo": "other/repo"}, {"host": "https://attacker.example.com"},
    {"workflow": "deploy.yml"}, {"workflow": "nightly-x/../../y.yml"}, {"inputs": {"commit": "abc", "other": "x"}}, {"inputs": {}}, {"inputs": "x"},
    {"ref": None},
    {**nightly, "ref": "feature"}, {**nightly, "inputs": {"commit": "abc"}},
  ]:
    assert call(integrations, dummy_app, "github_workflow_dispatch", {**params, **bad})[1] in (400, 403), bad
  api.assert_not_called()
  assert call(integrations, dummy_app, "github_workflow_dispatch", nightly)[1] == 200
  assert api.call_args_list[0].args == ("POST", "/repos/org/repo/actions/workflows/nightly-main.yml/dispatches")


def test_gitlab_jobs(integrations, dummy_app, monkeypatch):
  gitlab = integrations.git_hosts.default
  gitlab.token = "gl"
  jobs = [{"id": 1, "name": "deploy", "status": "success"}, {"id": 3, "name": "deploy", "status": "manual"}, {"id": 2, "name": "test"}]
  api = MagicMock(side_effect=lambda *args, **kwargs: next(responses))
  monkeypatch.setattr(gitlab, "api", api)
  params = {"project": "group/gitlab-repo", "gitlab_host": "https://gitlab.example.com", "project_id": "group/gitlab-repo", "commit_id": "abc", "job_name": "deploy"}
  for gitlab_host in ["https://gitlab.example.com", "https://gitlab.com", None]:
    # The project says where its repository is, not the client
    responses = iter([response(json_data={"last_pipeline": {"id": 7}}), response(json_data=jobs), response(json_data={"id": 3, "status": "pending"})])
    with dummy_app.test_request_context("/api/v1/gitlab/job/play", method="POST", json={**params, "gitlab_host": gitlab_host}):
      content, status = integrations.gitlab_play_manual_job()
    assert status == 200
    assert api.call_args_list[-1].args == ("POST", "/projects/group%2Fgitlab-repo/jobs/3/play")
  # The status of the job we played
  responses = iter([response(json_data={"id": 3, "status": "running"})])
  with dummy_app.test_request_context("/api/v1/gitlab/job", method="POST", json={**params, "job_id": 3}):
    content, status = integrations.gitlab_job()
  assert status == 200 and json.loads(content)["status"] == "running"
  assert api.call_args_list[-1].args == ("GET", "/projects/group%2Fgitlab-repo/jobs/3")

  # The token only goes to the configured host, for the repositories of the projects users can access
  assert gitlab.url == "https://gitlab.example.com"
  github = integrations.git_hosts.find("github.com")
  monkeypatch.setattr(github, "api", MagicMock())
  api.reset_mock()
  for bad in [
    {"project": None}, {"project": "unknown"}, {"project": "secret"}, {"project_id": "other/repo"}, {"project_id": None},
    {"project": "org/repo", "project_id": "org/repo"}, # on GitHub
  ]:
    for handler in ("gitlab_play_manual_job", "gitlab_job"):
      with dummy_app.test_request_context("/api/v1/gitlab/job/play", method="POST", json={**params, **bad}):
        _, status = getattr(integrations, handler)()
      assert status in (400, 403, 404), (handler, bad)
  api.assert_not_called()
  github.api.assert_not_called()


def test_gitlab_jobs_played_are_listed_in_qaboard_yaml(integrations, dummy_app, monkeypatch):
  """The server's token only plays the jobs a qaboard.yaml lists: the project's, or the commit's (branches' own integrations)"""
  from types import SimpleNamespace
  gitlab = integrations.git_hosts.default
  gitlab.token = "gl"
  jobs = [{"id": 3, "name": "deploy", "status": "manual"}, {"id": 4, "name": "release-prod", "status": "manual"}, {"id": 5, "name": "bench-night"}]
  api = MagicMock(side_effect=lambda *args, **kwargs: next(responses))
  monkeypatch.setattr(gitlab, "api", api)
  commits = {}

  class FakeCommits:
    project_id = hexsha = None

    class query:
      @staticmethod
      def filter(*conditions):
        return SimpleNamespace(one_or_none=lambda: commits.get("abc"))
  monkeypatch.setattr(integrations, "CiCommit", FakeCommits)
  params = {"project": "group/gitlab-repo", "project_id": "group/gitlab-repo", "commit_id": "abc"}

  def play(job_name):
    with dummy_app.test_request_context("/api/v1/gitlab/job/play", method="POST", json={**params, "job_name": job_name}):
      return integrations.gitlab_play_manual_job()

  for job_name in ("release-prod", "bench-night", None, ["deploy"]):
    assert play(job_name)[1] == 403, job_name
  api.assert_not_called()
  # a commit's own qaboard.yaml, e.g. on a branch: a template the web app filled
  commits["abc"] = SimpleNamespace(data={"qatools_config": {"integrations": [{"text": "Bench", "sub": [{"text": "x", "gitlabCI": {"job_name": "bench-${branch}"}}]}]}}, batches=[])
  responses = iter([response(json_data={"last_pipeline": {"id": 7}}), response(json_data=jobs), response(json_data={"id": 5, "status": "pending"})])
  assert play("bench-night")[1] == 200
  assert api.call_args_list[-1].args == ("POST", "/projects/group%2Fgitlab-repo/jobs/5/play")
  api.reset_mock()
  assert play("release-prod")[1] == 403
  api.assert_not_called()


def test_recreate_artifacts_with_a_gitlab_job(integrations, monkeypatch):
  """recreate_artifacts.gitlabCI (backend/recreate_artifacts.py) starts the job of the project's own repository"""
  import sys
  from types import SimpleNamespace
  from backend import git_hosts, recreate_artifacts
  monkeypatch.setitem(sys.modules, "backend.api.integrations", integrations)
  monkeypatch.setattr(git_hosts, "git_hosts", integrations.git_hosts)
  gitlab = integrations.git_hosts.default
  gitlab.token = "gl"
  api = MagicMock(side_effect=lambda *args, **kwargs: next(responses))
  monkeypatch.setattr(gitlab, "api", api)

  def recreate(status, project="group/gitlab-repo", **git):
    data = {**integrations.Project.projects[project].data, **({"git": git} if git else {})}
    commit = SimpleNamespace(hexsha="abc", branch="main", artifacts_dir="/x", repo_artifacts_dir="/x",
                             project=SimpleNamespace(id=project, id_relative="", id_git=project, data=data))
    jobs = [{"id": 1, "name": "build", "status": "success"}, {"id": 3, "name": "build", "status": status, "web_url": "https://gitlab.example.com/-/jobs/3"}]
    nonlocal responses
    responses = iter([response(json_data={"last_pipeline": {"id": 7}}), response(json_data=jobs), response(json_data={"id": 4, "web_url": "https://gitlab.example.com/-/jobs/4"})])
    api.reset_mock()
    return recreate_artifacts.trigger({"gitlabCI": {"job_name": "build"}}, commit)

  responses = iter([])
  for status, action in (("success", "retry"), ("manual", "play")):
    recreation = recreate(status)
    assert (recreation["status"], recreation.get("web_url")) == ("triggered", "https://gitlab.example.com/-/jobs/4"), recreation
    assert api.call_args_list[-1].args == ("POST", f"/projects/group%2Fgitlab-repo/jobs/3/{action}")
  # already on its way: not started again
  assert recreate("running")["web_url"] == "https://gitlab.example.com/-/jobs/3"
  assert all(c.args[0] == "GET" for c in api.call_args_list)
  # the token never goes to a host that isn't configured, or that isn't GitLab
  assert recreate("success", project="org/repo")["status"] == "failed"
  api.assert_not_called()
  gitlab.token = ""
  assert "token" in recreate("success")["error"]


def test_jenkins_build_urls_use_the_configured_host(integrations, dummy_app, monkeypatch):
  # Jenkins answers with its configured root URL, here a FQDN, while JENKINS_AUTH and build_url use a short name
  monkeypatch.setattr(integrations, "jenkins_credentials", lambda: {"jenkins": {"user": "u", "token": "t", "crumb": "c"}})
  # a project's job: credentials go to this port too
  monkeypatch.setattr(integrations, "_declared_jenkins_jobs", {"at": float("inf"), "build_urls": {"http://jenkins:8080/job/${project.name}"}})
  queue = response(json_data={"url": "queue/item/7/", "executable": {"url": "http://jenkins.example.com:8080/job/x/12/"}})
  trigger = response(status_code=201)
  trigger.headers = {"location": "http://jenkins.example.com:8080/queue/item/7/"}
  requests = MagicMock()
  requests.post.return_value = trigger
  requests.get.return_value = queue
  monkeypatch.setattr(integrations, "requests", requests)
  data, status = call(integrations, dummy_app, "jenkins_build_trigger", {"build_url": "http://jenkins:8080/job/x", "params": {}})
  data = data.get_json()
  assert status == 200
  assert requests.get.call_args.args[0] == "http://jenkins:8080/queue/item/7/api/json"
  assert data["web_url"] == "http://jenkins:8080/job/x/12/"
  assert data["url"] == "http://jenkins:8080/queue/item/7/"

  # The web app then checks the build status with the URLs we gave
  requests.get.return_value = response(json_data={"building": False, "result": "SUCCESS"})
  result = call(integrations, dummy_app, "jenkins_build", data)
  assert result[0].get_json()["status"] == "success"
  assert requests.get.call_args.args[0] == "http://jenkins:8080/job/x/12/api/json"
  assert requests.get.call_args.kwargs["auth"].username == "u"
  # Credentials only go to the hosts in JENKINS_AUTH
  requests.get.reset_mock()
  assert call(integrations, dummy_app, "jenkins_build", {"web_url": "http://elsewhere/job/x/1/"})[1] == 403
  requests.get.assert_not_called()


def test_jenkins_build_token(integrations, dummy_app, monkeypatch):
  monkeypatch.setattr(integrations, "jenkins_credentials", lambda: {"jenkins": {"user": "u", "token": "t", "crumb": "c"}})
  trigger = response(status_code=201)
  trigger.headers = {"location": "http://jenkins/queue/item/7/"}
  requests = MagicMock()
  requests.post.return_value = trigger
  requests.get.return_value = response(json_data={"url": "queue/item/7/", "executable": {"url": "http://jenkins/job/x/12/"}})
  monkeypatch.setattr(integrations, "requests", requests)
  def sent_token(**integration):
    requests.post.reset_mock()
    data, status = call(integrations, dummy_app, "jenkins_build_trigger", {"build_url": "http://jenkins/job/x", "params": {"commit": "abc"}, **integration})
    assert status == 200
    params = requests.post.call_args.kwargs["params"]
    assert params["commit"] == "abc"
    return params.get("token")

  # The integration's token ("Trigger builds remotely" in the job's configuration)
  assert sent_token(token="job-token") == "job-token"
  # Without one, none: the Jenkins user's credentials are enough to build the job
  monkeypatch.setattr(integrations, "jenkins_build_token", lambda: None)
  assert sent_token() is None
  # ...unless the server has a default: JENKINS_BUILD_TOKEN
  monkeypatch.setattr(integrations, "jenkins_build_token", lambda: "server-token")
  assert sent_token() == "server-token"
  assert sent_token(token="job-token") == "job-token"
  # `token: null` or "" sends none, e.g. the Windows runner without a token
  assert sent_token(token=None) is None
  assert sent_token(token="") is None


def test_jenkins_build_trigger_errors(integrations, dummy_app, monkeypatch):
  monkeypatch.setattr(integrations, "jenkins_credentials", lambda: {"jenkins": {"user": "u", "token": "t", "crumb": "c"}})
  requests = MagicMock()
  monkeypatch.setattr(integrations, "requests", requests)
  job = {"property": [{"_class": "jenkins.model.BuildDiscarderProperty"}]}
  queue = response(json_data={"url": "queue/item/7/", "executable": {"url": "http://jenkins/job/x/12/"}})
  requests.get.side_effect = lambda url, **kwargs: response(json_data=job) if url == "http://jenkins/job/x/api/json" else queue
  def jenkins(status_code, text="", location=None):
    r = response(status_code=status_code)
    r.text = text
    if location:
      r.headers = {"location": location}
    return r

  # Jobs without parameters don't accept buildWithParameters, and Jenkins only tells admins why
  oops = "<html><h2>Oops!</h2><p>A problem occurred while processing the request.</p></html>"
  requests.post.side_effect = [jenkins(500, oops), jenkins(201, location="http://jenkins/queue/item/7/")]
  data, status = call(integrations, dummy_app, "jenkins_build_trigger", {"build_url": "http://jenkins/job/x/", "params": None})
  assert status == 200
  assert [c.args[0] for c in requests.post.call_args_list] == ["http://jenkins/job/x/buildWithParameters", "http://jenkins/job/x/build"]
  assert all(c.kwargs["allow_redirects"] is False for c in requests.post.call_args_list)
  # Jobs with parameters only get one try
  job = {"property": [{"parameterDefinitions": [{"name": "commit"}]}]}
  requests.post.reset_mock()
  requests.post.side_effect = [jenkins(500, oops)]
  data, status = call(integrations, dummy_app, "jenkins_build_trigger", {"build_url": "http://jenkins/job/x", "params": {}})
  assert status == 500
  assert "HTTP 500 from POST http://jenkins/job/x/buildWithParameters: Oops! A problem occurred" in data.get_json()["error"]
  assert requests.post.call_count == 1

  # Errors say what Jenkins said, not its whole HTML page
  for answer, expected in [
    (jenkins(403, "<html><head><style>body {}</style><title>Error 403</title></head><body>Access Denied: u is missing the Job/Build permission</body></html>"), "HTTP 403 from POST http://jenkins/job/x/buildWithParameters (check the server's user and API token in Admin → Settings → Jenkins, and that the user can build the job): Error 403 Access Denied: u is missing the Job/Build permission"),
    (jenkins(302, location="http://jenkins/login"), "redirected to http://jenkins/login"),
  ]:
    requests.post.side_effect = [answer]
    data, status = call(integrations, dummy_app, "jenkins_build_trigger", {"build_url": "http://jenkins/job/x", "params": {}})
    assert status == 500
    assert expected in data.get_json()["error"]


def test_jenkins_build_trigger_access(integrations, dummy_app, monkeypatch):
  """It uses the server's Jenkins credentials: without a user, only for the jobs that projects list"""
  from types import SimpleNamespace
  from flask import g
  monkeypatch.setattr(integrations, "jenkins_credentials", lambda: {"jenkins": {"user": "u", "token": "t", "crumb": "c"}})
  monkeypatch.setattr(integrations, "_declared_jenkins_jobs", {"at": None, "build_urls": set()})
  started = MagicMock(side_effect=lambda data: integrations.jsonify({"status": "pending"}))
  monkeypatch.setattr(integrations, "trigger_jenkins_build", started)
  checked = []
  def require_project_access(user_info, project_id, permission='runs.act'):
    checked.append((project_id, permission))
    return None if project_id != "group/other" else (integrations.jsonify({"error": "Forbidden"}), 403)
  monkeypatch.setattr(integrations, "require_project_access", require_project_access)
  def trigger(data, actor=None):
    started.reset_mock()
    with dummy_app.test_request_context("/api/v1/jenkins/build/trigger/", method="POST", json=data):
      if actor:
        g.actor = actor
      result = integrations.jenkins_build_trigger()
    response, status = result if isinstance(result, tuple) else (result, result.status_code)
    assert started.called == (status == 200)
    return response, status

  # The CLI's Windows runner, without a token (and older ones, that don't say the project)
  assert trigger({"build_url": "http://jenkins/job/x", "token": None})[1] == 200
  assert trigger({"build_url": "http://jenkins/job/x/"})[1] == 200
  assert trigger({"build_url": "http://jenkins:8080/job/camera"})[1] == 200
  response, status = trigger({"build_url": "http://jenkins/job/deploy-production"})
  assert status == 403 and "runners.jenkins.build_url" in response.get_json()["error"]
  assert trigger({"build_url": "http://jenkins/job/xyz"})[1] == 403
  # With the project: its qaboard.yaml, or the commit's
  integrations.Project.projects["group/jenkins"] = SimpleNamespace(id="group/jenkins", data={"qatools_config": {"runners": {"jenkins": {"build_url": "http://jenkins/job/windows"}}}})
  ci_commit = SimpleNamespace(data={"qatools_config": {"runners": {"jenkins": {"build_url": "http://jenkins/job/branch"}}}}, batches=[])
  monkeypatch.setattr(integrations, "CiCommit", MagicMock())
  integrations.CiCommit.query.filter.return_value.one_or_none.return_value = ci_commit
  assert trigger({"build_url": "http://jenkins/job/windows", "project": "group/jenkins"})[1] == 200
  assert trigger({"build_url": "http://jenkins/job/x", "project": "group/jenkins"})[1] == 403
  assert trigger({"build_url": "http://jenkins/job/branch", "project": "group/jenkins"})[1] == 403
  assert trigger({"build_url": "http://jenkins/job/branch", "project": "group/jenkins", "commit": "abc"})[1] == 200
  assert trigger({"build_url": "http://jenkins/job/windows", "project": "unknown"})[1] == 403
  assert not checked
  # When the server requires tokens to send results, it requires a user here too
  integrations.setting.side_effect = lambda key: {"ingest.auth": "token", "auth.allowed_origins": [], "jenkins.build_token": None}[key]
  response, status = trigger({"build_url": "http://jenkins/job/x"})
  assert status == 403 and response.get_json()["reason"] == "ingest_token_required"

  # Signed-in users and tokens: the developers of the project, any job (they are in the audit log)
  def actor(scopes=("read", "ingest", "act"), token=True, projects=None):
    return SimpleNamespace(user=SimpleNamespace(id=1, user_name="alice"), token=SimpleNamespace() if token else None,
                           has_scope=lambda scope: not token or scope in scopes, allows_project=lambda project: projects is None or project in projects)
  assert trigger({"build_url": "http://jenkins/job/deploy-production", "project": "group/repo"}, actor(token=False))[1] == 200
  assert checked[-1] == ("group/repo", "runs.act")
  assert trigger({"build_url": "http://jenkins/job/deploy-production", "project": "group/repo"}, actor(scopes=("ingest",)))[1] == 200
  assert checked[-1] == ("group/repo", "runs.ingest")
  assert trigger({"build_url": "http://jenkins/job/deploy-production"}, actor())[1] == 200
  assert integrations.audit.call_args.args[:4] == ("jenkins.build", "jenkins_job", None, "http://jenkins/job/deploy-production")
  assert trigger({"build_url": "http://jenkins/job/x", "project": "group/other"}, actor())[1] == 403
  response, status = trigger({"build_url": "http://jenkins/job/x"}, actor(scopes=("read",)))
  assert status == 403 and response.get_json()["reason"] == "missing_scope"
  response, status = trigger({"build_url": "http://jenkins/job/x", "project": "group/repo"}, actor(projects=["group/jenkins"]))
  assert status == 403 and response.get_json()["reason"] == "token_project"


def test_jenkins_build_trigger_only_sends_credentials_to_jenkins(integrations, dummy_app, monkeypatch):
  """Signed-in users can start any job of the Jenkins servers, but not send the credentials to other services of their hosts"""
  from types import SimpleNamespace
  monkeypatch.setattr(integrations, "jenkins_credentials", lambda: {"jenkins": {"user": "u", "token": "t", "crumb": "c"}})
  monkeypatch.setattr(integrations, "_declared_jenkins_jobs", {"at": float("inf"), "build_urls": {"https://jenkins:8443/job/${project.name}"}})
  monkeypatch.setattr(integrations.time, "sleep", lambda seconds: None)
  trigger = response(status_code=201)
  trigger.headers = {"location": "http://jenkins/queue/item/7/"}
  requests = MagicMock()
  requests.post.return_value = trigger
  requests.get.return_value = response(json_data={"url": "queue/item/7/", "executable": {"url": "http://jenkins/job/x/12/"}})
  monkeypatch.setattr(integrations, "requests", requests)
  def start(build_url, **data):
    requests.post.reset_mock()
    with dummy_app.test_request_context("/api/v1/jenkins/build/trigger/", method="POST"):
      result = integrations.trigger_jenkins_build({"build_url": build_url, **data})
    status = result[1] if isinstance(result, tuple) else 200
    assert requests.post.called == (status == 200)
    return status

  # the default ports of http(s), and the scheme and port of the projects' jobs (templated job names keep working)
  assert start("http://jenkins/job/anything") == 200
  assert start("https://jenkins/job/anything") == 200
  assert start("https://jenkins:8443/job/camera") == 200
  # not other ports or schemes, nor URLs with credentials
  for build_url in ["http://jenkins:8443/job/x", "https://jenkins:6379/job/x", "http://jenkins:22/job/x",
                    "ftp://jenkins/job/x", "http://user:pass@jenkins/job/x", "file://jenkins/etc/passwd"]:
    assert start(build_url) == 403, build_url
  assert start(["http://jenkins/job/x"]) == 400
  # the jobs of the project's qaboard.yaml, e.g. with a templated port
  integrations.Project.projects["group/ports"] = SimpleNamespace(id="group/ports", data={"qatools_config": {"runners": {"jenkins": {"build_url": "http://jenkins:${port}/job/x"}}}})
  assert start("http://jenkins:8080/job/x", project="group/ports") == 200
  assert start("http://jenkins:8080/job/x") == 403
  # recreate_artifacts' jobs come from the project's qaboard.yaml
  with dummy_app.test_request_context("/"):
    result = integrations.trigger_jenkins_build({"build_url": "http://jenkins:8080/job/x"}, declared=True)
  assert not isinstance(result, tuple)
  with dummy_app.test_request_context("/"):
    assert integrations.trigger_jenkins_build({"build_url": "ftp://jenkins/job/x"}, declared=True)[1] == 403


def test_jenkins_build_trigger_only_starts_jobs(integrations, dummy_app, monkeypatch):
  """The credentials go to the job's /buildWithParameters: not to other Jenkins endpoints, e.g. its script console"""
  from types import SimpleNamespace
  monkeypatch.setattr(integrations, "jenkins_credentials", lambda: {"jenkins": {"user": "u", "token": "t", "crumb": "c"}})
  monkeypatch.setattr(integrations, "_declared_jenkins_jobs", {"at": float("inf"), "build_urls": {"https://jenkins/ci/job/${project.name}", "https://jenkins/${x}/job/y"}})
  monkeypatch.setattr(integrations.time, "sleep", lambda seconds: None)
  trigger = response(status_code=201)
  trigger.headers = {"location": "http://jenkins/queue/item/7/"}
  requests = MagicMock()
  requests.post.return_value = trigger
  requests.get.return_value = response(json_data={"url": "queue/item/7/", "executable": {"url": "http://jenkins/job/x/12/"}})
  monkeypatch.setattr(integrations, "requests", requests)
  def start(build_url, **data):
    requests.post.reset_mock()
    with dummy_app.test_request_context("/api/v1/jenkins/build/trigger/", method="POST"):
      result = integrations.trigger_jenkins_build({"build_url": build_url, **data})
    status = result[1] if isinstance(result, tuple) else 200
    assert requests.post.called == (status == 200)
    return status

  for build_url in ["http://jenkins/job/x", "http://jenkins/job/x/", "http://jenkins/job/team/job/WindowsExecutor",
                    "http://jenkins/view/All/job/x", "http://jenkins/job/my%20job",
                    # under a context path that the projects' jobs use
                    "https://jenkins/ci/job/camera"]:
    assert start(build_url) == 200, build_url
  assert requests.post.call_args.args[0] == "https://jenkins/ci/job/camera/buildWithParameters"
  for build_url in ["http://jenkins/scriptText?script=println(1)//", "http://jenkins/job/x?delay=0", "http://jenkins/job/x#y",
                    "http://jenkins/job/x;y", "http://jenkins/job/x/../../scriptText", "http://jenkins/job/x/%2e%2e/%2E%2E/script",
                    "http://jenkins/job/a%2f..%2f..%2fscript", "http://jenkins/scriptText", "http://jenkins/", "http://jenkins",
                    "http://jenkins/job/", "http://jenkins/job/x/doDelete/y",
                    # a context path no project's job uses (templated ones don't count)
                    "http://jenkins/scriptText/job/x", "http://jenkins/manage/job/x", "http://jenkins/${x}/job/y"]:
    assert start(build_url) == 403, build_url
  # the project's own jobs give their context path
  integrations.Project.projects["group/context"] = SimpleNamespace(id="group/context", data={"qatools_config": {"runners": {"jenkins": {"build_url": "http://jenkins/jenkins/job/x"}}}})
  assert start("http://jenkins/jenkins/job/x", project="group/context") == 200
  assert start("http://jenkins/jenkins/job/x") == 403


def test_jenkins_build_trigger_errors_dont_show_the_token(integrations, dummy_app, monkeypatch, capsys):
  """requests' errors have the URL with its query string: the job's token, maybe the server's JENKINS_BUILD_TOKEN"""
  import requests as real_requests
  monkeypatch.setattr(integrations, "jenkins_credentials", lambda: {"jenkins": {"user": "u", "token": "t", "crumb": "c"}})
  monkeypatch.setattr(integrations, "jenkins_build_token", lambda: "SERVER-SECRET")
  requests = MagicMock()
  requests.post.side_effect = real_requests.exceptions.ConnectionError(
    "HTTPConnectionPool(host='jenkins', port=80): Max retries exceeded with url: /job/x/buildWithParameters?cause=Triggered&token=SERVER-SECRET")
  monkeypatch.setattr(integrations, "requests", requests)
  with dummy_app.test_request_context("/api/v1/jenkins/build/trigger/", method="POST"):
    result, status = integrations.trigger_jenkins_build({"build_url": "http://jenkins/job/x"}, declared=True)
    body = result.get_json()
  assert requests.post.call_args.kwargs["params"]["token"] == "SERVER-SECRET"
  assert status == 500 and body["error"] == "ERROR: When triggering job: could not reach jenkins (ConnectionError)"
  assert "SERVER-SECRET" not in capsys.readouterr().out


@pytest.mark.parametrize("handler, action, params", [
  ("gitlab_play_manual_job", "ci_jobs", {"project": "group/gitlab-repo", "commit_id": "abc", "job_name": "build"}),
  ("github_workflow_dispatch", "ci_jobs", {"project": "org/repo", "workflow": "ci.yml", "ref": "main"}),
  ("jenkins_build_trigger", "ci_jobs", {"build_url": "http://jenkins/job/x/"}),
  ("proxy_webook", "webhooks", {"url": "https://api.github.com/x"}),
])
def test_actions_the_admins_turned_off_are_refused(integrations, dummy_app, handler, action, params):
  """Before anything is read or sent (backend/server_actions.py)"""
  integrations.requests = MagicMock()
  off = lambda key: False if key == f"actions.{action}" else True  # noqa: E731
  with patch("backend.settings.setting", side_effect=off):
    result, status = call(integrations, dummy_app, handler, params)
  assert status == 403
  assert result.get_json()["reason"] == "server_action_disabled" and result.get_json()["action"] == action
  assert "administrators turned it off" in result.get_json()["error"]
  assert not integrations.requests.mock_calls and not integrations.audit.called


def test_jenkins_builds_for_recreate_artifacts_follow_the_setting(integrations, dummy_app):
  """trigger_jenkins_build is also called without the endpoint (recreate_artifacts.py)"""
  from backend.server_actions import ServerActionDisabled
  with dummy_app.test_request_context("/"), patch("backend.settings.setting", side_effect=lambda key: key != "actions.ci_jobs"):
    with pytest.raises(ServerActionDisabled):
      integrations.trigger_jenkins_build({"build_url": "http://jenkins/job/x/"}, declared=True)


def test_jenkins_build_trigger_without_waiting(integrations, dummy_app, monkeypatch):
  """The web app's `wait: false`: the queue item right away, that it follows with /jenkins/build"""
  monkeypatch.setattr(integrations, "jenkins_credentials", lambda: {"jenkins": {"user": "u", "token": "t"}})
  queued = response(status_code=201)
  # Jenkins' root URL can have another hostname: we have credentials for build_url's
  queued.headers = {"location": "http://jenkins.example.com/queue/item/7/"}
  requests = MagicMock()
  requests.post.return_value = queued
  monkeypatch.setattr(integrations, "requests", requests)
  job = {"build_url": "http://jenkins/job/x", "params": {"commit": "abc"}, "wait": False}

  data, status = call(integrations, dummy_app, "jenkins_build_trigger", job)
  assert status == 200
  assert data.get_json() == {"status": "pending", "url": "http://jenkins/queue/item/7/api/json"}
  integrations.time.sleep.assert_not_called()
  requests.get.assert_not_called()
  # it's in the audit log, like the others
  assert integrations.audit.call_args.args[0] == "jenkins.build"

  # then its status: the build's, with its page, once it started
  requests.get.side_effect = [response(json_data={"why": "In the quiet period", "buildable": False}),
                              response(json_data={"executable": {"url": "http://jenkins.example.com/job/x/12/"}}), response(json_data={"building": True})]
  data = call(integrations, dummy_app, "jenkins_build", data.get_json())[0].get_json()
  assert (data["status"], data["why"]) == ("pending", "In the quiet period")
  data = call(integrations, dummy_app, "jenkins_build", data)[0].get_json()
  assert (data["status"], data["web_url"]) == ("running", "http://jenkins/job/x/12/")

  # what Jenkins refuses (credentials, unknown jobs, parameters) is still said by the trigger
  for status_code in (400, 401, 403, 404):
    refused = response(status_code=status_code)
    refused.text = "<html><body>Refused</body></html>"
    requests.post.return_value = refused
    requests.get.side_effect = None
    requests.get.return_value = response(json_data={"property": [{"parameterDefinitions": [{"name": "commit"}]}]})
    data, status = call(integrations, dummy_app, "jenkins_build_trigger", job)
    assert status == 500 and f"HTTP {status_code}" in data.get_json()["error"]


def test_jenkins_build_trigger_waits_for_the_build_by_default(integrations, dummy_app, monkeypatch):
  """The windows runner of released versions of `qa` takes a "pending" build for one that ended, and failed"""
  monkeypatch.setattr(integrations, "jenkins_credentials", lambda: {"jenkins": {"user": "u", "token": "t"}})
  queued = response(status_code=201)
  queued.headers = {"location": "http://jenkins/queue/item/7/"}
  requests = MagicMock()
  requests.post.return_value = queued
  monkeypatch.setattr(integrations, "requests", requests)
  requests.get.side_effect = [response(json_data={"why": "In the quiet period"}), response(json_data={"executable": {"url": "http://jenkins/job/x/12/"}})]
  data, status = call(integrations, dummy_app, "jenkins_build_trigger", {"build_url": "http://jenkins/job/x"})
  assert status == 200 and data.get_json()["web_url"] == "http://jenkins/job/x/12/"


def test_jenkins_builds_still_queued(integrations, dummy_app, monkeypatch):
  """When the trigger stopped waiting before Jenkins started the build, the web app checks its queue item"""
  monkeypatch.setattr(integrations, "jenkins_credentials", lambda: {"jenkins": {"user": "u", "token": "t"}})
  monkeypatch.setattr(integrations, "time", MagicMock())
  requests = MagicMock()
  monkeypatch.setattr(integrations, "requests", requests)
  # what the trigger answered: the queue item, no build yet
  queued = {"status": "pending", "url": "http://jenkins/queue/item/7/"}

  requests.get.return_value = response(json_data={"why": "Waiting for next available executor", "buildable": True})
  data, status = call(integrations, dummy_app, "jenkins_build", queued)
  assert status == 200
  data = data.get_json()
  assert requests.get.call_args.args[0] == "http://jenkins/queue/item/7/api/json"
  # still pending, and the web app keeps checking the same URL
  assert data["status"] == "pending" and data["url"] == "http://jenkins/queue/item/7/api/json"
  assert data["why"] == "Waiting for next available executor"
  assert call(integrations, dummy_app, "jenkins_build", data)[0].get_json()["status"] == "pending"

  requests.get.return_value = response(json_data={"why": "blocked", "blocked": True})
  assert call(integrations, dummy_app, "jenkins_build", queued)[0].get_json()["status"] == "BLOCKED"
  requests.get.return_value = response(json_data={"cancelled": True, "executable": None})
  assert call(integrations, dummy_app, "jenkins_build", queued)[0].get_json()["status"] == "canceled"

  # started: its build's status, and a link to its page
  build = response(json_data={"building": True})
  requests.get.side_effect = [response(json_data={"executable": {"url": "http://jenkins/job/x/12/"}}), build]
  data = call(integrations, dummy_app, "jenkins_build", queued)[0].get_json()
  assert [c.args[0] for c in requests.get.call_args_list[-2:]] == ["http://jenkins/queue/item/7/api/json", "http://jenkins/job/x/12/api/json"]
  assert data == {"status": "running", "allow_failure": False, "web_url": "http://jenkins/job/x/12/"}

  # Jenkins names builds with its root URL: they're read on the queue's host, where the credentials go
  requests.get.side_effect = [response(json_data={"executable": {"url": "http://jenkins.example.com/job/x/12/"}}), build]
  data = call(integrations, dummy_app, "jenkins_build", queued)[0].get_json()
  assert requests.get.call_args.args[0] == "http://jenkins/job/x/12/api/json"
  assert data["web_url"] == "http://jenkins/job/x/12/"


def test_jenkins_build_statuses(integrations):
  assert integrations.jenkins_status({"building": True, "result": None}) == ("running", False)
  assert integrations.jenkins_status({"building": False, "result": "SUCCESS"}) == ("success", False)
  assert integrations.jenkins_status({"building": False, "result": "UNSTABLE"}) == ("UNSTABLE", True)
  assert integrations.jenkins_status({"building": False, "result": "FAILURE"}) == ("failed", False)
  assert integrations.jenkins_status({"building": False, "result": None}) == ("canceled", False)
  assert integrations.jenkins_status({"building": False, "result": "WHATEVER"}) == (None, False)


def test_jenkins_status_retries(integrations, monkeypatch):
  monkeypatch.setattr(integrations, "time", MagicMock())
  requests = MagicMock()
  monkeypatch.setattr(integrations, "requests", requests)
  ok = response(json_data={"building": True})
  requests.get.side_effect = [ConnectionError(), ConnectionError(), ok]
  assert integrations.jenkins_get("http://jenkins/job/x/1/api/json", {}) is ok
  requests.get.side_effect = ConnectionError()
  with pytest.raises(ConnectionError):
    integrations.jenkins_get("http://jenkins/job/x/1/api/json", {}, tries=2)
