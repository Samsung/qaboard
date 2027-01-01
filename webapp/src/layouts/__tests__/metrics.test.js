import { list_metrics, metric_cell, metric_width, run_metrics } from '../metrics';
import { metric_info, metrics_fill_defaults } from '../../metrics/metricDefinitions';

const available_metrics = metrics_fill_defaults({
  psnr: { label: 'PSNR', suffix: ' dB', smaller_is_better: false },
  failed: { label: 'Failed', smaller_is_better: true, target: 0, target_passfail: true },
});
const psnr = metric_info(available_metrics, 'psnr');
const failed = metric_info(available_metrics, 'failed');
const run = (id, metrics) => ({ id, metrics });

test("rows have the project's main metrics that the runs have, else the first few", () => {
  const keys = (metrics, outputs) => list_metrics({ metrics, outputs }).map(metric => metric.key);
  expect(keys({ available_metrics, main_metrics: ['failed', 'psnr'] }, [run(1, { psnr: 1 })])).toEqual(['psnr']);
  const many = Object.fromEntries(Array.from({ length: 12 }, (_, i) => [`m${i}`, i]));
  expect(keys({}, [run(1, many)])).toHaveLength(6);
  expect(keys(undefined, [run(1, { is_failed: true })])).toEqual([]);
});

test('changes are colored when they matter', () => {
  expect(metric_cell(run(1, { psnr: 36 }), run(2, { psnr: 40 }), psnr)).toMatchObject({ value: '36 dB', change: '-10%', tone: 'worse' });
  expect(metric_cell(run(1, { psnr: 44 }), run(2, { psnr: 40 }), psnr)).toMatchObject({ change: '+10%', tone: 'better' });
  expect(metric_cell(run(1, { psnr: 40.1 }), run(2, { psnr: 40 }), psnr).tone).toBeNull();
  expect(metric_cell(run(1, { psnr: 40 }), run(2, { psnr: 40 }), psnr)).toMatchObject({ change: '=', tone: 'same' });
});

test('no change from a reference run about another area', () => {
  const redrawn = { ...run(1, { psnr: 36 }), reference_mismatch: { region: { x: 0, y: 0, w: 5, h: 5, redrawn: true } } };
  expect(metric_cell(redrawn, run(2, { psnr: 40 }), psnr)).toMatchObject({ value: '36 dB', change: null, tone: null });
});

test('a change from 0 or close to it has no percentage, and a missed target shows', () => {
  expect(metric_cell(run(1, { failed: 1 }), run(2, { failed: 0 }), failed)).toMatchObject({ change: 'from 0', tone: 'worse', misses: true });
  expect(metric_cell(run(1, { psnr: 30 }), run(2, { psnr: 0.25 }), psnr)).toMatchObject({ change: 'from 0.25', tone: 'better' });
});

test('without a reference there is only the value; without a value, nothing', () => {
  expect(metric_cell(run(1, { psnr: 40 }), undefined, psnr)).toMatchObject({ value: '40 dB', change: null, tone: null });
  expect(metric_cell(run(1, {}), run(2, { psnr: 40 }), psnr)).toBeNull();
});

test('columns are wide enough for their longest value', () => {
  expect(metric_width(psnr, [run(1, { psnr: 123456.789 })])).toBeGreaterThan(metric_width(psnr, [run(1, { psnr: 1 })]));
});

describe("a run's metrics in a tile", () => {
  const available_metrics = metrics_fill_defaults(Object.fromEntries(['a', 'b', 'c', 'd'].map(key => [key, { label: key, smaller_is_better: false }])));
  const metrics = ['a', 'b', 'c', 'd'].map(key => metric_info(available_metrics, key));
  const shown = (values, attention, max = 3) => {
    const { cells, ...rest } = run_metrics({ metrics, available_metrics, max, attention, output: run(1, values), output_ref: run(2, { a: 1, b: 1, c: 1, d: 1 }) });
    return { keys: cells.map(([{ key }]) => key), ...rest };
  };
  const values = { a: 1, b: 1, c: 1, d: 0.5 };

  test('are in the same order in all the tiles, and always have the one that decided', () => {
    expect(shown(values, { kind: 'regressed', change: { key: 'd' } })).toEqual({ keys: ['a', 'b', 'd'], quiet: false, decides: 'd' });
    expect(shown(values, { kind: 'regressed', change: { key: 'b' } }).keys).toEqual(['a', 'b', 'c']);
    expect(shown({ b: 1, d: 0.5 }, { kind: 'improved', change: { key: 'd' } }).keys).toEqual(['b', 'd']);
  });

  test('are quiet when nothing changed', () => {
    for (const kind of ['same', 'small', 'uncompared']) expect(shown(values, { kind }).quiet).toBe(true);
    for (const kind of ['regressed', 'missed', 'improved', 'changed']) expect(shown(values, { kind }).quiet).toBe(false);
    expect(shown(values, undefined).quiet).toBe(true);
    expect(shown({}, { kind: 'failed' }).keys).toEqual([]);
  });
});
