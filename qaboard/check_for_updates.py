"""
Checks if an update is available, if yes prints a hint to stderr.
`qa` never waits for it: it says what the last check found, and checks again in the background, at most daily,
whether that check finds the version or not (e.g. without network).

Sites can override where we look for the latest version (QABOARD_LATEST_VERSION_URL, a PyPI JSON API URL
or a file with `version = "x.y.z"`) and the upgrade command we suggest (QABOARD_UPGRADE_COMMAND).
"""
import os
import re
import json
import datetime
import threading
from pathlib import Path

# how often we ask for the latest version, in seconds
CHECK_EVERY = 3600 * 24


def latest_qaboard_version(quiet=False):
  # Everybody install their own local version of qaboard,
  # at a different place on Windows, Linux...
  # We simple need a way to let them know they are using an old version
  import requests
  from .site_config import site_config
  url = site_config('QABOARD_LATEST_VERSION_URL', 'https://pypi.org/pypi/qaboard/json')
  try:
    r = requests.get(url, timeout=1)
    r.raise_for_status()
  except Exception as e:
    if not quiet:
      from .ui import warning, request_problem, is_connection_error
      warning(f"Could not find the latest version of qaboard: {request_problem(e) if is_connection_error(e) else e}")
    return None
  try:
    return r.json()['info']['version']
  except Exception:
    pass
  for l in r.text.split('\n'):
    version = re.match(r'.*version\s*=\s*["\']([0-9]+\.[0-9]+\.[0-9]+)["\'].*', l)
    if version:
      return version.group(1)


def version_key(version: str):
  """
  What we compare versions with, or None if we can't understand it.
  Pre-releases and dev versions (1.2.3rc1, 1.2.3.dev4+g1234) come before their release, post-releases (1.2.3.post1) after.
  """
  match = re.match(r'v?(\d+(?:\.\d+)*)(.*)', version.strip())
  if not match:
    return None
  release = [int(n) for n in match.group(1).split('.')]
  while len(release) > 1 and release[-1] == 0: # 1.2 is 1.2.0
    release.pop()
  suffix = match.group(2).split('+')[0].lstrip('.-_').lower()
  rank = 2 if suffix.startswith('post') else 1 if not suffix else 0
  return (release, rank)


def upgrade_command() -> str:
  from .site_config import site_config
  return site_config('QABOARD_UPGRADE_COMMAND', 'pip install --upgrade qaboard')


def cache_path() -> Path:
  from .site_config import user_config_dir
  return user_config_dir() / 'latest-version'


def read_cache(path: Path) -> dict | None:
  """The last check, if any: {"version": the latest version found, else None, "when_checked": a timestamp}"""
  try:
    with path.open() as f:
      cached = json.load(f)
  except Exception: # none yet, or e.g. corrupted by concurrent writes on an NFS drive
    return None
  return cached if isinstance(cached, dict) and isinstance(cached.get('when_checked'), (int, float)) else None


def _write_cache(path: Path, data: dict):
  # several `qa` may write it at once, e.g. a batch's runs: each replaces the whole file
  temporary = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
  try:
    temporary.write_text(json.dumps(data))
    os.replace(temporary, path)
  except OSError:
    try:
      temporary.unlink()
    except OSError:
      pass


def refresh_cache(path: Path, previous: dict | None = None):
  """Asks for the latest version and remembers it, or that we couldn't: either way, we ask again in a day."""
  latest = latest_qaboard_version(quiet=True)
  data = {"version": latest or (previous or {}).get('version'), "when_checked": datetime.datetime.now().timestamp()}
  if not latest:
    data['failed'] = True
  _write_cache(path, data)


def check_for_updates() -> threading.Thread | None:
  """
  Says when a newer qaboard is out, from what the last check found. It never makes `qa` wait: at most once a day,
  a daemon thread asks for the latest version, for the next `qa` to say. Returns that thread, if it started one.
  """
  if 'QA_NO_CHECK_FOR_UPDATES' in os.environ:
    return None
  path = cache_path()
  try:
    # it also holds logins (hosts.yaml)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
  except OSError: # e.g. a read-only home directory
    return None

  latest = read_cache(path)
  age = datetime.datetime.now().timestamp() - latest['when_checked'] if latest else None
  thread = None
  if age is None or not 0 <= age <= CHECK_EVERY:
    # if the command ends first, the thread stops with it and the next command tries again
    thread = threading.Thread(target=refresh_cache, args=(path, latest), name='qa-check-for-updates', daemon=True)
    thread.start()

  latest_version = (latest or {}).get('version')
  from qaboard import __version__ as current_version
  if isinstance(latest_version, str) and current_version != 'unknown':
    current_key, latest_key = version_key(current_version), version_key(latest_version)
    if current_key is not None and latest_key is not None and current_key < latest_key:
      from .ui import show_hint
      show_hint(f"qaboard {latest_version} is available. Upgrade with `{upgrade_command()}`")
  return thread
