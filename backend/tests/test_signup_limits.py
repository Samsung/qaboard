"""
The rules of backend/sign_in/signup_limits.py, without a database. End to end, on every sign-in method:
integration_tests/test_signup_limits.py.
"""
from types import SimpleNamespace

import pytest


@pytest.fixture
def signup_limits(monkeypatch):
  from backend.sign_in import signup_limits
  values = {}
  monkeypatch.setattr(signup_limits, 'setting', lambda key: values.get(key))
  counters = {}
  def count(name, subject, add=1, now=None, per='day'):
    counters[(name, subject)] = counters.get((name, subject), 0) + add
    return counters[(name, subject)]
  monkeypatch.setattr(signup_limits, 'limits', SimpleNamespace(count=count, REASON='rate_limited', seconds_to_tomorrow=lambda: 60))
  signup_limits.values = values
  yield signup_limits
  del signup_limits.values


@pytest.mark.parametrize('email, blocked', [
  ('eve@spam.example', True),
  ('Eve@SPAM.EXAMPLE', True),
  ('eve@spam.example.', True),
  ('eve@a.b.spam.example', True),
  ('eve@notspam.example', False),
  ('eve@spam.example.org', False),
  ('eve@wild.test', True),
  ('eve@at.test', True),
  ('eve@example.com', False),
  (None, False),
  ('', False),
  ('no-at-sign', False),
])
def test_blocked_domains_and_their_subdomains(signup_limits, email, blocked):
  signup_limits.values['auth.blocked_email_domains'] = ['spam.example', ' *.Wild.test ', '@at.test', '', '.']
  assert signup_limits.is_blocked(email) is blocked


def test_nothing_is_blocked_by_default(signup_limits):
  assert not signup_limits.is_blocked('eve@example.com')


def test_new_accounts_wait_beyond_the_day_limit(signup_limits, monkeypatch):
  from backend import audit as audit_module
  audited = []
  monkeypatch.setattr(audit_module, 'audit', lambda action, *args, **kwargs: audited.append((action, kwargs.get('meta'))))
  user = lambda status='active': SimpleNamespace(id=1, user_name='alice', status=status)
  # no limit: nothing counted
  assert not signup_limits.hold(user(), 'local')
  signup_limits.values['auth.signups_per_day'] = 2
  accounts = [user(), user(), user('pending'), user()]
  assert [signup_limits.hold(account, 'sso') for account in accounts] == [False, False, False, True]
  assert [account.status for account in accounts] == ['active', 'active', 'pending', 'pending']
  assert audited == [('auth.signup_held', {"provider": "sso", "limit": 2})]


def test_sign_ups_per_address(signup_limits, dummy_app):
  signup_limits.values['auth.signups_per_address_per_day'] = 1
  with dummy_app.test_request_context('/api/v1/user/signup/', method='POST'):
    assert signup_limits.address_refusal('203.0.113.1') is None
    signup_limits.count_address('203.0.113.1')
    response, status = signup_limits.address_refusal('203.0.113.1')
    assert status == 429 and response.headers['Retry-After'] == '60'
    assert response.get_json()["reason"] == "rate_limited"
    assert signup_limits.address_refusal('203.0.113.2') is None
  assert signup_limits.first_refusal_today('rate_limited', '203.0.113.1')
  assert not signup_limits.first_refusal_today('rate_limited', '203.0.113.1')
