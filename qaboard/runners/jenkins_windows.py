"""
The `windows` runner (Jenkins builds on Windows hosts) moved to a site package, with the `qaboard.runners` entry point
that registers it (qaboard/runners/__init__.py). Code that imports it from here gets that module, while it moves its
imports to `qaboard_site_sirc.jenkins_windows`. To remove in a later release (docs/warts.md, Runners).
"""
import importlib
import sys

try:
  # imported by name: whether the site package is installed differs between environments, so type checkers can't agree
  _moved = importlib.import_module('qaboard_site_sirc.jenkins_windows')
except ImportError as e:
  if getattr(e, 'name', None) not in ('qaboard_site_sirc', 'qaboard_site_sirc.jenkins_windows'):
    raise
  raise ImportError("The windows runner isn't part of qaboard anymore: it comes with a site package. Install your "
                    "organization's site package, then import qaboard_site_sirc.jenkins_windows.", name=__name__) from e

# the same module, so that mock.patch('qaboard.runners.jenkins_windows.trigger_run') still patches what start() calls
sys.modules[__name__] = _moved
