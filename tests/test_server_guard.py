"""
qa never sends anything to a server you didn't configure or sign in to (qaboard/credentials.py `check_destination`):
when the built-in default server isn't on this machine, requests to it wait for explicit auth. A server a setting
gives (QABOARD_URL in the environment or a site package) works exactly as before, with or without a token.
"""
import io
import os
import unittest
from contextlib import redirect_stderr
from unittest import mock

import requests

from tests.test_auth import AuthTestCase, FakeServer, response, EXCHANGED

# What the built-in default would be if it weren't on this machine (.example is reserved: it resolves nowhere)
REMOTE_DEFAULT = 'https://default.example'
# a site package's QABOARD_URL, as some organizations' qaboard-site-... set it
SITE_URL = 'https://qa'


class Recorder(FakeServer):
  """Records every request qa makes (requests.Session.request), and answers 200 {}"""
  def __init__(self):
    super().__init__({})

  def __call__(self, method, url, headers=None, json=None, **kwargs):
    super().__call__(method, url, headers=headers, json=json, **kwargs)
    return response(200, {})

  def sent_to(self, server):
    from qaboard.credentials import same_server
    return [u for u in self.urls if same_server(u, server)]


class GuardTestCase(AuthTestCase):
  def setUp(self):
    super().setUp()
    os.environ.pop('QABOARD_URL', None)
    os.environ.pop('QA_NOT_CONFIGURED_SHOWN', None)
    self.recorder = Recorder()
    patcher = mock.patch('requests.Session.request', self.recorder)
    patcher.start()
    self.addCleanup(patcher.stop)

  def remote_default(self):
    """The built-in default, moved off this machine"""
    patcher = mock.patch('qaboard.credentials.DEFAULT_SERVER', REMOTE_DEFAULT)
    patcher.start()
    self.addCleanup(patcher.stop)


class TestConfiguredServer(GuardTestCase):
  """A server a setting gives: as before, unauthenticated where that works today"""
  def test_site_package_url_without_token(self):
    from qaboard import credentials, http_client
    self.remote_default()
    with mock.patch.dict('qaboard.site_config._site_defaults', {'QABOARD_URL': SITE_URL}):
      self.assertEqual(credentials.default_server(), (SITE_URL, 'QABOARD_URL from the site package'))
      self.assertTrue(credentials.may_send_to(SITE_URL))
      credentials.check_destination(f"{SITE_URL}/api/v1/output/")
      with redirect_stderr(io.StringIO()) as stderr:
        http_client.request_json(SITE_URL, 'commit/abc', params={'project': 'group/repo'})
    self.assertEqual(stderr.getvalue(), '')
    self.assertEqual(len(self.recorder.sent_to(SITE_URL)), 1)
    self.assertNotIn('Authorization', self.recorder.calls[0][2])
    self.assertEqual(self.recorder.sent_to(REMOTE_DEFAULT), [])

  def test_env_url_without_token(self):
    from qaboard import credentials, http_client
    self.remote_default()
    with mock.patch.dict(os.environ, {'QABOARD_URL': SITE_URL}):
      self.assertEqual(credentials.default_server(), (SITE_URL, '$QABOARD_URL'))
      http_client.request_json(SITE_URL, 'commit/abc')
    self.assertEqual(len(self.recorder.sent_to(SITE_URL)), 1)
    self.assertEqual(self.recorder.sent_to(REMOTE_DEFAULT), [])

  def test_setting_naming_the_default(self):
    from qaboard import credentials
    self.remote_default()
    with mock.patch.dict(os.environ, {'QABOARD_URL': REMOTE_DEFAULT}):
      self.assertTrue(credentials.may_send_to(REMOTE_DEFAULT))

  def test_ci_exchange_with_a_configured_server(self):
    """On GitHub Actions, the ID token is exchanged with a configured server, as before"""
    from qaboard import credentials
    self.remote_default()
    server = FakeServer({
      ('GET', '/id-token'): [response(200, {"value": "the.github.token"})],
      ('POST', '/api/v1/auth/token-exchange'): [response(200, EXCHANGED)],
    })
    env = {'QABOARD_URL': SITE_URL, 'ACTIONS_ID_TOKEN_REQUEST_URL': 'https://actions.test/id-token', 'ACTIONS_ID_TOKEN_REQUEST_TOKEN': 'request-token'}
    with mock.patch.dict(os.environ, env), mock.patch('requests.Session.request', server), redirect_stderr(io.StringIO()):
      self.assertEqual(credentials.resolve_token(SITE_URL), ('qab_tmp_ci', 'ci-id-token'))

  def test_local_default(self):
    """Today's default, on this machine: nothing changes"""
    from qaboard import credentials, http_client
    self.assertEqual(credentials.default_server(), ('http://localhost:5151', None))
    self.assertTrue(credentials.may_send_to('http://localhost:5151'))
    for url in ('http://127.0.0.1:5151', 'http://[::1]:5151', 'http://LOCALHOST:5151/'):
      self.assertTrue(credentials.is_local(url), url)
    self.assertFalse(credentials.is_local('http://qa.test'))
    http_client.request_json('http://localhost:5151', 'commit/abc')
    self.assertEqual(len(self.recorder.calls), 1)


class TestRemoteDefault(GuardTestCase):
  """A built-in default that isn't on this machine gets nothing without explicit auth"""
  def setUp(self):
    super().setUp()
    self.remote_default()

  def assert_nothing_sent(self):
    self.assertEqual(self.recorder.sent_to(REMOTE_DEFAULT), [])

  def test_guard(self):
    from qaboard import credentials
    self.assertEqual(credentials.default_server(), (REMOTE_DEFAULT, None))
    self.assertFalse(credentials.may_send_to(REMOTE_DEFAULT))
    self.assertTrue(credentials.may_send_to('http://qa.test'))
    with redirect_stderr(io.StringIO()) as stderr:
      with self.assertRaises(requests.ConnectionError) as raised:
        credentials.check_destination(f"{REMOTE_DEFAULT}/api/v1/output/")
      with self.assertRaises(requests.ConnectionError):
        credentials.check_destination(f"{REMOTE_DEFAULT}/api/v1/events")
    self.assertTrue(getattr(raised.exception, 'not_configured', False))
    # said once, with what to do
    self.assertEqual(stderr.getvalue().count("No QA-Board server is configured: qa sent nothing"), 1)
    self.assertIn("QABOARD_URL", stderr.getvalue())
    self.assertIn("qa auth login", stderr.getvalue())
    from qaboard.ui import request_problem
    self.assertEqual(request_problem(raised.exception), "no QA-Board server is configured")

  def test_explicit_auth(self):
    from qaboard import credentials
    for name in ('QABOARD_TOKEN', 'QA_TOKEN'):
      with mock.patch.dict(os.environ, {name: 'qab_pat_given'}):
        self.assertEqual(credentials.fallback_credential(), name)
        self.assertTrue(credentials.may_send_to(REMOTE_DEFAULT))
    with mock.patch.dict(os.environ, {'QABOARD_ID_TOKEN': 'the.id.token'}):
      self.assertEqual(credentials.fallback_credential(), 'ci-id-token')
    # GitHub gives ID tokens to jobs with `id-token: write` for other reasons: they must ask for QA-Board's
    github = {'ACTIONS_ID_TOKEN_REQUEST_URL': 'https://actions.test/id-token', 'ACTIONS_ID_TOKEN_REQUEST_TOKEN': 'request-token'}
    with mock.patch.dict(os.environ, github):
      self.assertIsNone(credentials.fallback_credential())
      with mock.patch.dict(os.environ, {'QABOARD_SERVICE_ACCOUNT': 'ci'}):
        self.assertEqual(credentials.fallback_credential(), 'ci-id-token')
    # a sign-in saved for it
    self.save({'user': 'alice', 'token': 'saved'}, url=REMOTE_DEFAULT)
    self.assertEqual(credentials.fallback_credential(), 'hosts.yaml')
    self.assertTrue(credentials.may_send_to(REMOTE_DEFAULT))

  def test_tokens_of_other_servers(self):
    from qaboard import credentials
    # a legacy token in secrets.yaml isn't explicit auth, and isn't sent
    with mock.patch.dict('qaboard.credentials.user_secrets', {'QA_TOKEN': 'legacy'}):
      self.assertFalse(credentials.may_send_to(REMOTE_DEFAULT))
      self.assertEqual(credentials.resolve_token(REMOTE_DEFAULT), (None, None))
    # signed in to other servers only: an environment token is for them
    self.save({'user': 'alice', 'token': 'a'}, url='https://a.example')
    self.auth.save_login('https://b.example', user='bob', token='b')
    with mock.patch.dict(os.environ, {'QABOARD_TOKEN': 'qab_pat_given'}):
      self.assertEqual(credentials.default_server(), (REMOTE_DEFAULT, None))
      self.assertFalse(credentials.may_send_to(REMOTE_DEFAULT))
    # signed in to one server: it's the one qa uses, as before
    credentials.forget_login('https://b.example')
    self.assertEqual(credentials.default_server(), ('https://a.example', credentials.SIGNED_IN_SOURCE))

  def test_no_ci_exchange(self):
    from qaboard import credentials
    github = {'ACTIONS_ID_TOKEN_REQUEST_URL': 'https://actions.test/id-token', 'ACTIONS_ID_TOKEN_REQUEST_TOKEN': 'request-token'}
    with mock.patch.dict(os.environ, github), redirect_stderr(io.StringIO()):
      self.assertEqual(credentials.resolve_token(REMOTE_DEFAULT), (None, None))
    # not even the request for GitHub's ID token
    self.assertEqual(self.recorder.calls, [])

  def test_requests_send_nothing(self):
    """Each way qa talks to the server: results, uploads, reads, analytics, the gate, the MCP tools, doctor"""
    from qaboard import api, analytics, http_client, doctor
    from qaboard.auth import Server
    from qaboard.gate.command import fetch_comparison
    from qaboard.evidence.base import Api
    from qaboard.http_client import ResultsError
    prefix = f"{REMOTE_DEFAULT}/api/v1"
    with redirect_stderr(io.StringIO()) as stderr, \
         mock.patch.multiple('qaboard.api', qaboard_url=REMOTE_DEFAULT, api_prefix=prefix, qaboard_url_source=None):
      with self.assertRaises(ResultsError):
        http_client.request_json(REMOTE_DEFAULT, 'commit/abc', params={'project': 'group/repo'})
      with self.assertRaises(ResultsError):
        http_client.download(REMOTE_DEFAULT, '/s/group/repo/log.txt', self.dir / 'log.txt')
      with self.assertRaises(requests.ConnectionError):
        api._post_results(f"{prefix}/output/", '{}', ends=True)
      self.assertIsNone(api.get_output(1))
      with self.assertRaises(requests.ConnectionError):
        api.batch_info('abc', 'default', project='group/repo', metrics=['loss'])
      analytics.send({'events': []})
      data, problem = fetch_comparison(prefix, 'group/repo', 'abc', None, 'default', ['loss'], False, {}, True)
      self.assertIsNone(data)
      self.assertIn("no QA-Board server is configured", problem or '')
      with self.assertRaises(ResultsError):
        Api(REMOTE_DEFAULT).fetch('/s/group/repo/log.txt')
      check, site = doctor.check_server(Server(REMOTE_DEFAULT, prefix, None))
      self.assertEqual((check.status, site), (doctor.ERROR, None))
      self.assertIn("No QA-Board server is configured", check.message)
    self.assert_nothing_sent()
    self.assertEqual(stderr.getvalue().count("No QA-Board server is configured: qa sent nothing"), 1)

  def test_with_explicit_auth(self):
    from qaboard import http_client
    with mock.patch.dict(os.environ, {'QABOARD_TOKEN': 'qab_pat_given'}):
      http_client.request_json(REMOTE_DEFAULT, 'commit/abc')
    self.assertEqual(len(self.recorder.sent_to(REMOTE_DEFAULT)), 1)
    self.assertEqual(self.recorder.calls[0][2]['Authorization'], 'Bearer qab_pat_given')

  def test_auth_status(self):
    with mock.patch.multiple('qaboard.api', qaboard_url=REMOTE_DEFAULT, api_prefix=f"{REMOTE_DEFAULT}/api/v1", qaboard_url_source=None):
      result = self.qa_auth('status', server=self.recorder)
    self.assertIn(f"QA-Board server: {REMOTE_DEFAULT}", result.output)
    self.assertIn("qa sends nothing to it", result.output)
    self.assert_nothing_sent()


if __name__ == '__main__':
  unittest.main()
