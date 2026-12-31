"""The analysis of images' own values on the server (backend/image_analysis.py), against computations on all the values"""
import math

import numpy as np
import pytest

from backend import image_analysis as ia


def reference_stats(v, black=None, white=None):
  """What the viewer computes from the sorted values (channelStats in webapp/src/image-viewer/cfa.js)"""
  v = np.sort(v.astype(np.float64))
  n = len(v)
  at = lambda p: v[min(n - 1, max(0, math.ceil(p * n) - 1))]
  return {
    'count': n, 'mean': v.mean(), 'std': v.std(), 'min': v[0], 'p1': at(0.01), 'median': at(0.5), 'p99': at(0.99),
    'max': v[-1], 'low': (v <= black).mean() if black is not None else None, 'high': (v >= white).mean() if white is not None else None,
  }


@pytest.mark.parametrize('dtype, top', [(np.uint16, 4096), (np.uint8, 256), (np.int16, 1000), (np.int32, 70000)])
def test_mosaic_statistics_are_exact(dtype, top):
  rng = np.random.default_rng(0)
  image = rng.integers(-top if np.dtype(dtype).kind == 'i' else 0, top, (101, 133)).astype(dtype)
  cells = [1, 0, 3, 2]
  layout = ia.Layout('cfa', 2, cells)
  # a region that starts on an odd pixel
  result = ia.analyze(image, (3, 5, 90, 70), layout, black=64, white=top - 1)
  region = image[5:75, 3:93]
  y, x = np.mgrid[5:75, 3:93]
  channel = np.array(cells)[(y % 2) * 2 + x % 2]
  for c in range(4):
    expected = reference_stats(region[channel == c], 64, top - 1)
    for key, value in expected.items():
      assert result['stats'][c][key] == pytest.approx(value, abs=1e-9), (c, key)
    for scale in ('linear', 'log'):
      if result['histograms'][scale]:
        assert sum(result['histograms'][scale]['counts'][c]) == expected['count']
  # the profile of the columns: each position is a period of the CFA
  k = 7
  columns = (x >= 3 + 2 * k) & (x < 5 + 2 * k)
  for c in range(4):
    assert result['columns']['mean'][4 * k + c] == pytest.approx(region[columns & (channel == c)].mean(), abs=1e-3)
  assert result['columns']['x'][k] == 3 + 2 * k + 1


def test_floats_without_their_nans():
  rng = np.random.default_rng(1)
  image = rng.normal(0.5, 0.2, (80, 90, 3)).astype(np.float32)
  image[3, 4, 1] = np.nan
  result = ia.analyze(image, (0, 0, 90, 80), ia.Layout('channels', count=3), black=0.0, white=1.0)
  values = image[..., 1][np.isfinite(image[..., 1])]
  stats = result['stats'][1]
  assert stats['count'] == values.size
  assert stats['mean'] == pytest.approx(values.mean(), abs=1e-6)
  assert stats['high'] == pytest.approx((values >= 1).mean())
  # the percentiles come from 65536 bins between the min and max
  assert stats['median'] == pytest.approx(np.median(values), abs=2 * float(np.ptp(image[np.isfinite(image)])) / ia.FINE_BINS)
  assert not result['integers']
  # negative values: no log scale
  assert result['histograms']['log'] is None


def test_values_beyond_the_white_level_are_not_cut():
  image = np.array([[10, 200, 300, 1000]], dtype=np.uint16)
  result = ia.analyze(image, (0, 0, 4, 1), ia.Layout(), white=255)
  edges = result['histograms']['linear']['edges']
  assert edges[0] == 0 and edges[-1] == 1001
  counts = result['histograms']['linear']['counts'][0]
  assert [edges[i] for i, n in enumerate(counts) if n] == [10, 200, 300, 1000]
  assert result['stats'][0]['high'] == 0.5


@pytest.mark.parametrize('integers', [True, False])
def test_log_edges(integers):
  edges, c = ia.histogram_edges(0, 65535 if integers else 1.0, integers, log=True)
  assert edges[0] == 0 and edges[-1] == (65536 if integers else 1.0)
  assert np.all(np.diff(edges) > 0)
  if integers:
    assert c == 1 and list(edges[:5]) == [0, 1, 2, 3, 4]
  else:
    assert c == pytest.approx(1e-4)
  # evenly spaced in log10(1 + v / c)
  t = np.log10(1 + edges / c)
  assert np.diff(t)[-10:] == pytest.approx(np.diff(t)[-1], rel=0.01)
  assert ia.histogram_edges(-1, 10, integers, log=True) == (None, None)


def test_highlight_of_color_values():
  image = np.zeros((4, 6, 3), dtype=np.float32)
  image[1, 2] = [5, 5, 50]
  image[2, 3] = [5, np.nan, 5]
  region, scale, inside, outside, selected, total = ia.highlight(image, (0, 0, 6, 4), ia.Layout('channels', count=3), 1, 10, [True, True, False])
  assert scale == 1
  assert inside[1, 2] == 255 and inside.sum() == 255
  # without a value: neither in nor out
  assert inside[2, 3] == 0 and outside[2, 3] == 0
  assert (selected, total) == (1, 23)


def test_mask_scale():
  assert ia.mask_scale(1000, 1000, 1 << 20) == 1
  assert ia.mask_scale(12000, 8000, 1 << 21) == 8


@pytest.mark.parametrize('dtype', [np.uint8, np.uint16, np.int16, '>u2', np.int64, np.bool_])
@pytest.mark.parametrize('kind', ['cfa', 'channels'])
def test_small_integers_counted_in_threads(dtype, kind, monkeypatch):
  """8 and 16-bit integers (and wider ones with such values) are summed as integers, by bands in threads: like the plain computation"""
  monkeypatch.setattr(ia, 'SMALL_BAND_PIXELS', 1000)
  dtype = np.dtype(dtype)
  low, high = (0, 2) if dtype == np.bool_ else (-3000, 3000) if dtype.kind == 'i' else (0, np.iinfo(dtype).max + 1)
  shape = (211, 173) if kind == 'cfa' else (211, 173, 3)
  image = np.random.default_rng(0).integers(low, high, shape).astype(dtype)
  layout = ia.Layout('cfa', 2, (0, 1, 1, 2)) if kind == 'cfa' else ia.Layout('channels')
  x, y, w, h = 3, 5, 150, 201
  result = ia.analyze(image, (x, y, w, h), layout)
  rows, columns = np.indices(shape[:2])
  region = (slice(y, y + h), slice(x, x + w))
  cells = np.array([[0, 1], [1, 2]])[rows % 2, columns % 2][region]
  for channel, stats in enumerate(result['stats']):
    values = (image[region][cells == channel] if kind == 'cfa' else image[region][..., channel]).astype(np.float64)
    assert (stats['count'], stats['min'], stats['max']) == (values.size, values.min(), values.max())
    assert stats['mean'] == pytest.approx(values.mean(), rel=1e-6, abs=1e-6) and stats['std'] == pytest.approx(values.std(), rel=1e-6)
  lo, hi = (0.5, 1.5) if dtype == np.bool_ else (10.5, 100.2)
  *_, selected, total = ia.highlight(image, (x, y, w, h), layout, lo, hi, [1, 1, 1])
  values = image[region].astype(np.float64)
  assert (selected, total) == (((values >= lo) & (values <= hi)).sum() if kind == 'cfa' else ((values >= lo) & (values <= hi)).all(axis=2).sum(), h * w)
