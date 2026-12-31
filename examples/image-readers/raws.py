"""
Raw images: the values as they were in memory, in image.raw, and what they are in a JSON file next to it, image.raw.json:
  {"height": 12288, "width": 16384, "dtype": "uint16", "pattern": "GRBG", "bit_depth": 10}
Optional: "channels" (3: height x width x 3 values), "offset" (bytes before the values). The rest is given as it is to
QA-Board, that knows the names of qaboard/sensor.py.
"""
import json
from pathlib import Path

EXTENSIONS = {'.raw'}


def sidecar_of(path):
  return Path(f"{path}.json")


def other_files(path):
  """When the sidecar is corrected, the image is read again"""
  return [sidecar_of(path)]


def read_image(path):
  import numpy as np
  info = json.loads(sidecar_of(path).read_text())
  shape = (info['height'], info['width'], *([info['channels']] if info.get('channels', 1) > 1 else []))
  dtype, offset = np.dtype(info['dtype']), info.get('offset', 0)
  expected, size = offset + dtype.itemsize * int(np.prod(shape)), Path(path).stat().st_size
  if size != expected:
    raise ValueError(f"{Path(path).name} has {size} bytes, its sidecar says {expected}")
  # Not np.fromfile, that reads all of it. Neither compute on the values here, e.g. their maximum for the metadata
  return np.memmap(path, dtype=dtype, mode='r', offset=offset, shape=shape), info
