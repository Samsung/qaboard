"""
Regression tests for cross-platform bit-accuracy hashing.

`qaboard.manifests.file_info` records the EOL-normalized md5/st_size of plaintext files on EVERY platform, so all
manifests share one convention and strict comparison passes. A site package can say otherwise for some of its projects,
and adds what it knows of its formats: TestSiteManifests.

Note: we never patch the global `os.name` — Python 3.14's pathlib picks the
path flavour from it, which breaks tempfile paths. The "windows" simulations
below patch only `qaboard.manifests.os`.
"""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from qaboard import manifests
from qaboard.manifests import file_info

CRLF_CONTENT = b'line one\r\nline two\r\nline three\r\n'
LF_CONTENT = CRLF_CONTENT.replace(b'\r\n', b'\n')


class FakeWindowsOs:
  """Stands in for qaboard.manifests.os when simulating a Windows host.

  These shims only vary `os.name`, they do not simulate a real Windows host
  (paths, filesystem and line endings stay POSIX).
  """
  name = 'nt'

  def __getattr__(self, item):
    return getattr(os, item)


class FakeLinuxOs:
  name = 'posix'

  def __getattr__(self, item):
    return getattr(os, item)


class TestDefaultRecordingConvention(unittest.TestCase):
  """By default, every platform records the normalized form (the decided
  convention): the same unchanged CRLF-content plaintext file yields identical
  manifests on Linux and Windows, and strict comparison passes."""

  def test_crlf_txt_normalizes_on_linux(self):
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / 'regs.txt'
      path.write_bytes(CRLF_CONTENT)
      with mock.patch.object(manifests, 'os', FakeLinuxOs()):
        info = file_info(path)
      self.assertEqual(info['md5'], hashlib.md5(LF_CONTENT).hexdigest())
      self.assertEqual(info['st_size'], len(LF_CONTENT))

  def test_crlf_txt_normalizes_on_windows(self):
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / 'regs.txt'
      path.write_bytes(CRLF_CONTENT)
      with mock.patch.object(manifests, 'os', FakeWindowsOs()):
        info = file_info(path)
      self.assertEqual(info['md5'], hashlib.md5(LF_CONTENT).hexdigest())
      self.assertEqual(info['st_size'], len(LF_CONTENT))

  def test_crlf_hex_normalizes_on_linux(self):
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / 'noise.hex'
      path.write_bytes(CRLF_CONTENT)
      with mock.patch.object(manifests, 'os', FakeLinuxOs()):
        info = file_info(path)
      self.assertEqual(info['md5'], hashlib.md5(LF_CONTENT).hexdigest())
      self.assertEqual(info['st_size'], len(LF_CONTENT))

  def test_crlf_hex_normalizes_on_windows(self):
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / 'noise.hex'
      path.write_bytes(CRLF_CONTENT)
      with mock.patch.object(manifests, 'os', FakeWindowsOs()):
        info = file_info(path)
      self.assertEqual(info['md5'], hashlib.md5(LF_CONTENT).hexdigest())
      self.assertEqual(info['st_size'], len(LF_CONTENT))

  def test_identical_across_platforms(self):
    # the delivery scenario: both legs record the normalized form of the same
    # unchanged CRLF hex file, so their manifests match under strict comparison
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / 'noise.hex'
      path.write_bytes(CRLF_CONTENT)
      with mock.patch.object(manifests, 'os', FakeWindowsOs()):
        windows_info = file_info(path)
      with mock.patch.object(manifests, 'os', FakeLinuxOs()):
        linux_info = file_info(path)
      self.assertEqual(windows_info, linux_info)
      self.assertEqual(windows_info['md5'], hashlib.md5(LF_CONTENT).hexdigest())

  def test_matches_a_normalized_reference_manifest(self):
    # simulates the migrated delivery: the stored reference manifest holds the
    # normalized hashes, and a fresh recording on any platform matches it
    with tempfile.TemporaryDirectory() as tmp:
      reference = Path(tmp) / 'reference.hex'
      reference.write_bytes(CRLF_CONTENT)
      stored = {'md5': hashlib.md5(LF_CONTENT).hexdigest(), 'st_size': len(LF_CONTENT)}
      with mock.patch.object(manifests, 'os', FakeLinuxOs()):
        fresh = file_info(reference)
      self.assertEqual(fresh['md5'], stored['md5'])
      self.assertEqual(fresh['st_size'], stored['st_size'])

  def test_binaries_are_not_normalized(self):
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / 'noise.bin'
      path.write_bytes(CRLF_CONTENT)
      info = file_info(path)
      self.assertEqual(info['st_size'], len(CRLF_CONTENT))
      self.assertEqual(info['md5'], hashlib.md5(CRLF_CONTENT).hexdigest())

  def test_bytes_that_are_not_utf8_are_kept(self):
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / 'regs.txt'
      path.write_bytes(b'a\xff\r\nb\r')
      info = file_info(path)
      self.assertEqual(info['md5'], hashlib.md5(b'a\xff\nb\n').hexdigest())

  def test_files_with_nul_bytes_stay_raw(self):
    # with bit_accuracy.binary, every file it doesn't list is plaintext
    config = {'bit_accuracy': {'binary': ['.bin']}}
    content = b'\x89PNG\r\n\x1a\n\x00\x00\r\x00'
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / 'image.png'
      path.write_bytes(content)
      info = file_info(path, config=config)
      self.assertEqual(info['md5'], hashlib.md5(content).hexdigest())

  def test_normalize_eof_false_keeps_raw(self):
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / 'regs.txt'
      path.write_bytes(CRLF_CONTENT)
      with mock.patch.object(manifests, 'os', FakeWindowsOs()):
        info = file_info(path, normalize_eof=False)
      self.assertEqual(info['md5'], hashlib.md5(CRLF_CONTENT).hexdigest())
      self.assertEqual(info['st_size'], len(CRLF_CONTENT))

  def test_no_copy_without_hashes(self):
    # the server refreshes running outputs' manifests without hashes, often:
    # plaintext files must not be copied and hashed there
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / 'regs.txt'
      path.write_bytes(CRLF_CONTENT)
      with mock.patch.object(manifests, 'eol_normalized_copy') as copy:
        info = file_info(path, compute_hashes=False)
      copy.assert_not_called()
      self.assertEqual(info, {'st_size': len(CRLF_CONTENT)})

  def test_project_config_classifying_hex_binary_stays_raw(self):
    # a project config (bit_accuracy.binary) re-classifies .hex as binary, and
    # the normalization must not override the project's explicit classification
    config = {'bit_accuracy': {'binary': ['.hex']}}
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / 'noise.hex'
      path.write_bytes(CRLF_CONTENT)
      with mock.patch.object(manifests, 'os', FakeLinuxOs()):
        linux_info = file_info(path, config=config)
      with mock.patch.object(manifests, 'os', FakeWindowsOs()):
        windows_info = file_info(path, config=config)
      self.assertEqual(linux_info['md5'], hashlib.md5(CRLF_CONTENT).hexdigest())
      self.assertEqual(windows_info, linux_info)

  def test_hex_is_plaintext_by_default(self):
    # revert of cac377a: excluding .hex from the defaults was defeated anyway by
    # project configs re-classifying it as plaintext (bit_accuracy.binary)
    self.assertIn('.hex', manifests.default_plaintext)


class TestSiteManifests(unittest.TestCase):
  """What an installed site package adds to manifests: its `qaboard.manifests` entry point"""

  def install(self, *modules, ignored=False):
    entry_points = [SimpleNamespace(name=f'site{i}', load=mock.Mock(side_effect=[module])) for i, module in enumerate(modules)]
    for patch in (mock.patch.object(manifests, 'site_entry_points', return_value=entry_points),
                  mock.patch.dict(os.environ, {'QABOARD_IGNORE_SITE': '1' if ignored else ''})):
      patch.start()
      self.addCleanup(patch.stop)
    manifests.site_manifests.cache_clear()
    self.addCleanup(manifests.site_manifests.cache_clear)

  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.dir = Path(tmp.name)

  def write(self, name, content=CRLF_CONTENT):
    path = self.dir / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path

  def test_adds_what_it_knows_of_its_formats(self):
    asked = []
    def file_info_(path):
      asked.append(path.name)
      # what hashes and sizes are is QA-Board's
      return {'width': 4, 'md5_data': manifests.md5_hex(path, 2), 'md5': 'mine', 'st_size': -1}
    self.install(SimpleNamespace(EXTENSIONS={'RAW'}, file_info=file_info_))
    expected = {'st_size': 4, 'md5': hashlib.md5(b'1234').hexdigest(), 'md5_data': hashlib.md5(b'12').hexdigest(), 'width': 4}
    self.assertEqual(file_info(self.write('a.raw', b'1234')), expected)
    self.assertEqual(file_info(self.write('b.RAW', b'1234')), expected)
    self.assertEqual(set(file_info(self.write('a.png', b'1234'))), {'st_size', 'md5'})
    # no hashes to compare: we don't read the files
    self.assertEqual(file_info(self.dir / 'a.raw', compute_hashes=False), {'st_size': 4})
    self.assertEqual(asked, ['a.raw', 'b.RAW'])

  def test_files_it_cannot_read_keep_their_md5(self):
    def file_info_(path):
      return json.loads('{"setfile": "c:\\Projects"}')
    self.install(SimpleNamespace(EXTENSIONS=['.raw'], file_info=file_info_))
    with mock.patch('qaboard.ui.warning') as warning:
      self.assertEqual(file_info(self.write('a.raw', b'1')), {'st_size': 1, 'md5': hashlib.md5(b'1').hexdigest()})
    warning.assert_called_once()
    self.assertIn('Invalid \\escape', warning.call_args[0][0])

  def test_has_rules_for_its_projects(self):
    legacy, other = {'project': {'name': 'legacy'}}, {'project': {'name': 'other'}}
    is_legacy = lambda config: config.get('project', {}).get('name') == 'legacy'
    self.install(SimpleNamespace(
      normalizes_line_endings=lambda config: not is_legacy(config),
      leaves_out=lambda path, config: is_legacy(config) and path.name == 'tool.log',
    ))
    self.write('tool.log')
    self.write('sub/regs.txt')
    raw, normalized = hashlib.md5(CRLF_CONTENT).hexdigest(), hashlib.md5(LF_CONTENT).hexdigest()
    listed = {name: manifests.outputs_manifest(self.dir, config) for name, config in (('legacy', legacy), ('other', other), ('none', None))}
    self.assertEqual({name: set(files) for name, files in listed.items()},
                     {'legacy': {'sub/regs.txt'}, 'other': {'tool.log', 'sub/regs.txt'}, 'none': {'tool.log', 'sub/regs.txt'}})
    self.assertEqual([listed[name]['sub/regs.txt']['md5'] for name in ('legacy', 'other', 'none')], [raw, normalized, normalized])

  def test_one_that_does_not_load_is_skipped(self):
    self.install(ImportError('no module named my_raws'), SimpleNamespace(EXTENSIONS={'.raw'}, file_info=lambda path: {'width': 4}))
    with mock.patch('qaboard.ui.warning') as warning:
      self.assertEqual(file_info(self.write('a.raw'))['width'], 4)
      file_info(self.write('b.raw'))
    warning.assert_called_once()
    self.assertIn('my_raws', warning.call_args[0][0])

  def test_not_with_ignore_site(self):
    self.install(SimpleNamespace(EXTENSIONS={'.raw'}, file_info=lambda path: {'width': 4}), ignored=True)
    self.assertNotIn('width', file_info(self.write('a.raw')))


class TestIgnore(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.dirs = []
    for name, content in (('new', 'new'), ('ref', 'ref')):
      directory = Path(tmp.name) / name
      # all the files differ between the two runs
      for path in ('out.txt', 'debug/out.txt', 'stages/debug', 'stages/out.txt'):
        (directory / path).parent.mkdir(parents=True, exist_ok=True)
        (directory / path).write_text(f'{content} {path}')
      manifest = {path: {'md5': f'{content}-{path}', 'st_size': 1} for path in ('out.txt', 'debug/out.txt', 'stages/debug', 'stages/out.txt')}
      (directory / 'manifest.outputs.json').write_text(json.dumps(manifest))
      self.dirs.append(directory)

  def test_ignore_matches_path_prefixes(self):
    """With or without manifests, files whose path starts with an ignore pattern are not checked"""
    from qaboard.bit_accuracy import cmpfiles, cmpmanifests
    new, ref = self.dirs
    ignore = ['debug', 'stages/out', 'manifest.outputs.json']
    expected = {Path('out.txt'), Path('stages/debug')}
    with_manifests = cmpmanifests(new / 'manifest.outputs.json', ref / 'manifest.outputs.json', ignore=ignore)
    without_manifests = cmpfiles(new, ref, ignore=ignore)
    self.assertEqual(with_manifests['mismatch'], expected)
    self.assertEqual(without_manifests['mismatch'], expected)

  def test_identical_files_match_without_manifests(self):
    from qaboard.bit_accuracy import cmpfiles
    new, ref = self.dirs
    (new / 'same.txt').write_text('same')
    (ref / 'same.txt').write_text('same')
    result = cmpfiles(new, ref, patterns=['same.txt'])
    self.assertEqual(result['match'], {Path('same.txt')})
    self.assertEqual(result['mismatch'], set())


class TestMissingHashes(unittest.TestCase):
  """Runs that were killed have no hashes in their manifest: we can't say their files are the same"""

  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.new, self.ref = Path(tmp.name) / 'new', Path(tmp.name) / 'ref'
    self.new.mkdir()
    self.ref.mkdir()

  def compare(self, new, ref):
    from qaboard.bit_accuracy import cmpmanifests
    paths = [directory / 'manifest.outputs.json' for directory in (self.new, self.ref)]
    for path, manifest in zip(paths, (new, ref)):
      path.write_text(json.dumps(manifest))
    return {k: {str(f) for f in v} for k, v in cmpmanifests(*paths).items() if v}

  def test_without_the_files_we_cant_tell(self):
    names = ('a.png', 'a.hex', 'a.raw', 'a.txt')
    sizes = {name: {'st_size': 1} for name in names}
    hashes = {name: {'st_size': 1, 'md5': 'a'} for name in names}
    for new, ref in ((sizes, sizes), (sizes, hashes), (hashes, sizes)):
      self.assertEqual(self.compare(new, ref), {'unknown': set(names)})
    self.assertEqual(self.compare(hashes, hashes), {'match': set(names)})
    self.assertEqual(self.compare({'a.png': {'st_size': 1}}, {'a.png': {'st_size': 2}}), {'mismatch': {'a.png'}})

  def test_files_that_are_still_there_are_read(self):
    for name, content in (('same.txt', 'same'), ('changed.txt', 'new!'), ('same.hex', '00')):
      (self.new / name).write_text(content)
      (self.ref / name).write_text('ref!' if name == 'changed.txt' else content)
    sizes = {name: {'st_size': (self.new / name).stat().st_size} for name in ('same.txt', 'changed.txt', 'same.hex')}
    self.assertEqual(self.compare(sizes, sizes), {'match': {'same.txt', 'same.hex'}, 'mismatch': {'changed.txt'}})

  def test_hex_files_without_the_hash_of_their_pixels_compare_whole_files(self):
    self.assertEqual(self.compare({'a.hex': {'md5': '1'}}, {'a.hex': {'md5': '2'}}), {'mismatch': {'a.hex'}})
    # their footers can change, not their pixels
    pixels = {'md5_data': 'p', 'width': 2}
    self.assertEqual(self.compare({'a.hex': {'md5': '1', **pixels}}, {'a.hex': {'md5': '2', **pixels}}), {'match': {'a.hex'}})


class TestListFilesAgain(unittest.TestCase):
  """Listing a run's files again, without hashing them, keeps the hashes of those that didn't change"""

  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.dir = Path(tmp.name)
    for name in ('kept.png', 'changed.png', 'removed.png'):
      (self.dir / name).write_text('1')
    (self.dir / 'regs.txt').write_bytes(CRLF_CONTENT)
    self.saved = manifests.save_outputs_manifest(self.dir)
    self.manifest = self.dir / 'manifest.outputs.json'

  def test_keeps_the_hashes_of_unchanged_files(self):
    later = self.manifest.stat().st_mtime + 10
    (self.dir / 'changed.png').write_text('2')
    os.utime(self.dir / 'changed.png', (later, later))
    (self.dir / 'removed.png').unlink()
    (self.dir / 'added.png').write_text('1')
    manifest = manifests.save_outputs_manifest(self.dir, compute_hashes=False)
    self.assertEqual(json.loads(self.manifest.read_text()), manifest)
    self.assertEqual(manifest['kept.png'], self.saved['kept.png'])
    self.assertIn('md5', manifest['kept.png'])
    self.assertEqual(manifest['regs.txt'], self.saved['regs.txt'])
    self.assertEqual(manifest['changed.png'], {'st_size': 1})
    self.assertEqual(manifest['added.png'], {'st_size': 1})
    self.assertNotIn('removed.png', manifest)
    self.assertEqual([p.name for p in self.dir.iterdir() if p.name.startswith('.manifest')], [])

  def test_an_unreadable_manifest_is_replaced(self):
    self.manifest.write_text('{"kept.png": {"md5"')
    manifest = manifests.save_outputs_manifest(self.dir, compute_hashes=False)
    self.assertEqual(manifest['kept.png'], {'st_size': 1})
    self.assertEqual(json.loads(self.manifest.read_text()), manifest)


if __name__ == '__main__':
  unittest.main()
