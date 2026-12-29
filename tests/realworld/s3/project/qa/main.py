"""Files of the kinds that matter to a storage: small, big enough to go in parts, with names that need escaping"""
import hashlib
import shutil
import struct


def tiff(path, width, height):
  """An uncompressed RGB TIFF: browsers don't open them, the image server does"""
  row = b''.join(bytes((x * 255 // width, 0, 255 - x * 255 // width)) for x in range(width))
  entries = [(256, 4, width), (257, 4, height), (258, 3, 8), (259, 3, 1), (262, 3, 2), (273, 4, 8), (277, 3, 3), (278, 4, height), (279, 4, len(row) * height), (284, 3, 1)]
  with path.open('wb') as f:
    f.write(struct.pack('<2sHI', b'II', 42, 8 + len(row) * height))
    for y in range(height):
      f.write(row[:-3] + bytes((y * 255 // height,) * 3))
    f.write(struct.pack('<H', len(entries)))
    for tag, kind, value in entries:
      f.write(struct.pack('<HHI', tag, kind, 1) + (struct.pack('<HH', value, 0) if kind == 3 else struct.pack('<I', value)))
    f.write(struct.pack('<I', 0))


def run(context):
  print(f"Reading {context.input_path}")
  data = context.input_path.read_bytes()
  shutil.copy(context.input_path, context.output_dir / 'out.png')
  names = context.output_dir / 'names'
  names.mkdir(exist_ok=True)
  for name in ('été 100% #1?.png', 'a%2Fb+c&d=e.png', '日本語 #1?.png'):
    shutil.copy(context.input_path, names / name)
  (context.output_dir / 'empty.txt').touch()
  tiff(context.output_dir / 'big.tiff', 3000, 2000)
  if 'night' in context.input_path.name:
    block = hashlib.sha256(data).digest() * 32768  # 1 MiB
    with (context.output_dir / 'weights.bin').open('wb') as f:
      for i in range(130):
        f.write(bytes([i]) + block[1:])
  return {'size': len(data)}
