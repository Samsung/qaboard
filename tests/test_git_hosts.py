"""
Tests for qaboard/git_hosts.py: finding the project's git host, commit statuses, CI results.
"""
import os
import sys
import json
import tempfile
import unittest
import subprocess
from pathlib import Path
from unittest.mock import patch, MagicMock


class TestGitHosts(unittest.TestCase):
  def setUp(self):
    import qaboard.git_hosts as git_hosts
    self.git_hosts = git_hosts
    self.settings = {}
    patcher = patch.object(git_hosts, 'site_config', lambda key, default=None: self.settings.get(key, default))
    patcher.start()
    self.addCleanup(patcher.stop)
    git_hosts.git_host.cache_clear()
    self.addCleanup(git_hosts.git_host.cache_clear)

  def detect(self, env, project=None):
    with patch('qaboard.config.root_qatools_config', {"project": project or {"name": "group/repo", "url": "git@gitlab.example.com:group/repo.git"}}):
      return self.git_hosts.detect_git_host(env)

  def test_urls(self):
    hostname_of, repo_path_of = self.git_hosts.hostname_of, self.git_hosts.repo_path_of
    self.assertEqual(hostname_of("git@github.com:org/repo.git"), "github.com")
    self.assertEqual(hostname_of("https://GitLab.example.com:8080/a/b"), "gitlab.example.com")
    self.assertEqual(repo_path_of("git@github.com:org/repo.git"), "org/repo")
    self.assertEqual(repo_path_of("https://gitlab.example.com:8080/a/b/c.git"), "a/b/c")
    self.assertEqual(repo_path_of("ssh://git@host:22/a/b"), "a/b")
    self.assertEqual(repo_path_of("git@gitlab.example.com:8080:svt/x"), "svt/x")

  def test_configured_hosts(self):
    hosts = [{"type": "github", "url": "https://github.example.com"}]
    # a JSON string in the environment, or a list from a site package or a YAML secrets file
    for value in (json.dumps(hosts), hosts):
      self.settings = {"QABOARD_GIT_HOSTS": value}
      self.assertEqual(self.git_hosts.configured_hosts(), hosts)
    for value in ("[not json", {"type": "github"}, 5):
      self.settings = {"QABOARD_GIT_HOSTS": value}
      self.assertEqual(self.git_hosts.configured_hosts(), [])

  def test_github_actions(self):
    self.settings = {"GITLAB_HOST": "http://gitlab.example.com", "GITLAB_ACCESS_TOKEN": "gitlab-token"}
    host = self.detect({
      "GITHUB_ACTIONS": "true", "GITHUB_SERVER_URL": "https://github.example.com", "GITHUB_API_URL": "https://github.example.com/api/v3",
      "GITHUB_REPOSITORY": "org/repo", "GITHUB_TOKEN": "gh-token",
    })
    self.assertEqual((host.type, host.url, host.api_url, host.repo, host.token), ("github", "https://github.example.com", "https://github.example.com/api/v3", "org/repo", "gh-token"))
    # GITHUB_TOKEN is not set by default
    self.settings["GITHUB_ACCESS_TOKEN"] = "pat"
    host = self.detect({"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "org/repo"})
    self.assertEqual((host.api_url, host.token), ("https://api.github.com", "pat"))

  def test_gitlab_ci(self):
    self.settings = {"GITLAB_ACCESS_TOKEN": "gitlab-token"}
    host = self.detect({"GITLAB_CI": "true", "CI_SERVER_URL": "https://gitlab.example.com", "CI_PROJECT_PATH": "group/repo"})
    self.assertEqual((host.type, host.api_url, host.repo, host.token), ("gitlab", "https://gitlab.example.com/api/v4", "group/repo", "gitlab-token"))
    # GITLAB_HOST wins, like before
    self.settings["GITLAB_HOST"] = "http://gitlab.example.com"
    host = self.detect({"GITLAB_CI": "true", "CI_SERVER_URL": "https://gitlab.example.com"})
    self.assertEqual(host.api_url, "http://gitlab.example.com/api/v4")

  def test_other_ci(self):
    # Like before, GITLAB_HOST by default
    self.settings = {"GITLAB_HOST": "http://gitlab.example.com", "GITLAB_ACCESS_TOKEN": "gitlab-token", "GITHUB_ACCESS_TOKEN": "gh-token"}
    host = self.detect({"GIT_COMMIT": "abc"})
    self.assertEqual((host.type, host.api_url, host.repo, host.token), ("gitlab", "http://gitlab.example.com/api/v4", "group/repo", "gitlab-token"))
    host = self.detect({}, project={"name": "my-name", "url": "git@github.com:org/repo.git"})
    self.assertEqual((host.type, host.api_url, host.repo, host.token), ("github", "https://api.github.com", "org/repo", "gh-token"))
    # Configured hosts
    self.settings["QABOARD_GIT_HOSTS"] = json.dumps([
      {"type": "github", "url": "https://code.example.com", "token_env": "MY_TOKEN"},
      {"type": "gitea", "url": "https://codeberg.org"},
    ])
    self.settings["MY_TOKEN"] = "my-token"
    host = self.detect({}, project={"name": "x", "url": "git@code.example.com:org/repo.git"})
    self.assertEqual((host.type, host.api_url, host.token), ("github", "https://code.example.com/api/v3", "my-token"))
    self.assertIsNone(self.detect({}, project={"name": "x", "url": "https://codeberg.org/org/repo"}))

  def test_github_token_only_goes_to_known_github_hosts(self):
    self.settings = {"GITHUB_ACCESS_TOKEN": "gh-token", "QABOARD_GITHUB_HOSTS": "github.corp.example.com"}
    detect = lambda url: self.detect({}, project={"name": "x", "url": url})
    self.assertEqual(detect("git@github.com:org/repo.git").token, "gh-token")
    self.assertEqual(detect("https://github.corp.example.com/org/repo").token, "gh-token")
    for url in ["https://github.attacker.example.com/org/repo", "git@evil-github.example.com:org/repo.git", "https://notgithub.com/org/repo"]:
      host = detect(url)
      self.assertEqual((host.type, host.token), ("github", None), url)
    # Hosts configured in QABOARD_GIT_HOSTS
    self.settings["QABOARD_GIT_HOSTS"] = json.dumps([{"type": "github", "url": "https://github-ent.example.com"}])
    self.assertEqual(detect("https://github-ent.example.com/org/repo").token, "gh-token")

  def test_tokens_are_not_sent_to_other_hosts_when_redirected(self):
    import requests
    client = self.git_hosts.GitLab("https://gitlab.example.com", "https://gitlab.example.com/api/v4", "group/repo", "token")
    session = self.git_hosts.credentials_stay_on_host("https://gitlab.example.com/api/v4/x", client.headers())
    def redirected(url):
      prepared = requests.Request('GET', url, headers={**client.headers(), "Authorization": "Bearer t", "Cookie": "a=b", "Accept": "x"}).prepare()
      response = MagicMock(request=requests.Request('GET', "https://gitlab.example.com/api/v4/x").prepare())
      session.rebuild_auth(prepared, response)
      return set(prepared.headers)
    self.assertEqual(redirected("https://other.example.com/x"), {"Accept"})
    self.assertTrue({"Private-Token", "Authorization", "Cookie"} <= redirected("https://gitlab.example.com/api/v4/y"))

  def test_github_statuses(self):
    client = self.git_hosts.GitHub("https://github.com", "https://api.github.com", "org/repo", "token")
    responses = {
      "/repos/org/repo/commits/abc/status": {"statuses": [{"context": "QA", "state": "success"}, {"context": "lint", "state": "error"}]},
      "/repos/org/repo/commits/abc/check-runs": {"check_runs": [
        {"name": "build", "status": "completed", "conclusion": "success"},
        {"name": "docs", "status": "completed", "conclusion": "skipped"},
        {"name": "test", "status": "in_progress", "conclusion": None},
        {"name": "e2e", "status": "completed", "conclusion": "cancelled"},
      ]},
    }
    with patch.object(client, 'request', lambda method, path, **kwargs: MagicMock(json=lambda: responses[path])):
      statuses = {s['name']: s['status'] for s in client.statuses("abc")}
    self.assertEqual(statuses, {"QA": "success", "lint": "failed", "build": "success", "docs": "skipped", "test": "running", "e2e": "canceled"})

  def test_merge_base(self):
    import requests
    github = self.git_hosts.GitHub("https://github.com", "https://api.github.com", "org/repo", "token")
    gitlab = self.git_hosts.GitLab("https://gitlab.com", "https://gitlab.com/api/v4", "group/sub/repo", "token")
    with patch.object(requests.Session, 'request') as request:
      request.return_value.json.return_value = {"merge_base_commit": {"sha": "base"}, "id": "base"}
      self.assertEqual([github.merge_base("mine", "main"), gitlab.merge_base("mine", "main")], ["base", "base"])
    self.assertEqual(request.call_args_list[0].args, ("GET", "https://api.github.com/repos/org/repo/compare/main...mine"))
    args, kwargs = request.call_args_list[1]
    sent = requests.Request(*args, params=kwargs["params"]).prepare().url
    self.assertEqual(sent, "https://gitlab.com/api/v4/projects/group%2Fsub%2Frepo/repository/merge_base?refs%5B%5D=mine&refs%5B%5D=main")

  def test_update_status(self):
    import requests
    github = self.git_hosts.GitHub("https://github.com", "https://api.github.com", "org/repo", "token")
    gitlab = self.git_hosts.GitLab("https://gitlab.com", "https://gitlab.com/api/v4", "group/sub/repo", "token")
    with patch.object(requests.Session, 'request') as request:
      github.update_status("abc", "failed", "QA", "https://qa/x", "3 results")
      gitlab.update_status("abc", "success", "QA", "https://qa/x", "3 results")
    (method, url), kwargs = request.call_args_list[0]
    self.assertEqual((method, url), ("POST", "https://api.github.com/repos/org/repo/statuses/abc"))
    self.assertEqual(kwargs["json"], {"state": "failure", "context": "QA", "target_url": "https://qa/x", "description": "3 results"})
    self.assertEqual(kwargs["headers"]["Authorization"], "Bearer token")
    (method, url), kwargs = request.call_args_list[1]
    self.assertEqual((method, url), ("POST", "https://gitlab.com/api/v4/projects/group%2Fsub%2Frepo/statuses/abc"))
    self.assertEqual(kwargs["params"]["state"], "success")
    self.assertEqual(kwargs["headers"], {"Private-Token": "token"})

  def test_gitlab_status_in_the_jobs_pipeline(self):
    """qaboard/gate/forges.py posts its status the same way: tests/test_gate.py has the cases"""
    import requests
    gitlab = self.git_hosts.GitLab("https://gitlab.com", "https://gitlab.com/api/v4", "group/repo", "token")
    job = {"CI_PROJECT_PATH": "group/repo", "CI_PIPELINE_ID": "7", "CI_COMMIT_SHA": "abc", "CI_COMMIT_REF_NAME": "feature"}
    def posted(**env):
      with patch.object(requests.Session, 'request') as request, patch.dict(os.environ, {**job, **env}):
        gitlab.update_status("abc", "success", "QA", "https://qa/x", "3 results")
      return request.call_args.kwargs["params"].get("pipeline_id")
    self.assertEqual(posted(), "7")
    # a fork's pipeline isn't one of the project that qaboard.yaml names
    self.assertEqual(posted(CI_PROJECT_PATH="someone/repo"), None)

  def test_a_refused_status_says_why_at_once(self):
    import requests
    host = self.git_hosts.GitLab("https://gitlab.com", "https://gitlab.com/api/v4", "group/repo", "token")
    def warned(status_code):
      answer = MagicMock(status_code=status_code, text='{"message":"403 Forbidden"}')
      error = requests.HTTPError(f"{status_code} for url", response=answer)
      with patch.object(self.git_hosts, 'git_host', lambda: host), patch.object(host, 'update_status', side_effect=error) as update, \
           patch.object(self.git_hosts.time, 'sleep'), patch.object(self.git_hosts.ui, 'warning') as warning:
        self.git_hosts.update_ci_status("success", "QA", "https://qa/x", "3 results", commit_id="abc")
      return update.call_count, warning.call_args
    count, warning = warned(403)
    self.assertEqual(count, 1)
    self.assertIn("HTTP 403", warning.args[0])
    self.assertIn("Maintainer on a protected branch", warning.kwargs["hint"])
    self.assertEqual(warned(502)[0], 3)

  def test_lastest_successful_ci_commit(self):
    client = MagicMock(token="token")
    with patch.object(self.git_hosts, 'git_host', lambda: client), patch.object(self.git_hosts, 'time') as time:
      client.statuses.return_value = [{"name": "build", "status": "success"}, {"name": "docs", "status": "skipped"}]
      self.assertEqual(self.git_hosts.lastest_successful_ci_commit("abc"), "abc")
      client.statuses.side_effect = [[{"name": "build", "status": "running"}], [{"name": "build", "status": "success"}]]
      self.assertEqual(self.git_hosts.lastest_successful_ci_commit("abc"), "abc")
      time.sleep.assert_called_once()
      # GitLab says nothing of the reference's jobs when it's asked for those on our branch
      self.assertTrue(all(call.kwargs.get('ref') is None and len(call.args) == 1 for call in client.statuses.call_args_list))
      # a manual job that the next ones wait for: only a person ends it
      client.statuses.side_effect = [[{"name": "build", "status": "running"}, {"name": "deploy", "status": "manual"}, {"name": "check", "status": "created"}],
                                     [{"name": "build", "status": "success"}, {"name": "deploy", "status": "manual"}, {"name": "check", "status": "created"}]]
      self.assertEqual(self.git_hosts.lastest_successful_ci_commit("abc"), "abc")
      self.assertEqual(time.sleep.call_count, 2)
    # Without a token we don't wait
    with patch.object(self.git_hosts, 'git_host', lambda: None):
      self.assertEqual(self.git_hosts.lastest_successful_ci_commit("abc"), "abc")

  def test_gitlab_shim(self):
    import qaboard.gitlab
    for name in ("gitlab_token", "update_gitlab_status", "lastest_successful_ci_commit", "ci_commit_statuses", "check_gitlab_token"):
      self.assertTrue(hasattr(qaboard.gitlab, name))



class TestCiEnvironment(unittest.TestCase):
  """What commit and branch `qa` sees in CI"""
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.dir = Path(tmp.name)
    (self.dir / 'qaboard.yaml').write_text(f"project:\n  name: org/repo\n  url: git@github.com:org/repo.git\nstorage: {self.dir}\n")

  def ci(self, env):
    clean_env = {k: v for k, v in os.environ.items() if not k.startswith(('GITHUB_', 'CI', 'GITLAB', 'GIT_', 'TF_BUILD'))}
    out = subprocess.run(
      [sys.executable, '-c', 'import json; from qaboard.config import commit_id, commit_branch, commit_tag; print(json.dumps([commit_id, commit_branch, commit_tag]))'],
      cwd=self.dir, env={**clean_env, "CI": "true", **env}, capture_output=True, encoding='utf-8', check=True,
    )
    return json.loads(out.stdout.strip().splitlines()[-1])

  def test_github_actions_push(self):
    env = {"GITHUB_ACTIONS": "true", "GITHUB_SHA": "abc", "GITHUB_REF": "refs/heads/feature/x", "GITHUB_REF_NAME": "feature/x", "GITHUB_HEAD_REF": "", "GITHUB_EVENT_NAME": "push"}
    self.assertEqual(self.ci(env), ["abc", "feature/x", None])

  def test_github_actions_tag(self):
    env = {"GITHUB_ACTIONS": "true", "GITHUB_SHA": "abc", "GITHUB_REF": "refs/tags/v1.0", "GITHUB_REF_NAME": "v1.0", "GITHUB_REF_TYPE": "tag", "GITHUB_HEAD_REF": ""}
    self.assertEqual(self.ci(env), ["abc", "v1.0", "v1.0"])

  def test_github_actions_pull_request(self):
    event = self.dir / 'event.json'
    event.write_text(json.dumps({"pull_request": {"head": {"sha": "head-sha"}}}))
    env = {
      "GITHUB_ACTIONS": "true", "GITHUB_SHA": "merge-sha", "GITHUB_REF": "refs/pull/3/merge", "GITHUB_REF_NAME": "3/merge",
      "GITHUB_HEAD_REF": "feature/x", "GITHUB_EVENT_NAME": "pull_request", "GITHUB_EVENT_PATH": str(event),
    }
    self.assertEqual(self.ci(env), ["head-sha", "feature/x", None])

  def test_gitlab_ci(self):
    env = {"GITLAB_CI": "true", "CI_COMMIT_SHA": "abc", "CI_COMMIT_REF_NAME": "main"}
    self.assertEqual(self.ci(env), ["abc", "main", None])

  def git(self, *args):
    return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args], cwd=self.dir, check=True, capture_output=True, encoding='utf-8').stdout.strip()

  def test_detached_checkouts(self):
    """What the CI doesn't say comes from the checkout, usually on no branch: not the commit's id as a branch"""
    self.git('init', '-q', '-b', 'feature')
    self.git('commit', '-q', '--allow-empty', '-m', 'first')
    first = self.git('rev-parse', 'HEAD')
    self.git('commit', '-q', '--allow-empty', '-m', 'second')
    second = self.git('rev-parse', 'HEAD')
    self.assertEqual(self.ci({}), [second, "feature", None])
    self.assertEqual(self.ci({"GIT_COMMIT": second}), [second, "feature", None])
    # short ids are completed
    self.assertEqual(self.ci({"GIT_COMMIT": second[:8]}), [second, "feature", None])
    # the checkout's branch isn't another commit's
    self.assertEqual(self.ci({"GIT_COMMIT": first}), [first, "", None])
    self.git('checkout', '-q', '--detach')
    self.assertEqual(self.ci({}), [second, "", None])
    # Azure Pipelines doesn't set CI
    self.assertEqual(self.ci({"CI": "", "TF_BUILD": "True", "BUILD_SOURCEVERSION": first, "BUILD_SOURCEBRANCH": "refs/heads/dev"}), [first, "dev", None])

  def test_jenkins_remotes(self):
    self.git('init', '-q', '-b', 'main')
    self.git('remote', 'add', 'upstream', 'https://example.com/org/repo.git')
    self.assertEqual(self.ci({"GIT_COMMIT": "abc", "GIT_BRANCH": "upstream/main"})[1], "main")
    self.assertEqual(self.ci({"GIT_COMMIT": "abc", "GIT_BRANCH": "feature/main"})[1], "feature/main")


class TestCommitOfCi(unittest.TestCase):
  """qaboard/ci_commit.py: each CI's variables, from their documentation"""
  def of(self, *remotes, **environ):
    from qaboard.ci_commit import commit_of_ci
    return tuple(commit_of_ci(environ, remotes=lambda: remotes))

  def github(self, ref, event=None, name='push', **environ):
    kind, _, short = ref.removeprefix('refs/').partition('/')
    environ = {"GITHUB_ACTIONS": "true", "GITHUB_SHA": "sha", "GITHUB_REF": ref, "GITHUB_REF_NAME": short, "GITHUB_REF_TYPE": "tag" if kind == 'tags' else "branch",
               "GITHUB_HEAD_REF": "", "GITHUB_EVENT_NAME": name, **environ}
    if not event:
      return self.of(**environ)
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / 'event.json'
      path.write_text(json.dumps(event))
      return self.of(**environ, GITHUB_EVENT_PATH=str(path))

  def pull_request(self, source, **environ):
    event = {"pull_request": {"head": {"sha": "head", "repo": source and {"full_name": source}, "user": {"login": "alice"}}, "base": {"repo": {"full_name": "org/repo"}}}}
    return self.github('refs/pull/7/merge', event, 'pull_request', GITHUB_HEAD_REF='main', **environ)

  def test_github(self):
    self.assertEqual(self.github('refs/heads/feature/x'), ("sha", "feature/x", None))
    self.assertEqual(self.github('refs/tags/v1'), ("sha", "v1", "v1"))
    self.assertEqual(self.pull_request('org/repo'), ("head", "main", None))
    # a fork's main isn't our reference branch, even once the fork is deleted
    self.assertEqual(self.pull_request('alice/repo'), ("head", "alice:main", None))
    self.assertEqual(self.pull_request(None), ("head", "alice:main", None))
    # exported by the job: still the pull request's commit
    self.assertEqual(self.pull_request('org/repo', GIT_COMMIT='sha')[0], "head")
    self.assertEqual(self.github('refs/heads/gh-readonly-queue/main/pr-7-abc', name='merge_group'), ("sha", "", None))
    # e.g. without the event's file
    self.assertEqual(self.github('refs/pull/7/merge', name='pull_request'), ("sha", "", None))

  def test_gitlab(self):
    gitlab = {"GITLAB_CI": "true", "CI_COMMIT_SHA": "sha", "CI_COMMIT_REF_NAME": "main"}
    self.assertEqual(self.of(**gitlab), ("sha", "main", None))
    self.assertEqual(self.of(**{**gitlab, "CI_COMMIT_REF_NAME": "v1", "CI_COMMIT_TAG": "v1"}), ("sha", "v1", "v1"))
    merge_request = {**gitlab, "CI_MERGE_REQUEST_PROJECT_PATH": "group/repo", "CI_MERGE_REQUEST_SOURCE_PROJECT_PATH": "group/repo", "CI_MERGE_REQUEST_SOURCE_BRANCH_SHA": ""}
    self.assertEqual(self.of(**merge_request), ("sha", "main", None))
    # merged results: CI_COMMIT_SHA is a temporary merge
    self.assertEqual(self.of(**{**merge_request, "CI_MERGE_REQUEST_SOURCE_BRANCH_SHA": "head"}), ("head", "main", None))
    self.assertEqual(self.of(**{**merge_request, "CI_MERGE_REQUEST_SOURCE_PROJECT_PATH": "alice/repo"}), ("sha", "alice:main", None))

  def test_azure(self):
    azure = {"TF_BUILD": "True", "BUILD_SOURCEVERSION": "sha"}
    self.assertEqual(self.of(**azure, BUILD_SOURCEBRANCH="refs/heads/feature/x"), ("sha", "feature/x", None))
    self.assertEqual(self.of(**azure, BUILD_SOURCEBRANCH="refs/tags/v1"), ("sha", "v1", "v1"))
    self.assertEqual(self.of(**azure, BUILD_SOURCEBRANCH="refs/pull/1/merge"), ("sha", "", None))
    pull_request = {**azure, "BUILD_SOURCEBRANCH": "refs/pull/1/merge", "SYSTEM_PULLREQUEST_SOURCECOMMITID": "head"}
    self.assertEqual(self.of(**pull_request, SYSTEM_PULLREQUEST_SOURCEBRANCH="refs/heads/x", SYSTEM_PULLREQUEST_ISFORK="False"), ("head", "x", None))
    self.assertEqual(self.of(**pull_request, SYSTEM_PULLREQUEST_SOURCEBRANCH="main", SYSTEM_PULLREQUEST_ISFORK="True",
                             SYSTEM_PULLREQUEST_SOURCEREPOSITORYURI="https://github.com/alice/repo"), ("head", "alice:main", None))

  def test_buildkite(self):
    self.assertEqual(self.of(BUILDKITE="true", BUILDKITE_COMMIT="sha", BUILDKITE_BRANCH="dev", BUILDKITE_TAG=""), ("sha", "dev", None))
    self.assertEqual(self.of(BUILDKITE="true", BUILDKITE_COMMIT="HEAD", BUILDKITE_BRANCH="v1", BUILDKITE_TAG="v1"), (None, "v1", "v1"))

  def test_bitbucket(self):
    self.assertEqual(self.of(BITBUCKET_BUILD_NUMBER="1", BITBUCKET_COMMIT="sha", BITBUCKET_BRANCH="dev"), ("sha", "dev", None))
    self.assertEqual(self.of(BITBUCKET_BUILD_NUMBER="1", BITBUCKET_COMMIT="sha", BITBUCKET_TAG="v1"), ("sha", "v1", "v1"))

  def test_circleci(self):
    self.assertEqual(self.of(CIRCLECI="true", CIRCLE_SHA1="sha", CIRCLE_BRANCH="dev"), ("sha", "dev", None))
    self.assertEqual(self.of(CIRCLECI="true", CIRCLE_SHA1="sha", CIRCLE_TAG="v1"), ("sha", "v1", "v1"))

  def test_travis(self):
    travis = {"TRAVIS": "true", "TRAVIS_COMMIT": "sha", "TRAVIS_BRANCH": "main", "TRAVIS_REPO_SLUG": "org/repo"}
    self.assertEqual(self.of(**travis, TRAVIS_PULL_REQUEST="false", TRAVIS_PULL_REQUEST_BRANCH=""), ("sha", "main", None))
    # TRAVIS_BRANCH is the pull request's target
    pull_request = {**travis, "TRAVIS_PULL_REQUEST": "7", "TRAVIS_PULL_REQUEST_BRANCH": "x", "TRAVIS_PULL_REQUEST_SHA": "head"}
    self.assertEqual(self.of(**pull_request, TRAVIS_PULL_REQUEST_SLUG="org/repo"), ("head", "x", None))
    self.assertEqual(self.of(**pull_request, TRAVIS_PULL_REQUEST_SLUG="alice/repo"), ("head", "alice:x", None))

  def test_jenkins(self):
    self.assertEqual(self.of(GIT_COMMIT="sha", GIT_BRANCH="origin/feature/origin/x"), ("sha", "feature/origin/x", None))
    self.assertEqual(self.of('upstream', GIT_COMMIT="sha", GIT_BRANCH="upstream/main"), ("sha", "main", None))
    self.assertEqual(self.of(GIT_COMMIT="sha", gitlabBranch="dev"), ("sha", "dev", None))
    self.assertEqual(self.of(GIT_COMMIT="sha", GIT_BRANCH="detached"), ("sha", "", None))
    multibranch = {"GIT_COMMIT": "sha", "GIT_BRANCH": "PR-12", "BRANCH_NAME": "PR-12", "CHANGE_ID": "12", "CHANGE_BRANCH": "main"}
    self.assertEqual(self.of(**multibranch), ("sha", "main", None))
    self.assertEqual(self.of(**multibranch, CHANGE_FORK="alice"), ("sha", "alice:main", None))

  def test_what_people_set_wins(self):
    """In CIs without a git plugin, jobs were told to set GIT_COMMIT and GIT_BRANCH"""
    self.assertEqual(self.of(BUILDKITE="true", BUILDKITE_COMMIT="sha", BUILDKITE_BRANCH="dev", GIT_COMMIT="mine", GIT_BRANCH="my-branch"), ("mine", "my-branch", None))
    self.assertEqual(self.of(CI="true"), (None, None, None))


if __name__ == '__main__':
  unittest.main()
