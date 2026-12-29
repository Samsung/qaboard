// The metrics shown first. Run with: cd webapp && npx vitest run src/metrics/__tests__/keyMetrics.test.js
import fixture from "../../../../tests/fixtures/key-metrics.json";
import { chosen_metrics, headline_metric_key, key_metrics, list_metric_keys, with_key_metrics } from "../keyMetrics";
import { metrics_fill_defaults } from "../metricDefinitions";

// like the server's answers once normalized (api/normalize.js)
const filled = metrics => metrics && { ...metrics, available_metrics: metrics_fill_defaults(metrics.available_metrics) };

describe('the cases shared with qaboard/key_metrics.py', () => {
  test.each(fixture.cases.map(c => [c.name, c]))('%s', (_, { metrics, settings, used, expected }) => {
    expect(key_metrics(with_key_metrics(filled(metrics), settings), { used: used ? new Set(used) : undefined })).toEqual(expected);
  });
});

test('among metrics as important, those that changed most', () => {
  const metrics = filled({ available_metrics: { a: {}, b: {}, goal: { target: 1 }, note: { smaller_is_better: null } } });
  const changes = new Map([['a', 0.1], ['b', 0.5], ['note', 2], ['x', 0], ['y', 1]]);
  expect(key_metrics(metrics, { used: new Set(['a', 'b', 'goal', 'note', 'x', 'y']), changes })).toEqual(['goal', 'b', 'a', 'note', 'y', 'x']);
});

test("lists of commits: all those chosen, else a few, and the project's totals", () => {
  const totals = { tests: { group: 't' }, failed: { group: 't', part_of: 'tests' } };
  const many = Object.fromEntries(Array.from({ length: 9 }, (_, i) => [`m${i}`, {}]));
  expect(list_metric_keys(filled({ main_metrics: Object.keys(many), available_metrics: { ...many, ...totals } }))).toEqual([...Object.keys(many), 'tests', 'failed']);
  expect(list_metric_keys(filled({ available_metrics: many }))).toHaveLength(6);
  expect(list_metric_keys(filled({ default_metric: 'm8', available_metrics: many }))[0]).toBe('m8');
  expect(list_metric_keys(undefined)).toEqual([]);
  expect(chosen_metrics(filled({ default_metric: 'm8', available_metrics: many }))).toEqual([]);
});

describe("what the project's owners choose", () => {
  const metrics = filled({ default_metric: 'a', summary_metrics: ['a'], dashboard_metrics: ['a'], available_metrics: { a: {}, psnr: { label: 'PSNR', smaller_is_better: true }, mos: { key: true } } });

  test('replaces every list, and wins over directions of the code', () => {
    const chosen = with_key_metrics(metrics, { key: ['psnr'], definitions: { psnr: { smaller_is_better: false }, other: { smaller_is_better: null } } });
    expect(chosen).toMatchObject({ default_metric: 'psnr', main_metrics: ['psnr'], summary_metrics: ['psnr'], has_key_metrics: true, new_key_metrics: [] });
    expect(chosen.dashboard_metrics).toBeUndefined();
    expect(chosen.available_metrics.psnr).toMatchObject({ key: 'psnr', label: 'PSNR', smaller_is_better: false });
    expect(chosen.available_metrics.other).toMatchObject({ key: 'other', label: 'other', smaller_is_better: null });
  });

  test("on a commit's page, metrics that only its code marks come after, as new", () => {
    const settings = { key: ['psnr'] };
    expect(with_key_metrics(metrics, settings, filled({ available_metrics: { a: {} } }))).toMatchObject({ main_metrics: ['psnr', 'mos'], new_key_metrics: ['mos'] });
    // the project's code marks it too: its owners left it out
    expect(with_key_metrics(metrics, settings, metrics)).toMatchObject({ main_metrics: ['psnr'], new_key_metrics: [] });
  });

  test('only the owners say that failed runs count', () => {
    const plain = filled({ available_metrics: { a: {} } });
    expect(with_key_metrics(plain, { count_failed_runs: true })).toMatchObject({ count_failed_runs: true });
    expect(with_key_metrics(undefined, { count_failed_runs: true })).toMatchObject({ count_failed_runs: true });
    expect(with_key_metrics({ ...plain, count_failed_runs: true }, null)).not.toHaveProperty('count_failed_runs');
  });

  test('nothing set changes nothing', () => {
    const plain = filled({ main_metrics: ['a'], available_metrics: { a: {} } });
    expect(with_key_metrics(plain)).toBe(plain);
    expect(with_key_metrics(undefined, undefined)).toBeUndefined();
  });
});

test('rows show the first metric that their runs have', () => {
  const metrics = filled({ main_metrics: ['gone', 'psnr'], available_metrics: {} });
  expect(headline_metric_key(metrics, { psnr_average: 3, psnr_median: 3 })).toBe('psnr');
  expect(headline_metric_key(metrics, {})).toBe('gone');
});
