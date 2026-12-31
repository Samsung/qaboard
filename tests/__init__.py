import os
import sys
from pathlib import Path

# Test this checkout, not a `qaboard` that is installed (e.g. the deployed CLI), also in subprocesses
root = str(Path(__file__).resolve().parent.parent)
sys.path.insert(0, root)
os.environ['PYTHONPATH'] = os.pathsep.join([root, *filter(None, [os.environ.get('PYTHONPATH')])])

# The tests expect qa's open-source defaults, not those of the site, CI runner or user that runs them:
# a site package (its runner, server, Sentry, path mappings, shared secrets with git hosts' tokens...),
# QA_*/QABOARD_* variables (e.g. QA_BATCH_CONCURRENCY), the user's secrets, the runner's color settings (tests compare
# plain text). Tests that need them set them; the CI's own variables stay: tests/environment.py removes them.
# A site directory to check besides the example site's (tests/test_site_dir.py, test_schemas.py), e.g. in its own CI
site_dir_under_test = os.environ.get('QABOARD_SITE_DIR')
for name in list(os.environ):
  if name.startswith(('QA_', 'QABOARD_')) or name in ('GITLAB_ACCESS_TOKEN', 'GITHUB_ACCESS_TOKEN', 'GITHUB_TOKEN',
                                                      'NO_COLOR', 'FORCE_COLOR', 'CLICOLOR_FORCE'):
    del os.environ[name]
os.environ['QABOARD_IGNORE_SITE'] = '1'
# `qa` asks pypi.org for its latest version, in the background: not from tests (tests/test_check_for_updates.py unsets it)
os.environ['QA_NO_CHECK_FOR_UPDATES'] = '1'
os.environ['QA_USER_SECRETS'] = str(Path(root) / 'tests' / 'no-such-user-secrets.yaml')
# Nor the sign-ins and caches in the user's config dir (hosts.yaml from `qa auth login`, update checks): with one
# saved sign-in, qa uses it for any server. Each test process gets an empty one; tests that sign in use their own.
import atexit  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
_config_home = tempfile.mkdtemp(prefix='qaboard-tests-config-')
atexit.register(shutil.rmtree, _config_home, ignore_errors=True)
os.environ['XDG_CONFIG_HOME'] = _config_home
os.environ['APPDATA'] = _config_home  # user_config_dir() on Windows

# `is_ci` and `user` are read when qaboard.config is imported, and qaboard.qa copies them: from this environment, not from
# the one that the first test to import them has set (without the CI's variables, tests/environment.py, or with a patched
# is_ci), else tests depend on their order
import qaboard.config  # noqa: E402, F401
import qaboard.qa  # noqa: E402, F401
