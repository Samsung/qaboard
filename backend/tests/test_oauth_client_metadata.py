"""
Apps known by the URL of their metadata document (backend/oauth_client_metadata.py): what QA-Board accepts, without a
database or the network. The flow, on PostgreSQL: integration_tests/test_oauth.py.
"""
import datetime
from types import SimpleNamespace

import pytest
import requests

from backend import oauth, oauth_client_metadata as cimd


CLAUDE = "https://claude.ai/oauth/mcp-oauth-client-metadata"
# as claude.ai serves it
CLAUDE_DOCUMENT = {
  "client_id": CLAUDE, "client_name": "Claude", "client_uri": "https://claude.ai",
  "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
  "grant_types": ["authorization_code", "refresh_token", "urn:ietf:params:oauth:grant-type:jwt-bearer"],
  "response_types": ["code"], "token_endpoint_auth_method": "none",
}
CHATGPT = "https://chatgpt.com/oauth/client.json"
CHATGPT_DOCUMENT = {
  "client_id": CHATGPT, "client_name": "ChatGPT", "redirect_uris": ["https://chatgpt.com/connector_platform_oauth_redirect"],
  "token_endpoint_auth_method": "private_key_jwt", "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"],
  "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"], "jwks_uri": "https://chatgpt.com/oauth/jwks.json",
}
CLAUDE_CODE = "https://claude.ai/oauth/claude-code-client-metadata"
CLAUDE_CODE_DOCUMENT = {
  "client_id": CLAUDE_CODE, "client_name": "Claude Code", "redirect_uris": ["http://localhost/callback", "http://127.0.0.1/callback"],
  "grant_types": ["authorization_code", "refresh_token"], "application_type": "native", "token_endpoint_auth_method": "none",
}


@pytest.fixture
def hosts(monkeypatch):
  allowed = ["claude.ai", "chatgpt.com"]
  monkeypatch.setattr(cimd, 'allowed_hosts', lambda: allowed)
  return allowed


@pytest.mark.parametrize("client_id", [CLAUDE, CHATGPT, "https://claude.ai:443/oauth/x"])
def test_urls_of_allowed_hosts(hosts, client_id):
  assert cimd.check_url(client_id) in hosts


@pytest.mark.parametrize("client_id, error", [
  ("http://claude.ai/oauth/x", "invalid_client"),
  ("https://claude.ai", "invalid_client"),
  ("https://claude.ai/", "invalid_client"),
  ("https://claude.ai/oauth/x?a=b", "invalid_client"),
  ("https://claude.ai/oauth/x#a", "invalid_client"),
  ("https://u:p@claude.ai/oauth/x", "invalid_client"),
  ("https://claude.ai/oauth/../x", "invalid_client"),
  ("https://claude.ai:bad/oauth/x", "invalid_client"),
  ("https://evil.example.com/claude.ai", "unauthorized_client"),
  ("https://claude.ai.evil.example.com/x", "unauthorized_client"),
])
def test_other_urls_are_refused(hosts, client_id, error):
  with pytest.raises(oauth.ClientError) as e:
    cimd.check_url(client_id)
  assert e.value.error == error


def test_any_host(hosts):
  hosts[:] = ["*"]
  assert cimd.check_url("https://mcp-client.example.com/client.json") == "mcp-client.example.com"
  assert cimd.enabled()
  hosts[:] = []
  assert not cimd.enabled()


@pytest.mark.parametrize("client_id, document, name, uris", [
  (CLAUDE, CLAUDE_DOCUMENT, "Claude", ["https://claude.ai/api/mcp/auth_callback"]),
  # private_key_jwt: a public client here, as we only offer "none"
  (CHATGPT, CHATGPT_DOCUMENT, "ChatGPT", ["https://chatgpt.com/connector_platform_oauth_redirect"]),
  (CLAUDE_CODE, CLAUDE_CODE_DOCUMENT, "Claude Code", ["http://localhost/callback", "http://127.0.0.1/callback"]),
  # without a name, the host
  (CLAUDE, {**CLAUDE_DOCUMENT, "client_name": " "}, "claude.ai", ["https://claude.ai/api/mcp/auth_callback"]),
])
def test_documents(client_id, document, name, uris):
  assert cimd.parse(client_id, cimd.host_of(client_id), document) == (name, uris)


@pytest.mark.parametrize("changes, problem", [
  ({"client_id": "https://claude.ai/oauth/other"}, "its own URL"),
  ({"token_endpoint_auth_method": "client_secret_basic"}, "client secret"),
  ({"grant_types": ["client_credentials"]}, "authorization code"),
  ({"redirect_uris": []}, "redirect_uris"),
  ({"redirect_uris": "https://claude.ai/cb"}, "redirect_uris"),
  # users' codes go to the host the consent page names
  ({"redirect_uris": ["https://evil.example.com/cb"]}, "isn't on claude.ai"),
  ({"redirect_uris": ["https://sub.claude.ai/cb"]}, "isn't on claude.ai"),
  ({"redirect_uris": ["http://claude.ai/cb"]}, "must use https"),
  ({"redirect_uris": ["https://claude.ai/cb#x"]}, "fragment"),
])
def test_wrong_documents(changes, problem):
  with pytest.raises(oauth.ClientError, match=problem):
    cimd.parse(CLAUDE, "claude.ai", {**CLAUDE_DOCUMENT, **changes})
  with pytest.raises(oauth.ClientError, match="JSON object"):
    cimd.parse(CLAUDE, "claude.ai", [CLAUDE_DOCUMENT])


class FakeResponse:
  def __init__(self, status=200, body=b'{}'):
    self.status_code, self.raw = status, SimpleNamespace(read=lambda n, decode_content=True: body[:n])

  def __enter__(self):
    return self

  def __exit__(self, *args):
    pass


@pytest.fixture
def web(monkeypatch):
  """What the document's URL answers, and the requests made"""
  from backend import outbound
  state = SimpleNamespace(response=FakeResponse(), error=None, calls=[], policies=[])

  class Session:
    def __enter__(self):
      return self

    def __exit__(self, *args):
      pass

    def get(self, url, **kwargs):
      state.calls.append((url, kwargs))
      if state.error:
        raise state.error
      return state.response

  def session(checks):
    state.policies.append(checks)
    return Session()

  monkeypatch.setattr(outbound, 'session', session)
  monkeypatch.setattr(outbound, 'check_url', lambda url, checks: None)
  return state


def test_fetch(hosts, web):
  import json
  web.response = FakeResponse(body=json.dumps(CLAUDE_DOCUMENT).encode())
  assert cimd.fetch(CLAUDE, "claude.ai") == CLAUDE_DOCUMENT
  url, kwargs = web.calls[0]
  assert url == CLAUDE and kwargs["allow_redirects"] is False and kwargs["timeout"]
  # a host admins named is trusted whatever its address; private networks are refused to the others
  assert web.policies[0].trusts("claude.ai") and not web.policies[0].private_networks
  hosts[:] = ["*"]
  cimd.fetch("https://mcp-client.example.com/c.json", "mcp-client.example.com")
  assert not web.policies[-1].trusts("mcp-client.example.com")


@pytest.mark.parametrize("response, error, problem", [
  (FakeResponse(status=302), None, "HTTP 302"),
  (FakeResponse(status=404), None, "HTTP 404"),
  (FakeResponse(body=b"{" + b" " * cimd.MAX_DOCUMENT_BYTES + b"}"), None, "larger than 5 kB"),
  (FakeResponse(body=b"<html>"), None, "isn't JSON"),
  (None, requests.ConnectionError("down"), "can't be reached"),
])
def test_fetch_failures(hosts, web, response, error, problem):
  web.response, web.error = response, error
  with pytest.raises(oauth.ClientError, match=problem) as e:
    cimd.fetch(CLAUDE, "claude.ai")
  assert e.value.error == "invalid_client"


@pytest.fixture
def known(monkeypatch):
  """The app's row, as the database would give it"""
  from backend import models
  state = SimpleNamespace(row=None, fetches=0, document=CLAUDE_DOCUMENT)
  # the tests' models are mocks (conftest.py): a new app is a row not saved yet
  monkeypatch.setattr(models, 'OAuthClient', lambda **columns: SimpleNamespace(id=None, revoked_at=None, **columns), raising=False)
  monkeypatch.setattr(cimd, 'row', lambda client_id: state.row)

  def fetch(client_id, host):
    state.fetches += 1
    if isinstance(state.document, Exception):
      raise state.document
    return state.document
  monkeypatch.setattr(cimd, 'fetch', fetch)
  return state


def test_a_new_app(hosts, known):
  client = cimd.client_for(CLAUDE)
  assert (client.id, client.kind, client.secret_hash, client.name) == (None, "metadata_document", None, "Claude")
  assert client.redirect_uris == ["https://claude.ai/api/mcp/auth_callback"] and oauth.is_public(client)
  assert oauth.client_summary(client)["host"] == "claude.ai"


def known_row(fetched_ago, **changes):
  now = oauth.utcnow()
  return SimpleNamespace(**{
    "id": 3, "client_id": CLAUDE, "kind": "metadata_document", "secret_hash": None, "name": "Claude", "revoked_at": None,
    "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"], "metadata_fetched_at": now - fetched_ago, **changes,
  })


def test_known_apps_are_fetched_again_after_an_hour(hosts, known):
  known.row = known_row(datetime.timedelta(minutes=5))
  assert cimd.client_for(CLAUDE) is known.row and known.fetches == 0
  known.row = known_row(datetime.timedelta(hours=2), name="Old name")
  client = cimd.client_for(CLAUDE)
  assert known.fetches == 1 and client is known.row and client.name == "Claude"
  # audited when a user allows it (save)
  assert client.metadata_changes == {"name": {"from": "Old name", "to": "Claude"}}


def test_the_last_document_serves_for_a_day_when_the_new_one_fails(hosts, known):
  known.document = oauth.ClientError('invalid_client', "down")
  known.row = known_row(datetime.timedelta(hours=2))
  assert cimd.client_for(CLAUDE) is known.row
  known.row = known_row(datetime.timedelta(days=2))
  with pytest.raises(oauth.ClientError, match="down"):
    cimd.client_for(CLAUDE)


def test_revoked_apps_and_other_hosts(hosts, known):
  known.row = known_row(datetime.timedelta(minutes=5), revoked_at=oauth.utcnow())
  with pytest.raises(oauth.ClientError, match="revoked"):
    cimd.client_for(CLAUDE)
  known.row = known_row(datetime.timedelta(minutes=5))
  assert cimd.client_allowed(known.row)
  # admins stop the host: its apps can't get tokens anymore
  hosts.remove("claude.ai")
  assert not cimd.client_allowed(known.row)
  with pytest.raises(oauth.ClientError) as e:
    cimd.client_for(CLAUDE)
  assert e.value.error == "unauthorized_client"
  assert cimd.client_allowed(SimpleNamespace(kind="registered", client_id="qab_app_x"))
