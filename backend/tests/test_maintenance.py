"""
Banners, read-only mode and the answers when the database is down: backend/maintenance.py.
The database errors of the real SQLAlchemy and PostgreSQL: integration_tests/test_maintenance.py.
"""
import datetime

import pytest


UTC = datetime.timezone.utc


@pytest.fixture
def settings(monkeypatch):
  """The settings maintenance.py reads, set by each test"""
  import backend.settings
  values = {'banner.level': 'info', 'maintenance.read_only': False}
  monkeypatch.setattr(backend.settings, 'setting', lambda key: values.get(key))
  return values


def test_read_only_refuses_changes(dummy_app, settings):
  from backend import maintenance
  settings['maintenance.read_only'] = True
  with dummy_app.test_request_context('/api/v1/batch/redo/', method='POST'):
    refused = maintenance.read_only_refusal('POST', 'redo_batch')
  assert refused.status_code == 503 and refused.headers['Retry-After'] == '60'
  body = refused.get_json()
  assert body['reason'] == 'read_only' and body['retry_after'] == 60 and 'read-only' in body['error'] and 'message' not in body
  # every change, whatever the method
  for method in ('PUT', 'PATCH', 'DELETE'):
    with dummy_app.test_request_context('/api/v1/x', method=method):
      assert maintenance.read_only_refusal(method, 'anything').status_code == 503
  # what admins wrote is in the error and apart
  settings['maintenance.read_only_message'] = "The database moves until 10:00 UTC."
  with dummy_app.test_request_context('/api/v1/batch/redo/', method='POST'):
    body = maintenance.read_only_refusal('POST', 'redo_batch').get_json()
  assert body['message'] == "The database moves until 10:00 UTC." and body['error'].endswith("The database moves until 10:00 UTC.")


def test_read_only_exemptions(dummy_app, settings):
  from backend import maintenance
  settings['maintenance.read_only'] = True
  with dummy_app.test_request_context('/'):
    # reads
    for method in ('GET', 'HEAD', 'OPTIONS'):
      assert maintenance.read_only_refusal(method, 'redo_batch') is None
    # signing in and out, admins' settings, nginx's checks, POSTs that only read
    for endpoint in ('auth_post', 'logout', 'device_token', 'oidc_callback', 'admin_update_settings', 'authorize_upload', 'check_tuning'):
      assert maintenance.read_only_refusal('POST', endpoint) is None, endpoint
    # @reads_only endpoints (api/auth.py)
    def compare_images():
      pass
    compare_images.reads_only = True
    assert maintenance.read_only_refusal('POST', 'compare_images', compare_images) is None
    # when the server isn't read-only, nothing is refused
    settings['maintenance.read_only'] = False
    assert maintenance.read_only_refusal('POST', 'redo_batch') is None


def test_read_only_exemptions_exist():
  """The endpoints allowed while read-only are real routes: a renamed one would be refused unnoticed"""
  import ast
  from pathlib import Path
  from backend.maintenance import ALLOWED_WHILE_READ_ONLY
  api = Path(__file__).parent.parent / 'backend' / 'api'
  functions = {node.name for path in api.glob('*.py') for node in ast.walk(ast.parse(path.read_text())) if isinstance(node, ast.FunctionDef)}
  assert ALLOWED_WHILE_READ_ONLY <= functions, ALLOWED_WHILE_READ_ONLY - functions


def test_read_only_from_the_environment(monkeypatch):
  """QABOARD_READ_ONLY works without the database: the environment wins"""
  from backend import maintenance
  monkeypatch.setenv('QABOARD_READ_ONLY', 'true')
  monkeypatch.setenv('QABOARD_READ_ONLY_MESSAGE', 'Back at 10:00 UTC.')
  assert maintenance.read_only() and maintenance.read_only_status() == {"message": 'Back at 10:00 UTC.'}
  monkeypatch.setenv('QABOARD_READ_ONLY', 'false')
  assert not maintenance.read_only() and maintenance.read_only_status() is None


def test_banner(settings):
  from backend import maintenance
  now = datetime.datetime(2026, 12, 24, 9, tzinfo=UTC)
  assert maintenance.banner(now) is None
  settings['banner.text'] = "Maintenance on Saturday: [details](https://example.com/maintenance)"
  assert maintenance.banner(now) == {"text": settings['banner.text'], "level": 'info', "starts_at": None, "ends_at": None}
  settings.update({'banner.level': 'danger', 'banner.starts_at': '2026-12-24T08:00Z', 'banner.ends_at': '2026-12-24T12:00+02:00'})
  assert maintenance.banner(now) == {"text": settings['banner.text'], "level": 'danger', "starts_at": '2026-12-24T08:00:00Z', "ends_at": '2026-12-24T10:00:00Z'}
  # before it starts, and once it ended
  assert maintenance.banner(now.replace(hour=7)) is None
  assert maintenance.banner(now.replace(hour=10)) is None
  # times without a zone are UTC
  settings['banner.ends_at'] = '2026-12-24 10:00'
  assert maintenance.banner(now)['ends_at'] == '2026-12-24T10:00:00Z'


def test_banner_settings_checks():
  from backend.settings import DEFINITIONS, validate
  text, time = DEFINITIONS['banner.text'].check, DEFINITIONS['banner.ends_at'].check
  text("Read-only on Saturday, [details](https://example.com)")
  time('2026-12-24T08:00Z')
  time('2026-12-24T08:00:00+02:00')
  for check, value in [(text, 'x' * 501), (text, '[x](javascript:alert(1))'), (time, 'saturday'), (time, '24/12/2026')]:
    with pytest.raises(ValueError):
      check(value)
  with pytest.raises(ValueError):
    validate('banner.level', 'critical')
  assert DEFINITIONS['maintenance.read_only'].env == 'QABOARD_READ_ONLY'


def test_config_says_banner_and_read_only(dummy_app, monkeypatch):
  """Everyone gets them, signed in or not: they're on every page"""
  import sys
  import types
  from unittest.mock import MagicMock
  for name in ('func', 'and_', 'asc', 'or_', 'text'):
    monkeypatch.setattr(sys.modules['sqlalchemy'], name, MagicMock(), raising=False)
  sa_sql = types.ModuleType('sqlalchemy.sql')
  sa_sql.label = MagicMock()
  monkeypatch.setitem(sys.modules, 'sqlalchemy.sql', sa_sql)
  sys.modules.pop('backend.api.site_config', None)
  import backend.api.site_config as api
  try:
    from backend import maintenance
    monkeypatch.setattr(maintenance, 'banner', lambda: {"text": "Hello", "level": 'warning', "starts_at": None, "ends_at": None})
    monkeypatch.setattr(maintenance, 'read_only_status', lambda: {"message": None})
    with dummy_app.test_request_context('/api/v1/config'):
      config = api.get_site_config().get_json()
    assert config['banner']['text'] == "Hello" and config['read_only'] == {"message": None}
    assert 'banner' not in api.SIGNED_IN_ONLY and 'read_only' not in api.SIGNED_IN_ONLY
  finally:
    sys.modules.pop('backend.api.site_config', None)


def test_banner_header(dummy_app, settings, monkeypatch):
  """`qa` prints the banner from the X-QABoard-Banner header of the API's answers"""
  from flask import Response
  from backend import maintenance, actor
  monkeypatch.setattr(maintenance, '_header', {"value": None, "read_at": 0.0})
  settings['banner.text'] = "Maintenance on Saturday — read-only"
  with dummy_app.test_request_context('/api/v1/commits'):
    response = actor.after_request(Response('{}'))
  # headers are latin-1
  assert response.headers['X-QABoard-Banner'] == "Maintenance on Saturday ? read-only"
  with dummy_app.test_request_context('/s/some/file'):
    assert 'X-QABoard-Banner' not in actor.after_request(Response('{}')).headers
