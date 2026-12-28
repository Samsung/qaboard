"""
Tests for `qa auth`: where tokens are saved and found, the device flow, and what qa says when the server refuses a token.
"""
import io
import os
import json
import datetime
import stat
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from contextlib import redirect_stderr
from unittest import mock
from urllib.parse import urlsplit

import yaml
import requests
from click.testing import CliRunner

SERVER = 'http://qa.test'
ME = {
  "is_authenticated": True, "user_id": 3, "user_name": "alice", "full_name": "Alice Doe",
  "token": {"id": 12, "name": "qa CLI on host-12", "prefix": "qab_pat_Xk3f", "kind": "cli",
            "scopes": ["read", "ingest", "act"], "projects": [], "expires_at": None},
}
DEVICE_CODE = {
  "device_code": "the-device-code", "user_code": "WDJB-MJHT",
  "verification_uri": f"{SERVER}/device", "verification_uri_complete": f"{SERVER}/device?code=WDJB-MJHT",
  "expires_in": 900, "interval": 5,
}
APPROVED = {"access_token": "qab_pat_new", "token_type": "Bearer", "token_id": 12, "token_public_id": "tokenpublicidqqq", "user_name": "alice",
            "scopes": ["read", "ingest", "act"], "expires_at": None, "idle_expiry_days": 180}


def response(status, body=None, headers=None, text=None):
  """A JSON response, or a web page with `text`"""
  r = requests.models.Response()
  r.status_code = status
  r._content = text.encode() if text is not None else json.dumps(body).encode() if body is not None else b''
  r.headers['Content-Type'] = 'text/html' if text is not None else 'application/json'
  r.headers.update(headers or {})
  r.request = requests.Request('GET', SERVER, headers={'Authorization': 'Bearer secret'}).prepare()
  return r


class FakeServer:
  """Replaces requests.Session.request. `routes` maps (method, path) to the responses to give in order (the last one repeats)."""
  def __init__(self, routes):
    self.routes = {k: list(v) for k, v in routes.items()}
    self.calls = []
    self.urls = []

  def __call__(self, method, url, headers=None, json=None, **kwargs):
    path = urlsplit(url).path
    self.calls.append((method, path, headers or {}, json))
    self.urls.append(url)
    responses = self.routes.get((method, path))
    if not responses:
      return response(404, {"error": "Not found"})
    return responses.pop(0) if len(responses) > 1 else responses[0]

  def paths(self, method=None):
    return [c[1] for c in self.calls if not method or c[0] == method]


class AuthTestCase(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.dir = Path(tmp.name)
    hidden = ('QABOARD_TOKEN', 'QA_TOKEN', 'QABOARD_HOST', 'QABOARD_HOSTNAME', 'QABOARD_PORT', 'QA_AUTH_WARNING_SHOWN',
              # CI jobs' ID tokens (exchanged for a token)
              'QABOARD_ID_TOKEN', 'ACTIONS_ID_TOKEN_REQUEST_URL', 'ACTIONS_ID_TOKEN_REQUEST_TOKEN', 'QABOARD_SERVICE_ACCOUNT',
              'QABOARD_ID_TOKEN_AUDIENCE', 'QA_CI_TOKEN_EXCHANGE_FAILED')
    env = {k: v for k, v in os.environ.items() if k not in hidden}
    env['XDG_CONFIG_HOME'] = str(self.dir / 'config')
    # the server qa sends results to: the legacy token in secrets.yaml is only sent to it
    env['QABOARD_URL'] = SERVER
    for patcher in [
      mock.patch.dict(os.environ, env, clear=True),
      mock.patch.dict('qaboard.credentials.user_secrets', {}, clear=True),
      # nor the shared secrets and site package defaults (e.g. qaboard-site-sirc sets QABOARD_URL)
      mock.patch.dict('qaboard.site_config.secrets', {}, clear=True),
      mock.patch.dict('qaboard.site_config._site_defaults', {}, clear=True),
      mock.patch('qaboard.config.is_ci', False),
      mock.patch('qaboard.auth._warnings_shown', set()),
      mock.patch('qaboard.api.results_refused', None),
      mock.patch.dict('qaboard.credentials._exchanged', {}, clear=True),
    ]:
      patcher.start()
      self.addCleanup(patcher.stop)
    from qaboard import auth
    self.auth = auth
    self.hosts_path = self.dir / 'config' / 'qaboard' / 'hosts.yaml'

  def qa_auth(self, *args, server=None, input=None):
    """Runs `qa auth ...` against a fake server"""
    server = server or FakeServer({})
    with mock.patch('requests.Session.request', server), mock.patch('time.sleep') as sleep:
      result = CliRunner().invoke(self.auth.auth, [*args], input=input, catch_exceptions=False)
    result.sleeps = [c.args[0] for c in sleep.call_args_list]
    return result

  def save(self, login, url=SERVER):
    self.hosts_path.parent.mkdir(parents=True, exist_ok=True)
    self.hosts_path.write_text(yaml.safe_dump({url: login}))
    self.hosts_path.chmod(0o600)

  def hosts(self):
    return yaml.safe_load(self.hosts_path.read_text()) if self.hosts_path.exists() else {}


class TestStorage(AuthTestCase):
  def test_normalize_url(self):
    normalize_url = self.auth.normalize_url
    self.assertEqual(normalize_url('https://QA.example/'), 'https://qa.example')
    self.assertEqual(normalize_url('https://qa.example:443/some/path?x=1'), 'https://qa.example')
    self.assertEqual(normalize_url('http://qa.example:80'), 'http://qa.example')
    self.assertEqual(normalize_url('http://qa.example:5151/'), 'http://qa.example:5151')
    self.assertEqual(normalize_url('https://qa.example:5151'), 'https://qa.example:5151')
    self.assertEqual(normalize_url('qa-srv:5151'), 'http://qa-srv:5151')
    self.assertEqual(normalize_url('qa-srv', default_scheme='https'), 'https://qa-srv')
    self.assertEqual(normalize_url('http://user@[::1]:5151/'), 'http://[::1]:5151')
    with self.assertRaises(ValueError):
      normalize_url('http://')

  def test_config_dir(self):
    from qaboard.site_config import user_config_dir
    self.assertEqual(user_config_dir(), self.dir / 'config' / 'qaboard')
    with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': ''}):
      self.assertEqual(user_config_dir(), Path.home() / '.config' / 'qaboard')
    # relative paths are invalid
    with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': 'relative/dir'}):
      self.assertEqual(user_config_dir(), Path.home() / '.config' / 'qaboard')
    with mock.patch('sys.platform', 'darwin'):
      self.assertEqual(user_config_dir(), self.dir / 'config' / 'qaboard')

  def test_config_dir_on_windows(self):
    from qaboard.site_config import user_config_dir
    class WindowsPath(PureWindowsPath):
      @classmethod
      def home(cls):
        return cls('C:/Users/alice')
    with mock.patch('os.name', 'nt'), mock.patch('qaboard.site_config.Path', WindowsPath):
      with mock.patch.dict(os.environ, {'APPDATA': 'C:\\Users\\alice\\AppData\\Roaming'}):
        self.assertEqual(user_config_dir(), PureWindowsPath('C:/Users/alice/AppData/Roaming/qaboard'))
      with mock.patch.dict(os.environ, {}, clear=True):
        self.assertEqual(user_config_dir(), PureWindowsPath('C:/Users/alice/AppData/Roaming/qaboard'))

  @unittest.skipIf(os.name == 'nt', "POSIX permissions")
  def test_permissions(self):
    previous_umask = os.umask(0) # as in `qa` commands
    try:
      self.auth.save_login(SERVER, user='alice', token='qab_pat_secret', token_id=12)
    finally:
      os.umask(previous_umask)
    self.assertEqual(stat.S_IMODE(self.hosts_path.stat().st_mode), 0o600)
    self.assertEqual(stat.S_IMODE(self.hosts_path.parent.stat().st_mode), 0o700)
    self.assertEqual(os.listdir(self.hosts_path.parent), ['hosts.yaml'])
    login = self.hosts()[SERVER]
    self.assertEqual((login['user'], login['token'], login['token_id'], login['minted_by']), ('alice', 'qab_pat_secret', 12, 'with-token'))
    self.assertIn('created_at', login)
    # replaced atomically, other servers are kept
    self.hosts_path.chmod(0o644)
    self.auth.save_login('https://other.example', user='bob', token='qab_pat_other')
    self.assertEqual(stat.S_IMODE(self.hosts_path.stat().st_mode), 0o600)
    self.assertEqual(sorted(self.hosts()), ['http://qa.test', 'https://other.example'])

  def test_precedence(self):
    resolve_token = self.auth.resolve_token
    self.assertEqual(resolve_token(SERVER), (None, None))
    with mock.patch.dict('qaboard.credentials.user_secrets', {'QA_TOKEN': 'legacy'}):
      self.assertEqual(resolve_token(SERVER), ('legacy', 'secrets.yaml'))
      # the legacy token is only for the server qa sends results to
      self.assertEqual(resolve_token('http://other.test'), (None, None))
      # keys are normalized, so are hand-edited hosts.yaml
      self.save({'user': 'alice', 'token': 'saved'}, url='HTTP://qa.test:80/')
      self.assertEqual(resolve_token('http://qa.test/'), ('saved', 'hosts.yaml'))
      with mock.patch.dict(os.environ, {'QA_TOKEN': 'env-alias'}):
        self.assertEqual(resolve_token(SERVER), ('env-alias', 'QA_TOKEN'))
        # environment variables are for every server
        self.assertEqual(resolve_token('http://other.test'), ('env-alias', 'QA_TOKEN'))
        with mock.patch.dict(os.environ, {'QABOARD_TOKEN': ' env \n'}):
          self.assertEqual(resolve_token(SERVER), ('env', 'QABOARD_TOKEN'))
        # empty means unset
        with mock.patch.dict(os.environ, {'QABOARD_TOKEN': ''}):
          self.assertEqual(resolve_token(SERVER), ('env-alias', 'QA_TOKEN'))

  def test_default_server(self):
    from qaboard.credentials import default_server
    self.assertEqual(default_server(), (SERVER, '$QABOARD_URL'))
    with mock.patch.dict(os.environ, {'QABOARD_HOST': 'qa-srv:5151', 'QABOARD_PROTOCOL': 'https'}):
      self.assertEqual(default_server(), ('https://qa-srv:5151', '$QABOARD_HOST'))
    del os.environ['QABOARD_URL']
    self.assertEqual(default_server(), ('http://localhost:5151', None))
    # without a setting, the only server you signed in to
    self.save({'user': 'alice', 'token': 'saved'}, url='https://qa.example')
    self.assertEqual(default_server(), ('https://qa.example', 'your only sign-in (qa auth login)'))
    self.auth.save_login('https://other.example', user='bob', token='qab_pat_other')
    self.assertEqual(default_server(), ('http://localhost:5151', None))

  def test_headers_for_another_server(self):
    from qaboard.api import headers_for
    self.save({'user': 'alice', 'token': 'saved'})
    self.assertEqual(headers_for(SERVER)['Authorization'], 'Bearer saved')
    self.assertNotIn('Authorization', headers_for('http://other.test'))


EXCHANGED = {"access_token": "qab_tmp_ci", "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
             "token_type": "Bearer", "expires_in": 21600, "service_account": "group/repo/ci[bot]"}


class TestCiIdToken(AuthTestCase):
  """CI jobs' OIDC ID tokens, exchanged for a service account's token (backend/ci_trust.py)"""
  def resolve(self, server, url=SERVER):
    with mock.patch('requests.Session.request', server), redirect_stderr(io.StringIO()) as stderr:
      found = self.auth.resolve_token(url)
    return found, stderr.getvalue()

  def test_gitlab(self):
    server = FakeServer({('POST', '/api/v1/auth/token-exchange'): [response(200, EXCHANGED)]})
    with mock.patch.dict(os.environ, {'QABOARD_ID_TOKEN': 'the.id.token', 'QABOARD_SERVICE_ACCOUNT': 'ci'}), \
         mock.patch('qaboard.config.project', Path('group/repo')):
      found, stderr = self.resolve(server)
      self.assertEqual(found, ('qab_tmp_ci', 'ci-id-token'))
      self.assertEqual(stderr, '')
      method, path, headers, body = server.calls[0]
      self.assertEqual(body, {'grant_type': 'urn:ietf:params:oauth:grant-type:token-exchange', 'subject_token': 'the.id.token',
                              'subject_token_type': 'urn:ietf:params:oauth:token-type:id_token', 'service_account': 'ci', 'project': 'group/repo'})
      # once per process, and for the processes it starts
      self.assertEqual(self.resolve(server)[0], ('qab_tmp_ci', 'ci-id-token'))
      self.assertEqual(len(server.calls), 1)
      self.assertEqual(os.environ['QABOARD_TOKEN'], 'qab_tmp_ci')

  def test_github(self):
    server = FakeServer({
      ('GET', '/id-token'): [response(200, {"value": "the.github.token"})],
      ('POST', '/api/v1/auth/token-exchange'): [response(200, EXCHANGED)],
    })
    env = {'ACTIONS_ID_TOKEN_REQUEST_URL': 'https://actions.test/id-token?api-version=2.0', 'ACTIONS_ID_TOKEN_REQUEST_TOKEN': 'request-token'}
    with mock.patch.dict(os.environ, env):
      found, _ = self.resolve(server)
    self.assertEqual(found, ('qab_tmp_ci', 'ci-id-token'))
    (_, _, headers, _), (_, _, _, body) = server.calls
    self.assertEqual(headers['Authorization'], 'bearer request-token')
    self.assertEqual(body['subject_token'], 'the.github.token')

  def test_explicit_tokens_win(self):
    server = FakeServer({})
    with mock.patch.dict(os.environ, {'QABOARD_ID_TOKEN': 'the.id.token', 'QABOARD_TOKEN': 'qab_svc_mine'}):
      self.assertEqual(self.resolve(server)[0], ('qab_svc_mine', 'QABOARD_TOKEN'))
    self.assertEqual(server.calls, [])

  def test_refusals_fall_back_to_no_token(self):
    refused = {"error": "invalid_grant", "error_description": "No service account trusts this job (GitHub Actions: repository a/b)."}
    server = FakeServer({('POST', '/api/v1/auth/token-exchange'): [response(403, refused)]})
    with mock.patch.dict(os.environ, {'QABOARD_ID_TOKEN': 'the.id.token'}):
      found, stderr = self.resolve(server)
      self.assertEqual(found, (None, None))
      self.assertIn("QA-Board refused the CI job's ID token: No service account trusts this job", stderr)
      self.assertNotIn('the.id.token', stderr)
      # the processes it starts don't try again
      from qaboard import credentials
      credentials._exchanged.clear()
      self.assertEqual(self.resolve(server), ((None, None), ''))
    self.assertEqual(len(server.calls), 1)

  def test_unreachable_server(self):
    with mock.patch.dict(os.environ, {'QABOARD_ID_TOKEN': 'the.id.token'}), \
         mock.patch('requests.Session.request', side_effect=requests.ConnectionError('refused')), redirect_stderr(io.StringIO()) as stderr:
      self.assertEqual(self.auth.resolve_token(SERVER), (None, None))
    self.assertIn("Could not exchange the CI job's ID token", stderr.getvalue())


class TestLogin(AuthTestCase):
  def device_server(self, *token_responses):
    return FakeServer({
      ('POST', '/api/v1/auth/device/code'): [response(200, DEVICE_CODE)],
      ('POST', '/api/v1/auth/device/token'): list(token_responses),
      ('GET', '/api/v1/user/me/'): [response(200, ME)],
    })

  def test_device_flow(self):
    server = self.device_server(
      response(400, {"error": "authorization_pending"}),
      response(400, {"error": "slow_down"}),
      response(400, {"error": "authorization_pending"}),
      response(200, APPROVED),
    )
    with mock.patch('webbrowser.open') as open_browser, mock.patch('socket.gethostname', return_value='host-12'):
      result = self.qa_auth('login', '--server', SERVER, '--no-browser', server=server)
    self.assertEqual(result.exit_code, 0, result.output)
    open_browser.assert_not_called()
    self.assertIn('WDJB-MJHT', result.output)
    self.assertIn(f'open {SERVER}/device and enter the code', result.output)
    self.assertIn(f'{SERVER}/device?code=WDJB-MJHT', result.output)
    self.assertIn(f'Signed in to {SERVER} as alice.', result.output)
    self.assertIn('Waiting for you to approve the sign-in', result.output)
    # slow_down adds 5s to the interval
    self.assertEqual(result.sleeps, [5, 5, 10, 10])
    method, path, headers, body = server.calls[0]
    self.assertEqual(body, {"client_name": "qa CLI on host-12", "hostname": "host-12"})
    self.assertNotIn('Authorization', headers)
    self.assertEqual({tuple(c[3].items()) for c in server.calls if c[1].endswith('/device/token')}, {(('device_code', 'the-device-code'),)})
    me_call = server.calls[-1]
    self.assertEqual((me_call[1], me_call[2]['Authorization']), ('/api/v1/user/me/', 'Bearer qab_pat_new'))
    login = self.hosts()[SERVER]
    self.assertEqual((login['user'], login['token'], login['token_id'], login['minted_by']), ('alice', 'qab_pat_new', 12, 'device'))
    self.assertEqual(login['token_public_id'], 'tokenpublicidqqq')

  def test_server_as_argument(self):
    """`qa auth login https://...`, like the docs and qa's messages say"""
    result = self.qa_auth('login', SERVER, '--no-browser', server=self.device_server(response(200, APPROVED)))
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertIn(f'Signed in to {SERVER} as alice.', result.output)
    self.assertEqual(self.hosts()[SERVER]['token'], 'qab_pat_new')
    # the same server twice is fine, two are not
    self.assertEqual(self.qa_auth('login', SERVER, '--server', f'{SERVER}/', '--no-browser', server=self.device_server(response(200, APPROVED))).exit_code, 0)
    result = self.qa_auth('login', SERVER, '--server', 'https://other.example', '--no-browser')
    self.assertEqual(result.exit_code, 2)
    self.assertIn('Two servers', result.output)

  def test_denied(self):
    result = self.qa_auth('login', '--server', SERVER, '--no-browser', server=self.device_server(
      response(400, {"error": "authorization_pending"}),
      response(400, {"error": "access_denied", "error_description": "The user denied the request"}),
    ))
    self.assertEqual(result.exit_code, 1)
    self.assertIn('The sign-in was denied in the browser.', result.output)
    self.assertFalse(self.hosts_path.exists())

  def test_expired(self):
    server = self.device_server(response(400, {"error": "expired_token"}))
    result = self.qa_auth('login', '--server', SERVER, '--no-browser', server=server)
    self.assertEqual(result.exit_code, 1)
    self.assertIn('The code expired before the sign-in was approved. Run `qa auth login` again.', result.output)
    self.assertFalse(self.hosts_path.exists())
    # after an hour of new codes
    self.assertEqual(server.paths('POST').count('/api/v1/auth/device/code'), 4)

  def test_expired_codes_are_renewed(self):
    """Signing up and confirming an email can take longer than a code lasts: qa shows a new one, the browser isn't opened again"""
    server = self.device_server(response(400, {"error": "authorization_pending"}), response(400, {"error": "expired_token"}), response(200, APPROVED))
    with mock.patch('webbrowser.open', return_value=True) as open_browser, mock.patch.object(self.auth, 'can_open_browser', return_value=True):
      result = self.qa_auth('login', '--server', SERVER, server=server)
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertEqual(server.paths('POST').count('/api/v1/auth/device/code'), 2)
    self.assertIn("The code expired before the sign-in was approved. Here is a new one: type it in the browser's page.", result.output)
    self.assertEqual(result.output.count('Your one-time code: WDJB-MJHT'), 2)
    open_browser.assert_called_once()
    self.assertEqual(self.hosts()[SERVER]['token'], 'qab_pat_new')

  def test_ctrl_c(self):
    server = self.device_server(response(400, {"error": "authorization_pending"}))
    with mock.patch('requests.Session.request', server), mock.patch('time.sleep', side_effect=KeyboardInterrupt):
      result = CliRunner().invoke(self.auth.auth, ['login', '--server', SERVER, '--no-browser'])
    self.assertEqual(result.exit_code, 130)
    self.assertIn('The sign-in was cancelled.', result.output)
    self.assertFalse(self.hosts_path.exists())

  def test_old_server(self):
    result = self.qa_auth('login', '--server', SERVER, '--no-browser')
    self.assertEqual(result.exit_code, 1)
    self.assertIn("doesn't support `qa auth login` yet", result.output)

  def test_browser(self):
    with mock.patch('webbrowser.open', return_value=True) as open_browser, mock.patch.object(self.auth, 'can_open_browser', return_value=True):
      result = self.qa_auth('login', '--server', SERVER, server=self.device_server(response(200, APPROVED)))
    self.assertEqual(result.exit_code, 0, result.output)
    open_browser.assert_called_once_with(f'{SERVER}/device?code=WDJB-MJHT')

  def test_can_open_browser(self):
    can_open_browser = self.auth.can_open_browser
    with mock.patch.dict(os.environ, {'SSH_CONNECTION': '10.0.0.1 1234 10.0.0.2 22', 'DISPLAY': ':0'}):
      self.assertFalse(can_open_browser())
    with mock.patch.dict(os.environ, {'SSH_TTY': '/dev/pts/1'}), mock.patch('sys.platform', 'darwin'):
      self.assertFalse(can_open_browser())
    for var in ('SSH_CONNECTION', 'SSH_CLIENT', 'SSH_TTY', 'DISPLAY', 'WAYLAND_DISPLAY'):
      os.environ.pop(var, None)
    with mock.patch('sys.platform', 'linux'), mock.patch('os.name', 'posix'):
      self.assertFalse(can_open_browser())
      with mock.patch.dict(os.environ, {'WAYLAND_DISPLAY': 'wayland-0'}):
        self.assertTrue(can_open_browser())
    with mock.patch('sys.platform', 'darwin'):
      self.assertTrue(can_open_browser())

  def test_with_token(self):
    server = FakeServer({('GET', '/api/v1/user/me/'): [response(200, ME)]})
    result = self.qa_auth('login', '--server', 'qa.test', '--with-token', input='  qab_pat_pasted\n', server=server)
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertEqual(server.calls[0][2]['Authorization'], 'Bearer qab_pat_pasted')
    login = self.hosts()[SERVER]
    self.assertEqual((login['user'], login['token'], login['token_id'], login['minted_by']), ('alice', 'qab_pat_pasted', 12, 'with-token'))

  def test_with_a_rejected_token(self):
    server = FakeServer({('GET', '/api/v1/user/me/'): [response(401, {"error": "This token was revoked.", "reason": "token_revoked"})]})
    result = self.qa_auth('login', '--server', SERVER, '--with-token', input='qab_pat_revoked\n', server=server)
    self.assertEqual(result.exit_code, 1)
    self.assertIn('error: The token was not accepted: This token was revoked.\nhint: Create a new token in Settings → Access tokens.', result.output)
    self.assertFalse(self.hosts_path.exists())
    # older servers ignore unknown tokens
    server = FakeServer({('GET', '/api/v1/user/me/'): [response(200, {"is_authenticated": False})]})
    result = self.qa_auth('login', '--server', SERVER, '--with-token', input='qab_pat_unknown\n', server=server)
    self.assertEqual(result.exit_code, 1)
    self.assertIn('QA-Board did not accept the token.', result.output)

  def test_in_ci(self):
    server = FakeServer({('GET', '/api/v1/user/me/'): [response(200, ME)]})
    with mock.patch('qaboard.config.is_ci', True):
      result = self.qa_auth('login', '--server', SERVER, server=server)
      self.assertEqual(result.exit_code, 1)
      self.assertIn('error: qa auth login needs a browser.\nhint: In CI, set QABOARD_TOKEN (Settings → Access tokens).', result.output)
      self.assertEqual(server.calls, [])
      result = self.qa_auth('login', '--server', SERVER, '--with-token', input='qab_pat_pasted', server=server)
      self.assertEqual(result.exit_code, 0, result.output)
    # over SSH (no display) the device flow works
    with mock.patch.dict(os.environ, {'SSH_CONNECTION': '10.0.0.1 1234 10.0.0.2 22'}):
      result = self.qa_auth('login', '--server', SERVER, server=self.device_server(response(200, APPROVED)))
    self.assertEqual(result.exit_code, 0, result.output)

  def test_login_again_revokes_the_previous_token(self):
    self.save({'user': 'alice', 'token': 'qab_pat_old', 'token_id': 7, 'minted_by': 'device'})
    server = self.device_server(response(200, APPROVED))
    server.routes[('DELETE', '/api/v1/user/tokens/7')] = [response(200, {"id": 7, "status": "revoked"})]
    result = self.qa_auth('login', '--server', SERVER, '--no-browser', server=server)
    self.assertEqual(result.exit_code, 0, result.output)
    delete = [c for c in server.calls if c[0] == 'DELETE']
    self.assertEqual([(c[1], c[2]['Authorization']) for c in delete], [('/api/v1/user/tokens/7', 'Bearer qab_pat_old')])
    self.assertIn('Revoked the token of your previous sign-in.', result.output)
    self.assertEqual(self.hosts()[SERVER]['token'], 'qab_pat_new')
    # tokens given with --with-token may be used elsewhere
    self.save({'user': 'alice', 'token': 'qab_pat_given', 'token_id': 8, 'minted_by': 'with-token'})
    server = self.device_server(response(200, APPROVED))
    result = self.qa_auth('login', '--server', SERVER, '--no-browser', server=server)
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertEqual(server.paths('DELETE'), [])

  def test_server_without_scheme(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12}, url='https://qa.test')
    server = FakeServer({('GET', '/api/v1/user/me/'): [response(200, ME)]})
    result = self.qa_auth('status', '--server', 'qa.test', server=server)
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertEqual(server.urls, ['https://qa.test/api/v1/user/me/'])
    self.assertIn('QA-Board server: https://qa.test (from --server)', result.output)

  def test_with_no_token(self):
    result = self.qa_auth('login', '--server', SERVER, '--with-token', input='\n')
    self.assertEqual(result.exit_code, 1)
    self.assertIn('No token was given on stdin', result.output)

  def test_env_token_wins(self):
    server = FakeServer({('GET', '/api/v1/user/me/'): [response(200, ME)]})
    with mock.patch.dict(os.environ, {'QABOARD_TOKEN': 'from-ci'}):
      result = self.qa_auth('login', '--server', SERVER, '--with-token', input='qab_pat_pasted', server=server)
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertIn('$QABOARD_TOKEN is set: qa uses it instead of this sign-in', result.output)


class TestAdminLogin(AuthTestCase):
  """`qa auth login --scope admin`: a short-lived token for `qa api`, next to the sign-in"""
  APPROVED_ADMIN = {**APPROVED, "access_token": "qab_pat_admin", "token_id": 40, "scopes": ["read", "ingest", "act", "admin"],
                    "expires_at": "2099-01-02T03:04:05Z"}
  ME_ADMIN = {**ME, "token": {**ME["token"], "id": 40, "scopes": ["read", "ingest", "act", "admin"], "expires_at": "2099-01-02T03:04:05Z"}}

  def server(self, approved=None, me=None):
    return FakeServer({
      ('POST', '/api/v1/auth/device/code'): [response(200, DEVICE_CODE)],
      ('POST', '/api/v1/auth/device/token'): [response(200, approved or self.APPROVED_ADMIN)],
      ('GET', '/api/v1/user/me/'): [response(200, me or self.ME_ADMIN)],
      ('DELETE', '/api/v1/user/tokens/40'): [response(200, {"id": 40, "status": "revoked"})],
      ('DELETE', '/api/v1/user/tokens/12'): [response(200, {"id": 12, "status": "revoked"})],
    })

  def test_login_keeps_the_sign_in(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12, 'minted_by': 'device'})
    server = self.server()
    result = self.qa_auth('login', '--server', SERVER, '--no-browser', '--scope', 'admin', server=server)
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertIn('an admin of the server must approve it', result.output)
    self.assertIn('with the "admin" scope, until', result.output)
    self.assertEqual(server.calls[0][3]["scopes"], ["read", "ingest", "act", "admin"])
    login = self.hosts()[SERVER]
    # the sign-in is kept, not revoked
    self.assertEqual(login['token'], 'qab_pat_saved')
    self.assertNotIn('DELETE', [c[0] for c in server.calls])
    self.assertEqual((login['admin']['token'], login['admin']['token_id'], login['admin']['expires_at']), ('qab_pat_admin', 40, '2099-01-02T03:04:05Z'))
    from qaboard.auth import api_token
    from qaboard.credentials import resolve_token
    self.assertEqual(api_token(SERVER), ('qab_pat_admin', 'hosts.yaml (admin)'))
    self.assertEqual(resolve_token(SERVER), ('qab_pat_saved', 'hosts.yaml'))

  def test_a_new_sign_in_keeps_the_admin_one(self):
    # else its token, still valid, would be lost without being revoked
    admin = {'user': 'alice', 'token': 'qab_pat_admin', 'token_id': 40, 'minted_by': 'device', 'expires_at': '2099-01-02T03:04:05Z'}
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12, 'admin': admin})
    from qaboard.credentials import save_login
    save_login(SERVER, user='alice', token='qab_pat_new', token_id=13, minted_by='device')
    login = self.hosts()[SERVER]
    self.assertEqual((login['token'], login['admin']), ('qab_pat_new', admin))

  def test_expired_admin_sign_ins_are_not_used(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12,
               'admin': {'user': 'alice', 'token': 'qab_pat_admin', 'token_id': 40, 'expires_at': '2020-01-01T00:00:00Z'}})
    from qaboard.auth import api_token
    self.assertEqual(api_token(SERVER), ('qab_pat_saved', 'hosts.yaml'))

  def test_env_tokens_win(self):
    self.save({'admin': {'user': 'alice', 'token': 'qab_pat_admin', 'token_id': 40}})
    from qaboard.auth import api_token
    with mock.patch.dict(os.environ, {'QABOARD_TOKEN': 'qab_pat_env'}):
      self.assertEqual(api_token(SERVER), ('qab_pat_env', 'QABOARD_TOKEN'))

  def test_old_servers_ignore_the_scope(self):
    server = self.server(approved=APPROVED, me=ME)
    result = self.qa_auth('login', '--server', SERVER, '--no-browser', '--scope', 'admin', server=server)
    self.assertNotEqual(result.exit_code, 0)
    self.assertIn("doesn't give the \"admin\" scope", result.output)
    self.assertIn('--with-token --scope admin', result.output)
    self.assertEqual(self.hosts(), {})

  def test_with_a_token_without_the_scope(self):
    result = self.qa_auth('login', '--server', SERVER, '--with-token', '--scope', 'admin', input='qab_pat_x\n', server=self.server(me=ME))
    self.assertNotEqual(result.exit_code, 0)
    self.assertIn("doesn't have the \"admin\" scope", result.output)

  def test_logout_admin_only(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12, 'minted_by': 'device',
               'admin': {'user': 'alice', 'token': 'qab_pat_admin', 'token_id': 40, 'minted_by': 'device'}})
    server = self.server()
    result = self.qa_auth('logout', '--server', SERVER, '--admin', server=server)
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertEqual([(c[0], c[1], c[2]['Authorization']) for c in server.calls], [('DELETE', '/api/v1/user/tokens/40', 'Bearer qab_pat_admin')])
    self.assertEqual(self.hosts()[SERVER]['token'], 'qab_pat_saved')
    self.assertNotIn('admin', self.hosts()[SERVER])

  def test_logout_revokes_both(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12, 'minted_by': 'device',
               'admin': {'user': 'alice', 'token': 'qab_pat_admin', 'token_id': 40, 'minted_by': 'device'}})
    server = self.server()
    result = self.qa_auth('logout', '--server', SERVER, server=server)
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertEqual(sorted(c[1] for c in server.calls), ['/api/v1/user/tokens/12', '/api/v1/user/tokens/40'])
    self.assertEqual(self.hosts(), {})

  def test_status(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12,
               'admin': {'user': 'alice', 'token': 'qab_pat_admin', 'token_id': 40, 'expires_at': '2099-01-02T03:04:05Z'}})
    server = FakeServer({('GET', '/api/v1/user/me/'): [response(200, ME)]})
    result = self.qa_auth('status', '--server', SERVER, server=server)
    self.assertIn('Admin sign-in (`qa api`): alice, until', result.output)
    result = self.qa_auth('status', '--server', SERVER, '--json', server=server)
    self.assertEqual(json.loads(result.stdout)["admin"], {"user": "alice", "expires_at": "2099-01-02T03:04:05Z", "expired": False})
    result = self.qa_auth('token', '--server', SERVER, '--admin')
    self.assertEqual(result.stdout.strip(), 'qab_pat_admin')


class TestStatusLogoutToken(AuthTestCase):
  def test_status(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12})
    server = FakeServer({('GET', '/api/v1/user/me/'): [response(200, ME)]})
    result = self.qa_auth('status', '--server', SERVER, server=server)
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertEqual(server.calls[0][2]['Authorization'], 'Bearer qab_pat_saved')
    for line in [f'QA-Board server: {SERVER} (from --server)', f'Token from: {self.hosts_path}', 'Signed in as: alice (Alice Doe)',
                 'Token: qa CLI on host-12 (qab_pat_Xk3f...)', 'Scopes: read, ingest, act', 'Expires: never']:
      self.assertIn(line, result.output)

  def test_status_with_an_env_token(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12})
    server = FakeServer({('GET', '/api/v1/user/me/'): [response(200, {**ME, 'token': None})]})
    with mock.patch.dict(os.environ, {'QA_TOKEN': 'legacy-env'}):
      result = self.qa_auth('status', '--server', SERVER, server=server)
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertEqual(server.calls[0][2]['Authorization'], 'Bearer legacy-env')
    self.assertIn('Token from: the QA_TOKEN environment variable', result.output)
    self.assertIn('Token details: not available', result.output)
    self.assertIn('is not used', result.output)

  def test_status_expiry(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12})
    two_hours_ago = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=2, minutes=5)).isoformat()
    me = {**ME, 'token': {**ME['token'], 'idle_expiry_days': 180, 'last_used_at': two_hours_ago}}
    result = self.qa_auth('status', '--server', SERVER, server=FakeServer({('GET', '/api/v1/user/me/'): [response(200, me)]}))
    self.assertIn('Expires: after 180 days without use (last used 2 hours ago)', result.output)
    me['token'].update(expires_at='2026-12-01T10:00:00Z', last_used_at=None)
    result = self.qa_auth('status', '--server', SERVER, server=FakeServer({('GET', '/api/v1/user/me/'): [response(200, me)]}))
    local = datetime.datetime(2026, 12, 1, 10, tzinfo=datetime.UTC).astimezone().strftime('%Y-%m-%d %H:%M')
    self.assertIn(f'Expires: {local}, or after 180 days without use (not used yet)', result.output)

  def test_time_ago(self):
    now = datetime.datetime(2026, 10, 20, 12, tzinfo=datetime.UTC)
    ago = lambda **kwargs: self.auth.time_ago(now - datetime.timedelta(**kwargs), now)
    self.assertEqual([ago(seconds=10), ago(minutes=1), ago(minutes=59), ago(hours=1), ago(hours=47), ago(days=3)],
                     ['just now', '1 minute ago', '59 minutes ago', '1 hour ago', '47 hours ago', '3 days ago'])

  def test_status_not_logged_in(self):
    result = self.qa_auth('status', '--server', SERVER)
    self.assertEqual(result.exit_code, 1)
    self.assertIn(f'error: Not signed in to {SERVER}.\nhint: Run `qa auth login --server {SERVER}`.', result.output)
    self.assertNotIn('other servers', result.output)

  def test_status_with_several_servers(self):
    self.auth.save_login('https://qa.example', user='alice', token='qab_pat_example')
    self.auth.save_login('http://qa-staging:5151', user='alice.d', token='qab_pat_staging')
    with mock.patch.multiple('qaboard.api', qaboard_url='http://localhost:5151', api_prefix='http://localhost:5151/api/v1', qaboard_url_source=None):
      result = self.qa_auth('status')
    self.assertEqual(result.exit_code, 1)
    self.assertIn('QA-Board server: http://localhost:5151 (the default: QABOARD_URL is not set)', result.output)
    self.assertIn('error: Not signed in to http://localhost:5151.', result.output)
    self.assertIn('hint: Run `qa auth login`.', result.output)
    self.assertIn('hint: You are signed in to other servers:\n', result.output)
    lines = [line.strip() for line in result.output.splitlines()]
    self.assertIn('https://qa.example as alice', lines)
    self.assertIn('http://qa-staging:5151 as alice.d', lines)
    self.assertIn('To use one, set QABOARD_URL to it, or add e.g. --server http', result.output)

  def test_status_rejected(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12})
    server = FakeServer({('GET', '/api/v1/user/me/'): [response(401, {"error": "This token expired on 2026-09-01.", "reason": "token_expired"})]})
    result = self.qa_auth('status', '--server', SERVER, server=server)
    self.assertEqual(result.exit_code, 1)
    self.assertIn('error: The token was not accepted: This token expired on 2026-09-01.\nhint: Run `qa auth login` to sign in again.', result.output)

  def test_status_rejected_in_ci(self):
    server = FakeServer({('GET', '/api/v1/user/me/'): [response(401, {"error": "This token expired after 180 days without use.", "reason": "token_idle_expired"})]})
    with mock.patch.dict(os.environ, {'QABOARD_TOKEN': 'from-ci'}), mock.patch('qaboard.config.is_ci', True):
      result = self.qa_auth('status', '--server', SERVER, server=server)
    self.assertEqual(result.exit_code, 1)
    self.assertIn('This token expired after 180 days without use.\nhint: Replace $QABOARD_TOKEN with a valid token (Settings → Access tokens).', result.output)
    self.assertNotIn('qa auth login', result.output)

  def test_status_with_a_legacy_token(self):
    with mock.patch.dict('qaboard.credentials.user_secrets', {'QA_TOKEN': 'legacy'}):
      result = self.qa_auth('status', '--server', SERVER, server=FakeServer({('GET', '/api/v1/user/me/'): [response(200, ME)]}))
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertIn('Older way: run `qa auth login`, then remove QA_TOKEN from', result.output)

  def test_status_wrong_url(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12})
    result = self.qa_auth('status', '--server', SERVER)
    self.assertEqual(result.exit_code, 1)
    self.assertIn(f'Could not check the token: {SERVER}/api/v1/user/me/ answered 404: Not found. Is the --server URL right?', result.output)
    self.assertNotIn('not accepted', result.output)
    page = '<html><head><title>Welcome to nginx!</title></head><body>' + 'x' * 5000 + '</body></html>'
    for status in (200, 401):
      server = FakeServer({('GET', '/api/v1/user/me/'): [response(status, text=page)]})
      with mock.patch.multiple('qaboard.api', qaboard_url=SERVER, api_prefix=f'{SERVER}/api/v1', qaboard_url_source='$QABOARD_URL'):
        result = self.qa_auth('status', server=server)
      self.assertEqual(result.exit_code, 1)
      self.assertIn(f"answered {status} (a web page: Welcome to nginx!), not QA-Board's API. Is QABOARD_URL right?", result.output)
      self.assertNotIn('x' * 100, result.output)  # not the page (temporary paths can have "xxx")
      self.assertNotIn('not accepted', result.output)

  def test_status_json(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12})
    result = self.qa_auth('status', '--server', SERVER, '--json', server=FakeServer({('GET', '/api/v1/user/me/'): [response(200, ME)]}))
    self.assertEqual(result.exit_code, 0, result.output)
    status = json.loads(result.stdout)
    self.assertEqual(status, {
      "server": SERVER, "server_from": "--server", "signed_in": True, "token_from": "hosts.yaml",
      "user": {"user_name": "alice", "full_name": "Alice Doe"},
      "token": {"name": "qa CLI on host-12", "prefix": "qab_pat_Xk3f", "scopes": ["read", "ingest", "act"], "projects": [],
                "expires_at": None, "idle_expiry_days": None, "last_used_at": None},
      "error": None, "reason": None, "fix": None, "other_logins": [], "admin": None,
    })

  def test_status_json_not_signed_in(self):
    self.auth.save_login('https://qa.example', user='alice', token='qab_pat_example')
    result = self.qa_auth('status', '--server', SERVER, '--json')
    self.assertEqual(result.exit_code, 1)
    status = json.loads(result.stdout)
    self.assertFalse(status['signed_in'])
    self.assertEqual(status['error'], f'Not signed in to {SERVER}.')
    self.assertEqual(status['fix'], f'Run `qa auth login --server {SERVER}`.')
    self.assertEqual(status['other_logins'], [{"server": "https://qa.example", "user": "alice"}])

  def test_status_json_rejected(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12})
    server = FakeServer({('GET', '/api/v1/user/me/'): [response(401, {"error": "This token expired on 2026-09-01.", "reason": "token_expired"})]})
    result = self.qa_auth('status', '--server', SERVER, '--json', server=server)
    self.assertEqual(result.exit_code, 1)
    status = json.loads(result.stdout)
    self.assertEqual((status['signed_in'], status['error'], status['reason']), (False, 'This token expired on 2026-09-01.', 'token_expired'))
    self.assertEqual(status['fix'], 'Run `qa auth login` to sign in again.')

  def test_status_server_down(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12})
    refused = requests.ConnectionError("HTTPConnectionPool(host='qa.test', port=80): Max retries exceeded (Caused by NewConnectionError(...: [Errno 111] Connection refused'))")
    with mock.patch('requests.Session.request', side_effect=refused):
      result = CliRunner().invoke(self.auth.auth, ['status', '--server', SERVER])
    self.assertEqual(result.exit_code, 1)
    self.assertIn(f'Could not reach QA-Board at {SERVER} (connection refused). Check --server.', result.output)
    with mock.patch('requests.Session.request', side_effect=requests.ConnectTimeout('timed out')), \
         mock.patch.multiple('qaboard.api', qaboard_url=SERVER, api_prefix=f'{SERVER}/api/v1', qaboard_url_source='$QABOARD_URL'):
      result = CliRunner().invoke(self.auth.auth, ['status'])
    self.assertIn(f'Could not reach QA-Board at {SERVER} (timed out). Check QABOARD_URL or --server.', result.output)

  def test_logout(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12, 'minted_by': 'device'})
    server = FakeServer({('DELETE', '/api/v1/user/tokens/12'): [response(200, {"id": 12, "status": "revoked"})]})
    result = self.qa_auth('logout', '--server', SERVER, server=server)
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertEqual(server.calls[0][2]['Authorization'], 'Bearer qab_pat_saved')
    self.assertIn('Revoked the token on the server.', result.output)
    self.assertIn(f'Signed out of {SERVER}.', result.output)
    self.assertEqual(self.hosts(), {})

  def test_logout_names_the_token_by_its_public_id(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12, 'token_public_id': 'tokenpublicidqqq', 'minted_by': 'device'})
    server = FakeServer({('DELETE', '/api/v1/user/tokens/tokenpublicidqqq'): [response(200, {"id": 12, "status": "revoked"})]})
    result = self.qa_auth('logout', '--server', SERVER, server=server)
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertEqual(server.paths('DELETE'), ['/api/v1/user/tokens/tokenpublicidqqq'])
    self.assertIn('Revoked the token on the server.', result.output)
    # a server rolled back to a version without public ids: its integer id
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12, 'token_public_id': 'tokenpublicidqqq', 'minted_by': 'device'})
    server = FakeServer({('DELETE', '/api/v1/user/tokens/12'): [response(200, {"id": 12, "status": "revoked"})]})
    result = self.qa_auth('logout', '--server', SERVER, server=server)
    self.assertEqual(server.paths('DELETE'), ['/api/v1/user/tokens/tokenpublicidqqq', '/api/v1/user/tokens/12'])
    self.assertIn('Revoked the token on the server.', result.output)

  def test_logout_of_a_token_qa_did_not_create(self):
    # --with-token, or older hosts.yaml that don't say
    for login in [{'minted_by': 'with-token'}, {}]:
      self.save({'user': 'alice', 'token': 'qab_pat_given', 'token_id': 12, **login})
      server = FakeServer({('DELETE', '/api/v1/user/tokens/12'): [response(200, {"id": 12, "status": "revoked"})]})
      result = self.qa_auth('logout', '--server', SERVER, server=server)
      self.assertEqual(result.exit_code, 0, result.output)
      self.assertEqual(server.calls, [])
      self.assertIn('Forgot the token. It still works: revoke it in Settings → Access tokens if you no longer need it.', result.output)
      self.assertIn(f'Signed out of {SERVER}.', result.output)
      self.assertEqual(self.hosts(), {})
    self.save({'user': 'alice', 'token': 'qab_pat_given', 'token_id': 12, 'minted_by': 'with-token'})
    server = FakeServer({('DELETE', '/api/v1/user/tokens/12'): [response(200, {"id": 12, "status": "revoked"})]})
    result = self.qa_auth('logout', '--revoke', '--server', SERVER, server=server)
    self.assertEqual(server.paths('DELETE'), ['/api/v1/user/tokens/12'])
    self.assertIn('Revoked the token on the server.', result.output)
    self.assertNotIn('Forgot', result.output)

  def test_logout_of_a_token_already_revoked(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12, 'minted_by': 'device'})
    server = FakeServer({('DELETE', '/api/v1/user/tokens/12'): [response(401, {"error": "This token was revoked.", "reason": "token_revoked"})]})
    result = self.qa_auth('logout', '--server', SERVER, server=server)
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertIn('The token could already not be used: This token was revoked.', result.output)
    self.assertNotIn('Revoked the token on the server.', result.output)

  def test_logout_when_revoking_fails(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12, 'minted_by': 'device'})
    self.auth.save_login('https://other.example', user='bob', token='qab_pat_other')
    server = FakeServer({('DELETE', '/api/v1/user/tokens/12'): [response(500, {"error": "Internal error"})]})
    result = self.qa_auth('logout', '--server', SERVER, server=server)
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertIn('warning: Could not revoke the token on the server (500: Internal error).\nhint: Revoke it in Settings → Access tokens.', result.output)
    self.assertEqual(list(self.hosts()), ['https://other.example'])
    with mock.patch('requests.Session.request', side_effect=requests.ConnectionError('unreachable')):
      result = CliRunner().invoke(self.auth.auth, ['logout', '--revoke', '--server', 'https://other.example'])
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertIn("qa doesn't know the token's id", result.output)
    self.assertEqual(self.hosts(), {})

  def test_logout_with_an_env_token(self):
    with mock.patch.dict(os.environ, {'QABOARD_TOKEN': 'from-ci'}):
      result = self.qa_auth('logout', '--server', SERVER)
    self.assertEqual(result.exit_code, 1)
    self.assertIn("The token comes from $QABOARD_TOKEN: `qa auth logout` can't remove it.", result.output)
    result = self.qa_auth('logout', '--server', SERVER)
    self.assertEqual(result.exit_code, 1)
    self.assertIn(f'Not signed in to {SERVER}.', result.output)

  def test_token(self):
    result = self.qa_auth('token', '--server', SERVER)
    self.assertEqual(result.exit_code, 1)
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12})
    result = self.qa_auth('token', '--server', SERVER)
    self.assertEqual((result.exit_code, result.stdout), (0, 'qab_pat_saved\n'))

  def test_qa_auth_needs_no_project(self):
    from qaboard.qa import qa
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12})
    previous_cwd = os.getcwd()
    try:
      os.chdir(self.dir)
      result = CliRunner().invoke(qa, ['auth', 'token', '--server', SERVER], obj={})
    finally:
      os.chdir(previous_cwd)
    self.assertEqual((result.exit_code, result.stdout), (0, 'qab_pat_saved\n'))

  def test_qa_auth_with_a_broken_qaboard_yaml(self):
    import sys
    import subprocess
    env = {k: v for k, v in os.environ.items() if k not in ('CI', 'GIT_COMMIT')}
    for content in ['project:\n  name: [broken\n', 'project:\n  name: no-url\n', 'just a string']:
      (self.dir / 'qaboard.yaml').write_text(content)
      process = subprocess.run([sys.executable, '-m', 'qaboard', 'auth', 'token', '--server', SERVER],
                               cwd=self.dir, env=env, capture_output=True, text=True)
      self.assertEqual(process.returncode, 1, process.stderr)
      self.assertIn(f'Not signed in to {SERVER}', process.stderr)
      self.assertNotIn('Traceback', process.stderr)


class TestIngestMessages(AuthTestCase):
  def setUp(self):
    super().setUp()
    # e.g. the servers that answered
    from qaboard._testing import reset_process_state
    reset_process_state()
    self.addCleanup(reset_process_state)
    for patcher in [
      mock.patch('qaboard.api.qa_token', None),
      mock.patch('qaboard.api.qa_token_source', None),
      mock.patch('qaboard.api.qaboard_url', SERVER),
      mock.patch('qaboard.config.project', Path('group/repo')),
    ]:
      patcher.start()
      self.addCleanup(patcher.stop)

  def notify(self, r, object_type='output'):
    from qaboard.api import notify_qa_database
    stderr = io.StringIO()
    with mock.patch('requests.Session.post', **({'side_effect': r} if isinstance(r, Exception) else {'return_value': r})) as post, redirect_stderr(stderr):
      result = notify_qa_database(object_type=object_type, share=True, batch_label='default', user='alice')
    self.assertIsNotNone(post.call_args.kwargs.get('timeout'))
    return result, stderr.getvalue()

  def exit_if_results_refused(self):
    from qaboard.api import exit_if_results_refused
    stderr = io.StringIO()
    with redirect_stderr(stderr):
      try:
        exit_if_results_refused()
      except SystemExit as e:
        return e.code, stderr.getvalue()
    return None, stderr.getvalue()

  def test_expired_token(self):
    with mock.patch('qaboard.api.qa_token_source', 'hosts.yaml'):
      result, stderr = self.notify(response(401, {"error": "This token expired on 2026-09-01.", "reason": "token_expired"}))
    self.assertIsNone(result)
    self.assertEqual(stderr, 'warning: QA-Board refused the results: This token expired on 2026-09-01.\n'
                             'hint: Run `qa auth login` to sign in again.\n')
    # outside CI, it's only a warning
    self.assertEqual(self.exit_if_results_refused(), (None, ''))

  def test_reading_runs(self):
    """qa batch looks up the runs it may skip: refusals are errors, network errors and missing commits aren't"""
    from qaboard.api import batch_info, ResultsUnreadable
    with mock.patch('requests.get', return_value=response(401, {"error": "Sign in to do this.", "reason": "sign_in_required"})):
      with self.assertRaises(ResultsUnreadable) as raised:
        batch_info('abc', 'default', project='group/repo', metrics=['none'], ignore_errors=True)
    self.assertEqual(raised.exception.response.status_code, 401)
    with mock.patch('requests.get', return_value=response(404, {"error": "Not found"})):
      self.assertEqual(batch_info('abc', 'default', project='group/repo', metrics=['none'], ignore_errors=True), {})

  def test_expired_env_token(self):
    with mock.patch('qaboard.api.qa_token_source', 'QABOARD_TOKEN'):
      _, stderr = self.notify(response(401, {"error": "This token was revoked.", "reason": "token_revoked"}))
    self.assertIn('Replace $QABOARD_TOKEN with a valid token (Settings → Access tokens).', stderr)
    self.assertNotIn('qa auth login', stderr)

  def test_fixes(self):
    cases = [
      ({"error": "This server only accepts results sent with a token.", "reason": "ingest_token_required"}, 403, 'Run `qa auth login`.'),
      ({"error": "This token can't access group/repo.", "reason": "token_project"}, 403, 'Create a token for group/repo in Settings → Access tokens.'),
      ({"error": "This token can't do this: it needs the \"act\" scope.", "reason": "missing_scope", "required": "act"}, 403,
       'Create a token with the "act" scope in Settings → Access tokens, then sign in with it: `qa auth login --with-token`.'),
      ({"error": "Tokens in URLs are only accepted to read: send it in the Authorization header.", "reason": "token_in_url"}, 401, None),
      ({"error": "You need the developer role to send results to group/repo: you're a viewer.", "reason": "missing_role", "required": "developer",
        "project": "group/repo", "owners": [{"type": "user", "id": 1, "name": "alice"}]}, 403,
       'Ask an owner (alice) of group/repo for the developer role, or request it: http://qa.test/group/repo/access.'),
    ]
    for body, status, fix in cases:
      os.environ.pop('QA_AUTH_WARNING_SHOWN', None)
      with self.subTest(body['reason']), mock.patch('qaboard.auth._warnings_shown', set()):
        _, stderr = self.notify(response(status, body))
        lines = stderr.splitlines()
        self.assertEqual(lines[0], f"warning: QA-Board refused the results: {body['error']}")
        self.assertEqual(lines[1:], [f"hint: {fix}"] if fix else [])

  def test_in_ci(self):
    with mock.patch('qaboard.config.is_ci', True):
      _, stderr = self.notify(response(401, {"error": "This token expired on 2026-09-01.", "reason": "token_expired"}), object_type='batch')
      # what to do is said once, at the end
      self.assertEqual(stderr, 'warning: QA-Board refused the results: This token expired on 2026-09-01.\n')
      code, stderr = self.exit_if_results_refused()
    self.assertEqual(code, 1)
    self.assertEqual(stderr, 'error: QA-Board refused the results (token_expired): they were not saved.\n'
                             'hint: Set QABOARD_TOKEN to a valid token with the ingest scope for group/repo.\n')

  def test_storage_refusals(self):
    """Refusals of where runs save their files: each with its own fix, failing in CI"""
    no_shared_storage = {"error": "This QA-Board server has no storage shared with runs: they send it their files. "
                                  "Set `storage: upload` in qaboard.yaml (or QA_STORAGE=upload).", "reason": "no_shared_storage"}
    # backend/uploads.py disabled_message
    uploads_disabled = {"error": "This server doesn't accept uploaded files (QABOARD_UPLOAD_ROOT is off). Save results in a storage shared with it "
                                 "(`storage` in qaboard.yaml), or ask its administrators to turn uploads on: https://samsung.github.io/qaboard/docs/backend-admin/uploads",
                        "reason": "uploads_disabled"}
    cases = [
      (no_shared_storage, {}, 'Set `storage: upload` in qaboard.yaml (or QA_STORAGE=upload): runs then send their files to the server.'),
      (no_shared_storage, {'QA_STORAGE': '/mnt/qaboard'}, 'Unset QA_STORAGE, or set QA_STORAGE=upload: runs then send their files to the server.'),
      (uploads_disabled, {}, 'Set `storage` in qaboard.yaml (or QA_STORAGE) to a folder the server reads too'),
    ]
    for body, environ, fix in cases:
      with self.subTest(body['reason'], **environ), mock.patch.dict(os.environ, environ), mock.patch('qaboard.api.results_refused', None), mock.patch('qaboard.auth._warnings_shown', set()):
        os.environ.pop('QA_AUTH_WARNING_SHOWN', None)
        if not environ:
          os.environ.pop('QA_STORAGE', None)
        result, stderr = self.notify(response(400, body))
        self.assertIsNone(result)
        lines = stderr.splitlines()
        # the server's error, but the fix it says: qa's own follows, not two
        said = "This QA-Board server has no storage shared with runs: they send it their files." if body is no_shared_storage else \
               "This server doesn't accept uploaded files (QABOARD_UPLOAD_ROOT is off)."
        self.assertEqual(lines[0], f"warning: QA-Board refused the results: {said}")
        self.assertTrue(lines[1].startswith(f"hint: {fix}"), lines)
        self.assertEqual(stderr.count('storage: upload'), 1 if body is no_shared_storage and not environ else 0, stderr)
        with mock.patch('qaboard.config.is_ci', True):
          code, stderr = self.exit_if_results_refused()
        self.assertEqual(code, 1)
        self.assertEqual(stderr.splitlines()[0], f"error: QA-Board refused the results ({body['reason']}): they were not saved.")
        self.assertTrue(stderr.splitlines()[1].startswith(f"hint: {fix}"), stderr)

  def test_in_ci_other_failures_stay_warnings(self):
    from qaboard.http_client import FINAL_RETRY_DELAYS
    # as many tries, without waiting between them
    no_wait = mock.patch('qaboard.http_client.FINAL_RETRY_DELAYS', (0.0,) * len(FINAL_RETRY_DELAYS))
    with mock.patch('qaboard.config.is_ci', True), no_wait:
      for failure in [requests.ConnectionError('Connection refused'), response(500, {"error": "Internal error"}), response(401, {"error": "You need to be logged-in to do this."})]:
        os.environ.pop('QA_AUTH_WARNING_SHOWN', None)
        with mock.patch('qaboard.auth._warnings_shown', set()):
          result, stderr = self.notify(failure)
        self.assertIsNone(result)
        if isinstance(failure, Exception):
          # in one line, without requests' long message
          self.assertEqual(stderr.splitlines()[-2], 'warning: Could not reach QA-Board at http://qa.test: connection refused. The results were not sent.')
        else:
          self.assertIn('Failed to update QA-Board', stderr)
        self.assertNotIn('Traceback', stderr)
        self.assertEqual(self.exit_if_results_refused(), (None, ''))

  def test_unreachable_is_said_once(self):
    """A run's last results are tried again: "can't reach QA-Board" is said once, not each time it tries"""
    os.environ.pop('QA_AUTH_WARNING_SHOWN', None)
    refused = requests.ConnectionError('Connection refused')
    unavailable = response(503, {})
    unavailable.close = lambda: None
    with mock.patch('qaboard.auth._warnings_shown', set()), mock.patch('qaboard.api._said_unreachable', set()), mock.patch('time.sleep'):
      _, stderr = self.notify(refused)
      self.assertEqual(stderr.splitlines(), [
        'warning: Could not reach QA-Board at http://qa.test: connection refused. The results were not sent.',
        'hint: Check that the server is up and that QABOARD_URL is right, or use `qa --offline`. `qa doctor` checks the connection.',
      ])
      # e.g. the server answers again, but is restarting: qa already said it can't reach it
      _, stderr = self.notify(unavailable)
      self.assertNotIn("trying again", stderr)
    with mock.patch('qaboard.api._said_unreachable', set()), mock.patch('time.sleep'):
      _, stderr = self.notify(unavailable)
    self.assertIn("warning: QA-Board didn't take the results (503), trying again in 1s...", stderr)
    os.environ.pop('QA_AUTH_WARNING_SHOWN', None)

  def test_once_per_batch(self):
    expired = response(401, {"error": "This token expired on 2026-09-01.", "reason": "token_expired"})
    _, stderr = self.notify(expired)
    self.assertIn('This token expired', stderr)
    _, stderr = self.notify(expired)
    self.assertEqual(stderr, '')
    # the runs `qa batch` starts inherit the environment
    self.assertEqual(os.environ.get('QA_AUTH_WARNING_SHOWN'), '1')
    with mock.patch('qaboard.auth._warnings_shown', set()):
      _, stderr = self.notify(expired)
      self.assertEqual(stderr, '')
      _, stderr = self.notify(response(200, {"id": 1}, headers={'X-QABoard-Warning': 'This run was sent without a token.'}))
      self.assertEqual(stderr, '')
    del os.environ['QA_AUTH_WARNING_SHOWN']
    with mock.patch('qaboard.auth._warnings_shown', set()):
      _, stderr = self.notify(expired)
    self.assertIn('This token expired', stderr)

  def test_older_servers(self):
    _, stderr = self.notify(response(401, {"error": "You need to be logged-in to do this."}))
    self.assertIn('Failed to update QA-Board', stderr)
    self.assertIn('401: {"error": "You need to be logged-in to do this."}', stderr)
    # no hint: older servers don't say why. (The data dump has the commit message, which can mention anything.)
    self.assertNotIn('Run `qa auth login`', stderr)
    self.assertNotIn('run `qa auth login`', stderr)

  def test_warning_header(self):
    warning = {'X-QABoard-Warning': 'This run was sent without a token: it is saved as unverified.'}
    result, stderr = self.notify(response(200, {"id": 1}, headers=warning))
    self.assertEqual(result, {"id": 1})
    self.assertEqual(stderr, 'warning: This run was sent without a token: it is saved as unverified.\n')
    # once per process
    _, stderr = self.notify(response(200, {"id": 2}, headers=warning))
    self.assertEqual(stderr, '')

  def test_nothing_to_say(self):
    # e.g. ingest.auth=off: no nudge
    _, stderr = self.notify(response(200, {"id": 1}))
    self.assertEqual(stderr, '')
    self.assertFalse((self.dir / 'config').exists())

  def test_gate_message(self):
    from qaboard.gate.command import fetch_comparison
    r = response(401, {"error": "This token expired on 2026-09-01.", "reason": "token_expired"})
    with mock.patch('requests.get', return_value=r):
      data, error = fetch_comparison(f'{SERVER}/api/v1', 'p', 'c0ffee', None, 'default', [], False, {}, True)
      self.assertEqual(error, 'This token expired on 2026-09-01. Run `qa auth login` to sign in again.')
      with mock.patch('qaboard.config.is_ci', True):
        data, error = fetch_comparison(f'{SERVER}/api/v1', 'p', 'c0ffee', None, 'default', [], False, {}, True)
      self.assertEqual(error, 'This token expired on 2026-09-01. Set QABOARD_TOKEN to a valid token (Settings → Access tokens).')


if __name__ == '__main__':
  unittest.main()
