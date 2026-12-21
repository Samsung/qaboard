"""
Deprecation warnings, backward compatibility, Windows compatibility
"""
import re
import os
import sys
import json
from pathlib import Path

from qaboard import ui
from qaboard.site_config import site_config, site_entry_points


# Deprecated names of options and commands `qa` still accepts (tests/cli_surface.json keeps them)
DEPRECATED_RENAMINGS = (
    ('--input-path', '--input'),
    ('--output-path', '--output'),
    ('save_artifacts', 'save-artifacts'),
    ('check_bit_accuracy', 'check-bit-accuracy'),
    ('--reference-branch', '--reference'),
    ('--batch-label', '--label'),
    ('--inputs-database', '--database'),
    ('--inputs-globs', 'REMOVED: Use "inputs.types" in qaboard.yaml'),
    ('--save-manifests', '--save-manifests-in-database'),
    ('--return-prefix-outputs-path', '--list-output-dirs'),
    ('--ci', '--share'),
    ('--dry-run', '--dryrun'),
    ('--lsf-memory', '--lsf-max-memory'),
    ('--group', '--batch'),
    ('--groups-file', '--batches-file'),
    ('--no-qa-database', '--offline'),
)


def ensure_cli_backward_compatibility():
    """Handle deprecate flag names here"""
    def renamed_deprecated(arg):
        for before, after in DEPRECATED_RENAMINGS:
            if arg == before:
                ui.warning(f"{before} is deprecated, and will be removed in a future release.", hint=after.removeprefix('REMOVED: ') if after.startswith('REMOVED') else f"Use {after}")
                return after
        return arg
    sys.argv = [renamed_deprecated(arg) for arg in sys.argv]
    if '--lsf-sequential' in sys.argv:
        ui.warning("--lsf-sequential is deprecated.", hint="Use --runner local")



def cased_path(path):
    # Adapted from
    # https://stackoverflow.com/questions/3692261/in-python-how-can-i-get-the-correctly-cased-path-for-a-file/14742779#14742779
    if os.name != 'nt':
      return path
    import glob
    dirs = str(path).split('\\')
    # For absolute paths with drive names ("\\host\volume\..."), we must have the correct case at least at the beginning...
    # Still, then, we could always call .upper() if the length of the first part is 1 (drive letter..)
    if not dirs[0] and not dirs[1]:
      dirs = [f'\\\\{dirs[2]}\\{dirs[3]}', *dirs[4:]]
      test_name = [dirs[0]]
    elif not dirs[0]: # absolute paths like "\c\Users\..."
      dirs = [f'\\{dirs[1]}', *dirs[3:]]
      test_name = [dirs[0]]      
    elif dirs[0].endswith(':'): # e.g. C:\\
      test_name = [dirs[0]]
    else: # relative paths
      test_name = ["%s[%s]" % (dirs[0][:-1], dirs[0][-1])]
    for d in dirs[1:]:
        test_name += ["%s[%s]" % (d[:-1], d[-1])]
    res = glob.glob('\\'.join(test_name))
    if not res: #File not found
        return None
    return Path(res[0])



def escaped_for_cli(string):
  # we assume single_quotes are already escaped
  if os.name == 'nt':
    string_escaped = string.replace('\\', '\\\\')
    string_escaped = string_escaped.replace('"', '\\"')
    string_escaped = string_escaped.replace('|', '^|')
    return f'"{string_escaped}"'
  else:
    return 

def _load_path_mappings():
  """Load path mappings from site config (env var or site package)."""
  raw = site_config("QABOARD_PATH_MAPPINGS", "[]")
  try:
    parsed = json.loads(raw)
    return tuple(tuple(pair) for pair in parsed)
  except (json.JSONDecodeError, TypeError):
    return ()

mappings = _load_path_mappings()


def _load_path_rewrites():
  """
  Rewrites of the Windows paths linux_to_windows gives, from site config (QABOARD_PATH_REWRITES, env var or site
  package): a JSON list of [regex, replacement] pairs (Python's re.sub syntax), the first that matches is applied once.
  E.g. when a share has a faster or preferred alias for some of its folders.
  """
  raw = site_config("QABOARD_PATH_REWRITES", "[]")
  try:
    return tuple((re.compile(pattern), replacement) for pattern, replacement in json.loads(raw))
  except (json.JSONDecodeError, TypeError, ValueError, re.error):
    ui.warning("QABOARD_PATH_REWRITES is not a JSON list of [regex, replacement] pairs: it's ignored")
    return ()

rewrites = _load_path_rewrites()


def pasted_path(text: str) -> str:
  """
  A path as people paste it, without the spaces around it and the quotes around it: Explorer's "Copy as path" adds
  double quotes, e.g. "\\\\server\\share\\folder"
  """
  text = text.strip()
  while len(text) >= 2 and text[0] == text[-1] and text[0] in '"\'':
    text = text[1:-1].strip()
  return text


# C:, C:\..., C:/..., \\server\share, //server/share, or a path with backslashes
_windows_path = re.compile(r'^(?:[A-Za-z]:(?:[\\/]|$)|\\\\|//(?!/))')


def is_windows_path(path: str) -> bool:
  """Whether it's a path as Windows users write it: a drive letter, a share (\\\\server\\share or //server/share), or backslashes"""
  return bool(_windows_path.match(path)) or '\\' in path


def _windows_root(prefix: str) -> str:
  """A mapping's Windows prefix, compared: backslashes, without the one at its end (Z:\\ is Z:)"""
  return prefix.replace('/', '\\').rstrip('\\')


def windows_roots() -> list[str]:
  """The Windows shares and drives of the path mappings (QABOARD_PATH_MAPPINGS), as people write them: what a Windows path must start with"""
  return list(dict.fromkeys(_windows_root(windows) for windows, _ in mappings))


def mapped_to_linux(path: str):
  """
  The Linux path of a Windows path, by the first path mapping whose share or drive it's in, None if it's in none.
  Slashes or backslashes, share and drive names in any case, \\\\server\\share2 isn't in \\\\server\\share.
  """
  windows = path.replace('/', '\\')
  for path_windows, path_linux in mappings:
    root = _windows_root(path_windows)
    if not root or not windows.lower().startswith(root.lower()):
      continue
    rest = windows[len(root):]
    if rest and not rest.startswith('\\'):
      continue
    linux = path_linux.rstrip('/')
    return (linux + rest.replace('\\', '/')) or '/'
  return None


def windows_to_linux(path : str) -> str:
  """The Linux path of a Windows path (mapped_to_linux), else the same path with slashes"""
  linux = mapped_to_linux(path)
  return linux if linux is not None else path.replace('\\', '/')

def linux_to_windows(path : str) -> str:
  for path_windows, path_linux in mappings:
    if path.startswith(path_linux):
      path = path_windows + path[len(path_linux):]
      break
  path = path.replace('/', '\\')
  for pattern, replacement in rewrites:
    if pattern.search(path):
      path = pattern.sub(replacement, path, count=1)
      break
  return path


def url_to_dir(url: str) -> Path:
  """The API gives file locations as `/s<path>`: the path on the shared storage, as the server mounts it."""
  from urllib.parse import unquote
  path = unquote(url)[2:]
  if os.name == 'nt':
    path = linux_to_windows(path)
  return Path(path)


def windows_to_linux_path(path : Path) -> Path:
  return Path(windows_to_linux(str(path)))

def linux_to_windows_path(path : Path) -> Path:
  return Path(linux_to_windows(str(path)))


def fix_linux_permissions(path: Path):
  """Dispatch to a site-specific fix_permissions hook, if installed."""
  try:
    eps = site_entry_points("qaboard.hooks")
    for ep in eps:
      if ep.name == "fix_permissions":
        hook = ep.load()
        hook(path)
        return
  except Exception as e:
    ui.warning(f"The site's fix_permissions hook failed: {e}")
    return
  ui.echo("No fix_permissions hook installed: permissions are left as they are.", fg='yellow')
