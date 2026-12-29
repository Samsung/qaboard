"""
Tests for qaboard/upload.py: what runs without a storage shared with the server send it, and when.
The server is the fake one of test_active_run.py, which answers like backend/api/outputs.py.
"""
import io
import os
import tempfile
from contextlib import redirect_stderr
import time
import unittest
from pathlib import Path
from unittest import mock

from qaboard import upload
from qaboard.upload import Uploader

from .test_active_run import FakeServer


class UploaderTestCase(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.addCleanup(self.tmp.cleanup)
    self.run_dir = Path(self.tmp.name) / 'run'
    self.run_dir.mkdir()
    # no waiting between tries
    for name, delays in (('RETRY_DELAYS', (0.0, 0.0)), ('FINAL_RETRY_DELAYS', (0.0, 0.0, 0.0))):
      patch = mock.patch.object(upload, name, delays)
      patch.start()
      self.addCleanup(patch.stop)

  def server(self, **options):
    server = FakeServer(**options)
    self.addCleanup(server.close)
    return server

  def write(self, path, content, mode='wb'):
    file = self.run_dir / path
    file.parent.mkdir(parents=True, exist_ok=True)
    with open(file, mode) as f:
      f.write(content)
    return file

  def uploader(self, server, **options):
    return Uploader(server.url, 42, self.run_dir, token='token', **options)


class TestWhileTheRunGoesOn(UploaderTestCase):
  def test_sends_the_log_as_it_grows(self):
    server = self.server()
    uploader = self.uploader(server)
    self.write('log.txt', b'epoch 1\n')
    self.assertTrue(uploader.sync())
    self.write('log.txt', b'epoch 2\n', mode='ab')
    self.assertTrue(uploader.sync())
    self.assertTrue(uploader.sync())  # nothing new: nothing sent
    self.assertEqual(server.puts(), [('log.txt', '0', b'epoch 1\n'), ('log.txt', '8', b'epoch 2\n')])
    self.assertEqual(server.files['log.txt'], b'epoch 1\nepoch 2\n')
    self.assertEqual(server.requests[0][3]['Authorization'], 'Bearer token')

  def test_sends_the_small_files_the_run_rewrites_and_nothing_else(self):
    server = self.server()
    uploader = self.uploader(server)
    self.write('series.json', b'{"v": 1}')
    self.write('model.onnx', b'weights')
    self.write('plots/loss.png', b'png')
    self.assertTrue(uploader.sync())
    self.assertEqual(server.files, {'series.json': b'{"v": 1}'})
    self.assertTrue(uploader.sync())
    self.assertEqual(len(server.puts()), 1)
    file = self.write('series.json', b'{"v": 2}')
    os.utime(file, ns=(1, 1))  # also when the size and the second are the same: the date to the nanosecond
    self.assertTrue(uploader.sync())
    self.assertEqual(server.files, {'series.json': b'{"v": 2}'})

  def test_sends_what_the_run_uses_of_its_machine(self):
    for options in ({}, {'live': ['*.png']}, {'bucket_min_size': 0}):
      with self.subTest(options):
        live = {k: v for k, v in options.items() if k == 'live'}
        server = self.server(**{k: v for k, v in options.items() if k != 'live'})
        self.write('system.series.json', b'{"v": 1}')
        self.assertTrue(self.uploader(server, **live).sync())
        self.assertEqual((server.files, server.bucket), ({'system.series.json': b'{"v": 1}'}, {}))
    # servers from before they kept it send it to the project's bucket, like at the end
    server = self.server(bucket_min_size=0, index_files=('log.txt', 'series.json'))
    uploader = self.uploader(server)
    self.assertTrue(uploader.sync())
    self.write('system.series.json', b'{"v": 22}')
    self.assertTrue(uploader.sync())
    self.assertEqual((server.files, server.bucket), ({}, {'system.series.json': b'{"v": 22}'}))

  def test_live_patterns_send_more(self):
    server = self.server()
    uploader = self.uploader(server, live=['plots/*.png', '*.html'])
    self.write('plots/loss.png', b'png')
    self.write('plots/loss.csv', b'csv')
    self.write('report.html', b'<p>')
    self.write('.report.html.123.tmp', b'<')
    self.assertTrue(uploader.sync())
    self.assertEqual(sorted(server.files), ['plots/loss.png', 'report.html'])

  def test_a_log_that_starts_again_is_sent_whole(self):
    server = self.server()
    uploader = self.uploader(server)
    self.write('log.txt', b'a long first attempt\n')
    uploader.sync()
    self.write('log.txt', b'again\n')
    self.assertTrue(uploader.sync())
    self.assertEqual(server.files['log.txt'], b'again\n')
    self.assertEqual(server.puts()[-1], ('log.txt', None, b'again\n'))

  def test_a_log_the_server_has_differently_is_sent_whole(self):
    server = self.server()
    server.files['log.txt'] = b'what another process sent'
    uploader = self.uploader(server)
    self.write('log.txt', b'ours\n')
    self.assertTrue(uploader.sync())
    self.assertEqual(server.files['log.txt'], b'ours\n')
    self.write('log.txt', b'more\n', mode='ab')
    self.assertTrue(uploader.sync())
    self.assertEqual(server.files['log.txt'], b'ours\nmore\n')

  def test_a_log_rewritten_longer_is_sent_whole(self):
    server = self.server()
    uploader = self.uploader(server)
    self.write('log.txt', b'first attempt: 0123456789\n')
    uploader.sync()
    self.write('log.txt', b'a second attempt, with a longer log than before: all new\n')
    self.assertTrue(uploader.sync())
    self.assertEqual(server.files['log.txt'], b'a second attempt, with a longer log than before: all new\n')
    self.write('log.txt', b'and more\n', mode='ab')
    self.assertTrue(uploader.sync())
    self.assertEqual(server.files['log.txt'], b'a second attempt, with a longer log than before: all new\nand more\n')

  def test_one_live_pattern_as_text(self):
    server = self.server()
    self.write('plots/loss.png', b'png')
    self.assertTrue(Uploader(server.url, 42, self.run_dir, token='token', live='plots/*').sync())
    self.assertEqual(list(server.files), ['plots/loss.png'])

  def test_large_logs_are_sent_in_pieces(self):
    server = self.server()
    uploader = self.uploader(server)
    with mock.patch.object(upload, 'APPEND_CHUNK', 4):
      self.write('log.txt', b'0123456789')
      self.assertTrue(uploader.sync())
    self.assertEqual([content for _, _, content in server.puts()], [b'0123', b'4567', b'89'])
    self.assertEqual(server.files['log.txt'], b'0123456789')

  def test_the_thread_sends_until_the_run_finishes(self):
    server = self.server()
    uploader = self.uploader(server).start(interval=0.02)
    self.write('log.txt', b'started\n')
    self.write('result.bin', b'result')
    for _ in range(200):
      if 'log.txt' in server.files:
        break
      time.sleep(0.02)
    self.assertEqual(server.files, {'log.txt': b'started\n'})
    self.assertTrue(uploader.finish())
    self.assertEqual(server.files, {'log.txt': b'started\n', 'result.bin': b'result'})


class TestWhenTheRunEnds(UploaderTestCase):
  def test_sends_everything_once(self):
    server = self.server()
    uploader = self.uploader(server)
    self.write('log.txt', b'log\n')
    self.write('series.json', b'{}')
    uploader.sync()
    self.write('metrics.json', b'{"loss": 1}')
    self.write('checkpoints/last.pt', b'weights')
    self.write('a b/é.txt', b'accents')
    self.write('empty.txt', b'')
    self.write('.model.pt.123.tmp', b'half-written')
    (self.run_dir / 'empty-folder').mkdir()
    self.assertTrue(uploader.sync(final=True))
    self.assertEqual(server.files, {
      'log.txt': b'log\n', 'series.json': b'{}', 'metrics.json': b'{"loss": 1}', 'checkpoints/last.pt': b'weights',
      'a b/é.txt': b'accents', 'empty.txt': b'',
    })
    self.assertEqual(len(server.puts('series.json')), 1)
    self.assertEqual((uploader.sent_files, uploader.failed, uploader.refused), (5, {}, None))
    self.assertEqual(uploader.problems(), [])

  def test_tries_again_when_the_server_has_a_problem(self):
    server = self.server(file_errors={'result.bin': [(503, {'error': 'busy'}), (502, {})]})
    self.write('result.bin', b'result')
    uploader = self.uploader(server)
    self.assertTrue(uploader.sync(final=True))
    self.assertEqual(server.files, {'result.bin': b'result'})
    self.assertEqual(len(server.puts('result.bin')), 3)

  def test_only_what_the_server_confirms_is_sent(self):
    """A proxy that answers in the server's place, without passing the file on: nothing may count it as sent"""
    self.write('result.bin', b'result')
    self.write('log.txt', b'log\n')
    for answer in ((204, None), (200, None), (200, {'status': 'ok'}), (200, {'path': 'result.bin', 'size': 3})):
      with self.subTest(answer=answer):
        server = self.server(file_errors={'result.bin': [answer] * 2, 'log.txt': [answer] * 2})
        uploader = self.uploader(server)
        self.assertFalse(uploader.sync(final=True))
        self.assertEqual((uploader.sent_files, sorted(uploader.failed)), (0, ['log.txt', 'result.bin']))
        self.assertIn("didn't confirm that it saved the file, 6 bytes", uploader.failed['result.bin'])
        self.assertIn('proxy', uploader.failed['result.bin'])
        # the next sync sends them again
        self.assertTrue(uploader.sync(final=True))
        self.assertEqual(server.files, {'result.bin': b'result', 'log.txt': b'log\n'})

  def test_the_last_sync_tries_longer(self):
    # what isn't sent at the end is lost: FINAL_RETRY_DELAYS, while the run goes on RETRY_DELAYS
    busy = [(503, {'error': 'busy'})] * 3
    server = self.server(file_errors={'series.json': list(busy), 'result.bin': list(busy)})
    self.write('series.json', b'{}')
    self.write('result.bin', b'result')
    uploader = self.uploader(server)
    self.assertFalse(uploader.sync())
    self.assertEqual(len(server.puts('series.json')), 3)
    self.assertTrue(uploader.sync(final=True))
    self.assertEqual(server.files, {'series.json': b'{}', 'result.bin': b'result'})
    self.assertEqual(len(server.puts('result.bin')), 4)

  def test_links_out_of_the_folder_are_not_sent(self):
    secret = Path(self.tmp.name) / 'id_rsa'
    secret.write_bytes(b'secret')
    self.write('result.bin', b'result')
    (self.run_dir / 'key').symlink_to(secret)
    (self.run_dir / 'log.txt').symlink_to(secret)
    (self.run_dir / 'same.bin').symlink_to(self.run_dir / 'result.bin')
    server = self.server()
    uploader = self.uploader(server)
    with redirect_stderr(io.StringIO()) as stderr:
      self.assertTrue(uploader.sync(final=True))
      self.assertTrue(uploader.sync(final=True))
    # links inside the folder: their content
    self.assertEqual(server.files, {'result.bin': b'result', 'same.bin': b'result'})
    self.assertEqual(stderr.getvalue().count('warning: Not sending links'), 1, stderr.getvalue())
    self.assertIn('key, log.txt', stderr.getvalue())

  def test_a_file_that_changed_while_it_was_sent_is_sent_again(self):
    server = self.server(file_errors={'result.bin': [(422, {'error': 'digest', 'reason': 'digest_mismatch'})]})
    self.write('result.bin', b'result')
    uploader = self.uploader(server)
    self.assertTrue(uploader.sync(final=True))
    self.assertEqual(server.files, {'result.bin': b'result'})

  def test_says_which_files_the_server_didnt_take(self):
    words = "model.pt is 1.5 GB: this server takes files up to 1 GB, so it wasn't kept. If it belongs with the results, ask."
    too_large = (413, {'error': words, 'reason': 'too_large'})
    server = self.server(file_errors={'model.pt': [too_large]})
    self.write('model.pt', b'weights')
    self.write('metrics.json', b'{}')
    uploader = self.uploader(server)
    self.assertFalse(uploader.sync(final=True))
    self.assertEqual(server.files, {'metrics.json': b'{}'})
    self.assertIsNone(uploader.refused)
    # the server's words, without the request or the file's name twice
    self.assertEqual(uploader.problems(), [words])
    # not sent again as it is, but still missing
    self.assertEqual(len(server.puts('model.pt')), 1)
    self.assertFalse(uploader.sync(final=True))
    self.assertEqual(len(server.puts('model.pt')), 1)
    # sent again once it changed
    self.write('model.pt', b'smaller')
    self.assertTrue(uploader.sync(final=True))
    self.assertEqual(server.files['model.pt'], b'smaller')
    self.assertEqual(uploader.problems(), [])

  def test_a_proxys_413_says_so_without_its_page(self):
    # e.g. a CDN's limit of 100 MB: the server never saw the file. A proxy that answers JSON isn't QA-Board either
    for body in (b"<html><head><title>413 Request Entity Too Large</title></head></html>", {'error': 'Payload too large'}, None):
      server = self.server(file_errors={'model.pt': [(413, body)]})
      self.write('model.pt', b'x' * 3 * 1024**2)
      uploader = self.uploader(server)
      self.assertFalse(uploader.sync(final=True))
      problem, = uploader.problems()
      self.assertIn("model.pt is 3.0 MB: something in front of QA-Board, a proxy or a CDN, refused it for its size (HTTP 413).", problem)
      self.assertIn("remove it or write it outside the run's folder", problem)
      self.assertIn("/docs/backend-admin/uploads#limits", problem)
      for noise in ('<html', 'Payload', 'http://127'):
        self.assertNotIn(noise, problem)
      # like the server's: not sent again as it is
      self.assertFalse(uploader.sync(final=True))
      self.assertEqual(len(server.puts('model.pt')), 1)

  def test_files_over_the_servers_limit_are_not_sent_and_the_run_says_why(self):
    server = self.server(bucket_min_size=False, max_file_size=10)
    self.write('core.1', b'x' * 11)
    self.write('result.bin', b'x' * 10)
    uploader = self.uploader(server)
    self.assertFalse(uploader.sync(final=True))
    self.assertEqual(sorted(server.files), ['result.bin'])
    self.assertEqual(server.puts('core.1'), [])
    problem, = uploader.problems()
    self.assertTrue(problem.startswith("core.1 is 11 bytes: this server takes files up to 10 bytes, so it wasn't kept."), problem)
    # asked once
    plans = [body['files'] for _, url, body, _ in server.requests if url.endswith('/upload-plan')]
    self.assertEqual(plans, [[], [{'path': 'core.1', 'size': 11}]])
    self.assertFalse(uploader.sync(final=True))
    self.assertEqual(len([1 for _, url, _, _ in server.requests if url.endswith('/upload-plan')]), 2)

  def test_a_large_file_the_server_cant_be_asked_about_is_sent(self):
    server = self.server(bucket_min_size=False, max_file_size=10, plan_errors=[None, (400, {'error': 'no'})])
    self.write('core.1', b'x' * 11)
    self.assertTrue(self.uploader(server).sync(final=True))
    self.assertEqual(server.files, {'core.1': b'x' * 11})

  def test_sends_what_was_printed_after_the_end(self):
    # e.g. which files weren't sent: the server takes the log until it heard the run ended
    too_large = (413, {'error': 'model.pt is too large', 'reason': 'too_large'})
    server = self.server(file_errors={'model.pt': [too_large]})
    self.write('log.txt', b'run\n')
    self.write('model.pt', b'weights')
    uploader = self.uploader(server)
    self.assertFalse(uploader.finish())
    self.write('log.txt', b'ERROR: model.pt is too large\n', mode='ab')
    self.assertTrue(uploader.send_log())
    self.assertEqual(server.files['log.txt'], b'run\nERROR: model.pt is too large\n')
    self.assertEqual(len(server.puts('model.pt')), 1)

  def test_stops_when_the_server_refuses_the_runs_files(self):
    for status, body in [
      (401, {'error': 'Sign in to do this', 'reason': 'login_required'}),
      (403, {'error': 'You need the developer role', 'reason': 'missing_role'}),
      (400, {'error': "This server doesn't accept uploaded files.", 'reason': 'uploads_disabled'}),
      (409, {'error': 'The run has ended', 'reason': 'not_running'}),
    ]:
      with self.subTest(status=status):
        server = self.server(file_errors={'log.txt': [(status, body)] * 5})
        self.write('log.txt', b'log\n')
        self.write('result.bin', b'result')
        uploader = self.uploader(server)
        self.assertFalse(uploader.sync(final=True))
        self.assertIn(body['error'], uploader.refused)
        self.assertEqual(len(uploader.problems()), 1)
        requests = len(server.requests)
        self.assertFalse(uploader.sync(final=True))
        self.assertEqual(len(server.requests), requests)

  def test_a_server_that_is_away_never_raises(self):
    server = self.server()
    server.close()
    self.write('log.txt', b'log\n')
    self.write('result.bin', b'result')
    uploader = self.uploader(server)
    self.assertFalse(uploader.sync())
    self.assertFalse(uploader.sync(final=True))
    self.assertIsNone(uploader.refused)
    self.assertTrue(uploader.problems())

  def test_files_that_cant_be_read_are_missing(self):
    server = self.server()
    uploader = self.uploader(server)
    self.write('result.bin', b'result')
    self.write('log.txt', b'log\n')
    real_open = open
    def no_access(file, *args, **kwargs):
      if str(file).endswith(('result.bin', 'log.txt')):
        raise PermissionError(13, 'Permission denied', str(file))
      return real_open(file, *args, **kwargs)
    with mock.patch('builtins.open', no_access):
      self.assertFalse(uploader.sync(final=True))
    self.assertEqual(sorted(line.split(':')[0] for line in uploader.problems()), ['log.txt', 'result.bin'])
    self.assertIn('Permission denied', uploader.problems()[0])
    self.assertTrue(uploader.sync(final=True))
    self.assertEqual(sorted(server.files), ['log.txt', 'result.bin'])

  def test_files_removed_meanwhile_are_not_a_problem(self):
    server = self.server()
    uploader = self.uploader(server)
    self.write('result.bin', b'result')
    files = list(uploader._files(final=True))
    (self.run_dir / 'result.bin').unlink()
    self.assertTrue(uploader._put(*files[0]))
    self.assertTrue(uploader.sync(final=True))
    self.assertEqual(server.files, {})



class TestQaUploadFolders(unittest.TestCase):
  def test_links_out_of_the_folder_are_left_out(self):
    from qaboard.upload_command import files_in
    with tempfile.TemporaryDirectory() as tmp:
      folder, secret = Path(tmp) / 'reports', Path(tmp) / 'id_rsa'
      folder.mkdir()
      secret.write_bytes(b'secret')
      (folder / 'junit.xml').write_text('<testsuites/>')
      (folder / 'key').symlink_to(secret)
      (folder / 'same.xml').symlink_to(folder / 'junit.xml')
      with redirect_stderr(io.StringIO()) as stderr:
        files = files_in(folder, Path(os.devnull))
      self.assertEqual([f.name for f in files], ['junit.xml', 'same.xml'])
      self.assertIn('key', stderr.getvalue())


class TestHeartbeat(unittest.TestCase):
  def test_beats_through_problems_until_the_run_ends(self):
    from qaboard import heartbeat
    from qaboard.results import ResultsError
    answers = [ResultsError('away'), ResultsError('busy', status=503), None, ResultsError('The run has ended', status=409, reason='not_running')]
    calls = []
    def beat(server, run_id, token=None, body=None):
      calls.append(run_id)
      answer = answers.pop(0)
      if answer is not None:
        raise answer
    with mock.patch.object(heartbeat, 'beat', beat):
      beating = heartbeat.Heartbeat('http://qaboard', 42, interval=0.01).start()
      beating._thread.join(timeout=5)
    self.assertEqual(calls, [42] * 4)
    self.assertFalse(beating._thread.is_alive())

  def test_stops_when_told(self):
    from qaboard import heartbeat
    with mock.patch.object(heartbeat, 'beat') as beat:
      beating = heartbeat.Heartbeat('http://qaboard', 42, interval=60).start()
      beating.stop()
      beating._thread.join(timeout=5)
    self.assertFalse(beating._thread.is_alive())
    beat.assert_not_called()

if __name__ == '__main__':
  unittest.main()


class TestRefused(UploaderTestCase):
  def test_counts_the_files_it_didnt_try(self):
    """A full quota, a run that was deleted...: one answer says it for all the run's files"""
    full = (507, {'error': 'no room for 3 B more', 'reason': 'quota_exceeded'})
    server = self.server(file_errors={'a.txt': [full]})
    uploader = self.uploader(server)
    self.write('log.txt', b'the log')
    self.assertTrue(uploader.sync())
    for name in ('a.txt', 'b.txt', 'plots/c.txt'):
      self.write(name, b'abc')
    self.assertFalse(uploader.finish())
    self.assertIn('no room', uploader.refused)
    received = {'a.txt', 'b.txt', 'plots/c.txt'} & set(server.files)
    self.assertNotIn('a.txt', received)
    self.assertEqual(uploader.missing(), 3 - len(received))


class TestLinkedFolders(UploaderTestCase):
  @unittest.skipIf(os.name == 'nt', "links need privileges")
  def test_links_to_folders_are_not_sent_and_it_says_so(self):
    server = self.server()
    self.write('frames/1.txt', b'1')
    (self.run_dir / 'latest').symlink_to('frames')
    (self.run_dir / 'frames' / 'loop').symlink_to('..')
    with mock.patch('qaboard.ui.warning') as warning:
      uploader = Uploader(server.url, 42, self.run_dir)
      self.assertTrue(uploader.finish())
    self.assertEqual({path for path in server.files}, {'frames/1.txt'})
    warning.assert_called_once()
    for path in ('latest/', 'frames/loop/'):
      self.assertIn(path, warning.call_args.args[0])


class TestQaRun(UploaderTestCase):
  """What `qa run` prints after it sent the run's files reaches the log the web app shows"""
  def test_the_end_of_the_log_is_sent(self):
    import sys
    from types import SimpleNamespace
    import qaboard.qa  # noqa: F401 (the module, not the `qa` command the package exports)
    qa = sys.modules['qaboard.qa']
    too_large = (413, {'error': 'model.pt is too large', 'reason': 'too_large'})
    server = self.server(file_errors={'model.pt': [too_large]})
    self.write('log.txt', b'run\n')
    self.write('model.pt', b'weights')
    log = self.run_dir / 'log.txt'
    def printed(message, **kwargs):
      # qa run copies what it prints to its log (fd_tee.py)
      with log.open('a') as f:
        f.write(f"{message}\n")
    def refused(**kwargs):
      printed("WARNING: QA-Board refused the results: metrics are numbers")
    run_context = SimpleNamespace(obj={}, id=42, output_dir=self.run_dir)
    with mock.patch.object(qa, 'sends_files', return_value=True), mock.patch.object(qa, '_reporter', None), \
         mock.patch('qaboard.config.config', {}), mock.patch.object(qa.ui, 'error', printed), \
         mock.patch.object(qa, 'notify_qa_database', refused), mock.patch('qaboard.api.qaboard_url', server.url):
      qa.run_reporter(run_context).start(run_context.id)
      qa.finish_upload(run_context)
      self.assertTrue(qa.files_not_sent())
      self.assertIn(b"- model.pt is too large", server.files['log.txt'])
      # the server didn't take how the run ended: it still takes its log, with why
      self.assertIsNone(qa.notify_run_ended(run_context, metrics={}))
      self.assertTrue(server.files['log.txt'].endswith(b"refused the results: metrics are numbers\n"))


class TestProjectsWithABucket(UploaderTestCase):
  """The project connected a bucket (backend/buckets.py): big files go straight there, with URLs the server signs"""
  def test_big_files_go_to_the_bucket_and_the_rest_to_the_server(self):
    server = self.server(bucket_min_size=10)
    uploader = self.uploader(server)
    self.write('log.txt', b'a long enough log\n')
    self.write('metrics.json', b'{"loss": 0.123456}')
    self.write('small.txt', b'small')
    self.write('plots/big.png', b'a big enough image')
    self.write('empty.bin', b'')
    self.assertTrue(uploader.finish())
    self.assertEqual(server.bucket, {'plots/big.png': b'a big enough image'})
    self.assertEqual(server.files, {'log.txt': b'a long enough log\n', 'metrics.json': b'{"loss": 0.123456}', 'small.txt': b'small', 'empty.bin': b''})
    self.assertEqual((uploader.sent_files, uploader.sent_to_bucket), (4, 18))
    # the bucket never sees QA-Board's token (the fake one refuses it), the server always does
    to_bucket = [headers for method, url, _, headers in server.requests if url.startswith('/bucket/')]
    self.assertEqual(len(to_bucket), 1)
    self.assertNotIn('Authorization', to_bucket[0])
    # what is unchanged isn't sent, or asked about, again
    plans = server.plans
    self.assertTrue(uploader.sync(final=True))
    self.assertEqual((len(to_bucket), server.plans), (1, plans))

  def test_a_file_the_bucket_doesnt_confirm_isnt_sent(self):
    server = self.server(bucket_min_size=0, bucket_errors={'big.bin': [(200, '')] * 2})  # no ETag: not a storage's answer
    self.write('big.bin', b'0123456789')
    uploader = self.uploader(server)
    self.assertFalse(uploader.finish())
    self.assertEqual((server.bucket, uploader.sent_to_bucket), ({}, 0))
    self.assertIn("didn't confirm that it saved the file", uploader.failed['big.bin'])

  def test_everything_but_the_index_with_a_bucket_that_takes_all(self):
    server = self.server(bucket_min_size=0)
    uploader = self.uploader(server)
    for path in ('log.txt', 'run.json', 'series.json', 'manifest.outputs.json', 'notes.txt', 'empty.bin'):
      self.write(path, b'' if path == 'empty.bin' else b'{}')
    self.assertTrue(uploader.finish())
    self.assertEqual(sorted(server.bucket), ['empty.bin', 'notes.txt'])
    self.assertEqual(sorted(server.files), ['log.txt', 'manifest.outputs.json', 'run.json', 'series.json'])

  def test_projects_without_a_bucket_are_asked_once(self):
    for bucket_min_size in (False, None):  # no bucket; a server from before buckets
      server = self.server(bucket_min_size=bucket_min_size)
      uploader = self.uploader(server, live=['*.png'])
      self.write('a.png', b'a big enough image')
      self.assertTrue(uploader.sync())
      self.write('b.png', b'another big image')
      self.assertTrue(uploader.finish())
      self.assertEqual(sorted(server.files), ['a.png', 'b.png'])
      self.assertEqual(len([1 for method, url, _, _ in server.requests if url.endswith('/upload-plan')]), 1)

  def test_live_files_go_to_the_bucket_too(self):
    server = self.server(bucket_min_size=10)
    uploader = self.uploader(server, live=['*.png'])
    self.write('preview.png', b'a big enough image')
    self.write('model.bin', b'weights, not sent before the end')
    self.assertTrue(uploader.sync())
    self.assertEqual(server.bucket, {'preview.png': b'a big enough image'})
    self.assertTrue(uploader.finish())
    self.assertEqual(sorted(server.bucket), ['model.bin', 'preview.png'])

  def test_a_file_the_bucket_refuses_is_tried_again_with_a_new_url(self):
    expired = '<Error><Code>AccessDenied</Code><Message>Request has expired</Message></Error>'
    server = self.server(bucket_min_size=10, bucket_errors={'big.bin': [(403, expired)]})
    uploader = self.uploader(server)
    self.write('big.bin', b'a big enough file')
    self.write('other.bin', b'another big file')
    # the last sync tries once more, and asks for new URLs
    self.assertTrue(uploader.finish())
    self.assertEqual(sorted(server.bucket), ['big.bin', 'other.bin'])
    self.assertIsNone(uploader.refused)

  def test_what_the_bucket_says_is_shown(self):
    denied = '<Error><Code>AccessDenied</Code><Message>Access Denied</Message></Error>'
    server = self.server(bucket_min_size=10, bucket_errors={'big.bin': [(403, denied)] * 4})
    uploader = self.uploader(server)
    self.write('big.bin', b'a big enough file')
    self.write('log.txt', b'log\n')
    self.assertFalse(uploader.finish())
    # the run's other files still reach the server: a bucket's refusal isn't the server's
    self.assertIsNone(uploader.refused)
    self.assertEqual(server.files['log.txt'], b'log\n')
    problem = uploader.problems()[0]
    self.assertIn('big.bin', problem)
    self.assertIn('AccessDenied', problem)
    self.assertIn('Admin → Storage', problem)
    self.assertNotIn('X-Amz-Signature', problem)

  def test_files_over_the_buckets_limit_are_not_sent_and_the_run_says_why(self):
    server = self.server(bucket_min_size=0, bucket_max_size=20)
    uploader = self.uploader(server)
    self.write('core.4242', b'a core dump, much too big for the bucket')
    self.write('result.bin', b'a result')
    self.assertFalse(uploader.finish())
    # not to the bucket, and not to the server instead; the rest of the run is kept
    self.assertEqual(sorted(server.bucket), ['result.bin'])
    self.assertEqual(server.files, {})
    self.assertEqual(uploader.problems(), ["core.4242 is too big: the project's bucket takes files up to 20 bytes, so it wasn't kept."])
    self.assertIsNone(uploader.refused)
    # asked once: not again while the file is the same
    plans = server.plans
    self.assertFalse(uploader.sync(final=True))
    self.assertEqual(server.plans, plans)

  def test_the_bucket_is_tried_again_when_it_is_busy(self):
    busy = '<Error><Code>SlowDown</Code><Message>Please reduce your request rate.</Message></Error>'
    server = self.server(bucket_min_size=10, bucket_errors={'big.bin': [(503, busy), (500, busy)]})
    uploader = self.uploader(server)
    self.write('big.bin', b'a big enough file')
    self.assertTrue(uploader.finish())
    self.assertEqual(server.bucket, {'big.bin': b'a big enough file'})

  def test_a_server_that_cant_sign_fails_the_big_files_only(self):
    refused = (502, {'error': "The server couldn't assume the role arn:aws:iam::1:role/qaboard", 'reason': 'bucket_refused'})
    server = self.server(bucket_min_size=10)
    uploader = self.uploader(server, live=['small.txt'])
    self.write('small.txt', b'small')
    self.write('big.bin', b'a big enough file')
    self.assertTrue(uploader.sync())  # learns that the project has a bucket
    server.plan_errors.extend([refused] * 8)
    self.assertFalse(uploader.finish())
    self.assertEqual(sorted(server.files), ['small.txt'])
    self.assertEqual(server.bucket, {})
    self.assertIn("assume the role", '\n'.join(uploader.problems()))

  def test_a_plan_that_fails_for_a_moment_is_asked_again(self):
    # e.g. the server couldn't assume the bucket's role for a moment, during a sync while the run goes on
    refused = (502, {'error': "The server couldn't assume the role arn:aws:iam::1:role/qaboard", 'reason': 'bucket_refused'})
    server = self.server(bucket_min_size=10)
    uploader = self.uploader(server, live=['*.bin'])
    self.write('small.txt', b'small')
    self.assertTrue(uploader.sync())
    self.write('big.bin', b'a big enough file')
    server.plan_errors.extend([refused] * 3)  # the live sync's retries exhausted
    self.assertFalse(uploader.sync())
    self.assertEqual((server.bucket, server.files.get('big.bin')), ({}, None))
    # the file didn't change: the last sync still sends it
    self.assertTrue(uploader.finish(), uploader.problems())
    self.assertEqual(server.bucket, {'big.bin': b'a big enough file'})

  def test_big_files_dont_go_to_the_server_when_the_plan_failed_for_a_moment(self):
    busy = (503, {'error': 'Restarting'})
    server = self.server(bucket_min_size=10)
    uploader = self.uploader(server, live=['*.bin'])
    self.write('small.txt', b'small')
    self.assertTrue(uploader.sync())
    self.write('big.bin', b'a big enough file')
    self.write('other.bin', b'another big file')
    server.plan_errors.extend([busy] * 3)
    self.assertFalse(uploader.sync())
    # not to the server, which would refuse them for good (413)
    self.assertNotIn('big.bin', server.files)
    self.assertTrue(uploader.finish(), uploader.problems())
    self.assertEqual(sorted(server.bucket), ['big.bin', 'other.bin'])

  def test_plans_from_earlier_chunks_are_kept_when_a_later_one_fails(self):
    busy = (503, {'error': 'Restarting'})
    server = self.server(bucket_min_size=10)
    uploader = self.uploader(server)
    self.write('a.bin', b'a big enough file')
    self.write('b.bin', b'another big file')
    # whether there is a bucket, then one chunk per file: the first is planned, the second fails
    server.plan_errors.extend([None, None] + [busy] * 20)
    with mock.patch.object(upload, 'PLAN_CHUNK', 1):
      self.assertFalse(uploader.sync(final=True))
    self.assertEqual(len(server.bucket), 1)
    self.assertEqual(len(uploader.failed), 1)
    self.assertEqual(server.files, {})

  def test_a_bucket_that_isnt_connected_anymore_fails_the_big_files_for_good(self):
    gone = (409, {'error': "The project's bucket isn't connected anymore.", 'reason': 'bucket_refused'})
    server = self.server(bucket_min_size=10)
    uploader = self.uploader(server, live=['*.bin'])
    self.write('small.txt', b'small')
    self.assertTrue(uploader.sync())
    self.write('big.bin', b'a big enough file')
    server.plan_errors.append(gone)
    self.assertFalse(uploader.sync())
    asked = len(server.requests)
    self.assertFalse(uploader.finish())
    # not asked again while the file is the same
    planned = [f['path'] for _, url, body, _ in server.requests[asked:] if url.endswith('/upload-plan') for f in body.get('files') or []]
    self.assertEqual((planned, server.bucket), ([], {}))
    self.assertIn("isn't connected", '\n'.join(uploader.problems()))

  def test_a_quota_stops_the_run_s_files(self):
    quota = (507, {'error': "The project group/repo used its 500 GB of storage.", 'reason': 'quota_exceeded', 'scope': 'project'})
    server = self.server(bucket_min_size=10, plan_errors=[quota])
    uploader = self.uploader(server)
    self.write('big.bin', b'a big enough file')
    self.assertFalse(uploader.finish())
    self.assertIn('500 GB', uploader.refused)
    self.assertEqual(uploader.problems(), [f"the server doesn't take the run's files: {uploader.refused}"])


class TestFilesSentInParts(UploaderTestCase):
  """Big files go to the bucket in parts (S3's multipart uploads): here parts of 4 bytes, 2 URLs per answer"""
  HUGE = b'0123456789abcdefghij-'  # 21 bytes: 6 parts, the last of 1 byte

  def parts_puts(self, server, path):
    """The parts the bucket received for a file: [part number]"""
    from urllib.parse import parse_qs, urlsplit
    return [int(parse_qs(urlsplit(url).query)['partNumber'][0]) for method, url, _, _ in server.requests
            if method == 'PUT' and url.startswith(f'/bucket/{path}?') and 'partNumber=' in url]

  def test_big_files_are_sent_in_parts_and_completed(self):
    server = self.server(bucket_min_size=5, part_min_size=16)
    uploader = self.uploader(server)
    self.write('huge.bin', self.HUGE)
    self.write('big.bin', b'not that big')
    self.write('log.txt', b'log\n')
    # one thread: the parts in order, to know which URLs it asks for
    with mock.patch.object(upload, 'WORKERS', 1):
      self.assertTrue(uploader.finish(), uploader.problems())
    self.assertEqual(server.bucket, {'huge.bin': self.HUGE, 'big.bin': b'not that big'})
    self.assertEqual(sorted(self.parts_puts(server, 'huge.bin')), [1, 2, 3, 4, 5, 6])
    self.assertEqual((server.uploads, server.aborted), ({}, []))
    self.assertEqual((uploader.sent_files, uploader.sent_to_bucket), (2, len(self.HUGE) + 12))
    # the client says it sends parts; the plan gave 2 URLs, it asked for the 4 others in 2 answers
    plan = next(body for method, url, body, _ in server.requests if url.endswith('/upload-plan') and body.get('files'))
    self.assertIs(plan["parts"], True)
    asked = [body["first"] for method, url, body, _ in server.requests if url.endswith('/upload-plan/parts')]
    self.assertEqual(asked, [3, 5])
    # parts never carry QA-Board's token
    self.assertFalse([1 for method, url, _, headers in server.requests if url.startswith('/bucket/') and 'Authorization' in headers])
    # nothing changed: nothing sent again
    puts = len(server.requests)
    self.assertTrue(uploader.sync(final=True))
    self.assertEqual(len([1 for _, url, _, _ in server.requests[puts:] if url.startswith('/bucket/')]), 0)

  def test_parts_are_read_from_the_file_by_offset(self):
    file = self.write('huge.bin', self.HUGE)
    part = upload.FilePart(file, 8, 4)
    self.assertEqual(len(part), 4)
    self.assertEqual(part.read(3) + part.read(10) + part.read(), b'89ab')
    part.close()

  def test_a_part_is_tried_again_alone(self):
    busy = '<Error><Code>SlowDown</Code><Message>Please reduce your request rate.</Message></Error>'
    server = self.server(bucket_min_size=5, part_min_size=16, bucket_errors={'huge.bin': [(503, busy)]})
    uploader = self.uploader(server)
    self.write('huge.bin', self.HUGE)
    self.assertTrue(uploader.finish(), uploader.problems())
    self.assertEqual(server.bucket, {'huge.bin': self.HUGE})
    # 6 parts, one of them twice
    self.assertEqual(len(self.parts_puts(server, 'huge.bin')), 7)

  def test_expired_urls_are_asked_for_again(self):
    expired = '<Error><Code>AccessDenied</Code><Message>Request has expired</Message></Error>'
    server = self.server(bucket_min_size=5, part_min_size=16, bucket_errors={'huge.bin': [(403, expired)]})
    uploader = self.uploader(server)
    self.write('huge.bin', self.HUGE)
    with mock.patch.object(upload, 'PART_URL_MARGIN', 3600 + 60):
      # every URL is already too old: each part asks for its own
      self.assertTrue(uploader.finish(), uploader.problems())
    self.assertEqual(server.bucket, {'huge.bin': self.HUGE})
    asked = [body["first"] for method, url, body, _ in server.requests if url.endswith('/upload-plan/parts')]
    self.assertEqual(len(asked), 7)

  def test_a_part_that_fails_drops_the_upload_and_only_its_file_fails(self):
    denied = '<Error><Code>AccessDenied</Code><Message>Access Denied</Message></Error>'
    server = self.server(bucket_min_size=5, part_min_size=16, bucket_errors={'huge.bin': [(403, denied)] * 50})
    uploader = self.uploader(server)
    self.write('huge.bin', self.HUGE)
    self.write('other.bin', b'another file')
    self.write('log.txt', b'log\n')
    self.assertFalse(uploader.finish())
    self.assertEqual(server.bucket, {'other.bin': b'another file'})
    self.assertEqual(server.files, {'log.txt': b'log\n'})
    self.assertIsNone(uploader.refused)
    # dropped, once per try (the last sync tries twice)
    self.assertEqual((server.uploads, server.aborted), ({}, ['huge.bin', 'huge.bin']))
    problem = uploader.problems()
    self.assertEqual(len(problem), 1)
    self.assertTrue(problem[0].startswith('huge.bin: ') and 'AccessDenied' in problem[0] and 'Admin → Storage' in problem[0], problem)

  def test_a_file_the_server_doesnt_complete_is_dropped_and_sent_again(self):
    server = self.server(bucket_min_size=5, part_min_size=16)
    uploader = self.uploader(server)
    self.write('huge.bin', self.HUGE)
    real = upload.request_json
    completions = []

    def first_completion_refused(server_url, path, **kwargs):
      if path.endswith('/upload-plan/complete') and not completions:
        completions.append(path)
        kwargs = {**kwargs, "json": {**kwargs["json"], "parts": kwargs["json"]["parts"][:-1]}}
      return real(server_url, path, **kwargs)

    with mock.patch.object(upload, 'request_json', first_completion_refused):
      self.assertTrue(uploader.finish(), uploader.problems())
    self.assertEqual(server.bucket, {'huge.bin': self.HUGE})
    self.assertEqual(server.aborted, ['huge.bin'])

  def test_a_run_the_server_stops_taking_fails_its_parts(self):
    ended = (409, {'error': 'The run has ended: its files don\'t change anymore.', 'reason': 'not_running'})
    server = self.server(bucket_min_size=5, part_min_size=16, parts_errors=[ended])
    uploader = self.uploader(server)
    self.write('huge.bin', self.HUGE)
    self.assertFalse(uploader.finish())
    self.assertIn('has ended', uploader.refused)
    self.assertEqual((server.bucket, server.aborted), ({}, ['huge.bin']))
