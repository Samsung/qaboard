"""
Git hosts: where the projects' repositories live (GitLab, GitHub, Gitea/Forgejo, Bitbucket, or any git server).
We clone the repositories, receive their push webhooks, link to them, show avatars and talk to their CI.

Configuration
-------------
QABOARD_GIT_HOSTS is a JSON list, or the path to a JSON/YAML file with the list:
  [
    {"type": "github", "url": "https://github.com", "token": "ghp_..."},
    {"type": "gitlab", "url": "https://gitlab.example.com", "token_env": "GITLAB_ACCESS_TOKEN", "webhook_secret": "..."}
  ]
  - type: gitlab, github, gitea (or forgejo), bitbucket, generic
  - url: the host's web URL
  - token (or token_env, the name of a variable with the token): to clone and call the API.
    Use "user:password" if the host needs a user name (e.g. Bitbucket app passwords).
  - webhook_secret (or webhook_secret_env): the secret its webhooks send. Default: QABOARD_WEBHOOK_SECRET
  - api_url: if it's not the usual one for this type of host (e.g. https://api.github.com)
  - hostnames: other names of the host, to recognize repository URLs, e.g. an ssh alias
  - name: shown to users
  - user_avatar_url: users' avatars, with {url} and {username}
    (defaults: {url}/{username}.png for GitHub, {url}/user/avatar/{username}/-1 for Gitea/Forgejo).
    For GitLab, only for users who didn't upload an avatar. Default: QABOARD_AVATAR_URL (with {user_name})

Backward compatible with the variables we used before:
  - GITLAB_HOST and GITLAB_ACCESS_TOKEN. GITLAB_HOST defaults to https://gitlab.com if QABOARD_GIT_HOSTS isn't set either.
    Without a scheme, we use https://. Credentials in the URL are used if there's no GITLAB_ACCESS_TOKEN.
    QABOARD_GITLAB_HOSTS (comma-separated): hostnames are other names of GITLAB_HOST (e.g. an alias),
    URLs (with a scheme) are other GitLab servers that may receive GITLAB_ACCESS_TOKEN.
  - github.com, with GITHUB_ACCESS_TOKEN.
    QABOARD_GITHUB_HOSTS: GitHub Enterprise hosts that may receive GITHUB_ACCESS_TOKEN (comma-separated).
    Without a scheme, we use the scheme of the repositories' web_url (https by default).
  If QABOARD_GIT_HOSTS lists those hosts without a token, they get those tokens.
The default host, for projects we know nothing about, is GITLAB_HOST if set, else the first in QABOARD_GIT_HOSTS.

Admins can also configure them in the web app, Admin → Settings → Git hosts (git.hosts, git.webhook_secret, with their
tokens encrypted in the database): used when the environment doesn't set QABOARD_GIT_HOSTS, QABOARD_WEBHOOK_SECRET.
The server reads tokens and webhook secrets from its environment and those settings only, not from the CLI's shared secrets (QA_SECRETS):
they may have e.g. a CI token that is not meant for the server. Other settings can also come from the site package.
Invalid settings don't stop the server (or migrations): we log them, ignore what's invalid,
and refuse webhooks until they're fixed (see `GitHosts.errors`).

Repository data
---------------
Push webhooks store the repository in Project.data['git'], with the same keys for all hosts:
  {
    "hosting_type": "github",           # gitlab, github, gitea, bitbucket, generic
    "host": "https://github.com",       # the host's url, as listed in /api/v1/config's `git_hosts`
    "path_with_namespace": "org/repo",  # the repository, also the id of the root QA-Board project
    "web_url": "https://github.com/org/repo",
    "name": "repo",
    "description": "...",
    "avatar_url": "https://...",        # the project's (or GitHub owner's) avatar
    "default_branch": "main",
    "namespace": "org",
    "git_http_url": "...", "git_ssh_url": "...",
  }
GitLab projects keep all the other fields of GitLab's push events (id, visibility_level...).
Projects created by the CLI, or before hosts were configurable, can lack some of those keys:
use `git_hosts.for_repo(git)` to know their host.
"""
import logging
import os
import json
import threading
from pathlib import Path
from urllib.parse import urlparse, unquote

import yaml

from .base import GitHost, default_avatar_url, hostname_of
from .gitlab import GitLabHost
from .github import GitHubHost
from .gitea import GiteaHost
from .bitbucket import BitbucketHost
from . import committers

logger = logging.getLogger(__name__)


HOST_TYPES = {
  'gitlab': GitLabHost,
  'github': GitHubHost,
  'gitea': GiteaHost,
  'forgejo': GiteaHost,
  'bitbucket': BitbucketHost,
  'generic': GitHost,
}


class UntrustedHost(ValueError):
  pass


class GitHosts:
  """The git hosts we know about."""

  def __init__(self, hosts, default, webhook_secret='', errors=(), implicit_default=False):
    self.hosts = list(hosts)
    self.default = default
    # The default is gitlab.com because admins configured no host: a guess, not where they said repositories are
    self.implicit_default = implicit_default
    self.webhook_secret = webhook_secret
    # Invalid settings. We ignored them, but we don't know which webhook secrets were meant: we refuse webhooks.
    self.errors = list(errors)

  def __iter__(self):
    return iter(self.hosts)

  def __repr__(self):
    return f"<GitHosts {self.hosts}>"

  def public(self):
    return [h.public() for h in self.hosts]

  def has_webhook_secrets(self):
    """
    If any host has a webhook secret, webhooks from hosts without one are refused:
    otherwise anyone could send a push event that claims a repository is on such a host.
    """
    return bool(self.webhook_secret) or any(h.webhook_secret for h in self.hosts)

  def find(self, url, type=None):
    """The host of a URL or hostname."""
    if type:
      type = HOST_TYPES[type].type if type in HOST_TYPES else type
    return next((h for h in self.hosts if h.matches(url) and (not type or h.type == type)), None)

  def of_type(self, type):
    if self.default.type == type:
      return self.default
    return next((h for h in self.hosts if h.type == type), None)

  def for_repo(self, git=None, project_url=None):
    """
    The host of a repository, from its Project.data['git'] (see above).
    project_url: from qaboard.yaml, for projects that have no git data.
    If data['git']['host'] is not configured anymore, we look at its web_url, then use the default host of its type.
    """
    git = git or {}
    hosting_type = git.get('hosting_type')
    for url in (git.get('host'), git.get('web_url'), project_url):
      host = self.find(url, hosting_type) if isinstance(url, str) and url else None
      if host:
        return self.with_scheme_of(host, git.get('web_url'))
    if git.get('web_url') and hosting_type not in (None, 'gitlab'):
      raise UntrustedHost(f"Unknown {hosting_type} host: {git['web_url']}. Add it in Admin → Settings → Git hosts (or QABOARD_GIT_HOSTS).")
    # The repository says it's on a host nobody configured (e.g. qaboard.yaml's project.url): with only the implicit
    # gitlab.com, we would clone whatever has the same path there. Admins who set GITLAB_HOST keep the old fallback
    # (their aliases, URLs of a renamed server...).
    if self.implicit_default:
      # URLs only (https://host/..., git@host:...), not e.g. "group/repo"
      elsewhere = next((url for url in (git.get('web_url'), project_url) if isinstance(url, str) and ('://' in url or '@' in url) and hostname_of(url)), None)
      if elsewhere:
        raise UntrustedHost(f"Unknown git host: {elsewhere}. Add it in Admin → Settings → Git hosts (or QABOARD_GIT_HOSTS).")
    # Before hosts were configurable, all repositories were on GITLAB_HOST, except GitHub's.
    host = self.of_type(hosting_type) if hosting_type else self.default
    if not host:
      raise UntrustedHost(f"No {hosting_type} host is configured. Add one in Admin → Settings → Git hosts (or QABOARD_GIT_HOSTS).")
    return host

  def with_scheme_of(self, host, web_url):
    """Hosts from QABOARD_GITHUB_HOSTS use the scheme of their repositories, like before."""
    if not host.scheme_from_repositories or not isinstance(web_url, str) or not web_url.startswith('http://'):
      return host
    return host.with_scheme('http')

  def describe(self, git, project_url=None):
    """Adds hosting_type and host to a repository's data (if we know its host)."""
    try:
      return self.for_repo(git, project_url).describe(git or {})
    except UntrustedHost:
      return git


def read_hosts_config(value):
  """QABOARD_GIT_HOSTS: a JSON list, or the path to a JSON/YAML file"""
  if not value:
    return []
  if isinstance(value, list):
    return value
  value = value.strip()
  try:
    if value.startswith(('[', '{')):
      hosts = json.loads(value)
    else:
      with Path(value).expanduser().open() as f:
        hosts = yaml.safe_load(f) or []
  except (OSError, ValueError, yaml.YAMLError) as e:
    raise ValueError(f"Could not read QABOARD_GIT_HOSTS: {e}")
  if not isinstance(hosts, list) or not all(isinstance(h, dict) for h in hosts):
    raise ValueError("QABOARD_GIT_HOSTS should be a list of {type, url, ...}")
  return hosts


def make_host(entry, get_secret):
  entry = dict(entry)
  type = entry.pop('type', None)
  if type not in HOST_TYPES:
    raise ValueError(f"QABOARD_GIT_HOSTS: unknown type {type!r}, expected one of {', '.join(HOST_TYPES)}")
  for key in ('token', 'webhook_secret'):
    variable = entry.pop(f'{key}_env', None)
    if variable and not entry.get(key):
      entry[key] = get_secret(variable, '')
  if isinstance(entry.get('hostnames'), str):
    entry['hostnames'] = [entry['hostnames']]
  try:
    return HOST_TYPES[type](**entry)
  except TypeError as e:
    raise ValueError(f"QABOARD_GIT_HOSTS: invalid entry for {entry.get('url')}: {e}")


def legacy_url(name, value):
  """
  GITLAB_HOST & co. Like before, we accept hostnames without a scheme (we use https), and credentials in the URL.
  Returns (url, "user:password" or None)
  """
  value = str(value).strip().rstrip('/')
  if '://' not in value:
    # not the value: it can have credentials
    logger.warning("%s has no scheme: we use https://", name)
    value = f"https://{value}"
  try:
    parsed = urlparse(value)
    port = parsed.port
  except ValueError as e:
    raise ValueError(f"Invalid {name}: {value!r} ({e})")
  credentials = None
  if parsed.username or parsed.password:
    credentials = f"{unquote(parsed.username or '')}:{unquote(parsed.password or '')}"
    value = parsed._replace(netloc=f"{parsed.hostname}{f':{port}' if port else ''}").geturl()
  return value, credentials


def server_setting(name, default=None):
  """Settings: environment variables > site package. Not the CLI's secrets files."""
  from qaboard.site_config import _site_defaults
  return os.environ.get(name, _site_defaults.get(name, default))


def server_secret(name, default=None):
  """Tokens and secrets: only from the environment."""
  return os.environ.get(name, default)


# The admin panel's settings (backend/settings.py) for the variables, when the environment (or site package) doesn't set them
SETTINGS_OF_VARIABLES = {
  'QABOARD_GIT_HOSTS': 'git.hosts',
  'QABOARD_WEBHOOK_SECRET': 'git.webhook_secret',
  'QABOARD_AVATAR_URL': 'web.avatar_url',
}


def _from_settings(name, default):
  from .. import settings
  key = SETTINGS_OF_VARIABLES.get(name)
  if not key:
    return default
  value = settings.setting(key)
  if key == 'git.hosts':
    # the saved records, without their ids
    return [{k: v for k, v in record.items() if k != 'id' and v not in (None, '', [])} for record in value or []] or default
  return value or default


def setting_or_variable(name, default=None):
  """Environment variables > site package > the admin panel's settings"""
  value = server_setting(name)
  return value if value not in (None, '') else _from_settings(name, default)


def secret_or_variable(name, default=None):
  """Environment variables > the admin panel's settings"""
  value = server_secret(name)
  return value if value not in (None, '') else _from_settings(name, default)


def hosts_configured() -> bool:
  """Whether admins said where their repositories are, or gave tokens: gitlab.com and github.com are always known"""
  return any(setting_or_variable(name) for name in ('QABOARD_GIT_HOSTS', 'GITLAB_HOST', 'QABOARD_GITLAB_HOSTS', 'QABOARD_GITHUB_HOSTS')) \
    or any(server_secret(name) for name in ('GITLAB_ACCESS_TOKEN', 'GITHUB_ACCESS_TOKEN'))


def load_git_hosts(get=None, get_secret=None, strict=False):
  """
  get(name, default): reads the settings. Default: environment variables > site package > Admin → Settings.
  get_secret(name, default): reads tokens and webhook secrets. Default: environment variables > Admin → Settings. In tests: `get`.
  strict: raise ValueError for invalid settings, instead of logging and ignoring them (see GitHosts.errors).
  """
  if get is None:
    get, get_secret = setting_or_variable, get_secret or secret_or_variable
  get_secret = get_secret or get
  errors = []
  def invalid(message):
    if strict:
      raise ValueError(message)
    logger.error("%s. Webhooks are refused until it's fixed.", message)
    errors.append(message)

  hosts_config = get('QABOARD_GIT_HOSTS')
  try:
    entries = read_hosts_config(hosts_config)
  except ValueError as e:
    invalid(str(e))
    entries = []
  configured = []
  for entry in entries:
    try:
      configured.append(make_host(entry, get_secret))
    except ValueError as e:
      invalid(str(e))

  gitlab_token, github_token = get_secret('GITLAB_ACCESS_TOKEN', '') or '', get_secret('GITHUB_ACCESS_TOKEN', '') or ''
  def legacy_host(cls, name, value, token):
    try:
      url, credentials = legacy_url(name, value)
      if credentials and token:
        logger.warning("We ignore the credentials in %s, and use its token", name)
      return cls(url, token=token or credentials or '')
    except ValueError as e:
      invalid(f"{name}: {e}")
  split = lambda name: [h.strip() for h in str(get(name, '') or '').split(',') if h.strip()]

  gitlab_host = get('GITLAB_HOST')
  legacy = []
  if gitlab_host:
    legacy_gitlab = legacy_host(GitLabHost, 'GITLAB_HOST', gitlab_host, gitlab_token)
  elif not hosts_config:
    legacy_gitlab = GitLabHost('https://gitlab.com', token=gitlab_token)
  else:
    legacy_gitlab = None
  gitlab_aliases = []
  for value in split('QABOARD_GITLAB_HOSTS'):
    if '://' in value: # another GitLab server
      legacy.append(legacy_host(GitLabHost, 'QABOARD_GITLAB_HOSTS', value, gitlab_token))
    elif hostname_of(value):
      gitlab_aliases.append(hostname_of(value))
  github_hosts = [GitHubHost('https://github.com', token=github_token)]
  for value in split('QABOARD_GITHUB_HOSTS'):
    host = legacy_host(GitHubHost, 'QABOARD_GITHUB_HOSTS', value if '://' in value else f"https://{value}", github_token)
    if host and '://' not in value:
      host.scheme_from_repositories = True
    github_hosts.append(host)
  legacy = [legacy_gitlab, *legacy, *github_hosts]

  hosts = list(configured)
  for candidate in legacy:
    if not candidate:
      continue
    # A GitLab and a GitHub host can have the same hostname, e.g. GITLAB_HOST was a GitHub Enterprise server
    same = next((h for h in hosts if h.type == candidate.type and h.hostname == candidate.hostname), None)
    if same:
      same.token = same.token or candidate.token
    elif candidate.hostname == 'github.com' and any(h.hostname == 'github.com' for h in hosts):
      pass # e.g. configured as a "generic" host
    else:
      hosts.append(candidate)

  if legacy_gitlab:
    default = next(h for h in hosts if h.type == 'gitlab' and h.hostname == legacy_gitlab.hostname)
  else:
    default = hosts[0]

  # Other names of the GitLab server, like before: the same token, scheme, users...
  gitlab = default if default.type == 'gitlab' else next((h for h in hosts if h.type == 'gitlab'), None)
  for alias in gitlab_aliases:
    if any(h.matches(alias) for h in hosts if h.type == 'gitlab'):
      continue
    if gitlab:
      gitlab.hostnames.add(alias)
    else:
      hosts.append(GitLabHost(f"https://{alias}", token=gitlab_token))

  webhook_secret = get_secret('QABOARD_WEBHOOK_SECRET', '') or ''
  # The site's avatars for users, e.g. from a company directory, for GitLab users who didn't upload one
  avatar_url = get('QABOARD_AVATAR_URL')
  for host in hosts:
    host.webhook_secret = host.webhook_secret or webhook_secret
    if avatar_url and host.type == 'gitlab' and not host.user_avatar_url:
      host.user_avatar_url = avatar_url.replace('{user_name}', '{username}')
  implicit_default = not gitlab_host and not hosts_config and not gitlab_aliases
  return GitHosts(hosts, default, webhook_secret, errors, implicit_default=implicit_default)


class LiveGitHosts:
  """
  The git hosts, as configured now: rebuilt when admins change them in Admin → Settings (git.hosts...).
  Behaves like GitHosts. Nothing is read when it's imported: only when it's first used.
  """

  def __init__(self, load=load_git_hosts):
    self._load = load
    self._hosts = None
    self._version = None
    self._lock = threading.Lock()

  def current(self) -> GitHosts:
    from .. import settings
    version = settings.version()
    if self._hosts is None or version != self._version:
      with self._lock:
        if self._hosts is None or version != self._version:
          self._hosts, self._version = self._load(), version
    return self._hosts

  def __getattr__(self, name):
    return getattr(self.current(), name)

  def __iter__(self):
    return iter(self.current())

  def __repr__(self):
    return repr(self.current())


git_hosts = LiveGitHosts()


def committer_avatar_url(name, git=None, project_url=None):
  """The avatar of a commit's author, in a repository described by Project.data['git']. No network calls."""
  if not name:
    return ''
  committer = committers.lookup(name)
  try:
    host = git_hosts.for_repo(git, project_url)
  except UntrustedHost:
    return default_avatar_url(committer)
  return host.avatar_url(name, committer)
