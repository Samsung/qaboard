"""
Tests for /api/v1/config in backend/api/site_config.py
"""
import sys
import json
import types
import importlib
from pathlib import Path
from unittest.mock import MagicMock

import pytest


SITE_MAPPINGS = [["\\\\netapp\\algo_data", "/stage/algo_data"]]


@pytest.fixture
def reload_config(monkeypatch, tmp_path):
  """Re-import the site config and the route module, as they read the configuration at import time."""
  monkeypatch.setenv('QABOARD_DATA_DIR', str(tmp_path))
  monkeypatch.delenv('QABOARD_PATH_MAPPINGS', raising=False)
  import qaboard.site_config
  monkeypatch.setattr(qaboard.site_config, 'secrets', {})
  # conftest.py replaces sqlalchemy with an empty module
  for name in ('func', 'and_', 'asc', 'or_', 'text'):
    monkeypatch.setattr(sys.modules['sqlalchemy'], name, MagicMock(), raising=False)
  sa_sql = types.ModuleType('sqlalchemy.sql')
  sa_sql.label = MagicMock()
  monkeypatch.setitem(sys.modules, 'sqlalchemy.sql', sa_sql)

  def reload(site_defaults, signed_in=True):
    monkeypatch.setattr(qaboard.site_config, '_site_defaults', site_defaults)
    sys.modules.pop('qaboard.compat', None)
    sys.modules.pop('backend.api.site_config', None)
    api = importlib.import_module('backend.api.site_config')
    # most tests read what signed-in users get (test_what_anonymous_callers_get: the others)
    if signed_in:
      monkeypatch.setattr(api, '_signed_in', lambda: True)
    return api

  yield reload
  # Don't leak the patched configuration to other tests
  sys.modules.pop('qaboard.compat', None)
  sys.modules.pop('backend.api.site_config', None)


def test_path_mappings_from_site_package(dummy_app, reload_config):
  api = reload_config({'QABOARD_PATH_MAPPINGS': json.dumps(SITE_MAPPINGS)})
  with dummy_app.test_request_context('/api/v1/config'):
    assert api.get_site_config().get_json()['path_mappings'] == SITE_MAPPINGS


def test_path_mappings_env_wins_over_site_package(dummy_app, reload_config, monkeypatch):
  env_mappings = [["\\\\mars\\raid", "/raid"]]
  monkeypatch.setenv('QABOARD_PATH_MAPPINGS', json.dumps(env_mappings))
  api = reload_config({'QABOARD_PATH_MAPPINGS': json.dumps(SITE_MAPPINGS)})
  with dummy_app.test_request_context('/api/v1/config'):
    assert api.get_site_config().get_json()['path_mappings'] == env_mappings


def test_path_mappings_default(dummy_app, reload_config):
  api = reload_config({})
  with dummy_app.test_request_context('/api/v1/config'):
    assert api.get_site_config().get_json()['path_mappings'] == []


def test_git_hosts(dummy_app, reload_config, monkeypatch):
  import backend.git_hosts as git_hosts
  env = {"GITLAB_HOST": "https://gitlab.example.com", "GITLAB_ACCESS_TOKEN": "secret", "GITHUB_ACCESS_TOKEN": "secret"}
  monkeypatch.setattr(git_hosts, 'git_hosts', git_hosts.load_git_hosts(lambda key, default=None: env.get(key, default)))
  api = reload_config({})
  with dummy_app.test_request_context('/api/v1/config'):
    config = api.get_site_config().get_json()
  assert config['git_web_url'] == "https://gitlab.example.com"
  assert config['git_hosts'] == [
    {"type": "gitlab", "url": "https://gitlab.example.com", "name": "gitlab.example.com"},
    {"type": "github", "url": "https://github.com", "name": "github.com"},
  ]
  assert "secret" not in json.dumps(config)


def test_sentry(dummy_app, reload_config, monkeypatch):
  for key in ('SENTRY_DSN', 'SENTRY_FRONTEND_DSN', 'SENTRY_ENVIRONMENT', 'SENTRY_TRACES_SAMPLE_RATE', 'SENTRY_SAMPLE_RATE'):
    monkeypatch.delenv(key, raising=False)
  api = reload_config({})
  with dummy_app.test_request_context('/api/v1/config'):
    config = api.get_site_config().get_json()
  assert config['sentry_dsn'] is None
  assert config['sentry_environment'] == 'production'
  assert config['sentry_traces_sample_rate'] == 0.2

  monkeypatch.setenv('SENTRY_DSN', 'https://backend@sentry.example.com/1')
  monkeypatch.setenv('SENTRY_ENVIRONMENT', 'staging')
  monkeypatch.setenv('SENTRY_SAMPLE_RATE', '0.5') # the former name
  with dummy_app.test_request_context('/api/v1/config'):
    config = api.get_site_config().get_json()
  assert config['sentry_dsn'] == 'https://backend@sentry.example.com/1'
  assert config['sentry_environment'] == 'staging'
  assert config['sentry_traces_sample_rate'] == 0.5

  monkeypatch.setenv('SENTRY_FRONTEND_DSN', 'https://frontend@sentry.example.com/2')
  monkeypatch.setenv('SENTRY_TRACES_SAMPLE_RATE', '1')
  with dummy_app.test_request_context('/api/v1/config'):
    config = api.get_site_config().get_json()
  assert config['sentry_dsn'] == 'https://frontend@sentry.example.com/2'
  assert config['sentry_traces_sample_rate'] == 1.0


def test_site_texts(dummy_app, reload_config, monkeypatch):
  monkeypatch.setenv('QABOARD_LOGIN_HINT', 'Use your Windows credentials')
  monkeypatch.setenv('QABOARD_WEBCDE_INSTALLER', '\\\\server\\share\\WebCDE_Setup.exe')
  monkeypatch.setenv('QABOARD_SUPPORT_URL', 'mailto:qaboard-admins@example.com')
  api = reload_config({})
  with dummy_app.test_request_context('/api/v1/config'):
    config = api.get_site_config().get_json()
  assert config['login_hint'] == 'Use your Windows credentials'
  # people report abusive files to this server's admins
  assert config['report_url'] == 'mailto:qaboard-admins@example.com'
  assert config['webcde_installer'] == '\\\\server\\share\\WebCDE_Setup.exe'


def test_site_texts_default(dummy_app, reload_config, monkeypatch):
  monkeypatch.delenv('QABOARD_LOGIN_HINT', raising=False)
  monkeypatch.delenv('QABOARD_WEBCDE_INSTALLER', raising=False)
  monkeypatch.delenv('QABOARD_SUPPORT_URL', raising=False)
  api = reload_config({})
  with dummy_app.test_request_context('/api/v1/config'):
    config = api.get_site_config().get_json()
  assert config['login_hint'] is None
  # the default support link is QA-Board's issue tracker: not where to report a file of this server
  assert config['support_url'] and config['report_url'] is None
  assert config['webcde_installer'] is None


def test_cli_requirements(dummy_app, reload_config, monkeypatch):
  """What scripts install besides qaboard, e.g. a site package: the web app's Script snippets use it"""
  monkeypatch.delenv('QABOARD_CLI_REQUIREMENTS', raising=False)
  api = reload_config({})
  with dummy_app.test_request_context('/api/v1/config'):
    assert api.get_site_config().get_json()['cli_requirements'] == ['qaboard']
  monkeypatch.setenv('QABOARD_CLI_REQUIREMENTS', ' qaboard-site-acme @ git+ssh://git@git.example.com/infra/qaboard#subdirectory=deployments/acme/cli , qaboard,extra ')
  with dummy_app.test_request_context('/api/v1/config'):
    assert api.get_site_config().get_json()['cli_requirements'] == ['qaboard', 'qaboard-site-acme @ git+ssh://git@git.example.com/infra/qaboard#subdirectory=deployments/acme/cli', 'extra']


def test_app_name_and_footer(dummy_app, reload_config, monkeypatch):
  api = reload_config({})
  monkeypatch.setattr(api, 'app_name', lambda: 'QA Marks')
  monkeypatch.setattr(api, 'setting', lambda key: '© Acme' if key == 'web.footer' else None)
  with dummy_app.test_request_context('/api/v1/config'):
    config = api.get_site_config().get_json()
  assert config['app_name'] == 'QA Marks' and config['footer'] == '© Acme' and config['logo_url'] is None


def test_welcome_and_featured_projects(dummy_app, reload_config, monkeypatch):
  """What signed-out visitors see first (web.welcome_title, web.welcome_text), and the projects Explore shows first"""
  api = reload_config({})
  values = {'web.welcome_title': 'QA-Board at Acme', 'web.welcome_text': 'Open a project.\n\n[About us](https://example.com)',
            'web.featured_projects': ['acme/examples']}
  monkeypatch.setattr(api, 'setting', lambda key: values.get(key))
  import backend.access
  monkeypatch.setattr(backend.access, 'can', lambda permission, project_id: permission == 'project.read' and project_id != 'acme/private')
  values['web.featured_projects'] = ['acme/examples', 'acme/private']
  with dummy_app.test_request_context('/api/v1/config'):
    config = api.get_site_config().get_json()
  assert config['welcome'] == {'title': 'QA-Board at Acme', 'text': 'Open a project.\n\n[About us](https://example.com)'}
  # the others' ids aren't told
  assert config['featured_projects'] == ['acme/examples']
  values.clear()
  with dummy_app.test_request_context('/api/v1/config'):
    config = api.get_site_config().get_json()
  assert config['welcome'] == {'title': None, 'text': None} and config['featured_projects'] == []


def test_showcases(dummy_app, reload_config, monkeypatch):
  """The things to try (web.showcases): only those of the projects the user can read"""
  api = reload_config({})
  showcases = [
    {'id': 'a', 'project': 'acme/examples', 'title': 'Compare two denoisers', 'text': 'Zoom.', 'link': '/acme/examples/commit/abc'},
    {'id': 'b', 'project': 'acme/private', 'title': 'Secret', 'text': None, 'link': '/acme/private'},
  ]
  monkeypatch.setattr(api, 'setting', lambda key: showcases if key == 'web.showcases' else None)
  import backend.access
  monkeypatch.setattr(backend.access, 'can', lambda permission, project_id: permission == 'project.read' and project_id != 'acme/private')
  with dummy_app.test_request_context('/api/v1/config'):
    config = api.get_site_config().get_json()
  assert config['showcases'] == [{'project': 'acme/examples', 'title': 'Compare two denoisers', 'text': 'Zoom.', 'link': '/acme/examples/commit/abc'}]


def test_showcases_checks():
  from backend.settings import validate
  good = {'project': 'acme/isp', 'title': 'Compare two denoisers', 'link': '/acme/isp/commit/abc?selected_views=visualizations'}
  assert validate('web.showcases', [good]) == [{**good, 'text': None}]
  for bad in [{**good, 'link': 'https://evil.example.com'}, {**good, 'link': '//evil.example.com/x'}, {**good, 'link': '/a b'},
              {**good, 'link': '/\\evil.example.com'}, {**good, 'title': '<b>'}, {**good, 'title': 'x' * 81},
              {**good, 'text': 'x' * 241}, {**good, 'project': '/root'}, {k: v for k, v in good.items() if k != 'link'},
              {**good, 'icon': 'star'}]:
    with pytest.raises(ValueError):
      validate('web.showcases', [bad])
  with pytest.raises(ValueError):
    validate('web.showcases', [good] * 61)


def test_demo_showcases_are_valid():
  """What the demo data restores (docs-media/demo-data/restore.sh) is a value admins could save"""
  from backend.settings import validate
  path = Path(__file__).resolve().parents[2] / 'docs-media' / 'demo-data' / 'showcases.json'
  if not path.exists():  # the backend's image has no docs-media; the repository's CI checks it
    pytest.skip('no docs-media/ next to the backend')
  demo = json.loads(path.read_text())
  assert validate('web.showcases', demo) == [{'text': None, **showcase} for showcase in demo]


def test_welcome_and_featured_projects_checks():
  from backend.settings import DEFINITIONS
  title, text, featured = (DEFINITIONS[key].check for key in ('web.welcome_title', 'web.welcome_text', 'web.featured_projects'))
  title('QA-Board at Acme')
  text('Line\n\nAnother, with [a link](https://example.com) and [mail](mailto:qa@example.com)')
  featured(['acme/examples', 'demo', 'a/b/c'])
  for check, value in [(title, 'two\nlines'), (title, '<b>'), (title, 'x' * 81), (text, '[x](javascript:alert(1))'), (text, 'x' * 2001),
                       (featured, ['/root']), (featured, ['a b']), (featured, ['group/']), (featured, [1]), (featured, [f'p{i}' for i in range(25)])]:
    with pytest.raises(ValueError):
      check(value)


def config_as(dummy_app, api, user):
  from types import SimpleNamespace
  from flask import g
  with dummy_app.test_request_context('/api/v1/config'):
    g.actor = SimpleNamespace(user=user)
    response = api.get_site_config()
    return response.get_json(), response.headers


def test_what_anonymous_callers_get(dummy_app, reload_config, monkeypatch):
  """Not how the server's organization is set up: paths, git hosts, a company directory, packages, annotation sources"""
  import backend.git_hosts as git_hosts
  env = {"GITLAB_HOST": "https://gitlab.example.com", "GITLAB_ACCESS_TOKEN": "secret"}
  monkeypatch.setattr(git_hosts, 'git_hosts', git_hosts.load_git_hosts(lambda key, default=None: env.get(key, default)))
  monkeypatch.setenv('QABOARD_PATH_MAPPINGS', json.dumps(SITE_MAPPINGS))
  monkeypatch.setenv('QABOARD_CLI_REQUIREMENTS', 'qaboard-site-acme @ git+ssh://git@git.example.com/infra/qaboard')
  monkeypatch.setenv('QABOARD_WEBCDE_INSTALLER', '\\\\server\\share\\WebCDE_Setup.exe')
  monkeypatch.setenv('QABOARD_AVATAR_URL', 'https://directory.example.com/photos/{user_name}.jpg')
  monkeypatch.setenv('QABOARD_LOGIN_HINT', 'Use your Acme credentials')
  monkeypatch.setenv('QABOARD_IMAGE_SERVERS', '{"default": "/iiif/2/"}')
  api = reload_config({}, signed_in=False)
  sources = [{"id": "labels", "label": "Labels", "description": "On \\\\labels\\share", "group_noun": None}]
  monkeypatch.setattr(api, 'describe_sources', lambda: sources)
  signed_in, _ = config_as(dummy_app, api, user=object())
  anonymous, headers = config_as(dummy_app, api, user=None)
  assert signed_in['path_mappings'] == SITE_MAPPINGS and signed_in['annotation_sources'] == sources
  assert signed_in['git_web_url'] == "https://gitlab.example.com" and signed_in['git_hosts']
  assert signed_in['avatar_url_template'] and signed_in['webcde_installer'] and len(signed_in['cli_requirements']) == 2
  assert {key: anonymous[key] for key in api.SIGNED_IN_ONLY} == {
    "path_mappings": [], "git_web_url": None, "git_hosts": [], "annotation_sources": [], "cli_requirements": ['qaboard'],
    "avatar_url_template": None, "webcde_installer": None, "server_actions": {},
  }
  assert signed_in['server_actions']
  text = json.dumps(anonymous)
  for internal in ('netapp', 'gitlab.example.com', 'git.example.com', 'directory.example.com', 'WebCDE', 'labels'):
    assert internal not in text, internal
  # what the web app needs to show the sign-in page, public projects and their images, and what `qa doctor` reads
  for key in ('image_servers', 'login_type', 'require_sign_in', 'local_signup', 'setup_required', 'login_hint', 'app_name',
              'logo_url', 'footer', 'support_url', 'welcome', 'featured_projects', 'docs_root', 'sandbox_html', 'ingest_auth',
              'uploads', 'local_changes', 'sentry_dsn', 'analytics_enabled'):
    assert anonymous[key] == signed_in[key], key
  assert anonymous['image_servers'] == {"default": "/iiif/2/"} and anonymous['login_hint'] == 'Use your Acme credentials'
  # the answer depends on who asks: browsers and proxies don't give one user's to another
  assert headers['Cache-Control'] == 'private, no-cache'
  assert {'Cookie', 'Authorization'} <= {v.strip() for v in headers['Vary'].split(',')}


def test_image_servers_only_for_who_reads_projects(dummy_app, reload_config, monkeypatch):
  """Where sign-in is required, anonymous callers read no project: they don't get where the image servers are"""
  servers = {"default": "/iiif/2/", "raw": "https://images.example.com/iiif/2/"}
  monkeypatch.setenv('QABOARD_IMAGE_SERVERS', json.dumps(servers))
  api = reload_config({}, signed_in=False)
  # visitors of public projects see their images
  assert config_as(dummy_app, api, user=None)[0]['image_servers'] == servers
  monkeypatch.setenv('QABOARD_LOGIN_REQUIRED', '1')
  anonymous, _ = config_as(dummy_app, api, user=None)
  assert anonymous['require_sign_in'] is True and anonymous['image_servers'] == {"default": "/iiif/2/"}
  assert config_as(dummy_app, api, user=object())[0]['image_servers'] == servers


@pytest.mark.parametrize("runner, bridge, expected", [
  (None, None, {"start": "no_runner", "redo": "no_runner"}),
  (None, "ssh lsf {command}", {"start": "no_runner", "redo": None}),
  ("kubernetes", None, {"start": None, "redo": None}),
  ("local", None, {"start": None, "redo": None}),
  ("lsf", None, {"start": None, "redo": "no_lsf_bridge"}),
  ("lsf", "ssh lsf {command}", {"start": None, "redo": None}),
  ("dask", None, {"start": "unknown_runner", "redo": "unknown_runner"}),
])
def test_why_the_server_starts_no_batches(dummy_app, reload_config, monkeypatch, runner, bridge, expected):
  """The web app says why before people click (webapp/src/batches/batchSituation.js): codes only, not the runner or where it runs"""
  for name, value in (("QABOARD_TUNING_RUNNER", runner), ("QA_RUNNERS_LSF_BRIDGE", bridge)):
    if value is None:
      monkeypatch.delenv(name, raising=False)
    else:
      monkeypatch.setenv(name, value)
  api = reload_config({})
  for user in (object(), None):
    config, _ = config_as(dummy_app, api, user=user)
    assert config["batches"] == expected
    assert "ssh lsf" not in json.dumps(config) and "dask" not in json.dumps(config)
  # the same reasons as the refusals
  from backend import server_runner
  monkeypatch.setattr(server_runner, '_docs', lambda: '/docs/backend-admin/runners')
  monkeypatch.setattr(server_runner, '_agents_docs', lambda: '/docs/backend-admin/agents')
  assert (server_runner.refusal() is None) == (expected["start"] is None)
  assert (server_runner.refusal(redo=True) is None) == (expected["redo"] is None)


@pytest.mark.parametrize('shared', [True, False])
def test_storage_capabilities(dummy_app, reload_config, monkeypatch, shared):
  """What people and runs share with the server: the web app offers paths and exports to folders only when shared"""
  api = reload_config({})
  monkeypatch.setattr(api.storage, 'shared_folders', lambda: shared)
  with dummy_app.test_request_context('/api/v1/config'):
    config = api.get_site_config().get_json()
    # data_folders: whether the server reads folders that aren't its storage (datasets), for the viewers' "vs input"
    assert config['storage'] == {'shared_folders': shared, 'shared_paths': shared, 'data_folders': False}
    # where people export: folders where they open the server's storage, else zips (storage.export_destinations)
    assert config['exports'] == {'destinations': ['folder'] if shared else ['zip']}
