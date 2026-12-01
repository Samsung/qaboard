"""The thumbnails' decoder of raw images. Run with: uv run --with pytest --with requests pytest deployments/sirc/cli/tests"""
import sys
import types
from pathlib import Path

from qaboard_site_sirc import thumbnails


def test_reads_raw_and_hex_with_cde(monkeypatch):
  calls = []
  cde_image = types.SimpleNamespace(read_image=lambda path: calls.append(('read', path)) or ('pixels', {'pattern': 'GRBG'}))
  backend_thumbnails = types.SimpleNamespace(from_pixels=lambda pixels, meta, size: calls.append(('from_pixels', pixels, meta, size)) or 'image')
  monkeypatch.setitem(sys.modules, 'cde', types.ModuleType('cde'))
  monkeypatch.setitem(sys.modules, 'cde.image', cde_image)
  monkeypatch.setitem(sys.modules, 'backend', types.ModuleType('backend'))
  monkeypatch.setitem(sys.modules, 'backend.thumbnails', backend_thumbnails)
  assert thumbnails.thumbnail('/data/a.RAW', 256) == 'image'
  assert calls == [('read', Path('/data/a.RAW')), ('from_pixels', 'pixels', {'pattern': 'GRBG'}, 256)]
  assert thumbnails.thumbnail('/data/a.hex', 64) == 'image'
  # Pillow and PyAV read the others
  assert thumbnails.thumbnail('/data/a.png', 64) is None
  assert thumbnails.thumbnail('/data/raw', 64) is None
