"""PEP 517 backend of deployments/sirc/cli, the former location of qaboard-site-sirc (see pyproject.toml).

Builds the package from its site repository, so that requirements pointing here keep installing the current package.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager

import hatchling.build as hatchling

GIT_URL = os.environ.get("QABOARD_SITE_SIRC_GIT_URL", "ssh://git@gitlab-srv/common-infrastructure/qaboard-site-sirc")
GIT_REF = os.environ.get("QABOARD_SITE_SIRC_GIT_REF")  # a branch or tag; default: the default branch
SUBDIRECTORY = "sirc/cli"

NOTICE = f"""
qaboard-site-sirc moved out of qaboard: building it from {GIT_URL} ({SUBDIRECTORY}).
Update your requirement to:
  qaboard-site-sirc @ git+ssh://git@gitlab-srv/common-infrastructure/qaboard-site-sirc#subdirectory=sirc/cli
"""


@contextmanager
def _site_package():
  print(NOTICE, file=sys.stderr)
  tmp = tempfile.mkdtemp(prefix="qaboard-site-sirc-")
  cwd = os.getcwd()
  try:
    clone = ["git", "clone", "--quiet", "--depth", "1", *(["--branch", GIT_REF] if GIT_REF else []), GIT_URL, tmp]
    try:
      subprocess.run(clone, check=True, stdout=sys.stderr)
    except subprocess.CalledProcessError as e:
      raise RuntimeError(f"Could not clone {GIT_URL}, where qaboard-site-sirc lives now.{NOTICE}") from e
    os.chdir(os.path.join(tmp, SUBDIRECTORY))
    yield
  finally:
    os.chdir(cwd)
    shutil.rmtree(tmp, ignore_errors=True)


def _delegate(name):
  def hook(*args, **kwargs):
    with _site_package():
      return getattr(hatchling, name)(*args, **kwargs)
  hook.__name__ = name
  return hook


# The hooks hatchling has (installers fall back to build_wheel for the optional ones). The paths installers pass
# (wheel_directory, metadata_directory...) are absolute: changing directories is safe.
for _name in ("build_wheel", "build_sdist", "prepare_metadata_for_build_wheel",
              "get_requires_for_build_wheel", "get_requires_for_build_sdist"):
  if hasattr(hatchling, _name):
    globals()[_name] = _delegate(_name)
