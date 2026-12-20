"""
A new user's first sitting on a server open to sign-up: anyone can create an account (auth.access_policy: open), that
confirms its email and answers a captcha, behind a reverse proxy, with limits on sign-ups; people create projects
only in their own namespace, results need a token, projects are private.

`qa auth login` opens /device?code=...: the user signs up there, opens the email's link (in the same browser, or on
their phone), approves, and `qa` sends results to <user>/<project>. The same with GitHub and Google.
"""
import json
from urllib.parse import urlparse, parse_qs, urlencode

import pytest
import responses

from .conftest import bearer
from .test_access import ingest
from .test_device_flow import start, poll, allow_polling_now
from .test_signup_verification import emails, token_url  # noqa: F401 (a fixture)
from .test_social_sign_in import FakeGitHub
from .test_oidc import FakeIdP, ISSUER, CLIENT_ID, SECRET


TURNSTILE = 'https://challenges.cloudflare.com/turnstile/v0/siteverify'
# the address of the user, as the reverse proxy adds it
USER_IP = {"X-Forwarded-For": "203.0.113.7"}


@pytest.fixture
def server(monkeypatch, emails):  # noqa: F811 (a fixture)
  for name, value in {
    'QABOARD_ACCESS_POLICY': 'open', 'QABOARD_SIGNUP_VERIFY_EMAIL': 'true',
    'QABOARD_CAPTCHA': 'turnstile', 'QABOARD_CAPTCHA_SITE_KEY': 'site-key', 'QABOARD_CAPTCHA_SECRET_KEY': 'secret-key',
    'QABOARD_SIGNUPS_PER_DAY': '20', 'QABOARD_SIGNUPS_PER_ADDRESS_PER_DAY': '3',
    'QABOARD_PROJECTS_CREATE': 'namespace-members', 'QABOARD_NAMESPACES_CREATE': 'admins',
    'QABOARD_INGEST_AUTH': 'token', 'QABOARD_DEFAULT_VISIBILITY': 'private',
  }.items():
    monkeypatch.setenv(name, value)
  monkeypatch.setattr('backend.audit.trusted_proxy_hops', 1)
  # sign-ups are counted in this process, from zero (the tests' Redis, if any, is shared with other runs)
  from backend import settings, limits, hybrid_cache
  monkeypatch.setattr(hybrid_cache, 'redis_available', lambda: False)
  limits.reset()
  settings.invalidate_cache()
  with responses.RequestsMock(assert_all_requests_are_fired=False) as mocked:
    def siteverify(request):
      body = parse_qs(request.body)
      solved = body.get('response') == ['solved'] and body.get('secret') == ['secret-key']
      return (200, {}, json.dumps({"success": True} if solved else {"success": False, "error-codes": ["invalid-input-response"]}))
    mocked.add_callback(responses.POST, TURNSTILE, callback=siteverify)
    yield mocked
  limits.reset()
  settings.invalidate_cache()


def sign_up(browser, user_name='alice', email='alice@example.com', captcha='solved', headers=USER_IP, **form):
  return browser.post('/api/v1/user/signup/', headers=headers, data={
    "user_name": user_name, "email": email, "password": "a long password", "captcha": captcha, **form})


def the_link(email: dict):
  """The link we emailed: (token, the page it comes back to)"""
  query = parse_qs(urlparse(token_url(email)).query)
  return query["token"][0], query.get("next", [None])[0]


def approve(browser, cli, code):
  assert browser.get(f'/api/v1/auth/device?code={code["user_code"]}').get_json()["status"] == "pending"
  assert browser.post('/api/v1/auth/device', json={"code": code["user_code"], "approve": True}).get_json() == {"status": "approved"}
  allow_polling_now(code["device_code"])
  answer = poll(cli, code["device_code"])
  assert answer.status_code == 200, answer.get_json()
  return answer.get_json()


def upload(cli, token, project):
  """What `qa upload --project <project>` sends"""
  return ingest(cli, project=project, headers=bearer(token))


def test_cli_first_with_the_link_opened_on_a_phone(server, emails, make_client):  # noqa: F811
  cli, browser, phone = make_client(), make_client(), make_client()
  code = start(cli)
  device_page = f'/device?code={code["user_code"]}'
  # not signed in: the web app sends them to /login?next=<the device page>
  assert browser.get(f'/api/v1/auth/device?code={code["user_code"]}').status_code == 401
  providers = browser.get(f'/api/v1/auth/providers?{urlencode({"next": device_page})}').get_json()
  assert providers["local_signup"] and providers["signup"]["verify_email"]
  assert providers["signup"]["captcha"]["provider"] == "turnstile"

  # the captcha first
  answer = sign_up(browser, captcha=None, next=device_page)
  assert answer.status_code == 400 and answer.get_json()["reason"] == "captcha_required"
  answer = sign_up(browser, captcha='wrong', next=device_page)
  assert answer.status_code == 400 and answer.get_json() == {"error": "The captcha wasn't solved, or it expired: try it again.", "reason": "captcha_failed"}
  answer = sign_up(browser, next=device_page)
  assert answer.status_code == 200 and answer.get_json()["status"] == "unverified"
  # the browser waits for the email to be confirmed
  assert browser.post('/api/v1/user/signup/continue').get_json() == {"status": "unverified", "signed_in": False}

  # the email's link, on a phone: it confirms the email, it doesn't sign the phone in
  token, next_page = the_link(emails[0])
  assert next_page == device_page
  assert phone.post('/api/v1/user/verify-email', json={"token": token}).get_json() == {"user_name": "alice", "status": "active", "signed_in": False}
  assert phone.get('/api/v1/user/me/').get_json()["is_authenticated"] is False
  # the browser that signed up continues, signed in
  answer = browser.post('/api/v1/user/signup/continue').get_json()
  assert answer["signed_in"] is True and answer["user_name"] == "alice" and answer["status"] == "active"
  assert browser.get('/api/v1/user/me/').get_json()["user_name"] == "alice"
  # once
  assert browser.post('/api/v1/user/signup/continue').status_code == 404

  approved = approve(browser, cli, code)
  assert approved["user_name"] == "alice"
  # `qa upload --project alice/first`: created in their namespace, private
  assert upload(cli, approved["access_token"], 'alice/first').status_code == 200
  assert browser.get('/api/v1/project?project=alice/first').status_code == 200
  assert make_client().get('/api/v1/project?project=alice/first').status_code in (401, 403, 404)
  # not in a namespace of their own
  refused = upload(cli, approved["access_token"], 'acme/first')
  assert refused.status_code == 403, refused.get_json()


def test_the_link_in_the_browser_that_signed_up_signs_in(server, emails, make_client):  # noqa: F811
  """e.g. after closing the tab: the link goes back to the device page, signed in"""
  cli, browser = make_client(), make_client()
  code = start(cli)
  sign_up(browser, next=f'/device?code={code["user_code"]}')
  token, next_page = the_link(emails[0])
  answer = browser.post('/api/v1/user/verify-email', json={"token": token}).get_json()
  assert answer == {"user_name": "alice", "status": "active", "signed_in": True}
  # twice (pages can send it twice): still signed in
  assert browser.post('/api/v1/user/verify-email', json={"token": token}).get_json()["signed_in"] is True
  assert next_page == f'/device?code={code["user_code"]}'
  approved = approve(browser, cli, code)
  assert upload(cli, approved["access_token"], 'alice/first').status_code == 200
  from backend.models import AuditEvent
  assert [e.action for e in AuditEvent.query.order_by(AuditEvent.id) if e.action.startswith('auth.')] == ['auth.signup', 'auth.email_verify', 'auth.login']


def test_other_browsers_cant_continue_a_sign_up(server, emails, make_client):  # noqa: F811
  browser, other = make_client(), make_client()
  sign_up(browser)
  assert other.post('/api/v1/user/signup/continue').get_json()["reason"] == "no_signup"
  token, _ = the_link(emails[0])
  other.post('/api/v1/user/verify-email', json={"token": token})
  assert other.post('/api/v1/user/signup/continue').status_code == 404
  assert other.get('/api/v1/user/me/').get_json()["is_authenticated"] is False


def test_accounts_over_the_days_limit_wait_for_an_admin(server, emails, make_client, monkeypatch):  # noqa: F811
  """auth.signups_per_day: the account confirmed its email, is signed in, but can't approve `qa` yet"""
  monkeypatch.setenv('QABOARD_SIGNUPS_PER_DAY', '1')
  from backend import settings
  settings.invalidate_cache()
  first, second = make_client(), make_client()
  sign_up(first)
  sign_up(second, 'bob', 'bob@example.com')
  for browser, email in ((first, emails[0]), (second, emails[1])):
    browser.post('/api/v1/user/verify-email', json={"token": the_link(email)[0]})
  assert first.get('/api/v1/user/me/').get_json()["user_name"] == "alice"
  me = second.get('/api/v1/user/me/').get_json()
  assert me["is_authenticated"] is False and me["reason"] == "user_pending" and me["pending"]["user_name"] == "bob"
  code = start(make_client())
  assert second.post('/api/v1/auth/device', json={"code": code["user_code"], "approve": True}).status_code == 401


def test_sign_up_limits_per_address(server, make_client):
  """Behind the reverse proxy (QABOARD_TRUSTED_PROXY_HOPS=1): per user address, not the proxy's"""
  for n in range(3):
    assert sign_up(make_client(), f'user{n}', f'user{n}@example.com').status_code == 200
  refused = sign_up(make_client(), 'user3', 'user3@example.com')
  assert refused.status_code == 429 and refused.get_json()["reason"] == "rate_limited"
  assert "Try again tomorrow" in refused.get_json()["error"]
  assert sign_up(make_client(), 'user3', 'user3@example.com', headers={"X-Forwarded-For": "198.51.100.1"}).status_code == 200


@pytest.fixture
def github(server, monkeypatch):
  monkeypatch.setenv('QABOARD_GITHUB_CLIENT_ID', 'gh-client')
  monkeypatch.setenv('QABOARD_GITHUB_CLIENT_SECRET', 'gh-secret')
  return FakeGitHub(server)


def provider_sign_in(browser, provider_id, authorize_url, next_page, **query):
  """The sign-in page's button, the provider, and back to the callback => the callback's answer"""
  response = browser.get(f'/api/v1/auth/oidc/{provider_id}/start?{urlencode({"next": next_page})}')
  assert response.status_code == 302
  location = urlparse(response.headers['Location'])
  assert location._replace(query='').geturl() == authorize_url
  params = {k: v[0] for k, v in parse_qs(location.query).items()}
  return params, lambda: browser.get(f'{urlparse(params["redirect_uri"]).path}?{urlencode({"code": "the-code", "state": params["state"], **query})}')


def choose_page(browser):
  """What /signup/choose-name shows"""
  answer = browser.get('/api/v1/auth/oidc/signup')
  assert answer.status_code == 200, answer.get_json()
  return answer.get_json()


def check(browser, user_name):
  return browser.get(f'/api/v1/auth/oidc/signup/check?{urlencode({"user_name": user_name})}').get_json()


def choose(browser, user_name, **headers):
  return browser.post('/api/v1/auth/oidc/signup', json={"user_name": user_name}, headers=headers)


def test_cli_first_with_github(github, make_user, make_client):
  make_user('octocat')
  cli, browser = make_client(), make_client()
  code = start(cli)
  device_page = f'/device?code={code["user_code"]}'
  providers = browser.get(f'/api/v1/auth/providers?{urlencode({"next": device_page})}').get_json()["providers"]
  button = next(p for p in providers if p["id"] == "github")
  assert button["start_url"] == f'/api/v1/auth/oidc/github/start?{urlencode({"next": device_page})}'
  params, come_back = provider_sign_in(browser, 'github', 'https://github.com/login/oauth/authorize', device_page)
  # the URI to register with GitHub
  assert params["redirect_uri"] == 'https://qaboard.example.com/api/v1/auth/oidc/github/callback'
  assert params["code_challenge_method"] == "S256" and params["state"]
  # no captcha, no email to confirm (GitHub verified it): they choose their user name
  response = come_back()
  assert response.status_code == 302 and response.headers['Location'] == '/signup/choose-name'
  from backend.models import User
  assert User.query.count() == 1
  page = choose_page(browser)
  assert page["provider"]["name"] == "GitHub" and page["email"] == "mona@example.com" and page["full_name"] == "Mona Octocat"
  assert page["next"] == device_page
  # octocat is taken: the suggestion has a number
  assert page["suggestion"] == "octocat-2"
  assert check(browser, 'octocat') == {"user_name": "octocat", "available": False, "reason": "user_name_taken", "error": "This user name is already taken: choose another one."}
  assert check(browser, 'mona@example.com')["reason"] == "user_name_invalid"
  assert check(browser, 'mona')["available"] is True
  refused = choose(browser, 'OCTOCAT')
  assert refused.status_code == 409 and refused.get_json()["field"] == "user_name"
  answer = choose(browser, 'mona')
  assert answer.status_code == 200 and answer.get_json() == {"user_name": "mona", "status": "active", "next": device_page}
  me = browser.get('/api/v1/user/me/').get_json()
  assert me["user_name"] == "mona" and me["email"] == "mona@example.com" and me["status"] == "active"
  # once: the pending sign-in is gone, and the next sign-in finds the account
  assert choose_page_status(browser) == 404
  assert provider_sign_in(make_client(), 'github', 'https://github.com/login/oauth/authorize', '/x')[1]().headers['Location'] == '/x'
  approved = approve(browser, cli, code)
  assert upload(cli, approved["access_token"], 'mona/first').status_code == 200


def choose_page_status(browser):
  return browser.get('/api/v1/auth/oidc/signup').status_code


@pytest.fixture
def google(server, monkeypatch):
  monkeypatch.setenv('QABOARD_GOOGLE_CLIENT_ID', CLIENT_ID)
  monkeypatch.setenv('QABOARD_GOOGLE_CLIENT_SECRET', SECRET)
  # the fake IdP stands for accounts.google.com
  monkeypatch.setattr('backend.sign_in.presets.issuer', lambda preset, config: ISSUER)
  from backend.sign_in import oidc
  oidc.clear_cache()
  idp = FakeIdP(server)
  idp.claims = {"sub": "google-1", "email": "jane.doe@gmail.com", "email_verified": True, "name": "Jane Doe", "preferred_username": None}
  yield idp
  oidc.clear_cache()


def google_sign_in(idp, browser, next_page='/'):
  params, come_back = provider_sign_in(browser, 'google', f'{ISSUER}/protocol/openid-connect/auth', next_page)
  idp.nonce, idp.challenge = params['nonce'], params['code_challenge']
  return params, come_back()


def test_cli_first_with_google(google, make_client):
  """Emails never name accounts: the local part is suggested, without its dots"""
  cli, browser = make_client(), make_client()
  code = start(cli)
  device_page = f'/device?code={code["user_code"]}'
  params, response = google_sign_in(google, browser, device_page)
  assert params["redirect_uri"] == 'https://qaboard.example.com/api/v1/auth/oidc/google/callback'
  assert params["scope"] == "openid email profile"
  assert response.headers['Location'] == '/signup/choose-name'
  assert choose_page(browser)["suggestion"] == "jane-doe"
  assert choose(browser, 'jane.doe@gmail.com').get_json()["reason"] == "user_name_invalid"
  assert choose(browser, 'jane-doe').get_json()["next"] == device_page
  assert browser.get('/api/v1/user/me/').get_json()["user_name"] == "jane-doe"
  approved = approve(browser, cli, code)
  answer = upload(cli, approved["access_token"], 'jane-doe/first')
  assert answer.status_code == 200, answer.get_json()


def test_pending_sign_ins_are_this_browsers_signed_and_short(google, make_client, monkeypatch):
  browser = make_client()
  google_sign_in(google, browser)
  # other browsers, other websites
  other = make_client()
  assert choose_page_status(other) == 404 and choose(other, 'jane').get_json()["reason"] == "no_pending_signup"
  assert other.get('/api/v1/auth/oidc/signup/check?user_name=jane').status_code == 404
  refused = choose(browser, 'jane', Origin='https://evil.example')
  assert refused.status_code == 403 and refused.get_json()["reason"] == "cross_site_write"
  # a cookie changed by hand isn't ours
  cookie = browser.get_cookie('session')
  tampered = make_client()
  tampered.set_cookie('session', cookie.value[:-4] + ('AAAA' if not cookie.value.endswith('AAAA') else 'BBBB'), domain=cookie.domain)
  assert choose_page_status(tampered) == 404
  # too late
  import time
  real = time.time
  monkeypatch.setattr('backend.sign_in.pending_signup.time.time', lambda: real() + 16 * 60)
  late = choose(browser, 'jane')
  assert late.status_code == 410 and late.get_json()["reason"] == "pending_signup_expired"
  monkeypatch.undo()
  from backend.models import User
  assert User.query.count() == 0


def test_choosing_a_name_applies_the_limits(google, make_client, monkeypatch):
  """auth.signups_per_address_per_day: refused before the page when full, and when they choose the name"""
  first, second = make_client(), make_client()
  google_sign_in(google, first)
  monkeypatch.setenv('QABOARD_SIGNUPS_PER_ADDRESS_PER_DAY', '1')
  from backend import settings
  settings.invalidate_cache()
  google.claims = {**google.claims, "sub": "google-2", "email": "joe@gmail.com"}
  google_sign_in(google, second)
  assert choose(first, 'jane').status_code == 200
  refused = choose(second, 'joe')
  assert refused.status_code == 429 and refused.get_json()["reason"] == "rate_limited"
  google.claims = {**google.claims, "sub": "google-3", "email": "jim@gmail.com"}
  _, response = google_sign_in(google, make_client())
  assert parse_qs(urlparse(response.headers['Location']).query)["error"] == ["rate_limited"]


def test_approval_policy_waits_for_an_admin(google, make_client, monkeypatch):
  monkeypatch.setenv('QABOARD_ACCESS_POLICY', 'approval')
  from backend import settings
  settings.invalidate_cache()
  browser = make_client()
  google_sign_in(google, browser, '/device?code=BCDF-GHJK')
  answer = choose(browser, 'jane').get_json()
  assert answer["status"] == "pending" and answer["next"] == f'/login?{urlencode({"next": "/device?code=BCDF-GHJK"})}'
  assert browser.get('/api/v1/user/me/').get_json()["reason"] == "user_pending"


def test_provider_errors_come_back_to_the_device_page(github, make_client):
  """The sign-in page says why, and its buttons still go back to `qa auth login`'s page"""
  browser = make_client()
  _, come_back = provider_sign_in(browser, 'github', 'https://github.com/login/oauth/authorize', '/device?code=BCDF-GHJK', error='access_denied')
  location = urlparse(come_back().headers['Location'])
  query = parse_qs(location.query)
  assert location.path == '/login' and query["error"] == ["sso_failed"] and query["provider"] == ["github"]
  assert query["next"] == ['/device?code=BCDF-GHJK']
  # never another website
  _, come_back = provider_sign_in(browser, 'github', 'https://github.com/login/oauth/authorize', 'https://evil.example/', error='access_denied')
  assert "next" not in parse_qs(urlparse(come_back().headers['Location']).query)


@pytest.fixture
def linked_emails(monkeypatch):
  from backend.sign_in import identities
  sent = []
  monkeypatch.setattr(identities, 'deliver', lambda to, subject, html, text: sent.append({"to": to, "subject": subject, "text": text}))
  return sent


def test_a_local_account_with_the_same_confirmed_email(github, emails, linked_emails, make_client, monkeypatch):  # noqa: F811
  """By default, public providers' verified emails find accounts that confirmed theirs; the account is told"""
  browser = make_client()
  sign_up(browser, 'mona', 'mona@example.com')
  browser.post('/api/v1/user/verify-email', json={"token": the_link(emails[0])[0]})
  other = make_client()
  response = provider_sign_in(other, 'github', 'https://github.com/login/oauth/authorize', '/device?code=BCDF-GHJK')[1]()
  assert response.headers['Location'] == '/device?code=BCDF-GHJK'
  assert other.get('/api/v1/user/me/').get_json()["user_name"] == "mona"
  assert [(e["to"], e["subject"]) for e in linked_emails] == [("mona@example.com", "GitHub was linked to your QA-Board account")]
  assert "https://qaboard.example.com/settings/sign-in" in linked_emails[0]["text"] and "If it wasn't you" in linked_emails[0]["text"]
  # again: already linked, no email
  provider_sign_in(make_client(), 'github', 'https://github.com/login/oauth/authorize', '/')[1]()
  assert len(linked_emails) == 1


def test_unconfirmed_emails_dont_take_accounts(github, emails, linked_emails, make_client):  # noqa: F811
  sign_up(make_client(), 'mona', 'mona@example.com')
  browser = make_client()
  assert provider_sign_in(browser, 'github', 'https://github.com/login/oauth/authorize', '/')[1]().headers['Location'] == '/signup/choose-name'
  assert choose(browser, 'octocat').status_code == 200
  me = browser.get('/api/v1/user/me/').get_json()
  # the other account keeps the email until it's confirmed or released
  assert (me["user_name"], me["email"]) == ("octocat", None) and linked_emails == []


def test_github_then_google_with_the_same_verified_email(github, google, linked_emails, make_client):
  browser = make_client()
  google.claims = {**google.claims, "email": "mona@example.com"}
  provider_sign_in(browser, 'github', 'https://github.com/login/oauth/authorize', '/')[1]()
  assert choose(browser, 'mona').status_code == 200
  # later, on another computer, with Google
  laptop = make_client()
  _, response = google_sign_in(google, laptop, '/device?code=BCDF-GHJK')
  assert response.headers['Location'] == '/device?code=BCDF-GHJK'
  assert laptop.get('/api/v1/user/me/').get_json()["user_name"] == "mona"
  from backend.models import User, UserIdentity
  assert User.query.count() == 1 and {i.provider_id for i in UserIdentity.query} == {'github', 'google'}
  assert [e["subject"] for e in linked_emails] == ["Google was linked to your QA-Board account"]
  assert "Someone signed in with a Google account whose verified email is mona@example.com" in linked_emails[0]["text"]


def test_linking_from_settings_tells_the_account(github, linked_emails, logged_in, make_user):
  browser = logged_in('alice', email='alice@example.com')
  response = browser.get('/api/v1/auth/oidc/github/start?link=1')
  params = {k: v[0] for k, v in parse_qs(urlparse(response.headers['Location']).query).items()}
  answer = browser.get(f'{urlparse(params["redirect_uri"]).path}?{urlencode({"code": "the-code", "state": params["state"]})}')
  assert answer.headers['Location'] == '/settings/sign-in'
  assert [(e["to"], e["subject"]) for e in linked_emails] == [("alice@example.com", "GitHub was linked to your QA-Board account")]
  assert "It was added from Settings" in linked_emails[0]["text"]
