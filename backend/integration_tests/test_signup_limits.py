"""
Sign-up security and account limits (backend/sign_in/signup_limits.py): the password policy of local sign-up, new
accounts per day (beyond, they wait for an admin), sign-ups per address and day, blocked email domains.
"""
import pytest

from .conftest import login
from .test_oidc import idp, error_of  # noqa: F401 (a fixture)
from .test_social_sign_in import github  # noqa: F401 (a fixture)

PASSWORD = 'correct horse'


@pytest.fixture(autouse=True)
def counters(monkeypatch):
  """Counted in this process: the tests' Redis, if any, is shared with other runs"""
  from backend import limits, hybrid_cache, settings
  monkeypatch.setattr(hybrid_cache, 'redis_available', lambda: False)
  # one day for the whole test, whenever it runs
  monkeypatch.setattr(limits, '_today', lambda now=None: '2027-02-01')
  limits.reset()
  yield
  limits.reset()
  settings.invalidate_cache()


def configure(monkeypatch, **variables):
  from backend import settings
  for name, value in variables.items():
    monkeypatch.setenv(name, str(value))
  settings.invalidate_cache()


def signup(client, user_name, email=None, password=PASSWORD, address='203.0.113.1', **headers):
  return client.post('/api/v1/user/signup/', data={"user_name": user_name, "password": password, **({"email": email} if email else {})},
                     environ_base={"REMOTE_ADDR": address}, headers=headers)


def status(user_name):
  from backend.models import User
  return User.query.filter(User.user_name == user_name).one().status


def events(action):
  from backend.models import AuditEvent
  return AuditEvent.query.filter(AuditEvent.action == action).order_by(AuditEvent.id).all()


@pytest.mark.parametrize('password, accepted', [('', False), ('x', False), ('1234567', False), ('12345678', True), ('x' * 1025, False)])
def test_signup_checks_the_password_policy(client, password, accepted):
  answer = signup(client, 'alice', password=password)
  if accepted:
    assert answer.status_code == 200, answer.get_json()
    return
  assert answer.status_code == 400
  body = answer.get_json()
  from backend.models import User
  assert User.query.count() == 0
  if password:
    assert body["field"] == "password" and body["reason"] == "password_invalid" and body["error"]


def test_no_limits_by_default(client):
  for i in range(5):
    assert signup(client, f'user{i}', f'user{i}@example.com').get_json()["status"] == "active"


def test_new_accounts_per_day_wait_for_an_admin(make_client, logged_in, monkeypatch):
  monkeypatch.setenv('QABOARD_ADMINS', 'root')
  root = logged_in('root')
  configure(monkeypatch, QABOARD_SIGNUPS_PER_DAY=2)
  for name in ('alice', 'bob'):
    assert signup(make_client(), name, address=f'203.0.113.{len(name)}').get_json()["status"] == "active"
  # the third waits, and isn't lost: it signs in, sees it waits, and admins see its request
  carol = make_client()
  assert signup(carol, 'carol').get_json()["status"] == "pending"
  login(carol, 'carol', PASSWORD)
  assert carol.get('/api/v1/user/me/').get_json()["reason"] == "user_pending"
  held = events('auth.signup_held')
  assert [(e.target_label, e.meta["provider"], e.meta["limit"]) for e in held] == [("carol", "local", 2)]
  requests = root.get('/api/v1/admin/access-requests').get_json()["requests"]
  assert [r["user"]["user_name"] for r in requests] == ["carol"]
  # accounts admins create aren't counted, nor held
  created = root.post('/api/v1/admin/users', json={"user_name": "dave", "password": PASSWORD})
  assert created.status_code == 201 and created.get_json()["user"]["status"] == "active"
  # the next day
  from backend import limits
  limits.reset()
  assert signup(make_client(), 'erin').get_json()["status"] == "active"


def test_accounts_that_wait_anyway_arent_counted(make_client, monkeypatch):
  configure(monkeypatch, QABOARD_SIGNUPS_PER_DAY=1, QABOARD_ACCESS_POLICY='domains', QABOARD_ALLOWED_EMAIL_DOMAINS='example.com')
  # local sign-up doesn't verify emails: pending by the policy
  assert signup(make_client(), 'alice', 'alice@example.com').get_json()["status"] == "pending"
  assert signup(make_client(), 'bob', 'bob@example.com').get_json()["status"] == "pending"
  assert events('auth.signup_held') == []
  configure(monkeypatch, QABOARD_ACCESS_POLICY='open')
  assert signup(make_client(), 'carol').get_json()["status"] == "active"
  assert signup(make_client(), 'dave').get_json()["status"] == "pending"


def test_new_accounts_from_single_sign_on_are_counted(idp, make_client, monkeypatch):  # noqa: F811
  from backend.models import User, AuditEvent
  configure(monkeypatch, QABOARD_SIGNUPS_PER_DAY=1)
  assert signup(make_client(), 'bob').get_json()["status"] == "active"
  client = make_client()
  response = idp.sign_in(client)
  assert response.status_code == 302 and response.headers['Location'] == '/login?next=%2Fgroup%2Frepo%2Fcommits'
  alice = User.query.filter(User.user_name == 'alice').one()
  assert alice.status == 'pending' and alice.login_type == 'OIDC'
  assert client.get('/api/v1/user/me/').get_json()["pending"]["user_name"] == "alice"
  assert [e.meta["provider"] for e in events('auth.signup_held')] == ["sso"]
  assert AuditEvent.query.filter_by(action='user.create').one().meta["status"] == "pending"
  # signing in again isn't a new account
  configure(monkeypatch, QABOARD_SIGNUPS_PER_DAY=0)
  idp.sign_in(make_client())
  assert User.query.filter(User.user_name == 'alice').one().status == 'pending'


def test_sign_ups_that_confirm_their_email_count_when_they_do(make_client, monkeypatch):
  from backend.sign_in import email_verification
  configure(monkeypatch, QABOARD_SMTP_HOST='smtp.example.com', QABOARD_URL='https://qaboard.example.com', QABOARD_SIGNUPS_PER_DAY=1)
  sent = []
  monkeypatch.setattr(email_verification, 'deliver', lambda to, subject, html, text: sent.append(text))
  for name in ('alice', 'bob'):
    assert signup(make_client(), name, f'{name}@example.com').get_json()["status"] == "unverified"
  from .test_signup_verification import token_in
  tokens = [token_in({"text": text}) for text in sent]
  # bob confirms first
  assert make_client().post('/api/v1/user/verify-email', json={"token": tokens[1]}).get_json()["status"] == "active"
  assert make_client().post('/api/v1/user/verify-email', json={"token": tokens[0]}).get_json()["status"] == "pending"
  assert [e.target_label for e in events('auth.signup_held')] == ["alice"]


def test_sign_ups_per_address_and_day(make_client, monkeypatch):
  from backend.models import User
  configure(monkeypatch, QABOARD_SIGNUPS_PER_ADDRESS_PER_DAY=2)
  assert signup(make_client(), 'alice').status_code == 200
  # what doesn't create an account doesn't count
  assert signup(make_client(), 'alice').status_code == 409
  assert signup(make_client(), 'bob', password='short').status_code == 400
  assert signup(make_client(), 'bob').status_code == 200
  refused = signup(make_client(), 'carol')
  assert refused.status_code == 429
  body = refused.get_json()
  assert (body["reason"], body["limit"], body["per"]) == ("rate_limited", 2, "day")
  assert 0 < int(refused.headers['Retry-After']) <= 24 * 3600 and body["retry_after"] == int(refused.headers['Retry-After'])
  assert signup(make_client(), 'carol').status_code == 429
  assert User.query.filter(User.user_name == 'carol').count() == 0
  # audited once per address and day, not each retry
  assert [(e.target_label, e.meta["reason"], e.ip) for e in events('auth.signup_refused')] == [("carol", "rate_limited", "203.0.113.1")]
  # other addresses have their own count
  assert signup(make_client(), 'carol', address='198.51.100.7').status_code == 200
  # the next day
  from backend import limits
  limits.reset()
  assert signup(make_client(), 'dave').status_code == 200


def test_addresses_behind_trusted_proxies(make_client, monkeypatch):
  """Behind a proxy that adds X-Forwarded-For (QABOARD_TRUSTED_PROXY_HOPS), each client has its count, not the proxy"""
  from backend import audit
  configure(monkeypatch, QABOARD_SIGNUPS_PER_ADDRESS_PER_DAY=1)
  monkeypatch.setattr(audit, 'trusted_proxy_hops', 1)
  proxy = '10.0.0.2'
  assert signup(make_client(), 'alice', address=proxy, **{"X-Forwarded-For": "203.0.113.1"}).status_code == 200
  assert signup(make_client(), 'bob', address=proxy, **{"X-Forwarded-For": "203.0.113.2"}).status_code == 200
  # what clients add before the proxy's own entry doesn't help them
  assert signup(make_client(), 'carol', address=proxy, **{"X-Forwarded-For": "192.0.2.9, 203.0.113.2"}).status_code == 429


@pytest.mark.parametrize('email, blocked', [
  ('eve@spam.example', True),
  ('eve@SPAM.Example', True),
  ('eve@mx.spam.example', True),
  ('eve@notspam.example', False),
  ('eve@spam.example.org', False),
  ('eve@other.test', True),
  ('eve@example.com', False),
])
def test_blocked_email_domains(client, monkeypatch, email, blocked):
  from backend.models import User
  configure(monkeypatch, QABOARD_BLOCKED_EMAIL_DOMAINS='spam.example, @Other.Test')
  answer = signup(client, 'eve', email)
  if not blocked:
    assert answer.status_code == 200
    return
  assert answer.status_code == 400
  body = answer.get_json()
  assert body["reason"] == "email_blocked" and body["field"] == "email"
  # the same answer for every domain: it doesn't list them
  from backend.sign_in.signup_limits import BLOCKED_MESSAGE
  assert body["error"] == BLOCKED_MESSAGE and 'example' not in body["error"]
  assert User.query.count() == 0
  assert [(e.target_label, e.meta["reason"]) for e in events('auth.signup_refused')] == [("eve", "email_blocked")]


def test_blocked_email_domains_and_single_sign_on(idp, make_client, monkeypatch):  # noqa: F811
  from backend.models import User
  # existing accounts keep signing in
  idp.sign_in(make_client())
  configure(monkeypatch, QABOARD_BLOCKED_EMAIL_DOMAINS='example.com')
  client = make_client()
  idp.sign_in(client)
  assert client.get('/api/v1/user/me/').get_json()["user_name"] == "alice"
  # new ones aren't created
  idp.claims = {"sub": "subject-bob", "preferred_username": "bob", "email": "bob@sub.example.com"}
  assert error_of(idp.sign_in(make_client())) == 'not_allowed'
  assert User.query.filter(User.user_name == 'bob').count() == 0
  failure = events('auth.login_failed')[-1]
  assert failure.meta["reason"] == "not_allowed" and "auth.blocked_email_domains" in failure.meta["detail"]


def test_reserved_user_names(client, monkeypatch):
  from backend.models import User
  configure(monkeypatch, QABOARD_RESERVED_NAMES='acme')
  for name in ('admin', 'Support', 'ACME'):
    answer = signup(client, name)
    assert answer.status_code == 409 and 'reserved' in answer.get_json()["error"], name
  assert User.query.count() == 0
  assert signup(client, 'acme-dev').status_code == 200


def test_sign_ups_past_twice_the_limit_are_refused(make_client, monkeypatch):
  """The hard cap: as many held as let in, then no account at all until the next day"""
  from backend.models import User
  configure(monkeypatch, QABOARD_SIGNUPS_PER_DAY=1)
  assert signup(make_client(), 'alice', address='203.0.113.1').get_json()["status"] == "active"
  assert signup(make_client(), 'bob', address='203.0.113.2').get_json()["status"] == "pending"
  for address in ('203.0.113.3', '203.0.113.4'):
    refused = signup(make_client(), 'carol', address=address)
    assert refused.status_code == 429
    body = refused.get_json()
    assert (body["reason"], body["limit"], body["per"]) == ("rate_limited", 2, "day") and int(refused.headers['Retry-After']) > 0
  assert User.query.filter(User.user_name == 'carol').count() == 0
  # audited once a day, not for each
  assert [(e.target_label, e.meta["reason"]) for e in events('auth.signup_refused')] == [("carol", "cap")]
  from backend import limits
  limits.reset()
  assert signup(make_client(), 'carol').get_json()["status"] == "active"


def test_held_sign_ups_notify_the_admins_once_a_day(make_client, monkeypatch):
  from backend.audit import serialize
  from backend.notifications.events import names_of
  configure(monkeypatch, QABOARD_SIGNUPS_PER_DAY=2)
  for name in ('alice', 'bob', 'carol', 'dave'):
    signup(make_client(), name, address=f'203.0.113.{len(name)}')
  assert [status(n) for n in ('alice', 'bob', 'carol', 'dave')] == ['active', 'active', 'pending', 'pending']
  for name in ('carol', 'dave'):
    client = login(make_client(), name, PASSWORD)
  # dave says why: still quiet
  assert client.post('/api/v1/user/access-request', json={"message": "let me in"}).status_code == 200
  requests = events('access_request.create') + events('access_request.update')
  notified = [(e.target_label, 'access_request.to_admins' in names_of(serialize(e))) for e in requests]
  assert notified == [("carol", True), ("dave", False), ("dave", False)]
  first = events('access_request.create')[0]
  assert first.meta["held"] is True and "Admin → Users" in first.meta["note"]
  # accounts that wait because of the access policy notify, as before
  from backend import limits
  limits.reset()
  configure(monkeypatch, QABOARD_ACCESS_POLICY='approval')
  signup(make_client(), 'erin')
  login(make_client(), 'erin', PASSWORD)
  erin = [e for e in events('access_request.create') if e.target_label == 'erin']
  assert 'access_request.to_admins' in names_of(serialize(erin[0])) and "held" not in erin[0].meta


def test_public_sign_in_methods_are_limited_like_sign_ups(github, make_client, monkeypatch):  # noqa: F811
  """GitHub, Google...: anyone gets an account there, so first sign-ins count per address, and stop at the cap"""
  from backend.models import User
  from backend import limits
  configure(monkeypatch, QABOARD_SIGNUPS_PER_ADDRESS_PER_DAY=1)
  assert github.sign_in(make_client()).status_code == 302
  assert User.query.filter(User.user_name == 'octocat').one().status == 'active'
  # signing in again isn't a new account
  assert github.sign_in(make_client()).status_code == 302
  github.user = {**github.user, "id": 4343, "login": "mallory"}
  github.emails = [{"email": "mallory@example.com", "primary": True, "verified": True}]
  assert error_of(github.sign_in(make_client())) == 'rate_limited'
  assert User.query.filter(User.user_name == 'mallory').count() == 0
  # the cap
  configure(monkeypatch, QABOARD_SIGNUPS_PER_ADDRESS_PER_DAY=0, QABOARD_SIGNUPS_PER_DAY=1)
  limits.reset()
  assert signup(make_client(), 'alice').get_json()["status"] == "active"
  assert signup(make_client(), 'bob').get_json()["status"] == "pending"
  assert error_of(github.sign_in(make_client())) == 'rate_limited'
  assert User.query.filter(User.user_name == 'mallory').count() == 0


def test_admins_delete_pending_accounts_in_bulk(make_client, logged_in, monkeypatch):
  from backend.models import User, AccessRequest
  from backend import limits
  monkeypatch.setenv('QABOARD_ADMINS', 'root')
  root = logged_in('root')
  bob = logged_in('bob')
  configure(monkeypatch, QABOARD_SIGNUPS_PER_DAY=1)
  # over three days
  for day in (['alice', 'spam1'], ['carol', 'spam2'], ['dave', 'spam3']):
    for name in day:
      signup(make_client(), name)
    limits.reset()
  assert [status(n) for n in ('alice', 'spam1', 'carol', 'spam2')] == ['active', 'pending', 'active', 'pending']
  User.query.filter(User.user_name == 'dave').one().status = 'pending'
  from backend.database import db_session
  db_session.commit()
  login(make_client(), 'spam1', PASSWORD)
  assert AccessRequest.query.count() == 1
  # accounts that got in aren't deleted here, and only admins delete
  assert root.post('/api/v1/admin/users/delete-pending', json={"status": "active"}).status_code == 400
  assert bob.post('/api/v1/admin/users/delete-pending', json={"status": "pending"}).status_code == 403
  # the search narrows them, like Admin → Users'
  answer = root.post('/api/v1/admin/users/delete-pending', json={"status": "pending", "search": "spam"})
  assert answer.status_code == 200 and answer.get_json() == {"deleted": 3, "remaining": 0}
  assert sorted(u.user_name for u in User.query.all()) == ['alice', 'bob', 'carol', 'dave', 'root']
  assert AccessRequest.query.count() == 0
  event = events('user.delete_pending')[0]
  assert event.actor_label == 'root' and event.meta["count"] == 3 and sorted(event.meta["users"]) == ['spam1', 'spam2', 'spam3']
  # the names are free again
  limits.reset()
  assert signup(make_client(), 'spam1').status_code == 200
