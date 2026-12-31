"""Tests of qaboard/file_stats.py, and of how manifests list runs' files (manifests.py)"""
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from qaboard import file_stats, manifests


class TestFileStats(unittest.TestCase):
  def test_in_order_with_threads_or_not(self):
    self.assertEqual(file_stats.in_threads(lambda i: i * 2, range(500)), [i * 2 for i in range(500)])
    threads = set()
    def slow(i):
      threads.add(threading.get_ident())
      time.sleep(0.001)
      return i * 2
    # the first ones say that the filesystem is slow
    self.assertEqual(file_stats.in_threads(slow, range(100)), [i * 2 for i in range(100)])
    self.assertGreater(len(threads), 1)
    self.assertEqual(file_stats.in_threads(slow, []), [])

  def test_stats_of_what_isnt_there(self):
    with tempfile.TemporaryDirectory() as folder:
      file, link = Path(folder) / 'file', Path(folder) / 'link'
      file.write_text('12345')
      link.symlink_to('missing')
      sizes = [stat and stat.st_size for stat in file_stats.stat_many([file, link, Path(folder) / 'missing', 'nul\0'])]
      self.assertEqual(sizes, [5, None, None, None])
      self.assertIsNotNone(file_stats.stat_many([link], follow_symlinks=False)[0])


class TestManifestsFiles(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name) / 'run'
    for name in ('out.png', 'log.txt', 'sub/out.txt', 'sub/deep/a.bin', 'sub/log.txt', '.hidden/x', '.qaboard/changes', 'sub/.qaboard/y', '.nfs000001',
                 'left.bag', 'changed.bag', 'sub/latest_attempt.txt'):
      (self.folder / name).parent.mkdir(parents=True, exist_ok=True)
      (self.folder / name).write_text(name)
    (self.folder / 'link').symlink_to(self.folder / 'out.png')
    (self.folder / 'folder').symlink_to(self.folder / 'sub')
    (self.folder / 'broken').symlink_to('missing')
    stat = os.stat(self.folder / 'left.bag')
    (self.folder / '.qaboard/left-out.json').write_text(json.dumps({'left.bag': [stat.st_size, stat.st_mtime_ns], 'changed.bag': [1, 1]}))

  def test_lists_the_runs_files(self):
    expected = {'out.png', 'sub/out.txt', 'sub/deep/a.bin', '.hidden/x', 'sub/.qaboard/y', 'link', 'changed.bag'}
    manifest = manifests.outputs_manifest(self.folder, compute_hashes=False)
    self.assertEqual(manifest, {name: {'st_size': os.stat(self.folder / name).st_size} for name in expected})
    hashed = manifests.outputs_manifest(self.folder)
    self.assertEqual({name: info['st_size'] for name, info in hashed.items()}, {name: info['st_size'] for name, info in manifest.items()})
    self.assertTrue(all(info['md5'] for info in hashed.values()))
    self.assertEqual(manifests.outputs_manifest(self.folder / 'missing'), {})

  def test_sites_leave_files_out(self):
    site = manifests.SiteManifests('site', leaves_out=lambda path, config: path == self.folder / config['skip'])
    with mock.patch.object(manifests, 'site_manifests', lambda: (site,)):
      self.assertNotIn('sub/out.txt', manifests.outputs_manifest(self.folder, {'skip': 'sub/out.txt'}, compute_hashes=False))

  def test_a_stat_per_file_to_refresh(self):
    manifests.save_outputs_manifest(self.folder)
    (self.folder / 'out.png').write_text('longer than it was')
    asked = []
    stat = os.stat
    with mock.patch.object(os, 'stat', lambda path, **kwargs: asked.append(str(path)) or stat(path, **kwargs)):
      manifests.save_outputs_manifest(self.folder, compute_hashes=False)
    saved = json.loads((self.folder / 'manifest.outputs.json').read_text())
    # the others didn't change: they keep their hash
    self.assertNotIn('md5', saved['out.png'])
    self.assertTrue(saved['sub/out.txt']['md5'] and saved['link'].get('md5') is None)
    self.assertEqual(asked.count(str(self.folder / 'sub/out.txt')), 1)
