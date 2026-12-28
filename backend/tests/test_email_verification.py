"""
The links backend/sign_in/email_verification.py emails, without a database: they come back to the page people signed
up to see, only one of ours. End to end: integration_tests/test_signup_verification.py.
"""
from types import SimpleNamespace
from urllib.parse import urlparse, parse_qs

import pytest


@pytest.mark.parametrize('next_url, page', [
  ('/device?code=WDJB-MJHT', '/device?code=WDJB-MJHT'),
  ('/group/repo/commit/abc?batch=x#y', '/group/repo/commit/abc?batch=x#y'),
  (None, None),
  ('', None),
  ('/', None),
  # never back to the sign-in page
  ('/login', None),
  ('/login?next=/x', None),
  # never another website
  ('https://evil.example/', None),
  ('//evil.example/', None),
  ('/\\evil.example', None),
  ('/\t/evil.example', None),
  ('device', None),
  (['/device'], None),
  ('/' + 'a' * 3000, None),
])
def test_return_page(next_url, page):
  from backend.sign_in.email_verification import return_page
  assert return_page(next_url) == page


def test_link(monkeypatch):
  from itsdangerous import URLSafeTimedSerializer
  from backend.sign_in import email_verification
  # not backend.app's key: the tests' app is a mock, that would refuse it to the next tests once deleted
  monkeypatch.setattr(email_verification, '_serializer', lambda: URLSafeTimedSerializer('a secret', salt=email_verification.SALT))
  monkeypatch.setenv('QABOARD_URL', 'https://qaboard.example.com/')
  user = SimpleNamespace(id=1, email='alice@example.com')
  url = urlparse(email_verification.link(user, '/device?code=WDJB-MJHT&x=1'))
  assert url._replace(query='').geturl() == 'https://qaboard.example.com/verify-email'
  query = parse_qs(url.query)
  assert query["next"] == ['/device?code=WDJB-MJHT&x=1']
  # tokens have the time, in seconds: two of them can differ
  token, = query["token"]
  assert email_verification._serializer().loads(token) == email_verification._serializer().loads(email_verification.make_token(user))
  assert 'next' not in parse_qs(urlparse(email_verification.link(user)).query)
  assert 'next' not in parse_qs(urlparse(email_verification.link(user, 'https://evil.example/')).query)
