"""
Tests for the check for new qaboard versions.
"""
import unittest


class TestVersionKey(unittest.TestCase):
  def test_order(self):
    from qaboard.check_for_updates import version_key
    ordered = ['1.1.1', '1.2.0rc1', '1.2.0.dev3+g1234', '1.2', '1.2.0.post1', '1.2.1', '1.10.0', '2.0.0a1']
    # dev and rc versions of the same release are both before it, in no particular order between them
    keys = [version_key(v) for v in ordered]
    self.assertLess(keys[0], keys[1])
    self.assertEqual(keys[1], keys[2])
    self.assertLess(keys[2], keys[3])
    for a, b in zip(keys[3:], keys[4:]):
      self.assertLess(a, b)
    self.assertEqual(version_key('1.2'), version_key('1.2.0'))
    self.assertEqual(version_key('v1.2.0'), version_key('1.2.0'))

  def test_unknown(self):
    from qaboard.check_for_updates import version_key
    self.assertIsNone(version_key('unknown'))
    self.assertIsNone(version_key(''))


class TestCheckForUpdates(unittest.TestCase):
  """`qa` says when a newer qaboard is out, and never waits for the check"""
  def setUp(self):
    import os
    import tempfile
    from pathlib import Path
    from unittest import mock
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.config_dir = Path(tmp.name) / 'qaboard'
    self.cache = self.config_dir / 'latest-version'
    env = {k: v for k, v in os.environ.items() if k != 'QA_NO_CHECK_FOR_UPDATES'}
    for patch in (mock.patch.dict(os.environ, env, clear=True), mock.patch('qaboard.site_config.user_config_dir', return_value=self.config_dir),
                  mock.patch('qaboard.__version__', '1.0.0')):
      patch.start()
      self.addCleanup(patch.stop)

  def check(self, latest=None, wait=True):
    """check_for_updates() with the latest version that a check would find (None: it fails); returns (thread, stderr)"""
    import io
    from contextlib import redirect_stderr
    from unittest import mock
    from qaboard.check_for_updates import check_for_updates
    stderr = io.StringIO()
    with mock.patch('qaboard.check_for_updates.latest_qaboard_version', return_value=latest) as asked, redirect_stderr(stderr):
      thread = check_for_updates()
      if thread and wait:
        thread.join(5)
    self.asked = asked.call_count
    return thread, stderr.getvalue()

  def cached(self):
    import json
    return json.loads(self.cache.read_text())

  def write_cache(self, version, hours_ago, **extra):
    import json
    import time
    self.config_dir.mkdir(parents=True, exist_ok=True)
    self.cache.write_text(json.dumps({"version": version, "when_checked": time.time() - hours_ago * 3600, **extra}))

  def test_never_waits_for_the_check(self):
    import threading
    import time
    from unittest import mock
    from qaboard.check_for_updates import check_for_updates
    answered = threading.Event()
    def slow(quiet=False):
      answered.wait(10) # e.g. no network: DNS and the timeout
      return '2.0.0'
    with mock.patch('qaboard.check_for_updates.latest_qaboard_version', side_effect=slow):
      started = time.monotonic()
      thread = check_for_updates()
      self.assertLess(time.monotonic() - started, 1)
      self.assertTrue(thread.daemon)
      self.assertFalse(self.cache.exists())
      answered.set()
      thread.join(5)
    self.assertEqual(self.cached()['version'], '2.0.0')

  def test_the_next_command_says_what_it_found(self):
    thread, stderr = self.check('2.0.0')
    self.assertIsNotNone(thread)
    self.assertEqual(stderr, '')
    thread, stderr = self.check('3.0.0')
    # checked less than a day ago: we don't ask again
    self.assertIsNone(thread)
    self.assertEqual(self.asked, 0)
    self.assertIn('qaboard 2.0.0 is available. Upgrade with `pip install --upgrade qaboard`', stderr)

  def test_failures_are_remembered_for_a_day(self):
    self.write_cache('2.0.0', hours_ago=25)
    thread, stderr = self.check(None)
    self.assertIsNotNone(thread)
    self.assertEqual(self.asked, 1)
    # the version found before is still said, quietly about the failure
    self.assertIn('qaboard 2.0.0 is available', stderr)
    self.assertNotIn('warning', stderr)
    self.assertEqual({k: self.cached()[k] for k in ('version', 'failed')}, {'version': '2.0.0', 'failed': True})
    thread, _ = self.check(None)
    self.assertIsNone(thread)
    self.assertEqual(self.asked, 0)

  def test_asks_again_after_a_day_or_a_bad_cache(self):
    for cache in ('{"version": "1.0.0", "when_checked": 0}', '{"version": "1.0.0", "when_checked": 1e12}', '{not json', '[]'):
      with self.subTest(cache=cache):
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.cache.write_text(cache)
        thread, stderr = self.check('1.0.0')
        self.assertIsNotNone(thread)
        self.assertEqual(stderr, '')
        self.assertEqual(self.cached()['version'], '1.0.0')

  def test_up_to_date(self):
    self.write_cache('1.0.0', hours_ago=1)
    self.assertEqual(self.check('1.0.0'), (None, ''))

  def test_opt_out(self):
    import os
    from unittest import mock
    with mock.patch.dict(os.environ, {'QA_NO_CHECK_FOR_UPDATES': '1'}):
      self.assertEqual(self.check('2.0.0'), (None, ''))
    self.assertFalse(self.cache.exists())

  def test_qa_doctor(self):
    from unittest import mock
    from qaboard.doctor import latest_version
    def doctor(found):
      with mock.patch('qaboard.check_for_updates.latest_qaboard_version', return_value=found) as asked:
        return latest_version(), asked.call_count
    self.assertEqual(doctor('2.0.0'), ('2.0.0', 1))
    self.write_cache('2.0.0', hours_ago=30)
    self.assertEqual(doctor('3.0.0'), ('2.0.0', 0))
    # when the last check failed, doctor asks itself, else says what an earlier check found
    self.write_cache('2.0.0', hours_ago=1, failed=True)
    self.assertEqual(doctor('3.0.0'), ('3.0.0', 1))
    self.assertEqual(doctor(None), ('2.0.0', 1))


if __name__ == '__main__':
  unittest.main()
