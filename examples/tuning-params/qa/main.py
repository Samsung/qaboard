"""
A toy image pipeline (sensor, denoise, sharpen, color) whose parameters come from configuration files.

run(context) computes made-up quality metrics from the parameters. params(context) describes the parameters to
QA-Board's tuning form, in the contract of qaboard/params_contract.py: names, types, current values, ranges, where each value comes from.
Everything about the project's settings (files, block versions, defaults) stays here: QA-Board only reads the answer.
"""
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
BLOCKS = ['sensor', 'denoise', 'sharpen', 'color']   # in pipeline order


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
                        "group": [block], "source": values[key][1]})
    version = str(values.get(f'{block}.__Version__', ('1.1.0',))[0])
    params_ = {**spec['params'], **((spec.get('version_params') or {}).get(version) or {})}
    for name, p in params_.items():
      key = f'{block}.{name}'
      value, source = values[key]
      described.append({
        "key": key, "type": p['type'], "value": value,
        **{k: p[k] for k in ('min', 'max', 'categories', 'shape', 'default', 'description', 'readonly') if k in p},
        "group": [block], "source": source,
      })
  return {"version": 1, "params": described}


def run(context):
  values = {k: v for k, (v, _) in resolve(context.configs).items()}
  brightness = float(yaml.safe_load(context.input_path.read_text()).get('brightness', 0.5))
  strength = values['denoise.strength'] * (1 + values.get('denoise.chroma_sigma', 0) / 100)
  noise = (0.05 / (0.2 + brightness)) * (1 - 0.6 * min(1, strength)) * (1 + 0.1 * values['sharpen.gain'])
  sharpness = 0.3 + 0.05 * values['sharpen.gain'] - 0.04 * strength * values['denoise.radius'] / 2
  halo = 0.2 + 0.15 * max(0, values['sharpen.gain'] - 0.8)
  metrics = {"noise": round(noise, 4), "sharpness": round(sharpness, 4), "halo": round(halo, 4)}
  (context.output_dir / 'settings.json').write_text(json.dumps(values, indent=2))
  return metrics
