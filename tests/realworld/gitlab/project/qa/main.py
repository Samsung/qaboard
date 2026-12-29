"""Results that depend on the input and on the commit's settings.json, nothing else"""
import json
import zlib
from pathlib import Path


def run(context):
  settings = json.loads(Path('settings.json').read_text())
  if context.input_path.stem in settings.get('crash', []):
    raise ValueError(f"no output for {context.input_path.stem}")
  scene = zlib.crc32(context.input_path.stem.encode()) % 100 / 100
  (context.output_dir / 'report.txt').write_text(f"{context.input_path.stem}: {settings}\n")
  return {'psnr': round(30 + 8 * scene + settings['psnr'], 3), 'latency': round((10 + 5 * scene) * settings['slower'], 3)}
