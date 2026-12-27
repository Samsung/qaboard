"""`qa auth login`: the OAuth device flow (RFC 8628)"""
import datetime
from backend import clock

from .conftest import bearer


def start(client, **body):
  response = client.post('/api/v1/auth/device/code', json={"client_name": "qa CLI on host-12", "hostname": "host-12", **body})
  assert response.status_code == 200
  return response.get_json()


def poll(client, device_code):
  return client.post('/api/v1/auth/device/token', json={"device_code": device_code})


def allow_polling_now(device_code):
  # tests don't wait for the polling interval
  from backend.database import db_session
  from backend.models import DeviceAuthorization
  from backend.tokens import hash_token
  DeviceAuthorization.query.filter_by(device_code_hash=hash_token(device_code)).update({"last_polled_at": None})
  db_session.commit()


def test_device_flow(logged_in, make_client):
  cli = make_client()
  code = start(cli)
  assert len(code["user_code"]) == 9 and code["user_code"][4] == "-"
  assert code["verification_uri"] == "http://localhost/device"
  assert code["verification_uri_complete"].endswith(f"?code={code['user_code']}")
  assert code["interval"] == 5 and code["expires_in"] == 900

  response = poll(cli, code["device_code"])
  assert response.status_code == 400 and response.get_json()["error"] == "authorization_pending"
  # polling faster than the interval
  assert poll(cli, code["device_code"]).get_json()["error"] == "slow_down"

  browser = logged_in('alice')
  # users can type the code without the dash, in lower case
  details = browser.get(f'/api/v1/auth/device?code={code["user_code"].replace("-", "").lower()}').get_json()
  assert details["client_name"] == "qa CLI on host-12" and details["status"] == "pending"
  assert details["scopes"] == ["read", "ingest", "act"]
  assert browser.post('/api/v1/auth/device', json={"code": code["user_code"], "approve": True}).get_json() == {"status": "approved"}

  allow_polling_now(code["device_code"])
  response = poll(cli, code["device_code"])
  assert response.status_code == 200, response.get_json()
  answer = response.get_json()
  assert answer["token_type"] == "Bearer" and answer["user_name"] == "alice" and answer["access_token"].startswith("qab_pat_")
  assert answer["idle_expiry_days"] == 180 and answer["expires_at"] is None

  me = make_client().get('/api/v1/user/me/', headers=bearer(answer["access_token"])).get_json()
  assert me["user_name"] == "alice" and me["token"]["kind"] == "cli" and me["token"]["id"] == answer["token_id"]
  assert me["token"]["name"] == "qa CLI on host-12"

  # the code can't be used again
  allow_polling_now(code["device_code"])
  assert poll(cli, code["device_code"]).get_json()["error"] == "expired_token"
  # the approval is in the user's audit, by the user
  actions = [e["action"] for e in browser.get('/api/v1/user/audit').get_json()["events"]]
  assert "device.approve" in actions and "token.create" in actions


def test_denied(logged_in, make_client):
  cli = make_client()
  code = start(cli)
  browser = logged_in('alice')
  assert browser.post('/api/v1/auth/device', json={"code": code["user_code"], "approve": False}).get_json() == {"status": "denied"}
  allow_polling_now(code["device_code"])
  assert poll(cli, code["device_code"]).get_json()["error"] == "access_denied"
  # decided already
  assert browser.post('/api/v1/auth/device', json={"code": code["user_code"], "approve": True}).status_code == 409


def test_expired_codes(logged_in, make_client):
  from backend.database import db_session
  from backend.models import DeviceAuthorization
  cli = make_client()
  code = start(cli)
  DeviceAuthorization.query.update({"expires_at": clock.utcnow() - datetime.timedelta(seconds=1)})
  db_session.commit()
  browser = logged_in('alice')
  assert browser.get(f'/api/v1/auth/device?code={code["user_code"]}').get_json()["status"] == "expired"
  assert browser.post('/api/v1/auth/device', json={"code": code["user_code"], "approve": True}).status_code == 409
  assert poll(cli, code["device_code"]).get_json()["error"] == "expired_token"


def test_approving_needs_a_browser_session(logged_in, make_client):
  from .conftest import new_token
  code = start(make_client())
  secret = new_token(logged_in('alice'))["token"]
  response = make_client().post('/api/v1/auth/device', json={"code": code["user_code"], "approve": True}, headers=bearer(secret))
  assert response.status_code == 403 and response.get_json()["reason"] == "session_required"
  assert make_client().post('/api/v1/auth/device', json={"code": code["user_code"], "approve": True}).status_code == 401
  assert logged_in('bob').get('/api/v1/auth/device?code=BBBB-BBBB').status_code == 404


def test_unknown_device_codes(client):
  assert poll(client, "nope").get_json()["error"] == "invalid_grant"
  assert client.post('/api/v1/auth/device/token', json={}).get_json()["error"] == "invalid_request"


def test_the_device_flow_works_when_sign_in_is_required(logged_in, make_client, monkeypatch):
  monkeypatch.setenv('QABOARD_LOGIN_REQUIRED', 'true')
  cli = make_client()
  code = start(cli)
  assert poll(cli, code["device_code"]).get_json()["error"] == "authorization_pending"


def test_used_codes_show_as_approved(logged_in, make_client):
  """For people, that the CLI received its token is a detail"""
  cli = make_client()
  code = start(cli)
  browser = logged_in('alice')
  browser.post('/api/v1/auth/device', json={"code": code["user_code"], "approve": True})
  allow_polling_now(code["device_code"])
  assert poll(cli, code["device_code"]).status_code == 200
  assert browser.get(f'/api/v1/auth/device?code={code["user_code"]}').get_json()["status"] == "approved"


def test_approvals_wait_for_each_other(logged_in, make_client):
  """Approving locks the code: an approval racing another can't turn a code the CLI already used back to approved"""
  import threading
  from sqlalchemy import text
  from backend.database import engine
  from backend.tokens import hash_token
  cli = make_client()
  code = start(cli)
  browser = logged_in('alice')
  answers = []
  with engine.connect() as other:
    # another approval, then the CLI's poll, hold the row
    other.execute(text("SELECT id FROM device_authorizations WHERE device_code_hash = :hash FOR UPDATE"), {"hash": hash_token(code["device_code"])})
    approval = threading.Thread(target=lambda: answers.append(browser.post('/api/v1/auth/device', json={"code": code["user_code"], "approve": True})))
    approval.start()
    approval.join(1)
    assert approval.is_alive()
    other.execute(text("UPDATE device_authorizations SET status = 'consumed' WHERE device_code_hash = :hash"), {"hash": hash_token(code["device_code"])})
    other.commit()
  approval.join(10)
  assert answers[0].status_code == 409 and answers[0].get_json()["status"] == "consumed"


def test_no_token_if_the_approver_was_disabled_before_the_poll(logged_in, make_client):
  from backend.database import db_session
  from backend.models import User, Token
  cli = make_client()
  code = start(cli)
  logged_in('alice').post('/api/v1/auth/device', json={"code": code["user_code"], "approve": True})
  User.query.filter(User.user_name == 'alice').update({"status": "disabled"})
  db_session.commit()
  allow_polling_now(code["device_code"])
  assert poll(cli, code["device_code"]).get_json()["error"] == "access_denied"
  assert Token.query.count() == 0


def test_the_device_link_uses_qaboard_url(make_client, monkeypatch):
  monkeypatch.setenv('QABOARD_URL', 'https://qa.example.com/')
  assert start(make_client())["verification_uri"] == "https://qa.example.com/device"


def test_admins_ask_for_the_admin_scope(logged_in, make_client):
  """`qa auth login --scope admin`: for scripts and agents that set up the server, short-lived"""
  cli = make_client()
  code = start(cli, scopes=["admin", "read", "ingest", "act"])
  browser = logged_in('root', is_admin=True)
  details = browser.get(f'/api/v1/auth/device?code={code["user_code"]}').get_json()
  # in the registry's order
  assert details["scopes"] == ["read", "ingest", "act", "admin"]
  assert browser.post('/api/v1/auth/device', json={"code": code["user_code"], "approve": True}).get_json() == {"status": "approved"}
  allow_polling_now(code["device_code"])
  answer = poll(cli, code["device_code"]).get_json()
  assert answer["scopes"] == ["read", "ingest", "act", "admin"]
  expires_at = datetime.datetime.fromisoformat(answer["expires_at"].replace('Z', '+00:00')).replace(tzinfo=None)
  assert datetime.timedelta(hours=23) < expires_at - clock.utcnow() <= datetime.timedelta(hours=24)
  response = make_client().get('/api/v1/admin/settings', headers=bearer(answer["access_token"]))
  assert response.status_code == 200, response.get_json()


def test_only_admins_approve_the_admin_scope(logged_in, make_client):
  cli = make_client()
  code = start(cli, scopes=["read", "admin"])
  browser = logged_in('alice')
  response = browser.post('/api/v1/auth/device', json={"code": code["user_code"], "approve": True})
  assert response.status_code == 403 and response.get_json()["reason"] == "not_admin"
  # still pending: they can deny it
  assert browser.post('/api/v1/auth/device', json={"code": code["user_code"], "approve": False}).get_json() == {"status": "denied"}


def test_no_admin_token_if_the_approver_is_not_an_admin_anymore(logged_in, make_client):
  from backend.database import db_session
  from backend.models import User, Token
  cli = make_client()
  code = start(cli, scopes=["admin"])
  logged_in('root', is_admin=True).post('/api/v1/auth/device', json={"code": code["user_code"], "approve": True})
  User.query.filter(User.user_name == 'root').update({"is_admin": False})
  db_session.commit()
  allow_polling_now(code["device_code"])
  assert poll(cli, code["device_code"]).get_json()["error"] == "access_denied"
  assert Token.query.count() == 0


def test_unknown_scopes(make_client):
  response = make_client().post('/api/v1/auth/device/code', json={"scopes": ["read", "everything"]})
  assert response.status_code == 400 and response.get_json()["error"] == "invalid_scope"
  assert make_client().post('/api/v1/auth/device/code', json={"scopes": []}).get_json()["error"] == "invalid_scope"
  # OAuth's space-separated form
  assert make_client().post('/api/v1/auth/device/code', json={"scopes": "read act"}).status_code == 200
