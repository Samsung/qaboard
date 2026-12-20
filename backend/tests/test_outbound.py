"""
backend/outbound.py: requests to hosts that projects choose only reach the addresses the server allows, checked where
they connect. The webhook proxy's use of it: tests/test_security.py; recreate_artifacts': tests/test_artifacts.py.
"""
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import requests

from backend import outbound


def test_addresses():
  never = ['169.254.169.254', 'fe80::1%eth0', '0.0.0.0', '::', '224.0.0.1', 'ff02::1', '::ffff:169.254.169.254', 'not an address']
  private = ['10.0.0.1', '127.0.0.1', '192.168.1.2', '::1', 'fd00::1', '::ffff:10.0.0.1']
  public = ['93.184.215.14', '2606:4700::1']
  for address in never:
    assert not outbound.is_address_allowed(address, private_networks=True), address
    assert not outbound.is_address_allowed(address, private_networks=False), address
  for address in private:
    assert outbound.is_address_allowed(address, private_networks=True), address
    assert not outbound.is_address_allowed(address, private_networks=False), address
  for address in public:
    assert outbound.is_address_allowed(address, private_networks=False), address


def test_refusals():
  checks = outbound.Policy(frozenset({'jenkins.example.com'}), private_networks=False)
  assert checks.refusal('ci.example.com', ['93.184.215.14']) is None
  assert 'public addresses' in checks.refusal('ci.example.com', ['10.0.0.1'])
  # a host is refused when any of its addresses is
  assert checks.refusal('ci.example.com', ['93.184.215.14', '10.0.0.1'])
  assert checks.refusal('ci.example.com', [])
  # the hosts admins configured, whatever their address
  assert checks.refusal('Jenkins.example.com.', ['10.0.0.1']) is None
  with_private = outbound.Policy(frozenset(), private_networks=True)
  assert with_private.refusal('ci.internal', ['10.0.0.1']) is None
  assert 'metadata' in with_private.refusal('metadata.internal', ['169.254.169.254'])


def test_policy_trusts_the_environment_proxies(monkeypatch):
  for name in ('http_proxy', 'https_proxy', 'all_proxy', 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY'):
    monkeypatch.delenv(name, raising=False)
  monkeypatch.setenv('HTTPS_PROXY', 'http://proxy.corp.example.com:3128')
  monkeypatch.setenv('GLOBAL_AGENT_NO_PROXY', 'localhost,127.0.0.1')
  monkeypatch.setattr(outbound, 'private_networks_allowed', lambda: False)
  checks = outbound.policy(['Avatars.example.com'])
  assert checks.trusts('proxy.corp.example.com') and checks.trusts('avatars.example.com')
  assert not checks.private_networks


def test_the_setting_defaults_to_what_servers_did_before():
  from backend.settings import DEFINITIONS
  from backend.first_admin import NEW_SERVER_SETTINGS
  assert DEFINITIONS['actions.webhooks_private_networks'].default is True
  assert NEW_SERVER_SETTINGS['actions.webhooks_private_networks'] is False


@pytest.fixture
def local_server(monkeypatch):
  """An HTTP server on 127.0.0.1: the server's own network, that projects' requests must not reach unless allowed"""
  # connected to directly: with a proxy, check_url is the check (the proxy resolves the host)
  for name in ('http_proxy', 'https_proxy', 'all_proxy', 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY'):
    monkeypatch.delenv(name, raising=False)
  class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
      self.send_response(200)
      self.send_header('Content-Length', '2')
      self.end_headers()
      self.wfile.write(b'ok')
    def log_message(self, *args):
      pass
  server = HTTPServer(('127.0.0.1', 0), Handler)
  thread = threading.Thread(target=server.serve_forever, daemon=True)
  thread.start()
  yield server.server_address[1]
  server.shutdown()
  server.server_close()


def fake_dns(monkeypatch, answers):
  """`answers`: host -> a list of addresses, or a function that gives them, called at each lookup"""
  def resolve(host, port=None):
    answer = answers.get(host, [host])  # addresses resolve to themselves
    addresses = answer() if callable(answer) else answer
    return [(socket.AF_INET6 if ':' in a else socket.AF_INET, socket.SOCK_STREAM, 6, '', (a, port or 0)) for a in addresses]
  monkeypatch.setattr(outbound, 'resolve', resolve)


def test_connections_check_the_address_they_use(monkeypatch, local_server):
  fake_dns(monkeypatch, {'ci.example.com': ['127.0.0.1']})
  url = f'http://ci.example.com:{local_server}/'
  with outbound.session(outbound.Policy(frozenset(), private_networks=True)) as s:
    assert s.get(url, timeout=5).text == 'ok'
  with outbound.session(outbound.Policy(frozenset(), private_networks=False)) as s:
    with pytest.raises(requests.ConnectionError) as e:
      s.get(url, timeout=5)
    assert 'public addresses' in outbound.refusal_of(e.value)
  # the hosts admins configured
  with outbound.session(outbound.Policy(frozenset({'localhost'}), private_networks=False)) as s:
    assert s.get(f'http://localhost:{local_server}/', timeout=5).status_code == 200


def test_dns_rebinding(monkeypatch, local_server):
  """A host that answers a public address to the check, then the server's own to the connection"""
  answers = iter([['93.184.215.14'], ['127.0.0.1']])
  fake_dns(monkeypatch, {'rebind.example.com': lambda: next(answers)})
  checks = outbound.Policy(frozenset(), private_networks=False)
  url = f'http://rebind.example.com:{local_server}/'
  assert outbound.check_url(url, checks) is None
  with outbound.session(checks) as s, pytest.raises(requests.ConnectionError) as e:
    s.get(url, timeout=5)
  assert outbound.refusal_of(e.value)


def test_check_url(monkeypatch):
  fake_dns(monkeypatch, {'metadata.example.com': ['169.254.169.254'], 'ci.example.com': ['93.184.215.14']})
  checks = outbound.Policy(frozenset(), private_networks=True)
  assert outbound.check_url('http://metadata.example.com/latest/meta-data/', checks)
  assert outbound.check_url('http://169.254.169.254/latest/meta-data/', checks)
  assert outbound.check_url('http://[::ffff:169.254.169.254]/', checks)
  assert outbound.check_url('https://ci.example.com/hook', checks) is None
  assert outbound.check_url('no host', checks)


def test_refusal_of_other_errors():
  assert outbound.refusal_of(requests.ConnectionError('connection refused')) is None
  assert outbound.refusal_of(ValueError()) is None
