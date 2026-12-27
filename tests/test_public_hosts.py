"""
Tests of qaboard/public_hosts.py: which URLs given by others are read, and which addresses they never reach.
"""
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from qaboard import public_hosts
from qaboard.public_hosts import Refused, TooMuch, is_public_address, read_url


class Handler(BaseHTTPRequestHandler):
  seen: list = []

  def log_message(self, *args):
    pass

  def do_GET(self):
    Handler.seen.append((self.path, dict(self.headers)))
    location = {'/moved': '/file.txt', '/loop': '/loop', '/metadata': 'http://169.254.169.254/latest/meta-data/', '/ftp': 'ftp://example.com/a'}.get(self.path)
    if location:
      self.send_response(302)
      self.send_header('Location', location)
      self.send_header('Content-Length', '0')
      return self.end_headers()
    content = b'x' * 5000 if self.path == '/large' else b'hello'
    self.send_response(404 if self.path == '/missing' else 200)
    self.send_header('Content-Type', 'text/plain')
    if self.path != '/large':  # a server that doesn't say how large it is
      self.send_header('Content-Length', str(len(content)))
    self.end_headers()
    self.wfile.write(content)


class TestPublicHosts(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=cls.server.serve_forever, daemon=True).start()
    cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"

  @classmethod
  def tearDownClass(cls):
    cls.server.shutdown()
    cls.server.server_close()

  def setUp(self):
    Handler.seen.clear()

  def test_public_addresses(self):
    for address in ('93.184.216.34', '2606:2800:220:1:248:1893:25c8:1946'):
      self.assertTrue(is_public_address(address), address)
    for address in ('127.0.0.1', '10.1.2.3', '192.168.1.1', '172.16.0.1', '169.254.169.254', '100.64.0.1', '0.0.0.0', '224.0.0.1',
                    '::1', 'fe80::1', 'fd00::1', '::ffff:10.0.0.1', '64:ff9b::a00:1'):
      self.assertFalse(is_public_address(address), address)

  def test_on_the_persons_computer_their_own_servers_are_read(self):
    self.assertEqual(read_url(f"{self.url}/file.txt", 100, public_only=False), (b'hello', 'text/plain'))
    self.assertEqual(read_url(f"{self.url}/moved", 100, public_only=False)[0], b'hello')

  def test_from_a_server_only_public_addresses(self):
    for url in (f"{self.url}/file.txt", self.url.replace('127.0.0.1', 'localhost'), 'http://10.0.0.1/', 'http://[::1]/', 'http://[::ffff:10.0.0.1]/', 'http://2130706433/'):
      with self.assertRaises(Refused, msg=url):
        read_url(url, 100, public_only=True)
    self.assertEqual(Handler.seen, [])

  def test_the_hosts_admins_trust(self):
    self.assertEqual(read_url(f"{self.url}/file.txt", 100, public_only=True, trusted=['127.0.0.1'])[0], b'hello')
    # a redirect to another host isn't trusted because the first one is
    with self.assertRaises(Refused):
      read_url(f"{self.url}/metadata", 100, public_only=True, trusted=['127.0.0.1'])

  def test_cloud_metadata_is_never_read(self):
    for url in ('http://169.254.169.254/latest/meta-data/', f"{self.url}/metadata"):
      with self.assertRaisesRegex(Refused, 'link-local'):
        read_url(url, 100, public_only=False)

  def test_a_name_that_changes_its_address_after_the_check(self):
    # DNS rebinding: public when we look, this machine when we connect
    real, answers = socket.getaddrinfo, iter(['93.184.216.34'])
    def rebinding(host, port, *args, **kwargs):
      return real(next(answers, '127.0.0.1') if host == 'rebind.example.com' else host, port, *args, **kwargs)
    with mock.patch.dict('os.environ', {'HTTP_PROXY': '', 'http_proxy': ''}), mock.patch('socket.getaddrinfo', rebinding):
      with self.assertRaises(Refused):
        read_url(f"http://rebind.example.com:{self.server.server_address[1]}/file.txt", 100, public_only=True)
    self.assertEqual(Handler.seen, [])

  def test_what_isnt_a_url_we_read(self):
    for url in ('ftp://example.com/a', 'file:///etc/passwd', f"{self.url}/ftp", self.url.replace('//', '//user:password@'), 'http://'):
      with self.assertRaises(Refused, msg=url):
        read_url(url, 100, public_only=False)
    with self.assertRaises(Refused):
      read_url(f"{self.url}/loop", 100, public_only=False)

  def test_large_files(self):
    with self.assertRaises(TooMuch):
      read_url(f"{self.url}/large", 1000, public_only=False)

  def test_errors(self):
    import requests
    with self.assertRaises(requests.HTTPError):
      read_url(f"{self.url}/missing", 100, public_only=False)

  def test_no_credentials_are_sent(self):
    with mock.patch('requests.sessions.get_netrc_auth', return_value=('me', 'secret')):
      read_url(f"{self.url}/file.txt", 100, public_only=False)
    self.assertFalse({'authorization', 'cookie'} & {name.lower() for name in Handler.seen[0][1]})


if __name__ == '__main__':
  unittest.main()
