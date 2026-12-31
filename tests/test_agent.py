"""
`qa agent run` (qaboard/agent.py): what it accepts to run, in real git repositories. It trusts its checkout, not the
server: the tests' "server" is a list of requests, and says whatever a compromised one could.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from click.testing import CliRunner

from qaboard import agent
from qaboard.agent import Refused, Settings


def git(cwd, *args):
  return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "init.defaultBranch=main", *args],
                        cwd=cwd, check=True, capture_output=True, encoding='utf-8').stdout.strip()


# Stands for `qa`: writes what it was started with, and where
FAKE_QA = r'''
import json, os, sys
with open(os.environ["FAKE_QA_OUT"], "a") as f:
  f.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "env": dict(os.environ), "files": sorted(os.listdir("."))}) + "\n")
sys.stdout.write(os.environ.get("FAKE_QA_PRINTS", ""))
sys.stderr.write(os.environ.get("FAKE_QA_ERRORS", ""))
sys.exit(int(os.environ.get("FAKE_QA_EXIT", "0")))
'''


class FakeApi:
  def __init__(self, requests=(), stop=False):
    self.requests, self.reports, self.stop = list(requests), [], stop
    self.busy = []

  def claim(self, busy=False):
    self.busy.append(busy)
    return self.requests.pop(0) if self.requests else None

  def report(self, request, status, **more):
    self.reports.append({"id": request["id"], "status": status, **more})
    return {"status": status, "stop": self.stop}

  def report_end(self, request, status, **more):
    return self.report(request, status, **more)


class AgentTestCase(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.tmp = Path(tmp.name).resolve()
    # the team's repository, with a project in a folder
    self.origin = self.tmp / 'origin' / 'acme' / 'app'
    (self.origin / 'sub').mkdir(parents=True)
    git(self.origin, 'init', '-q')
    (self.origin / 'sub' / 'qaboard.yaml').write_text("project: {name: acme/app/sub}\n")
    (self.origin / 'sub' / 'code.txt').write_text("main\n")
    git(self.origin, 'add', '-A')
    git(self.origin, 'commit', '-q', '-m', 'first')
    self.main = git(self.origin, 'rev-parse', 'HEAD')
    git(self.origin, 'checkout', '-q', '-b', 'feature/x')
    (self.origin / 'sub' / 'code.txt').write_text("feature\n")
    git(self.origin, 'commit', '-q', '-am', 'a feature')
    self.feature = git(self.origin, 'rev-parse', 'HEAD')
    git(self.origin, 'checkout', '-q', 'main')
    # a pull request from a fork: a ref of the remote that isn't a branch
    git(self.origin, 'checkout', '-q', '--detach')
    (self.origin / 'sub' / 'code.txt').write_text("from a fork\n")
    git(self.origin, 'commit', '-q', '-am', 'a pull request')
    self.fork = git(self.origin, 'rev-parse', 'HEAD')
    git(self.origin, 'update-ref', 'refs/pull/1/head', self.fork)
    git(self.origin, 'checkout', '-q', 'main')
    self.url = f"file://{self.origin}"
    self.out = self.tmp / 'qa-calls.jsonl'
    fake = self.tmp / 'fake_qa.py'
    fake.write_text(FAKE_QA)
    self.qa = (sys.executable, str(fake))
    patch = mock.patch.dict(os.environ, {"FAKE_QA_OUT": str(self.out), "QABOARD_AGENT_TOKEN": "qab_svc_agents-own", "SECRET_OF_THE_MACHINE": "no"})
    patch.start()
    self.addCleanup(patch.stop)

  def settings(self, **options):
    # (no server here to ask for artifacts, nor batches of its own: the tests that are about them turn them on)
    options = {"artifacts": "none", "server_batches": False, **options}
    return Settings(**{"server": "https://qaboard.example.com", "token": "qab_svc_agents-own", "workdir": self.tmp / 'work',
                       "repos": ("*/acme/*",), "qa": self.qa, "pass_env": ("FAKE_QA_OUT", "FAKE_QA_EXIT", "FAKE_QA_PRINTS", "FAKE_QA_ERRORS"), **options})

  def request(self, **fields):
    return {"id": "0b9d2c4e-aaaa", "claim_id": "claim", "project": "acme/app/sub", "commit": self.main, "token": "qab_batch_of-the-requester",
            "repository": {"url": self.url, "path": "acme/app", "subdir": "sub"}, "requested_by": "alice",
            "batch_label": "tune", "batches": ["images"], "platform": None, "overwrite": False,
            "tuning_search": {"search_type": "grid", "parameter_search": {"threshold": [1, 2]}}, **fields}

  def calls(self):
    return [json.loads(line) for line in self.out.read_text().splitlines()] if self.out.exists() else []

  def handle(self, request, **options):
    api = FakeApi()
    return agent.handle(request, self.settings(**options), api), api


class TestRepositories(unittest.TestCase):
  def test_urls_are_compared_as_host_and_path(self):
    for url in ("https://github.com/acme/app.git", "https://token@github.com/acme/app", "git@github.com:acme/app.git",
                "ssh://git@GitHub.com:22/acme/app.git", "https://github.com/acme/app/"):
      self.assertEqual(agent.repository_key(url), "github.com/acme/app", url)
    self.assertTrue(agent.repository_allowed("git@github.com:acme/app.git", ["github.com/acme/*"]))
    self.assertTrue(agent.repository_allowed("https://gitlab.example.com/team/sub/repo", ["gitlab.example.com/team/*"]))
    for url, patterns in (("https://github.com/evil/app", ["github.com/acme/*"]), ("https://github.com.evil.io/acme/app", ["github.com/acme/*"]),
                          ("https://evil.io/github.com/acme/app", ["github.com/acme/*"]), ("https://github.com/acme/app", [" ", ""])):
      self.assertFalse(agent.repository_allowed(url, patterns), url)
    with self.assertRaises(Refused):
      agent.repository_key("--upload-pack=touch /tmp/x")


class TestWhatItRuns(AgentTestCase):
  def test_runs_the_commits_batch_from_its_own_checkout(self):
    status, api = self.handle(self.request(platform="linux", overwrite=True))
    self.assertEqual(status, 'done', api.reports)
    (call,) = self.calls()
    self.assertEqual(call["argv"], ['--label=tune', '--platform=linux', 'batch', '--batch=images',
                                    '--tuning-search={"search_type": "grid", "parameter_search": {"threshold": [1, 2]}}', '--action-on-existing=run'])
    # in the project's folder of the commit, as checked out here
    self.assertTrue(call["cwd"].endswith('/sub') and call["files"] == ['code.txt', 'qaboard.yaml'])
    env = call["env"]
    self.assertEqual((env["QABOARD_TOKEN"], env["QABOARD_URL"], env["GIT_COMMIT"], env["QA_USER"], env["QA_BATCH_COMMAND_ID"], env["QA_STORAGE"], env["CI"]),
                     ("qab_batch_of-the-requester", "https://qaboard.example.com", self.main, "alice", "0b9d2c4e-aaaa", "upload", "true"))
    # not the agent's token, nor the rest of its environment
    self.assertNotIn("QABOARD_AGENT_TOKEN", env)
    self.assertNotIn("SECRET_OF_THE_MACHINE", env)
    self.assertNotIn("qab_svc_agents-own", json.dumps(call))
    self.assertEqual([r["status"] for r in api.reports], ['running', 'done'])
    self.assertEqual(api.reports[-1]["exit_code"], 0)
    # the commit's working copy is kept for the next batch on it, in nobody's use
    self.assertEqual([p.name.split('-')[-1] for p in (self.tmp / 'work' / 'builds').iterdir() if p.is_dir()], [self.main])
    self.assertEqual(agent._builds_in_use, {})

  def test_values_are_never_options_or_shell(self):
    status, _ = self.handle(self.request(batch_label="--runner=local; touch pwned", batches=["--batches-file=/etc/passwd", "$(touch pwned)"], platform="`id`"))
    self.assertEqual(status, 'done')
    argv = self.calls()[0]["argv"]
    self.assertEqual(argv[:5], ['--label=--runner=local; touch pwned', '--platform=`id`', 'batch', '--batch=--batches-file=/etc/passwd', '--batch=$(touch pwned)'])
    self.assertFalse(list(self.tmp.rglob('pwned')))

  def test_only_its_repositories(self):
    for options, expected in (({"repos": ("github.com/acme/*",)}, "doesn't run code of"), ({"repos": ()}, "doesn't run code of")):
      status, api = self.handle(self.request(), **options)
      # (given back: another agent of the project may be the one that runs this repository)
      self.assertEqual(status, 'declined')
      self.assertIn(expected, api.reports[-1]["message"])
    # a server can't point it elsewhere, nor a project without a URL
    status, api = self.handle(self.request(repository={"url": None, "path": "acme/app", "subdir": "sub"}))
    self.assertIn("doesn't know the project's repository", api.reports[-1]["message"])
    self.assertEqual(self.calls(), [])
    # --clone-url: from the repository's path, still checked
    status, _ = self.handle(self.request(repository={"url": "https://evil.example.com/x", "path": "acme/app", "subdir": "sub"}), clone_url=f"file://{self.tmp}/origin/{{path}}")
    self.assertEqual(status, 'done')
    status, api = self.handle(self.request(repository={"path": "../../etc", "subdir": ""}), clone_url=f"file://{self.tmp}/origin/{{path}}")
    self.assertIn("isn't a path this agent clones", api.reports[-1]["message"])

  def test_only_its_branches(self):
    # by default: the remote's default branch
    status, api = self.handle(self.request(commit=self.feature))
    self.assertEqual(status, 'declined')
    self.assertIn("isn't on main: this agent only runs those branches", api.reports[-1]["message"])
    self.assertEqual(self.calls(), [])
    for options in ({"refs": ("feature/*",)}, {"all_branches": True}):
      status, _ = self.handle(self.request(commit=self.feature), **options)
      self.assertEqual(status, 'done', options)
    self.assertEqual(len(self.calls()), 2)
    status, api = self.handle(self.request(commit=self.main), refs=("release/*",))
    self.assertIn("isn't on release/*", api.reports[-1]["message"])

  def test_never_pull_requests_or_unknown_commits(self):
    for commit, expected in ((self.fork, "isn't on a branch of the repository's remote"), ("0" * 40, "isn't on a branch"),
                             ("main", "full id"), (self.main[:12], "full id"), (f"{self.main} --upload-pack=x", "full id")):
      status, api = self.handle(self.request(commit=commit), all_branches=True)
      self.assertEqual(status, 'failed', commit)
      self.assertIn(expected, api.reports[-1]["message"], commit)
    self.assertEqual(self.calls(), [])

  def test_the_projects_folder_and_setup_come_from_the_commit(self):
    status, api = self.handle(self.request(repository={"url": self.url, "path": "acme/app", "subdir": "../../.."}))
    self.assertIn("isn't valid", api.reports[-1]["message"])
    status, api = self.handle(self.request(repository={"url": self.url, "path": "acme/app", "subdir": "nope"}))
    self.assertIn("No qaboard.yaml in nope", api.reports[-1]["message"])
    # agent.setup: the commit's own command, before the batch
    (self.origin / 'sub' / 'qaboard.yaml').write_text("project: {name: acme/app/sub}\nagent:\n  setup: echo built > built.txt\n")
    git(self.origin, 'commit', '-q', '-am', 'a build step')
    status, _ = self.handle(self.request(commit=git(self.origin, 'rev-parse', 'HEAD')))
    self.assertEqual(status, 'done')
    self.assertIn('built.txt', self.calls()[-1]["files"])
    (self.origin / 'sub' / 'qaboard.yaml').write_text("project: {name: acme/app/sub}\nagent:\n  setup: exit 3\n")
    git(self.origin, 'commit', '-q', '-am', 'a broken build step')
    status, api = self.handle(self.request(commit=git(self.origin, 'rev-parse', 'HEAD')))
    self.assertEqual((status, api.reports[-1]["exit_code"]), ('failed', 3))
    self.assertIn("agent.setup", api.reports[-1]["message"])

  def test_failures_and_what_it_does_not_run(self):
    with mock.patch.dict(os.environ, {"FAKE_QA_EXIT": "2"}):
      status, api = self.handle(self.request())
    self.assertEqual((status, api.reports[-1]["status"], api.reports[-1]["exit_code"]), ('failed', 'failed', 2))
    for fields, expected in (({"tuning_search": {"search_type": "optimize"}}, "no configuration"), ({"tuning_search": {"search_type": "evolve"}}, "doesn't know the search"), ({"batches": []}, "names no batch"),
                             ({"batches": "images"}, "names no batch"), ({"batch_label": " "}, "no label")):
      status, api = self.handle(self.request(**fields))
      self.assertEqual(status, 'failed')
      self.assertIn(expected, api.reports[-1]["message"])

  def test_automated_tunings_run_qa_optimize_with_a_search_kept_here(self):
    config = "evaluations: 3\nobjective: {loss: {}}\n"
    request = self.request(batch_label="it's; touch pwned", tuning_search={"search_type": "optimize", "parameter_search": config})
    command = agent.batch_command(request, self.settings())
    self.assertEqual(command[-5:-2], ["--label=it's; touch pwned", 'optimize', '--batch=images'])
    config_file, checkpoint = (Path(option.split('=', 1)[1]) for option in command[-2:])
    self.assertEqual((config_file.read_text(), config_file.parent), (config, checkpoint.parent))
    self.assertIn(self.settings().workdir / 'optimize', config_file.parents)
    # the same tuning again continues its search; another label, commit or project starts its own
    self.assertEqual(agent.batch_command(request, self.settings())[-1], command[-1])
    for other in ({"batch_label": "other"}, {"commit": "0" * 40}, {"project": "acme/other"}):
      self.assertNotEqual(agent.batch_command({**request, **other}, self.settings())[-1], command[-1])
    status, _ = self.handle(request)
    self.assertEqual(status, 'done')
    self.assertIn('optimize', self.calls()[-1]["argv"])

  def test_a_tunings_search_goes_to_the_server_and_comes_back(self):
    request = self.request(tuning_search={"search_type": "optimize", "parameter_search": "evaluations: 3\n"})
    journal = agent.journal_of(request, self.settings())
    # another agent ran it before: we continue from what it left
    agent.batch_command({**request, "journal": "trial 1\n"}, self.settings())
    self.assertEqual(journal.read_text(), "trial 1\n")
    journal.write_text("trial 1\ntrial 2\n")
    status, api = self.handle(request)
    self.assertEqual((status, api.reports[-1]["journal"]), ('done', "trial 1\ntrial 2\n"))
    # other batches have none, and a search too big to send isn't sent
    self.assertIsNone(agent.journal_of(self.request(), self.settings()))
    with mock.patch.object(agent, 'JOURNAL_MAX', 5):
      self.assertIsNone(agent.read_journal(journal))

  def test_batches_run_as_who_started_them_when_the_agent_says_how(self):
    switch = self.tmp / 'as-user.py'
    # a stand-in for sudo: says who, then runs the rest
    switch.write_text("import os, subprocess, sys\nos.environ['RAN_AS'] = sys.argv[1]\nsys.exit(subprocess.call(sys.argv[2:]))\n")
    options = {"run_as_command": f"{sys.executable} {switch} {{user}}", "run_as_users": ("al*",), "pass_env": ("FAKE_QA_OUT", "FAKE_QA_EXIT", "FAKE_QA_PRINTS", "FAKE_QA_ERRORS")}
    status, _ = self.handle(self.request(), **options)
    self.assertEqual((status, self.calls()[-1]["env"]["RAN_AS"]), ('done', 'alice'))
    before = len(self.calls())
    # names the agent doesn't allow, and names that aren't accounts' (they come from the server)
    for user, expected in (("bob", "doesn't run them as bob"), ("root", "isn't an account name"), ("alice; rm -rf /", "isn't an account name"),
                           ("-u root", "isn't an account name"), (None, "isn't an account name")):
      status, api = self.handle(self.request(requested_by=user), **options)
      self.assertEqual(status, 'declined' if user == 'bob' else 'failed', user)
      self.assertIn(expected, api.reports[-1]["message"])
    self.assertEqual(len(self.calls()), before)
    with mock.patch.dict(os.environ, {}):
      status, _ = self.handle(self.request(requested_by='root'), **{**options, "run_as_users": ("*",)})
    self.assertEqual(status, 'failed')

  def test_what_another_agent_may_run_is_given_back(self):
    # not one of our repositories, not one of our branches: another agent of the project may be the one
    status, api = self.handle(self.request(), repos=("*/other/*",))
    self.assertEqual((status, api.reports[-1]["status"]), ('declined', 'declined'))
    self.assertIn("doesn't run code of", api.reports[-1]["message"])
    status, api = self.handle(self.request(commit=self.feature))
    self.assertEqual(status, 'declined')
    # what no agent would run fails
    status, api = self.handle(self.request(batches=[]))
    self.assertEqual((status, api.reports[-1]["status"]), ('failed', 'failed'))
    # a server that doesn't know agents give requests back is told it failed
    class Old(FakeApi):
      def report(self, request, status, **more):
        if status == 'declined':
          raise ValueError("`status` is one of: running, done, failed, stopped")
        return super().report(request, status, **more)
    api = Old()
    self.assertEqual(agent.handle(self.request(), self.settings(repos=("*/other/*",)), api), 'failed')
    self.assertEqual(api.reports[-1]["status"], 'failed')

  def test_redoes_the_runs_it_is_given_where_the_commit_says_inputs_are(self):
    (self.origin / 'sub' / 'qaboard.yaml').write_text("project: {name: acme/app/sub}\ninputs:\n  database: {linux: data, windows: 'D:/data'}\n")
    git(self.origin, 'commit', '-q', '-am', 'where inputs are')
    commit = git(self.origin, 'rev-parse', 'HEAD')
    earlier = self.settings().workdir / 'runs' / 'an-earlier-request' / 'sub' / 'data'
    runs = [
      {"input_path": "a.jpg", "database": "data", "configurations": ["base"], "extra_parameters": {"t": 1},
       "job_options": {"type": "lsf", "queue": "x", "max_memory": 100, "bridge": "ssh evil"}, "anything": "else"},
      # as the batch that first ran it recorded it: in its working copy, gone since
      {"input_path": "b.jpg", "database": str(earlier)},
    ]
    status, api = self.handle(self.request(kind='redo', batches=[], runs=runs, commit=commit))
    self.assertEqual(status, 'done', api.reports[-1])
    argv = self.calls()[-1]["argv"]
    self.assertEqual(argv[1], 'batch')
    self.assertEqual(argv[-2:], ['--action-on-existing=run', '--action-on-pending=run'])
    # the list is removed with the request: read what was written from the call's own copy
    with mock.patch.object(agent.shutil, 'rmtree'):
      request = self.request(kind='redo', batches=[], runs=runs, commit=commit, id='kept')
      agent.handle(request, self.settings(), FakeApi())
    written = json.loads((agent.request_folder(request, self.settings()) / 'runs.json').read_text())["runs"]
    self.assertEqual([Path(run["database"]).name for run in written], ['data', 'data'])
    self.assertTrue(all(f'-{commit}/sub/data' in run["database"] and '/builds/' in run["database"] for run in written))
    self.assertEqual(written[0]["job_options"], {"max_memory": 100})
    self.assertNotIn("anything", written[0])
    # inputs elsewhere: not unless who runs the agent allows the folder
    for run, expected in (({"input_path": "shadow", "database": "/etc"}, "isn't where this commit's qaboard.yaml says"),
                          ({"input_path": "../../etc/shadow", "database": "data"}, "outside of its database"),
                          ({"input_path": "a.jpg"}, "doesn't say its input")):
      status, api = self.handle(self.request(kind='redo', batches=[], runs=[run], commit=commit))
      self.assertEqual(status, 'failed')
      self.assertIn(expected, api.reports[-1]["message"])
    status, _ = self.handle(self.request(kind='redo', batches=[], runs=[{"input_path": "x", "database": "/shared/inputs/set"}], commit=commit), databases=("/shared/inputs/*",))
    self.assertEqual(status, 'done')

  def test_its_own_list_of_projects(self):
    status, api = self.handle(self.request(), projects=("other/*",))
    self.assertEqual(status, 'declined')
    self.assertIn("doesn't run batches of acme/app/sub", api.reports[-1]["message"])
    self.assertEqual(self.handle(self.request(), projects=("other/*", "acme/app/*"))[0], 'done')

  def test_batches_that_are_not_the_commits_only_when_asked(self):
    from qaboard.conventions import EXTRA_BATCHES_FILES, with_extra_batches_files
    files = [{"path": "qaboard/extra-batches.yml", "content": "kept:\n  inputs: [a.jpg]\n"}, {"path": "x", "content": 3}, "nope"]
    status, _ = self.handle(self.request(batches_files=files))
    self.assertEqual(status, 'done')
    self.assertNotIn(EXTRA_BATCHES_FILES, self.calls()[-1]["env"])
    with mock.patch.object(agent.shutil, 'rmtree'):
      status, _ = self.handle(self.request(batches_files=files, id='with-batches'), server_batches=True, pass_env=("FAKE_QA_OUT", "FAKE_QA_EXIT"))
    self.assertEqual(status, 'done')
    extra = self.calls()[-1]["env"][EXTRA_BATCHES_FILES].split(os.pathsep)
    self.assertEqual([Path(p).read_text() for p in extra], ["kept:\n  inputs: [a.jpg]\n"])
    # `qa batch` reads them after the commit's own, once
    with mock.patch.dict(os.environ, {EXTRA_BATCHES_FILES: os.pathsep.join(extra)}):
      self.assertEqual(with_extra_batches_files([Path('batches.yaml')]), [Path('batches.yaml'), Path(extra[0])])
      self.assertEqual(with_extra_batches_files([Path('batches.yaml'), Path(extra[0])]), [Path('batches.yaml'), Path(extra[0])])
    self.assertEqual(with_extra_batches_files([Path('batches.yaml')]), [Path('batches.yaml')])

  def test_the_server_stops_a_batch(self):
    slow = self.tmp / 'slow.py'
    slow.write_text("import time\ntime.sleep(60)\n")
    api = FakeApi(stop=True)
    with mock.patch.object(agent, 'REPORT_EVERY', 0):
      status = agent.handle(self.request(), self.settings(qa=(sys.executable, str(slow))), api)
    self.assertEqual(status, 'stopped')
    self.assertEqual(api.reports[-1]["status"], 'stopped')


class TestParameters(AgentTestCase):
  """The tuning form's questions: what a commit's params(context) describes, with `qa batch --list-params`"""
  answer = {"version": 1, "available": True, "warnings": [], "configurations": [
    {"configs": ["base"], "tests": 2, "params": [{"key": "A.gain", "type": "Real", "value": 1.0}]}]}

  def commit(self, main="def params(context):\n  return {}\n", config="project: {name: acme/app/sub, entrypoint: main.py}\n"):
    (self.origin / 'sub' / 'main.py').write_text(main)
    (self.origin / 'sub' / 'qaboard.yaml').write_text(config)
    git(self.origin, 'add', '-A')
    git(self.origin, 'commit', '-q', '-m', 'parameters')
    return git(self.origin, 'rev-parse', 'HEAD')

  def ask(self, commit, prints=None, **fields):
    request = {k: v for k, v in self.request().items() if k not in ('batch_label', 'platform', 'overwrite', 'tuning_search')}
    with mock.patch.dict(os.environ, {"FAKE_QA_PRINTS": json.dumps(self.answer) if prints is None else prints}):
      return self.handle({**request, "kind": "params", "commit": commit, "changes": {"A.__Version__": "2; touch x"}, **fields})

  def test_describes_the_commits_parameters(self):
    status, api = self.ask(self.commit(config="project: {name: acme/app/sub, entrypoint: main.py}\nagent:\n  setup: echo built > built.txt\n"))
    self.assertEqual(status, 'done', api.reports)
    (call,) = self.calls()
    self.assertEqual(call["argv"], ['--tuning={"A.__Version__": "2; touch x"}', 'batch', '--batch=images', '--list-params', '--list-inputs'])
    self.assertIn('built.txt', call["files"])
    self.assertEqual(call["env"]["QABOARD_TOKEN"], "qab_batch_of-the-requester")
    self.assertEqual({k: api.reports[-1][k] for k in ('status', 'answer')}, {"status": "done", "answer": self.answer})

  def test_a_commit_without_the_hook_runs_and_builds_nothing(self):
    commit = self.commit(main="def run(context):\n  pass\n", config="project: {name: acme/app/sub, entrypoint: main.py}\nagent:\n  setup: exit 3\n")
    status, api = self.ask(commit)
    self.assertEqual((status, self.calls()), ('done', []))
    self.assertIs(api.reports[-1]["answer"]["available"], False)

  def test_an_entrypoint_it_cannot_read_is_not_a_commit_without_the_hook(self):
    # e.g. the build makes it, or the disk doesn't answer. The server would remember "no hook" for the commit
    commit = self.commit()
    with mock.patch.object(agent.params_contract, 'has_params_hook', side_effect=OSError("Stale file handle")):
      self.assertEqual(self.ask(commit)[1].reports[-1]["answer"], self.answer)
    missing = self.commit(config="project: {name: acme/app/sub, entrypoint: made.py}\n")
    self.assertEqual(self.ask(missing)[1].reports[-1]["answer"], self.answer)

  def test_the_errors_of_the_build_are_not_its_own(self):
    commit = self.commit(config="project: {name: acme/app/sub, entrypoint: main.py}\nagent:\n  setup: 'echo Error: cache miss, building'\n")
    with mock.patch.dict(os.environ, {"FAKE_QA_EXIT": "1"}):
      status, api = self.ask(commit)
    self.assertEqual(status, 'failed')
    self.assertNotIn("cache miss", api.reports[-1]["message"])

  def test_its_branches_and_batches_are_checked_like_a_batchs(self):
    status, api = self.ask(self.fork)
    self.assertEqual((status, self.calls()), ('failed', []))
    status, api = self.ask(self.commit(), batches=[])
    self.assertIn("names no batch", api.reports[-1]["message"])

  def test_asked_again_while_the_first_claim_waits_for_a_build(self):
    settings = self.settings()
    first, second = ({"id": "same", "claim_id": claim, "kind": "params"} for claim in ("one", "two"))
    self.assertNotEqual(agent.request_name(first), agent.request_name(second))
    build, api = settings.workdir / 'builds' / 'x', FakeApi()
    with mock.patch.object(agent, 'REPORT_EVERY', 0.01), agent.build_lock(build):
      waiting = threading.Thread(target=lambda: self.enter(build, api, first))
      waiting.start()
      deadline = time.time() + 5
      while not api.reports and time.time() < deadline:
        time.sleep(0.01)
    waiting.join(5)
    self.assertEqual(api.reports[0]["status"], 'running')
    self.assertFalse(agent.build_lock(build).locked())
    with mock.patch.object(agent, 'REPORT_EVERY', 0.01), agent.build_lock(build), self.assertRaises(agent.Stopped):
      self.enter(build, FakeApi(stop=True), second)

  def enter(self, build, api, request):
    with agent.waiting_for_build(build, api, request):
      pass

  def test_says_why_it_failed(self):
    commit = self.commit()
    with mock.patch.dict(os.environ, {"FAKE_QA_EXIT": "1", "FAKE_QA_ERRORS": "Traceback\nError: No batch named images\n"}):
      status, api = self.ask(commit)
    self.assertEqual((status, api.reports[-1]["message"]), ('failed', "No batch named images"))
    # not this error again
    status, api = self.ask(commit, prints="street.txt\n")
    self.assertEqual(status, 'failed')
    self.assertIn("too old", api.reports[-1]["message"])
    with mock.patch.object(agent.params_contract, 'MAX_ANSWER_BYTES', 10):
      status, api = self.ask(commit)
    self.assertIn("describes too much", api.reports[-1]["message"])

  def test_the_entrypoint_may_be_the_repositorys(self):
    (self.origin / 'qaboard.yaml').write_text("project: {name: acme/app, entrypoint: sub/main.py}\n")
    self.assertEqual(self.ask(self.commit(config="project: {name: sub}\n"))[1].reports[-1]["answer"], self.answer)

  def test_reports_to_their_own_endpoint(self):
    self.assertEqual(agent.work_of({"kind": "params"}).reports_to, 'params')


class TestSeveralAtOnce(AgentTestCase):
  def test_a_long_batch_does_not_keep_the_others_waiting(self):
    # the first batch runs until the second has ended
    gate = self.tmp / 'second-ended'
    script = self.tmp / 'gated.py'
    script.write_text("import os, sys, time, pathlib\n"
                      "gate = pathlib.Path(os.environ['GATE'])\n"
                      "if '--label=first' in sys.argv:\n"
                      "  for _ in range(300):\n"
                      "    if gate.exists(): sys.exit(0)\n"
                      "    time.sleep(0.1)\n"
                      "  sys.exit(9)\n"
                      "gate.write_text('x')\n")
    api = FakeApi([self.request(id='a', batch_label='first'), self.request(id='b', batch_label='second')])
    ended = []
    report = api.report

    def reported(request, status, **more):
      if status in ('done', 'failed'):
        ended.append((request['id'], status))
      return report(request, status, **more)
    api.report = reported
    settings = self.settings(qa=(sys.executable, str(script)), pass_env=('GATE',), jobs=2, interval=0.2)
    stopper = threading.Timer(60, agent._shutdown.set)
    stopper.start()
    self.addCleanup(stopper.cancel)

    def claim(busy=False):
      if len(ended) == 2:
        raise KeyboardInterrupt
      return None if busy or not api.requests else api.requests.pop(0)
    api.claim = claim
    with mock.patch.dict(os.environ, {'GATE': str(gate)}), self.assertRaises(KeyboardInterrupt):
      agent.loop(settings, api)
    # (the first could only end because the second ran meanwhile; which is reported first isn't ours to say)
    self.assertEqual(sorted(ended), [('a', 'done'), ('b', 'done')])

  def test_stopping_the_agent_stops_what_it_runs(self):
    slow = self.tmp / 'slow.py'
    slow.write_text("import time\ntime.sleep(120)\n")
    api = FakeApi([self.request()])
    claims = []

    def claim(busy=False):
      claims.append(busy)
      if len(claims) > 3:
        raise KeyboardInterrupt
      return None if busy or not api.requests else api.requests.pop(0)
    api.claim = claim
    with self.assertRaises(KeyboardInterrupt):
      agent.loop(self.settings(qa=(sys.executable, str(slow)), jobs=1, interval=0.2), api)
    self.assertEqual(api.reports[-1]["status"], 'stopped')
    # with its only slot taken, it only says that it is here
    self.assertEqual(claims[:2], [False, True])


class TestArtifacts(AgentTestCase):
  """What the commit's CI saved (binaries, models) is added to its working copy, once, around the commit's own files"""
  def setUp(self):
    super().setUp()
    from qaboard import commit_artifacts
    self.fetched = self.tmp / 'fetched'
    (self.fetched / 'sub' / 'build').mkdir(parents=True)
    (self.fetched / 'sub' / 'build' / 'app.bin').write_text("binary")
    (self.fetched / 'sub' / 'code.txt').write_text("not the commit's code")
    (self.fetched / commit_artifacts.MARKER).write_text("{}")
    self.known = {"files": {}, "hash": "abc", "url": "/s/x", "subproject": "sub", "sent_by": {"user_name": "ci[bot]", "trusted": True}}
    self.listings = []

    def listing(server, project, commit, token=None, shared=False):
      self.listings.append((project, commit, token, shared))
      return self.known
    for patch in (mock.patch.object(commit_artifacts, 'listing', listing), mock.patch.object(commit_artifacts, 'fetch', lambda *args, **kwargs: self.fetched)):
      patch.start()
      self.addCleanup(patch.stop)

  def test_fetched_once_per_commit_with_the_batchs_token_around_the_commits_files(self):
    self.assertEqual(self.handle(self.request(id='one'), artifacts='any')[0], 'done')
    self.assertEqual(self.handle(self.request(id='two'), artifacts='any')[0], 'done')
    # asked once, as who started the batch, also for artifacts kept in a storage the agent doesn't see
    self.assertEqual(self.listings, [("acme/app/sub", self.main, "qab_batch_of-the-requester", True)])
    build = next(p for p in (self.tmp / 'work' / 'builds').iterdir() if p.is_dir())
    self.assertEqual((build / 'sub' / 'build' / 'app.bin').read_text(), "binary")
    # files git tracks stay the commit's
    self.assertEqual((build / 'sub' / 'code.txt').read_text(), "main\n")
    self.assertIn("1 files added to the working copy, sent by ci[bot]", (self.tmp / 'work' / 'logs' / 'one.log').read_text())

  def test_only_the_projects_own_when_asked(self):
    self.known = {**self.known, "sent_by": {"user_name": "bob", "trusted": False}}
    self.assertEqual(self.handle(self.request(id='one'), artifacts='trusted')[0], 'done')
    build = next(p for p in (self.tmp / 'work' / 'builds').iterdir() if p.is_dir())
    self.assertFalse((build / 'sub' / 'build').exists())
    self.assertIn("sent by bob, not by the project's CI", (self.tmp / 'work' / 'logs' / 'one.log').read_text())
    # in a storage the server shares, the filesystem said who writes them
    self.known = {k: v for k, v in self.known.items() if k != 'sent_by'} | {"shared_storage": True}
    self.assertEqual(self.handle(self.request(id='two'), artifacts='trusted')[0], 'done')
    self.assertTrue((build / 'sub' / 'build' / 'app.bin').exists())

  def test_a_commit_without_artifacts_runs_from_its_checkout(self):
    self.known = None
    self.assertEqual(self.handle(self.request(id='one'), artifacts='any')[0], 'done')
    self.assertIn("no artifacts for this commit", (self.tmp / 'work' / 'logs' / 'one.log').read_text())
    self.assertEqual(self.handle(self.request(id='two'), artifacts='none')[0], 'done')
    self.assertEqual(len(self.listings), 1)


class TestItsWorkFolder(AgentTestCase):
  def test_a_commit_is_checked_out_and_built_once(self):
    (self.origin / 'sub' / 'qaboard.yaml').write_text("project: {name: acme/app/sub}\nagent:\n  setup: echo built >> ../../../built-times.txt && touch built.txt\n")
    git(self.origin, 'commit', '-q', '-am', 'a build step')
    commit = git(self.origin, 'rev-parse', 'HEAD')
    for id in ('one', 'two', 'three'):
      self.assertEqual(self.handle(self.request(id=id, commit=commit))[0], 'done')
    builds = self.tmp / 'work' / 'builds'
    self.assertEqual((self.tmp / 'work' / 'built-times.txt').read_text().splitlines(), ['built'])
    # every batch ran in the same working copy, with what the build left
    self.assertEqual({call["cwd"] for call in self.calls()}, {str(builds / f"{next(builds.glob('*-' + commit)).name}" / 'sub')})
    self.assertTrue(all('built.txt' in call["files"] for call in self.calls()))
    self.assertIn("already ran", (self.tmp / 'work' / 'logs' / 'two.log').read_text())
    # a build that failed is tried again by the next batch
    (self.origin / 'sub' / 'qaboard.yaml').write_text("project: {name: acme/app/sub}\nagent:\n  setup: test -f ../../../fixed.txt\n")
    git(self.origin, 'commit', '-q', '-am', 'a build that fails')
    broken = git(self.origin, 'rev-parse', 'HEAD')
    self.assertEqual(self.handle(self.request(id='four', commit=broken))[0], 'failed')
    (self.tmp / 'work' / 'fixed.txt').write_text("x")
    self.assertEqual(self.handle(self.request(id='five', commit=broken))[0], 'done')

  def test_the_working_copies_used_longest_ago_are_removed(self):
    commits = [self.main]
    for n in range(2):
      (self.origin / 'sub' / 'code.txt').write_text(f"main {n}\n")
      git(self.origin, 'commit', '-q', '-am', f'change {n}')
      commits.append(git(self.origin, 'rev-parse', 'HEAD'))
    builds = self.tmp / 'work' / 'builds'
    for n, commit in enumerate(commits):
      self.assertEqual(self.handle(self.request(id=f'r{n}', commit=commit), keep_builds=2)[0], 'done')
      # (as if hours apart)
      for build in builds.iterdir():
        if build.is_dir() and build.name.endswith(commit):
          os.utime(build, (1000 + n, 1000 + n))
    agent.evict_builds(self.settings(keep_builds=2))
    kept = sorted(p.name.split('-')[-1] for p in builds.iterdir() if p.is_dir())
    self.assertEqual(kept, sorted(commits[1:]))
    # one in use isn't removed, however old
    in_use = next(p for p in builds.iterdir() if p.is_dir())
    agent._builds_in_use[in_use] = 1
    self.addCleanup(agent._builds_in_use.clear)
    self.assertEqual(agent.evict_builds(self.settings(keep_builds=0)), 1)
    self.assertTrue(in_use.exists())

  def test_a_commit_it_has_is_not_fetched_again(self):
    calls = []
    real = agent.git

    def counting(clone, *args, **kwargs):
      calls.append(args[0])
      return real(clone, *args, **kwargs)
    with mock.patch.object(agent, 'git', counting):
      self.assertEqual(self.handle(self.request())[0], 'done')
      self.assertEqual(calls.count('fetch'), 1)
      self.assertEqual(self.handle(self.request(id='again'))[0], 'done')
      self.assertEqual(calls.count('fetch'), 1)
      # a commit it doesn't have, or that isn't on its branches as it knows them: it asks the remote
      self.assertEqual(self.handle(self.request(id='feature', commit=self.feature))[0], 'declined')
      self.assertEqual(calls.count('fetch'), 2)

  def test_old_logs_and_searches_are_removed(self):
    settings = self.settings(keep_days=30)
    old, recent = settings.workdir / 'logs' / 'old.log', settings.workdir / 'logs' / 'recent.log'
    search = settings.workdir / 'optimize' / 'abc'
    for folder in (old.parent, search):
      folder.mkdir(parents=True, exist_ok=True)
    for file in (old, recent, search / 'optuna-journal.log'):
      file.write_text("x")
    long_ago = time.time() - 40 * 86400
    os.utime(old, (long_ago, long_ago))
    os.utime(search, (long_ago, long_ago))
    self.assertEqual(agent.clean_up(settings), 2)
    self.assertEqual((old.exists(), recent.exists(), search.exists()), (False, True, False))
    self.assertEqual(agent.clean_up(self.settings(keep_days=0)), 0)


class TestItsAccess(AgentTestCase):
  """An agent whose account can't run a project's batches gets none: the server says it once, when asked"""
  def claims(self, *answers):
    api = agent.Api(self.settings())
    with mock.patch.object(api, '_post', side_effect=list(answers)) as post, contextlib.redirect_stderr(io.StringIO()) as stderr:
      claimed = [api.claim() for _ in answers]
    return claimed, [call.args[1].get('check_access') for call in post.call_args_list], stderr.getvalue()

  def test_said_once(self):
    answer = {"request": None, "not_allowed": {"account": "runner", "projects": ["acme/cam1", "acme/cam2"]}}
    claimed, asked, stderr = self.claims(answer, {"request": {"id": "1"}})
    self.assertEqual((claimed, asked), ([None, {"id": "1"}], [True, None]))
    self.assertEqual(stderr.count("gets nothing to do from acme/cam1, acme/cam2: its account (runner) isn't a developer there"), 1, stderr)

  def test_nothing_to_say(self):
    # older servers don't answer it
    for answer in ({"request": None}, {"request": None, "not_allowed": None}):
      self.assertEqual(self.claims(answer), ([None], [True], ''))

  def test_asked_until_the_server_answers(self):
    from qaboard.http_client import ResultsError
    api = agent.Api(self.settings())
    with mock.patch.object(api, '_post', side_effect=[ResultsError("away"), {"request": None}, {"request": None}]) as post:
      with self.assertRaises(ResultsError):
        api.claim()
      api.claim(), api.claim()
    self.assertEqual([call.args[1].get('check_access') for call in post.call_args_list], [True, True, None])


class TestLoop(AgentTestCase):
  def test_once(self):
    api = FakeApi([self.request()])
    self.assertEqual(agent.loop(self.settings(), api, once=True, timeout=0), 0)
    self.assertEqual(len(self.calls()), 1)
    with mock.patch.object(agent.time, 'sleep'):
      self.assertEqual(agent.loop(self.settings(interval=0), FakeApi(), once=True, timeout=0), 0)

  def test_once_says_that_it_leaves(self):
    """Else a batch started just after waits for it, and no CI job is started (seen on a real GitLab)"""
    for requests in ([self.request()], []):
      api = FakeApi(requests)
      with mock.patch.object(agent.time, 'sleep'):
        agent.loop(self.settings(interval=0), api, once=True, timeout=0)
      self.assertEqual((api.busy[0], api.busy[-1]), (False, True))

  def test_a_job_that_never_reached_the_server_fails(self):
    from qaboard.http_client import ResultsError

    class Away(FakeApi):
      def claim(self, busy=False):
        raise ResultsError("connection refused")
    with mock.patch.object(agent.time, 'sleep'):
      self.assertEqual(agent.loop(self.settings(interval=0), Away(), once=True, timeout=0), 1)

  def test_the_command_needs_a_token_and_repositories(self):
    from qaboard.agent import run
    runner = CliRunner()
    with mock.patch.dict(os.environ, {"QABOARD_AGENT_TOKEN": ""}):
      result = runner.invoke(run, ['--repos', 'github.com/acme/*'])
    self.assertNotEqual(result.exit_code, 0)
    self.assertIn("QABOARD_AGENT_TOKEN", result.output)
    self.assertIn("--repos", runner.invoke(run, []).output)
    self.assertIn("choose one", runner.invoke(run, ['--repos', 'x/*', '--refs', 'main', '--all-branches']).output)
