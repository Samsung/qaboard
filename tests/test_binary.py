"""
Binary files (qaboard/binary.py, qaboard/binary_diff.py): what they may be and what changed, the same answers as the web app's viewer
on the same fixtures (webapp/src/viewers/binary/__tests__/same.test.js). Run with: uv run green tests.test_binary
"""
import json
import unittest
from pathlib import Path

import numpy as np

from qaboard import binary, binary_diff

FIXTURES = Path(__file__).parent / 'fixtures' / 'binary'


def read_json(name):
  return json.loads((FIXTURES / name).read_text(encoding='utf-8'))


def read(name):
  return np.frombuffer((FIXTURES / name).read_bytes(), np.uint8)


def parts_of(content):
  start, end = binary.window_of(len(content))
  return binary.Parts(content[:binary.HEAD], content[start:end], start, content[-binary.TAIL:], len(content))


class TestLikeTheWebApp(unittest.TestCase):
  def test_signatures(self):
    self.assertEqual([list(row) for row in binary.SIGNATURES], read_json('signatures.json'))

  def test_layouts(self):
    layouts = read_json('layouts.json')
    for text, written, size in layouts['read']:
      with self.subTest(text):
        layout = binary.parse_layout(text)
        self.assertEqual(str(layout), written)
        self.assertEqual(binary.parse_layout(written), layout)
        if size:
          self.assertEqual(layout.frame_bytes, size)
          self.assertEqual(binary.read_frame(np.zeros(size, np.uint8), layout).shape[:2], (layout.width, layout.height) if layout.transpose else (layout.height, layout.width))
    for text, why in layouts['refused']:
      with self.subTest(text), self.assertRaisesRegex(binary.LayoutError, why.replace('*', r'\*')):
        binary.parse_layout(text)

  def test_structs(self):
    structs = read_json('structs.json')
    for text, size, fields in structs['read']:
      with self.subTest(text):
        struct = binary_diff.parse_struct(text)
        self.assertEqual((struct.size, [[f.name, f.type, f.offset, f.count] for f in struct.fields]), (size, fields))
        self.assertEqual(binary_diff.parse_struct(str(struct)).fields, struct.fields)
    for name, stride, text in structs['inferred']:
      self.assertEqual(str(binary_diff.infer_struct(read(name), stride)), text)
    for text, why in structs['refused']:
      with self.subTest(text), self.assertRaisesRegex(binary.LayoutError, why):
        binary_diff.parse_struct(text)

  def test_guesses(self):
    for name, expected in read_json('guess.json').items():
      with self.subTest(name):
        contents = binary.guess_contents(parts_of(read(name)), name if '64x48' in name else 'file.bin')
        best = contents.guesses[0]
        self.assertEqual(best.kind, expected['kind'])
        if 'layout' in expected:
          self.assertEqual(str(best.layout), expected['layout'])
        self.assertEqual(best.stride, expected.get('stride'))
        self.assertTrue(best.why)

  def test_comparisons(self):
    for case in read_json('compare.json'):
      with self.subTest(case['name']):
        a, b = read(f"{case['name']}.new.bin"), read(f"{case['name']}.reference.bin")
        alignment = binary_diff.align(a, b)
        explained = binary_diff.explain(a, b, alignment, binary_diff.regions_of(a, b, alignment.parts),
                                        layout=binary.parse_layout(case['layout']) if 'layout' in case else None,
                                        records=(binary_diff.parse_struct(case['struct']), 0) if 'struct' in case else None)
        self.assertEqual((explained.kind, explained.text), (case['kind'], case['text']))
        for line in case['details']:
          self.assertIn(line, explained.details)


class TestGuess(unittest.TestCase):
  def test_formats_and_text(self):
    for content, name in ((b'\x7fELF' + bytes(60), 'ELF'), (b'\x93NUMPY\x01\x00', 'NumPy array'), (bytes(257) + b'ustar', 'tar'), (b'MZ' + bytes(100), None),
                          (b'\xff\x00\x00\x00\x00\x00\x00\x00{"', None), (b'\x0a\x00\x00\x00\x00\x00\x00\x00{"a":1   }', 'safetensors model')):
      with self.subTest(name=name):
        self.assertEqual((binary.identify(content) or (None,))[0], name)
    self.assertTrue(binary.is_text('hé, some text\n'.encode()))
    self.assertFalse(binary.is_text(b'text\0'))
    self.assertFalse(binary.is_text(bytes(range(1, 256)) * 4))

  def test_any_bytes(self):
    """Files are anyone's: no size or content raises"""
    rng = np.random.default_rng(3)
    for size in (0, 1, 2, 7, 15, 16, 17, 40, 100, 200, 1000):
      for content in (np.zeros(size, np.uint8), rng.integers(0, 256, size).astype(np.uint8), np.full(size, 255, np.uint8), (np.arange(size) % 7 * 30).astype(np.uint8)):
        with self.subTest(size=size):
          contents = binary.guess_contents(parts_of(content), 'a.bin')
          self.assertTrue(contents.text or contents.format or isinstance(contents.guesses, list))
          other = np.concatenate([content[size // 2:], content[:size // 3]])
          alignment = binary_diff.align(content, other)
          self.assertTrue(binary_diff.explain(content, other, alignment, binary_diff.regions_of(content, other, alignment.parts), binary.parse_layout('float32')).text)

  def test_missing_values(self):
    """NaN and infinities are numbers too"""
    values = np.arange(4096, dtype='<f4') / 100
    values[::7] = np.nan
    values[5] = np.inf
    best = binary.guess_contents(parts_of(np.frombuffer(values.tobytes(), np.uint8))).guesses[0]
    self.assertEqual((best.layout or binary.Layout('uint8')).dtype, 'float32')


class TestImages(unittest.TestCase):
  def test_packed_pixels(self):
    pixels = np.array([[1023, 0, 512, 3]], np.uint16)
    packed = bytes([255, 0, 128, 0, 0b11_00_00_11])
    np.testing.assert_array_equal(binary.read_frame(packed, binary.parse_layout('raw10 4x1'))[:, :, 0], pixels)
    np.testing.assert_array_equal(binary.read_frame(bytes([0xab, 0x12, 0x3c]), binary.parse_layout('raw12 2x1'))[0, :, 0], [0xabc, 0x123])

  def test_colors(self):
    # a gray one stays gray, whatever its colors' encoding
    gray = bytes([100] * 16 + [128] * 8)
    for text in ('uint8 4x4 nv12', 'uint8 4x4 i420'):
      self.assertEqual(binary.pixels_of(gray, binary.parse_layout(text)).tolist(), np.full((4, 4, 3), 100).tolist())
    self.assertEqual(binary.pixels_of(bytes([1, 2, 3]), binary.parse_layout('uint8 1x1 bgr')).tolist(), [[[3, 2, 1]]])
    mosaic = binary.pixels_of(bytes([10, 20, 20, 30]), binary.parse_layout('uint8 2x2 rggb'))
    self.assertEqual(mosaic.tolist(), np.full((2, 2, 3), [10, 20, 30]).tolist())

  def test_cut(self):
    self.assertEqual(binary.read_frame(bytes([5, 6]), binary.parse_layout('uint8 2x2'))[:, :, 0].tolist(), [[5, 6], [0, 0]])


class TestDiff(unittest.TestCase):
  def test_inserted_in_a_large_file(self):
    """Found across the chunks that hashes are computed in"""
    rng = np.random.default_rng(5)
    reference = rng.integers(0, 256, 5_000_000).astype(np.uint8)
    new = np.concatenate([reference[:2_100_000], rng.integers(0, 256, 999).astype(np.uint8), reference[2_100_000:4_000_000], reference[4_000_500:]])
    alignment = binary_diff.align(new, reference)
    self.assertEqual([(part.kind, part.length) for part in alignment.parts if part.kind != 'both'], [('added', 999), ('removed', 500)])
    self.assertEqual(alignment.same, 5_000_000 - 500)

  def test_infers_structs(self):
    struct = binary_diff.infer_struct(read('points.bin'), 24)
    self.assertEqual((struct.size, [(f.type, f.offset) for f in struct.fields][:3]), (24, [('uint64', 0), ('float32', 8), ('float32', 12)]))
    rows = binary_diff.read_records(read('points.bin'), binary_diff.parse_struct('uint64_t time; float x, y; uint16_t id, hits; char state[4];'), 3)
    self.assertEqual(len(rows), 3)
    self.assertGreater(rows[1][0], rows[0][0])

  def test_numbers_are_written_like_the_web_app(self):
    for value, text in ((1234567, '1,234,567'), (0.1234567, '0.12346'), (1e-7, '1e-7'), (1.5e-7, '1.5e-7'), (0.00001234, '0.00001234'), (2.5e10, '25000000000'), (1e22, '1e+22'), (float('nan'), 'NaN'), (-3.0, '-3')):
      with self.subTest(value):
        self.assertEqual(binary_diff.short_number(value), text)
