// The results shown on the commit page, and what the run cards and tables compute from them
// Run with: cd webapp && npm test -- sides
import { delta_words, match_counts, match_summary, matrix_rows, metric_cells, settings_matrix, shown_sides, several_shown, side_runs, side_warning, sorts_by_spread, spread, spread_sorter } from '../sides';
import { sorted_ids, change_key } from '../../selectors/sorting';
import { side_color } from '../../design/sideColors';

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
    const sides = page({ reference: { label: 'develop', color: side_color(1), id: 'p/dev', index: 1 }, together: [other(0, 'v2.3', {}), other(2, 'best AWB', {})] });
    expect(sides.map(side => side.label)).toEqual(['new', 'v2.3', 'develop', 'best AWB']);
    expect(sides.map(side => side.is_base)).toEqual([false, false, true, false]);
    // their row among the references', and an id that follows them
    expect(sides.map(side => side.index)).toEqual([undefined, 0, 1, 2]);
    expect(sides.map(side => side.id)).toEqual(['new', 'reference-1', 'p/dev', 'reference-3']);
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

  test('an annotation whose box was redrawn since the reference ran, or a run people picked about another area', () => {
    const same = { configurations: null, platform: null, test_input_path: null, extra_parameters: null };
    const warning = mismatch => side_warning(side_runs(sides, { ...new_run, reference_mismatch: { ...same, ...mismatch } }, run('r1', { psnr: 30 }))[1]);
    expect(warning({ region: { x: 1, y: 2, w: 3, h: 4, redrawn: true } })).toBe('area redrawn');
    expect(warning({ region: { redrawn: false } })).toBe('other area');
    expect(warning({ platform: 'windows', region: { x: 1, y: 2, w: 3, h: 4, redrawn: true } })).toBe('≠ settings');
  });

  test("a run whose annotations changed since a reference's says it, and isn't compared with it", () => {
    const used = label => ({ data: { annotations: [{ id: 'a', labels: [label] }], annotations_used: { version: 1, digest: label, count: 1 } } });
    const [now, then] = side_runs(sides, { ...new_run, reference_mismatch: null, ...used('van') }, { ...run('r1', { psnr: 40 }), ...used('car') });
    expect(side_warning(then)).toBe('annotations changed');
    const [cell, base] = metric_cells([{ ...now, output: { ...now.output, metrics: { psnr: 30 } } }, then], { key: 'psnr', smaller_is_better: false });
    expect([cell.delta, cell.change, cell.is_best, base.is_best]).toEqual([undefined, undefined, false, false]);
  });

  test('for runs started from code, other settings are no warning: trying some is their point', () => {
    const from_code = { ...new_run, data: { sdk: {} } };
    const warned = side_runs(sides, from_code, run('r1', { psnr: 30 }));
    expect(warned.map(side_warning)).toEqual([null, null, 'no run', '≠ platform', null]);
    const new_batch = { outputs: { n1: { ...from_code, reference_id: 'r1' } }, filtered: { outputs: ['n1'] } };
    const counts = sides.slice(1, 4).map(side => match_counts(side, new_batch, { outputs: { r1: run('r1', {}) } }));
    expect(counts.map(match_summary)).toEqual(['', '1 no run', '1 ≠ platform']);
  });

  test("a reference's row in the header counts the same runs, and says it in the cards' words", () => {
    const new_batch = { outputs: { n1: new_run, n2: run('n2', {}) }, filtered: { outputs: ['n1', 'n2'] } };
    const ref_batch = { outputs: { r1: run('r1', {}) } };
    new_run.reference_id = 'r1';
    const counts = sides.slice(1).map(side => match_counts(side, new_batch, ref_batch));
    expect(counts.map(c => [c.total, c.same, c.differ, c.missing])).toEqual([[2, 0, 1, 1], [2, 0, 0, 2], [2, 0, 1, 1], [2, 0, 0, 2]]);
    expect(counts[2].differences).toEqual({ configurations: 1, platform: 1, test_input_path: 0, extra_parameters: 0, region: 0, annotations: 0 });
    expect(counts.map(match_summary)).toEqual(['1 ≠ config · 1 no run', '2 no run', '1 ≠ settings · 1 no run', '2 no run']);
    // the words of the runs' own warnings
    for (const [i, side] of sides.slice(1, 4).entries()) {
      const warnings = ['n1', 'n2'].map(id => side_warning(side_runs([side], new_batch.outputs[id], ref_batch.outputs[new_batch.outputs[id].reference_id])[0]));
      for (const warning of warnings) expect(match_summary(counts[i])).toContain(warning);
    }
    // runs filtered out don't count
    expect(match_counts(sides[1], { ...new_batch, filtered: { outputs: ['n2'] } }, ref_batch)).toMatchObject({ total: 1, missing: 1 });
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

  test("a run about another area is neither better, worse nor the best", () => {
    const [on_new, main, release, tuned] = with_values([30, 31.4, 45, 31], 'psnr');
    const cells = metric_cells([on_new, main, { ...release, mismatch: { region: { x: 0, y: 0, w: 5, h: 5 } } }, tuned], psnr);
    expect(cells.map(cell => cell.change)).toEqual(['worse', undefined, undefined, 'worse']);
    expect(cells.map(cell => cell.is_best)).toEqual([false, true, false, false]);
  });

  test('from a base of 0, changes have no relative size but go one way', () => {
    const skipped = { key: 'skipped', smaller_is_better: true };
    const cells = metric_cells(with_values([2, 0, 0, 1], 'skipped'), skipped);
    expect(cells.map(cell => cell.change)).toEqual(['worse', undefined, 'same', 'worse']);
    expect(cells.map(cell => cell.delta_relative)).toEqual([null, undefined, 0, null]);
    expect(cells[0].delta).toBe(2);
    expect(metric_cells(with_values([2, 0], 'x'), { key: 'x', smaller_is_better: null })[0].change).toBe('changed');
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
    expect(sorts_by_spread(sides('reference'))).toBe(false);
    expect(sorts_by_spread(sides('new'))).toBe(true);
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

test('changes in words, for tooltips', () => {
  expect(delta_words('v2.3 release', -0.03, 'develop')).toBe('v2.3 release is 3% lower than develop, the baseline');
  expect(delta_words('develop', 0.25, 'new')).toBe('develop is 25% higher than new, the baseline');
  expect(delta_words('develop', 0.001, 'new')).toBe('develop is less than 0.5% higher than new, the baseline');
  expect(delta_words('develop', 0, 'new')).toBe('develop is the same as new, the baseline');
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
