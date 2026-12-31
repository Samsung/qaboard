"""qaboard/installed.py says what importlib.metadata says, without importing it"""
import importlib.metadata
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import qaboard
from qaboard import installed

ENTRY_POINTS = """
# a comment
[console_scripts]
mysite = qaboard_site_mysite:main

[qaboard.site]
mysite = qaboard_site_mysite

[qaboard.hooks]
after_run = qaboard_site_mysite.hooks:Hooks.after_run
fix_permissions=qaboard_site_mysite.hooks:fix [extra]
"""


def as_tuples(entry_points):
  return [(e.name, e.value, e.group) for e in entry_points]


class TestEntryPoints(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.site, self.system = Path(tmp.name) / 'site', Path(tmp.name) / 'system'
    self.site.mkdir()
    self.system.mkdir()
    # without what is installed here, e.g. a site package: it has entry points too
    nothing_installed = [path for path in sys.path if not any(importlib.metadata.distributions(path=[path]))]
    self.environment = self.use_path(self.site, self.system, then=nothing_installed)

  def use_path(self, *path, then=None):
    """Puts folders at the start of sys.path (before `then`, by default what it has). Returns what it was"""
    before = sys.path
    patch = mock.patch.object(sys, 'path', [*map(str, path), *(sys.path if then is None else then)])
    patch.start()
    self.addCleanup(patch.stop)
    # on an instance: it isn't a classmethod in the first releases of Python 3.11
    importlib.metadata.MetadataPathFinder().invalidate_caches()
    return before

  def install(self, folder, name='qaboard_site_mysite-1.0.dist-info', entry_points=ENTRY_POINTS):
    (folder / name).mkdir()
    (folder / name / 'METADATA').write_text(f"Metadata-Version: 2.1\nName: {name.partition('-')[0]}\nVersion: 1.0\n")
    if entry_points is not None:
      (folder / name / 'entry_points.txt').write_text(entry_points)

  def assertSame(self, *groups):
    for group in groups:
      with self.subTest(group=group):
        self.assertEqual(sorted(as_tuples(installed.entry_points(group))), sorted(as_tuples(importlib.metadata.entry_points(group=group))))

  def test_this_environment(self):
    self.use_path(then=self.environment)
    self.assertSame(*{e.group for d in importlib.metadata.distributions() for e in d.entry_points}, 'qaboard.no-such-group')

  def test_site_package(self):
    self.install(self.site)
    self.install(self.site, 'other-2.0.egg-info', "[qaboard.site]\nother = other\n")
    self.install(self.site, 'nothing-2.0.dist-info', None)
    self.assertEqual(as_tuples(installed.entry_points('qaboard.hooks')), [
      ('after_run', 'qaboard_site_mysite.hooks:Hooks.after_run', 'qaboard.hooks'),
      ('fix_permissions', 'qaboard_site_mysite.hooks:fix [extra]', 'qaboard.hooks'),
    ])
    self.assertEqual(len(installed.entry_points('qaboard.site')), 2)
    self.assertSame('qaboard.site', 'qaboard.hooks', 'console_scripts', 'qaboard')

  def test_the_first_installed_wins(self):
    self.install(self.site)
    self.install(self.system, 'Qaboard.Site.MySite-0.9.dist-info', "[qaboard.site]\nold = old\n")
    self.assertEqual([e.name for e in installed.entry_points('qaboard.site')], ['mysite'])
    self.assertSame('qaboard.site')

  def test_load(self):
    (self.site / 'qaboard_site_mysite').mkdir()
    (self.site / 'qaboard_site_mysite' / '__init__.py').write_text("")
    (self.site / 'qaboard_site_mysite' / 'hooks.py').write_text("class Hooks:\n  after_run = 'after'\nfix = 'fix'\n")
    self.addCleanup(lambda: [sys.modules.pop(m) for m in list(sys.modules) if m.startswith('qaboard_site_mysite')])
    self.install(self.site)
    self.assertEqual([e.load() for e in installed.entry_points('qaboard.hooks')], ['after', 'fix'])
    self.assertEqual(installed.entry_points('qaboard.site')[0].load().__name__, 'qaboard_site_mysite')

  def test_what_we_leave_to_the_standard_library(self):
    zipped = self.site / 'packages.zip'
    with zipfile.ZipFile(zipped, 'w') as z:
      z.writestr('zipped-1.0.dist-info/METADATA', "Metadata-Version: 2.1\nName: zipped\nVersion: 1.0\n")
      z.writestr('zipped-1.0.dist-info/entry_points.txt', "[qaboard.site]\nzipped = zipped\n")
    egg = self.site / 'old-1.0-py3.11.egg'
    (egg / 'EGG-INFO').mkdir(parents=True)
    (egg / 'EGG-INFO' / 'PKG-INFO').write_text("Metadata-Version: 2.1\nName: old\nVersion: 1.0\n")
    (egg / 'EGG-INFO' / 'entry_points.txt').write_text("[qaboard.site]\nold = old\n")
    for path in (zipped, egg):
      self.use_path(path)
      self.assertIn(path.name.partition('-')[0].replace('packages.zip', 'zipped'), [e.name for e in installed.entry_points('qaboard.site')])
      self.assertSame('qaboard.site')


class TestVersion(unittest.TestCase):
  def test_checkout(self):
    self.assertRegex(qaboard.__version__, r'^\d+\.\d+')
    self.assertIn('__version__', dir(qaboard))

  def version_in(self, *metadata):
    """The version of a qaboard installed in a folder with this metadata"""
    with tempfile.TemporaryDirectory() as tmp:
      package = Path(tmp) / 'qaboard'
      package.mkdir()
      for name in ('__init__.py', 'installed.py'):
        (package / name).write_text((Path(installed.__file__).parent / name).read_text(encoding='utf-8'), encoding='utf-8')
      for name, version in metadata:
        (Path(tmp) / name).mkdir()
        (Path(tmp) / name / 'METADATA').write_text(f"Metadata-Version: 2.4\nName: qaboard\nVersion: {version}\n\nVersion: of the readme\n")
      code = "import sys, json, qaboard; v = qaboard.__version__; print(json.dumps([v, 'importlib.metadata' in sys.modules]))"
      out = subprocess.run([sys.executable, '-S', '-c', code], cwd=tmp, capture_output=True, text=True, check=True)
      return json.loads(out.stdout)

  def test_installed(self):
    self.assertEqual(self.version_in(('qaboard-3.1.0.dist-info', '3.1.0'), ('qaboard_site_x-9.dist-info', '9')), ['3.1.0', False])

  def test_not_sure(self):
    self.assertEqual(self.version_in(), ['unknown', True])
    version, asked = self.version_in(('qaboard-3.1.0.dist-info', '3.1.0'), ('qaboard-3.0.0.dist-info', '3.0.0'))
    self.assertIn(version, ('3.1.0', '3.0.0'))
    self.assertTrue(asked)


if __name__ == '__main__':
  unittest.main()
