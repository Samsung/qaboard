// What changed in each run vs its reference run, and which need a look first.
// Run with: cd webapp && npm test -- attention
import { attention_kinds, attention_metrics, attention_of, attention_order, compare_attention, small_change } from '../attention';

const available_metrics = {
  psnr: { smaller_is_better: false, target: 32 },
  halo: { smaller_is_better: true },
  size: { smaller_is_better: null },
};
const keys = ['psnr', 'halo', 'size'];
const run = (metrics, rest) => ({ id: 1, metrics, is_failed: false, is_pending: false, ...rest });
const of = (metrics, ref_metrics, rest, ref_rest) => attention_of(run(metrics, rest), ref_metrics && run(ref_metrics, ref_rest), keys, available_metrics);

describe('attention_of', () => {
  test('a regression decides, even when another metric improves more', () => {
    expect(of({ psnr: 40, halo: 0.11 }, { psnr: 30, halo: 0.1 })).toMatchObject({ kind: 'regressed', change: { key: 'halo', direction: 'worse' }, others: [] });
  });

  test('names the largest change, then the others', () => {
    expect(of({ psnr: 36, halo: 0.2 }, { psnr: 40, halo: 0.1 })).toMatchObject({ kind: 'regressed', change: { key: 'halo' }, others: [{ key: 'psnr' }] });
    expect(of({ psnr: 44, halo: 0.1 }, { psnr: 40, halo: 0.1 })).toMatchObject({ kind: 'improved', change: { key: 'psnr' }, others: [] });
  });

  test('metrics without a better direction only say that runs changed', () => {
    expect(of({ size: 12 }, { size: 10 })).toMatchObject({ kind: 'changed', change: { key: 'size', direction: null } });
    expect(of({ size: 12, psnr: 44 }, { size: 10, psnr: 40 }).kind).toBe('changed');
  });

  test("a metric's tolerance decides what is small", () => {
    const with_tolerance = (metrics, ref_metrics, tolerance) =>
      attention_of(run(metrics), run(ref_metrics), keys, { ...available_metrics, psnr: { ...available_metrics.psnr, tolerance } });
    // 0.5 dB of 40 is over the usual 0.2%
    expect(with_tolerance({ psnr: 39.5 }, { psnr: 40 }, '2%')).toMatchObject({ kind: 'small', change: { key: 'psnr', tolerated: true } });
    expect(with_tolerance({ psnr: 39.5 }, { psnr: 40 }, 0.5).kind).toBe('small');
    expect(with_tolerance({ psnr: 39 }, { psnr: 40 }, '2%').kind).toBe('regressed');
    // stricter than usual
    expect(with_tolerance({ psnr: 39.99 }, { psnr: 40 }, 0)).toMatchObject({ kind: 'regressed', change: { tolerated: false } });
    // it crosses its goal by less than what the project cares about
    expect(with_tolerance({ psnr: 31.9 }, { psnr: 32.1 }, '2%').kind).toBe('small');
    expect(with_tolerance({ psnr: 31.9 }, { psnr: 32.1 }, undefined)).toMatchObject({ kind: 'regressed', missed: 'psnr' });
    // the other metrics still decide
    expect(with_tolerance({ psnr: 39.5, halo: 0.2 }, { psnr: 40, halo: 0.1 }, '2%')).toMatchObject({ kind: 'regressed', change: { key: 'halo' }, others: [] });
  });

  test('small changes and equal metrics', () => {
    expect(of({ psnr: 40 * (1 - small_change / 2) }, { psnr: 40 })).toMatchObject({ kind: 'small', change: { key: 'psnr' } });
    // 0.4 dB is not small
    expect(of({ psnr: 39.6 }, { psnr: 40 }).kind).toBe('regressed');
    expect(of({ psnr: 40, halo: 0.1 }, { psnr: 40, halo: 0.1 })).toMatchObject({ kind: 'same', change: null });
  });

  test('missing a target the reference met is a regression, however small', () => {
    expect(of({ psnr: 31.99 }, { psnr: 32.01 })).toMatchObject({ kind: 'regressed', missed: 'psnr' });
    // the reference missed it too
    expect(of({ psnr: 31 }, { psnr: 31 })).toMatchObject({ kind: 'same', missed: null });
  });

  test('any change from 0 is larger than the others', () => {
    expect(of({ halo: 0.01, psnr: 20 }, { halo: 0, psnr: 40 }).change).toMatchObject({ key: 'psnr' }); // a target newly missed comes first
    expect(of({ halo: 0.01, psnr: 35 }, { halo: 0, psnr: 40 }).change).toMatchObject({ key: 'halo', size: Infinity });
  });

  test('failed, waiting, fixed and unmatched runs', () => {
    expect(of({}, { psnr: 40 }, { is_failed: true })).toMatchObject({ kind: 'failed', like_reference: false });
    expect(of({}, {}, { is_failed: true }, { is_failed: true })).toMatchObject({ kind: 'failed', like_reference: true });
    expect(of({}, { psnr: 40 }, { is_pending: true }).kind).toBe('pending');
    expect(of({ psnr: 40 }, {}, {}, { is_failed: true })).toMatchObject({ kind: 'improved', fixed: true });
    expect(of({ psnr: 40 }).kind).toBe('unmatched');
    // no metric in common: we can't say it's the same
    expect(of({ psnr: 40 }, { halo: 1 }).kind).toBe('uncompared');
  });
});

describe('runs that miss their targets', () => {
  const psnr = value => ({ metric: 'psnr', value, target: 30, smaller_is_better: false });
  const reasons = (...texts) => texts.map(reason => ({ reason }));

  test('with or without a reference, before what changed; failed and waiting runs are only that', () => {
    expect(of({ psnr: 28 }, null, { missed: [psnr(28)] })).toMatchObject({ kind: 'missed', reasons: [psnr(28)], like_reference: false, change: null });
    expect(of({ psnr: 28 }, { psnr: 34 }, { missed: [psnr(28)] })).toMatchObject({ kind: 'missed', like_reference: false, change: { key: 'psnr', direction: 'worse' } });
    expect(of({ psnr: 28 }, { psnr: 34 }, { missed: [psnr(28)], is_failed: true }).kind).toBe('failed');
    expect(of({ psnr: 28 }, { psnr: 34 }, { missed: [psnr(28)], is_pending: true }).kind).toBe('pending');
    expect(of({ psnr: 28 }, {}, { missed: [psnr(28)] }, { is_failed: true })).toMatchObject({ kind: 'missed', fixed: true });
    for (const missed of [null, undefined, []]) expect(of({ psnr: 40 }, { psnr: 40 }, { missed }).kind).toBe('same');
  });

  test('nothing new when the reference run misses the same: from its metrics, it may be older than what the server saves', () => {
    expect(of({ psnr: 28 }, { psnr: 29 }, { missed: [psnr(28)] }).like_reference).toBe(true);
    expect(of({}, {}, { missed: reasons('too dark') }, { missed: reasons('too dark') }).like_reference).toBe(true);
    expect(of({}, {}, { missed: reasons('too dark') }, { missed: reasons('blurry') }).like_reference).toBe(false);
    // what's new first
    expect(of({ psnr: 28 }, { psnr: 29 }, { missed: [psnr(28), ...reasons('too dark')] })).toMatchObject({ like_reference: false, reasons: [{ reason: 'too dark' }, psnr(28)] });
  });

  test('the new ones first, then those that got worse', () => {
    const runs = {
      better: of({ psnr: 29 }, { psnr: 20 }, { missed: [psnr(29)] }),
      worse: of({ psnr: 28 }, { psnr: 29 }, { missed: [psnr(28)] }),
      new: of({}, {}, { missed: reasons('too dark') }),
      regressed: of({ psnr: 35 }, { psnr: 50 }),
    };
    expect(Object.keys(runs).sort((a, b) => compare_attention(runs[a], runs[b]))).toEqual(['new', 'worse', 'better', 'regressed']);
  });
});

describe('a reference run about another area', () => {
  // its annotation was redrawn since, or people picked the run: the numbers are about two crops
  const mismatch = { region: { x: 1, y: 2, w: 3, h: 4, redrawn: true } };
  test("isn't a regression, nor an improvement", () => {
    expect(of({ psnr: 30 }, { psnr: 40 }, { reference_mismatch: mismatch })).toMatchObject({ kind: 'area', change: null });
    expect(of({ psnr: 44 }, { psnr: 40 }, { reference_mismatch: mismatch })).toMatchObject({ kind: 'area' });
  });
  test('a run that fails or misses its targets still says it', () => {
    expect(of({}, { psnr: 40 }, { is_failed: true, reference_mismatch: mismatch }).kind).toBe('failed');
    expect(of({ psnr: 30 }, { psnr: 40 }, { missed: [{ reason: 'dark' }], reference_mismatch: mismatch })).toMatchObject({ kind: 'missed', change: null });
  });
});

describe('annotations that someone changed since the reference ran', () => {
  const used = label => ({ data: { annotations: [{ id: 'a', labels: [label] }], annotations_used: { version: 1, digest: label, count: 1 } } });
  const compared = (now, then, output = {}) => attention_of({ metrics: { psnr: 30 }, ...used(now), ...output }, { id: 2, metrics: { psnr: 40 }, ...used(then) }, ['psnr'], { psnr: { smaller_is_better: false } });
  test("the run isn't worse: the numbers are against two ground truths", () => {
    expect(compared('van', 'car')).toMatchObject({ kind: 'annotations', change: null });
    expect(compared('car', 'car').kind).toBe('regressed');
    expect(compared('van', 'car', { is_failed: true }).kind).toBe('failed');
  });
});

describe('attention_metrics', () => {
  test("the project's summary metrics, else its main ones, else its default one, else all", () => {
    const available = { available_metrics: { a: {}, b: {}, compute_time: {} } };
    expect(attention_metrics({ ...available, summary_metrics: ['a'], main_metrics: ['a', 'b'] })).toEqual(['a']);
    expect(attention_metrics({ ...available, summary_metrics: [], main_metrics: ['b', 'compute_time'] })).toEqual(['b']);
    expect(attention_metrics({ ...available, default_metric: 'b' })).toEqual(['b']);
    expect(attention_metrics(available)).toEqual(['a', 'b']);
    expect(attention_metrics(undefined)).toEqual([]);
  });

  test('those the runs have', () => {
    expect(attention_metrics({ summary_metrics: ['a'], main_metrics: ['b'] }, new Set(['b']))).toEqual(['b']);
  });

  test("undeclared ones whose name says which way is better decide whether a run regressed", () => {
    const of = metrics => attention_of({ id: 1, metrics }, { id: 2, metrics: { rmse: 0.03, max: 0.1 } }, ['rmse', 'max'], undefined);
    expect(of({ rmse: 0.7, max: 0.1 })).toMatchObject({ kind: 'regressed', change: { key: 'rmse' } });
    expect(of({ rmse: 0.03, max: 0.9 })).toMatchObject({ kind: 'changed', change: { key: 'max' } });
  });

  test('undeclared ones when the project declares none', () => {
    expect(attention_metrics({ available_metrics: {}, main_metrics: [] }, new Set(['loss', 'acc', 'compute_time', 'is_failed']))).toEqual(['acc', 'loss']);
  });
});

test('compare_attention: by kind, new failures and missed targets first, then the largest change', () => {
  const runs = {
    same: of({ psnr: 40 }, { psnr: 40 }),
    improved: of({ psnr: 44 }, { psnr: 40 }),
    worse: of({ psnr: 35 }, { psnr: 40 }),
    worst: of({ halo: 0.3 }, { halo: 0.1 }),
    missed: of({ psnr: 31.9 }, { psnr: 32.1 }),
    failed_before: of({}, {}, { is_failed: true }, { is_failed: true }),
    failed: of({}, { psnr: 40 }, { is_failed: true }),
    from_zero: of({ halo: 0.3 }, { halo: 0 }),
  };
  expect(Object.keys(runs).sort((a, b) => compare_attention(runs[a], runs[b])))
    .toEqual(['failed', 'failed_before', 'missed', 'from_zero', 'worst', 'worse', 'improved', 'same']);
  expect(compare_attention(runs.from_zero, runs.from_zero)).toBe(0);
});

test('what can be skipped comes last, folded', () => {
  expect(attention_order.filter(kind => attention_kinds[kind].folded)).toEqual(attention_order.slice(-2));
});
