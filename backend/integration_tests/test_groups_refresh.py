"""
People just added to a directory group don't have to sign out and in again: when they're refused, or when they ask,
we read their groups again, at most every few minutes (backend/access/refresh.py).
"""
import datetime

import pytest

from .test_access import ingest, PROJECT
from .test_groups_sync import directory, new_group  # noqa: F401 (fixture)


@pytest.fixture
def setup(client, logged_in, monkeypatch, directory):  # noqa: F811
  """group/secret is private, the "camera" group (LDAP's camera-algo) can see it. alice is an LDAP account, not in it."""
  monkeypatch.setenv('QABOARD_ADMINS', 'root')
  assert ingest(client).status_code == 200
  root, alice = logged_in('root'), logged_in('alice')
  from backend.database import db_session
  from backend.models import User
  user = User.query.filter_by(user_name='alice').one()
  user.login_type = 'LDAP'
  db_session.commit()
  directory['alice'] = ['isp']
  camera = new_group(root, 'camera', claim='memberOf', values=['camera-algo'])
  response = root.post('/api/v1/project/access/grants', json={"project": PROJECT, "subject": {"type": "group", "id": camera["id"]}, "role": "viewer"})
  assert response.status_code == 201, response.get_json()
  assert root.post('/api/v1/project/access/visibility', json={"project": PROJECT, "visibility": "private"}).status_code == 200
  return {"root": root, "alice": alice, "camera": camera, "directory": directory}


def later(user_name='alice', minutes=10):
  """As if the last refresh was `minutes` ago"""
  from backend.database import db_session
  from backend.models import User
  db_session.remove()
  user = User.query.filter_by(user_name=user_name).one()
  user.groups_refresh_attempted_at = user.groups_refresh_attempted_at - datetime.timedelta(minutes=minutes)
  db_session.commit()


def refresh_events():
  from backend.database import db_session
  from backend.models import AuditEvent
  db_session.remove()
  return [e.meta for e in AuditEvent.query.filter_by(action='groups.refresh').order_by(AuditEvent.id).all()]


def test_refused_users_get_their_groups_read_again(setup):
  alice, directory = setup["alice"], setup["directory"]
  url = f'/api/v1/commits?project={PROJECT}'
  # refused: we read the directory, nothing changed, the refusal says what we found
  response = alice.get(url)
  assert response.status_code == 403
  body = response.get_json()
  assert body["groups"]["refreshed"] is True and body["groups"]["sources"] == ["LDAP"] and body["groups"]["groups"] == []
  assert "We read your groups from LDAP again just now: you're in no QA-Board group." in body["error"]
  # an admin adds her to the directory group: within minutes, we don't ask LDAP again
  directory['alice'].append('camera-algo')
  response = alice.get(url)
  assert response.status_code == 403
  assert response.get_json()["groups"]["throttled"] is True
  assert "minute ago" in response.get_json()["error"]
  # later: we read it, she's in, the same request again
  later()
  response = alice.get(url)
  assert response.status_code == 307 and response.headers["Location"].endswith(url)
  assert alice.get(url).status_code == 200
  assert refresh_events() == [{"trigger": "refused", "sources": ["LDAP"], "added": ["camera"]}]


def test_users_can_ask(setup):
  alice, directory = setup["alice"], setup["directory"]
  assert alice.get('/api/v1/user/groups').get_json()["groups"] == []
  directory['alice'].append('camera-algo')
  response = alice.post('/api/v1/user/groups/refresh')
  assert response.status_code == 200, response.get_json()
  body = response.get_json()
  assert body["groups"] == [{"id": setup["camera"]["id"], "public_id": setup["camera"]["public_id"], "name": "camera", "source": "rule"}]
  assert body["refresh"]["added"] == ["camera"] and body["sources"] == ["LDAP"] and body["refreshed_at"]
  assert alice.get(f'/api/v1/commits?project={PROJECT}').status_code == 200
  # not in a loop
  assert alice.post('/api/v1/user/groups/refresh').status_code == 429
  assert [e["trigger"] for e in refresh_events()] == ["asked"]


def test_ldap_outages_refuse_as_before(setup, monkeypatch):
  from backend.api import auth
  def down(user_names, timeout=None):
    raise RuntimeError("LDAP is down")
    yield
  monkeypatch.setattr(auth, 'ldap_lookups', down)
  response = setup["alice"].get(f'/api/v1/commits?project={PROJECT}')
  assert response.status_code == 403
  assert "LDAP didn't answer" in response.get_json()["error"]


def test_a_single_lookup_doesnt_end_groups(setup):
  """Only the daily sync, which knows how many accounts LDAP finds, ends the groups of accounts it doesn't know"""
  alice, directory = setup["alice"], setup["directory"]
  directory['alice'].append('camera-algo')
  assert alice.post('/api/v1/user/groups/refresh').status_code == 200
  del directory['alice']
  later(minutes=1)
  response = alice.post('/api/v1/user/groups/refresh')
  assert response.get_json()["refresh"]["errors"] == ["LDAP doesn't know your account"]
  assert [g["name"] for g in response.get_json()["groups"]] == ["camera"]


def test_local_accounts_have_nothing_to_refresh(client, logged_in, monkeypatch):
  monkeypatch.setenv('QABOARD_ADMINS', 'root')
  assert ingest(client).status_code == 200
  root, bob = logged_in('root'), logged_in('bob')
  assert root.post('/api/v1/project/access/visibility', json={"project": PROJECT, "visibility": "private"}).status_code == 200
  response = bob.get(f'/api/v1/commits?project={PROJECT}')
  assert response.status_code == 403 and "groups" not in response.get_json()
  assert bob.post('/api/v1/user/groups/refresh').status_code == 400
  assert bob.get('/api/v1/user/groups').get_json()["sources"] == []
