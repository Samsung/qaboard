# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "scipy"]
# ///
"""
Makes the files of this folder: uv run tests/fixtures/binary/make.py
Binary files as programs dump them, with what QA-Board must say of them, in Python (qaboard/binary.py, tests/test_binary.py) and
in the web app (webapp/src/viewers/binary/, __tests__/same.test.js):
- guess.json: { file: { kind, layout | stride, ... } }, what the file may be
- compare.json: [{ new, reference, layout?, struct?, kind, text, details }], what changed. The answers were checked by hand once:
  `text` and `details` are written by hand here, not by the code they test
- layouts.json, structs.json, signatures.json: what is read, how it's written, what is refused. Written by hand
"""
import json
import struct
from pathlib import Path

import numpy as np
from scipy import ndimage

here = Path(__file__).parent
rng = np.random.default_rng(7)


def scene(h, w, noise=0.01):
  s = ndimage.gaussian_filter(rng.random((h, w)), 6)
  s = (s - s.min()) / (s.max() - s.min())
  y, x = np.mgrid[:h, :w]
  for _ in range(5):
    cy, cx, r = rng.integers(0, h), rng.integers(0, w), rng.integers(8, 24)
    s[(y - cy) ** 2 + (x - cx) ** 2 < r * r] = rng.random()
  return np.clip(s + rng.normal(0, noise, (h, w)), 0, 1)


def mosaic(rgb):
  m = rgb[:, :, 1].copy()
  m[::2, ::2], m[1::2, 1::2] = rgb[::2, ::2, 0], rgb[1::2, 1::2, 2]
  return m


def raw10(v):
  groups = v.reshape(len(v), -1, 4)
  low = sum((groups[..., i] & 3) << (2 * i) for i in range(4))
  return np.dstack([groups >> 2, low]).astype(np.uint8)


guesses, comparisons = {}, []


def save(name, content):
  (here / name).write_bytes(content if isinstance(content, bytes) else np.ascontiguousarray(content).tobytes())


def guess(name, content, **expected):
  save(name, content)
  guesses[name] = expected


W, H = 160, 120
gray = scene(H, W)
rgb = np.stack([gray, scene(H, W) * 0.3 + gray * 0.6, gray * 0.5 + 0.2], 2)
guess('gray.u8.bin', (gray * 255).astype('u1'), kind='image', layout='uint8 160x120')
guess('rgb.u8.bin', (rgb * 255).astype('u1'), kind='image', layout='uint8 160x120 rgb')
guess('sensor.u12.bin', (gray * 4095).astype('<u2'), kind='image', layout='uint16 160x120')
guess('header.u12be.bin', struct.pack('>4I', W, H, 1, 2) + (gray * 4095).astype('>u2').tobytes(), kind='image', layout='uint16be 160x120 +16')
guess('depth.f32.bin', (gray * 5).astype('<f4'), kind='image', layout='float32 160x120')
guess('bayer.u12.bin', (mosaic(rgb * [0.5, 1, 0.65]) * 4095).astype('<u2'), kind='image', layout='uint16 160x120 rggb')
guess('packed.raw10.bin', raw10((gray * 1023).astype('u2')), kind='image', layout='raw10 160x120')
chroma = ((rgb[::2, ::2, :2] - 0.5) * 100 + 128).astype('u1')
guess('video.nv12.bin', (gray * 255).astype('u1').tobytes() + chroma.tobytes(), kind='image', layout='uint8 160x120 nv12')
# its name says what bytes can't: noise has no rows
guess('noise_64x48_u16.bin', rng.integers(0, 65536, (48, 64)).astype('<u2'), kind='image', layout='uint16 64x48')
t = np.arange(8191)
guess('sound.i16.bin', (np.sin(t / 20) * 8000 * np.exp(-t / 5000) + rng.normal(0, 30, 8191)).astype('<i2'), kind='numbers', layout='int16')
guess('weights.f32.bin', rng.normal(0, 0.05, 6000).astype('<f4'), kind='numbers', layout='float32')
point = np.dtype([('time', '<u8'), ('x', '<f4'), ('y', '<f4'), ('id', '<u2'), ('hits', '<u2'), ('state', '<i4')])
points = np.zeros(1000, point)
points['time'], points['x'], points['y'] = 1_760_000_000_000_000 + np.cumsum(rng.integers(9000, 11000, 1000)), rng.normal(0, 10, 1000), rng.normal(0, 3, 1000)
points['id'], points['hits'], points['state'] = rng.integers(0, 60000, 1000), rng.integers(0, 60, 1000), rng.integers(0, 5, 1000)
guess('points.bin', points, kind='records', stride=24)
# two 16-bit numbers that also make a 32-bit one
pairs = np.zeros(500, np.dtype([('id', '<u2'), ('hits', '<u2'), ('score', '<f4'), ('state', '<i4')]))
pairs['id'], pairs['hits'], pairs['score'], pairs['state'] = np.arange(500), np.arange(500) * 7 % 60, 3 * np.sin(np.arange(500)), np.arange(500) % 5
(here / 'pairs.bin').write_bytes(pairs.tobytes())
guess('random.bin', rng.integers(0, 256, 9000).astype('u1'), kind='compressed')
guess('zeros.bin', bytes(5000), kind='constant')


def compare(name, new, reference, kind, text, details=(), **how):
  as_bytes = lambda v: v if isinstance(v, bytes) else np.ascontiguousarray(v).tobytes()
  save(f'{name}.new.bin', as_bytes(new))
  save(f'{name}.reference.bin', as_bytes(reference))
  comparisons.append({'name': name, **how, 'kind': kind, 'text': text, 'details': list(details)})


w, h = 48, 32
small = (scene(h, w) * 4000 + 50).astype('<u2')
floats = (scene(h, w) * 5 + 0.1).astype('<f4')
u16, f32 = f'uint16 {w}x{h}', f'float32 {w}x{h}'
code = rng.integers(0, 256, 3000).astype('u1').tobytes()

compare('identical', small, small, 'identical', 'The files are identical', layout=u16)
compare('cut', small.tobytes()[:2000], small, 'cut', '1,072 bytes are missing at the end, the rest is the same', ['1,072 bytes fewer than the reference (3,072 bytes)'], layout=u16)
compare('longer', small.tobytes() + b'\x00' * 8, small, 'longer', '8 bytes were added at the end, the rest is the same', ['8 bytes more than the reference (3,072 bytes)'], layout=u16)
compare('inserted', code[:1000] + b'inserted here, ok' + code[1000:], code, 'inserted', '17 bytes were added at 0x3E8, the rest is the same', ['17 bytes more than the reference (3,000 bytes)'])
compare('moved', code[2000:] + code[:2000], code, 'moved', 'The same parts, in another order')
compare('byteswapped', small.astype('>u2'), small, 'byteswapped', 'The same 16-bit numbers in the other byte order', ['One was written big endian, the other little endian'], layout=u16)
compare('flipped', small[::-1], small, 'reordered', 'The same image, flipped top to bottom', layout=u16)
compare('transposed', np.random.default_rng(1).permutation(w * h).astype('<u2').reshape(w, h).T, np.random.default_rng(1).permutation(w * h).astype('<u2').reshape(w, h),
        'reordered', 'The same image, transposed: rows are columns', layout=u16)
compare('shifted', np.pad(small, 2, 'wrap')[2:-2, 0:w], np.pad(small, 2, 'wrap')[2:-2, 2:w + 2], 'reordered', 'The same image, moved by 2, 0 pixels', layout=u16)
compare('offset', small + 16, small, 'offset', 'Every value has 16 more', ['The largest difference is 16: {b} is now {a}, at 0x0'.format(a=f'{small[0, 0] + 16:,}', b=f'{small[0, 0]:,}')], layout=u16)
compare('gain', (floats * np.float32(1.5)), floats, 'gain', 'Every value is multiplied by 1.5', layout=f32)
compare('rounding', np.nextafter(floats, np.float32(100)), floats, 'rounding', 'Rounding only: values are at most 1 float apart (ULP)', layout=f32)
off = small.copy()
off[::3, ::2] += 1
compare('off_by_one', off, small, 'rounding', f'Off by one: 264 values changed (17%)', layout=u16)
psnr = lambda a, b: f'{10 * np.log10(np.ptp(b) ** 2 / np.mean((a.astype(float) - b) ** 2)):.1f}'
noisy = floats.copy()
noisy[10:14, 20:30] += 0.5
compare('numbers', noisy, floats, 'numbers', f'40 values changed (3%), by 0.5 on average, {psnr(noisy, floats)} dB PSNR', layout=f32)
holes = noisy.copy()
holes[0, 0] = np.nan
inside = noisy.ravel()[1:], floats.ravel()[1:]
compare('missing', holes, floats, 'numbers', f'41 values changed (3%), by 0.5 on average, {psnr(*inside)} dB PSNR', ['1 value is missing (NaN) or infinite on one side only'], layout=f32)
stamp = lambda seconds, version: struct.pack('<8sII', b'DUMP\0\0\0\0', seconds, 1) + version.ljust(20, b'\0') + small.tobytes()
compare('dates', stamp(1_790_000_000, b'version 1.2.0'), stamp(1_780_000_000, b'version 1.2.0'), 'metadata', 'Only 1 date changed', ['At 0x8: “2026-05-28 20:26:40” is now “2026-09-21 14:13:20”'])
compare('texts', stamp(1_780_000_000, b'version 1.3.0'), stamp(1_780_000_000, b'version 1.2.0'), 'metadata', 'Only 1 text changed', ['At 0x1A: “version 1.2.0” is now “version 1.3.0”'])
compare('header', bytes([1, 0, 2, 0]) + bytes(28) + small.tobytes(), bytes([9, 0, 7, 0]) + bytes(28) + small.tobytes(), 'header', 'Only the header changed: 2 bytes, before 0x10', layout=f'{u16} +32')
other = points[:200].copy()
other['hits'][20:80] += 1
compare('fields', other, points[:200], 'fields', 'Only the field hits changed, of 6', ['hits: in 60 of 200 records, from number 20'],
        struct='uint64_t time; float x, y; uint16_t id, hits; int32_t state;')
compare('unrelated', rng.integers(0, 256, 2000).astype('u1'), rng.integers(0, 256, 2000).astype('u1'), 'different', 'Nothing in common')

write = lambda name, value: (here / name).write_text(json.dumps(value, indent=1, ensure_ascii=False) + '\n')
write('guess.json', guesses)
write('compare.json', comparisons)
