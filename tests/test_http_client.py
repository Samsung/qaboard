"""
Tests for qaboard/http_client.py: how qa talks to the server, tries again, and says why a request failed.
"""
import unittest
from unittest import mock

import requests

from qaboard import http_client
from qaboard.http_client import ResultsError, request, request_json, url_for


def answer(status=200, body=None, headers=None, text=None):
  r = mock.Mock()
  r.status_code = status
  r.headers = headers or {}
  if body is None:
    r.json.side_effect = ValueError('not JSON')
  else:
    r.json.return_value = body
  r.text = text if text is not None else str(body)
  return r


class RequestTestCase(unittest.TestCase):
  def setUp(self):
    from qaboard._testing import reset_process_state
    reset_process_state()
    self.addCleanup(reset_process_state)
    sleep = mock.patch.object(http_client.time, 'sleep')
    self.sleep = sleep.start()
    self.addCleanup(sleep.stop)

  def requests(self, *answers):
    patch = mock.patch('requests.Session.request', side_effect=list(answers))
    self.addCleanup(patch.stop)
    return patch.start()


class TestWhatBucketsSay(unittest.TestCase):
  def test_the_storages_words_with_what_to_do(self):
    from qaboard.http_client import storage_error
    xml = '<?xml version="1.0"?><Error><Code>{}</Code><Message>said</Message></Error>'
    # one problem, a code per storage: AWS, MinIO, Garage
    for code in ('BadDigest', 'XAmzContentChecksumMismatch', 'InvalidDigest'):
      self.assertEqual(storage_error(xml.format(code), 400), f"{code}: said (the file changed while it was sent, or was damaged on the way)")
    self.assertEqual(storage_error(xml.format('EntityTooLarge'), 413), "EntityTooLarge: said")

  def test_a_proxys_413_names_the_setting_and_not_its_page(self):
    from qaboard.http_client import storage_error
    said = storage_error('<html><head><title>413 Request Entity Too Large</title></head></html>', 413)
    self.assertIn('client_max_body_size', said)
    self.assertNotIn('<', said)


class TestUrls(unittest.TestCase):
  def test_api_paths_and_server_paths(self):
    self.assertEqual(url_for('https://qa/', 'output/1/files/a.txt'), 'https://qa/api/v1/output/1/files/a.txt')
    # the URLs the API gives for runs' files
    self.assertEqual(url_for('https://qa', '/s/runs/a/manifest.outputs.json'), 'https://qa/s/runs/a/manifest.outputs.json')


class TestRetries(RequestTestCase):
  def test_transient_errors_are_tried_again(self):
    sent = self.requests(requests.ConnectionError('reset'), answer(503, text='<html>busy</html>'), answer(200, {'ok': True}))
    self.assertEqual(request_json('http://qa', 'commit', token='t', retries=(1, 4)), {'ok': True})
    self.assertEqual(sent.call_count, 3)
    self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [1, 4])
    self.assertEqual(sent.call_args.kwargs['headers']['Authorization'], 'Bearer t')

  def test_no_retries_unless_asked(self):
    # e.g. appending to a log at an offset: the caller decides what to do when an answer is lost
    sent = self.requests(answer(503, text='busy'))
    with self.assertRaises(ResultsError) as e:
      request_json('http://qa', 'commit', token='t')
    self.assertTrue(e.exception.is_transient)
    self.assertEqual(sent.call_count, 1)

  def test_a_misconfigured_proxy_isnt_tried_again(self):
    # a 500, but nginx won't start checking tokens between two tries
    sent = self.requests(answer(500, {'error': 'nginx misses a snippet', 'reason': 'proxy_misconfigured'}))
    with self.assertRaises(ResultsError) as e:
      request_json('http://qa', 'output/1/files/a', method='PUT', token='t', retries=(1, 4))
    self.assertFalse(e.exception.is_transient)
    self.assertEqual(e.exception.reason, 'proxy_misconfigured')
    self.assertEqual(sent.call_count, 1)

  def test_gives_up_after_the_last_try(self):
    sent = self.requests(*[answer(502, text='bad gateway')] * 3)
    with self.assertRaises(ResultsError) as e:
      request('http://qa', 'commit', token='t', retries=(0, 0))
    self.assertEqual((e.exception.status, sent.call_count), (502, 3))

  def test_cloud_load_balancers_errors_are_tried_again(self):
    # Cloudflare's 520-524: the server behind it is away or slow
    for status in (520, 521, 522, 523, 524):
      sent = self.requests(answer(status, text='<html>origin error</html>'), answer(200, {}))
      request('http://qa', 'commit', token='t', retries=(0,))
      self.assertEqual(sent.call_count, 2, status)

  def test_the_longest_retries_when_nothing_answers(self):
    # no server there: not worth waiting minutes. A server that answers 503 is tried for longer
    sent = self.requests(*[requests.ConnectionError('refused')] * 6)
    with mock.patch('qaboard.config.is_ci', False), self.assertRaises(ResultsError) as e:
      request('http://qa', 'output/', method='POST', json={}, token='t', retries=http_client.FINAL_RETRY_DELAYS)
    self.assertTrue(e.exception.unreachable)
    self.assertEqual(sent.call_count, len(http_client.RETRY_DELAYS) + 1)
    # in CI, what isn't sent is lost
    sent = self.requests(*[requests.ConnectionError('refused')] * 5, answer(200, {}))
    with mock.patch('qaboard.config.is_ci', True):
      request('http://qa', 'output/', method='POST', json={}, token='t', retries=http_client.FINAL_RETRY_DELAYS)
    self.assertEqual(sent.call_count, 6)
    # unless the results are in a shared storage
    sent = self.requests(*[requests.ConnectionError('refused')] * 6)
    with mock.patch('qaboard.config.is_ci', True), self.assertRaises(ResultsError):
      request('http://qa', 'output/', method='POST', json={}, token='t', retries=http_client.FINAL_RETRY_DELAYS, kept=True)
    self.assertEqual(sent.call_count, len(http_client.RETRY_DELAYS) + 1)
    sent = self.requests(*[answer(503, text='busy')] * 5, answer(200, {}))
    request('http://qa', 'output/', method='POST', json={}, token='t', retries=http_client.FINAL_RETRY_DELAYS)
    self.assertEqual(sent.call_count, 6)
    self.assertEqual(sum(c.args[0] for c in self.sleep.call_args_list[-5:]), sum(http_client.FINAL_RETRY_DELAYS))

  def test_refusals_are_not_tried_again(self):
    for status in (400, 404, 409, 413, 422, 501):
      with mock.patch('requests.Session.request', return_value=answer(status, {'error': 'No.', 'reason': 'some_reason'})) as sent, self.assertRaises(ResultsError) as e:
        request('http://qa', 'output/1/files/a', method='PUT', data=b'x', token='t', retries=(0, 0))
      self.assertEqual(sent.call_count, 1)
      self.assertFalse(e.exception.is_transient)

  def test_waits_for_retry_after(self):
    self.requests(answer(429, {'error': 'Too many'}, headers={'Retry-After': '7'}), answer(200, {}))
    request('http://qa', 'commit', token='t', retries=(1,))
    self.sleep.assert_called_once_with(7.0)

  def test_limits_of_a_day_or_a_month_are_refusals(self):
    # backend/limits.py: no more new runs this month. Not transient: callers say it rather than ask again later
    body = {'error': 'alice created 500 new runs this month', 'reason': 'rate_limited', 'limit': 500, 'per': 'month', 'retry_after': 1728000}
    sent = self.requests(answer(429, body, headers={'Retry-After': '1728000'}), answer(200, {}))
    with self.assertRaises(ResultsError) as e:
      request('http://qa', 'output/', method='POST', json={}, token='t', retries=http_client.FINAL_RETRY_DELAYS)
    self.assertEqual((e.exception.reason, e.exception.retry_after, sent.call_count), ('rate_limited', 1728000.0, 1))
    self.assertFalse(e.exception.is_transient)
    self.sleep.assert_not_called()

  def test_doesnt_wait_too_long(self):
    sent = self.requests(answer(503, {'error': 'Maintenance'}, headers={'Retry-After': '3600'}), answer(200, {}))
    with self.assertRaises(ResultsError) as e:
      request('http://qa', 'commit', token='t', retries=(1,))
    self.assertEqual((e.exception.retry_after, sent.call_count), (3600.0, 1))

  def test_wrong_urls_are_not_tried_again(self):
    sent = self.requests(requests.exceptions.InvalidURL('no host'))
    with self.assertRaises(ResultsError) as e:
      request('http://', 'commit', token='t', retries=(0, 0))
    self.assertIsNone(e.exception.status)
    self.assertFalse(e.exception.is_transient)
    self.assertEqual(sent.call_count, 1)

  def test_give_up(self):
    sent = self.requests(answer(503, text='busy'), answer(200, {}))
    with self.assertRaises(ResultsError):
      request('http://qa', 'commit', token='t', retries=(0,), give_up=lambda: True)
    self.assertEqual(sent.call_count, 1)

  def test_bodies_are_given_again_for_each_try(self):
    opened = []
    class Body:
      closed = False
      def close(self):
        self.closed = True
    def body():
      opened.append(Body())
      return opened[-1]
    sent = self.requests(answer(500, text='oops'), answer(200, {}))
    request('http://qa', 'output/1/files/a', method='PUT', data=body, token='t', retries=(0,))
    self.assertEqual(len(opened), 2)
    self.assertTrue(all(b.closed for b in opened))
    self.assertIs(sent.call_args.kwargs['data'], opened[1])
    # a file object can only be read once
    with self.assertRaises(ValueError):
      request('http://qa', 'output/1/files/a', method='PUT', data=Body(), token='t', retries=(0,))


def maintenance(reason='maintenance', retry_after='30', message=None):
  """What the server or nginx answer during maintenance (backend/backend/maintenance.py, services/nginx/)"""
  body = {'error': 'QA-Board is in maintenance.', 'reason': reason, 'retry_after': int(retry_after), **({'message': message} if message else {})}
  return answer(503, body, headers={'Retry-After': retry_after})


class TestMaintenance(RequestTestCase):
  """Requests whose failure loses results keep trying while the server is in maintenance, for a while"""
  def setUp(self):
    super().setUp()
    self.now = 0.0
    clock = mock.patch.object(http_client.time, 'monotonic', side_effect=lambda: self.now)
    clock.start()
    self.addCleanup(clock.stop)
    def sleep(seconds):
      self.now += seconds
    self.sleep.side_effect = sleep
    environ = mock.patch.dict('os.environ', {'QA_AUTH_WARNING_SHOWN': ''})
    environ.start()
    self.addCleanup(environ.stop)

  def test_outlasts_a_short_maintenance(self):
    for reason in ('maintenance', 'read_only', 'unavailable'):
      sent = self.requests(*[maintenance(reason)] * 12, answer(200, {'ok': True}))
      with mock.patch('qaboard.ui.warning') as warning:
        answer_ = request_json('http://qa', 'output/', method='POST', json={}, token='t', retries=http_client.FINAL_RETRY_DELAYS, outlast_maintenance=True)
      self.assertEqual(answer_, {'ok': True})
      self.assertEqual(sent.call_count, 13, reason)
      # said once, with how long we try
      warning.assert_called_once()
      self.assertIn('trying again for up to 10 min', warning.call_args.args[0])

  def test_a_server_that_went_away(self):
    """We can't connect anymore to a server that answered: it restarts, we wait like when it says so"""
    refused = requests.ConnectionError('refused')
    sent = self.requests(answer(200, {}), *[refused] * 20, answer(200, {}))
    request('http://qa', 'output/', method='POST', json={}, token='t')
    with mock.patch('qaboard.ui.warning') as warning:
      request('http://qa', 'output/1/files/a', method='PUT', data=b'x', token='t', retries=(1,), outlast_maintenance=True)
    self.assertEqual(sent.call_count, 22)
    warning.assert_called_once()
    self.assertIn("can't be reached right now: trying again for up to 10 min", warning.call_args.args[0])
    # until we give up, or we're asked to stop
    self.requests(*[refused] * 100)
    with mock.patch('qaboard.ui.warning'), self.assertRaises(ResultsError) as e:
      request('http://qa', 'output/', method='POST', json={}, token='t', retries=(1,), outlast_maintenance=True)
    self.assertIn('still after trying for 10 min', str(e.exception))
    self.requests(answer(200, {}))
    request('http://qa', 'commit', token='t')
    http_client.stop_waiting()
    sent = self.requests(*[refused] * 3)
    with self.assertRaises(ResultsError):
      request('http://qa', 'output/', method='POST', json={}, token='t', retries=(1,), outlast_maintenance=True)
    self.assertEqual(sent.call_count, 1)

  def test_a_connection_that_is_cut_isnt_a_server_that_went_away(self):
    """e.g. a proxy that resets the connection of requests too big for it: always the same, not worth minutes"""
    from urllib3.exceptions import ProtocolError
    cut = requests.ConnectionError(ProtocolError('Connection aborted.', ConnectionResetError(104, 'Connection reset by peer')))
    sent = self.requests(answer(200, {}), *[cut] * 10)
    request('http://qa', 'commit', token='t')
    with self.assertRaises(ResultsError):
      request('http://qa', 'output/1/files/a', method='PUT', data=b'x', token='t', retries=(1, 1, 1), outlast_maintenance=True)
    self.assertEqual(sent.call_count, 5)

  def test_says_the_admins_message(self):
    self.requests(maintenance('read_only', message='Back at 10:00 UTC.'), answer(200, {}))
    with mock.patch('qaboard.ui.warning') as warning:
      request('http://qa', 'output/', method='POST', json={}, token='t', retries=(1,), outlast_maintenance=True)
    self.assertIn('read-only', warning.call_args.args[0])
    self.assertIn('Back at 10:00 UTC.', warning.call_args.args[0])

  def test_gives_up_after_a_while(self):
    with mock.patch.dict('os.environ', {'QA_MAINTENANCE_WAIT': '2'}), mock.patch('qaboard.ui.warning'):
      sent = self.requests(*[maintenance()] * 100)
      with self.assertRaises(ResultsError) as e:
        request('http://qa', 'output/', method='POST', json={}, token='t', retries=http_client.FINAL_RETRY_DELAYS, outlast_maintenance=True)
      self.assertEqual(sent.call_count, 5)  # 4 waits of 30s
      self.assertFalse(e.exception.is_transient)
      self.assertEqual(e.exception.reason, 'maintenance')
      self.assertIn('QA_MAINTENANCE_WAIT', str(e.exception))
      # the time is shared: the next requests don't wait again
      sent = self.requests(maintenance())
      with self.assertRaises(ResultsError):
        request('http://qa', 'output/1/files/a', method='PUT', data=b'x', token='t', retries=http_client.FINAL_RETRY_DELAYS, outlast_maintenance=True)
      self.assertEqual(sent.call_count, 1)
      # until the server answers again: the next maintenance gets its own time
      self.requests(answer(200, {}))
      request('http://qa', 'commit', token='t')
      sent = self.requests(maintenance(), answer(200, {}))
      request('http://qa', 'output/', method='POST', json={}, token='t', retries=(), outlast_maintenance=True)
      self.assertEqual(sent.call_count, 2)

  def test_off(self):
    with mock.patch.dict('os.environ', {'QA_MAINTENANCE_WAIT': '0'}):
      sent = self.requests(*[maintenance()] * 3)
      with self.assertRaises(ResultsError):
        request('http://qa', 'output/', method='POST', json={}, token='t', retries=(1, 1), outlast_maintenance=True)
      self.assertEqual(sent.call_count, 1)

  def test_only_when_asked(self):
    # the other requests try as usual: a 503 is transient
    sent = self.requests(*[maintenance()] * 3)
    with self.assertRaises(ResultsError) as e:
      request('http://qa', 'commit', token='t', retries=(1, 1))
    self.assertEqual((sent.call_count, e.exception.reason), (3, 'maintenance'))

  def test_not_for_long_maintenances(self):
    # an hour: not worth waiting for, the sender should know now
    sent = self.requests(*[maintenance(retry_after='3600')] * 3)
    with self.assertRaises(ResultsError):
      request('http://qa', 'output/', method='POST', json={}, token='t', retries=(1, 1), outlast_maintenance=True)
    self.assertEqual(sent.call_count, 1)

  def test_banner_printed_once(self):
    """The banner admins set (X-QABoard-Banner), once per command"""
    self.requests(*[answer(200, {}, headers={'X-QABoard-Banner': 'Maintenance on Saturday 8:00 UTC'})] * 2)
    with mock.patch('qaboard.ui.echo') as echo:
      request('http://qa', 'commit', token='t')
      request('http://qa', 'commit', token='t')
    echo.assert_called_once()
    self.assertIn('Maintenance on Saturday 8:00 UTC', echo.call_args.args[0])


class TestErrors(RequestTestCase):
  def test_the_servers_reason_and_words(self):
    self.requests(answer(400, {'error': "This server doesn't accept uploaded files.", 'reason': 'uploads_disabled'}))
    with self.assertRaises(ResultsError) as e:
      request('http://qa', 'output/', method='POST', json={}, token='t')
    self.assertEqual((e.exception.status, e.exception.reason), (400, 'uploads_disabled'))
    self.assertEqual(e.exception.body['reason'], 'uploads_disabled')
    self.assertIn("doesn't accept uploaded files", str(e.exception))

  def test_token_refusals_say_how_to_sign_in(self):
    self.requests(answer(403, {'error': "This token can't send results", 'reason': 'missing_scope'}))
    with self.assertRaises(ResultsError) as e:
      request('http://qa', 'output/1/metrics', method='PATCH', json={}, token='t')
    self.assertTrue(e.exception.is_refusal)
    self.assertEqual(e.exception.reason, 'missing_scope')
    self.assertIn('ingest scope', str(e.exception))

  def test_the_servers_token_reasons_say_how_to_sign_in(self):
    # backend/backend/actor.py
    for reason in ('sign_in_required', 'token_invalid', 'token_expired', 'token_idle_expired', 'token_revoked'):
      self.requests(answer(401, {'error': "No.", 'reason': reason}))
      with self.assertRaises(ResultsError) as e:
        request('http://qa', 'output/', method='POST', json={}, token='t')
      self.assertIn('QABOARD_TOKEN', str(e.exception), reason)
      self.assertNotIn("project's owners", str(e.exception), reason)

  def test_answers_that_arent_the_apis(self):
    # e.g. a proxy's HTML page
    self.requests(answer(404, text='<html>Not Found</html>'))
    with self.assertRaises(ResultsError) as e:
      request('http://qa', 'commit', token='t')
    self.assertIsNone(e.exception.reason)
    self.assertEqual(e.exception.body, {})
    self.requests(answer(200, text='<html>sign in</html>'))
    with self.assertRaisesRegex(ResultsError, "Can't understand"):
      request_json('http://qa', 'commit', token='t')


class TestConnections(unittest.TestCase):
  def test_a_session_per_thread_with_our_user_agent(self):
    import threading
    from qaboard import __version__
    session = http_client._session()
    self.assertIs(http_client._session(), session)
    self.assertEqual(session.headers['User-Agent'], f"qaboard/{__version__}")
    other = []
    thread = threading.Thread(target=lambda: other.append(http_client._session()))
    thread.start()
    thread.join()
    self.assertIsNot(other[0], session)
    # not shared with a forked process
    with mock.patch('os.getpid', return_value=-1):
      self.assertIsNot(http_client._session(), session)

  def test_sessions_that_keep_no_cookies(self):
    # for requests made for different people (`qa mcp --http`): what the server sets for one isn't sent with another's
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    cookies = []

    class Handler(BaseHTTPRequestHandler):
      def log_message(self, *args):
        pass

      def do_GET(self):
        cookies.append(self.headers.get('Cookie'))
        self.send_response(200)
        self.send_header('Set-Cookie', 'session=alice; Path=/')
        self.send_header('Content-Length', '2')
        self.end_headers()
        self.wfile.write(b'{}')
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    self.addCleanup(server.server_close)
    self.addCleanup(server.shutdown)
    with mock.patch.object(http_client, '_sessions', threading.local()):
      self.assertIsNot(http_client._session(keep_cookies=False), http_client._session())
      for keep_cookies in (False, False, True, True):
        request_json(f"http://127.0.0.1:{server.server_address[1]}", 'x', token='t', keep_cookies=keep_cookies)
    self.assertEqual(cookies, [None, None, None, 'session=alice'])


if __name__ == '__main__':
  unittest.main()
