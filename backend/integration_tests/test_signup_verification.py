"""Local sign-ups confirm their email (backend/sign_in/email_verification.py), and answer a captcha (sign_in/captcha.py)"""
import datetime
from urllib.parse import urlparse, parse_qs

import pytest

from .conftest import login


def signup(client, user_name='alice', email='alice@example.com', password='pw-secret', **form):
  return client.post('/api/v1/user/signup/', data={"user_name": user_name, "password": password, **({"email": email} if email else {}), **form})


@pytest.fixture
def emails(monkeypatch):
  """Confirmation is on: an SMTP server and QABOARD_URL. => the emails sent, [{to, subject, text}]"""
  monkeypatch.setenv('QABOARD_SMTP_HOST', 'smtp.example.com')
  monkeypatch.setenv('QABOARD_URL', 'https://qaboard.example.com')
  from backend.sign_in import email_verification
  sent = []
  monkeypatch.setattr(email_verification, 'deliver', lambda to, subject, html, text: sent.append({"to": to, "subject": subject, "text": text}))
  return sent


@pytest.fixture
def counters(monkeypatch):
  """The limits' counters start from 0, whatever other tests counted"""
  import collections
  from backend import limits
  counts = collections.Counter()

  def count(counter, subject, *args, **kwargs):
    counts[counter, subject] += 1
    return counts[counter, subject]
  monkeypatch.setattr(limits, 'count', count)


def token_in(email: dict) -> str:
  url = next(word for word in email["text"].split() if word.startswith('https://'))
  assert urlparse(url)._replace(query='').geturl() == 'https://qaboard.example.com/verify-email'
  return parse_qs(urlparse(url).query)["token"][0]


def user(name='alice'):
  from backend.models import User
  return User.query.filter(User.user_name == name).one()


def test_off_without_emails(client, monkeypatch):
  """The default needs an SMTP server and QABOARD_URL. Turned on without them, sign-ups are refused rather than stuck."""
  assert client.get('/api/v1/auth/providers').get_json()["signup"] == {"verify_email": False, "captcha": None, "min_password_length": 8}
  assert signup(client).get_json()["status"] == "active"
  monkeypatch.setenv('QABOARD_SIGNUP_VERIFY_EMAIL', 'true')
  answer = signup(client, 'bob', 'bob@example.com')
  assert answer.status_code == 503 and answer.get_json()["reason"] == "signup_unavailable"
  monkeypatch.setenv('QABOARD_SMTP_HOST', 'smtp.example.com')
  # links in emails never use the request's Host header
  assert signup(client, 'bob', 'bob@example.com').status_code == 503


def test_confirm_then_sign_in(client, emails, monkeypatch, make_client):
  assert client.get('/api/v1/auth/providers').get_json()["signup"]["verify_email"] is True
  assert signup(client, email=None).get_json()["reason"] == "email_required"
  assert signup(client, email='not-an-email').get_json()["reason"] == "email_invalid"
  answer = signup(client)
  assert answer.status_code == 200 and answer.get_json()["status"] == "unverified"
  assert [e["to"] for e in emails] == ["alice@example.com"]
  assert user().verified_email is None

  # can't sign in yet: told why only with the right password
  answer = client.post('/api/v1/user/auth/', data={"username": "alice", "password": "wrong"})
  assert answer.get_json()["reason"] == "invalid_credentials"
  answer = client.post('/api/v1/user/auth/', data={"username": "alice", "password": "pw-secret"})
  assert answer.status_code == 403
  assert answer.get_json()["reason"] == "email_unverified" and answer.get_json()["email"] == "alice@example.com"
  assert client.get('/api/v1/user/me/').get_json().get("user_name") is None

  # the link again: only with the password, not right away
  resend = lambda password='pw-secret': client.post('/api/v1/user/verify-email/resend', json={"username": "alice", "password": password})
  assert resend('wrong').status_code == 403
  assert resend().status_code == 429
  from backend.database import db_session
  user().email_verification_sent_at -= datetime.timedelta(minutes=5)
  db_session.commit()
  assert resend().status_code == 200 and len(emails) == 2

  # opening the link, in another browser (the browser that signed up would be signed in: test_first_sitting.py):
  # the account gets what the access policy gives a verified email
  monkeypatch.setenv('QABOARD_ACCESS_POLICY', 'domains')
  monkeypatch.setenv('QABOARD_ALLOWED_EMAIL_DOMAINS', 'example.com')
  phone = make_client()
  answer = phone.post('/api/v1/user/verify-email', json={"token": token_in(emails[0])})
  assert answer.status_code == 200 and answer.get_json() == {"user_name": "alice", "status": "active", "signed_in": False}
  assert user().verified_email == "alice@example.com"
  # again: nothing changes
  assert phone.post('/api/v1/user/verify-email', json={"token": token_in(emails[1])}).status_code == 200
  assert resend().get_json()["reason"] == "already_verified"
  login(client, 'alice', 'pw-secret')
  assert client.get('/api/v1/user/me/').get_json()["user_name"] == "alice"
  from backend.models import AuditEvent
  assert [e.action for e in AuditEvent.query.order_by(AuditEvent.id) if e.action.startswith('auth.')] == [
    'auth.signup', 'auth.login_failed', 'auth.login_failed', 'auth.email_verify_resend', 'auth.email_verify', 'auth.login']


def test_the_link_comes_back_to_the_page_they_signed_up_to_see(client, emails):
  """e.g. `qa auth login`'s: the link is opened later, often in another tab. Only pages of ours."""
  signup(client, next='/device?code=WDJB-MJHT')
  assert parse_qs(urlparse(token_url(emails[0])).query)["next"] == ['/device?code=WDJB-MJHT']
  signup(client, 'bob', 'bob@example.com', next='https://evil.example/')
  assert "next" not in parse_qs(urlparse(token_url(emails[1])).query)
  from backend.database import db_session
  user().email_verification_sent_at -= datetime.timedelta(minutes=5)
  db_session.commit()
  assert client.post('/api/v1/user/verify-email/resend', json={"username": "alice", "password": "pw-secret", "next": "/device?code=BCDF-GHJK"}).status_code == 200
  assert parse_qs(urlparse(token_url(emails[2])).query)["next"] == ['/device?code=BCDF-GHJK']


def token_url(email: dict) -> str:
  return next(word for word in email["text"].split() if word.startswith('https://'))


def test_other_domains_wait_for_an_admin(client, emails, monkeypatch):
  monkeypatch.setenv('QABOARD_ACCESS_POLICY', 'domains')
  monkeypatch.setenv('QABOARD_ALLOWED_EMAIL_DOMAINS', 'example.com')
  signup(client, email='alice@other.com')
  assert client.post('/api/v1/user/verify-email', json={"token": token_in(emails[0])}).get_json()["status"] == "pending"


def test_confirmed_emails_count(client, emails, make_client, monkeypatch):
  """Like a directory's: for $QABOARD_ADMINS, while it's still the account's email"""
  monkeypatch.setenv('QABOARD_ADMINS', 'boss@example.com')
  signup(client, 'mallory', 'boss@example.com')
  client.post('/api/v1/user/verify-email', json={"token": token_in(emails[0])})
  boss = login(make_client(), 'mallory', 'pw-secret')
  assert boss.get('/api/v1/user/me/').get_json()["is_admin"] is True
  from backend.database import db_session
  user('mallory').email = 'other@example.com'
  db_session.commit()
  assert boss.get('/api/v1/user/me/').get_json()["is_admin"] is False


def test_bad_links(client, emails, monkeypatch):
  signup(client)
  token = token_in(emails[0])
  verify = lambda token: client.post('/api/v1/user/verify-email', json={"token": token}).get_json()["reason"]
  assert verify(token[:-2] + 'xx') == "link_invalid"
  assert verify(None) == "link_invalid"
  from backend.sign_in import email_verification
  monkeypatch.setattr(email_verification, 'LINK_MAX_AGE', datetime.timedelta(seconds=-1))
  assert verify(token) == "link_expired"
  monkeypatch.undo()
  monkeypatch.setenv('QABOARD_SMTP_HOST', 'smtp.example.com')
  monkeypatch.setenv('QABOARD_URL', 'https://qaboard.example.com')
  # for an email that changed since
  from backend.database import db_session
  user().email = 'alice@other.com'
  db_session.commit()
  assert verify(token) == "link_invalid"
  assert user().status == "unverified"


def test_unconfirmed_accounts_give_their_name_back(client, emails):
  signup(client)
  # taken while the link works
  assert signup(client, email='alice2@example.com').status_code == 409
  from backend.database import db_session
  user().email_verification_sent_at -= datetime.timedelta(days=3)
  db_session.commit()
  answer = signup(client, 'ALICE', 'alice@example.com', password='new-password')
  assert answer.status_code == 200
  from backend.models import User
  assert [u.user_name for u in User.query.all()] == ["ALICE"]
  # the old link doesn't confirm the new account
  assert client.post('/api/v1/user/verify-email', json={"token": token_in(emails[0])}).get_json()["reason"] == "link_invalid"


def shape(answer) -> tuple:
  """What an answer tells: all but the account's ids and the names that were typed"""
  body = answer.get_json()
  return answer.status_code, {k: v for k, v in body.items() if k not in ('id', 'public_id', 'user_name', 'email')}, sorted(body)


@pytest.mark.parametrize("confirmed", [True, False])
def test_nobody_learns_which_emails_have_an_account(client, make_client, emails, counters, confirmed):
  signup(client)
  if confirmed:
    client.post('/api/v1/user/verify-email', json={"token": token_in(emails[0])})
  emails.clear()

  def everything(name, email):
    """All that someone can try with an email"""
    browser = make_client()
    yield signup(browser, name, email)
    yield signup(make_client(), name, email)  # is the name taken?
    yield browser.post('/api/v1/user/auth/', data={"username": name, "password": 'pw-secret'})
    yield browser.post('/api/v1/user/signup/continue')
    credentials = {"username": name, "password": 'pw-secret'}
    yield browser.post('/api/v1/user/verify-email/resend', json=credentials)
    from backend.database import db_session
    user(name).email_verification_sent_at -= datetime.timedelta(minutes=5)
    db_session.commit()
    yield browser.post('/api/v1/user/verify-email/resend', json=credentials)
    yield browser.post('/api/v1/user/auth/password-reset', json={"login": name})

  new = [shape(answer) for answer in everything('bob', 'bob@example.com')]
  assert [status for status, _, _ in new] == [200, 409, 403, 200, 429, 200, 200]
  emails.clear()
  answers = list(everything('mallory', 'Alice@Example.com'))
  assert [shape(answer) for answer in answers] == new
  assert answers[0].get_json()["email"] == answers[2].get_json()["email"] == answers[5].get_json()["email"] == 'Alice@Example.com'

  # alice is told, with nothing of what was typed, and no link that confirms anything
  assert [email["to"] for email in emails] == ['alice@example.com'] * 2
  assert all('alice' in email["text"] and 'mallory' not in email["text"] and 'token=' not in email["text"] for email in emails)
  assert ("already have an account" in emails[0]["text"]) == confirmed
  assert user().email == 'alice@example.com' and user('mallory').email is None
  # not for each sign-up
  for i in range(5):
    assert signup(make_client(), f'mallory{i}', 'alice@example.com').status_code == 200
  assert len(emails) == 3


def test_a_taken_email_that_gets_free(client, emails, counters):
  """They signed up twice, and lost the first name: the second gets the email once the first is gone"""
  from backend.database import db_session
  signup(client)
  signup(client, 'alice2')
  db_session.delete(user())
  user('alice2').email_verification_sent_at -= datetime.timedelta(minutes=5)
  db_session.commit()
  assert client.post('/api/v1/user/verify-email/resend', json={"username": 'alice2', "password": 'pw-secret'}).status_code == 200
  assert client.post('/api/v1/user/verify-email', json={"token": token_in(emails[-1])}).status_code == 200
  assert (user('alice2').email, user('alice2').verified_email, user('alice2').data) == ('alice@example.com', 'alice@example.com', {})


def test_without_confirmed_emails_sign_up_says_the_email_is_taken(client):
  assert signup(client).status_code == 200
  assert signup(client, 'alice2').status_code == 409


def test_sign_ins_by_user_name_take_unconfirmed_names(client, emails):
  """An IdP that says who has a name wins over a sign-up that never confirmed it (LDAP, SAML, OIDC's match_users)"""
  signup(client)
  from backend.sign_in.email_verification import discard_unconfirmed
  from backend.database import db_session
  assert discard_unconfirmed(user()) is None
  db_session.commit()
  from backend.models import User
  assert User.query.count() == 0
  signup(client, 'bob', 'bob@example.com')
  client.post('/api/v1/user/verify-email', json={"token": token_in(emails[1])})
  assert discard_unconfirmed(user('bob')) is not None


def test_admins_see_and_activate_them(client, emails, logged_in, monkeypatch):
  monkeypatch.setenv('QABOARD_ADMINS', 'root')
  root = logged_in('root')
  signup(client)
  users = root.get('/api/v1/admin/users?status=unverified').get_json()["users"]
  assert [u["user_name"] for u in users] == ["alice"]
  overview = root.get('/api/v1/admin/overview').get_json()
  assert overview["counts"]["unverified"] == 1
  checks = {item["id"]: item for item in overview["checklist"]}
  assert checks["signup_verify_email"]["ok"] is True and checks["signup_captcha"]["ok"] is False
  # admins don't make accounts unverified
  assert root.post(f'/api/v1/admin/users/{users[0]["id"]}', json={"status": "unverified"}).status_code == 400
  assert root.post(f'/api/v1/admin/users/{users[0]["id"]}', json={"status": "active"}).status_code == 200
  login(client, 'alice', 'pw-secret')
  # their email stays unconfirmed
  assert user().verified_email is None


@pytest.fixture
def turnstile(monkeypatch):
  monkeypatch.setenv('QABOARD_CAPTCHA', 'turnstile')
  monkeypatch.setenv('QABOARD_CAPTCHA_SITE_KEY', '1x00000000000000000000AA')
  monkeypatch.setenv('QABOARD_CAPTCHA_SECRET_KEY', '1x0000000000000000000000000000000AA')
  import responses
  with responses.RequestsMock(assert_all_requests_are_fired=False) as mocked:
    yield mocked


VERIFY_URL = 'https://challenges.cloudflare.com/turnstile/v0/siteverify'


def test_captcha(client, turnstile):
  import responses
  captcha = client.get('/api/v1/auth/providers').get_json()["signup"]["captcha"]
  assert captcha == {"provider": "turnstile", "site_key": "1x00000000000000000000AA", "script": 'https://challenges.cloudflare.com/turnstile/v0/api.js'}
  assert signup(client).get_json()["reason"] == "captcha_required"
  turnstile.add(responses.POST, VERIFY_URL, json={"success": False, "error-codes": ["timeout-or-duplicate"]})
  answer = signup(client, captcha='answer')
  assert answer.status_code == 400 and answer.get_json()["reason"] == "captcha_failed"
  # before the name is checked: bots don't learn which are taken
  turnstile.replace(responses.POST, VERIFY_URL, json={"success": True})
  answer = signup(client, captcha='answer')
  assert answer.status_code == 200
  body = turnstile.calls[-1].request.body
  assert 'secret=1x0000000000000000000000000000000AA' in body and 'response=answer' in body
  from backend.models import User
  assert User.query.count() == 1


def test_captcha_provider_down(client, turnstile):
  import responses
  turnstile.add(responses.POST, VERIFY_URL, body=ConnectionError("down"))
  answer = signup(client, captcha='answer')
  assert answer.status_code == 503 and answer.get_json()["reason"] == "captcha_unavailable"


def test_captcha_without_keys_is_off(client, logged_in, monkeypatch):
  monkeypatch.setenv('QABOARD_CAPTCHA', 'hcaptcha')
  assert client.get('/api/v1/auth/providers').get_json()["signup"]["captcha"] is None
  assert signup(client).status_code == 200
  monkeypatch.setenv('QABOARD_ADMINS', 'root')
  checks = {item["id"]: item for item in logged_in('root').get('/api/v1/admin/overview').get_json()["checklist"]}
  assert checks["signup_captcha"]["title"] == "The captcha has no keys"


def signup_cookie(client):
  return client.get_cookie('session').value


def continue_with(make_client, cookie):
  """Another browser, with a copy of the cookie"""
  other = make_client()
  other.set_cookie('session', cookie)
  return other.post('/api/v1/user/signup/continue')


def test_the_sign_up_cookie_signs_in_once(client, emails, make_client):
  assert signup(client).status_code == 200
  copy = signup_cookie(client)
  assert make_client().post('/api/v1/user/verify-email', json={"token": token_in(emails[0])}).get_json()["signed_in"] is False
  assert client.post('/api/v1/user/signup/continue').get_json()["signed_in"] is True
  client.post('/api/v1/user/logout/')
  answer = continue_with(make_client, copy)
  assert answer.status_code == 404 and answer.get_json()["reason"] == "no_signup"
  # nor by opening the link again
  other = make_client()
  other.set_cookie('session', copy)
  assert other.post('/api/v1/user/verify-email', json={"token": token_in(emails[0])}).get_json()["signed_in"] is False


def test_the_sign_up_cookie_ends_with_the_password(client, emails, make_client):
  from backend.database import db_session
  from werkzeug.security import generate_password_hash
  assert signup(client).status_code == 200
  copy = signup_cookie(client)
  make_client().post('/api/v1/user/verify-email', json={"token": token_in(emails[0])})
  user().password = generate_password_hash('another-password')
  db_session.commit()
  assert continue_with(make_client, copy).status_code == 404


def test_other_websites_dont_sign_their_visitors_in(client):
  assert signup(client).status_code == 200
  form = {"username": "alice", "password": "pw-secret"}
  for origin in ('https://elsewhere.example', 'null'):
    answer = client.post('/api/v1/user/auth/', data=form, headers={"Origin": origin})
    assert answer.status_code == 403 and answer.get_json()["reason"] == "cross_site_write"
    answer = client.post('/api/v1/user/signup/', data={"user_name": "bob", "password": "pw-secret"}, headers={"Origin": origin})
    assert answer.status_code == 403 and answer.get_json()["reason"] == "cross_site_write"
  assert client.get('/api/v1/user/me/').get_json().get("user_name") is None
  # ours, and scripts
  assert client.post('/api/v1/user/auth/', data=form, headers={"Origin": "http://localhost"}).status_code == 200
  assert client.post('/api/v1/user/auth/', data=form).status_code == 200
