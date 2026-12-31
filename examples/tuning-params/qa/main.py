"""
A toy image pipeline (sensor, denoise, sharpen, color) whose parameters come from configuration files.

run(context) computes made-up quality metrics from the parameters. params(context) describes the parameters to
QA-Board's tuning form, in the contract of qaboard/params_contract.py: names, types, current values, ranges, where each value comes from.
It also lists the blocks in the order they run, with their streams: the simulation of a run (its Simulation button) shows them.
Everything about the project's settings (files, block versions, defaults) stays here: QA-Board only reads the answer.
"""
import json
import random
import struct
import zlib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
BLOCKS = ['sensor', 'denoise', 'sharpen', 'color']   # in pipeline order


# The streams each block reads and writes. run() saves what a block writes in streams/<block>.<stream>.png
STREAMS = {
  'sensor': ([], ['raw']),
  'denoise': (['raw'], ['main', 'noise']),
  'sharpen': (['main'], ['main']),
  'color': (['main'], ['rgb']),
}
# What a run does, besides the blocks' parameters: checkboxes next to the simulation's Run button
FLAGS = {
  'run.hw': ('Run HW', "Run the blocks and save each one's streams. Without it, only the metrics"),
  'run.hal': ('Run HAL', 'Save the registers the settings translate to'),
}


# The simulation lets people stop the run after a block, and skip blocks (all but the first, that reads nothing)
STOP = 'run.stop_after'
BYPASS = {block: f'{block}.bypass' for block, (inputs, _) in STREAMS.items() if inputs}


def block_spec(block):
  return yaml.safe_load((ROOT / 'blocks' / f'{block}.yaml').read_text())


def resolve(configs):
  """
  {key: (value, source)} for this configuration: the block's defaults, then its version's table, then the
  configuration files in order, then values given as dicts (tuning values, or changes from the tuning form).
  """
  values = {}
  files = [c for c in configs if isinstance(c, str)]
  overrides = {}
  for c in configs:
    if isinstance(c, dict):
      overrides.update(c)
  set_by_files = {}
  for name in files:
    for key, value in (yaml.safe_load((ROOT / 'configs' / name).read_text()) or {}).items():
      set_by_files[key] = (value, {"path": f"configs/{name}"})
  set_by_files.update({k: (v, {"comment": "changed in the tuning form"}) for k, v in overrides.items()})
  for block in BLOCKS:
    spec = block_spec(block)
    version_key = f'{block}.__Version__'
    version = str(set_by_files.get(version_key, ('1.1.0',))[0])
    params = {**spec['params'], **((spec.get('version_params') or {}).get(version) or {})}
    by_version = (spec.get('versions') or {}).get(version) or {}
    for name, p in params.items():
      key = f'{block}.{name}'
      if key in set_by_files and not p.get('readonly'):
        values[key] = set_by_files[key]
      elif name in by_version:
        values[key] = (by_version[name], {"path": f"blocks/{block}.yaml", "comment": f"version {version}"})
      else:
        values[key] = (p['default'], {"comment": "default"})
    if version_key in set_by_files or spec.get('versions'):
      values[version_key] = (version, set_by_files.get(version_key, (None, {"comment": "default"}))[1])
  for key in FLAGS:
    values[key] = set_by_files.get(key, (True, {"comment": "default"}))
  for key in BYPASS.values():
    values[key] = set_by_files.get(key, (False, {"comment": "default"}))
  values[STOP] = set_by_files.get(STOP, ('', {"comment": "default"}))
  return values


def params(context):
  """The parameters of this configuration, for QA-Board's tuning form (version 1 of the contract)."""
  values = resolve(context.configs)
  described = []
  for block in BLOCKS:
    spec = block_spec(block)
    if spec.get('versions'):
      key = f'{block}.__Version__'
      described.append({"key": key, "type": "Categorical", "value": values[key][0],
                        "categories": ['Custom', *spec['versions']], "structural": True,
                        "description": f"Version of the {block} block: it decides which parameters exist",
                        "path": [block], "source": values[key][1]})
    version = str(values.get(f'{block}.__Version__', ('1.1.0',))[0])
    params_ = {**spec['params'], **((spec.get('version_params') or {}).get(version) or {})}
    for name, p in params_.items():
      key = f'{block}.{name}'
      value, source = values[key]
      described.append({
        "key": key, "type": p['type'], "value": value,
        **{k: p[k] for k in ('min', 'max', 'categories', 'shape', 'default', 'description', 'readonly') if k in p},
        "path": [block], "source": source,
      })
  for key, (label, description) in FLAGS.items():
    described.append({"key": key, "type": "Bool", "value": values[key][0], "label": label, "flag": True, "description": description})
  for block, key in BYPASS.items():
    described.append({"key": key, "type": "Bool", "value": values[key][0], "path": [block], "description": f"Skip the {block} block"})
  described.append({"key": STOP, "type": "String", "value": values[STOP][0], "stop": True, "description": "The last block to run, all of them if empty"})
  blocks = [{
    "path": [block],
    **({"bypass": BYPASS[block]} if block in BYPASS else {}),
    "inputs": inputs,
    "outputs": [{"name": name, "file": f"streams/{block}.{name}.png"} for name in outputs],
    "enabled": bool(values.get(f'{block}.enable', (True,))[0]),
  } for block, (inputs, outputs) in STREAMS.items()]
  return {"version": 1, "params": described, "blocks": blocks}


WIDTH, HEIGHT = 160, 120


def write_png(path, pixels):
  """8-bit PNG of rows of (r, g, b) in [0, 1]"""
  rows = b''.join(b'\0' + bytes(min(255, max(0, round(255 * c))) for pixel in row for c in pixel) for row in pixels)
  chunk = lambda kind, data: struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
  header = struct.pack('>IIBBBBB', WIDTH, HEIGHT, 8, 2, 0, 0, 0)
  path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


def blurred(image, radius):
  """A box filter, one direction after the other"""
  def lines(rows):
    out = []
    for row in rows:
      n = len(row)
      windows = [row[max(0, x - radius):x + radius + 1] for x in range(n)]
      out.append([sum(w) / len(w) for w in windows])
    return out
  return [list(row) for row in zip(*lines(zip(*lines(image))))]


def simulate(values, brightness, scene):
  """{(block, stream): rows of gray or (r, g, b)}: what each block makes of a synthetic scene. A bypassed one writes what it reads"""
  noise_of = random.Random(scene)
  def light(x, y):
    circle = (x - 50) ** 2 + (y - 60) ** 2 < 900
    bars = x > 95 and (x // max(2, 12 - y // 12)) % 2
    return (0.4 + 0.6 * brightness) * (0.35 + 0.3 * y / HEIGHT + (0.45 if circle else 0) + (0.4 if bars else 0))
  raw = [[light(x, y) + noise_of.gauss(0, 0.07) for x in range(WIDTH)] for y in range(HEIGHT)]
  strength = values['denoise.strength'] if values['denoise.enable'] and not values['denoise.bypass'] else 0
  smooth = blurred(raw, values['denoise.radius'])
  main = [[(1 - strength) * a + strength * b for a, b in zip(*rows)] for rows in zip(raw, smooth)]
  removed = [[0.5 + 4 * (a - b) for a, b in zip(*rows)] for rows in zip(raw, main)]
  soft = blurred(main, 1)
  threshold = values['sharpen.threshold'] / 255
  gain = 0 if values['sharpen.bypass'] else values['sharpen.gain']
  sharp = [[a + (gain * (a - b) if abs(a - b) > threshold else 0) for a, b in zip(*rows)] for rows in zip(main, soft)]
  matrix, saturation = values['color.matrix'], values['color.saturation']
  def colored(v, x):
    if values['color.bypass']:
      return [v, v, v]
    pixel = (v * (0.8 + 0.3 * x / WIDTH), v * 0.95, v * (1.1 - 0.3 * x / WIDTH))
    pixel = [sum(m * c for m, c in zip(row, pixel)) for row in matrix]
    gray = sum(pixel) / 3
    return [gray + saturation * (c - gray) for c in pixel]
  rgb = [[colored(v, x) for x, v in enumerate(row)] for row in sharp]
  return {('sensor', 'raw'): raw, ('denoise', 'main'): main, ('denoise', 'noise'): removed, ('sharpen', 'main'): sharp, ('color', 'rgb'): rgb}


def run(context):
  values = {k: v for k, (v, _) in resolve(context.configs).items()}
  brightness = float(yaml.safe_load(context.input_path.read_text()).get('brightness', 0.5))
  last = values[STOP] or BLOCKS[-1]
  ran = BLOCKS[:BLOCKS.index(last) + 1]
  gain = 0 if values['sharpen.bypass'] else values['sharpen.gain']
  strength = (0 if values['denoise.bypass'] else values['denoise.strength']) * (1 + values.get('denoise.chroma_sigma', 0) / 100)
  noise = (0.05 / (0.2 + brightness)) * (1 - 0.6 * min(1, strength)) * (1 + 0.1 * gain)
  sharpness = 0.3 + 0.05 * gain - 0.04 * strength * values['denoise.radius'] / 2
  halo = 0.2 + 0.15 * max(0, gain - 0.8)
  metrics = {"noise": round(noise, 4), "sharpness": round(sharpness, 4), "halo": round(halo, 4)}
  if last != BLOCKS[-1]:
    metrics = {}  # they're about the final image
  if values['run.hw']:
    (context.output_dir / 'streams').mkdir(exist_ok=True)
    for (block, stream), image in simulate(values, brightness, context.input_path.stem).items():
      if block not in ran:
        continue
      pixels = image if isinstance(image[0][0], list) else [[(v, v, v) for v in row] for row in image]
      write_png(context.output_dir / 'streams' / f'{block}.{stream}.png', pixels)
  if values['run.hal']:
    registers = [f"{key.replace('.', '|')}={json.dumps(value)}" for key, value in values.items() if key not in (*FLAGS, *BYPASS.values(), STOP)]
    (context.output_dir / 'registers.txt').write_text('\n'.join(registers) + '\n')
  (context.output_dir / 'settings.json').write_text(json.dumps(values, indent=2))
  return metrics
