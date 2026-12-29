"""
What is installed next to qaboard: its version, and the site packages' entry points (site_config.py). Each `qa` and
`import qaboard` reads them, and importlib.metadata is slow to import (it brings `email`, `csv`...): 15 to 25 ms, more
than everything else `import qaboard` does. We read the same files as it does, and leave it what we don't know: zip
files, eggs, import hooks that say themselves what they have.
"""
import os
import re
import sys
from collections.abc import Iterator
from importlib import import_module
from typing import Any, NamedTuple


class EntryPoint(NamedTuple):
  """What we use of importlib.metadata.EntryPoint"""
  name: str
  value: str
  group: str

  def load(self) -> Any:
    # "module:attribute.of_it [extras]"
    module, _, attributes = self.value.partition('[')[0].partition(':')
    loaded = import_module(module.strip())
    for attribute in filter(None, attributes.strip().split('.')):
      loaded = getattr(loaded, attribute)
    return loaded


class Unknown(Exception):
  """Something only importlib.metadata reads"""


def _metadata_folders() -> Iterator[str]:
  """The folders with the metadata of what is installed (*.dist-info), in the order Python finds them. Raises Unknown."""
  for finder in sys.meta_path:
    if hasattr(finder, 'find_distributions') and getattr(finder, '__name__', '') != 'PathFinder':
      raise Unknown(finder)
  for folder in dict.fromkeys(sys.path):
    try:
      names = os.listdir(folder or '.')
    except OSError:
      if os.path.isfile(folder):
        raise Unknown(folder) from None
      continue
    if folder.lower().rstrip('/\\').endswith('.egg'):
      raise Unknown(folder)
    for name in names:
      if name.lower().endswith(('.dist-info', '.egg-info')):
        yield os.path.join(folder, name)


def _read(*path: str) -> str:
  try:
    with open(os.path.join(*path), encoding='utf-8') as f:
      return f.read()
  except (FileNotFoundError, NotADirectoryError):
    return ''


def _parse(text: str, group: str) -> Iterator[EntryPoint]:
  """The entry points of a group in an entry_points.txt"""
  section = None
  for line in map(str.strip, text.splitlines()):
    if not line or line.startswith('#'):
      continue
    if line.startswith('[') and line.endswith(']'):
      section = line.strip('[]')
    elif section == group:
      name, _, value = line.partition('=')
      yield EntryPoint(name.strip(), value.strip(), group)


def entry_points(group: str) -> list[Any]:
  """importlib.metadata.entry_points(group=group), without importing it"""
  found: list[Any] = []
  seen = set()
  try:
    for folder in _metadata_folders():
      # installed twice, e.g. in a virtual environment and in the system's packages it sees: the first is the one imported
      name = re.sub(r'[-_.]+', '-', os.path.basename(folder).rpartition('.')[0].partition('-')[0]).lower()
      if name in seen:
        continue
      seen.add(name)
      text = _read(folder, 'entry_points.txt')
      if f'[{group}]' in text:
        found.extend(_parse(text, group))
  except (Unknown, OSError, UnicodeDecodeError):
    from importlib.metadata import entry_points as standard_entry_points
    return list(standard_entry_points(group=group))
  return found


def qaboard_version() -> str:
  # Imported from a checkout (tests, PYTHONPATH, an editable install): its pyproject.toml is the truth.
  # The installed metadata can be another qaboard's (e.g. the deployed CLI in CI) or stale (editable installs).
  parent = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
  try:
    text = _read(parent, 'pyproject.toml')
  except OSError:
    text = ''
  if re.search(r'^name = "qaboard"$', text, re.MULTILINE):
    match = re.search(r'^version = "([^"]+)"$', text, re.MULTILINE)
    if match:
      return match.group(1)
  # Installed: its metadata is next to it. More than one is what's left of a broken upgrade
  try:
    folders = [name for name in os.listdir(parent) if re.fullmatch(r'qaboard-[^-]+\.dist-info', name)]
    match = re.search(r'^Version: *(\S+) *$', _read(parent, folders[0], 'METADATA'), re.MULTILINE) if len(folders) == 1 else None
  except (OSError, UnicodeDecodeError):
    match = None
  if match:
    return match.group(1)
  from importlib.metadata import version, PackageNotFoundError
  try:
    return version('qaboard')
  except PackageNotFoundError:
    return 'unknown'
