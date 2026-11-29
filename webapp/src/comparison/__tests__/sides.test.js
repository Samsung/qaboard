// The results shown on the commit page, and what the run cards and tables compute from them
// Run with: cd webapp && npm test -- sides
import { matrix_rows, metric_cells, settings_matrix, shown_sides, several_shown, side_runs, side_warning, spread, spread_sorter } from '../sides';
import { sorted_ids, change_key } from '../../selectors/sorting';
import { side_color } from '../../sideColors';

const run = (id, metrics, extra) => ({ id, test_input_path: 'a.png', configurations: ['base'], extra_parameters: {}, platform: 'linux', metrics, ...extra });
// a reference shown together: `runs`, its run for each new run's id
const other = (index, label, runs, extra) => ({
  key: `reference-${index + 1}`, index, label, color: side_color(index + 1),
  find: output => runs[output.id] ?? { output: undefined, mismatch: null },
  ...extra,
});
const page = (options = {}) => shown_sides({
  new_side: { label: 'new', color: side_color(0) },
  reference: { label: 'develop', color: side_color(1) },
  ...options,
});
const psnr = { key: 'psnr', smaller_is_better: false };
const runtime = { key: 'runtime', smaller_is_better: true };

describe('shown_sides', () => {
  test('new, then the references in the order of their rows; the base is the reference compared by default', () => {
    const sides = page({ ref_index: 1, together: [other(0, 'v2.3', {}), other(2, 'best AWB', {})] });
    expect(sides.map(side => side.label)).toEqual(['new', 'v2.3', 'develop', 'best AWB']);
    expect(sides.map(side => side.is_base)).toEqual([false, false, true, false]);
    expect(page({ base: 'new', together: [other(1, 'v2.3', {})] }).map(side => side.is_base)).toEqual([true, false, false]);
  });

  test('with one reference shown, the page compares two results as before', () => {
    expect(several_shown(page())).toBe(false);
    expect(several_shown(null)).toBe(false);
    expect(several_shown(page({ together: [other(1, 'v2.3', {})] }))).toBe(true);
  });
});

describe('side_runs', () => {
  const new_run = run('n1', { psnr: 32 }, { reference_mismatch: { configurations: ['other'], platform: null, test_input_path: null, extra_parameters: null } });
  const sides = page({ together: [
    other(1, 'v2.3', {}),
    other(2, 'best AWB', { n1: { output: run('b1', { psnr: 31 }), mismatch: { configurations: ['awb'], platform: 'windows', test_input_path: null, extra_parameters: null } } }),
    other(3, 'nightly', {}, { loading: true }),
  ] });
  const runs = side_runs(sides, new_run, run('r1', { psnr: 30 }));

  test("each side's run for a new run: the reference compared's is the page's, the others find theirs", () => {
    expect(runs.map(r => r.output?.id)).toEqual(['n1', 'r1', undefined, 'b1', undefined]);
    // no reference run at all
    expect(side_runs(sides, new_run, undefined)[1].output).toBeUndefined();
  });

  test('the one-line warnings: a run that differs, no run, nothing while runs load', () => {
    expect(runs.map(side_warning)).toEqual([null, '≠ config', 'no run', '≠ settings', null]);
  });
});

describe('metric_cells', () => {
  const sides = page({ together: [other(1, 'v2.3', {}), other(2, 'best AWB', {})] });
  const with_values = (values, key, picked = sides) => picked.map((side, i) => ({ ...side, output: values[i] === undefined ? undefined : run(i, { [key]: values[i] }) }));

  test('the best value follows the direction of the metric; changes are relative to the base', () => {
    const cells = metric_cells(with_values([32.6, 31.4, 30.6, 31.7], 'psnr'), psnr);
    expect(cells.map(cell => cell.is_best)).toEqual([true, false, false, false]);
    expect(cells.map(cell => cell.change)).toEqual(['better', undefined, 'worse', 'same']);
    expect(cells[0].delta_relative).toBeCloseTo(1.2 / 31.4, 4);
    expect(cells[1].delta_relative).toBeUndefined();
    // lower is better
    const slower = metric_cells(with_values([38, 41, 44, 40], 'runtime'), runtime);
    expect(slower.map(cell => cell.is_best)).toEqual([true, false, false, false]);
    expect(slower.map(cell => cell.change)).toEqual(['better', undefined, 'worse', 'better']);
  });

  test('with new as the base, the references are compared with it', () => {
    const on_new = page({ base: 'new', together: [other(1, 'v2.3', {})] });
    const cells = metric_cells(with_values([40, 30, 44], 'psnr', on_new), psnr);
    expect(cells.map(cell => cell.change)).toEqual([undefined, 'worse', 'better']);
    expect(cells.map(cell => cell.is_best)).toEqual([false, false, true]);
  });

  test('no best without a direction, when all values are the same, or with one value; no change without both values', () => {
    expect(metric_cells(with_values([1, 2, 3, 4], 'x'), { key: 'x', smaller_is_better: null }).map(cell => cell.is_best)).toEqual([false, false, false, false]);
    expect(metric_cells(with_values([1, 2, 3, 4], 'x'), { key: 'x', smaller_is_better: null })[0].change).toBe('changed');
    expect(metric_cells(with_values([5, 5, 5, 5], 'psnr'), psnr).some(cell => cell.is_best)).toBe(false);
    const missing = metric_cells(with_values([5, undefined, 7, 'ok'], 'psnr'), psnr);
    expect(missing.map(cell => cell.is_best)).toEqual([false, false, true, false]);
    expect(missing.every(cell => cell.change === undefined)).toBe(true);
  });
});

describe('sorting by a change', () => {
  const sides = on => page({ base: on, together: [other(1, 'v2.3', {
    1: { output: run('o1', { psnr: 30 }), mismatch: null },
    2: { output: run('o2', { psnr: 10 }), mismatch: null },
  })] });
  const outputs = { 1: run(1, { psnr: 31 }, { reference_id: 'r1' }), 2: run(2, { psnr: 30 }, { reference_id: 'r2' }), 3: run(3, { psnr: 30 }) };
  const ref_outputs = { r1: run('r1', { psnr: 20 }), r2: run('r2', { psnr: 29 }) };
  const sort = spread_of => sorted_ids([1, 2, 3], outputs, change_key('psnr'), -1, ref_outputs, spread_of);

  test('a reference is the base: by the change of new vs the reference compared', () => {
    expect(spread_sorter(sides('reference'))).toBeUndefined();
    expect(spread_sorter(page({ base: 'new' }))).toBeUndefined();
    expect(sort(undefined)).toEqual([1, 2, 3]);
  });

  test('new is the base of several references: by how far apart the results are, runs with one value last', () => {
    const spread_of = spread_sorter(sides('new'));
    expect(spread_of(outputs[1], ref_outputs.r1, 'psnr')).toBe(11);
    expect(spread_of(outputs[2], ref_outputs.r2, 'psnr')).toBe(20);
    expect(spread_of(outputs[3], undefined, 'psnr')).toBeUndefined();
    expect(sort(spread_of)).toEqual([2, 1, 3]);
    expect(spread([{ output: run(1, { psnr: 'ok' }) }, { output: run(2, { psnr: 3 }) }], 'psnr')).toBeUndefined();
  });
});

test('the metrics matrix puts the longer list down the rows, unless users chose', () => {
  expect(matrix_rows('auto', 4, 3)).toBe('results');
  expect(matrix_rows('auto', 4, 8)).toBe('metrics');
  expect(matrix_rows('auto', 3, 3)).toBe('results');
  expect(matrix_rows('metrics', 4, 3)).toBe('metrics');
  expect(matrix_rows('results', 4, 8)).toBe('results');
});

describe('settings_matrix', () => {
  const sides = page({ together: [other(1, 'v2.3', {}), other(2, 'best AWB', {})] });
  const with_runs = runs => sides.map((side, i) => ({ ...side, output: runs[i] }));

  test('only the settings that differ are columns; cells that differ from the base are marked; no run is an empty row', () => {
    const { columns, rows } = settings_matrix(with_runs([
      run(1, {}, { extra_parameters: { 'denoise.threshold': 0.12, awb: 'gw-v1' } }),
      run(2, {}, { extra_parameters: { 'denoise.threshold': 0.15, awb: 'gw-v1' } }),
      undefined,
      run(4, {}, { configurations: ['awb-v2'], extra_parameters: { 'denoise.threshold': 0.15, awb: 'gw-oct' }, platform: 'windows' }),
    ]));
    expect(columns.map(column => column.label)).toEqual(['configuration', 'denoise.threshold', 'awb', 'platform']);
    expect(rows[0].cells.map(cell => [cell.text, cell.differs])).toEqual([['base', false], ['0.12', true], ['"gw-v1"', false], ['linux', false]]);
    // the base
    expect(rows[1].cells.some(cell => cell.differs)).toBe(false);
    expect(rows[2].cells).toBeNull();
    expect(rows[3].cells.map(cell => cell.differs)).toEqual([true, false, true, true]);
  });

  test('nothing differs: no columns', () => {
    expect(settings_matrix(with_runs([run(1, {}), run(2, {}), run(3, {}), run(4, {})])).columns).toEqual([]);
  });

  test('a setting only some runs have is a column, and differs from a base without it', () => {
    const { columns, rows } = settings_matrix(with_runs([run(1, {}, { extra_parameters: { lr: 1 } }), run(2, {}), run(3, {}), run(4, {})]));
    expect(columns.map(column => column.label)).toEqual(['lr']);
    expect(rows.map(row => row.cells[0])).toEqual([{ text: '1', differs: true }, { text: '', differs: false }, { text: '', differs: false }, { text: '', differs: false }]);
  });
});
