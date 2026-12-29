"""
The rules of backend/sign_in/password_reset.py, without a database: who gets what, and the links' fingerprint.
End to end (links, sessions, limits, audit events): integration_tests/test_password_reset.py.
"""
from types import SimpleNamespace

import pytest


def account(**fields):
  return SimpleNamespace(**{"id": 1, "user_name": "alice", "full_name": "Alice", "email": "alice@example.com",
                            "password": "scrypt:32768:8:1$salt$hash", "login_type": "LOCAL", "kind": "human",
                            "status": "active", "unlinked_sign_in": [], **fields})


@pytest.mark.parametrize('fields, sent', [
  ({}, 'link'),
  ({"status": "pending"}, 'link'),
  ({"login_type": "local"}, 'link'),
  ({"login_type": "LDAP", "password": None}, 'sign_in_method'),
  ({"login_type": "OIDC", "password": None}, 'sign_in_method'),
  # removed their password from their sign-in methods
  ({"unlinked_sign_in": ['local']}, 'sign_in_method'),
  ({"password": None}, 'sign_in_method'),
  ({"email": None}, None),
  ({"email": ''}, None),
  ({"status": "disabled"}, None),
  ({"status": "unverified"}, None),
])
def test_what_to_send(fields, sent):
  from backend.sign_in.password_reset import what_to_send
  assert what_to_send(account(**fields)) == sent


def test_fingerprint_changes_with_the_password_and_email(monkeypatch):
  from backend import flask_app
  from backend.sign_in import password_reset
  monkeypatch.setattr(flask_app.app, 'secret_key', 'a secret')
  same = password_reset.fingerprint(account())
  assert same == password_reset.fingerprint(account(email='ALICE@example.com'))
  assert same != password_reset.fingerprint(account(password='scrypt:32768:8:1$other$hash'))
  assert same != password_reset.fingerprint(account(email='alice@other.example.com'))
  assert same != password_reset.fingerprint(account(id=2))
  # not readable from the token without the server's key
  monkeypatch.setattr(flask_app.app, 'secret_key', 'another secret')
  assert same != password_reset.fingerprint(account())
