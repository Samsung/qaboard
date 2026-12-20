"""
"Forgot your password?" for local accounts (backend/sign_in/password_reset.py): the same answer whatever the account,
links that work once and expire, sessions signed out, the password policy, limits, audit events.
"""
import datetime
from urllib.parse import urlparse, parse_qs

import pytest

from .conftest import login


@pytest.fixture(autouse=True)
def counters(monkeypatch):
  """Counted in this process: the tests' Redis, if any, is shared with other runs"""
  from backend import limits, hybrid_cache, settings
  monkeypatch.setattr(hybrid_cache, 'redis_available', lambda: False)
  monkeypatch.setattr(limits, '_today', lambda now=None: '2027-02-01')
  limits.reset()
  yield
  limits.reset()
  settings.invalidate_cache()


@pytest.fixture
def emails(monkeypatch):
  """Emails can be sent: an SMTP server and QABOARD_URL. => the emails sent, [{to, subject, text, html}]"""
  monkeypatch.setenv('QABOARD_SMTP_HOST', 'smtp.example.com')
  monkeypatch.setenv('QABOARD_URL', 'https://qaboard.example.com')
  from backend import settings
  settings.invalidate_cache()
  from backend.sign_in import password_reset
  sent = []
  monkeypatch.setattr(password_reset, 'deliver', lambda to, subject, html, text: sent.append({"to": to, "subject": subject, "text": text, "html": html}))
  return sent


def ask(client, login, address='203.0.113.1'):
  return client.post('/api/v1/user/auth/password-reset', json={"login": login}, environ_base={"REMOTE_ADDR": address})


def confirm(client, token, password='a new password'):
  return client.post('/api/v1/user/auth/password-reset/confirm', json={"token": token, "password": password})


def token_in(email: dict) -> str:
  url = next(word for word in email["text"].split() if word.startswith('https://') and 'token=' in word)
  assert urlparse(url)._replace(query='').geturl() == 'https://qaboard.example.com/reset-password'
  return parse_qs(urlparse(url).query)["token"][0]


def events(action_prefix='auth.password_reset'):
  from backend.models import AuditEvent
  return [e for e in AuditEvent.query.order_by(AuditEvent.id) if e.action.startswith(action_prefix)]


def test_offered_only_with_emails(client, monkeypatch):
  """The default needs an SMTP server and QABOARD_URL: else the sign-in page says to ask an admin"""
  answer = client.get('/api/v1/auth/providers').get_json()
  assert answer["password_reset"] == "admin" and answer["min_password_length"] == 8
  assert ask(client, 'alice').get_json()["reason"] == "password_reset_disabled"
  # turned on without emails: refused, rather than links that never arrive
  monkeypatch.setenv('QABOARD_PASSWORD_RESET', 'true')
  from backend import settings
  settings.invalidate_cache()
  assert client.get('/api/v1/auth/providers').get_json()["password_reset"] == "admin"
  answer = ask(client, 'alice')
  assert answer.status_code == 503 and answer.get_json()["reason"] == "password_reset_unavailable"
  monkeypatch.setenv('QABOARD_SMTP_HOST', 'smtp.example.com')
  settings.invalidate_cache()
  # links in emails never use the request's Host header
  assert ask(client, 'alice').status_code == 503
  monkeypatch.setenv('QABOARD_URL', 'https://qaboard.example.com')
  settings.invalidate_cache()
  assert client.get('/api/v1/auth/providers').get_json()["password_reset"] == "email"
  # admins turn it off
  monkeypatch.setenv('QABOARD_PASSWORD_RESET', 'false')
  settings.invalidate_cache()
  assert client.get('/api/v1/auth/providers').get_json()["password_reset"] == "admin"


def test_on_by_default_with_emails_and_local_sign_in(client, emails, monkeypatch):
  assert client.get('/api/v1/auth/providers').get_json()["password_reset"] == "email"
  # with a directory, passwords are the directory's
  monkeypatch.setenv('QABOARD_LOGIN_TYPE', 'LDAP')
  from backend import settings
  settings.invalidate_cache()
  assert settings.setting('auth.password_reset') is False


def test_same_answer_whatever_the_account(client, emails, make_user):
  from backend.database import db_session
  make_user('alice')
  make_user('bob', login_type='LDAP').password = None
  make_user('carol', status='disabled')
  make_user('dave').email = None
  make_user('erin', status='unverified')
  db_session.commit()
  answers = [ask(client, login) for login in ['alice', 'bob', 'carol', 'dave', 'erin', 'nobody', 'nobody@example.com', 'ALICE@Example.com']]
  assert {a.status_code for a in answers} == {200}
  assert len({a.get_data() for a in answers}) == 1
  assert "If an account matches" in answers[0].get_json()["message"]
  # by user name or email: alice twice. bob signs in with LDAP: told so, without a link
  assert [e["to"] for e in emails] == ['alice@example.com', 'bob@example.com', 'alice@example.com']
  assert 'reset-password?token=' in emails[0]["text"] and 'reset-password' not in emails[1]["text"]
  assert "LDAP" in emails[1]["text"] and "ignore this email" in emails[1]["text"]
  assert "1 hour" in emails[0]["text"] and "If you didn't ask, ignore this email" in emails[0]["text"]
  assert ask(client, '  ').get_json()["reason"] == "login_required"
  # who asked doesn't learn anything; the account's owner sees it in their activity
  assert [(e.target_label, e.meta["sent"], e.actor_kind) for e in events()] == [
    ('alice', 'link', 'anonymous'), ('bob', 'sign_in_method', 'anonymous'), ('alice', 'link', 'anonymous')]


def test_link_works_once_and_signs_out(client, emails, make_user, make_client):
  make_user('alice', password='old password')
  browsers = [login(make_client(), 'alice', 'old password') for _ in range(2)]
  ask(client, 'alice')
  ask(client, 'alice')
  first, second = token_in(emails[0]), token_in(emails[1])
  check = client.post('/api/v1/user/auth/password-reset/check', json={"token": first})
  assert check.status_code == 200 and check.get_json() == {"user_name": "alice"}

  # the password policy, and the link still works after a refusal
  answer = confirm(client, first, 'short')
  assert answer.status_code == 400 and answer.get_json()["reason"] == "password_invalid" and answer.get_json()["field"] == "password"
  answer = confirm(client, first)
  assert answer.status_code == 200 and answer.get_json() == {"user_name": "alice", "signed_out": 2}
  for browser in browsers:
    assert browser.get('/api/v1/user/me/').get_json()["is_authenticated"] is False
  # not signed in by the link
  assert client.get('/api/v1/user/me/').get_json()["is_authenticated"] is False
  assert client.post('/api/v1/user/auth/', data={"username": "alice", "password": "old password"}).status_code == 403
  login(make_client(), 'alice', 'a new password')

  # once: this link, and the others sent before
  for token in (first, second):
    answer = confirm(client, token, 'another password')
    assert answer.status_code == 400 and answer.get_json()["reason"] == "link_used"
    assert client.post('/api/v1/user/auth/password-reset/check', json={"token": token}).get_json()["reason"] == "link_used"
  login(make_client(), 'alice', 'a new password')

  assert [e.action for e in events()] == ['auth.password_reset_request', 'auth.password_reset_request', 'auth.password_reset_complete']
  done = events()[-1]
  assert done.actor_label == 'alice' and done.meta == {"sessions_revoked": 2}
  for event in events():
    assert first not in str(event.meta) and 'password' not in str(event.meta).replace('password_reset', '')


def test_other_password_changes_end_links(client, emails, make_user, make_client):
  make_user('alice', password='old password')
  ask(client, 'alice')
  browser = login(make_client(), 'alice', 'old password')
  assert browser.post('/api/v1/user/password', json={"current_password": "old password", "new_password": "changed it myself"}).status_code == 200
  assert confirm(client, token_in(emails[0])).get_json()["reason"] == "link_used"
  # and the email, if an admin changes it
  ask(client, 'alice')
  from backend.database import db_session
  from backend.models import User
  User.query.filter(User.user_name == 'alice').one().email = 'alice@other.example.com'
  db_session.commit()
  assert confirm(client, token_in(emails[1])).get_json()["reason"] == "link_used"


def test_bad_links(client, emails, make_user, monkeypatch):
  make_user('alice')
  make_user('mallory')
  ask(client, 'alice')
  token = token_in(emails[0])
  reason = lambda token: confirm(client, token).get_json()["reason"]
  assert reason(token[:-2] + ('xx' if not token.endswith('xx') else 'yy')) == "link_invalid"
  assert reason(None) == "link_invalid"
  assert reason('') == "link_invalid"
  # a link signed for the email-confirmation links doesn't reset passwords
  from backend.sign_in import email_verification
  from backend.models import User
  alice = User.query.filter(User.user_name == 'alice').one()
  assert reason(email_verification.make_token(alice)) == "link_invalid"
  # expired
  from backend.sign_in import password_reset
  monkeypatch.setattr(password_reset, 'LINK_MAX_AGE', datetime.timedelta(seconds=-1))
  assert reason(token) == "link_expired"
  monkeypatch.setattr(password_reset, 'LINK_MAX_AGE', datetime.timedelta(hours=1))
  # disabled since
  from backend.database import db_session
  User.query.filter(User.user_name == 'alice').one().status = 'disabled'
  db_session.commit()
  assert reason(token) == "user_disabled"
  assert events('auth.password_reset_complete') == []


def test_rate_limits(client, emails, make_user, monkeypatch):
  make_user('alice')
  from backend.sign_in import password_reset
  answers = [ask(client, 'alice', address=f'203.0.113.{i}') for i in range(5)]
  # the same answer once the account had its emails for the day
  assert len({(a.status_code, a.get_data()) for a in answers}) == 1
  assert len(emails) == password_reset.PER_ACCOUNT_PER_DAY == 3
  # refusals are audited once a day
  assert [e.meta["sent"] for e in events()] == ['link', 'link', 'link', 'rate_limited']

  # per address, whatever was asked
  monkeypatch.setattr(password_reset, 'PER_ADDRESS_PER_DAY', 2)
  assert ask(client, 'nobody', address='198.51.100.7').status_code == 200
  assert ask(client, 'someone', address='198.51.100.7').status_code == 200
  answer = ask(client, 'nobody', address='198.51.100.7')
  assert answer.status_code == 429 and answer.get_json()["reason"] == "rate_limited" and int(answer.headers['Retry-After']) > 0
  assert ask(client, 'nobody', address='198.51.100.8').status_code == 200


def test_service_accounts_and_unlinked_passwords(client, emails, make_user):
  make_user('ci', kind='service')
  # signs in with single sign-on only: unlinked their password
  make_user('alice', unlinked_sign_in=['local'])
  ask(client, 'ci')
  ask(client, 'alice')
  assert [e["to"] for e in emails] == ['alice@example.com']
  assert 'reset-password' not in emails[0]["text"]
