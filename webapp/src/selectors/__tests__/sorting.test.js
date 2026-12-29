// Sorting runs on the commit page: by name, batch, database, status, configuration, metrics...
// Run with: cd webapp && npm test -- sorting
import { change_key, change_size, changed_metric, default_sort_by, effective_sort_order, order_labels, sort_label, sorted_by_attention, sorted_ids } from '../sorting';
import { grouped, starts_folded } from '../groups';
import { compute_batches } from '../batches';
import { normalize_commit } from '../../api/normalize';


const run = (id, test_input_path, { batch, database = '/db', metrics = {}, ...rest } = {}) => ({
  id, test_input_database: database, test_input_path, configurations: [], extra_parameters: {}, metrics,
  test_input_metadata: {}, is_pending: false, is_failed: false, data: batch ? { batch } : {}, ...rest,
});
const by_id = runs => Object.fromEntries(runs.map(r => [r.id, r]));
const sort = (runs, sort_by, sort_order) => sorted_ids(runs.map(r => r.id), by_id(runs), sort_by, sort_order);


describe('sorted_ids', () => {
  test('sorts names A to Z by default, with numbers in their order', () => {
    const runs = [run(1, 'frame_10.png'), run(2, 'Frame_2.png'), run(3, 'frame_1.png')];
    expect(sort(runs, 'test_input_path')).toEqual([3, 2, 1]);
    expect(sort(runs, 'test_input_path', -1)).toEqual([1, 2, 3]);
  });

  test('pipelines come first, whatever the order', () => {
    const runs = [run(1, 'a.png', { metrics: { psnr: 30 } }), run(2, 'PIPELINE', { batch: 'calibration', metrics: { psnr: 10 } }), run(3, 'b.png', { metrics: { psnr: 40 } }), run(4, 'x', { output_type: 'pipeline' })];
    expect(sort(runs, 'test_input_path')).toEqual([2, 4, 1, 3]);
    expect(sort(runs, 'test_input_path', -1)).toEqual([4, 2, 3, 1]);
    expect(sort(runs, 'psnr', -1)).toEqual([2, 4, 3, 1]);
    expect(sort(runs, 'psnr', 1)).toEqual([2, 4, 1, 3]);
  });

  test('pipelines come first when what changed does, in a section of their own', () => {
    const outputs = by_id([run(1, 'a.png'), run(2, 'PIPELINE', { output_type: 'pipeline', batch: 'calibration' }), run(3, 'b.png'), run(4, 'c.png')]);
    const of = kind => ({ kind, change: null, others: [], missed: null, reasons: null, like_reference: false, fixed: false });
    const attention = { 1: of('same'), 2: of('unmatched'), 3: of('regressed'), 4: of('improved') };
    const ids = [1, 2, 3, 4];
    const placed = new Map(ids.map(id => [id, attention[id]]));
    expect(sorted_by_attention(ids, outputs, placed)).toEqual([2, 3, 4, 1]);
    expect(sorted_by_attention(ids, outputs, placed, -1)).toEqual([2, 1, 4, 3]);

    const sections = (group_by, reversed, some = ids) => grouped(some, outputs, group_by, id => attention[id], reversed);
    expect(sections('attention').map(({ label, ids }) => [label, ids])).toEqual([['Pipelines', [2]], ['Regressed', [3]], ['Improved', [4]], ['Same metrics', [1]]]);
    expect(sections('attention', true)[0].ids).toEqual([2]);
    expect(sections('configuration')[0].ids).toEqual([2]);
    // alone, they're runs like others; next to runs that say nothing, no section at all
    expect(sections('attention', false, [2])).toBeNull();
    // an open pipeline doesn't fold the only other section
    const [, same] = sections('attention', false, [1, 2]);
    expect(starts_folded(same, sections('attention', false, [1, 2]))).toBe(false);
  });

  test('sorts by batch, then by name', () => {
    const runs = [run(1, 'b.png', { batch: 'night' }), run(2, 'a.png', { batch: 'night' }), run(3, 'b.png', { batch: 'day' }), run(4, 'a.png', { batch: 'day' })];
    expect(sort(runs, 'data.batch')).toEqual([4, 3, 2, 1]);
  });

  test('sorts by database and by configuration', () => {
    const runs = [run(1, 'a.png', { database: '/kitti' }), run(2, 'a.png', { database: '/cityscapes', configurations: ['z.yaml'] }), run(3, 'b.png', { configurations: ['a.yaml'] })];
    expect(sort(runs, 'test_input_database')).toEqual([2, 3, 1]);
    // runs without a configuration come last
    expect(sort(runs, 'configuration')).toEqual([3, 2, 1]);
  });

  test('puts failed runs first, then running and pending ones', () => {
    const runs = [run(1, 'a'), run(2, 'b', { is_pending: true }), run(3, 'c', { is_failed: true }), run(4, 'd', { is_pending: true, is_running: true })];
    expect(sort(runs, 'status')).toEqual([3, 4, 2, 1]);
  });

  test('sorts metrics largest first, runs without the metric last, ties by name', () => {
    const runs = [run(1, 'c', { metrics: { psnr: 30 } }), run(2, 'b'), run(3, 'a', { metrics: { psnr: 30 } }), run(4, 'd', { metrics: { psnr: 40 } })];
    expect(sort(runs, 'psnr')).toEqual([4, 3, 1, 2]);
    expect(sort(runs, 'psnr', 1)).toEqual([3, 1, 4, 2]);
  });

  test('sorts by run id and storage, newest and largest first', () => {
    const runs = [run(2, 'a', { data: { storage: 10 } }), run(10, 'b', { data: { storage: 300 } }), run(1, 'c')];
    expect(sort(runs, 'id')).toEqual([10, 2, 1]);
    expect(sort(runs, 'data.storage')).toEqual([10, 2, 1]);
  });

  test('metrics win over run keys of the same name', () => {
    const runs = [run(1, 'a', { metrics: { status: 1 } }), run(2, 'b', { metrics: { status: 2 } })];
    expect(sort(runs, 'status', -1)).toEqual([2, 1]);
  });
});


describe('a metric with the name of an order', () => {
  const metrics = { available_metrics: { attention: { label: 'Attention' } }, default_metric: 'attention' };
  test('sorts the runs, also those that do not have it', () => {
    const runs = [run(1, 'a.png'), run(2, 'b.png', { metrics: { attention: 3 } }), run(3, 'c.png', { metrics: { attention: 5 } }), run(4, 'd.png', { is_failed: true })];
    expect(sort(runs, 'attention', -1)).toEqual([3, 2, 1, 4]);
    // the page's default order with a failed run, "What changed": then by the project's default metric
    const new_commit = normalize_commit({ id: 'n', batches: { default: { label: 'default', data: {}, outputs: by_id(runs) } } });
    const { new_batch, sorting } = compute_batches({ new_commit, ref_commit: undefined, selected: { selected_batch_new: 'default', selected_batch_ref: 'default' }, metrics });
    expect(sorting.by).toBe('attention');
    expect(new_batch.filtered.outputs).toHaveLength(4);
  });
});

describe('defaults', () => {
  test('the default metric, else the batches when runs come from several, else the names', () => {
    const runs = [run(1, 'a', { batch: 'night' }), run(2, 'b', { batch: 'day' })];
    expect(default_sort_by(runs, 'psnr')).toBe('psnr');
    expect(default_sort_by(runs)).toBe('data.batch');
    expect(default_sort_by([runs[0]])).toBe('test_input_path');
    // with something to say about what changed
    expect(default_sort_by(runs, 'psnr', true)).toBe('attention');
  });

  test('metrics that say which way is better start worst first', () => {
    const metrics = { psnr: { smaller_is_better: false }, time: { smaller_is_better: true }, size: { smaller_is_better: null } };
    expect(['psnr', 'time', 'size'].map(key => effective_sort_order(key, undefined, metrics))).toEqual([1, -1, -1]);
    expect(order_labels('psnr', metrics)).toEqual(['Lowest (worst) first', 'Highest (best) first']);
    expect(order_labels('time', metrics)).toEqual(['Lowest (best) first', 'Highest (worst) first']);
    expect(order_labels('size', metrics)).toEqual(['Lowest first', 'Highest first']);
  });

  test('text A to Z and failed first, numbers largest first, unless users chose', () => {
    expect(effective_sort_order('test_input_path')).toBe(1);
    expect(effective_sort_order('status')).toBe(1);
    expect(effective_sort_order('psnr')).toBe(-1);
    expect(effective_sort_order('psnr', 1)).toBe(1);
    expect(effective_sort_order('test_input_path', '-1')).toBe(-1);
    expect(order_labels('data.batch')).toEqual(['A to Z', 'Z to A']);
    expect(order_labels('status')).toEqual(['Failed first', 'Succeeded first']);
  });

  test('the commit page sorts by name without a reference nor a default metric', () => {
    const commit = normalize_commit({ id: 'c', batches: { default: { id: 1, label: 'default', data: {}, outputs: by_id([run(1, 'b.png'), run(2, 'c.png'), run(3, 'a.png')]) } } });
    const selected = { selected_batch_new: 'default', selected_batch_ref: 'default', filter_batch_new: '', filter_batch_ref: '' };
    const { new_batch, sorting } = compute_batches({ new_commit: commit, ref_commit: undefined, selected, metrics: {} });
    expect(new_batch.filtered.outputs.map(Number)).toEqual([3, 1, 2]);
    expect(sorting).toEqual({ by: 'test_input_path', order: 1, default_by: 'test_input_path' });
  });
});


describe('by how much a metric changed vs the reference run', () => {
  const refs = by_id([run('r1', 'a', { metrics: { psnr: 30 } }), run('r2', 'b', { metrics: { psnr: 30 } }), run('r3', 'c', { metrics: { psnr: 30 } }), run('r4', 'd', { metrics: { psnr: 30 } })]);
  const runs = [
    run(1, 'a', { metrics: { psnr: 31 }, reference_id: 'r1' }),   // +3%
    run(2, 'b', { metrics: { psnr: 24 }, reference_id: 'r2' }),   // -20%
    run(3, 'c', { metrics: { psnr: 30 }, reference_id: 'r3' }),   // same
    run(4, 'd', { metrics: { psnr: 36 }, reference_id: 'r4' }),   // +20%, ties with run 2: by name
    run(5, 'e', { metrics: { psnr: 50 } }),                       // no reference run
    run(6, 'f', { metrics: {}, reference_id: 'r1' }),             // no value
  ];
  const sort_changes = order => sorted_ids(runs.map(r => r.id), by_id(runs), change_key('psnr'), order, refs);

  test('largest change first, better or worse; runs without both values last', () => {
    expect(sort_changes()).toEqual([2, 4, 1, 3, 5, 6]);
    expect(sort_changes(1)).toEqual([3, 1, 2, 4, 5, 6]);
  });

  test('the size of the relative change the Metrics diff shows', () => {
    expect(change_size(36, 30)).toBeCloseTo(0.2, 5);
    expect(change_size(24, 30)).toBeCloseTo(0.2, 5);
    expect(change_size(30, 30)).toBe(0);
    expect(change_size('ok', 30)).toBeUndefined();
    expect(change_size(30, undefined)).toBeUndefined();
    // from 0: no relative size, larger than any other change
    expect(change_size(2, 0)).toBe(Infinity);
    expect(change_size(-2, 0)).toBe(Infinity);
    expect(change_size(0, 0)).toBe(0);
  });

  test('keys, names and orders', () => {
    expect(changed_metric('change:psnr')).toBe('psnr');
    expect(changed_metric('psnr')).toBeNull();
    expect(sort_label('change:psnr', { psnr: { label: 'PSNR' } })).toBe('Change of PSNR');
    expect(sort_label('test_input_path')).toBe('Name');
    expect(effective_sort_order('change:psnr')).toBe(-1);
    expect(order_labels('change:psnr')).toEqual(['Smallest change first', 'Largest change first']);
  });

  test('the commit page matches runs with their reference before sorting by a change', () => {
    const new_commit = normalize_commit({ id: 'n', batches: { default: { id: 1, label: 'default', data: {}, outputs: by_id([
      run(1, 'a.png', { metrics: { psnr: 31 } }), run(2, 'b.png', { metrics: { psnr: 20 } }), run(3, 'c.png', { metrics: { psnr: 30 } }),
    ]) } } });
    const ref_commit = normalize_commit({ id: 'r', batches: { default: { id: 2, label: 'default', data: {}, outputs: by_id([
      run(11, 'a.png', { metrics: { psnr: 30 } }), run(12, 'b.png', { metrics: { psnr: 30 } }), run(13, 'c.png', { metrics: { psnr: 30 } }),
    ]) } } });
    const selected = { selected_batch_new: 'default', selected_batch_ref: 'default', filter_batch_new: '', filter_batch_ref: '', sort_by: 'change:psnr' };
    const { new_batch, sorting } = compute_batches({ new_commit, ref_commit, selected, metrics: {} });
    expect(new_batch.filtered.outputs.map(Number)).toEqual([2, 1, 3]);
    expect(sorting.order).toBe(-1);
  });
});
