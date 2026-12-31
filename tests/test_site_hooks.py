"""What a site package does when a run ends (qaboard/site_hooks.py)"""
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from qaboard import site_hooks


class TestAfterRun(unittest.TestCase):
  def install(self, ignored=False, **hooks):
    """Those given an exception don't load"""
    entry_points = [SimpleNamespace(name=name, load=mock.Mock(side_effect=[hook])) for name, hook in hooks.items()]
    for patch in (mock.patch.object(site_hooks, 'site_entry_points', return_value=entry_points),
                  mock.patch.dict(os.environ, {'QABOARD_IGNORE_SITE': '1' if ignored else ''})):
      patch.start()
      self.addCleanup(patch.stop)
    site_hooks.after_run_hooks.cache_clear()
    self.addCleanup(site_hooks.after_run_hooks.cache_clear)

  def test_calls_them_with_the_run_and_its_manifests(self):
    first, second, other = mock.Mock(), mock.Mock(), mock.Mock()
    self.install(after_run=first, fix_permissions=other, after_run_database=second)
    site_hooks.after_run('run', {'in': {}}, {'out': {}})
    for hook in (first, second):
      hook.assert_called_once_with('run', {'in': {}}, {'out': {}})
    other.assert_not_called()

  def test_one_that_fails_only_warns(self):
    last = mock.Mock()
    self.install(after_run_a=ImportError('no such module'), after_run_b=mock.Mock(side_effect=OSError('database down')), after_run_c=last)
    with mock.patch('qaboard.ui.warning') as warning:
      site_hooks.after_run('run', {}, {})
    said = [call[0][0] for call in warning.call_args_list]
    self.assertEqual(len(said), 2, said)
    self.assertIn('no such module', said[0])
    self.assertIn('database down', said[1])
    last.assert_called_once()

  def test_not_with_ignore_site(self):
    hook = mock.Mock()
    self.install(after_run=hook, ignored=True)
    site_hooks.after_run('run', {}, {})
    hook.assert_not_called()


if __name__ == '__main__':
  unittest.main()
