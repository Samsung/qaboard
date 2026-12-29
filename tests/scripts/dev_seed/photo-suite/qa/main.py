"""
Photos drawn from their names (<scene>/iso<ISO>_<number>.txt), for the development server's data (tests/scripts/dev.py
seed): standard library only. The commit's flags (build/flags.json, written by the seeder) say what it changed:
`night_blur` (night scenes lose details from ISO 1600), `clean_landscapes`, `crashes` (inputs that fail).
"""
import json
import math
import random
import struct
import zlib
from pathlib import Path

WIDTH, HEIGHT = 240, 160


def flags() -> dict:
  path = Path('build/flags.json')
  return json.loads(path.read_text()) if path.exists() else {}


def mix(a, b, t):
  t = min(1.0, max(0.0, t))
  return tuple(x + (y - x) * t for x, y in zip(a, b, strict=True))


def night(r):
  windows = [(x, y) for x in range(14, WIDTH, 17) for y in range(52, 140, 14) if r.random() < .45]
  heights = [r.randint(30, 80) for _ in range(WIDTH // 40 + 1)]
  def pixel(x, y):
    if any(0 <= x - wx < 6 and 0 <= y - wy < 7 for wx, wy in windows if y > heights[x // 40]):
      return (250, 205, 110)
    return (24, 27, 44) if y > heights[x // 40] else mix((10, 14, 40), (62, 48, 92), y / 110)
  return pixel


def landscape(r):
  phase, hue = r.random() * 6, r.random()
  def pixel(x, y):
    far, near = 78 + 20 * math.sin(x / 31 + phase), 112 + 12 * math.sin(x / 47 + 2 * phase)
    if y > near:
      return mix((66, 120, 58), (150, 160, 70), hue + (y - near) / 200)
    return mix((92, 112, 138), (130, 150, 160), (y - far) / 50) if y > far else mix((96, 158, 224), (244, 222, 190), y / 90)
  return pixel


def portrait(r):
  back, skin, shirt = (r.randint(70, 180), r.randint(90, 170), r.randint(100, 180)), r.choice([(224, 178, 148), (150, 102, 74), (196, 146, 110)]), (r.randint(40, 200), 60, r.randint(60, 180))
  cx = WIDTH // 2 + r.randint(-22, 22)
  def pixel(x, y):
    if ((x - cx) / 28) ** 2 + ((y - 68) / 36) ** 2 < 1:
      return skin if y > 52 else (52, 36, 30)
    return shirt if ((x - cx) / 64) ** 2 + ((y - 168) / 58) ** 2 < 1 else mix(back, (30, 30, 40), y / 260)
  return pixel


def indoor(r):
  lamp, wall = r.randint(40, 200), (r.randint(170, 220), 170, r.randint(110, 160))
  def pixel(x, y):
    if y > 118:
      return mix((120, 82, 54), (80, 52, 34), (x % 40) / 40)
    if 60 < x < 130 and 70 < y < 118:
      return (96, 110, 134)
    return mix((255, 236, 190), wall, math.hypot(x - lamp, y - 30) / 90)
  return pixel


def chart(r):
  cell, shift = r.choice([16, 20, 24]), r.randint(0, 6)
  palette = [(115, 82, 68), (194, 150, 130), (98, 122, 157), (87, 108, 67), (133, 128, 177), (103, 189, 170), (240, 240, 240), (50, 50, 50)]
  def pixel(x, y):
    if x % (2 * cell) < 3 or y % (2 * cell) < 3:
      return (20, 20, 20)
    return palette[(x // (2 * cell) + 3 * (y // (2 * cell)) + shift) % len(palette)]
  return pixel


def write_png(path: Path, rows):
  def chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
  raw = b''.join(b'\x00' + bytes(row) for row in rows)
  path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', WIDTH, HEIGHT, 8, 2, 0, 0, 0))
                   + chunk(b'IDAT', zlib.compress(raw, 6)) + chunk(b'IEND', b''))


def metadata_of(input_path: Path) -> dict:
  iso, number = input_path.stem.split('_')
  return {'scene': input_path.parent.name.removesuffix('-new'), 'iso': int(iso.removeprefix('iso')), 'number': int(number)}


def metadata(absolute_input_path, database, input_path):
  m = metadata_of(Path(input_path))
  return {'scene': m['scene'], 'iso': m['iso']}


def run(context):
  f = flags()
  name = str(context.rel_input_path)
  m = metadata_of(context.rel_input_path)
  scene, iso = m['scene'], m['iso']
  r = random.Random(name)
  print(f"{name}: scene={scene} iso={iso}")
  if any(crash in name for crash in f.get('crashes', [])):
    print("ERROR: denoise: tile (3, 1) is out of bounds: 256 > 240")
    return {'is_failed': True}

  noise = 1.5 + 9 * math.log2(iso / 100) / 6
  psnr, ssim, halo = 44 - 1.4 * noise + r.random(), 0.985 - 0.012 * noise, 0.05 + 0.03 * r.random()
  blur = 0
  if f.get('night_blur') and scene == 'night' and iso >= 1600:
    blur = 1 if iso < 6400 else 2
    psnr, ssim, halo = psnr - 0.9 * blur - r.random(), ssim - 0.02 * blur, halo * (1.3 + 0.5 * blur)
  elif f.get('clean_landscapes') and scene == 'landscape' and iso >= 800:
    noise *= 0.6
    psnr, ssim = psnr + 0.7 + r.random(), ssim + 0.012
  elif f.get('night_blur') and scene == 'indoor' and m['number'] % 3 == 0:
    psnr += 0.03  # a small change

  pixel, grain = {'night': night, 'landscape': landscape, 'portrait': portrait, 'indoor': indoor, 'chart': chart}[scene](r), random.Random(name + 'grain')
  rows = [[pixel(x, y) for x in range(WIDTH)] for y in range(HEIGHT)]
  for _ in range(blur * 2):
    rows = [[tuple(sum(row[min(WIDTH - 1, max(0, x + d))][c] for d in (-2, 0, 2)) / 3 for c in range(3)) for x in range(WIDTH)] for row in rows]
  write_png(context.output_dir / 'photo.png', (
    [min(255, max(0, int(v + g))) for p in row for g in (grain.gauss(0, noise),) for v in p] for row in rows))
  metrics = {'psnr': round(psnr, 3), 'ssim': round(ssim, 4), 'halo': round(halo, 4), 'runtime': round(0.04 + 0.03 * r.random(), 4)}
  (context.output_dir / 'report.txt').write_text(''.join(f"{k}: {v}\n" for k, v in {'scene': scene, 'iso': iso, **metrics}.items()))
  return metrics
