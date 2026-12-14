"""
The windows runner: Jenkins builds on Windows hosts, that run a PowerShell script (qaboard_site_sirc/jenkins_windows.py).
Run with: uv run --with pytest python -m pytest deployments/sirc/cli/tests
The tests that run the scripts need PowerShell (`pwsh`, or $PWSH): GitHub's runners have it. Linux's PowerShell 7 is
not the Windows PowerShell 5.1 of the Windows hosts: the scripts pass the programs' arguments like 5.1 does.
"""
import os
import sys
import json
import shlex
import shutil
import tempfile
import unittest
import subprocess
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

import pytest
import requests

from qaboard.checks import OK, WARNING, ERROR
from qaboard_site_sirc.jenkins_windows import (CommandError, JenkinsWindowsRunner, bat_value, native_arg, powershell_line,
                                               ps_literal, split_command)

PWSH = os.environ.get('PWSH') or shutil.which('pwsh')
needs_pwsh = pytest.mark.skipif(not PWSH, reason="needs PowerShell (pwsh)")
site_package = Path(__file__).resolve().parent.parent


def run_context_of(command, output_dir: Path, **job_options):
  from qaboard.run import RunContext
  return RunContext(type='default', input_path=Path('input0'), database=Path(), platform='linux', configurations=[],
                    job_options={"type": "windows", "command_id": "abcdefgh-1234", **job_options}, output_dir=output_dir,
                    command=command)


def response(status, body=None, text=None):
  """A JSON response, or a web page with `text`"""
  r = requests.models.Response()
  r.status_code = status
  r._content = text.encode() if text is not None else json.dumps(body).encode() if body is not None else b''
  r.headers['Content-Type'] = 'text/html' if text is not None else 'application/json'
  r.request = requests.Request('GET', 'http://qa.test').prepare()
  return r


class FakeGet:
  """Replaces requests.get. `routes` maps paths to a response, or an exception to raise. Others are 404 web pages."""
  def __init__(self, routes):
    self.routes = routes

  def __call__(self, url, headers=None, params=None, **kwargs):
    route = self.routes.get(urlsplit(url).path)
    if isinstance(route, Exception):
      raise route
    return route if route is not None else response(404, text='<html><title>Not Found</title></html>')


def statuses(checks):
  return [c.status for c in checks]


class TempDirTestCase(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.tmp = Path(tmp.name).resolve()


# Labels, inputs, databases and tuning values come from batch files, the web app, the server: values, never code.
# ’ and ‘ are single quotes for PowerShell, not for the POSIX shell that shlex.quote quotes for.
VALUES = [
  "it's", "x' ; New-Item -Path PWNED1 ; '", "a && New-Item -Path PWNED2", "$(New-Item -Path PWNED3)",
  "b ; New-Item -Path PWNED4", "x\u2019; New-Item -Path PWNED5; echo \u2019", "\u2018`$(New-Item -Path PWNED6)\u201b",
  'say "hi" | Out-File PWNED7', 'C:\\dir with space\\', '', '{"threshold": 0.5}', '%USERNAME% ^& calc',
]


def qa_batch_command(values, subproject=None):
  """A run's command as `qa batch` writes it (qa.py: shell_value, shlex.quote)"""
  command = ' '.join(['qa', *(f'--label {shlex.quote(v)}' for v in values), 'run', '--input', shlex.quote('in.jpg')])
  return f"cd {shlex.quote(subproject)} && {command}" if subproject else command


class TestValuesStayValues(unittest.TestCase):
  """A run's command, as `qa batch` writes it, in PowerShell: its values are values, the command doesn't break"""
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    # where qa batch runs, and the runs' folders: their names are values too
    self.cwd = Path(tmp.name) / "it's $(New-Item -Path PWNED8) [x]"
    self.cwd.mkdir()
    self.addCleanup(os.chdir, os.getcwd())
    os.chdir(self.cwd)

  def script(self, command, user='alice'):
    output_dir = self.cwd / "output $(New-Item -Path PWNED9) 'x'"
    with mock.patch('qaboard_site_sirc.jenkins_windows.trigger_run', return_value={}), mock.patch('qaboard.config.user', user):
      JenkinsWindowsRunner(run_context_of(command, output_dir)).start(blocking=False)
    return output_dir / 'run.ps1'

  def test_values_are_single_quoted(self):
    script = self.script(qa_batch_command(VALUES, subproject='sub $(x)')).read_text()
    for value in VALUES:
      self.assertIn(ps_literal(native_arg(value)), script)
    self.assertIn("Set-Location -LiteralPath 'sub $(x)'; if ($?) { & 'qa' '--label'", script)
    self.assertIn("$Env:QA_USER = 'alice'", script)

  def test_the_commands_are_values_split_back(self):
    for value in VALUES:
      with self.subTest(value):
        self.assertEqual(split_command(qa_batch_command([value], subproject='a b')),
                         [('', ['cd', 'a b']), ('&&', ['qa', '--label', value, 'run', '--input', 'in.jpg'])])

  @needs_pwsh
  def test_powershell_runs_them_as_values(self):
    bin_dir = self.cwd / 'bin'
    bin_dir.mkdir()
    # qa: prints the arguments it gets
    (bin_dir / 'qa').write_text(f"#!{sys.executable}\nimport sys, json\nprint(json.dumps(sys.argv[1:]))\n")
    (bin_dir / 'qa').chmod(0o755)
    (self.cwd / "sub 'dir'").mkdir()
    script = self.script(qa_batch_command(VALUES, subproject="sub 'dir'"), user="bob\u2019; New-Item -Path PWNED10; \u2019")
    r = subprocess.run([PWSH, '-NoProfile', '-NonInteractive', '-File', str(script)], cwd=self.cwd, capture_output=True,
                       text=True, timeout=120, env={**os.environ, 'PATH': f"{bin_dir}{os.pathsep}{os.environ['PATH']}"})
    self.assertEqual(r.returncode, 0, r.stderr)
    self.assertEqual(json.loads(r.stdout.splitlines()[-1]), [*(x for v in VALUES for x in ('--label', v)), 'run', '--input', 'in.jpg'])
    self.assertEqual([p.name for p in self.cwd.rglob('PWNED*')], [])
    # in the run's folder, and its log
    self.assertIn('--label', (script.parent / 'log.txt').read_text(encoding='utf-8-sig'))

  @needs_pwsh
  def test_failures_stop_the_commands(self):
    output = subprocess.run([PWSH, '-NoProfile', '-NonInteractive', '-Command', powershell_line("false && echo no ; echo yes && echo also")],
                            capture_output=True, text=True, timeout=120).stdout
    self.assertEqual(output.split(), ['yes', 'also'])


class TestPowerShell(unittest.TestCase):
  def test_literals(self):
    self.assertEqual(ps_literal("it's"), "'it''s'")
    self.assertEqual(ps_literal("a\u2019b\u2018c"), "'a\u2019\u2019b\u2018\u2018c'")
    self.assertEqual(ps_literal('$(x) `n "y"'), "'$(x) `n \"y\"'")

  def test_native_arguments(self):
    # as programs read their command line: PowerShell 5.1 passes them as they are
    self.assertEqual([native_arg(a) for a in ['qa', '', 'a b', 'a"b', 'C:\\a b\\']], ['qa', '""', '"a b"', 'a\\"b', '"C:\\a b\\\\"'])

  def test_lines(self):
    self.assertEqual(powershell_line("qa run --input 'a b'"), "& 'qa' 'run' '--input' '\"a b\"'")
    self.assertEqual(powershell_line("cd x && qa run && qa wait ; echo done"),
                     "Set-Location -LiteralPath 'x'; if ($?) { & 'qa' 'run'; if ($?) { & 'qa' 'wait' } }; & 'echo' 'done'")
    self.assertEqual(powershell_line(['qa', "it's"]), "& 'qa' 'it''s'")
    # Windows paths keep their backslashes
    self.assertEqual(powershell_line('C:\\tools\\run.exe "C:\\Program Files\\x"'), "& 'C:\\tools\\run.exe' '\"C:\\Program Files\\x\"'")

  def test_shell_code_is_refused(self):
    for command in ['qa $(id)', 'qa `id`', 'qa | tee x', 'qa || echo failed', 'qa > out.txt', 'qa &', 'qa "$HOME"',
                    "qa 'x", 'qa "x', '&& qa', 'qa &&', 'qa ;; qa', '']:
      with self.subTest(command), self.assertRaises(CommandError):
        powershell_line(command)

  def test_start_says_what_it_refuses(self):
    with tempfile.TemporaryDirectory() as tmp, self.assertRaises(CommandError) as raised:
      JenkinsWindowsRunner(run_context_of('qa | tee x', Path(tmp) / 'out')).start(blocking=False)
    self.assertIn("`powershell`", str(raised.exception))

  def test_their_own_powershell(self):
    # callers that import the runner and write their own PowerShell
    class Context:
      def __init__(self, output_dir):
        self.output_dir, self.command, self.powershell = output_dir, 'build', '$x = 1; & build.exe $x'
    with tempfile.TemporaryDirectory() as tmp, mock.patch('qaboard_site_sirc.jenkins_windows.trigger_run', return_value={}):
      JenkinsWindowsRunner(Context(Path(tmp))).start(blocking=False)
      self.assertIn("& { $x = 1; & build.exe $x } | Tee-Object", (Path(tmp) / 'run.ps1').read_text())

  def test_bat_file(self):
    with tempfile.TemporaryDirectory() as tmp, mock.patch('qaboard_site_sirc.jenkins_windows.trigger_run', return_value={}) as trigger:
      output_dir = Path(tmp) / '100% done'
      JenkinsWindowsRunner(run_context_of('qa run', output_dir)).start(blocking=False)
      bat = (output_dir / 'run.bat').read_text()
    # -File: the path isn't read as PowerShell code. % would be a variable in cmd.exe
    self.assertIn('powershell -ExecutionPolicy Bypass -File "', bat)
    self.assertIn('100%% done', bat)
    self.assertTrue(trigger.call_args.kwargs['task'].endswith('run.bat'))
    with self.assertRaises(CommandError):
      bat_value('a"b')

  def test_environment_names(self):
    from qaboard_site_sirc.jenkins_windows import build_powershell_env
    with self.assertRaises(CommandError):
      build_powershell_env({'X = 1; calc; $Env:Y': 'v'})


class TestRegistered(unittest.TestCase):
  def test_entry_point(self):
    """`qa batch --runner windows` finds the runner by the site package's entry point"""
    import tomllib
    from importlib.metadata import EntryPoint
    project = tomllib.loads((site_package / 'pyproject.toml').read_text())['project']
    value = project['entry-points']['qaboard.runners']['windows']
    entry_point = EntryPoint(name='windows', value=value, group='qaboard.runners')
    from qaboard.runners import site_runners
    with mock.patch('qaboard.site_config.site_entry_points', return_value=[entry_point]), \
         mock.patch.dict(os.environ, {'QABOARD_IGNORE_SITE': ''}):
      self.assertEqual(site_runners(), {'windows': JenkinsWindowsRunner})

  def test_the_former_module(self):
    """Code that imports it from qaboard gets the same module, while it moves its imports"""
    from qaboard_site_sirc import jenkins_windows
    sys.modules.pop('qaboard.runners.jenkins_windows', None)
    from qaboard.runners import jenkins_windows as former  # noqa: F401
    self.assertIs(sys.modules['qaboard.runners.jenkins_windows'], jenkins_windows)
    from qaboard.runners.jenkins_windows import trigger_run, poll_jenkins_status  # noqa: F401
    self.assertIs(trigger_run, jenkins_windows.trigger_run)
    from qaboard.runners import JenkinsWindowsRunner as former_runner
    self.assertIs(former_runner, jenkins_windows.JenkinsWindowsRunner)


class TestBuildPowershellEnv(unittest.TestCase):
  def env_lines(self, **context_env):
    from qaboard_site_sirc.jenkins_windows import build_powershell_env
    return build_powershell_env(context_env)

  def test_plain_env_vars(self):
    self.assertEqual(self.env_lines(FOO='bar'), ["$Env:FOO = 'bar'"])

  def test_single_quotes_are_escaped(self):
    # PowerShell escapes single quotes by doubling them
    self.assertEqual(self.env_lines(MSG="it's here"), ["$Env:MSG = 'it''s here'"])

  def test_prepend_path_string(self):
    # a plain string is a single directory prepended to the inherited PATH
    self.assertEqual(self.env_lines(prepend_path='C:\\tools\\bin'), ["$Env:PATH = 'C:\\tools\\bin;' + $env:PATH"])

  def test_prepend_path_list(self):
    lines = self.env_lines(prepend_path=['C:\\a', 'C:\\b'])
    self.assertEqual(lines, ["$Env:PATH = 'C:\\a;C:\\b;' + $env:PATH"])

  def test_prepend_path_tuple(self):
    lines = self.env_lines(prepend_path=('C:\\a', 'C:\\b'))
    self.assertEqual(lines, ["$Env:PATH = 'C:\\a;C:\\b;' + $env:PATH"])

  def test_prepend_path_with_other_vars(self):
    lines = self.env_lines(prepend_path='C:\\tools', FOO='bar')
    self.assertEqual(lines, ["$Env:PATH = 'C:\\tools;' + $env:PATH", "$Env:FOO = 'bar'"])

  def test_prepend_path_escaped(self):
    self.assertEqual(self.env_lines(prepend_path="C:\\it's"), ["$Env:PATH = 'C:\\it''s;' + $env:PATH"])

  def test_prepend_path_ignores_custom_path(self):
    # a regular PATH key would overwrite the prepended value since it's rendered after
    import qaboard_site_sirc.jenkins_windows  # noqa: F401
    with mock.patch('qaboard_site_sirc.jenkins_windows.ui') as secho:
      lines = self.env_lines(prepend_path='C:\\tools', PATH='C:\\evil')
    self.assertEqual(lines, ["$Env:PATH = 'C:\\tools;' + $env:PATH"])
    self.assertTrue(any('PATH' in str(call) for call in secho.mock_calls))

  def test_prepend_path_falsy_is_ignored(self):
    self.assertEqual(self.env_lines(prepend_path=None), [])
    self.assertEqual(self.env_lines(prepend_path=''), [])
    self.assertEqual(self.env_lines(prepend_path=[]), [])


class TestJenkinsWindowsRunner(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.addCleanup(self.tmp.cleanup)
    self.output_root = Path(self.tmp.name)
    # other tests may leave us in a deleted directory
    self.addCleanup(os.chdir, os.getcwd())
    os.chdir(self.tmp.name)
    # make sure an env var set in another test doesn't leak into the defaults
    os.environ.pop('QA_RUNNER_ERROR_ACTION', None)

  def run_ps1(self, **job_options):
    from qaboard_site_sirc.jenkins_windows import JenkinsWindowsRunner
    run_context = run_context_of('echo hi', self.output_root / 'output0', **job_options)
    with mock.patch('qaboard_site_sirc.jenkins_windows.trigger_run', return_value={}):
      JenkinsWindowsRunner(run_context).start(blocking=False)
    return (run_context.output_dir / 'run.ps1').read_text()

  def test_context_with_custom_env_vars(self):
    # external callers (e.g. the delivery flow) pass custom node env vars via the
    # run context's `env` mapping; start() must write them as $Env:KEY = 'value' lines
    from qaboard_site_sirc.jenkins_windows import JenkinsWindowsRunner

    class EnvRunContext:
      def __init__(self, output_dir):
        self.output_dir = output_dir
        self.command = 'echo hi'
        self.env = {'CI': 'true'}

    output_dir = self.output_root / 'custom-env'
    with mock.patch('qaboard_site_sirc.jenkins_windows.trigger_run', return_value={}):
      JenkinsWindowsRunner(EnvRunContext(output_dir)).start(blocking=False)
    content = (output_dir / 'run.ps1').read_text()
    self.assertIn("$Env:CI = 'true'", content)

  def test_context_with_prepend_path(self):
    # the delivery flow can pass `prepend_path` in the run context's env mapping:
    # start() must prepend the directories to the inherited PATH, before the command
    from qaboard_site_sirc.jenkins_windows import JenkinsWindowsRunner

    class EnvRunContext:
      def __init__(self, output_dir):
        self.output_dir = output_dir
        self.command = 'echo hi'
        self.env = {'prepend_path': 'C:\\tools\\bin', 'CI': 'true'}

    output_dir = self.output_root / 'prepend-path'
    with mock.patch('qaboard_site_sirc.jenkins_windows.trigger_run', return_value={}):
      JenkinsWindowsRunner(EnvRunContext(output_dir)).start(blocking=False)
    content = (output_dir / 'run.ps1').read_text()
    self.assertIn("$Env:PATH = 'C:\\tools\\bin;' + $env:PATH", content)
    self.assertIn("$Env:CI = 'true'", content)
    # the PATH must be prepended before the command runs, and never set to the literal text
    self.assertLess(content.index("$Env:PATH ="), content.index("& 'echo' 'hi'"))
    self.assertNotIn("$env:PATH'", content)

  def test_default_error_action(self):
    self.assertIn('$ErrorActionPreference = "Stop"', self.run_ps1())

  def test_env_error_action(self):
    os.environ['QA_RUNNER_ERROR_ACTION'] = 'Continue'
    self.addCleanup(os.environ.pop, 'QA_RUNNER_ERROR_ACTION', None)
    self.assertIn('$ErrorActionPreference = "Continue"', self.run_ps1())

  def test_invalid_env_error_action_falls_back(self):
    os.environ['QA_RUNNER_ERROR_ACTION'] = 'Bogus'
    self.addCleanup(os.environ.pop, 'QA_RUNNER_ERROR_ACTION', None)
    with mock.patch('qaboard_site_sirc.jenkins_windows.ui') as secho:
      content = self.run_ps1()
    self.assertIn('$ErrorActionPreference = "Stop"', content)
    self.assertTrue(any('Bogus' in str(c) for c in secho.mock_calls))

  def test_context_without_job_options_attribute(self):
    # regression: external callers (e.g. CI scripts) may pass a duck-typed
    # context without a job_options attribute; start() must not raise
    from qaboard_site_sirc.jenkins_windows import JenkinsWindowsRunner

    class BareRunContext:
      def __init__(self, output_dir):
        self.output_dir = output_dir
        self.command = 'echo hi'

    output_dir = self.output_root / 'bare'
    with mock.patch('qaboard_site_sirc.jenkins_windows.trigger_run', return_value={}):
      JenkinsWindowsRunner(BareRunContext(output_dir)).start(blocking=False)
    content = (output_dir / 'run.ps1').read_text()
    self.assertIn('$ErrorActionPreference = "Stop"', content)


class TestJenkinsTrigger(unittest.TestCase):
  def test_the_trigger_says_who_and_which_project(self):
    # Without a token, the server only starts the Jenkins jobs of the project's qaboard.yaml
    import requests
    from qaboard_site_sirc import jenkins_windows
    answer = mock.MagicMock(status_code=200)
    answer.json.return_value = {"status": "pending", "url": "http://jenkins/queue/item/7/"}
    with mock.patch.object(requests, 'post', return_value=answer) as post, \
         mock.patch.object(jenkins_windows, 'get_jenkins_config', return_value={"build_url": "http://jenkins/job/windows", "token": None}), \
         mock.patch.object(jenkins_windows, 'api_headers', {"Content-Type": "application/json", "Authorization": "Bearer qab_pat_x"}), \
         mock.patch.object(jenkins_windows, 'project_name', return_value="group/repo"), \
         mock.patch.object(sys.modules['qaboard.config'], 'commit_id', "abc123"):
      jenkins_windows.trigger_run("echo hi")
    self.assertTrue(post.call_args.args[0].endswith("/jenkins/build/trigger/"))
    self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer qab_pat_x")
    data = post.call_args.kwargs["json"]
    self.assertEqual((data["project"], data["commit"], data["build_url"], data["params"]), ("group/repo", "abc123", "http://jenkins/job/windows", {"task": "echo hi"}))
    self.assertIn("token", data)

  def test_status_checks_say_which_project(self):
    # a batch's token only checks the builds of the Jenkins jobs of its project
    import requests
    from qaboard_site_sirc import jenkins_windows
    answer = mock.MagicMock(status_code=200)
    answer.json.return_value = {"status": "running"}
    with mock.patch.object(requests.Session, 'post', return_value=answer) as post, \
         mock.patch.object(jenkins_windows, 'project_name', return_value="group/repo"), \
         mock.patch.object(sys.modules['qaboard.config'], 'commit_id', "abc123"):
      self.assertEqual(jenkins_windows.build_status({"web_url": "http://jenkins/job/windows/12/"}), "running")
    self.assertTrue(post.call_args.args[0].endswith("/jenkins/build/"))
    self.assertEqual(post.call_args.kwargs["json"], {"web_url": "http://jenkins/job/windows/12/", "project": "group/repo", "commit": "abc123"})


class TestJenkinsPolling(unittest.TestCase):
  POLL_ENV_VARS = ('QA_JENKINS_TIMEOUT', 'QA_JENKINS_STATUS_INTERVAL')

  def setUp(self):
    # env vars set in another test or in the environment must not leak into the defaults
    for var in self.POLL_ENV_VARS:
      os.environ.pop(var, None)
      self.addCleanup(os.environ.pop, var, None)

  def resolve(self, **kwargs):
    from qaboard_site_sirc.jenkins_windows import resolve_poll_settings
    return resolve_poll_settings(**kwargs)

  def poll(self, statuses, **kwargs):
    # Monkeypatch build_status to go through `statuses` then stay on the last one,
    # and time.sleep so polling is instant.
    from qaboard_site_sirc.jenkins_windows import poll_jenkins_status
    remaining = iter(statuses)
    with mock.patch('qaboard_site_sirc.jenkins_windows.build_status', side_effect=lambda _: next(remaining, statuses[-1])), \
         mock.patch('qaboard_site_sirc.jenkins_windows.time.sleep') as sleep:
      success = poll_jenkins_status({'url': 'http://jenkins/job/1/'}, **kwargs)
    return success, sleep

  def test_defaults(self):
    self.assertEqual(self.resolve(), (2 * 60 * 60, 30))

  def test_env_overrides_defaults(self):
    with mock.patch.dict(os.environ, {'QA_JENKINS_TIMEOUT': '600', 'QA_JENKINS_STATUS_INTERVAL': '10'}):
      self.assertEqual(self.resolve(), (600, 10))

  def test_params_override_env(self):
    with mock.patch.dict(os.environ, {'QA_JENKINS_TIMEOUT': '600', 'QA_JENKINS_STATUS_INTERVAL': '10'}):
      self.assertEqual(self.resolve(timeout_seconds=100, interval_seconds=5), (100, 5))

  def test_invalid_env_falls_back_to_defaults(self):
    import qaboard_site_sirc.jenkins_windows  # noqa: F401
    with mock.patch.dict(os.environ, {'QA_JENKINS_TIMEOUT': 'two hours', 'QA_JENKINS_STATUS_INTERVAL': ''}), mock.patch('qaboard_site_sirc.jenkins_windows.ui') as secho:
      self.assertEqual(self.resolve(), (2 * 60 * 60, 30))
    self.assertTrue(any('QA_JENKINS_TIMEOUT' in str(call) for call in secho.mock_calls))

  def test_inf_env_falls_back_to_defaults(self):
    # int(float('inf')) raises OverflowError (not ValueError): it must be caught, falling back with a warning
    import qaboard_site_sirc.jenkins_windows  # noqa: F401
    with mock.patch.dict(os.environ, {'QA_JENKINS_TIMEOUT': 'inf', 'QA_JENKINS_STATUS_INTERVAL': 'nan'}), mock.patch('qaboard_site_sirc.jenkins_windows.ui') as secho:
      self.assertEqual(self.resolve(), (2 * 60 * 60, 30))
    self.assertTrue(any('QA_JENKINS_TIMEOUT' in str(call) for call in secho.mock_calls))

  def test_inf_param_falls_back_to_defaults(self):
    import qaboard_site_sirc.jenkins_windows  # noqa: F401
    with mock.patch('qaboard_site_sirc.jenkins_windows.ui') as secho:
      self.assertEqual(self.resolve(timeout_seconds=float('inf')), (2 * 60 * 60, 30))
    self.assertTrue(any('timeout_seconds' in str(call) for call in secho.mock_calls))

  def test_fractional_values_are_truncated_to_ints(self):
    with mock.patch('qaboard_site_sirc.jenkins_windows.ui'):
      self.assertEqual(self.resolve(timeout_seconds=30.9, interval_seconds=10.2), (30, 10))
      # a positive fraction below 1 truncates to 0, which is invalid and falls back to the default
      self.assertEqual(self.resolve(interval_seconds=0.5), (2 * 60 * 60, 30))

  def test_running_then_success(self):
    success, sleep = self.poll(['running', 'success'])
    self.assertTrue(success)
    self.assertEqual(sleep.call_args_list, [mock.call(30)])

  def test_running_until_timeout(self):
    success, sleep = self.poll(['running'], timeout_seconds=90, interval_seconds=30)
    self.assertFalse(success)
    self.assertEqual(sleep.call_count, 3)
    sleep.assert_called_with(30)

  def test_logs_via_secho(self):
    from qaboard_site_sirc.jenkins_windows import poll_jenkins_status
    with mock.patch('qaboard_site_sirc.jenkins_windows.build_status', side_effect=['running', 'BLOCKED', 'success']), \
         mock.patch('qaboard_site_sirc.jenkins_windows.time.sleep'), \
         mock.patch('qaboard_site_sirc.jenkins_windows.ui') as secho:
      self.assertTrue(poll_jenkins_status({'url': 'http://jenkins/job/1/'}))
    secho_messages = [call.args[0] for call in secho.mock_calls]
    self.assertTrue(any('status: BLOCKED' in message for message in secho_messages))
    self.assertTrue(any('finished with status: success' in message for message in secho_messages))

  def wait_for(self, statuses, should_print_log=True):
    # Like self.poll, but through wait_for_build, capturing print_log, secho and any raised exception.
    from qaboard_site_sirc.jenkins_windows import wait_for_build
    remaining = iter(statuses)
    with mock.patch('qaboard_site_sirc.jenkins_windows.build_status', side_effect=lambda _: next(remaining, statuses[-1])) as build_status, \
         mock.patch('qaboard_site_sirc.jenkins_windows.time.sleep'), \
         mock.patch('qaboard_site_sirc.jenkins_windows.print_log') as print_log, \
         mock.patch('qaboard_site_sirc.jenkins_windows.ui') as secho:
      raised = None
      try:
        wait_for_build({'web_url': 'http://jenkins/job/1/', 'url': 'http://jenkins/job/1/'}, should_print_log)
      except Exception as e:
        raised = e
    return build_status, print_log, secho, raised

  def test_wait_for_build_prints_log_when_asked(self):
    build_status, print_log, secho, raised = self.wait_for(['running', 'success'], should_print_log=True)
    self.assertIsNone(raised)
    print_log.assert_called_once_with('http://jenkins/job/1/consoleText')

  def test_wait_for_build_skips_log_when_not_asked(self):
    build_status, print_log, secho, raised = self.wait_for(['success'], should_print_log=False)
    self.assertIsNone(raised)
    print_log.assert_not_called()

  def test_wait_for_build_failure_raises_with_error_messages(self):
    build_status, print_log, secho, raised = self.wait_for(['running', 'failed'])
    self.assertIsNotNone(raised)
    messages = [str(call) for call in secho.mock_calls]
    self.assertTrue(any('The Jenkins job ended with status failed: http://jenkins/job/1/' in m for m in messages))
    self.assertIn('call.error(', ' '.join(messages))

  def test_wait_for_build_success_prints_no_error(self):
    build_status, print_log, secho, raised = self.wait_for(['success'])
    self.assertIsNone(raised)
    self.assertFalse(any('error' in str(call) for call in secho.mock_calls))

  def test_wait_for_build_does_not_poll_again_after_the_loop(self):
    # regression: wait_for_build used to call build_status once more after the poll loop ended
    build_status, print_log, secho, raised = self.wait_for(['running', 'failed'])
    self.assertEqual(build_status.call_count, 2)

  def test_invalid_interval_env_warns(self):
    import qaboard_site_sirc.jenkins_windows  # noqa: F401
    with mock.patch.dict(os.environ, {'QA_JENKINS_STATUS_INTERVAL': 'nan'}), mock.patch('qaboard_site_sirc.jenkins_windows.ui') as secho:
      self.assertEqual(self.resolve(), (2 * 60 * 60, 30))
    self.assertTrue(any('QA_JENKINS_STATUS_INTERVAL' in str(call) for call in secho.mock_calls))

  def test_non_positive_env_falls_back(self):
    import qaboard_site_sirc.jenkins_windows  # noqa: F401
    with mock.patch.dict(os.environ, {'QA_JENKINS_TIMEOUT': '0'}), mock.patch('qaboard_site_sirc.jenkins_windows.ui') as secho:
      self.assertEqual(self.resolve(), (2 * 60 * 60, 30))
    self.assertTrue(any('QA_JENKINS_TIMEOUT' in str(call) for call in secho.mock_calls))

  def test_non_positive_params_fall_back(self):
    import qaboard_site_sirc.jenkins_windows  # noqa: F401
    with mock.patch('qaboard_site_sirc.jenkins_windows.ui') as secho:
      self.assertEqual(self.resolve(timeout_seconds=0, interval_seconds=-5), (2 * 60 * 60, 30))
    messages = [str(call) for call in secho.mock_calls]
    self.assertTrue(any('timeout_seconds' in m for m in messages))
    self.assertTrue(any('interval_seconds' in m for m in messages))

  def test_non_numeric_params_fall_back(self):
    import qaboard_site_sirc.jenkins_windows  # noqa: F401
    with mock.patch('qaboard_site_sirc.jenkins_windows.ui') as secho:
      self.assertEqual(self.resolve(timeout_seconds='two hours'), (2 * 60 * 60, 30))
    self.assertTrue(any('timeout_seconds' in str(call) for call in secho.mock_calls))


class TestJenkinsRunner(TempDirTestCase):
  def doctor(self, get=None, env=None, **job_options):
    from qaboard_site_sirc.jenkins_windows import JenkinsWindowsRunner
    with mock.patch.dict(os.environ, env or {}), mock.patch('requests.get', get or FakeGet({})):
      for name in ('QA_RUNNERS_JENKINS_BUILD_URL', 'QA_RUNNERS_JENKINS_TOKEN'):
        if name not in (env or {}):
          os.environ.pop(name, None)
      return list(JenkinsWindowsRunner.doctor({'cwd': '/home/alice/project', **job_options}))

  def test_not_configured(self):
    checks = self.doctor()
    self.assertEqual(statuses(checks), [ERROR])
    self.assertIn('build_url:', checks[0].fix)
    self.assertIn('/docs/jenkins-integration', checks[0].fix)
    checks = self.doctor(env={'QA_RUNNERS_JENKINS_TOKEN': '1234'}, build_url='http://j/job/x')
    self.assertIn('ignores qaboard.yaml', checks[0].message)
    self.assertEqual(statuses(self.doctor(build_url='jenkins/job/x')), [ERROR])

  def test_configured(self):
    url = 'https://jenkins.example/job/team/job/WindowsExecutor'
    get = FakeGet({'/job/team/job/WindowsExecutor/api/json': response(403, {})})
    checks = self.doctor(get, build_url=url, token='1234')
    self.assertEqual([c.name for c in checks], ['Jenkins job', 'Jenkins', 'Windows paths'])
    self.assertEqual(statuses(checks)[:2], [OK, OK])
    self.assertNotIn('1234', ' '.join(f"{c.message} {c.fix}" for c in checks))
    # no mapping for /home/alice/project
    self.assertEqual(checks[2].status, WARNING)
    self.assertIn('QABOARD_PATH_MAPPINGS', checks[2].fix)
    checks = self.doctor(FakeGet({}), build_url=url)
    self.assertEqual(statuses(checks)[:3], [OK, WARNING, ERROR])
    self.assertIn('no such job', checks[2].message)
    checks = self.doctor(FakeGet({'/job/team/job/WindowsExecutor/api/json': requests.ConnectionError()}), build_url=url, token='1')
    self.assertEqual(checks[1].status, WARNING)

  def test_credentials_in_url(self):
    url = 'https://alice:jenkinsapitoken@jenkins.example/job/team/job/WindowsExecutor'
    for get in (FakeGet({}), FakeGet({'/job/team/job/WindowsExecutor/api/json': requests.ConnectionError()}), FakeGet({'/job/team/job/WindowsExecutor/api/json': response(500, {})})):
      checks = self.doctor(get, build_url=url, token='1')
      self.assertNotIn('jenkinsapitoken', ' '.join(f"{c.message} {c.fix}" for c in checks))
    checks = self.doctor(build_url='ftp://alice:jenkinsapitoken@x')
    self.assertNotIn('jenkinsapitoken', checks[0].message)

  def test_test_build_still_running(self):
    from qaboard_site_sirc.jenkins_windows import JenkinsWindowsRunner
    options = {'command_id': 'abcdefgh-1', 'batch_dir': str(self.tmp / 'batch')}
    with mock.patch('qaboard_site_sirc.jenkins_windows.trigger_run', return_value={'web_url': 'https://j/job/x/12/'}), \
         mock.patch('qaboard_site_sirc.jenkins_windows._poll_jenkins_status', return_value='running'):
      checks = list(JenkinsWindowsRunner.doctor_test_job(options))
    self.assertEqual(checks[-1].status, WARNING)
    self.assertIn('still running', checks[-1].message)
    self.assertIn('https://j/job/x/12/', checks[-1].message)
    # the build may still write there
    self.assertTrue((self.tmp / 'batch' / 'doctor' / 'abcdefgh' / 'run.bat').exists())
    self.assertIn('rm -r', checks[-1].fix)
    with mock.patch('qaboard_site_sirc.jenkins_windows.trigger_run', return_value={'web_url': 'https://j/job/x/12/'}), \
         mock.patch('qaboard_site_sirc.jenkins_windows._poll_jenkins_status', return_value='failure'):
      checks = list(JenkinsWindowsRunner.doctor_test_job(options))
    self.assertIn('ended as failure', checks[-1].message)
    self.assertFalse((self.tmp / 'batch' / 'doctor' / 'abcdefgh').exists())


