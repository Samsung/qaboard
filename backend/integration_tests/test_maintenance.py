"""
Maintenance (backend/maintenance.py) in the real app: read-only mode and its exemptions, the database being down,
the jobs worker pausing. Unit tests: tests/test_maintenance.py.
"""
import time

import psycopg2
import psycopg2.errors
import pytest
from sqlalchemy import exc

from .conftest import login, new_token, bearer
from .test_ingest import send


@pytest.fixture
def admin(logged_in):
  return logged_in('root', is_admin=True)


def set_read_only(admin, on: bool, message=None):
  from backend import settings
  response = admin.post('/api/v1/admin/settings', json={"maintenance.read_only": on, "maintenance.read_only_message": message})
  assert response.status_code == 200, response.get_json()
  settings.invalidate_cache()


def test_read_only_mode(admin, logged_in, make_client):
  """Changes are refused, reads work, people sign in and out, admins turn it off. Turning it on and off is audited."""
  alice = logged_in('alice')
  token = new_token(alice)
  set_read_only(admin, True, "Back at 10:00 UTC.")
  config = make_client().get('/api/v1/config').get_json()
  assert config['read_only'] == {"message": "Back at 10:00 UTC."}

  # changes: from the web app, with a token, and results
  refused = alice.post('/api/v1/user/tokens', json={"name": "x", "scopes": ["read"]})
  assert refused.status_code == 503 and refused.headers['Retry-After'] == '60'
  body = refused.get_json()
  assert body['reason'] == 'read_only' and body['retry_after'] == 60 and body['message'] == "Back at 10:00 UTC."
  assert alice.post('/api/v1/user/preferences', json={}).status_code == 503
  assert send(make_client(), 'output', headers=bearer(token["token"])).get_json()['reason'] == 'read_only'
  # git hosts' webhooks
  assert make_client().post('/webhook/github', json={}).status_code == 503
  # admins too: only settings
  assert admin.post('/api/v1/user/tokens', json={"name": "x", "scopes": ["read"]}).status_code == 503

  # reads
  assert alice.get('/api/v1/user/me/').get_json()['user_name'] == 'alice'
  assert make_client().get('/api/v1/projects', headers=bearer(token["token"])).status_code == 200
  # signing in and out
  again = login(make_client(), 'alice')
  assert again.post('/api/v1/user/logout/').status_code < 400

  # admins turn it off
  set_read_only(admin, False)
  assert make_client().get('/api/v1/config').get_json()['read_only'] is None
  assert alice.post('/api/v1/user/tokens', json={"name": "x", "scopes": ["read"]}).status_code == 201
  from backend.models import AuditEvent
  changes = [e.changes for e in AuditEvent.query.filter(AuditEvent.action == 'setting.update', AuditEvent.target_id == 'maintenance.read_only').order_by(AuditEvent.id)]
  assert len(changes) == 2


def test_read_only_from_the_environment(logged_in, monkeypatch):
  from backend import settings
  alice = logged_in('alice')
  monkeypatch.setenv('QABOARD_READ_ONLY', 'true')
  settings.invalidate_cache()
  assert alice.post('/api/v1/user/tokens', json={"name": "x", "scopes": ["read"]}).get_json()['reason'] == 'read_only'
  # tokens' last use isn't saved either
  monkeypatch.delenv('QABOARD_READ_ONLY')
  settings.invalidate_cache()
  assert alice.post('/api/v1/user/tokens', json={"name": "x", "scopes": ["read"]}).status_code == 201


def connection_refused():
  return exc.OperationalError("SELECT 1", {}, psycopg2.OperationalError('connection to server at "db" failed: Connection refused'))


def test_database_down(app, client, logged_in, monkeypatch):
  """503 unavailable with Retry-After, not a 500, wherever it fails (here: finding who calls); the next request works"""
  from backend.sign_in import sessions
  alice = logged_in('alice')
  real = sessions.current
  def down():
    raise connection_refused()
  monkeypatch.setattr(sessions, 'current', down)
  answer = alice.get('/api/v1/projects')
  assert answer.status_code == 503, answer.get_data(as_text=True)
  assert answer.headers['Retry-After'] == '30'
  body = answer.get_json()
  assert body['reason'] == 'unavailable' and body['retry_after'] == 30 and "can't reach its database" in body['error']
  # what the error says of the database (its host...) stays in the logs
  assert '"db"' not in answer.get_data(as_text=True)
  monkeypatch.setattr(sessions, 'current', real)
  assert alice.get('/api/v1/user/me/').get_json()['user_name'] == 'alice'


def test_pool_timeout(client, monkeypatch):
  from backend.api import site_config as api
  def busy():
    raise exc.TimeoutError("QueuePool limit of size 4 overflow 1 reached")
  monkeypatch.setattr(api, 'featured_projects', busy)
  assert client.get('/api/v1/config').get_json()['reason'] == 'unavailable'


def test_database_read_only(logged_in, monkeypatch):
  """A database that only takes reads (e.g. a standby): 503 read_only"""
  from backend.api import tokens
  alice = logged_in('alice')
  def refused(*args, **kwargs):
    raise exc.InternalError("INSERT INTO tokens ...", {}, ReadOnly())
  monkeypatch.setattr(tokens.tokens_lib, 'mint', refused)
  answer = alice.post('/api/v1/user/tokens', json={"name": "x", "scopes": ["read"]})
  assert answer.status_code == 503 and answer.get_json()['reason'] == 'read_only'
  monkeypatch.undo()
  assert alice.get('/api/v1/user/me/').status_code == 200


class ReadOnly(psycopg2.errors.ReadOnlySqlTransaction):
  pgcode = '25006'


class QueryCanceled(psycopg2.errors.QueryCanceled):
  pgcode = '57014'


def test_other_database_errors_are_not_hidden(app, client, monkeypatch):
  """A query that was cancelled isn't the database being down: a 500, reported, like before"""
  from backend.api import site_config as api
  def slow():
    raise exc.OperationalError("SELECT ...", {}, QueryCanceled())
  monkeypatch.setattr(api, 'featured_projects', slow)
  monkeypatch.setitem(app.config, 'PROPAGATE_EXCEPTIONS', False)
  answer = client.get('/api/v1/config')
  assert answer.status_code == 500


def test_health(client, monkeypatch):
  from backend.api import site_config as api
  assert client.get('/api/v1/health').get_json() == {"status": "ok"}
  class Down:
    def execute(self, *args):
      raise connection_refused()
  monkeypatch.setattr(api, 'db_session', Down())
  answer = client.get('/api/v1/health')
  assert answer.status_code == 503 and answer.headers['Retry-After'] == '30'
  assert answer.get_json()['reason'] == 'unavailable' and answer.get_json()['database'] == 'unavailable'


def test_worker_pauses_while_read_only(admin, monkeypatch):
  """No job starts, running jobs stop and are queued again, housekeeping waits; silent runs get their time after"""
  from backend.jobs import worker as worker_module, queue
  from backend.models import Job
  from backend.database import db_session
  monkeypatch.setattr(worker_module, 'READ_ONLY_EVERY', 0)
  queue.create('storage_usage', {}, label='test')
  db_session.commit()
  set_read_only(admin, True)
  worker = worker_module.Worker(poll_seconds=0, echo=False)
  assert worker.paused() and worker.job_stopping()
  worker.loop(once=True)
  assert Job.query.one().status == 'queued'
  assert not worker.fails_silent_runs()
  set_read_only(admin, False)
  assert not worker.paused()
  worker.stop_event.clear()
  worker.loop(once=True)
  db_session.expire_all()
  assert Job.query.one().status == 'done'
  # silent runs wait a while longer: runs couldn't report
  assert not worker.fails_silent_runs()
  worker.read_only_seen_at = time.monotonic() - 24 * 3600
  assert worker.fails_silent_runs()
