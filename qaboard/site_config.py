"""
Site-specific configuration via Python entry points.

Priority order (highest wins):
1. Environment variables
2. Installed site package defaults (e.g. qaboard-site-example, deployments/example/cli)
3. Hardcoded open-source defaults

Site packages can also provide a base `qaboard.yaml` that all projects' configurations are merged on,
by pointing QABOARD_SITE_CONFIG to it (see `site_qaboard_config`).

Install a site package to auto-configure, e.g. from <site>/cli in your site directory (its own repository):
    pip install --upgrade "qaboard-site-mysite @ git+ssh://git@git.example.com/infra/qaboard-site#subdirectory=mysite/cli"

Site packages can also add, with entry points in the group:
- `qaboard.runners`: runners (qaboard/runners/__init__.py)
- `qaboard.images`: readers of their image formats (images.py), and `qaboard.thumbnails` for what isn't an image
- `qaboard.manifests`: hashes of their formats, and rules for their projects (manifests.py)
- `qaboard.hooks`: `after_run`, when a run ends (site_hooks.py), and `fix_permissions` (compat.py)
- `qaboard.annotations`: the server's sources of annotations (backend/backend/annotations.py)
What's about one site goes there, not in this repository.

Set QABOARD_IGNORE_SITE=1 to ignore the installed site packages' defaults, runners, image readers, manifests and
`after_run`, e.g. in qaboard's own tests.
"""
import os
import json
import warnings
from pathlib import Path
from typing import Any

from .yaml_files import safe_load


def site_entry_points(group):
    """Installed entry points in a group, e.g. qaboard.site or qaboard.hooks."""
    from .installed import entry_points
    return entry_points(group)


def ignores_site() -> bool:
    """QABOARD_IGNORE_SITE: what the site packages bring is ignored: see the module"""
    return os.environ.get('QABOARD_IGNORE_SITE', '').lower() in ('1', 'true', 'yes', 'on')


def _load_site_defaults():
    """Discover and load site defaults from installed entry points."""
    defaults = {}
    if ignores_site():
        return defaults
    try:
        eps = site_entry_points("qaboard.site")
        for ep in eps:
            site_module = ep.load()
            if isinstance(site_module, dict):
                defaults.update(site_module)
            elif hasattr(site_module, 'defaults'):
                defaults.update(site_module.defaults)
    except Exception:
        pass
    return defaults


_site_defaults = _load_site_defaults()


def _load_secrets(path, check_permissions=False):
  path = Path(path).expanduser()
  try:
    if not path.exists():
      return {}
    if not os.access(path, os.R_OK):
      return {}
    if check_permissions and os.name != 'nt' and path.stat().st_mode & 0o077:
      import sys
      print(f"WARNING: {path} contains secrets but is readable by other users. Run: chmod 600 {path}", file=sys.stderr)
    with path.open() as f:
      return safe_load(f) or {}
  except Exception as e:
    from yaml import YAMLError
    if not isinstance(e, (OSError, YAMLError)):
      raise
    import sys
    print(f"WARNING: Could not read {path}: {e}", file=sys.stderr)
    return {}

# Shared secrets, e.g. for the CI service account
secrets_path = os.getenv('QA_SECRETS', _site_defaults.get("QA_SECRETS"))
secrets = _load_secrets(secrets_path) if secrets_path else {}
# Per-user secrets, e.g. a personal QA_TOKEN to use the API from scripts. They win over shared secrets.
user_secrets_path = os.getenv('QA_USER_SECRETS', '~/.qaboard/secrets.yaml')
user_secrets = _load_secrets(user_secrets_path, check_permissions=True)
secrets = {**secrets, **user_secrets}


def user_config_dir() -> Path:
  """
  Where qaboard keeps the user's configuration (logins in hosts.yaml, caches...):
  %APPDATA%\\qaboard on Windows, else $XDG_CONFIG_HOME/qaboard or ~/.config/qaboard.
  It is not created here.
  """
  if os.name == 'nt':
    appdata = os.environ.get('APPDATA')
    return (Path(appdata) if appdata else Path.home() / 'AppData' / 'Roaming') / 'qaboard'
  # https://specifications.freedesktop.org/basedir-spec/latest/: relative paths are invalid and ignored
  xdg_config_home = os.environ.get('XDG_CONFIG_HOME')
  if xdg_config_home and os.path.isabs(xdg_config_home):
    return Path(xdg_config_home) / 'qaboard'
  return Path.home() / '.config' / 'qaboard'



def site_config(key, default=None):
    """Get a config value: ENV > secrets > site package > default."""
    return os.getenv(key, secrets.get(key, _site_defaults.get(key, default)))


def as_requests_verify(value):
    """
    Parses a setting like QABOARD_API_VERIFY into requests' `verify` argument:
    true/false, or the path to a CA bundle.
    """
    if value is None or isinstance(value, bool):
        return value is not False
    value = str(value).strip()
    if value.lower() in ('', '1', 'true', 'yes', 'on'):
        return True
    if value.lower() in ('0', 'false', 'no', 'off'):
        return False
    return value


def tls_warnings() -> bool:
    """
    QABOARD_TLS_WARNINGS=false: say nothing about the TLS certificates that aren't checked. For sites that turned the
    checks off (QABOARD_API_VERIFY, QABOARD_SENTRY_VERIFY): their users can't do anything about it.
    """
    return as_requests_verify(site_config('QABOARD_TLS_WARNINGS')) is not False


if not tls_warnings():
    # urllib3's InsecureRequestWarning, whatever the host: behind a proxy, it names the proxy. By its message: importing
    # urllib3 for its class is slow
    warnings.filterwarnings('ignore', message='Unverified HTTPS request')


# Locations can be specified as a path, {linux, windows}, {outputs, artifacts}...
# They are not merged key by key: when projects define them, they replace the site's.
LOCATION_KEYS = (('storage',), ('inputs', 'database'))


def site_qaboard_config_path() -> Path | None:
    """
    Path to the site's base qaboard.yaml, if any. Set QABOARD_SITE_CONFIG="" to ignore the site's.
    Like other locations, it can depend on the platform, e.g. for a variable shared by Linux and Windows CI runners:
        QABOARD_SITE_CONFIG='{"linux": "/mnt/qaboard/site.yaml", "windows": "//server/qaboard/site.yaml"}'
    """
    from .conventions import location_from_spec
    spec = site_config('QABOARD_SITE_CONFIG')
    if isinstance(spec, str) and spec.lstrip().startswith('{'):
        try:
            spec = json.loads(spec)
        except json.JSONDecodeError as e:
            raise ValueError(f"QABOARD_SITE_CONFIG is not valid JSON: {e}") from e
    if not spec:
        return None
    return location_from_spec(spec).expanduser()


def site_qaboard_config() -> dict[str, Any]:
    """The site's base qaboard.yaml: projects' qaboard.yaml are merged on top of it."""
    try:
        path = site_qaboard_config_path()
        if not path:
            return {}
        with path.open() as f:
            site_qaboard = safe_load(f) or {}
        if not isinstance(site_qaboard, dict):
            raise ValueError("expected a mapping at the top level")
    except Exception as e:
        from yaml import YAMLError
        if not isinstance(e, (OSError, YAMLError, ValueError)):
            raise
        from .ui import error
        error(f"Could not read the site's base qaboard.yaml (QABOARD_SITE_CONFIG={site_config('QABOARD_SITE_CONFIG')}): {e}")
        return {}
    # The project's identity can't have site-wide defaults
    for key in ('name', 'url'):
        (site_qaboard.get('project') or {}).pop(key, None)
    return site_qaboard


def without_locations_from(site: dict[str, Any], configs: list[dict[str, Any]]) -> dict[str, Any]:
    """Removes from the site config the locations that are defined by the projects' configs."""
    from .conventions import is_upload_storage, names_no_storage
    for *parents, key in LOCATION_KEYS:
        defined = [get_path(c, parents)[key] for c in configs if key in get_path(c, parents)]
        if not defined:
            continue
        if all(names_no_storage(value) for value in defined):
            # projects that only set storage.garbage keep the site's storage: a mapping, for theirs to be merged on it
            value = site.get(key)
            if isinstance(value, str) and not is_upload_storage(value):
                site[key] = {'path': value}
            continue
        get_path(site, parents).pop(key, None)
    return site


def get_path(d: dict[str, Any], keys) -> dict[str, Any]:
    """d[k1][k2]... or {} if it's not a mapping."""
    value: Any = d
    for k in keys:
        value = value.get(k) if isinstance(value, dict) else None
    return value if isinstance(value, dict) else {}
