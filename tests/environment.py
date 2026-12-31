"""
The environment of `qa` as people run it on their laptops, without the CI that runs the tests: tests that need a CI
set its variables. Leftover CI variables change what `qa` does: GITLAB_CI colors stderr (qaboard/terminal.py) and
makes GitLab the run's CI provider (qaboard/config.py), and FORCE_COLOR/NO_COLOR decide the colors.
"""
import os
import signal
import subprocess
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from importlib import import_module
from unittest import mock

from qaboard.config import ci_env_variables, ci_providers
from qaboard.terminal import CI_VARIABLES

CI_AND_COLORS = frozenset({*ci_env_variables, *CI_VARIABLES, *(name for _, name in ci_providers),
                           'NO_COLOR', 'FORCE_COLOR', 'CLICOLOR_FORCE', 'QA_COLOR'})
# What tests/__init__.py sets so that `qa` has its open-source defaults. Without them, on a machine with a site package,
# the `qa` a test starts uses the site's: its server, its storage, its runner (qa batch sends the runs to LSF...),
# and it asks pypi.org for the latest version
OPEN_SOURCE_DEFAULTS = frozenset({'QABOARD_IGNORE_SITE', 'QA_USER_SECRETS', 'QA_NO_CHECK_FOR_UPDATES'})


def outside_ci(prefixes: Iterable[str] = ('QA', 'CI_', 'GITHUB_'), keep: Iterable[str] = (),
               environ: Mapping[str, str] | None = None) -> dict[str, str]:
  """
  A copy of the environment without the CI's variables, the color settings, and the variables with these prefixes
  (but OPEN_SOURCE_DEFAULTS stay)
  """
  environ = os.environ if environ is None else environ
  prefixes, keep = tuple(prefixes), {*keep, *OPEN_SOURCE_DEFAULTS}
  return {k: v for k, v in environ.items() if k in keep or not (k in CI_AND_COLORS or (prefixes and k.startswith(prefixes)))}


def run_python(args: list[str], *, env: Mapping[str, str], timeout: float = 120, **kwargs) -> subprocess.CompletedProcess:
  """
  subprocess.run() of a Python process, with its output as text. When it takes too long, the error has its output and
  what each of its threads was doing: subprocess.TimeoutExpired doesn't show them, and hangs are rarely seen twice
  """
  with subprocess.Popen(args, env={**env, 'PYTHONFAULTHANDLER': '1'}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kwargs) as process:
    try:
      stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
      if os.name != 'nt':
        process.send_signal(signal.SIGABRT)  # faulthandler writes the threads' stacks to stderr
      try:
        stdout, stderr = process.communicate(timeout=10)
      except subprocess.TimeoutExpired:  # e.g. a process it started has its stdout
        stdout, stderr = '', 'no stacks: it was killed'
      finally:
        process.kill()
      raise AssertionError(f"{args} still ran after {timeout:g}s.\nstdout: {stdout}\nstderr: {stderr}") from None
    except BaseException:
      process.kill()
      raise
  return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)


@contextmanager
def on_a_laptop(**env: str):
  """
  Outside a CI, with these variables, for tests that run `qa` in this process: qaboard.config and qaboard.qa read who
  runs it (QA_USER) and whether it's a CI when they are imported
  """
  config, qa = import_module('qaboard.config'), import_module('qaboard.qa')
  user = env.get('QA_USER', config.user)
  with mock.patch.dict(os.environ, {**outside_ci(prefixes=()), **env}, clear=True), \
       mock.patch.multiple(config, is_ci=False, user=user), mock.patch.multiple(qa, is_ci=False, user=user):
    yield
