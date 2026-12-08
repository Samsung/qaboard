"""
Tests for qaboard/run_files.py: a run's files fetched from the server, here its manifests for `qa check-bit-accuracy`.
The server is the fake one of test_active_run.py, serving files like nginx under /s/.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from qaboard import run_files
from qaboard.run_files import FETCHED_MARKER, fetched_manifests

from .test_active_run import FakeServer

RUN = {'id': 7, 'output_dir_url': '/s/runs/project/abc/ci/7', 'finished_at': '2026-11-19T10:00:00', 'is_pending': False}
OUTPUTS = b'{"result.bin": {"sha256": "00"}}'


class TestFetchedManifests(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    for patch in (mock.patch.dict(os.environ, {'XDG_CACHE_HOME': tmp.name}), mock.patch.object(run_files, 'RETRY_DELAYS', (0.0,))):
      patch.start()
      self.addCleanup(patch.stop)
    self.cache = Path(tmp.name)
    self.server = FakeServer()
    self.addCleanup(self.server.close)
    self.server.served[f"{RUN['output_dir_url']}/manifest.outputs.json"] = OUTPUTS
    self.warnings = []

  def fetch(self, run=RUN):
    return fetched_manifests(run, self.server.url, token='token', warn=self.warnings.append)

  def gets(self):
    return [path for method, path, _, _ in self.server.requests if method == 'GET']

  def test_fetches_the_manifests_once_per_finished_run(self):
    folder = self.fetch()
    self.assertTrue(folder.is_relative_to(self.cache / 'qaboard' / 'manifests'))
    self.assertEqual((folder / 'manifest.outputs.json').read_bytes(), OUTPUTS)
    # the run has no inputs' manifest: not an error
    self.assertFalse((folder / 'manifest.inputs.json').exists())
    self.assertTrue((folder / FETCHED_MARKER).exists())
    self.assertEqual(self.server.requests[0][3]['Authorization'], 'Bearer token')
    asked = len(self.server.requests)
    self.assertEqual(self.fetch(), folder)
    self.assertEqual(len(self.server.requests), asked)
    self.assertEqual(self.warnings, [])
    # nothing half-written left
    self.assertEqual(sorted(p.name for p in folder.iterdir()), sorted([FETCHED_MARKER, 'manifest.outputs.json']))

  def test_runs_done_again_are_fetched_again(self):
    first = self.fetch()
    again = self.fetch({**RUN, 'finished_at': '2026-11-20T10:00:00'})
    self.assertNotEqual(first, again)
    pending = {**RUN, 'is_pending': True}
    self.fetch(pending)
    asked = len(self.server.requests)
    # its manifests may still change
    self.fetch(pending)
    self.assertGreater(len(self.server.requests), asked)

  def test_runs_without_manifests(self):
    self.assertIsNone(self.fetch({**RUN, 'output_dir_url': '/s/runs/other'}))
    self.assertIsNone(fetched_manifests({**RUN, 'output_dir_url': None}, self.server.url))
    self.assertIsNone(fetched_manifests(RUN, None))
    self.assertEqual(self.warnings, [])

  def test_errors_are_warnings(self):
    refused = mock.Mock(status_code=403, headers={}, text='')
    refused.json.return_value = {'error': "You can't see this project", 'reason': 'missing_role'}
    with mock.patch('requests.Session.request', return_value=refused):
      self.assertIsNone(self.fetch())
    self.assertIn("You can't see this project", self.warnings[0])

  def test_busy_servers_are_asked_again(self):
    import requests
    original = requests.Session.request
    calls = []
    def flaky(method, url, **kwargs):
      calls.append(url)
      if len(calls) == 1:
        raise requests.ConnectionError('reset')
      return original(requests.Session(), method, url, **kwargs)
    with mock.patch('requests.Session.request', side_effect=flaky):
      folder = self.fetch()
    self.assertEqual((folder / 'manifest.outputs.json').read_bytes(), OUTPUTS)
    self.assertEqual(calls[0], calls[1])


if __name__ == '__main__':
  unittest.main()


class TestLocalPath(unittest.TestCase):
  """`run.local_path(name)`: the file in the run's folder when it is here, else a copy fetched once"""
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    for patch in (mock.patch.dict(os.environ, {'XDG_CACHE_HOME': tmp.name}), mock.patch.object(run_files, 'RETRY_DELAYS', (0.0,))):
      patch.start()
      self.addCleanup(patch.stop)
    self.tmp = Path(tmp.name)
    self.server = FakeServer()
    self.addCleanup(self.server.close)
    self.url = RUN['output_dir_url']
    self.server.served[f"{self.url}/checkpoints/last.pt"] = b'weights'

  def local_path(self, name, run=RUN, **kwargs):
    return run_files.local_path(self.server.url, run, name, token='token', **kwargs)

  def gets(self, name):
    return [path for method, path, _, _ in self.server.requests if method == 'GET' and path.endswith(name)]

  def test_the_file_of_a_mounted_folder_is_not_fetched(self):
    folder = self.tmp / 'run'
    (folder / 'checkpoints').mkdir(parents=True)
    (folder / 'checkpoints/last.pt').write_bytes(b'here')
    self.assertEqual(self.local_path('checkpoints/last.pt', folder=folder), folder / 'checkpoints/last.pt')
    self.assertEqual(self.server.requests, [])

  def test_fetched_once_for_a_finished_run(self):
    path = self.local_path('checkpoints/last.pt', folder=Path('/not/mounted/here'))
    self.assertEqual(path.read_bytes(), b'weights')
    self.assertIn(self.tmp / 'qaboard/files', path.parents)
    self.assertEqual(self.local_path('checkpoints/last.pt'), path)
    self.assertEqual(len(self.gets('last.pt')), 1)
    # a run done again is another attempt
    again = self.local_path('checkpoints/last.pt', run={**RUN, 'finished_at': '2026-11-20T10:00:00'})
    self.assertNotEqual(again, path)

  def test_fetched_each_time_while_the_run_writes(self):
    run = {**RUN, 'is_pending': True, 'finished_at': None}
    self.local_path('checkpoints/last.pt', run=run)
    self.server.served[f"{self.url}/checkpoints/last.pt"] = b'newer'
    self.assertEqual(self.local_path('checkpoints/last.pt', run=run).read_bytes(), b'newer')

  def test_processes_that_ask_at_once_fetch_it_once(self):
    import threading
    started, release = threading.Event(), threading.Event()
    fetch = run_files.fetch_file
    fetched = []

    def slow_fetch(*args, **kwargs):
      fetched.append(args[2])
      started.set()
      release.wait(10)
      return fetch(*args, **kwargs)
    results = []
    with mock.patch.object(run_files, 'fetch_file', slow_fetch):
      threads = [threading.Thread(target=lambda: results.append(self.local_path('checkpoints/last.pt'))) for _ in range(3)]
      for thread in threads:
        thread.start()
      self.assertTrue(started.wait(10))
      release.set()
      for thread in threads:
        thread.join(20)
    self.assertEqual(len(set(results)), 1)
    self.assertEqual(results[0].read_bytes(), b'weights')
    # (and the run's manifest, once, for the file's size)
    self.assertEqual([name for name in fetched if name != 'manifest.outputs.json'], ['checkpoints/last.pt'])
    # nothing is left next to it
    self.assertEqual([p.name for p in results[0].parent.iterdir()], ['last.pt'])

  def test_a_copy_shorter_than_the_manifest_says_is_not_kept(self):
    import json
    self.server.served[f"{self.url}/manifest.outputs.json"] = json.dumps({
      'checkpoints/last.pt': {'st_size': 4096}, 'notes.txt': {'st_size': 5}, 'big.bin': {'st_size': 3},
    }).encode()
    with self.assertRaisesRegex(run_files.ResultsError, 'got 7 bytes'):
      self.local_path('checkpoints/last.pt')
    self.assertFalse(list((self.tmp / 'qaboard/files').rglob('last.pt')))
    # text files are listed with their line ends normalized: the file can be longer than listed
    self.server.served[f"{self.url}/notes.txt"] = b'a\r\nb\r\n'
    self.server.served[f"{self.url}/big.bin"] = b'abc'
    self.assertEqual(self.local_path('notes.txt').read_bytes(), b'a\r\nb\r\n')
    self.assertEqual(self.local_path('big.bin').read_bytes(), b'abc')

  def test_no_such_file(self):
    with self.assertRaisesRegex(FileNotFoundError, 'has no such file'):
      self.local_path('missing.bin')
    with self.assertRaises(FileNotFoundError):
      run_files.local_path(None, RUN, 'checkpoints/last.pt')

  def test_paths_stay_in_the_run(self):
    for name in ('../other/secret', '/etc/passwd', '', '.', 'a/../../b'):
      with self.assertRaises(ValueError, msg=name):
        self.local_path(name)
    self.assertEqual(self.server.requests, [])

  def test_a_folder_is_what_the_manifest_lists_in_it(self):
    import json
    self.server.served[f"{self.url}/checkpoints/best.pt"] = b'best'
    self.server.served[f"{self.url}/manifest.outputs.json"] = json.dumps({
      'checkpoints/last.pt': {'md5': '00'},
      'checkpoints/best.pt': {'st_size': 4},
      'log.txt': {},
    }).encode()
    folder = self.local_path('checkpoints')
    self.assertEqual(sorted(p.name for p in folder.iterdir()), ['best.pt', 'last.pt'])
    self.assertEqual(self.gets('log.txt'), [])

  def test_the_least_recently_used_files_are_removed_over_the_limit(self):
    old = self.local_path('checkpoints/last.pt')
    os.utime(old, (1, 1))
    self.server.served[f"{self.url}/big.bin"] = b'x' * 100
    other = {**RUN, 'id': 8}
    with mock.patch.dict(os.environ, {'QABOARD_CACHE_MAX_GB': '1e-7'}):  # 100 bytes
      new = self.local_path('big.bin', run=other)
    self.assertTrue(new.exists())
    self.assertFalse(old.exists())
    # what was just asked for stays, whatever its size
    with mock.patch.dict(os.environ, {'QABOARD_CACHE_MAX_GB': '1e-9'}):
      self.server.served[f"{self.url}/c.bin"] = b'x' * 50
      self.assertTrue(self.local_path('c.bin', run=other).exists())
      self.assertTrue(new.exists())
