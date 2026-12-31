"""
Tests of `compare_files` of `qa mcp` (qaboard/evidence/files.py, evidence/images.py): which files are read for whom, and
what is said of two of them. Against the fake server of tests/fake_qaboard.py, a temporary folder and a local web server.
"""
import base64
import gzip
import io
import json
import os
import struct
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_qaboard as fake  # noqa: E402

from qaboard.evidence import answers as evidence, images as evidence_images
from qaboard import public_hosts  # noqa: E402
from qaboard.evidence.base import EvidenceError  # noqa: E402
from qaboard.evidence.files import File, Files, compare_files, default_folders, files_content, files_part, raw_url  # noqa: E402

FOLDER = '/mnt/shared/crème brûlée'


def picture(changed: bool = False) -> np.ndarray:
  y, x = np.mgrid[0:200, 0:300]
  values = np.stack([x % 256, y, (x + y) % 256], 2).astype(np.uint8)
  if changed:
    values[100:120, 200:230] = 0
  return values


class FilesTest(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.server, cls.url = fake.start()

  @classmethod
  def tearDownClass(cls):
    cls.server.shutdown()

  def setUp(self):
    fake.Handler.requests_seen.clear()
    patcher = mock.patch.dict(os.environ, {'QABOARD_TOKEN': '', 'QABOARD_MCP_URL_HOSTS': ''})
    patcher.start()
    self.addCleanup(patcher.stop)
    self.api = evidence.Api(self.url, 'the-callers')
    temporary = tempfile.TemporaryDirectory()
    self.addCleanup(temporary.cleanup)
    self.folder = Path(temporary.name).resolve() / 'work'
    self.folder.mkdir()
    self.here = Files(self.api, [self.folder])
    self.remote = Files(self.api)  # `qa mcp --http`

  def write(self, name: str, content) -> str:
    path = self.folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, np.ndarray):
      Image.fromarray(content).save(path)
    else:
      path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return name

  def refused(self, files: Files, place: str, why: str):
    with self.assertRaisesRegex(EvidenceError, why):
      files.find(place)


class TestPlaces(FilesTest):
  """Which files are read"""
  def test_paths_of_this_computer(self):
    self.write('a.txt', 'a')
    for place in ('a.txt', './a.txt', str(self.folder / 'a.txt'), f"file://{self.folder}/a.txt"):
      self.assertEqual(self.here.find(place).read(10, False), b'a', place)

  def test_only_in_the_folders_given(self):
    outside = self.folder.parent / 'secret.txt'
    outside.write_text('secret')
    (self.folder / 'link.txt').symlink_to(outside)
    # not a prefix of the name: /x/work-2 isn't in /x/work
    (self.folder.parent / 'work-2').mkdir()
    (self.folder.parent / 'work-2' / 'a.txt').write_text('a')
    with mock.patch.object(fake.Handler, 'shared_paths', False):
      for place in (str(outside), '../secret.txt', 'link.txt', '../work-2/a.txt', '/etc/passwd'):
        self.refused(self.here, place, "isn't in a folder `qa mcp` may read")
      self.refused(Files(self.api, []), 'a.txt', 'reads no folder')

  def test_hidden_files_and_what_isnt_a_file(self):
    self.write('.env', 'TOKEN=1')
    self.write('.git/config', 'url')
    self.write('sub/b.txt', 'b')
    os.mkfifo(self.folder / 'pipe')
    with mock.patch.object(fake.Handler, 'shared_paths', False):
      self.refused(self.here, '.env', 'hidden')
      self.refused(self.here, '.git/config', 'hidden')
      self.refused(self.here, 'sub', 'is a folder: give a file. It has `b.txt`')
      self.refused(self.here, 'pipe', 'There is no file')
      self.refused(self.here, 'missing.txt', 'There is no file')

  def test_the_folder_it_starts_in(self):
    with mock.patch('pathlib.Path.cwd', return_value=self.folder):
      self.assertEqual(default_folders(), [self.folder])
    for folder in (Path('/'), Path.home(), Path.home().parent):
      with mock.patch('pathlib.Path.cwd', return_value=folder):
        self.assertEqual(default_folders(), [], folder)

  def test_paths_in_the_storage_shared_with_the_server(self):
    # read by QA-Board, as the caller
    for files in (self.remote, self.here):
      file = files.find('/mnt/shared/v1/notes.txt')
      self.assertEqual(file.read(100, False), b'threshold: 0.1\n')
      self.assertEqual(file.link, f"{self.url}/s/mnt/shared/v1/notes.txt")
    self.assertEqual({r[3] for r in fake.Handler.requests_seen if r[1].startswith('/s/')}, {'Bearer the-callers'})
    # and the URLs of these files
    self.assertEqual(self.remote.find(f"{self.url}/s/mnt/shared/v1/notes.txt").shown, '/mnt/shared/v1/notes.txt')
    self.refused(self.remote, '/mnt/shared/missing.txt', "server doesn't give `/mnt/shared/missing.txt`")
    self.refused(self.remote, f"{self.url}/group/repo", 'is a page of QA-Board')

  def test_paths_are_never_this_servers_own(self):
    self.write('a.txt', 'a')
    self.refused(self.remote, 'a.txt', "isn't an absolute path")
    self.refused(self.remote, str(self.folder / 'a.txt'), "server doesn't give")
    self.refused(self.remote, 'file:///etc/passwd', "server doesn't give")

  def test_servers_that_share_no_storage(self):
    with mock.patch.object(fake.Handler, 'shared_paths', False):
      self.refused(self.remote, '/mnt/shared/v1/notes.txt', 'shares no storage with you. Give URLs')
    self.assertFalse([r for r in fake.Handler.requests_seen if r[1].startswith('/s/')])

  def test_other_places(self):
    self.refused(self.remote, '', 'Which files')
    self.refused(self.remote, 's3://bucket/key', 'pre-signed')

  def test_pages_that_show_a_file(self):
    self.assertEqual(raw_url('https://github.com/a/b/blob/main/c/blob/d.png#L1'), 'https://github.com/a/b/raw/main/c/blob/d.png')
    self.assertEqual(raw_url('https://gitlab.example.com/a/b/-/blob/main/d.png?x=1'), 'https://gitlab.example.com/a/b/-/raw/main/d.png?x=1')
    self.assertEqual(raw_url('https://example.com/blob/d.png?sig=1#x'), 'https://example.com/blob/d.png?sig=1#x')


class TestUrls(FilesTest):
  def setUp(self):
    super().setUp()
    folder = str(self.folder)
    class Handler(SimpleHTTPRequestHandler):
      def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=folder, **kwargs)
      def log_message(self, *args):
        pass
    web = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    self.addCleanup(web.server_close)
    self.addCleanup(web.shutdown)
    self.web = f"http://127.0.0.1:{web.server_address[1]}"

  def test_two_urls(self):
    self.write('new.txt', 'a\nb\n')
    self.write('old.txt', 'a\nc\n')
    answer = compare_files(self.here, f"{self.web}/new.txt?signature=abcdef", f"{self.web}/old.txt")
    self.assertIn('-c\n+b', answer.text)
    # signed URLs aren't repeated, and don't work twice: no link
    self.assertNotIn('abcdef', answer.text)
    self.assertEqual(answer.data['links'], {'reference_file': f"{self.web}/old.txt"})

  def test_a_url_and_a_path(self):
    self.write('new.txt', 'a')
    self.write('old.txt', 'b')
    self.assertEqual(compare_files(self.here, 'new.txt', f"{self.web}/old.txt").data['view'], 'text')

  def test_from_a_server_only_the_internet(self):
    self.write('new.txt', 'a')
    url = f"{self.web}/new.txt"
    with self.assertRaisesRegex(EvidenceError, "isn't on the internet.*QABOARD_MCP_URL_HOSTS"):
      compare_files(self.remote, url, url)
    with mock.patch.dict(os.environ, {'QABOARD_MCP_URL_HOSTS': 'files.example.com, 127.0.0.1'}):
      self.assertEqual(compare_files(self.remote, url, url).data['view'], 'identical')
    with mock.patch.dict(os.environ, {'QABOARD_MCP_URL_HOSTS': 'none'}):
      with self.assertRaisesRegex(EvidenceError, "doesn't read URLs"):
        compare_files(self.remote, 'https://example.com/a', url)

  def test_errors(self):
    self.write('page', '<html>Sign in</html>')
    self.write('login.html', '<html>Sign in</html>')
    with self.assertRaisesRegex(EvidenceError, 'answered 404. URLs are read without signing in'):
      compare_files(self.here, f"{self.web}/missing.png?token=abcdef", f"{self.web}/page")
    with mock.patch.object(public_hosts, 'read_url', return_value=(b'<html>', 'text/html; charset=utf-8')):
      with self.assertRaisesRegex(EvidenceError, 'is a web page, not a file'):
        compare_files(self.here, f"{self.web}/render.png", f"{self.web}/render.png")
    with mock.patch.object(public_hosts, 'read_url', side_effect=public_hosts.TooMuch):
      with self.assertRaisesRegex(EvidenceError, 'Too large'):
        compare_files(self.here, f"{self.web}/render.png", f"{self.web}/render.png")


class TestImages(FilesTest):
  def test_what_differs(self):
    answer = compare_files(self.here, self.write('after.png', picture(True)), self.write('before.png', picture()))
    self.assertEqual(answer.data['view'], 'images')
    self.assertIn('600 pixels differ (1.00%)', answer.text)
    self.assertRegex(answer.text, r'PSNR \d+\.\d\d dB')
    [region] = answer.data['regions']
    # around x=200..230, y=100..120
    self.assertTrue(region['x'] <= 200 < 230 <= region['x'] + region['w'] and region['y'] <= 100 < 120 <= region['y'] + region['h'], region)
    self.assertEqual([caption.split(' around')[0] for caption, _, _ in answer.images],
                     ['new — whole image', 'reference — whole image', 'new — difference #1', 'reference — difference #1'])
    self.assertEqual(Image.open(io.BytesIO(answer.images[0][1])).size, (300, 200))
    # what the app asks for the viewer
    self.assertEqual(answer.data['compared'], {'new': 'after.png', 'reference': 'before.png'})

  def test_the_same_pixels_in_other_files(self):
    answer = compare_files(self.here, self.write('a.png', picture()), self.write('b.bmp', picture()))
    self.assertIn('Every pixel is equal', answer.text)
    self.assertEqual(answer.data['regions'], [])

  def test_of_different_sizes(self):
    answer = compare_files(self.here, self.write('a.png', picture()[:100]), self.write('b.png', picture()))
    self.assertIn('different sizes: 300x100 and 300x200', answer.text)
    self.assertEqual(len(answer.images), 2)

  def test_a_region(self):
    a, b = self.write('a.png', picture(True)), self.write('b.png', picture())
    answer = compare_files(self.here, a, b, region=[190, 90, 50, 40])
    self.assertEqual(Image.open(io.BytesIO(answer.images[0][1])).size, (50, 40))

  def test_16_bit_values(self):
    dark = np.full((100, 100), 1000, np.uint16)
    dark[:, 50:] = 2000
    changed = dark.copy()
    changed[10:20, 10:20] += 7
    answer = compare_files(self.here, self.write('a.png', changed), self.write('b.tiff', dark))
    self.assertIn('100 pixels differ (1.00%), by at most 7', answer.text)
    # drawn with the reference's range, not black
    drawn = np.asarray(Image.open(io.BytesIO(answer.images[1][1])))
    self.assertEqual((drawn.min(), drawn.max()), (0, 255))
    # browsers would show it black: the app keeps the PNGs above
    with self.assertRaisesRegex(EvidenceError, "Browsers don't show"):
      files_content(self.here, 'a.png', 'b.tiff')

  def test_values_on_other_scales_arent_subtracted(self):
    answer = compare_files(self.here, self.write('a.png', np.full((9, 9), 1000, np.uint16)), self.write('b.png', np.full((9, 9), 4, np.uint8)))
    self.assertIn("aren't on the same scale", answer.text)

  def test_infinities_and_holes(self):
    a, b = np.zeros((20, 20), np.float32), np.zeros((20, 20), np.float32)
    a[0, 0] = b[0, 0] = np.inf
    a[1, 1] = b[1, 1] = np.nan
    b[5, 5] = 1
    self.assertIn('1 pixels differ', compare_files(self.here, self.write('a.tiff', a), self.write('b.tiff', b)).text)
    a[7, 7] = np.nan
    self.assertIn('2 pixels differ', compare_files(self.here, self.write('a.tiff', a), 'b.tiff').text)

  def test_transparency_and_grays(self):
    opaque = np.dstack([picture(), np.full((200, 300), 255, np.uint8)])
    self.assertIn('Every pixel is equal', compare_files(self.here, self.write('a.png', opaque), self.write('b.png', picture())).text)

  def test_files_that_arent_images(self):
    self.write('b.png', picture())
    with self.assertRaisesRegex(EvidenceError, "isn't an image that can be read"):
      compare_files(self.here, self.write('a.png', 'not an image'), 'b.png')
    with self.assertRaisesRegex(EvidenceError, "isn't an image that can be read"):  # cut
      compare_files(self.here, self.write('a.png', (self.folder / 'b.png').read_bytes()[:300]), 'b.png')
    # PostScript is a program: Pillow would run Ghostscript
    with self.assertRaisesRegex(EvidenceError, "isn't an image that can be read"):
      compare_files(self.here, self.write('a.png', b'%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 9 9\n%%EndComments\n'), 'b.png')

  def test_images_too_large_to_decode(self):
    self.write('a.png', picture())
    with mock.patch.object(evidence_images, 'MAX_PIXELS', 1000), self.assertRaisesRegex(EvidenceError, '300x200: more than'):
      compare_files(self.here, 'a.png', 'a.png')

  def test_found_by_content(self):
    content = io.BytesIO()
    Image.fromarray(picture()).save(content, 'PNG')
    self.assertEqual(compare_files(self.here, self.write('attachment', content.getvalue()), self.write('b.png', picture(True))).data['view'], 'images')

  def test_on_the_server_its_image_server_does_the_work(self):
    answer = compare_files(self.remote, f"{FOLDER}/after.png", f"{FOLDER}/before.png")
    self.assertEqual(answer.data['size'], [640, 480])
    [diff] = [body for method, path, body, _ in fake.Handler.requests_seen if path == '/api/v1/output/image/diff']
    self.assertEqual((diff['path'], diff['path_ref']), ('after.png', 'before.png'))
    self.assertEqual(diff['output_dir_url_new'], '/s/mnt/shared/cr%C3%A8me%20br%C3%BBl%C3%A9e')
    self.assertEqual({r[3] for r in fake.Handler.requests_seen if r[1].startswith(('/api/v1/output', '/iiif'))}, {'Bearer the-callers'})

  def test_one_on_the_server_one_here(self):
    answer = compare_files(self.here, self.write('after.png', np.full((6, 8, 3), 200, np.uint8)), f"{FOLDER}/before.png")
    self.assertEqual(answer.data['size'], [8, 6])
    self.assertIn('pixels differ', answer.text)


class TestFormats(FilesTest):
  def fixture(self, name: str) -> str:
    return fake.fixture(name)

  def test_benchmarks_whatever_their_names(self):
    new, old = self.write('after.json', fake.benchmarks_of_new()), self.write('before.json', self.fixture('benchmarks/kitefin.benchmarks.json'))
    answer = compare_files(self.here, new, old, top=2)
    self.assertEqual((answer.data['view'], answer.data['kind']), ('table', 'benchmarks'))
    self.assertIn('`export/png`', answer.text)
    self.assertIn('more (`top` shows more)', answer.text)
    # the storage's too
    self.assertEqual(compare_files(self.remote, '/mnt/shared/v2/timings.json', '/mnt/shared/v1/timings.json').data['kind'], 'benchmarks')

  def test_test_reports(self):
    report = self.fixture('junit/junit.xml')
    self.assertEqual(compare_files(self.here, self.write('new.xml', report), self.write('old.xml', report)).data['kind'], 'junit')

  def test_a_type_the_caller_says(self):
    a, b = self.write('a.txt', self.fixture('benchmarks/go-bench.txt')), self.write('b.txt', self.fixture('benchmarks/go-bench.txt'))
    self.assertEqual(compare_files(self.here, a, b, type='benchmarks/go').data['kind'], 'benchmarks')
    with self.assertRaisesRegex(EvidenceError, 'Unknown type `benchmark`. Did you mean `benchmarks`?'):
      compare_files(self.here, a, b, type='benchmark')

  def test_files_not_in_the_format_are_text(self):
    answer = compare_files(self.here, self.write('a.xml', 'x'), self.write('b.xml', 'y'), type='junit/xml')
    self.assertEqual(answer.data['view'], 'text')
    self.assertIn('compared as text', answer.text)

  def test_text(self):
    answer = compare_files(self.here, self.write('v2/run.log', 'a\nb\n'), self.write('v1/run.log.gz', gzip.compress(b'a\nc\n')))
    self.assertIn('-c\n+b', answer.text)
    self.assertIn('identical', compare_files(self.here, 'v2/run.log', 'v2/run.log').text)

  def test_binary_files(self):
    answer = compare_files(self.here, self.write('a.bin', b'\x00\x01\x02'), self.write('b.bin', b'\x00\x01\x03\x04'))
    self.assertEqual(answer.data['view'], 'binary')
    self.assertIn('A binary file of 3 bytes, 4 bytes for the reference.', answer.text)
    self.assertIn('- 0x2, 1 byte: 03 → 02\n- 0x3, 1 byte removed: 04', answer.text)

  def test_archives_and_models(self):
    def archive(**files):
      out = io.BytesIO()
      with zipfile.ZipFile(out, 'w') as z:
        for name, content in files.items():
          z.writestr(zipfile.ZipInfo(name), content)
      return out.getvalue()
    answer = compare_files(self.here, self.write('a.zip', archive(same='1', changed='2', added='3')), self.write('b.zip', archive(same='1', changed='1', removed='3')))
    self.assertIn('Of its 3 entries, 1 are the same.\n- changed: `changed`\n- only in the new file: `added`\n- only in the reference: `removed`', answer.text)
    def model(value):
      header = json.dumps({'layer.0': {'dtype': 'F32', 'shape': [2, 2], 'data_offsets': [0, 16]}, 'layer.1': {'dtype': 'F32', 'shape': [4], 'data_offsets': [16, 32]}}).encode()
      return struct.pack('<Q', len(header)) + header + bytes(16) + struct.pack('<4f', 1, 2, 3, value)
    answer = compare_files(self.here, self.write('a.safetensors', model(4)), self.write('b.safetensors', model(5)))
    self.assertIn('- changed: `layer.1 (F32 4)`', answer.text)
    # corrupt ones don't raise
    self.assertIn('ZIP', compare_files(self.here, self.write('c.zip', archive(a='1')[:-9]), 'b.zip').text)

  def test_numpy_arrays(self):
    def npy(array):
      out = io.BytesIO()
      np.save(out, array)
      return out.getvalue()
    depth = np.linspace(0, 1, 64 * 48, dtype='f4').reshape(48, 64)
    answer = compare_files(self.here, self.write('a.npy', npy(np.asfortranarray(depth * 2))), self.write('b.npy', npy(np.asfortranarray(depth))))
    self.assertIn('Every value is multiplied by 2', answer.text)
    self.assertEqual((answer.data['layout'], answer.data['size']), ('float32 48x64 +128 transpose', [64, 48]))

  def test_large_files_are_read_in_parts(self):
    from qaboard.evidence import binaries
    name = self.write('large.bin', b'')
    with open(self.folder / name, 'r+b') as f:
      f.truncate(20_000_000_000)
      f.seek(10_000_000_000)
      f.write(bytes(range(256)) * 4000)
    read = []
    part = File.part
    with mock.patch.object(File, 'part', lambda file, start, end: read.append(end - start) or part(file, start, end)):
      answer = compare_files(self.here, name, name)
    self.assertLess(sum(read), 10_000_000)
    self.assertIn('No difference in the', answer.text)
    self.assertIn('too large to read whole here', answer.text)
    self.assertIn('too large to show', compare_files(self.here, name, name, layout='uint16 100000x50000').text)
    self.assertGreater(binaries.FRAME_BYTES, 48_000_000 * 2)


class TestForTheApp(FilesTest):
  """`read_files`: what the app's viewers get"""
  def test_text_and_formats_whole(self):
    data = files_content(self.here, self.write('after.json', fake.benchmarks_of_new()), self.write('before.json', self.fixture())).data
    self.assertEqual((data['view'], data['kind']), ('content', 'benchmarks'))
    self.assertEqual(data['new'], fake.benchmarks_of_new())

  def fixture(self) -> str:
    return fake.fixture('benchmarks/kitefin.benchmarks.json')

  def test_image_files(self):
    data = files_content(self.here, self.write('a.png', picture(True)), self.write('b.jpg', picture())).data
    self.assertEqual((data['view'], data['new']['mime'], data['reference']['mime']), ('image_files', 'image/png', 'image/jpeg'))
    self.assertEqual(base64.b64decode(data['new']['data']), (self.folder / 'a.png').read_bytes())

  def test_images_on_the_server_are_streamed(self):
    data = files_content(self.remote, f"{FOLDER}/after.png", f"{FOLDER}/before.png").data
    self.assertEqual((data['view'], data['token']), ('image_access', fake.IMAGES_TOKEN))
    self.assertIn('/iiif/2/', data['new'])
    self.assertNotEqual(data['new'], data['reference'])

  def test_binary_and_large_files(self):
    data = files_content(self.here, self.write('a.bin', b'\x00\x01'), self.write('b.bin', b'\x00\x01\x02')).data
    self.assertEqual((data['kind'], data['sizes']), ('binary', {'new': 2, 'reference': 3}))
    self.assertEqual(base64.b64decode(files_part(self.here, 'b.bin', [1, 3]).data['bytes']), b'\x01\x02')
    self.write('large.txt', 'x' * 5_000_000)
    self.assertTrue(files_content(self.here, 'large.txt', 'large.txt').data['truncated'])


if __name__ == '__main__':
  unittest.main()
