"""
Tests for qaboard/ui.py, how `qa` talks to people: colors only where they are read (terminals, CI logs), never with
NO_COLOR; stdout stays plain for scripts; errors say what to do, without tracebacks.
"""
import io
import os
import sys
import tempfile
import unittest
import subprocess
from pathlib import Path
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout

import click
from click.testing import CliRunner

from qaboard import ui
from qaboard.terminal import CI_VARIABLES

ESC = '\x1b['
# what tells colors apart, removed to test the choices one by one
COLOR_VARIABLES = ('NO_COLOR', 'FORCE_COLOR', 'CLICOLOR_FORCE', 'QA_COLOR', 'TERM', 'COLUMNS', *CI_VARIABLES)


def clean_env(**env):
  return mock.patch.dict(os.environ, {**{k: v for k, v in os.environ.items() if k not in COLOR_VARIABLES}, **env}, clear=True)


class Terminal(io.StringIO):
  """A stream that says it's a terminal, on a file descriptor"""
  def __init__(self, fd=2):
    super().__init__()
    self.fd = fd
  def isatty(self):
    return True
  def fileno(self):
    return self.fd


class Pipe(io.StringIO):
  """A stream on a file descriptor that is not a terminal, like `qa ... 2> log.txt` or a CI job's"""
  def __init__(self, fd=2):
    super().__init__()
    self.fd = fd
  def fileno(self):
    return self.fd


def stderr_of(function, stream=None, **env):
  stream = stream if stream is not None else io.StringIO()
  with clean_env(**env), redirect_stderr(stream):
    function()
  return stream.getvalue()


class TestColors(unittest.TestCase):
  def test_no_colors_when_piped(self):
    output = stderr_of(lambda: ui.error("Boom", hint="Fix it"), Pipe())
    self.assertEqual(output, "error: Boom\nhint: Fix it\n")

  def test_colors_on_terminals(self):
    output = stderr_of(lambda: ui.error("Boom", hint="Fix it"), Terminal())
    self.assertIn(ESC, output)
    self.assertEqual(click.unstyle(output), "error: Boom\nhint: Fix it\n")

  def test_no_color(self):
    self.assertEqual(stderr_of(lambda: ui.warning("Careful"), Terminal(), NO_COLOR='1'), "warning: Careful\n")
    self.assertEqual(stderr_of(lambda: ui.warning("Careful"), Terminal(), QA_COLOR='never'), "warning: Careful\n")
    # NO_COLOR wins over everything
    self.assertNotIn(ESC, stderr_of(lambda: ui.warning("Careful"), Terminal(), NO_COLOR='1', FORCE_COLOR='1', CI='true'))
    # an empty NO_COLOR doesn't count (no-color.org)
    self.assertIn(ESC, stderr_of(lambda: ui.warning("Careful"), Terminal(), NO_COLOR=''))

  def test_force_color(self):
    for env in [{'FORCE_COLOR': '1'}, {'CLICOLOR_FORCE': '1'}, {'QA_COLOR': 'always'}]:
      with self.subTest(env):
        self.assertIn(ESC, stderr_of(lambda: ui.warning("Careful"), Pipe(), **env))
    self.assertNotIn(ESC, stderr_of(lambda: ui.warning("Careful"), Pipe(), FORCE_COLOR='0'))

  def test_ci_logs_have_colors_on_stderr_not_stdout(self):
    """CI logs are read in web pages that render colors. stdout stays plain: scripts read it."""
    for name in ('CI', 'GITLAB_CI', 'GITHUB_ACTIONS', 'JENKINS_URL', 'TF_BUILD'):
      with self.subTest(name):
        self.assertIn(ESC, stderr_of(lambda: ui.error("Boom"), Pipe(fd=2), **{name: 'true'}))
        with clean_env(**{name: 'true'}):
          self.assertFalse(ui.use_color(Pipe(fd=1)))
          self.assertEqual(ui.click_color(), None if _real_stderr_fd() != 2 else True)
    # what tests capture has no file descriptor: plain
    self.assertNotIn(ESC, stderr_of(lambda: ui.error("Boom"), io.StringIO(), CI='true'))

  def test_ci_colors_with_a_dumb_term(self):
    """CI runners often set TERM=dumb: rich would drop the colors we chose"""
    with clean_env(CI='true', TERM='dumb'):
      self.assertIsNotNone(ui.console(Pipe(fd=2)).color_system)
    with clean_env(FORCE_COLOR='1', TERM='dumb'):
      self.assertIsNotNone(ui.console(Pipe(fd=1)).color_system)

  def test_ci_tables_are_wide(self):
    with clean_env(CI='true'):
      self.assertEqual(ui.width(), 160)
      self.assertEqual(ui.console(Pipe(fd=1)).width, 160)
    with clean_env(CI='true', COLUMNS='200'):
      self.assertEqual(ui.width(), 200)
    with clean_env():
      self.assertIsNone(ui.width())

  def test_dumb_terminals(self):
    self.assertNotIn(ESC, stderr_of(lambda: ui.warning("Careful"), Terminal(), TERM='dumb'))

  def test_click_context_color(self):
    """`qa run` keeps colors in its logs (ctx.color=True), but stdout piped elsewhere stays plain; ctx.color=False is no colors"""
    for ctx_color, stream, colored in [(True, Pipe(fd=2), True), (True, Pipe(fd=1), False), (True, io.StringIO(), True), (False, Terminal(), False)]:
      with self.subTest(ctx_color=ctx_color, stream=stream), clean_env():
        with click.Context(click.Command('x'), color=ctx_color):
          self.assertEqual(ui.use_color(stream), colored)

  def test_click_color(self):
    with clean_env():
      self.assertIsNone(ui.click_color())
      self.assertTrue(ui.click_color(keeps_log_colors=True))
    with clean_env(NO_COLOR='1'):
      self.assertFalse(ui.click_color(keeps_log_colors=True))
    with clean_env(FORCE_COLOR='1'):
      self.assertTrue(ui.click_color())


def _real_stderr_fd():
  try:
    return sys.stderr.fileno()
  except Exception:
    return None


class TestSymbols(unittest.TestCase):
  def test_symbols_on_terminals_only(self):
    class Utf8Terminal(Terminal):
      encoding = 'utf-8'
    class Cp1252Terminal(Terminal):
      encoding = 'cp1252'
    with clean_env():
      self.assertEqual(ui.symbol(True, Utf8Terminal()), '✓')
      self.assertEqual(ui.symbol(False, Utf8Terminal()), '✗')
      self.assertEqual(ui.symbol(False, Pipe()), 'FAILED')
      # e.g. Windows' legacy consoles
      self.assertEqual(ui.symbol(True, Cp1252Terminal()), 'ok')

  def test_success(self):
    class Utf8Terminal(Terminal):
      encoding = 'utf-8'
    self.assertEqual(stderr_of(lambda: ui.success("Signed in."), Pipe()), "Signed in.\n")
    self.assertEqual(click.unstyle(stderr_of(lambda: ui.success("Signed in."), Utf8Terminal())), "✓ Signed in.\n")


class TestMessages(unittest.TestCase):
  def test_multiline_messages_and_hints(self):
    output = stderr_of(lambda: ui.error("Boom\nmore about it", hint=["First", None, "Second"]))
    self.assertEqual(output, "error: Boom\n       more about it\nhint: First\nhint: Second\n")

  def test_details_only_when_verbose(self):
    self.assertEqual(stderr_of(lambda: ui.warning("Failed", details="the payload")), "warning: Failed\n")
    self.assertIn("the payload", stderr_of(lambda: ui.warning("Failed", details="the payload"), QA_VERBOSE='1'))

  def test_fail_exits(self):
    with clean_env(), redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit) as raised:
      ui.fail("Boom", hint="Fix it", code=3)
    self.assertEqual(raised.exception.code, 3)
    self.assertEqual(stderr.getvalue(), "error: Boom\nhint: Fix it\n")

  def test_qa_error_in_a_command(self):
    @click.command()
    def command():
      raise ui.QAError("No batch named 'nope'", hint="Batches: a, b")
    with clean_env():
      result = CliRunner().invoke(command)
    self.assertEqual(result.exit_code, 1)
    self.assertEqual(result.output, "error: No batch named 'nope'\nhint: Batches: a, b\n")
    self.assertNotIn('Traceback', result.output)

  def test_request_problems(self):
    import requests
    self.assertEqual(ui.request_problem(requests.ConnectionError("HTTPConnectionPool(host='x', port=9): Max retries exceeded with url: / (Caused by NewConnectionError(\"[Errno 111] Connection refused\"))")), "connection refused")
    self.assertEqual(ui.request_problem(requests.ConnectionError("Failed to resolve 'qa.nowhere' ([Errno -2] Name or service not known)")), "unknown host")
    self.assertEqual(ui.request_problem(requests.Timeout("Read timed out.")), "timed out")
    self.assertIn("TLS certificate is not trusted", ui.request_problem(requests.exceptions.SSLError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")))
    self.assertTrue(ui.is_connection_error(requests.ConnectionError()))
    self.assertTrue(ui.is_connection_error(requests.Timeout()))
    self.assertFalse(ui.is_connection_error(ValueError()))

  def test_yaml_problem(self):
    import yaml
    try:
      yaml.safe_load("a: [\n")
    except yaml.YAMLError as e:
      self.assertRegex(ui.yaml_problem(e), r"\(line \d+, column \d+\)$")


class TestTables(unittest.TestCase):
  def test_tables_without_colors_when_not_a_terminal(self):
    stream = Pipe(fd=1)
    with clean_env():
      ui.print_table(['input', 'status'], [['a.jpg', 'ok'], ['b.jpg', None]], stream=stream)
    output = stream.getvalue()
    self.assertNotIn(ESC, output)
    self.assertIn('a.jpg', output)
    self.assertIn('input', output)

  def test_markup_is_not_interpreted(self):
    stream = Pipe(fd=1)
    with clean_env():
      ui.print_table(['name'], [['[bold]x[/bold] :smile:']], stream=stream)
    self.assertIn('[bold]x[/bold] :smile:', stream.getvalue())

  def test_rich_output_only_on_terminals(self):
    with clean_env():
      self.assertTrue(ui.rich_output(Terminal(fd=1)))
      self.assertFalse(ui.rich_output(Pipe(fd=1)))
    with clean_env(CI='true'):
      self.assertFalse(ui.rich_output(Pipe(fd=1)))


class TestUsageErrors(unittest.TestCase):
  """Click's usage errors, in the style of the other errors (ui.Group). The exit code stays 2."""
  def cli(self):
    @click.group(cls=ui.Group)
    @click.option('--label')
    def qa(label):
      pass
    @qa.command()
    @click.option('--input', required=True)
    @click.option('--runner', type=click.Choice(['local', 'lsf']))
    def run(input, runner):
      pass
    @qa.command()
    def batch():
      raise click.UsageError("Use either batches or --runs-file, not both.")
    @qa.group()
    def auth():
      pass
    @auth.command()
    def login():
      pass
    return qa

  def invoke(self, *args):
    with clean_env():
      result = CliRunner().invoke(self.cli(), args, prog_name='qa')
    self.assertEqual(result.exit_code, 2, result.output)
    self.assertNotIn('Traceback', result.output)
    return result.output

  def test_unknown_option(self):
    self.assertEqual(self.invoke('run', '--inptu', 'a'), (
      "Usage: qa run [OPTIONS]\n"
      "\n"
      "error: No such option: --inptu\n"
      "hint: Did you mean `--input`?\n"
      "hint: Try `qa run --help`\n"
    ))
    self.assertIn("error: No such option: --lable\nhint: Did you mean `--label`?\nhint: Try `qa --help`\n", self.invoke('--lable', 'x', 'run'))
    self.assertIn("error: No such option: --zzz\nhint: Try `qa run --help`\n", self.invoke('run', '--zzz'))

  def test_unknown_command(self):
    output = self.invoke('batc')
    self.assertTrue(output.startswith("Usage: qa [OPTIONS] COMMAND [ARGS]...\n\nerror: No such command"), output)
    self.assertIn("hint: Try `qa --help`", output)
    if hasattr(click.exceptions, 'NoSuchCommand'):  # click 8.2+ suggests commands
      self.assertIn("error: No such command: batc\nhint: Did you mean `qa batch`?\n", output)
      self.assertIn("hint: Did you mean one of `qa auth`, `qa batch`?\n", self.invoke('bacth'))
      # in subgroups too
      self.assertIn("error: No such command: logn\nhint: Did you mean `qa auth login`?\nhint: Try `qa auth --help`\n", self.invoke('auth', 'logn'))

  def test_other_usage_errors(self):
    self.assertIn("error: Missing option '--input'.\nhint: Try `qa run --help`\n", self.invoke('run'))
    self.assertIn("error: Invalid value for '--runner': 'nope' is not one of 'local', 'lsf'.\n", self.invoke('run', '--input', 'a', '--runner', 'nope'))
    # raised by commands
    self.assertIn("error: Use either batches or --runs-file, not both.\nhint: Try `qa batch --help`\n", self.invoke('batch'))

  def test_groups_without_a_command_show_their_help(self):
    with clean_env():
      result = CliRunner().invoke(self.cli(), ['auth'], prog_name='qa')
    self.assertIn("Usage: qa auth [OPTIONS] COMMAND [ARGS]...", result.output)
    self.assertNotIn("error:", result.output)

  def test_qa(self):
    from qaboard.qa import qa
    self.assertIsInstance(qa, ui.Group)


class TestCli(unittest.TestCase):
  """Error messages of `qa`, as people see them"""
  qa = Path(sys.executable).parent / 'qa'

  def run_qa(self, *args, cwd, **env):
    if not self.qa.exists():
      self.skipTest('needs the qa executable')
    environ = {k: v for k, v in os.environ.items() if k not in COLOR_VARIABLES and not k.startswith('QA')}
    return subprocess.run([str(self.qa), *args], cwd=cwd, capture_output=True, encoding='utf-8',
                          env={**environ, 'QA_NO_CHECK_FOR_UPDATES': '1', 'QABOARD_IGNORE_SITE': '1', **env})

  def test_invalid_yaml(self):
    with tempfile.TemporaryDirectory() as tmp:
      (Path(tmp) / 'qaboard.yaml').write_text("project:\n  name: [\n")
      out = self.run_qa('get', 'commit_id', cwd=tmp)
    self.assertEqual(out.returncode, 1)
    self.assertNotIn('Traceback', out.stderr)
    self.assertNotIn(ESC, out.stderr)
    self.assertRegex(out.stderr, r"^error: .*qaboard.yaml is not valid YAML: .* \(line 3, column 1\)\nhint: Fix the YAML syntax")

  def test_invalid_yaml_in_ci_is_colored(self):
    with tempfile.TemporaryDirectory() as tmp:
      (Path(tmp) / 'qaboard.yaml').write_text("project:\n  name: [\n")
      out = self.run_qa('get', 'commit_id', cwd=tmp, CI='true')
      out_no_color = self.run_qa('get', 'commit_id', cwd=tmp, CI='true', NO_COLOR='1')
    self.assertEqual(out.returncode, 1)
    self.assertIn(ESC, out.stderr)
    self.assertNotIn(ESC, out_no_color.stderr)
    self.assertEqual(click.unstyle(out.stderr), out_no_color.stderr)

  def test_no_qaboard_yaml(self):
    with tempfile.TemporaryDirectory() as tmp:
      out = self.run_qa('batch', 'my-batch', cwd=tmp)
    self.assertEqual(out.returncode, 1)
    self.assertEqual(out.stdout, '')
    lines = out.stderr.splitlines()
    self.assertTrue(lines[0].startswith('error: No qaboard.yaml in '), out.stderr)
    self.assertEqual(lines[1], 'hint: Run `qa` in your project, or `qa init` to start a new one.')
    self.assertEqual(len(lines), 2, out.stderr)

  def test_help_uses_wide_terminals(self):
    """Help fills up to 120 columns (Click stops at 80, cutting commands' summaries), and no more than the terminal"""
    def summary(out, command):
      return next(line for line in out.stdout.splitlines() if line.startswith(f'  {command} '))
    with tempfile.TemporaryDirectory() as tmp:
      narrow, wide = (self.run_qa('--help', cwd=tmp, COLUMNS=str(columns)) for columns in (80, 120))
      batch = self.run_qa('batch', '--help', cwd=tmp, COLUMNS='120')
    self.assertEqual(narrow.returncode, 0, narrow.stderr)
    self.assertTrue(summary(narrow, 'auth').endswith('...'), narrow.stdout)
    self.assertLessEqual(len(summary(narrow, 'auth')), 80)
    self.assertTrue(summary(wide, 'auth').endswith('signed as yours.'), wide.stdout)
    self.assertIn('--platform TEXT                 The platform the runs are for, e.g. linux or windows. Default: this', wide.stdout)
    # subcommands too
    self.assertIn('Run your code on the inputs of batches, with a runner (local, LSF, Celery, Kubernetes...).', batch.stdout)

  def project(self, tmp):
    root = Path(tmp)
    (root / 'qaboard.yaml').write_text("project:\n  name: group/repo\n  url: https://example.com/group/repo\n  entrypoint: main.py\n"
                                       "inputs:\n  database: .\n  batches: batches.yaml\n")
    (root / 'main.py').write_text("def run(context):\n  return {'is_failed': context.input_path.name == 'b', 'loss': 1}\n")
    (root / 'batches.yaml').write_text("images:\n  inputs:\n    - a\n    - b\n")
    (root / 'a').mkdir()
    (root / 'b').mkdir()
    return root

  def batch(self, *args, cwd, **env):
    # the runs are started with `qa`: this one
    return self.run_qa('--offline', 'batch', *args, cwd=cwd, PATH=f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}", **env)

  def test_batch_summary(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = self.project(tmp)
      out = self.batch('images', cwd=root)
      self.assertEqual(out.returncode, 1, out.stderr)
      self.assertIn('error: Failed run of b. Its log: ', out.stderr)
      self.assertEqual(out.stderr.strip().splitlines()[-1], 'error: 1 of 2 runs failed')
      (root / 'main.py').write_text("def run(context):\n  return {'is_failed': False}\n")
      out = self.batch('images', cwd=root)
      self.assertEqual(out.returncode, 0, out.stderr)
      self.assertEqual(out.stderr.strip().splitlines()[-1], '2 runs passed')

  def test_batch_summary_of_runs_that_miss_their_targets(self):
    """They didn't fail, and "2 runs passed" would hide them. Offline, qa reads what the runs saved"""
    missed = "def run(context):\n  return {'is_failed': %s, 'psnr': Metric(28, smaller_is_better=False, target=30, target_passfail=True), %s}\n"
    with tempfile.TemporaryDirectory() as tmp:
      root = self.project(tmp)
      (root / 'main.py').write_text("from qaboard import Metric\n" + missed % ("False", "**({'missed': 'too dark'} if context.input_path.name == 'b' else {})"))
      out = self.batch('images', '--json', cwd=root)
      self.assertEqual(out.returncode, 0, out.stderr)
      self.assertNotIn('passed', out.stderr)
      lines = out.stderr.strip().splitlines()[-3:]
      self.assertEqual(lines[0], 'warning: 2 of 2 runs miss their targets, none failed')
      self.assertEqual([line.split(maxsplit=2) for line in lines[1:]], [['a', '-', 'psnr 28 (target ≥ 30)'], ['b', '-', 'too dark, psnr 28 (target ≥ 30)']])
      import json
      summary = json.loads(out.stdout)
      self.assertEqual((summary['ok'], summary['counts']), (True, {'runs': 2, 'skipped': 0, 'missed': 2}))
      self.assertEqual([[m.get('reason', m.get('metric')) for m in run['missed']] for run in summary['runs']], [['psnr'], ['too dark', 'psnr']])
      # a failed run is only failed
      (root / 'main.py').write_text("from qaboard import Metric\n" + missed % ("context.input_path.name == 'b'", ""))
      out = self.batch('images', cwd=root)
      self.assertEqual(out.returncode, 1, out.stderr)
      lines = out.stderr.strip().splitlines()
      self.assertIn('warning: 1 of 2 runs misses its targets', lines)
      self.assertEqual(lines[-1], 'error: 1 of 2 runs failed')

  def test_unknown_batch(self):
    """It's not a batch: said first, before the input we looked for instead"""
    with tempfile.TemporaryDirectory() as tmp:
      root = self.project(tmp)
      for args in (['imagez'], ['imagez', '--list'], ['images', 'imagez']):
        with self.subTest(args=args):
          out = self.batch(*args, cwd=root)
          self.assertEqual(out.returncode, 1, out.stderr)
          self.assertIn('error: "imagez" is not a batch defined in batches.yaml.\n'
                        '       Tried as the path of an input instead: no inputs found matching "imagez" under ', out.stderr)
          self.assertIn('hint: Did you mean images? Batches: images\n', out.stderr)
          # the other batches didn't start
          self.assertNotIn('qa run', out.stderr)
          self.assertFalse((root / 'output').exists())
      # every typo is said, once
      out = self.batch('imagez', 'imagez', 'nope/*', cwd=root)
      self.assertEqual(out.stderr.count('error: '), 2, out.stderr)
      self.assertIn('error: "nope/*" matches no batch defined in batches.yaml.', out.stderr)
      # arguments for the runs, without the -- before them
      out = self.batch('images', 'echo {input_path}', cwd=root)
      self.assertEqual(out.returncode, 1, out.stderr)
      self.assertIn('hint: Is it an argument for your code? Put those after `--`', out.stderr)
      out = self.run_qa('--offline', '--dryrun', 'batch', 'images', '--', 'echo {input_path}', cwd=root)
      self.assertEqual(out.returncode, 0, out.stderr)
      self.assertIn("'echo {input_path}'", out.stderr)
      # inputs without a batch still run, also twice
      out = self.batch('a', 'a', '--list-inputs', cwd=root)
      self.assertEqual((out.returncode, out.stdout.split()), (0, ['a', 'a']), out.stderr)
      self.assertNotIn('not a batch', out.stderr)
      # the input exists, without files that match the globs
      config = (root / 'qaboard.yaml').read_text()
      (root / 'qaboard.yaml').write_text(config.replace("inputs:\n", "inputs:\n  globs: '*.jpg'\n"))
      out = self.batch('a', cwd=root)
      self.assertEqual(out.returncode, 1, out.stderr)
      self.assertIn('error: "a" is not a batch defined in batches.yaml.', out.stderr)
      self.assertNotIn('Traceback', out.stderr)

  def test_unknown_batch_with_the_projects_iter_inputs(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = self.project(tmp)
      main = (root / 'main.py').read_text()
      (root / 'main.py').write_text(main + "def iter_inputs(path, database, only, exclude, inputs_settings):\n  return []\n")
      out = self.batch('imagez', cwd=root)
      self.assertEqual(out.returncode, 1, out.stderr)
      self.assertIn('error: "imagez" is not a batch defined in batches.yaml.', out.stderr)
      self.assertIn("by your entrypoint's `iter_inputs` under ", out.stderr)
      # it can look in several places: the first without inputs doesn't stop it
      (root / 'main.py').write_text(main + "from qaboard.iterators import iter_inputs_at_path\n"
        "def iter_inputs(path, database, only, exclude, inputs_settings):\n"
        "  for p in ('nope', 'a'):\n"
        "    for i, d in iter_inputs_at_path(p, database, None, False, {}):\n"
        "      yield {'input_path': i, 'database': d, 'metadata': {}}\n")
      out = self.batch('imagez', '--list-inputs', cwd=root)
      self.assertEqual((out.returncode, out.stdout.split()), (0, ['a']), out.stderr)
      self.assertNotIn('not a batch', out.stderr)
      self.assertIn('warning: No inputs found matching "nope" under ', out.stderr)

  def test_missing_input_of_a_batch(self):
    """The missing input isn't called a batch"""
    with tempfile.TemporaryDirectory() as tmp:
      root = self.project(tmp)
      (root / 'batches.yaml').write_text("images:\n  inputs:\n    - missing\n")
      out = self.batch('images', cwd=root)
    self.assertEqual(out.returncode, 0, out.stderr)
    self.assertIn('warning: No inputs found matching "missing" under ', out.stderr)
    self.assertNotIn('not a batch', out.stderr)

  def test_invalid_tuning(self):
    with tempfile.TemporaryDirectory() as tmp:
      (Path(tmp) / 'qaboard.yaml').write_text("project:\n  name: group/repo\n  url: https://example.com/group/repo\n  entrypoint: main.py\n")
      out = self.run_qa('--offline', '--tuning', '{x', 'get', 'commit_id', cwd=tmp)
    self.assertEqual(out.returncode, 1)
    self.assertNotIn('Traceback', out.stderr)
    self.assertIn("error: --tuning '{x' is not valid JSON: ", out.stderr)
    self.assertIn("hint: Give a JSON object", out.stderr)

  def test_invalid_tuning_search(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = self.project(tmp)
      (root / 'search.txt').write_text('{}')
      for args, message in [(('--tuning-search', '{x'), "error: --tuning-search '{x' is not valid JSON: "),
                            (('--tuning-search-file', 'search.txt'), "error: --tuning-search-file search.txt: use a .json, .yaml or .yml file, not .txt.")]:
        with self.subTest(args=args):
          out = self.batch('images', '--list', *args, cwd=root)
          self.assertEqual(out.returncode, 1, out.stderr)
          self.assertNotIn('Traceback', out.stderr)
          self.assertIn(message, out.stderr)

  def test_invalid_actions(self):
    with tempfile.TemporaryDirectory() as tmp:
      out = self.batch('images', '--list', '--action-on-existing', 'nope', cwd=self.project(tmp))
    self.assertEqual(out.returncode, 2, out.stderr)
    self.assertIn("error: Invalid value for '--action-on-existing': 'nope' is not one of 'run', 'postprocess', 'sync', 'skip', 'assert-exists'.", out.stderr)

  def test_wait(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = self.project(tmp)
      out = self.run_qa('wait', cwd=root)
      self.assertEqual(out.returncode, 2, out.stderr)
      self.assertIn("error: Missing option '--output-id'.", out.stderr)
      out = self.run_qa('wait', '--output-id', '1', cwd=root, QABOARD_URL='http://127.0.0.1:9')
    self.assertEqual(out.returncode, 1, out.stderr)
    self.assertNotIn('Traceback', out.stderr)
    self.assertIn("warning: Could not get the run 1 from QA-Board (http://127.0.0.1:9/api/v1/output/1/): connection refused", out.stderr)
    self.assertIn("error: Could not wait for the run 1.", out.stderr)

  def test_every_command_has_help(self):
    from qaboard.qa import qa
    ctx = click.Context(qa)
    def commands(group, prefix):
      for name in group.list_commands(ctx):
        command = group.get_command(ctx, name)
        yield f"{prefix} {name}", command
        if isinstance(command, click.Group):
          yield from commands(command, f"{prefix} {name}")
    for name, command in commands(qa, 'qa'):
      if not command.hidden:
        with self.subTest(command=name):
          self.assertTrue((command.help or '').strip(), name)

  def test_usage_error(self):
    with tempfile.TemporaryDirectory() as tmp:
      out = self.run_qa('--offline', '--platfrom', 'linux', 'run', '-i', 'a', cwd=self.project(tmp))
    self.assertEqual(out.returncode, 2)
    self.assertEqual(out.stdout, '')
    self.assertEqual(out.stderr, "Usage: qa [OPTIONS] COMMAND [ARGS]...\n\nerror: No such option: --platfrom\n"
                                 "hint: Did you mean `--platform`?\nhint: Try `qa --help`\n")


if __name__ == '__main__':
  unittest.main()
