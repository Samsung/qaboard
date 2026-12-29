import { common_aggregation, summary_cells, summary_sides } from '../summary';

const psnr = { key: 'psnr', label: 'PSNR', smaller_is_better: false };
// a result: each run's metrics, in the order of new's runs. undefined: no run
const side = (key, runs, more) => ({ key, label: key, ...of(runs.map(metrics => metrics && { metrics })), ...more });
const of = runs => ({ runs, counted: [...new Set(runs.filter(Boolean))], compared: runs.filter(Boolean), nb_matched: runs.filter(Boolean).length });
const psnrs = values => values.map(value => value === undefined ? undefined : { psnr: value });

test('each result has one number: the best says so, the others their change vs the baseline', () => {
  const sides = [side('new', psnrs([30, 40])), side('main', psnrs([20, 30]), { is_base: true }), side('strong', psnrs([35, 45]))];
  const [on_new, main, strong] = summary_cells(sides, psnr);
  expect(on_new).toMatchObject({ value: 35, change: 'better', is_best: false, worse: null });
  expect(main).toMatchObject({ value: 25, is_best: false });
  expect(main.delta).toBeUndefined();
  expect(strong).toMatchObject({ value: 40, is_best: true, delta: 15 });
});

test('the runs that got worse are counted when the number hides them', () => {
  const sides = [side('new', psnrs([60, 20, 25])), side('main', psnrs([30, 30, 25]), { is_base: true }), side('weak', psnrs([20, 20, 25]))];
  const [on_new, , weak] = summary_cells(sides, psnr);
  expect(on_new).toMatchObject({ change: 'better', worse: 1 });
  // the number says it
  expect(weak).toMatchObject({ change: 'worse', worse: null });
});

test('a result without all its runs is neither the best, nor better or worse: those missing may be the hard ones', () => {
  const sides = [side('new', psnrs([50, 20])), side('main', psnrs([45, 20]), { is_base: true }), side('partial', psnrs([50, undefined]))];
  const [on_new, , partial] = summary_cells(sides, psnr);
  expect(partial).toMatchObject({ value: 50, count: 1, is_partial: true, is_best: false, change: 'changed' });
  expect(on_new).toMatchObject({ is_best: true, is_partial: false });
});

test('a run that several new runs match counts once: a sum is the one that result had', () => {
  const total = { key: 'total', smaller_is_better: true, aggregation: 'sum' };
  const only = { metrics: { total: 5 } };
  const sides = [side('new', [{ total: 1 }, { total: 2 }]), { key: 'main', label: 'main', is_base: true, ...of([only, only]) }];
  // ...and it isn't missing runs
  expect(summary_cells(sides, total)[1]).toMatchObject({ value: 5, count: 1, is_partial: false });
});

test("a sweep's runs that equal their reference didn't change, whichever inputs have more of them", () => {
  const easy = { metrics: { psnr: 40 } }, hard = { metrics: { psnr: 20 } };
  const sides = [side('new', psnrs([40, 40, 40, 20])), { key: 'main', label: 'main', is_base: true, ...of([easy, easy, easy, hard]) }];
  const [on_new, main] = summary_cells(sides, psnr);
  expect(on_new).toMatchObject({ value: 35, change: 'same' });
  expect(main).toMatchObject({ value: 35, count: 2 });
  const [geomean] = summary_cells([side('new', psnrs([1, 100])), sides[1]], { ...psnr, aggregation: 'geomean' });
  expect(geomean.value).toBeCloseTo(10);
});

test('the metric says how to make one number, and what its target is', () => {
  const failed = { key: 'failed', smaller_is_better: true, target: 1, aggregation: 'sum' };
  const sides = [side('new', [{ failed: 0 }, { failed: 3 }]), side('main', [{ failed: 2 }, { failed: 2 }], { is_base: true }), side('none', [{}, {}])];
  const [on_new, main, none] = summary_cells(sides, failed);
  expect(on_new).toMatchObject({ value: 3, misses: 1, is_best: true });
  expect(main).toMatchObject({ value: 4, misses: 2 });
  expect(none).toMatchObject({ count: 0, is_partial: false, is_best: false, misses: 0 });
  expect(common_aggregation([psnr, failed])).toBeNull();
  expect(common_aggregation([psnr, { ...psnr, key: 'ssim' }])).toBe('average');
});

test("each new run is compared with its own run in each result; those that didn't finish don't count", () => {
  const outputs_new = [{ id: 1, reference_id: 'a' }, { id: 2, reference_id: 'b' }, { id: 3 }];
  const ref_batch = { outputs: { a: { id: 'a' }, b: { id: 'b', is_pending: true } } };
  const other = { key: 'other', find: output => ({ output: output.id === 3 ? { id: 'z' } : undefined, mismatch: null }) };
  const [on_new, reference, third] = summary_sides([{ key: 'new', is_new: true }, { key: 'reference', is_compared: true }, other], outputs_new, ref_batch);
  expect(on_new.nb_matched).toBe(3);
  expect(reference.runs.map(run => run?.id)).toEqual(['a', undefined, undefined]);
  expect(third.runs.map(run => run?.id)).toEqual([undefined, undefined, 'z']);
  expect(third.nb_matched).toBe(1);
});

test("a run about another area isn't compared, nor missing from the results", () => {
  const outputs_new = [{ id: 1, reference_id: 'a', metrics: { psnr: 30 }, reference_mismatch: { region: { x: 0, y: 0, w: 5, h: 5 } } }];
  const ref_batch = { outputs: { a: { id: 'a', metrics: { psnr: 40 } } }, filtered: { outputs: ['a'] } };
  const [, reference] = summary_sides([{ key: 'new', is_new: true }, { key: 'reference', is_compared: true }], outputs_new, ref_batch);
  expect(reference).toMatchObject({ counted: [], nb_matched: 0, nb_others: 0 });
});

test("failed runs are left out of each result's numbers, unless they count", () => {
  const run = (id, psnr, more) => ({ id, metrics: { psnr }, ...more });
  const batch = runs => ({ outputs: Object.fromEntries(runs.map(r => [r.id, r])), filtered: { outputs: runs.map(r => r.id) } });
  const new_batch = batch([run(1, 30, { reference_id: 'a' }), run(2, 40, { reference_id: 'b' }), run(3, 5, { reference_id: 'c', is_failed: true })]);
  const ref_batch = batch([run('a', 30), run('b', 10, { is_failed: true }), run('c', 20)]);
  const sides = [{ key: 'new', is_new: true }, { key: 'reference', is_compared: true, is_base: true }];
  // the page's (compute_batches)
  new_batch.reference_of = output => ref_batch.outputs[output.reference_id];
  const outputs_new = [new_batch.outputs[1], new_batch.outputs[2]];
  const [on_new, reference] = summary_sides(sides, outputs_new, ref_batch, { new_batch });
  expect([on_new, reference].map(side => side.counted.map(run => run.id))).toEqual([[1, 2], ['a']]);
  expect([on_new, reference].map(side => side.failed.map(run => run.id))).toEqual([[3], ['b']]);
  expect(reference.nb_others).toBe(0);
  const all = summary_sides(sides, Object.values(new_batch.outputs), ref_batch, { new_batch, count_failed: true });
  expect(all.map(side => side.counted.length)).toEqual([3, 3]);
});

test("the runs of a reference that no new run matches are left out, until people count all of them", () => {
  const run = (id, psnr) => ({ id, metrics: { psnr } });
  const batch = runs => ({ outputs: Object.fromEntries(runs.map(r => [r.id, r])), filtered: { outputs: runs.map(r => r.id) } });
  const outputs_new = [{ ...run(1, 30), reference_id: 'a' }, { ...run(2, 40), reference_id: 'b' }];
  const ref_batch = batch([run('a', 30), run('b', 40), run('c', 80), { ...run('d', 10), is_pending: true }]);
  const other_batch = batch([run('x', 20), run('y', 60)]);
  const sides = [
    { key: 'new', is_new: true },
    { key: 'reference', is_compared: true, is_base: true },
    // it has a run for one of the new runs
    { key: 'other', batch: other_batch, find: output => ({ output: output.id === 1 ? other_batch.outputs.x : undefined, mismatch: null }) },
  ];
  const values = options => summary_cells(summary_sides(sides, outputs_new, ref_batch, options), psnr).map(cell => cell.value);
  expect(summary_sides(sides, outputs_new, ref_batch).map(side => side.nb_others)).toEqual([0, 1, 1]);
  expect(values()).toEqual([35, 35, 20]);
  expect(values({ counts_all: true })).toEqual([35, 50, 40]);
  // the new run hidden by the filter, or still running, matches c: it isn't missing from the new results
  const hidden = { id: 3 };
  const new_batch = { outputs: { 1: outputs_new[0], 2: outputs_new[1], 3: hidden }, reference_of: output => output === hidden ? ref_batch.outputs.c : undefined };
  expect(summary_sides(sides, outputs_new, ref_batch, { new_batch }).map(side => side.nb_others)).toEqual([0, 0, 1]);
  // more runs don't make up for the one that's missing: it can't be the best, nor be said better or worse
  const [, , other] = summary_cells(summary_sides(sides, outputs_new, ref_batch, { counts_all: true }), psnr);
  expect(other).toMatchObject({ count: 2, covered: 1, most: 2, is_partial: true, is_best: false, change: 'changed' });
});
