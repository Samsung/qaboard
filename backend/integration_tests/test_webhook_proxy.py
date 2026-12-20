"""
The webhook proxy (POST /api/v1/webhook/proxy, backend/api/integrations.py): it sends the requests of a project's
qaboard.yaml integrations for the web app. Checking a link is for who sees the project, sending a request for its
developers, and both are limited per person and minute.
"""
import socket
from unittest.mock import MagicMock

import pytest

from .test_access import team, PROJECT  # noqa: F401 (fixtures)

HOOK = "https://ci.example.com/hooks/build"


@pytest.fixture
def sent(team, monkeypatch):
  """The project's integrations call ci.example.com, which is on the internet; what the server sends"""
  from backend import hybrid_cache, limits, outbound
  from backend.database import db_session
  from backend.models import Project
  project = Project.query.filter(Project.id == PROJECT).one()
  project.data = {**project.data, "qatools_config": {"integrations": [{"text": "Build", "webhook": {"url": HOOK, "method": "POST"}}]}}
  db_session.commit()
  monkeypatch.setattr(outbound, "resolve", lambda host, port=None: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", port or 0))])
  session = MagicMock()
  session.send.return_value = MagicMock(status_code=200, content=b'{"queued": true}', headers={"Content-Type": "application/json"}, is_redirect=False)
  monkeypatch.setattr(outbound, "session", lambda checks: session)
  monkeypatch.setattr(hybrid_cache, "redis_available", lambda: False)
  limits.reset()
  yield session.send
  limits.reset()


def proxy(client, method="POST", project=PROJECT, **body):
  query = {"project": project} if project else {}
  return client.post('/api/v1/webhook/proxy/', json={"method": method, "url": HOOK, **body}, query_string=query)


def test_webhooks_are_sent_for_the_projects_developers(team, sent):
  # a developer, an owner
  assert proxy(team['bob'], json={"commit": "abc"}).status_code == 200
  assert proxy(team['alice']).status_code == 200
  # a viewer: no
  response = proxy(team['carol'])
  assert response.status_code == 403, response.get_json()
  assert response.get_json()["reason"] == 'missing_role'
  # who can't see the project: no
  assert proxy(team['dave']).status_code in (403, 404)
  assert proxy(team['dave'], method="HEAD").status_code in (403, 404)
  # the project decides which hosts: it is needed
  response = proxy(team['bob'], project=None)
  assert response.status_code == 400 and response.get_json()["reason"] == 'project_required'
  assert sent.call_count == 2


def test_viewers_check_links(team, sent):
  assert proxy(team['carol'], method="HEAD").status_code == 200
  assert proxy(team['carol'], method="GET").status_code == 200
  # not with a body
  assert proxy(team['carol'], method="GET", json={"a": 1}).status_code == 403
  assert [request.method for request in (c.args[0] for c in sent.call_args_list)] == ["HEAD", "GET"]


def test_signed_in_viewers_of_public_projects_dont_send_webhooks(team, sent, monkeypatch):
  from backend import settings
  monkeypatch.setenv('QABOARD_SIGNED_IN_ROLE', 'viewer')
  settings.invalidate_cache()
  assert team['alice'].post('/api/v1/project/access/visibility', json={"project": PROJECT, "visibility": "public"}).status_code == 200
  assert proxy(team['dave'], method="HEAD").status_code == 200
  assert proxy(team['dave']).status_code == 403
  assert sent.call_count == 1


def test_webhooks_are_limited_per_person_and_minute(team, sent, monkeypatch):
  from backend import limits
  from backend.api import integrations
  monkeypatch.setattr(limits, '_minute', lambda now=None: '2027-02-01T12:00')
  for _ in range(integrations.WEBHOOKS_SENT_PER_MINUTE):
    assert proxy(team['bob']).status_code == 200
  response = proxy(team['bob'])
  assert response.status_code == 429 and response.get_json()["reason"] == 'rate_limited' and response.headers["Retry-After"]
  assert "webhooks per minute" in response.get_json()["error"]
  # someone else isn't, nor checking links
  assert proxy(team['alice']).status_code == 200
  assert proxy(team['bob'], method="HEAD").status_code == 200
  assert sent.call_count == integrations.WEBHOOKS_SENT_PER_MINUTE + 2
