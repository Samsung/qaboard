"""Misc utilities """
from importlib import import_module
import os
import json
import shutil
from pathlib import Path
from itertools import chain
from collections.abc import Iterable

import click


def merge(src: dict, dest: dict) -> dict:
    """Deep merge dicts"""
    # https://stackoverflow.com/questions/20656135/python-deep-merge-dictionary-data
    if src:
      for key, value in src.items():
        if isinstance(value, dict):
          node = dest.get(key)
          if not isinstance(node, dict): # e.g. a dict replacing a string
            node = dest[key] = {}
          merge(value, node)
        else:
          # "super" is a reserved keyword
          if isinstance(value, list) and "super" in value:
            value = list(chain.from_iterable([[e] if e != "super" else dest.get(key, []) for e in value]))
          if isinstance(dest, dict):
            dest[key] = value
          else:
            dest = {key: value}
    return dest


def getenvs(variables: Iterable[str], default=None) -> str | None:
  """Return the value of the first environment variable that is defined and not empty - or the default."""
  for name in variables:
    # e.g. Github Actions sets GITHUB_HEAD_REF="" when not building pull requests
    if os.environ.get(name):
      return os.environ[name]
  return default


class PathType(click.ParamType):
  """Wrapper for pathlib's Path type, for use with the Click CLI package."""
  name = 'path'
  def convert(self, value, param, ctx):
    if value is None:
      return None
    return Path(value)

  def shell_complete(self, ctx, param, incomplete):
    # the shell completes paths
    from click.shell_completion import CompletionItem
    return [CompletionItem(incomplete, type='file')]


def _copy(src, destination):
  shutil.copy(str(src), str(destination))
  # We already use umask 0, but just to be sure, with our broken shared storage, we set the permissions to be open
  os.chmod(destination, 0o777)


def copy(src, destination):
  # We are forced to add some retry logic to deal with our broken storage
  # sometimes it raises a permission error but everything is OK on the second try...
  if not destination.parent.exists():
    destination.parent.mkdir(parents=True, exist_ok=True)
  try:
    _copy(src, destination)
  except Exception:
    import time
    time.sleep(0.01) # seconds
    try:
      _copy(src, destination)
    except Exception: # wt...
      shutil.copyfile(str(src), str(destination))


def load_tuning_search(tuning_search: str, tuning_search_file: Path) -> tuple[dict | None, str]:
  if tuning_search and tuning_search_file:
    from .ui import fail
    fail("Give only one of --tuning-search or --tuning-search-file.")
  if tuning_search_file:
    if not tuning_search_file.exists():
      from .ui import fail
      fail(f"--tuning-search-file {tuning_search_file}: no such file.")
    with tuning_search_file.open('r') as f:
      tuning_search = f.read()
    suffix = tuning_search_file.suffix
    if suffix == '.yaml' or suffix == '.yml':
      from .yaml_files import safe_load
      tuning_search_dict = safe_load(tuning_search)
      filetype = 'yaml'
    elif suffix == '.json':
      tuning_search_dict = _tuning_search_json(tuning_search, f"--tuning-search-file {tuning_search_file}")
      filetype = 'json'
    else:
      from .ui import fail
      fail(f"--tuning-search-file {tuning_search_file}: use a .json, .yaml or .yml file, not {suffix or 'a file without extension'}.")
  else:
    tuning_search_dict = _tuning_search_json(tuning_search, f"--tuning-search '{tuning_search}'") if tuning_search else None
    filetype = 'json' # we default to json
  return tuning_search_dict, filetype


def _tuning_search_json(text: str, what: str):
  try:
    return json.loads(text)
  except ValueError as e:
    from .ui import fail
    fail(f"{what} is not valid JSON: {e}", hint='e.g. --tuning-search \'{"parameter_search": {"threshold": [0.1, 0.5]}}\'')


# Where these are now. Scripts of projects and sites import them from here
_MOVED = {
  'qaboard.streams': ('RedirectStream', 'redirect_std_streams', 'TeeStream', 'tee_std_streams', 'clean_output_dir'),
  'qaboard.signals': ('interrupted_by_sigterm', 'ignored_signals'),
  'qaboard.entrypoint': ('entrypoint_module', 'input_metadata'),
  'qaboard.manifests': ('file_info', 'is_plaintext', 'outputs_manifest', 'save_outputs_manifest', 'total_storage'),
}


def __getattr__(name: str):
  for module, names in _MOVED.items():
    if name in names:
      return getattr(import_module(module), name)
  raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
